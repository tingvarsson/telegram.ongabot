"""This module contains the BotData class."""

import logging
from typing import Callable, Dict, Optional, Set

from telegram.ext import JobQueue

from chat import Chat
from event import Event
from utils import clock, log

_logger = logging.getLogger(__name__)


class BotData:
    """
    The BotData object represent all persistent data stored for the bot

    Attributes:
        chats: Dict of Chat objects indexed by chat_id
        authorized_chats: Set of chat IDs allowed to use the bot
        last_known_version: Version string of the last bot startup, used to detect upgrades
        cs2_patchnotes_subscribers: Set of chat IDs that opted in to CS2 patch notes
        cs2_patchnotes_seen_gids: Steam news gids of every CS2 patch note already seen, or
            None until the first successful poll has recorded the feed
    """

    def __init__(self) -> None:
        self.chats: Dict[int, Chat] = {}
        self.authorized_chats: Set[int] = set()
        self.last_known_version: str | None = None
        self.cs2_patchnotes_subscribers: Set[int] = set()
        # None, not empty: an empty set would make the first poll announce the whole feed.
        # The set only ever grows - a few hundred short ids over years - so a post that drops
        # out of Steam's page and later reappears is never announced twice.
        self.cs2_patchnotes_seen_gids: Optional[Set[str]] = None

    def __setstate__(self, state: Dict) -> None:
        self.__dict__.update(state)
        # Set default values for any missing attributes (for backward compatibility with older persisted data)
        if not hasattr(self, "authorized_chats"):
            # Old chats are not authorized by default, to avoid accidentally authorizing all existing chats
            # when deploying the bot with persistence for the first time
            self.authorized_chats = set()
        if not hasattr(self, "last_known_version"):
            # Deployments predating version tracking are seeded with the known starting
            # point (1.2.0, the release in which tracking shipped) instead of None, so
            # the next real release announces the delta rather than recording silently.
            self.last_known_version = "1.2.0"
        if not hasattr(self, "cs2_patchnotes_subscribers"):
            self.cs2_patchnotes_subscribers = set()
        if not hasattr(self, "cs2_patchnotes_seen_gids"):
            # Unprimed, so the first poll after the upgrade records the feed silently instead
            # of announcing every patch note Steam still lists.
            self.cs2_patchnotes_seen_gids = None

    def __repr__(self) -> str:
        return str(self.__class__) + ": " + str(self.__dict__)

    @log.method
    def get_chat(self, chat_id: int) -> Chat:
        """Get a Chat from BotData, and if it doesnt exist create it"""
        chat = self.chats.get(chat_id)
        if not chat:
            # Create a Chat object for chat_id if not found
            chat = Chat(chat_id)
            self.chats.update({chat_id: chat})

        return chat

    def is_quiet(self, chat_id: int) -> bool:
        """Whether it is quiet hours in chat_id, read in the bot default zone for an unknown chat.

        Unlike get_chat, never creates a Chat: broadcasts look this up for every recipient.
        """
        chat = self.chats.get(chat_id)
        if chat is not None:
            return chat.is_quiet()
        return clock.is_quiet(clock.now(clock.bot_timezone()))

    @log.method
    def get_event(self, poll_id: str) -> Optional[Event]:
        """Get an event from BotData"""
        for chat in self.chats.values():
            event = chat.get_event_by_poll_id(poll_id)
            if event:
                return event

        # Votes on /unverify and /verify polls reach the event poll handlers too; not an error.
        if self.is_verification_poll(poll_id):
            _logger.debug("poll_id=%s is a verification vote, not an event", poll_id)
            return None
        if any(poll_id in chat.replaced_polls for chat in self.chats.values()):
            _logger.debug("poll_id=%s belongs to an event that was replaced", poll_id)
            return None
        _logger.error("Event with poll_id=%s doesn't exist in BotData!", poll_id)
        return None

    def is_verification_poll(self, poll_id: str) -> bool:
        """Return True if poll_id belongs to an open or recently closed /unverify or /verify vote"""
        return any(chat.has_verification_poll(poll_id) for chat in self.chats.values())

    @log.method
    def is_authorized(self, chat_id: int) -> bool:
        """Return True if the chat is authorized to use the bot"""
        return chat_id in self.authorized_chats

    @log.method
    def authorize_chat(self, chat_id: int) -> None:
        """Add a chat to the set of authorized chats"""
        self.authorized_chats.add(chat_id)
        _logger.info("Authorized chat_id=%s", chat_id)

    @log.method
    def deauthorize_chat(self, chat_id: int) -> None:
        """Remove a chat from the set of authorized chats, and from everything it opted in to"""
        self.authorized_chats.discard(chat_id)
        # A deauthorized chat cannot run /cs2patches off any more, so it must not keep getting
        # patch notes; re-authorizing it needs /cs2patches on again.
        self.unsubscribe_from_cs2_patchnotes(chat_id)
        _logger.info("Deauthorized chat_id=%s", chat_id)

    @log.method
    def is_subscribed_to_cs2_patchnotes(self, chat_id: int) -> bool:
        """Return True if the chat opted in to CS2 patch-note announcements"""
        return chat_id in self.cs2_patchnotes_subscribers

    @log.method
    def subscribe_to_cs2_patchnotes(self, chat_id: int) -> None:
        """Opt a chat in to CS2 patch-note announcements"""
        self.cs2_patchnotes_subscribers.add(chat_id)
        _logger.info("Subscribed chat_id=%s to CS2 patch notes", chat_id)

    @log.method
    def unsubscribe_from_cs2_patchnotes(self, chat_id: int) -> None:
        """Opt a chat out of CS2 patch-note announcements"""
        self.cs2_patchnotes_subscribers.discard(chat_id)
        _logger.info("Unsubscribed chat_id=%s from CS2 patch notes", chat_id)

    @log.method
    def schedule_all_event_jobs(self, job_queue: JobQueue, callback: Callable) -> None:
        """Schedule all event jobs, in all chats"""
        for chat in self.chats.values():
            chat.schedule_event_job(job_queue, callback)
