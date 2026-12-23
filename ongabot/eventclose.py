"""Close an event in the chat: stop its poll, redraw its status message and unpin the poll.

Every way an event ends goes through close_event: its date passing, /cancelevent, and
/updateevent superseding it. The caller marks the event first (see Event.mark_complete,
mark_cancelled and mark_replaced), which decides what the status message says.
"""

import logging

from telegram import Bot
from telegram.error import TelegramError

from chat import Chat
from event import Event
from utils.log import log

_logger = logging.getLogger(__name__)


@log
async def close_event(bot: Bot, chat: Chat, event: Event) -> None:
    """Stop event's poll for good, show the final state in its status message and unpin it.

    Telegram cannot reopen a stopped poll. Each step is best effort and none of them raises a
    TelegramError, so a poll someone deleted never holds up the rest.
    """
    pinned = chat.pinned_polls.get(event.poll_id)
    # Events created before poll_message_id was stored only have it through their pin.
    message_id = event.poll_message_id or (pinned.message_id if pinned else 0)
    if message_id:
        try:
            event.update_poll(await bot.stop_poll(event.chat_id, message_id))
            _logger.info("Closed poll_id=%s in chat_id=%s", event.poll_id, event.chat_id)
        except TelegramError as e:
            _logger.warning("Could not close poll_id=%s in chat_id=%s: %s", event.poll_id, event.chat_id, e)
    else:
        _logger.warning("Could not close poll_id=%s in chat_id=%s: message unknown", event.poll_id, event.chat_id)

    await event.update_status_message(bot, unverified=chat.unverified)
    if pinned:
        await chat.remove_pinned_poll(event.poll_id)
