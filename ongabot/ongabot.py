#!/usr/bin/env python3
"""An application that runs a telegram bot called ONGAbot"""

import datetime
import html
import logging
import os
from typing import Any, Dict, List, cast

from telegram import Bot, BotCommand, BotCommandScopeAllPrivateChats, LinkPreviewOptions, Update
from telegram.constants import ParseMode
from telegram.ext import Application, CallbackContext, ContextTypes, JobQueue, PicklePersistence
from telegram.error import BadRequest, ChatMigrated, Conflict, Forbidden, NetworkError, TelegramError

import eventcreator
from _version import __version__ as CURRENT_VERSION
from botdata import BotData
from cs2.leetify import get_client
from cs2.patchnotesformat import render_patch_notes_html
from cs2.report import event_session, render_results
from cs2.steamnews import SteamNewsItem
from cs2.steamnews import get_client as get_steam_news_client
from event import Event
from gifs.client import get_client as get_giphy_client
from gifs.moments import send_cs2_verdict
from handler import AuthorizationHandler
from handler import AuthorizeCommandHandler
from handler import CancelEventCommandHandler
from handler import ChangelogCommandHandler
from handler import Cs2CommandHandler
from handler import Cs2PatchesCommandHandler
from handler import DeAuthorizeCommandHandler
from handler import DeScheduleCommandHandler
from handler import DmGroupPickCallbackHandler
from handler import EventPollAnswerHandler
from handler import EventPollHandler
from handler import GifsCommandHandler
from handler import HelpCommandHandler
from handler import LeaderboardCommandHandler
from handler import LinkSteamCommandHandler
from handler import NewEventCommandHandler
from handler import OngaCommandHandler
from handler import RescheduleCommandHandler
from handler import ScheduleCommandHandler
from handler import ShortCommandHandler
from handler import ShrinkCommandHandler
from handler import StartCommandHandler
from handler import StatisticsCommandHandler
from handler import StatisticsSortCallbackHandler
from handler import TimezoneCommandHandler
from handler import UnLinkSteamCommandHandler
from handler import UnverifyCommandHandler
from handler import UpdateEventCommandHandler
from handler import UpdateLoggingHandler
from handler import VerifyCommandHandler
from handler import ViewScheduleCommandHandler
from healthcheck import HEARTBEAT_INTERVAL, clear_heartbeat, heartbeat_path, write_heartbeat
from poke import schedule_todays_pokes_callback
from userdata import UserData
from utils import log
from utils.changelog import get_changelog_delta, is_dev_version
from utils.changelogformat import render_changelog_html
from utils.commands import ALL_COMMANDS, BOT_DESCRIPTION, BOT_SHORT_DESCRIPTION, PRIVATE_COMMANDS
from utils.htmlblocks import send_html_with_fallback
from utils.points import render_event_recap_message
from utils.polling import PollTracker, PollTrackingRequest
from verification import reschedule_open_votes

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
# API URLs contain the bot token and are logged by python-telegram-bot (DEBUG) and httpx (INFO).
log.redact_tokens_in_logs()
log.quiet_noisy_library_logs()
logger = logging.getLogger(__name__)


# The sweep runs alongside the night itself: it starts when the gaming starts and picks up
# each match a little after it ends, once Leetify has processed its demo. Results are posted
# as one message that is edited as the night goes on, rather than a single post the morning
# after.
CS2_SWEEP_INTERVAL = datetime.timedelta(minutes=20)
# How long the match list must stay unchanged before the night counts as over. A match runs
# ~45 min and the gap to the next one is rarely more than an hour, so this comfortably spans
# a break between matches without waiting out the full deadline.
CS2_SWEEP_SETTLE = datetime.timedelta(minutes=90)
# Measured from the event's start time, so a sweep started at 18:30 gives up at 08:30. Long
# enough to cover a late night plus slow demo processing; a job never lives forever.
CS2_SWEEP_GIVE_UP = datetime.timedelta(hours=14)


def cs2_sweep_job_name(chat_id: int, event_date: datetime.date) -> str:
    """Name of the sweep job for one chat's event. Also the guard against scheduling twice."""
    return f"cs2_sweep_{chat_id}_{event_date}"


