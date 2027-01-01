"""This module contains the UpdateEventCommandHandler class."""

import logging
from datetime import date, time
from typing import Collection, List, Optional, Tuple

from telegram import Message, Update, User
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import CallbackContext, CommandHandler
from telegram.helpers import escape_markdown

from chat import Chat
from event import Event
from eventclose import close_event
from eventcreator import create_event, date_conflict
from eventdata import EventData
from utils import helper
from utils.commands import UPDATEEVENT
from utils.log import log
from verification import badged

_logger = logging.getLogger(__name__)

_ALLOWED_ARGS = {"target_date", "day", "time", "slots"}


class UpdateEventCommandHandler(CommandHandler):
    """Handler for /updateevent command"""

    def __init__(self) -> None:
        super().__init__(UPDATEEVENT.command, callback)


def _parse_args(args: list, today: date) -> Tuple[Optional[date], Optional[date], Optional[time], Optional[int]]:
    """Parse named args for /updateevent. Raises ValueError with usage on invalid input.

    today is the chat's local date, which weekday names count from.
    """
    named = helper.parse_named_args(args, _ALLOWED_ARGS)

    target_date: Optional[date] = None
    new_date: Optional[date] = None
    new_time: Optional[time] = None
    new_slots: Optional[int] = None

    if "target_date" in named:
        try:
            target_date = helper.parse_date(named["target_date"], today)
        except ValueError:
            raise ValueError(UPDATEEVENT.usage) from None
    if "day" in named:
        try:
            new_date = helper.parse_date(named["day"], today)
        except ValueError:
            raise ValueError(UPDATEEVENT.usage) from None
    if "time" in named:
        try:
            new_time = helper.parse_time(named["time"])
        except ValueError:
            raise ValueError(UPDATEEVENT.usage) from None
    if "slots" in named:
        try:
            new_slots = helper.parse_num_slots(named["slots"])
        except ValueError:
            raise ValueError(UPDATEEVENT.usage) from None

    if new_date is None and new_time is None and new_slots is None:
        raise ValueError("At least one of day/time/slots must be provided.\n\n" + UPDATEEVENT.usage)

    return target_date, new_date, new_time, new_slots


def render_vote_again_message(event: Event, voters: List[User], unverified: Collection[int] = ()) -> str:
    """The message, as MarkdownV2, tagging everyone whose vote was lost with the replaced poll.

    event is the new event. unverified user ids get the 🔞 badge.
    """
    mentions = ", ".join(badged(user.mention_markdown_v2(), user.id in unverified) for user in voters)
    when = f"{event.event_date} {event.start_time.strftime('%H:%M')}"
    text = escape_markdown(
        f"The event is now {when}, with a new poll. Your old vote is gone, so vote again:", version=2
    )
    return f"{text}\n{mentions}"


async def _replace_event(
    message: Message, context: CallbackContext, chat: Chat, target_event: Event, event_data: EventData
) -> None:
    """Swap target_event for a new event with event_data, and tag everyone whose vote that costs.

    message is the /updateevent command, which gets the reply if the swap can't be made.
    """
    conflict = date_conflict(chat, event_data.event_date, take_cancelled_date=True, replaces=target_event)
    if conflict is not None:
        await message.reply_text(conflict)
        return

    # The new poll goes out first, so the old event is only closed once there is something to
    # vote on instead.
    new_event = await create_event(context, chat.chat_id, event_data, take_cancelled_date=True, replaces=target_event)
    if new_event is None:
        await message.reply_text(
            f"Could not post the new poll, so the event for {target_event.event_date} is unchanged. Try again later."
        )
        return

    await close_event(context.bot, chat, target_event, target_event.mark_replaced)
    _logger.info("Replaced event poll_id=%s with poll_id=%s", target_event.poll_id, new_event.poll_id)

    voters = [user for user, answer in target_event.poll_answers.items() if answer.option_ids]
    if not voters:
        return
    try:
        await context.bot.send_message(
            chat.chat_id,
            render_vote_again_message(new_event, voters, chat.unverified),
            parse_mode=ParseMode.MARKDOWN_V2,
            disable_notification=chat.is_quiet(),
        )
    except TelegramError as e:
        _logger.warning("Failed to tag the voters of replaced poll_id=%s: %s", target_event.poll_id, e)


@log
async def callback(update: Update, context: CallbackContext) -> None:
    """Reconfigure an active event as result of command
    /updateevent [target_date=<val>] [day=<val>] [time=<HH:MM>] [slots=<n>]"""
    if update.message is None or update.effective_chat is None:
        _logger.error("Received /updateevent command without message or effective chat")
        return

    chat: Chat = context.bot_data.get_chat(update.effective_chat.id)

    if not context.args:
        await update.message.reply_text("Arguments are required to update an event.\n\n" + UPDATEEVENT.usage)
        return

    try:
        target_date, new_date, new_time, new_slots = _parse_args(context.args, chat.today())
    except ValueError as e:
        await update.message.reply_text(str(e))
        return

    candidates = None
    if target_date is not None:
        # If target date provided, narrow down candidates to events matching the date
        candidates = [e for e in chat.active_events if e.event_date == target_date]
    else:
        # If no target date provided, consider all active events as candidates for cancellation
        candidates = chat.active_events

    if not candidates:
        spec = f" for {target_date}" if target_date else ""
        await update.message.reply_text(f"No active event found{spec}.")
        return

    if len(candidates) > 1:
        lines = ["Multiple active events match. Be more specific using target_date=:"]
        for candidate in sorted(candidates, key=lambda c: (c.event_date, c.start_time)):
            lines.append(f"  • {candidate.event_date} {candidate.start_time.strftime('%H:%M')}")
        lines.append(f"\n{UPDATEEVENT.usage}")
        await update.message.reply_text("\n".join(lines))
        return

    # At this point we have identified a single target event to update
    target_event = candidates[0]
    update_event_data = EventData(
        new_date if new_date is not None else target_event.event_date,
        new_time if new_time is not None else target_event.start_time,
        new_slots if new_slots is not None else target_event.num_slots,
    )
    await _replace_event(update.message, context, chat, target_event, update_event_data)
