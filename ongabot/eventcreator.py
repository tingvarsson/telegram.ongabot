"""This module contains the helper functions for creating an event."""

import logging
from datetime import date, datetime, time, timedelta
from typing import Optional

from telegram.error import TelegramError
from telegram.ext import CallbackContext

from chat import Chat
from event import Event
from eventdata import EventData
from utils.log import log

_logger = logging.getLogger(__name__)


@log
async def create_event_callback(context: CallbackContext) -> None:
    """Create the event on callback, after extracting chat_id from job.context"""
    if context.job is None or context.job.chat_id is None:
        _logger.error("Received event creation callback without job or chat_id in context")
        return

    chat: Chat = context.bot_data.get_chat(context.job.chat_id)
    _logger.debug("Poll creation for chat_id=%s is triggered by timer at %s", chat.chat_id, chat.now())
    if chat.event_job is None:
        _logger.error("No event job found for chat_id %s in create_event_callback", context.job.chat_id)
        return

    today = chat.today()
    last = chat.event_job.last_triggered_on
    if last is not None and last >= today:
        # A /timezone move to a zone further west puts today's trigger time ahead again after
        # it already ran; the week's poll exists, so the second firing is skipped quietly.
        _logger.info("Weekly trigger for chat_id=%s already ran on %s; skipping", chat.chat_id, last)
        return
    # Recorded before the poll is sent, so a restart never re-creates this week's poll; see
    # EventJob.missed_event_date.
    chat.event_job.last_triggered_on = today
    await create_event(context, context.job.chat_id, chat.event_job.to_event_data(today))


def date_conflict(
    chat: Chat, event_date: date, take_cancelled_date: bool, replaces: Optional[Event] = None
) -> Optional[str]:
    """Why chat can't get a new event on event_date, as a message for the chat, or None if it can.

    The event the new one replaces is never in its way, unless it is over: from midnight after
    its date it belongs to the sweep that completes it and posts its recap.
    """
    if replaces is not None and (replaces.completed or replaces.event_date < chat.today()):
        return f"The event for {replaces.event_date} is over, so it can't be changed any more."
    existing = chat.get_event_by_date(event_date)
    if existing is None or existing is replaces:
        return None
    if existing.cancelled:
        if take_cancelled_date:
            return None
        return (
            f"The event for {event_date} is cancelled, so its weekly poll was skipped."
            f"\nSend /newevent day={event_date} to create it anyway."
        )
    if existing.completed:
        return f"The event for {event_date} has already been played, so its date can't be used again."
    return f"Event already exists for: {event_date}\nSend /cancelevent first if you wish to cancel it."


@log
async def create_event(
    context: CallbackContext,
    chat_id: int,
    event_data: EventData,
    take_cancelled_date: bool = False,
    replaces: Optional[Event] = None,
) -> Optional[Event]:
    """Create an event: post its poll and status message, store it and pin the poll.

    take_cancelled_date lets the event take over the date of a cancelled one. That is for
    commands only: the weekly schedule must not bring back what the group called off.
    replaces is an open event that leaves the chat for the new one, once the new poll is posted.
    Returns None, with nothing changed, if the date is taken or the poll could not be sent.
    """
    chat: Chat = context.bot_data.get_chat(chat_id)

    conflict = date_conflict(chat, event_data.event_date, take_cancelled_date, replaces)
    if conflict is not None:
        await context.bot.send_message(chat_id, conflict)
        _logger.info("No event created for chat_id=%s on %s: date taken", chat_id, event_data.event_date)
        return None

    # A poll created at night - a catch-up after a restart, or a late /newevent - goes out
    # without a sound, along with its status message.
    quiet = chat.is_quiet()
    if quiet:
        _logger.info("Creating the poll for chat_id=%s silently: quiet hours", chat_id)
    try:
        poll_message = await context.bot.send_poll(
            chat_id,
            _create_poll_text(event_data.event_date, event_data.start_time),
            options=_create_poll_options(event_data.start_time, event_data.num_slots),
            is_anonymous=False,
            allows_multiple_answers=True,
            disable_notification=quiet,
        )
    except TelegramError as e:
        _logger.error("Failed to send poll for chat_id=%s: %s", chat_id, e)
        return None

    _logger.debug("poll_message:\n%s", poll_message)

    # The weekly job, a command and the midnight sweep can overlap while the poll is being sent,
    # so look again. No await from here until the event is stored.
    conflict = date_conflict(chat, event_data.event_date, take_cancelled_date, replaces)
    if conflict is not None:
        _logger.warning("Dropping the new poll for chat_id=%s: %s", chat_id, conflict)
        try:
            await poll_message.delete()
        except TelegramError as e:
            _logger.warning("Failed to delete the dropped poll for chat_id=%s: %s", chat_id, e)
        await context.bot.send_message(chat_id, conflict)
        return None

    event = Event(chat_id, poll_message.poll, event_data, poll_message.message_id)
    if replaces is not None:
        # Whoever was poked about this date already is not poked again.
        event.poked = replaces.poked and replaces.event_date == event.event_date
        chat.remove_event(replaces.poll_id)
    chat.add_event(event)

    try:
        await event.send_status_message(context.bot, disable_notification=quiet)
    except TelegramError as e:
        _logger.error("Failed to send status message for chat_id=%s poll_id=%s: %s", chat_id, event.poll_id, e)

    # Pin new message and save to chat data for future removal
    try:
        await poll_message.pin(disable_notification=True)
        chat.set_pinned_poll(poll_message.poll.id, poll_message)
    except TelegramError as e:
        _logger.error("Failed to pin poll message for chat_id=%s poll_id=%s: %s", chat_id, event.poll_id, e)

    return event


_EVENT_NAME_BY_WEEKDAY = {
    0: "MÅGA",
    1: "TIGA",
    2: "ONGA",
    3: "TOGA",
    4: "FREGA",
    5: "LÖGA",
    6: "SÖGA",
}


def _create_poll_text(event_date: date, start_time: time) -> str:
    """Create text field for poll"""
    name = _EVENT_NAME_BY_WEEKDAY[event_date.weekday()]
    if event_date.weekday() != 2:  # Onsdag is the home day, no suffix
        name += " (with ONGA)"
    title = f"Event: {name}"
    when = f"When: {event_date} {start_time.strftime('%H:%M')}"
    return f"{title}\n{when}"


def _create_poll_options(start_time: time, num_slots: int) -> list[str]:
    """Create poll options: num_slots time options at 40-min intervals, then No-op and Maybe Baby"""
    # Any date will do: only the times are formatted.
    dt = datetime.combine(date.min, start_time)
    options = []
    for _ in range(num_slots):
        options.append(dt.strftime("%H.%M"))
        dt += timedelta(minutes=40)
    options += ["No-op", "Maybe Baby </3"]
    return options
