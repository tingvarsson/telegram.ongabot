"""This module contains the Event class."""

import logging
from datetime import date, datetime, time
from typing import Collection, Dict, Optional, Set


from telegram import Bot, Poll, PollAnswer, User
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.helpers import escape_markdown

from eventdata import EventData
from utils import log
from verification import badged

_logger = logging.getLogger(__name__)

# Votes one slot needs before the event counts as a full stack: nobody is poked any more, and
# the stack is celebrated.
FULL_STACK = 5


def parse_event_date_from_poll_question(question: str) -> Optional[date]:
    """Parse the event date from a poll question produced by _create_poll_text.

    Format: "Event: <name>\nWhen: YYYY-MM-DD HH:MM"
    Returns the event date on success, None on any parse failure.
    """
    try:
        for line in question.splitlines():
            if line.startswith("When: "):
                date_str = line.removeprefix("When: ").split(" ", 1)[0]
                return date.fromisoformat(date_str)
        return None
    except (ValueError, IndexError):
        return None


class Event:
    """
    The Event object represent an event and its poll

    Args:
        chat_id: id of the chat the event belongs to
        poll: initial telegram.Poll related to the event
        data: date, start time, and slot count for this event
        poll_message_id: id of the message holding the poll

    Attributes:
        chat_id: id of the chat the event belongs to
        poll: telegram.Poll object related to the event
        poll_id: id of the poll object
        poll_answers: dict of users and their answers to the poll
        poll_message_id: id of the message holding the poll, needed to stop it; 0 for an event
            that predates it being stored
        status_message_id: id of the status message for the event, 0 while sending it has failed
        data: EventData grouping event_date, start_time, num_slots
        completed: whether the event is closed for votes, for whichever reason: its date has
            passed, or it was cancelled or replaced
        cancelled: whether the group called the event off with /cancelevent
        replaced: whether /updateevent superseded the event with a new poll. A replaced event
            has already left Chat.events, so nothing that reads history needs to check this
        user_streaks: response streak per user id - consecutive most-recent events answered
        user_played_streaks: played streak per user id - consecutive most-recent events in
            which the user picked an actual time slot; this is what the status message stars
        cs2_played: user id -> True for each linked member seen in a real CS2 match on this
            event's date. ONGAbot's own derived fact; no Leetify data is ever stored here.
        cs2_message_id: id of the CS2 results message, once posted. The sweep edits this one
            message as the night's matches come in, so it must survive a restart.
        cs2_reported: whether the CS2 results are final, so the sweep job stops updating them
        poked: whether the morning poke for this event is done - sent, or found unneeded
            (see poke.py) - so a restart never pokes twice
        stack_celebrated: whether a slot reaching FULL_STACK has been celebrated, so it is
            celebrated once per event, even when the slot drops below and climbs back
    """

    def __init__(self, chat_id: int, poll: Poll, data: EventData, poll_message_id: int = 0) -> None:
        self.chat_id = chat_id
        self.poll = poll
        self.poll_id = poll.id
        self.poll_answers: Dict[User, PollAnswer] = {}
        self.poll_message_id = poll_message_id
        self.status_message_id = 0
        self.data: EventData = data
        self.completed: bool = False
        self.cancelled: bool = False
        self.replaced: bool = False
        self.user_streaks: Dict[int, int] = {}
        self.user_played_streaks: Dict[int, int] = {}
        self.cs2_played: Dict[int, bool] = {}
        self.cs2_message_id: int = 0
        self.cs2_reported: bool = False
        self.poked: bool = False
        self.stack_celebrated: bool = False

    @property
    def event_date(self) -> date:
        """Date of this event."""
        return self.data.event_date

    @property
    def start_time(self) -> time:
        """Start time of the first poll option."""
        return self.data.start_time

    @property
    def num_slots(self) -> int:
        """Number of 40-min time slots in the poll."""
        return self.data.num_slots

    def __setstate__(self, state: dict) -> None:
        self.__dict__.update(state)
        # Set default values for any missing attributes (for backward compatibility with older persisted data)
        if not hasattr(self, "data"):
            # Try to recover the real date/time from the poll question before falling back to date.min.
            # self.poll is always present on old events (it predates EventData).
            parsed_date = parse_event_date_from_poll_question(self.poll.question)
            if parsed_date is not None:
                _logger.info(
                    "Recovered event date from poll question for poll_id=%s: date=%s",
                    self.poll_id,
                    parsed_date,
                )
                self.data = EventData(parsed_date)
            else:
                # date.min treated as already past, so that old events will be marked completed immediately on update
                # and not show up as active events
                _logger.warning(
                    "Could not parse EventData from poll question for poll_id=%s; falling back to date.min",
                    self.poll_id,
                )
                self.data = EventData(date.min)
        if not hasattr(self, "completed"):
            # Assume old events are completed, aligned with date.min, to avoid showing them as active events after
            # a bot update
            self.completed = True
        if not hasattr(self, "cancelled"):
            self.cancelled = False
        # Neither needs a branch of its own; plain defaults keep this method short.
        self.__dict__.setdefault("replaced", False)
        self.__dict__.setdefault("poll_message_id", 0)
        # Replaced by the first_voter property, which reads poll_answers.
        self.__dict__.pop("first_answer", None)
        if not hasattr(self, "user_streaks"):
            self.user_streaks = {}
        if not hasattr(self, "user_played_streaks"):
            self.user_played_streaks = {}
        if not hasattr(self, "cs2_played"):
            self.cs2_played = {}
        if not hasattr(self, "cs2_message_id"):
            # 0 means "not posted yet": the sweep sends a new message instead of editing.
            self.cs2_message_id = 0
        if not hasattr(self, "cs2_reported"):
            # Events that predate CS2 results are never swept - their matches have long since
            # fallen out of Leetify's ~4.5-month history window anyway.
            self.cs2_reported = False
        if not hasattr(self, "poked"):
            # Completed events are never poked anyway, and an open one still deserves its poke.
            self.poked = False
        if not hasattr(self, "stack_celebrated"):
            # A stack already full when the celebration shipped is not celebrated after the fact.
            self.stack_celebrated = self.has_full_stack(FULL_STACK)

    def __repr__(self) -> str:
        return str(self.__class__) + ": " + str(self.__dict__)

    @log.method
    async def send_status_message(
        self, bot: Bot, unverified: Collection[int] = (), disable_notification: bool = False
    ) -> None:
        """Send status message for the event poll. unverified user ids get the 🔞 badge.

        disable_notification sends it without a sound, for quiet hours.
        """
        chat_member_count = await bot.get_chat_member_count(self.chat_id)
        status_message = await bot.send_message(
            chat_id=self.chat_id,
            text=self._create_status_message_text(chat_member_count, unverified),
            parse_mode=ParseMode.MARKDOWN_V2,
            disable_notification=disable_notification,
        )
        self.status_message_id = status_message.message_id

    @log.method
    async def update_status_message(self, bot: Bot, unverified: Collection[int] = ()) -> None:
        """Update status message for the event poll. unverified user ids get the 🔞 badge.

        If sending the message failed when the event was created, an open event gets it now
        instead, without a sound. Never raises a TelegramError: the message is redrawn on the
        next vote anyway, and a failed edit must not stop what the caller does next.
        """
        try:
            if self.status_message_id:
                chat_member_count = await bot.get_chat_member_count(self.chat_id)
                await bot.edit_message_text(
                    chat_id=self.chat_id,
                    message_id=self.status_message_id,
                    text=self._create_status_message_text(chat_member_count, unverified),
                    parse_mode=ParseMode.MARKDOWN_V2,
                )
            elif not self.completed:
                await self.send_status_message(bot, unverified, disable_notification=True)
                _logger.info("Sent the missing status message for poll_id=%s", self.poll_id)
        except TelegramError as e:
            if "message is not modified" in str(e).lower():
                _logger.debug("Status message for poll_id=%s is already up to date", self.poll_id)
                return
            _logger.warning(
                "Failed to update status message for chat_id=%s poll_id=%s: %s", self.chat_id, self.poll_id, e
            )

    @log.method
    def mark_complete(self) -> None:
        """Mark this event as completed: its date has passed"""
        self.completed = True

    @log.method
    def mark_cancelled(self) -> None:
        """Mark this event as called off, which also closes it"""
        self.cancelled = True
        self.completed = True

    @log.method
    def mark_replaced(self) -> None:
        """Mark this event as superseded by a new poll, which also closes it"""
        self.replaced = True
        self.completed = True

    @property
    def first_voter(self) -> Optional[User]:
        """The first user in line who still has a vote on this poll, or None.

        poll_answers keeps the order of everyone's first vote, so changing a vote keeps the
        place in line, and pulling it for good passes the place on.
        """
        return next((user for user, answer in self.poll_answers.items() if answer.option_ids), None)

    @log.method
    def update_cs2_progress(self, message_id: int, played_user_ids: Set[int]) -> None:
        """Record the live CS2 results message and who has been seen playing so far.

        Called on every sweep pass that changes the message, so a bot restart mid-night
        picks up the same message to edit instead of posting a second one. The results are
        not final yet, so cs2_reported is deliberately left alone.
        """
        self.cs2_message_id = message_id
        self.cs2_played = {user_id: True for user_id in played_user_ids}
        _logger.debug(
            "Updated live CS2 results for poll_id=%s: message_id=%s, %d member(s) played so far",
            self.poll_id,
            message_id,
            len(played_user_ids),
        )

    @log.method
    def record_cs2_session(self, played_user_ids: Set[int]) -> None:
        """Record which linked members were seen playing, and mark the CS2 results as final.

        Only these derived booleans are persisted - the Leetify scoreboard behind them is
        rendered into the message and discarded.
        """
        self.cs2_played = {user_id: True for user_id in played_user_ids}
        self.cs2_reported = True
        _logger.info(
            "Recorded CS2 session for poll_id=%s: %d member(s) played",
            self.poll_id,
            len(played_user_ids),
        )

    @log.method
    def _create_status_message_text(self, chat_member_count: int, unverified: Collection[int] = ()) -> str:
        """Create formatted status message text for the event poll"""

        def mention(user: User) -> str:
            # The badge is an emoji, which needs no MarkdownV2 escaping.
            return badged(user.mention_markdown_v2(), user.id in unverified)

        if self.replaced:
            message = "*__Event replaced, vote in the new poll\\!__*\n"
        elif self.cancelled:
            message = "*__Event cancelled__*\n"
        elif self.completed:
            message = "*__Event complete\\!__*\n"
        else:
            # total minus (voters + 'me, the bot'). Voters who have left the group still count
            # as voters, hence the floor.
            no_vote_count = max(0, chat_member_count - (self.poll.total_voter_count + 1))
            message = f"*__Currently {no_vote_count} non\\-voting infidels\\!__*\n"

        first_voter = self.first_voter
        if first_voter:
            message += "\n*Honerable mention, first newb to the poll box:* "
            message += f"{mention(first_voter)}\n"

        for i, option in enumerate(self.poll.options):
            votes = escape_markdown(self._vote_count_text(i, option.voter_count), version=2)
            message += f"\n*{escape_markdown(option.text, version=2)} {votes}*"
            for user, answer in self.poll_answers.items():
                if i in answer.option_ids:
                    # The star is the played streak (consecutive events with an actual slot
                    # pick), not the response streak - showing up is what earns the star.
                    streak = self.user_played_streaks.get(user.id, 0)
                    streak_suffix = f" ★{streak}" if streak > 1 else ""
                    message += f"\n  • {mention(user)}{streak_suffix}"
            message += "\n"

        return message

    def _vote_count_text(self, option_index: int, votes: int) -> str:
        """An option's vote count: "(3/5)" for a slot short of a full stack, "(6) ✅" for a full one.

        No-op and Maybe Baby are not slots, so they get the plain count.
        """
        if option_index >= self.num_slots:
            return f"({votes})"
        return f"({votes}) ✅" if votes >= FULL_STACK else f"({votes}/{FULL_STACK})"

    def has_full_stack(self, stack_size: int) -> bool:
        """True when at least one time slot has stack_size votes or more."""
        return any(option.voter_count >= stack_size for option in self.poll.options[: self.num_slots])

    def full_stack_slot(self) -> Optional[str]:
        """The text of the first time slot with FULL_STACK votes or more, e.g. "19.10", or None."""
        for option in self.poll.options[: self.num_slots]:
            if option.voter_count >= FULL_STACK:
                return option.text
        return None

    def claim_stack_celebration(self, now: datetime) -> Optional[str]:
        """Claim the once-per-event full-stack celebration, returning the slot it is for.

        None when there is nothing to celebrate: no full slot, a closed event, one that was
        celebrated already, or one that has started - a slot filling up after the fact, say to
        keep a played streak, is no news. now is aware, in the chat's zone. Synchronous, so a
        caller claims it before its first await and two poll updates in a row can never both
        celebrate.
        """
        if self.stack_celebrated or self.completed or self.cancelled:
            return None
        if now >= datetime.combine(self.event_date, self.start_time, tzinfo=now.tzinfo):
            return None
        slot = self.full_stack_slot()
        if slot is not None:
            self.stack_celebrated = True
        return slot

    def voted_user_ids(self) -> Set[int]:
        """Ids of the users with a vote on this poll. A retracted vote does not count."""
        return {user.id for user, answer in self.poll_answers.items() if answer.option_ids}

    @log.method
    def update_poll(self, poll: Poll) -> None:
        """Update poll information"""
        self.poll = poll
        _logger.debug("%s", self)

    @log.method
    def update_answer(self, poll_answer: PollAnswer) -> None:
        """Update, or add, an answer for a specific user"""
        if poll_answer.user is None:
            _logger.warning("Attempted to update answer for user with None ID")
            return

        self.poll_answers[poll_answer.user] = poll_answer
        _logger.debug("%s", self)
