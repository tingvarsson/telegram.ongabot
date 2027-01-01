"""Poll Steam for CS2 patch notes and announce new ones to the chats that subscribed.

/cs2patches turns the subscription on and off; the entry module schedules the polling job at
startup.
"""

import datetime
import logging
import os
from typing import List

from telegram import Bot
from telegram.error import ChatMigrated, Forbidden, TelegramError
from telegram.ext import CallbackContext

from botdata import BotData
from cs2.patchnotesformat import render_patch_notes_html
from cs2.steamnews import SteamNewsItem
from cs2.steamnews import get_client as get_steam_news_client
from utils import log
from utils.htmlblocks import send_html_with_fallback

logger = logging.getLogger(__name__)

DEFAULT_CS2_PATCHNOTES_POLL_MINUTES = 20


def cs2_patchnotes_poll_interval() -> datetime.timedelta:
    """How often to poll Steam for new CS2 patch notes.

    CS2_PATCHNOTES_POLL_MINUTES overrides the default. Read once, when the job is registered
    at startup, so a change needs a restart - the interval of a running repeating job cannot
    change under it.
    """
    default = datetime.timedelta(minutes=DEFAULT_CS2_PATCHNOTES_POLL_MINUTES)
    raw = os.getenv("CS2_PATCHNOTES_POLL_MINUTES")
    if not raw:
        return default
    try:
        minutes = int(raw)
    except ValueError:
        minutes = 0
    if minutes <= 0:
        logger.warning("Ignoring malformed CS2_PATCHNOTES_POLL_MINUTES=%r; using %s", raw, default)
        return default
    return datetime.timedelta(minutes=minutes)


async def _announce_cs2_patch_notes(
    bot: Bot, bot_data: BotData, items: List[SteamNewsItem], chat_ids: List[int]
) -> None:
    """Send CS2 patch notes, in the order given, to each of chat_ids.

    A chat the bot can no longer post to - removed, blocked, or migrated to a supergroup under
    a new id - is unsubscribed rather than failing on every patch from now on.
    """
    messages = render_patch_notes_html(items)
    for chat_id in chat_ids:
        # Valve ships at any hour, often in the European night.
        quiet = bot_data.is_quiet(chat_id)
        try:
            for message in messages:
                await send_html_with_fallback(bot, chat_id, message, disable_notification=quiet)
            logger.info(
                "Sent %d CS2 patch note(s) to chat_id=%s (%d message(s), silent=%s)",
                len(items),
                chat_id,
                len(messages),
                quiet,
            )
        except (Forbidden, ChatMigrated) as e:
            logger.warning("Unsubscribing chat_id=%s from CS2 patch notes, bot can no longer post: %s", chat_id, e)
            bot_data.unsubscribe_from_cs2_patchnotes(chat_id)
        except TelegramError as e:
            logger.error("Failed to send CS2 patch notes to chat_id=%s: %s", chat_id, e)


@log.log
async def cs2_patchnotes_sweep_callback(context: CallbackContext) -> None:
    """Poll Steam for CS2 patch notes and announce any not seen before to subscribed chats.

    The first successful poll only records what Steam lists, so neither a fresh deployment
    nor an upgrade floods the chats with weeks of old patches. After that, patches that
    appeared since the last poll are announced oldest first. An unreachable feed changes
    nothing and is retried on the next poll.
    """
    bot_data: BotData = context.bot_data
    items = await get_steam_news_client().get_cs2_patch_notes()
    if items is None:
        return

    seen = bot_data.cs2_patchnotes_seen_gids
    if seen is None:
        # An empty feed is left unprimed: priming on it would make the next real fetch
        # announce everything.
        if items:
            bot_data.cs2_patchnotes_seen_gids = {item.gid for item in items}
            logger.info("Started tracking CS2 patch notes: %d already published, none announced", len(items))
        return

    # gid is only an identity; Steam's publish date is what orders patches.
    new_items = sorted((item for item in items if item.gid not in seen), key=lambda item: item.date)
    if not new_items:
        logger.debug("No new CS2 patch notes among %d listed", len(items))
        return

    logger.info("Found %d new CS2 patch note(s): %s", len(new_items), [item.gid for item in new_items])
    # Marking the patches seen and fixing who receives them happen together, with no await in
    # between, so /cs2patches on can tell from `seen` alone whether this broadcast includes its
    # chat: a chat that subscribes after this point is not in `recipients`, and finds the
    # patch already in `seen` - which is how its own command knows to post it.
    seen.update(item.gid for item in new_items)
    recipients = list(bot_data.cs2_patchnotes_subscribers)
    if recipients:
        await _announce_cs2_patch_notes(context.bot, bot_data, new_items, recipients)
