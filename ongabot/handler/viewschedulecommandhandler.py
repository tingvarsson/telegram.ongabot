"""This module contains the ViewScheduleCommandHandler class."""

import logging

from telegram import Update
from telegram.ext import CallbackContext, CommandHandler

from eventjob import TRIGGER_TIME
from utils.log import log

_logger = logging.getLogger(__name__)


class ViewScheduleCommandHandler(CommandHandler):
    """Handler for /viewschedule command"""

    def __init__(self) -> None:
        super().__init__("viewschedule", callback=callback)


@log
async def callback(update: Update, context: CallbackContext) -> None:
    """Show the chat's weekly schedule without touching the job queue."""
    if update.message is None or update.effective_chat is None:
        _logger.error("Received /viewschedule command without message or effective chat")
        return

    # get_chat() would create a chat just to look up its schedule.
    chat = context.bot_data.chats.get(update.effective_chat.id)
    if chat is None or chat.event_job is None:
        await update.message.reply_text("No schedule exists. Use /schedule first.")
        return

    job = chat.event_job
    await update.message.reply_text(
        f"Weekly schedule ({chat.tz})\n"
        f"Poll opens every {job.trigger_on.capitalize()} at {TRIGGER_TIME:%H:%M}\n"
        f"First event slot: {job.event_day.capitalize()} at {job.start_time:%H:%M}\n"
        f"Slots: {job.num_slots}"
    )
