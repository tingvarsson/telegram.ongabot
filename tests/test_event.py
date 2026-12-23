import unittest
from datetime import date, time
from unittest.mock import AsyncMock, MagicMock

from telegram import PollAnswer, User
from telegram.error import BadRequest, TelegramError

from ongabot.event import Event
from ongabot.eventdata import EventData
from tests import message_fixtures
from tests.telegram_markup import check_markdown_v2


def _make_old_state(poll_question: str, poll_id: str = "test_poll_id") -> dict:
    """Minimal pre-EventData state dict for testing Event.__setstate__."""
    poll = MagicMock()
    poll.id = poll_id
    poll.question = poll_question
    return {
        "chat_id": 1,
        "poll": poll,
        "poll_id": poll_id,
        "poll_answers": {},
        "first_answer": None,
        "status_message_id": 0,
        "completed": False,
        "cancelled": False,
        "user_streaks": {},
        # 'data' intentionally absent to trigger migration path
    }


class EventSetStateParsesDateTest(unittest.TestCase):
    def test_recovers_date_from_valid_poll_question(self):
        state = _make_old_state("Event: TOGA (with ONGA)\nWhen: 2026-06-04 18:30")
        event = Event.__new__(Event)
        event.__setstate__(state)

        self.assertEqual(event.data.event_date, date(2026, 6, 4))

    def test_falls_back_to_date_min_when_no_when_line(self):
        state = _make_old_state("Some unexpected format without When line")
        event = Event.__new__(Event)
        event.__setstate__(state)

        self.assertEqual(event.data.event_date, date.min)

    def test_falls_back_to_date_min_when_date_malformed(self):
        state = _make_old_state("Event: ONGA\nWhen: not-a-date 18:30")
        event = Event.__new__(Event)
        event.__setstate__(state)

        self.assertEqual(event.data.event_date, date.min)

    def test_recovers_date_even_when_time_is_malformed(self):
        state = _make_old_state("Event: ONGA\nWhen: 2026-06-03 99:99")
        event = Event.__new__(Event)
        event.__setstate__(state)

        self.assertEqual(event.data.event_date, date(2026, 6, 3))

    def test_existing_data_is_not_overwritten(self):
        existing_data = EventData(date(2025, 1, 1), time(20, 0), 3)
        poll = MagicMock()
        poll.id = "p1"
        poll.question = "Event: ONGA\nWhen: 2026-06-03 18:30"
        state = {
            "chat_id": 1,
            "poll": poll,
            "poll_id": "p1",
            "poll_answers": {},
            "first_answer": None,
            "status_message_id": 0,
            "completed": False,
            "cancelled": False,
            "user_streaks": {},
            "data": existing_data,
        }
        event = Event.__new__(Event)
        event.__setstate__(state)

        self.assertIs(event.data, existing_data)


class EventSetStateDefaultsTest(unittest.TestCase):
    def test_completed_defaults_to_true_when_absent(self):
        poll = MagicMock()
        poll.id = "p1"
        poll.question = "Event: ONGA\nWhen: 2026-06-03 18:30"
        state = {
            "chat_id": 1,
            "poll": poll,
            "poll_id": "p1",
            "poll_answers": {},
            "first_answer": None,
            "status_message_id": 0,
            # 'completed', 'cancelled', 'user_streaks', 'data' all absent
        }
        event = Event.__new__(Event)
        event.__setstate__(state)

        self.assertTrue(event.completed)
        self.assertFalse(event.cancelled)
        self.assertEqual(event.user_streaks, {})
        self.assertEqual(event.user_played_streaks, {})
        self.assertFalse(event.replaced)
        self.assertEqual(event.poll_message_id, 0)

    def test_user_played_streaks_defaults_to_empty_when_absent(self):
        # Events pickled before the played streak existed still carry user_streaks.
        state = _make_old_state("Event: ONGA\nWhen: 2026-06-03 18:30")
        event = Event.__new__(Event)
        event.__setstate__(state)

        self.assertEqual(event.user_played_streaks, {})

    def test_existing_user_played_streaks_is_not_overwritten(self):
        state = _make_old_state("Event: ONGA\nWhen: 2026-06-03 18:30")
        state["user_played_streaks"] = {42: 3}
        event = Event.__new__(Event)
        event.__setstate__(state)

        self.assertEqual(event.user_played_streaks, {42: 3})


