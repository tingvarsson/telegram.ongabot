"""This module contains the HelpCommandHandler class."""

from telegram import Update
from telegram.ext import CallbackContext, CommandHandler

from utils import helper
from utils.commands import HELP
from utils.dm import private_commands_only
from utils.guard import requires
from utils.log import log


class HelpCommandHandler(CommandHandler):
    """Handler for /help command"""

    def __init__(self) -> None:
        super().__init__(HELP.command, callback)


@log
@requires(HELP.command)
async def callback(update: Update, context: CallbackContext) -> None:
    """Print the help text for a /start or /help command"""
    await update.message.reply_text(helper.create_help_text(private=private_commands_only(update, context)))
