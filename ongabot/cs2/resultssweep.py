"""Post an event's CS2 results while the night is played.

An hourly pass starts one repeating job per event on its day, and completing a past event starts
it too in case it never ran. The job posts one results message and edits it as matches land.
"""

import datetime
import logging
from typing import Any, Dict, cast

from telegram import LinkPreviewOptions
from telegram.constants import ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import CallbackContext, JobQueue

from botdata import BotData
from cs2.leetify import get_client
from cs2.report import event_session, render_results
from event import Event
from gifs.moments import send_cs2_verdict
from utils import log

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
    if event is None or event.cancelled or event.cs2_reported:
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