def _make_event_with_answer(user: User, option_ids) -> Event:
    """Build an event whose poll has one slot option, answered by a single user."""
    poll = MagicMock()
    poll.id = "p1"
    poll.total_voter_count = 1
    poll.options = [MagicMock(text="18.30", voter_count=1)]
    event = Event(chat_id=1, poll=poll, data=EventData(date(2026, 6, 3), time(18, 30), 1))
    answer = MagicMock()
    answer.option_ids = tuple(option_ids)
    event.poll_answers = {user: answer}
    return event


def _make_event_with_joke_answer(user: User, option_index: int, num_slots: int = 1) -> Event:
    """Build an event whose poll has num_slots real options plus the two sentinel
    joke options (No-op, Maybe Baby </3), answered by a single user at option_index."""
    poll = MagicMock()
    poll.id = "p1"
    poll.total_voter_count = 1
    poll.options = [MagicMock(text=f"opt{i}", voter_count=0) for i in range(num_slots + 2)]
    event = Event(chat_id=1, poll=poll, data=EventData(date(2026, 6, 3), time(18, 30), num_slots))
    answer = MagicMock()
    answer.option_ids = (option_index,)
    event.poll_answers = {user: answer}
    return event


class EventStatusMessageJokeOptionTest(unittest.TestCase):
    """No-op/Maybe-Baby votes render like any other option in the status message - the quip
    callout lives in the chat autoresponse instead (see test_eventpollanswerhandler.py)."""

    def setUp(self):
        self.user = User(id=42, first_name="Alice", is_bot=False)

    def test_no_op_voter_shows_a_plain_mention_with_no_quip(self):
        event = _make_event_with_joke_answer(self.user, option_index=1, num_slots=1)

        message = event._create_status_message_text(5)

        self.assertIn("[Alice](tg://user?id=42)", message)
        self.assertNotIn("—", message)

    def test_maybe_baby_voter_shows_a_plain_mention_with_no_quip(self):
        event = _make_event_with_joke_answer(self.user, option_index=2, num_slots=1)

        message = event._create_status_message_text(5)

        self.assertIn("[Alice](tg://user?id=42)", message)
        self.assertNotIn("—", message)


class EventStatusMessageStarTest(unittest.TestCase):
    """The star next to a voter is their played streak, not their response streak."""

    def setUp(self):
        self.user = User(id=42, first_name="Alice", is_bot=False)

    def test_star_shows_played_streak(self):
        event = _make_event_with_answer(self.user, [0])
        event.user_streaks = {42: 7}
        event.user_played_streaks = {42: 3}

        self.assertIn("★3", event._create_status_message_text(5))

    def test_no_star_when_only_response_streak(self):
        event = _make_event_with_answer(self.user, [0])
        event.user_streaks = {42: 7}
        event.user_played_streaks = {42: 1}

        self.assertNotIn("★", event._create_status_message_text(5))


class EventStatusMessageUnverifiedBadgeTest(unittest.TestCase):
    """A member the group voted unverified gets the 🔞 badge next to their mention."""

    def setUp(self):
        self.user = User(id=42, first_name="Alice", is_bot=False)

    def test_unverified_voter_and_first_voter_get_the_badge(self):
        event = _make_event_with_answer(self.user, [0])

        message = event._create_status_message_text(5, unverified={42: "Alice"})

        self.assertEqual(message.count("🔞 [Alice](tg://user?id=42)"), 2)

    def test_verified_voter_has_no_badge(self):
        event = _make_event_with_answer(self.user, [0])

        self.assertNotIn("🔞", event._create_status_message_text(5, unverified={7: "Bob"}))