def schedule_cs2_sweep(
    job_queue: JobQueue,
    chat_id: int,
    event_date: datetime.date,
    start_time: datetime.time,
    tz: datetime.tzinfo,
) -> None:
    """Start the repeating job that posts and updates CS2 results for one event.

    The first pass runs at the event's start time in the chat's zone tz, or immediately if that
    has already passed - which is what makes the job resumable after a restart mid-evening.
    """
    if job_queue is None:
        logger.error("No job queue available; CS2 results for %s will not be posted", event_date)
        return

    name = cs2_sweep_job_name(chat_id, event_date)
    # The hourly scheduler and the event-completion fallback both reach this for the same
    # event; whichever gets there first owns the sweep.
    if job_queue.get_jobs_by_name(name):
        logger.debug("CS2 sweep %s is already scheduled", name)
        return

    # Aware in the chat's zone: the JobQueue would read a naive start time as UTC.
    now = datetime.datetime.now(tz)
    starts_at = datetime.datetime.combine(event_date, start_time, tzinfo=tz)
    job_queue.run_repeating(
        cs2_sweep_callback,
        interval=CS2_SWEEP_INTERVAL,
        first=max(now, starts_at),
        name=name,
        chat_id=chat_id,
        data={
            "event_date": event_date,
            # Match ids seen on the previous pass, and when that set last changed. Transient
            # job state, never persisted - a long enough quiet spell means the night is over.
            "seen": set(),
            "quiet_since": now,
            "deadline": starts_at + CS2_SWEEP_GIVE_UP,
        },
    )
    logger.info(
        "Scheduled CS2 results sweep for chat_id=%s event_date=%s starting %s",
        chat_id,
        event_date,
        max(now, starts_at),
    )


@log.log
async def schedule_todays_cs2_sweeps_callback(context: CallbackContext) -> None:
    """Start a CS2 sweep for every chat with an event today.

    Runs hourly, and scheduling is idempotent, so this covers an event created on its own day
    as well as the daily rollover. Jobs are not persisted - PicklePersistence stores bot_data,
    not the JobQueue - so the pass right after startup is also what resumes a sweep that a
    restart killed halfway through the evening.
    """
    bot_data: BotData = context.bot_data

    for chat in bot_data.chats.values():
        today = chat.today()
        event = chat.get_event_by_date(today)
        if event is None or event.cancelled or event.cs2_reported:
            continue
        schedule_cs2_sweep(context.job_queue, chat.chat_id, today, event.start_time, chat.tz)


DEFAULT_CS2_PATCHNOTES_POLL_MINUTES = 20


def cs2_patchnotes_poll_interval() -> datetime.timedelta:
    """How often to poll Steam for new CS2 patch notes.

    CS2_PATCHNOTES_POLL_MINUTES overrides the default. Read once, when the job is registered
    at startup, so a change needs a restart - the interval of a running repeating job cannot
    change under it.
    """
    default = datetime.timedelta(minutes=DEFAULT_CS2_PATCHNOTES_POLL_MINUTES)
    raw = os.getenv("CS2_PATCHNOTES_POLL_MINUTES")
    if not raw:
        return default
    try:
        minutes = int(raw)
    except ValueError:
        minutes = 0
    if minutes <= 0:
        logger.warning("Ignoring malformed CS2_PATCHNOTES_POLL_MINUTES=%r; using %s", raw, default)
        return default
    return datetime.timedelta(minutes=minutes)


async def _announce_cs2_patch_notes(
    bot: Bot, bot_data: BotData, items: List[SteamNewsItem], chat_ids: List[int]
) -> None:
    """Send CS2 patch notes, in the order given, to each of chat_ids.

    A chat the bot can no longer post to - removed, blocked, or migrated to a supergroup under
    a new id - is unsubscribed rather than failing on every patch from now on.
    """
    messages = render_patch_notes_html(items)
    for chat_id in chat_ids:
        # Valve ships at any hour, often in the European night.
        quiet = bot_data.is_quiet(chat_id)
        try:
            for message in messages:
                await send_html_with_fallback(bot, chat_id, message, disable_notification=quiet)
            logger.info(
                "Sent %d CS2 patch note(s) to chat_id=%s (%d message(s), silent=%s)",
                len(items),
                chat_id,
                len(messages),
                quiet,
            )
        except (Forbidden, ChatMigrated) as e:
            logger.warning("Unsubscribing chat_id=%s from CS2 patch notes, bot can no longer post: %s", chat_id, e)
            bot_data.unsubscribe_from_cs2_patchnotes(chat_id)
        except TelegramError as e:
            logger.error("Failed to send CS2 patch notes to chat_id=%s: %s", chat_id, e)


