"""This module contains the AuthorizationHandler class."""

import logging

from telegram import Update
from telegram.constants import ChatType
from telegram.error import TelegramError
from telegram.ext import ApplicationHandlerStop, CallbackContext, TypeHandler

from utils.auth import get_bot_admins
from utils.commands import PRIVATE_COMMAND_NAMES, PRIVATE_COMMANDS
from utils.dm import DM_PICK_PREFIX
from utils.log import log
from utils.privatereply import ephemeral_id, reply_privately
from utils.statistics import CALLBACK_DATA_PREFIX as STATS_SORT_PREFIX
from utils.updatesummary import command_of, update_kind

_logger = logging.getLogger(__name__)

NOT_ENABLED = "This bot is not enabled for this chat. Contact the bot administrator."

PRIVATE_CHAT_HINT = "In a private chat I answer these, about your group, without posting in it:\n" + " ".join(
    f"/{cmd.command}" for cmd in PRIVATE_COMMANDS
)

# Inline buttons a private chat may tap. Their handlers check that the tapper may still read
# the group the button is about, so the gate does not have to.
_PRIVATE_CALLBACK_PREFIXES = {DM_PICK_PREFIX, STATS_SORT_PREFIX}


class AuthorizationHandler(TypeHandler):
    """Handler that gates all updates to authorized chats only."""

    def __init__(self) -> None:
        super().__init__(Update, callback)


def _allowed_in_private_chat(update: Update) -> bool:
    """True for the updates an unauthorized private chat may send: private commands and their buttons."""
    query = update.callback_query
    if query is not None:
        return query.data is not None and query.data.split(":", 1)[0] in _PRIVATE_CALLBACK_PREFIXES
    command = command_of(update)
    return command is not None and command.removeprefix("/") in PRIVATE_COMMAND_NAMES


@log
async def callback(update: Update, context: CallbackContext) -> None:
    """Block updates from chats that are not authorized."""
    chat = update.effective_chat
    if chat is None:
        return  # PollAnswer updates carry no chat; let them through

    # Allow bot admins to run /authorize and /deauthorize in any chat
    if command_of(update) in ("/authorize", "/deauthorize"):
        if update.effective_user and update.effective_user.id in get_bot_admins():
            return

    if context.bot_data.is_authorized(chat.id):
        return

    private = chat.type == ChatType.PRIVATE
    if private and _allowed_in_private_chat(update):
        return

    # Names what was blocked itself: UpdateLoggingHandler summarizes plain messages only at DEBUG.
    _logger.info(
        "Blocked update %s (%s) from unauthorized chat_id=%s (%s)",
        update.update_id,
        command_of(update) or update_kind(update),
        chat.id,
        chat.type,
    )
    msg = update.effective_message
    if msg and ephemeral_id(msg) is not None:
        # The group didn't see the command, so it must not see the refusal either.
        await reply_privately(msg, NOT_ENABLED)
    elif msg:
        # Only ApplicationHandlerStop keeps the update from the command handlers. Any other error
        # raised here is logged and the update carries on, so a failed reply must not get out.
        try:
            await msg.reply_text(PRIVATE_CHAT_HINT if private else NOT_ENABLED)
        except TelegramError as e:
            _logger.warning("Could not tell chat_id=%s that update %s was blocked: %s", chat.id, update.update_id, e)
    raise ApplicationHandlerStop()