class EventFirstVoterTest(unittest.TestCase):
    def setUp(self):
        self.alice, self.bob = (User(id=i, first_name=name, is_bot=False) for i, name in ((1, "Alice"), (2, "Bob")))
        self.event = _make_event_with_answer(self.alice, [])
        self.event.poll_answers = {}

    def _vote(self, user, *option_ids):
        self.event.update_answer(PollAnswer("p1", option_ids, user, option_persistent_ids=option_ids))

    def test_nobody_without_votes(self):
        self.assertIsNone(self.event.first_voter)

    def test_changing_a_vote_keeps_the_place(self):
        self._vote(self.alice, 0)
        self._vote(self.bob, 0)
        self._vote(self.alice)
        self._vote(self.alice, 1)
        self.assertEqual(self.event.first_voter, self.alice)

    def test_a_pulled_vote_passes_the_place_on(self):
        self._vote(self.alice, 0)
        self._vote(self.bob, 0)
        self._vote(self.alice)
        self.assertEqual(self.event.first_voter, self.bob)
        self._vote(self.bob)
        self.assertIsNone(self.event.first_voter)


class EventVoteCountTest(unittest.TestCase):
    def _text(self, votes, member_count=9):
        event = message_fixtures.event(date(2026, 6, 3), [], [])
        event.completed = False
        for option, count in zip(event.poll.options, votes):
            option.voter_count = count
        event.poll.total_voter_count = max(votes)
        return check_markdown_v2(event._create_status_message_text(member_count))

    def test_slots_count_towards_a_full_stack_and_other_options_do_not(self):
        text = self._text([3, 5, 6, 5, 2])
        for expected in ("18.30 (3/5)\n", "19.10 (5) ✅\n", "19.50 (6) ✅\n", "No-op (5)\n", "Maybe Baby </3 (2)\n"):
            self.assertIn(expected, text + "\n")

    def test_the_infidel_count_is_never_negative(self):
        """Voters who left the group still count as voters."""
        self.assertIn("Currently 0 non-voting infidels", self._text([5, 0, 0, 0, 0], member_count=3))


class EventUpdateStatusMessageTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.event = _make_event_with_answer(User(id=42, first_name="Alice", is_bot=False), [0])
        self.bot = AsyncMock()
        self.bot.get_chat_member_count.return_value = 5
        self.bot.send_message.return_value = MagicMock(message_id=77)

    async def test_a_status_message_that_was_never_sent_is_sent_silently(self):
        await self.event.update_status_message(self.bot)

        self.assertEqual(self.event.status_message_id, 77)
        self.assertIs(self.bot.send_message.call_args.kwargs["disable_notification"], True)
        self.bot.edit_message_text.assert_not_awaited()

    async def test_a_closed_event_gets_no_new_status_message(self):
        self.event.mark_complete()
        await self.event.update_status_message(self.bot)
        self.bot.send_message.assert_not_awaited()

    async def test_a_failed_edit_is_logged_and_not_raised(self):
        self.event.status_message_id = 77
        self.bot.edit_message_text.side_effect = TelegramError("Flood control exceeded")
        with self.assertLogs("ongabot.event", level="WARNING"):
            await self.event.update_status_message(self.bot)

    async def test_an_unchanged_message_is_no_warning(self):
        self.event.status_message_id = 77
        self.bot.edit_message_text.side_effect = BadRequest("Message is not modified: same content")
        with self.assertNoLogs(level="WARNING"):
            await self.event.update_status_message(self.bot)


class EventSendStatusMessageTest(unittest.IsolatedAsyncioTestCase):
    async def test_passes_disable_notification_on(self):
        """A poll created in quiet hours must not have its status message ring every phone."""
        for quiet in (False, True):
            with self.subTest(quiet=quiet):
                event = _make_event_with_answer(User(id=42, first_name="Alice", is_bot=False), [0])
                bot = MagicMock()
                bot.get_chat_member_count = AsyncMock(return_value=5)
                bot.send_message = AsyncMock(return_value=MagicMock(message_id=77))

                await event.send_status_message(bot, disable_notification=quiet)

                self.assertIs(bot.send_message.call_args.kwargs["disable_notification"], quiet)
                self.assertEqual(event.status_message_id, 77)


if __name__ == "__main__":
    unittest.main()