@log.log
async def cs2_patchnotes_sweep_callback(context: CallbackContext) -> None:
    """Poll Steam for CS2 patch notes and announce any not seen before to subscribed chats.

    The first successful poll only records what Steam lists, so neither a fresh deployment
    nor an upgrade floods the chats with weeks of old patches. After that, patches that
    appeared since the last poll are announced oldest first. An unreachable feed changes
    nothing and is retried on the next poll.
    """
    bot_data: BotData = context.bot_data
    items = await get_steam_news_client().get_cs2_patch_notes()
    if items is None:
        return

    seen = bot_data.cs2_patchnotes_seen_gids
    if seen is None:
        # An empty feed is left unprimed: priming on it would make the next real fetch
        # announce everything.
        if items:
            bot_data.cs2_patchnotes_seen_gids = {item.gid for item in items}
            logger.info("Started tracking CS2 patch notes: %d already published, none announced", len(items))
        return

    # gid is only an identity; Steam's publish date is what orders patches.
    new_items = sorted((item for item in items if item.gid not in seen), key=lambda item: item.date)
    if not new_items:
        logger.debug("No new CS2 patch notes among %d listed", len(items))
        return

    logger.info("Found %d new CS2 patch note(s): %s", len(new_items), [item.gid for item in new_items])
    # Marking the patches seen and fixing who receives them happen together, with no await in
    # between, so /cs2patches on can tell from `seen` alone whether this broadcast includes its
    # chat: a chat that subscribes after this point is not in `recipients`, and finds the
    # patch already in `seen` - which is how its own command knows to post it.
    seen.update(item.gid for item in new_items)
    recipients = list(bot_data.cs2_patchnotes_subscribers)
    if recipients:
        await _announce_cs2_patch_notes(context.bot, bot_data, new_items, recipients)


async def _publish_cs2_results(
    context: CallbackContext, event: Event, text: str, disable_notification: bool = False
) -> int:
    """Send the CS2 results message, or edit the one this event already has.

    Returns the message id it wrote to. Raises TelegramError so the caller can decide whether
    to retry; a message that has been deleted from the chat resets the event to "not posted"
    and is then sent afresh. disable_notification applies to a fresh send only, since an edit
    never notifies.
    """
    send_args = {
        "parse_mode": ParseMode.MARKDOWN_V2,
        # The per-match Leetify links would otherwise each drag in a preview card.
        "link_preview_options": LinkPreviewOptions(is_disabled=True),
    }

    if event.cs2_message_id:
        try:
            await context.bot.edit_message_text(
                text,
                chat_id=event.chat_id,
                message_id=event.cs2_message_id,
                **send_args,
            )
            return event.cs2_message_id
        except BadRequest as e:
            # "Message to edit not found" - somebody deleted it. Anything else (bad markup,
            # message too long) would fail on a fresh send too, so let it propagate.
            if "not found" not in str(e).lower():
                raise
            logger.warning(
                "CS2 results message %s is gone from chat_id=%s; posting a new one",
                event.cs2_message_id,
                event.chat_id,
            )
            event.cs2_message_id = 0

    message = await context.bot.send_message(
        event.chat_id, text, disable_notification=disable_notification, **send_args
    )
    logger.info("Posted CS2 results in chat_id=%s (silent=%s)", event.chat_id, disable_notification)
    return message.message_id


