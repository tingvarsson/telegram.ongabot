"""This module contains the DeAuthorizeCommandHandler class."""

import logging

from telegram import Update
from telegram.ext import CallbackContext, CommandHandler

from utils.auth import get_bot_admins
from utils.commands import DEAUTHORIZE
from utils.guard import Need, requires
from utils.log import log

_logger = logging.getLogger(__name__)


class DeAuthorizeCommandHandler(CommandHandler):
    """Handler for /deauthorize command"""

    def __init__(self) -> None:
        super().__init__(DEAUTHORIZE.command, callback)


@log
@requires(DEAUTHORIZE.command, Need.USER)
async def callback(update: Update, context: CallbackContext) -> None:
    """Deauthorize the current chat from using the bot"""
    if update.effective_user.id not in get_bot_admins():
        await update.message.reply_text("You are not allowed to do that.")
        return

    chat_id = update.effective_chat.id
    context.bot_data.deauthorize_chat(chat_id)
    await update.message.reply_text(f"Chat {chat_id} is no longer authorized to use ONGAbot.")
    _logger.info("Chat %s deauthorized by user %s", chat_id, update.effective_user.id)
