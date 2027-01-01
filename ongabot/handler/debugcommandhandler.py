"""This module contains the DebugCommandHandler class."""

import logging

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import CallbackContext, CommandHandler

from chat import Chat
from debug import describe_database, jobs_of_chat, render_debug_message
from utils.auth import get_bot_admins
from utils.commands import DEBUG
from utils.guard import Need, requires
from utils.log import log
from utils.privatereply import reply_privately

_logger = logging.getLogger(__name__)


class DebugCommandHandler(CommandHandler):
    """Handler for /debug command"""

    def __init__(self) -> None:
        super().__init__(DEBUG.command, callback)


@log
@requires(DEBUG.command, Need.USER, Need.JOB_QUEUE)
async def callback(update: Update, context: CallbackContext) -> None:
    """Show a bot admin, and nobody else, what is stored and scheduled for the chat, without changing it"""
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    if user_id not in get_bot_admins():
        _logger.info("Refused /debug from user_id=%s in chat_id=%s: not a bot admin", user_id, chat_id)
        await reply_privately(update.message, "You are not allowed to do that.")
        return

    # Not get_chat, which stores a new Chat for an unknown id: /debug must not change anything.
    chat = context.bot_data.chats.get(chat_id)
    if chat is None:
        _logger.info("Nothing stored for chat_id=%s; /debug shows it as empty", chat_id)
        chat = Chat(chat_id)

    jobs = jobs_of_chat(context.job_queue, chat_id)
    await reply_privately(
        update.message, render_debug_message(chat, jobs, describe_database()), parse_mode=ParseMode.MARKDOWN_V2
    )
    _logger.info(
        "/debug from user_id=%s in chat_id=%s: schedule=%s, open events=%d, pending jobs=%d",
        user_id,
        chat_id,
        chat.event_job is not None,
        len(chat.active_events),
        len(jobs),
    )
