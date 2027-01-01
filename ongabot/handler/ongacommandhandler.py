"""This module contains the OngaCommandHandler class."""

from pathlib import Path

from telegram import Update
from telegram.ext import CallbackContext, CommandHandler

from utils.commands import ONGA
from utils.guard import requires
from utils.log import log

_ONGA_JPG = Path(__file__).parent.parent / "onga.jpg"


class OngaCommandHandler(CommandHandler):
    """Handler for /onga command"""

    def __init__(self) -> None:
        super().__init__(ONGA.command, callback=callback)


@log
@requires(ONGA.command)
async def callback(update: Update, _: CallbackContext) -> None:
    """Print the image of the one when the true word of /onga is spoken"""
    with open(_ONGA_JPG, "rb") as photo:
        await update.message.reply_photo(photo, "All are naked in front of the ONE!")
