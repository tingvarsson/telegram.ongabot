"""This module contains the NewEventCommandHandler class."""

import logging
from datetime import date

from telegram import Update
from telegram.ext import CallbackContext, CommandHandler

from eventcreator import create_event
from eventdata import DEFAULT_EVENT_DAY, EventData
from utils import helper
from utils.commands import NEWEVENT
from utils.log import log

_logger = logging.getLogger(__name__)

# force was needed to replace a cancelled event. It does nothing now, but is still accepted so
# an old habit does not get an error.
_ALLOWED_ARGS = {"day", "time", "slots", "force"}


class NewEventCommandHandler(CommandHandler):
    """Handler for /newevent command"""

    def __init__(self) -> None:
        super().__init__(NEWEVENT.command, callback)


def _parse_args(args: list, today: date) -> EventData:
    """Parse named args for /newevent. Raises ValueError with usage on invalid input.

    today is the chat's local date, which the default day and weekday names count from.
    """
    event_data = EventData(helper.get_upcoming_date(today, DEFAULT_EVENT_DAY))

    named = helper.parse_named_args(args, _ALLOWED_ARGS)
    if "day" in named:
        event_data.event_date = helper.parse_date(named["day"], today)
    if "time" in named:
        event_data.start_time = helper.parse_time(named["time"])
    if "slots" in named:
        event_data.num_slots = helper.parse_num_slots(named["slots"])

    return event_data


@log
async def callback(update: Update, context: CallbackContext) -> None:
    """Create a poll as result of command /newevent [day=<val>] [time=<HH:MM>] [slots=<n>]"""
    if update.message is None or update.effective_chat is None:
        _logger.error("Received /newevent command without message or effective chat")
        return

    today = context.bot_data.get_chat(update.effective_chat.id).today()
    try:
        event_data = _parse_args(context.args or [], today)
    except ValueError as e:
        await update.message.reply_text(f"{e}\n\n{NEWEVENT.usage}")
        return

    await create_event(context, update.effective_chat.id, event_data, take_cancelled_date=True)