@log.log
async def cs2_sweep_callback(context: CallbackContext) -> None:
    """Keep one CS2 results message up to date through an event's evening.

    Posts as soon as the first match shows up on Leetify and edits that same message as each
    later match lands. Removes itself once the match list has been quiet for CS2_SWEEP_SETTLE,
    or once the deadline passes.
    """
    job = context.job
    bot_data: BotData = context.bot_data
    chat = bot_data.get_chat(job.chat_id)
    # Job.data is typed as object by python-telegram-bot; this job always sets the dict
    # schedule_cs2_sweep builds.
    data = cast(Dict[str, Any], job.data)
    event_date = data["event_date"]

    event = chat.get_event_by_date(event_date)
    if event is None or event.cs2_reported:
        logger.debug("Nothing left to sweep for chat_id=%s on %s", job.chat_id, event_date)
        job.schedule_removal()
        return

    # Aware, like the deadline and quiet_since set by schedule_cs2_sweep.
    now = chat.now()
    expired = now >= data["deadline"]
    session = await event_session(get_client(), chat, event_date, context.application.user_data)

    if session is None:
        # Leetify unreachable - retry on the next pass rather than claim nobody played.
        if expired:
            logger.warning(
                "Giving up on CS2 results for chat_id=%s on %s: Leetify unreachable", job.chat_id, event_date
            )
            job.schedule_removal()
        return

    match_ids = {match.id for match in session.matches}
    changed = match_ids != data["seen"]
    if changed:
        data["seen"] = match_ids
        data["quiet_since"] = now

    if not match_ids:
        # Nothing to show yet. Early in the evening this is the normal case.
        if expired:
            logger.info("No CS2 matches found for chat_id=%s on %s; giving up", job.chat_id, event_date)
            job.schedule_removal()
        return

    # The night is over once no new match has appeared for a while, or once time runs out.
    final = expired or (now - data["quiet_since"]) >= CS2_SWEEP_SETTLE
    if not changed and not final:
        logger.debug("CS2 sweep for %s unchanged: %d match(es) so far", event_date, len(match_ids))
        return

    try:
        message_id = await _publish_cs2_results(
            context, event, render_results(session, live=not final), disable_notification=chat.is_quiet()
        )
    except TelegramError as e:
        # Leave the event unreported and the job alive, so the next pass can try again.
        logger.warning("Failed to write CS2 results for chat_id=%s on %s: %s", job.chat_id, event_date, e)
        return

    # Remember the message either way, so a restart edits it instead of posting a second one.
    event.update_cs2_progress(message_id, session.played_user_ids)

    if final:
        event.record_cs2_session(session.played_user_ids)
        job.schedule_removal()
        logger.info(
            "Finalised CS2 results for chat_id=%s on %s: %d match(es)",
            job.chat_id,
            event_date,
            len(session.matches),
        )
        # Recorded first: the verdict is a flourish, and never fails the sweep.
        await send_cs2_verdict(context.bot, chat, session, message_id, disable_notification=chat.is_quiet())
    else:
        logger.info(
            "Updated live CS2 results for chat_id=%s on %s: %d match(es) so far",
            job.chat_id,
            event_date,
            len(session.matches),
        )


@log.log
async def complete_past_events_callback(context: CallbackContext) -> None:
    """Auto-complete any events whose date has passed: mark complete, update status, unpin poll.

    "Passed" is per chat, in its own zone, so this runs hourly rather than at one midnight:
    each chat's events complete within an hour of its local midnight.
    """
    bot_data: BotData = context.bot_data

    # Iterate through all chats and their events to find and complete past events
    for chat in bot_data.chats.values():
        today = chat.today()
        for event in list(chat.events.values()):
            if not event.completed and event.event_date < today:
                event.mark_complete()
                try:
                    await event.update_status_message(context.bot, unverified=chat.unverified)
                except TelegramError as e:
                    logger.error(
                        "Failed to update status message for chat_id=%s poll_id=%s: %s",
                        chat.chat_id,
                        event.poll_id,
                        e,
                    )
                try:
                    await chat.remove_pinned_poll(event.poll_id)
                except TelegramError as e:
                    logger.error(
                        "Failed to remove pinned poll for chat_id=%s poll_id=%s: %s",
                        chat.chat_id,
                        event.poll_id,
                        e,
                    )
                # Banger Points recap. The event is already marked complete, so a failure here
                # is never retried on the next sweep - log it loudly rather than silently
                # dropping the update. Cancelled events are skipped: /cancelevent completes
                # them too, and they are excluded from scoring entirely.
                if not event.cancelled:
                    # Completion lands just after the chat's midnight, so the recap normally
                    # goes out in quiet hours, without a sound.
                    quiet = chat.is_quiet()
                    try:
                        await context.bot.send_message(
                            chat.chat_id,
                            render_event_recap_message(chat, event),
                            parse_mode=ParseMode.MARKDOWN_V2,
                            disable_notification=quiet,
                        )
                        logger.info(
                            "Sent Banger Points recap for chat_id=%s poll_id=%s (silent=%s)",
                            chat.chat_id,
                            event.poll_id,
                            quiet,
                        )
                    except TelegramError as e:
                        logger.warning(
                            "Failed to send Banger Points recap for chat_id=%s poll_id=%s: %s",
                            chat.chat_id,
                            event.poll_id,
                            e,
                        )
                    # Safety net for an event whose sweep never ran - the bot was down all
                    # evening, say. Normally the sweep started at the event's start time and
                    # is either still running or already done, and this is a no-op.
                    schedule_cs2_sweep(context.job_queue, chat.chat_id, event.event_date, event.start_time, chat.tz)
                logger.info(
                    "Auto-completed past event poll_id=%s (date=%s) in chat_id=%s",
                    event.poll_id,
                    event.event_date,
                    chat.chat_id,
                )


