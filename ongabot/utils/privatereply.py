"""Answer a command sent in a group so that only its sender sees the answer.

Telegram calls these ephemeral commands and messages (since Bot API 10.2): a command
marked is_ephemeral in the command menu reaches the bot without showing up in the group, and the
bot can answer the same way. python-telegram-bot 22.8 has no names for the fields yet, so they are
read from and sent as api_kwargs.
"""

import logging
from typing import Any

from telegram import Message
from telegram.constants import ChatType
from telegram.error import TelegramError

_logger = logging.getLogger(__name__)


def ephemeral_id(message: Message) -> int | None:
    """The id of a message only its sender and the bot can see, or None for an ordinary message."""
    return message.api_kwargs.get("ephemeral_message_id")


async def reply_privately(message: Message, text: str, parse_mode: str | None = None) -> None:
    """Answer message so that nobody else in its chat sees the answer, or that it was asked for.

    Telegram apps that don't know ephemeral commands send them as ordinary messages. Such a
    command is deleted, which needs the Delete Messages right, and answered in the sender's
    private chat with the bot, which works once they have started one. Nothing is ever posted
    openly in the group: when no private way works, that is logged and the sender gets no answer.
    """
    if message.chat.type == ChatType.PRIVATE:
        await message.reply_text(text, parse_mode=parse_mode)
        return

    user = message.from_user
    if user is None:
        _logger.warning("No private answer in chat_id=%s: the message has no sender", message.chat_id)
        return

    message_id = ephemeral_id(message)
    if message_id is not None:
        # Both are required: who may see it, and the command it answers. Telegram accepts the
        # answer for 15 seconds after the command.
        fields: dict[str, Any] = {
            "ephemeral_message_parameters": {"receiver_user_id": user.id},
            "reply_parameters": {"ephemeral_message_id": message_id},
        }
        try:
            await message.reply_text(text, parse_mode=parse_mode, api_kwargs=fields)
            _logger.info("Answered user_id=%s in chat_id=%s, visible only to them", user.id, message.chat_id)
            return
        except TelegramError as e:
            _logger.warning(
                "Could not answer user_id=%s privately in chat_id=%s, trying their private chat: %s",
                user.id,
                message.chat_id,
                e,
            )
    else:
        try:
            await message.delete()
            _logger.info("Deleted the openly sent command of user_id=%s in chat_id=%s", user.id, message.chat_id)
        except TelegramError as e:
            _logger.warning(
                "Could not delete the openly sent command of user_id=%s in chat_id=%s: %s", user.id, message.chat_id, e
            )

    try:
        await message.get_bot().send_message(user.id, text, parse_mode=parse_mode)
        _logger.info("Answered user_id=%s from chat_id=%s in their private chat", user.id, message.chat_id)
    except TelegramError as e:
        _logger.warning(
            "Could not answer user_id=%s from chat_id=%s in their private chat: %s", user.id, message.chat_id, e
        )
