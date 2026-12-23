"""Close an event in the chat: stop its poll, redraw its status message and unpin the poll.

Every way an event ends goes through close_event: its date passing, /cancelevent, and
/updateevent superseding it. The caller passes how to mark the event (Event.mark_complete,
mark_cancelled or mark_replaced), which decides what the status message says.
"""

import logging
from typing import Callable

from telegram import Bot
from telegram.error import TelegramError

from chat import Chat
from event import Event
from utils.log import log

_logger = logging.getLogger(__name__)


@log
async def close_event(bot: Bot, chat: Chat, event: Event, mark: Callable[[], None]) -> bool:
    """Stop event's poll for good, mark it, show that in its status message and unpin the poll.

    The poll is stopped before mark is called: votes on a marked event are ignored, so the ones
    that arrive while the poll is being stopped still count. Returns whether the poll was stopped.
    Telegram cannot reopen a stopped poll. Each step is best effort and none of them raises a
    TelegramError, so a poll someone deleted never holds up the rest.
    """
    pinned = chat.pinned_polls.get(event.poll_id)
    # Events created before poll_message_id was stored only have it through their pin.
    message_id = event.poll_message_id or (pinned.message_id if pinned else 0)
    stopped = False
    if message_id:
        try:
            event.update_poll(await bot.stop_poll(event.chat_id, message_id))
            stopped = True
            _logger.info("Closed poll_id=%s in chat_id=%s", event.poll_id, event.chat_id)
        except TelegramError as e:
            _logger.warning("Could not close poll_id=%s in chat_id=%s: %s", event.poll_id, event.chat_id, e)
    else:
        _logger.warning("Could not close poll_id=%s in chat_id=%s: message unknown", event.poll_id, event.chat_id)

    mark()
    await event.update_status_message(bot, unverified=chat.unverified)
    if pinned:
        await chat.remove_pinned_poll(event.poll_id)
    return stopped