async def setup_bot_metadata(bot: Bot) -> None:
    """Register command menu, description, and short description with Telegram."""
    commands = [BotCommand(cmd.command, cmd.menu_description) for cmd in ALL_COMMANDS]
    try:
        await bot.set_my_commands(commands)
        logger.info("Bot commands registered (%d commands)", len(commands))
    except TelegramError as e:
        logger.error("Failed to set bot commands: %s", e)
    # A private chat only answers the private commands, so its menu offers only those; this
    # scope wins over the default one above in every private chat.
    private_commands = [BotCommand(cmd.command, cmd.menu_description) for cmd in PRIVATE_COMMANDS]
    try:
        await bot.set_my_commands(private_commands, scope=BotCommandScopeAllPrivateChats())
        logger.info("Private chat bot commands registered (%d commands)", len(private_commands))
    except TelegramError as e:
        logger.error("Failed to set private chat bot commands: %s", e)
    try:
        await bot.set_my_description(BOT_DESCRIPTION)
        logger.info("Bot description registered")
    except TelegramError as e:
        logger.error("Failed to set bot description: %s", e)
    try:
        await bot.set_my_short_description(BOT_SHORT_DESCRIPTION)
        logger.info("Bot short description registered")
    except TelegramError as e:
        logger.error("Failed to set bot short description: %s", e)


async def _announce_new_version(bot: Bot, bot_data: BotData, old_version: str, new_version: str) -> None:
    """Send a version-change announcement to all authorized chats.

    Each release in the delta renders as a visible header line with its body collapsed, so
    an upgrade spanning several releases stays a few lines in the chat until someone opens
    it. An upgrade long enough to outgrow Telegram's message limit is still split across
    consecutive messages rather than having its tail dropped.
    """
    delta = get_changelog_delta(old_version, new_version)
    headline = f"ONGAbot updated to <b>v{html.escape(new_version, quote=False)}</b>!"
    messages = render_changelog_html(delta, headline=headline)

    for chat_id in bot_data.authorized_chats:
        # The upgrade lands whenever the container restarts, which can be at night.
        quiet = bot_data.is_quiet(chat_id)
        try:
            for message in messages:
                await send_html_with_fallback(bot, chat_id, message, disable_notification=quiet)
            logger.info(
                "Sent version announcement to chat_id=%s (%d message(s), silent=%s)", chat_id, len(messages), quiet
            )
        except TelegramError as e:
            logger.error("Failed to send version announcement to chat_id=%s: %s", chat_id, e)


# Fed by the getUpdates request built in main(), read by heartbeat_callback.
POLL_TRACKER = PollTracker()
# How long getUpdates may go unanswered before the bot counts as not polling. A live long-poll
# is answered at least every 10s (run_polling's default timeout); this leaves room for PTB's
# retry backoff after a brief network error.
POLL_MAX_SILENCE = datetime.timedelta(seconds=60)


def _report_health(data: Dict[str, Any], healthy: bool, reason: str) -> None:
    """Log the health state only when it flips, so a steady state costs no log lines."""
    if data.get("healthy") == healthy:
        logger.debug("Health heartbeat: %s", reason)
        return
    data["healthy"] = healthy
    if healthy:
        logger.info("Health heartbeat: %s", reason)
    else:
        logger.warning("Health heartbeat stopped: %s", reason)


