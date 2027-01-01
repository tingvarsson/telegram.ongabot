"""This module contains the UnLinkSteamCommandHandler class."""

import logging

from telegram import Update
from telegram.ext import CallbackContext, CommandHandler

from utils.commands import UNLINKSTEAM
from utils.guard import Need, requires
from utils.log import log

_logger = logging.getLogger(__name__)


class UnLinkSteamCommandHandler(CommandHandler):
    """Handler for /unlinksteam command."""

    def __init__(self) -> None:
        super().__init__(UNLINKSTEAM.command, callback)


@log
@requires(UNLINKSTEAM.command, Need.USER, Need.USER_DATA)
async def callback(update: Update, context: CallbackContext) -> None:
    """Unlink the calling user's Steam account."""
    was_linked = context.user_data.steam64_id is not None
    context.user_data.set_steam64_id(None)
    _logger.info("Unlinked user_id=%s (was_linked=%s)", update.effective_user.id, was_linked)

    if was_linked:
        await update.message.reply_text("Steam account unlinked. Your CS2 games will no longer be shown.")
    else:
        await update.message.reply_text("You don't have a Steam account linked.")
