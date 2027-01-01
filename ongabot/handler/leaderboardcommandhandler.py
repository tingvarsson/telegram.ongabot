"""This module contains the LeaderboardCommandHandler class."""

from telegram import Message, Update
from telegram.constants import ParseMode
from telegram.ext import CallbackContext, CommandHandler

from chat import Chat
from utils.commands import LEADERBOARD
from utils.dm import resolve_group
from utils.guard import requires
from utils.log import log
from utils.points import render_leaderboard_message


class LeaderboardCommandHandler(CommandHandler):
    """Handler for /leaderboard command."""

    def __init__(self) -> None:
        super().__init__(LEADERBOARD.command, callback)


async def send_leaderboard(message: Message, chat: Chat) -> None:
    """Reply to message with chat's Banger Points leaderboard, in the group or in a private chat."""
    text = render_leaderboard_message(chat)
    # A leaderboard reads as a standalone report, not an answer to the command message itself.
    await message.reply_text(text, parse_mode=ParseMode.MARKDOWN_V2, do_quote=False)


@log
@requires(LEADERBOARD.command)
async def callback(update: Update, context: CallbackContext) -> None:
    """Reply with the Banger Points leaderboard for the group, as result of /leaderboard"""
    chat = await resolve_group(update, context, LEADERBOARD.command)
    if chat is None:
        return
    await send_leaderboard(update.message, chat)
