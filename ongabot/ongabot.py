#!/usr/bin/env python3
"""An application that runs a telegram bot called ONGAbot"""

import datetime
import html
import logging
import os
from typing import Any, Dict, cast

from telegram import Bot, BotCommand, BotCommandScopeAllPrivateChats, Update
from telegram.constants import ParseMode
from telegram.ext import Application, CallbackContext, ContextTypes, PicklePersistence
from telegram.error import Conflict, NetworkError, TelegramError

import eventcreator
from _version import __version__ as CURRENT_VERSION
from botdata import BotData
from cs2.patchnotessweep import cs2_patchnotes_poll_interval, cs2_patchnotes_sweep_callback
from cs2.resultssweep import schedule_cs2_sweep, schedule_todays_cs2_sweeps_callback
from eventclose import close_event
from gifs.client import get_client as get_giphy_client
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


@log.log
async def complete_past_events_callback(context: CallbackContext) -> None:
    """Auto-complete any events whose date has passed: close the poll, update status, unpin, recap.

    "Passed" is per chat, in its own zone, so this runs hourly rather than at one midnight:
    each chat's events complete within an hour of its local midnight.
    """
    bot_data: BotData = context.bot_data

    # Iterate through all chats and their events to find and complete past events
    for chat in bot_data.chats.values():
        today = chat.today()
        for event in list(chat.events.values()):
            if not event.completed and event.event_date < today:
                # Before the recap, so no vote can come in after the points are posted.
                await close_event(context.bot, chat, event, event.mark_complete)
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


def restrict_db_permissions(path: str) -> None:
    """Make the database readable by the bot's own user only: it holds names, votes and Steam links.

    The umask covers a database that does not exist yet, the chmod one from an older version.
    """
    os.umask(0o077)
    try:
        os.chmod(path, 0o600)
    except FileNotFoundError:
        logger.debug("No database at %s yet", path)
    except OSError as e:
        logger.warning("Could not restrict permissions of %s: %s", path, e)


def main() -> None:
    """Setup and run ONGAbot"""
    context_types = ContextTypes(bot_data=BotData, user_data=UserData)

    # healthcheck.heartbeat_path() derives from DB_PATH with this same default.
    db_path = os.getenv("DB_PATH", "ongabot.db")
    restrict_db_permissions(db_path)
    persistence = PicklePersistence(filepath=db_path, context_types=context_types)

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