@log.log
async def heartbeat_callback(context: CallbackContext) -> None:
    """Write the healthcheck heartbeat, but only while the bot is demonstrably working.

    The job firing at all shows the event loop and the JobQueue are alive. On top of that
    Telegram must have answered a getUpdates long-poll within POLL_MAX_SILENCE, which shows
    that updates are still being fetched (see utils/polling.py for why Updater.running cannot
    tell). If either fails, no heartbeat is written, the file goes stale and healthcheck.py
    reports the container unhealthy.
    """
    # Job.data is typed as object by python-telegram-bot; post_init always sets this dict.
    data = cast(Dict[str, Any], context.job.data)
    tracker: PollTracker = data["polls"]
    silence = tracker.seconds_since_success()
    if silence is None:
        _report_health(data, False, "Telegram has not answered getUpdates yet")
        return
    if silence > POLL_MAX_SILENCE.total_seconds():
        _report_health(data, False, f"Telegram last answered getUpdates {int(silence)}s ago")
        return
    try:
        write_heartbeat(datetime.datetime.now(datetime.timezone.utc))
    except OSError as e:
        _report_health(data, False, f"cannot write {heartbeat_path()}: {e}")
        return
    _report_health(data, True, f"polling Telegram, writing {heartbeat_path()}")


def clear_stale_heartbeat() -> None:
    """Remove a heartbeat left by an earlier process; never fails startup."""
    try:
        clear_heartbeat()
    except OSError as e:
        logger.warning("Could not remove stale heartbeat %s: %s", heartbeat_path(), e)


async def post_init(application: Application) -> None:
    """Called after the application initializes with persistence loaded."""
    bot_data: BotData = application.bot_data

    # Seed authorized chats from env var (idempotent; safe to keep in .env)
    for raw_id in os.getenv("AUTHORIZED_CHAT_IDS", "").split(","):
        if raw_id.strip().lstrip("-").isdigit():
            bot_data.authorize_chat(int(raw_id.strip()))

    await setup_bot_metadata(application.bot)

    stored_version = bot_data.last_known_version
    if is_dev_version(CURRENT_VERSION):
        # Development build: never announce and never overwrite the last known
        # release, so the next real release still announces the full delta.
        logger.info("Development build %s — skipping version announcement", CURRENT_VERSION)
    elif stored_version is None:
        # First startup after version tracking was introduced; record silently
        logger.info("Initializing version tracking at %s", CURRENT_VERSION)
        bot_data.last_known_version = CURRENT_VERSION
    elif stored_version != CURRENT_VERSION:
        logger.info("Version change detected: %s → %s", stored_version, CURRENT_VERSION)
        await _announce_new_version(application.bot, bot_data, stored_version, CURRENT_VERSION)
        bot_data.last_known_version = CURRENT_VERSION

    if application.job_queue is None:
        logger.error("Job queue is not available in post_init. Event cleanup jobs will not be scheduled.")
        return

    try:
        bot_data.schedule_all_event_jobs(application.job_queue, eventcreator.create_event_callback)
    except Exception as e:  # pylint: disable=broad-except
        logger.error(
            "Failed to restore event jobs from persisted data — recurring polls will not fire: %s",
            e,
        )

    # /unverify and /verify votes are persisted, their close jobs are not.
    reschedule_open_votes(bot_data.chats.values(), application.job_queue)

    # Complete past events, starting right after boot. Hourly because each chat's day ends at
    # its own local midnight; see complete_past_events_callback.
    application.job_queue.run_repeating(
        complete_past_events_callback,
        interval=datetime.timedelta(hours=1),
        first=5,
        name="complete_past_events",
    )

    # Start the CS2 sweep for any event happening today. Hourly rather than daily so it also
    # catches an event created on the day it happens, and starts right after boot because
    # jobs live only in memory - a restart would otherwise lose a sweep already in progress.
    application.job_queue.run_repeating(
        schedule_todays_cs2_sweeps_callback,
        interval=datetime.timedelta(hours=1),
        first=10,
        name="cs2_sweeps",
    )

    # The morning poke at non-voters, re-derived hourly for the same reasons as the CS2 sweep.
    application.job_queue.run_repeating(
        schedule_todays_pokes_callback,
        interval=datetime.timedelta(hours=1),
        first=20,
        name="poke_schedule",
    )

    # Valve ships patches at any hour, so this polls around the clock. Starts right after boot
    # so a restart does not hold back a patch note by a whole interval.
    application.job_queue.run_repeating(
        cs2_patchnotes_sweep_callback,
        interval=cs2_patchnotes_poll_interval(),
        first=25,
        name="cs2_patchnotes_sweep",
    )

    # The Docker healthcheck reads this heartbeat; see healthcheck.py. The first beat comes
    # soon after boot so a fresh container turns healthy within seconds, but after the first
    # getUpdates has had time to complete: an idle long-poll takes run_polling's 10s timeout.
    application.job_queue.run_repeating(
        heartbeat_callback,
        interval=HEARTBEAT_INTERVAL,
        first=15,
        name="healthcheck_heartbeat",
        data={"healthy": None, "polls": POLL_TRACKER},
    )


async def error(update: object, context: CallbackContext) -> None:
    """Log errors raised by handlers, jobs and the getUpdates polling loop.

    Handler and job errors are logged at ERROR with the traceback so they can be troubleshot.
    run_polling also routes getUpdates failures here (no update, no job) and retries them on
    its own; a network failure or a conflict there gets one WARNING line without the
    traceback, or a Telegram outage would log a long traceback on every retry.
    """
    if update is None and context.job is None and isinstance(context.error, (NetworkError, Conflict)):
        logger.warning("Polling for updates failed, retrying: %s", context.error)
        return
    logger.error('Update "%s" caused error "%s"', update, context.error, exc_info=context.error)


def register_handlers(application: Application) -> None:
    """Register every update handler. Kept out of main() so tests can check the command set."""
    # One INFO line per user action — runs first (group -2), so blocked updates are logged too
    application.add_handler(UpdateLoggingHandler(), group=-2)

    # Authorization gate — runs before all other handlers (group -1)
    application.add_handler(AuthorizationHandler(), group=-1)

    # Register handlers
    application.add_handler(AuthorizeCommandHandler())
    application.add_handler(DeAuthorizeCommandHandler())
    application.add_handler(StartCommandHandler())
    application.add_handler(HelpCommandHandler())
    application.add_handler(ChangelogCommandHandler())
    application.add_handler(OngaCommandHandler())
    application.add_handler(NewEventCommandHandler())
    application.add_handler(CancelEventCommandHandler())
    application.add_handler(EventPollHandler())
    application.add_handler(EventPollAnswerHandler())
    application.add_handler(ScheduleCommandHandler())
    application.add_handler(ViewScheduleCommandHandler())
    application.add_handler(DeScheduleCommandHandler())
    application.add_handler(TimezoneCommandHandler())
    application.add_handler(UpdateEventCommandHandler())
    application.add_handler(RescheduleCommandHandler())
    application.add_handler(StatisticsCommandHandler())
    application.add_handler(StatisticsSortCallbackHandler())
    application.add_handler(DmGroupPickCallbackHandler())
    application.add_handler(LeaderboardCommandHandler())
    application.add_handler(ShrinkCommandHandler())
    application.add_handler(Cs2CommandHandler())
    application.add_handler(Cs2PatchesCommandHandler())
    application.add_handler(LinkSteamCommandHandler())
    application.add_handler(UnLinkSteamCommandHandler())
    application.add_handler(ShortCommandHandler())
    application.add_handler(GifsCommandHandler())
    application.add_handler(UnverifyCommandHandler())
    application.add_handler(VerifyCommandHandler())


def main() -> None:
    """Setup and run ONGAbot"""
    context_types = ContextTypes(bot_data=BotData, user_data=UserData)

    # healthcheck.heartbeat_path() derives from DB_PATH with this same default.
    persistence = PicklePersistence(filepath=os.getenv("DB_PATH", "ongabot.db"), context_types=context_types)

    api_token = os.getenv("API_TOKEN")
    if not api_token:
        logger.error("API_TOKEN environment variable is not set. Exiting.")
        return
    # Created now rather than at the first big moment, so a missing GIPHY_API_KEY is logged at startup.
    get_giphy_client()

    # Cleared before anything can fail: Application.initialize() calls getMe, and a boot that
    # crash-loops there would otherwise keep reporting the previous run's heartbeat as healthy.
    clear_stale_heartbeat()

    application = (
        Application.builder()
        .token(api_token)
        # getUpdates goes through a request that records each answer, for heartbeat_callback.
        .get_updates_request(PollTrackingRequest(POLL_TRACKER))
        .persistence(persistence)
        .context_types(context_types)
        .post_init(post_init)
        .build()
    )

    register_handlers(application)
    application.add_error_handler(error)

    # Start the bot. ALL_TYPES keeps every update type delivered, including the opt-in ones
    # Telegram leaves out by default; Telegram would also keep the previous setting anyway.
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
