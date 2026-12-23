import importlib
import unittest
from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

from ongabot.handler.eventpollanswerhandler import RETRACTION_REPLY_DELAY, callback, retraction_reply_callback
from ongabot.userdata import UserData


class EventPollAnswerCallbackNoneEventTest(unittest.IsolatedAsyncioTestCase):
    async def test_returns_early_when_event_is_none(self):
        update = MagicMock()
        update.poll_answer.poll_id = "unknown_poll_id"
        update.poll_answer.user = MagicMock()
        context = MagicMock()
        context.bot_data.get_event.return_value = None

        await callback(update, context)

        context.bot_data.get_event.assert_called_once_with("unknown_poll_id")
        context.bot.send_message.assert_not_called()


def _make_event_mock(poll_id: str, event_date: date, num_slots: int = 5):
    """Build an event mock with poll_id, event_date and num_slots set explicitly.

    num_slots must be a real int: the played streak compares option ids against it.
    """
    e = MagicMock()
    e.poll_id = poll_id
    e.event_date = event_date
    e.cancelled = False
    e.num_slots = num_slots
    return e


def _make_context(user_data, event, chat_events=None):
    """Build a minimal context mock for streak-related callback tests.

    chat_events: Dict[date, event_mock] — matches the new date-keyed structure.
    """
    context = MagicMock()
    context.user_data = user_data
    context.bot.send_message = AsyncMock()

    event.update_status_message = AsyncMock()
    context.bot_data.get_event.return_value = event

    chat = MagicMock()
    chat.chat_id = event.chat_id
    chat.events = chat_events or {}
    chat.unverified = {}
    chat.is_unverified.return_value = False
    chat.is_quiet.return_value = False
    context.bot_data.get_chat.return_value = chat

    return context


def _patch_randomness(test: unittest.TestCase) -> None:
    """Swap the random banter for its pool name and the random headline for a template that
    shows what it was filled in with. The handler imports quips as a top-level module
    (pythonpath is ongabot/)."""
    for target, fake in (
        ("quips.next_banter", lambda kind: f"<{kind.name}>"),
        ("quips.next_headline", lambda path: "<{name}|{previous}|{new}>"),
    ):
        patcher = patch(target, side_effect=fake)
        test.addCleanup(patcher.stop)
        patcher.start()


class EventPollAnswerStreakTest(unittest.IsolatedAsyncioTestCase):
    def _make_update(self, poll_id, user_id, option_ids=(0,)):
        update = MagicMock()
        update.poll_answer.poll_id = poll_id
        update.poll_answer.option_ids = option_ids
        update.poll_answer.user.id = user_id
        update.poll_answer.user.name = "Alice"
        return update

    def _make_event(self, chat_id=1, num_slots=5):
        event = MagicMock()
        event.completed = False
        event.chat_id = chat_id
        event.num_slots = num_slots
        event.user_streaks = {}
        event.user_played_streaks = {}
        return event

    async def test_streak_stored_on_event_after_vote(self):
        user_data = UserData()
        event = self._make_event()

        prev_event = _make_event_mock("prev", date(2026, 1, 1))
        cur_event = _make_event_mock("poll1", date(2026, 1, 8))

        chat_events = {date(2026, 1, 1): prev_event, date(2026, 1, 8): cur_event}
        context = _make_context(user_data, event, chat_events)

        # Pre-seed a previous vote so streak should be 2
        user_data.set_poll_answer("prev", (0,))

        update = self._make_update("poll1", user_id=42)
        await callback(update, context)

        self.assertEqual(event.user_streaks[42], 2)

    async def test_streak_not_updated_on_retraction(self):
        user_data = UserData()
        event = self._make_event()
        cur_event = _make_event_mock("poll1", date(2026, 1, 8))
        context = _make_context(user_data, event, {date(2026, 1, 8): cur_event})

        update = self._make_update("poll1", user_id=42, option_ids=())
        await callback(update, context)

        self.assertNotIn(42, event.user_streaks)

    async def test_first_event_vote_gives_streak_one(self):
        user_data = UserData()
        event = self._make_event()
        cur_event = _make_event_mock("poll1", date(2026, 1, 8))
        context = _make_context(user_data, event, {date(2026, 1, 8): cur_event})

        update = self._make_update("poll1", user_id=7)
        await callback(update, context)

        self.assertEqual(event.user_streaks[7], 1)

    async def test_status_message_updated_after_streak_stored(self):
        """update_status_message is called after user_streaks is populated."""
        user_data = UserData()
        event = self._make_event()
        cur_event = _make_event_mock("poll1", date(2026, 1, 8))
        context = _make_context(user_data, event, {date(2026, 1, 8): cur_event})

        streaks_at_call_time = {}

        async def capture_streaks(bot, **_kwargs):
            streaks_at_call_time.update(event.user_streaks)

        event.update_status_message = capture_streaks

        update = self._make_update("poll1", user_id=5)
        await callback(update, context)

        self.assertIn(5, streaks_at_call_time)

    async def test_streak_unaffected_by_cancelled_event_in_chat(self):
        # User voted in p_prev and p_cur; p_cancelled sits between them but is cancelled.
        # Cancelled events are excluded from poll_id_to_date, so streak should be 2, not 0.
        user_data = UserData()
        user_data.set_poll_answer("p_prev", (0,))

        event = self._make_event()

        prev_event = _make_event_mock("p_prev", date(2026, 1, 1))
        prev_event.cancelled = False

        cancelled_event = _make_event_mock("p_cancelled", date(2026, 1, 8))
        cancelled_event.cancelled = True

        cur_event = _make_event_mock("poll1", date(2026, 1, 15))
        cur_event.cancelled = False

        chat_events = {
            date(2026, 1, 1): prev_event,
            date(2026, 1, 8): cancelled_event,
            date(2026, 1, 15): cur_event,
        }
        context = _make_context(user_data, event, chat_events)

        update = self._make_update("poll1", user_id=42)
        await callback(update, context)

        self.assertEqual(event.user_streaks[42], 2)


class EventPollAnswerPlayedStreakTest(unittest.IsolatedAsyncioTestCase):
    """The played streak is stored alongside the response streak, counting slot picks only."""

    def _make_update(self, poll_id, user_id, option_ids=(0,)):
        update = MagicMock()
        update.poll_answer.poll_id = poll_id
        update.poll_answer.option_ids = option_ids
        update.poll_answer.user.id = user_id
        update.poll_answer.user.name = "Alice"
        return update

    def _make_event(self, chat_id=1, num_slots=5):
        event = MagicMock()
        event.completed = False
        event.chat_id = chat_id
        event.num_slots = num_slots
        event.user_streaks = {}
        event.user_played_streaks = {}
        return event

    async def test_played_streak_stored_on_event_after_slot_vote(self):
        user_data = UserData()
        user_data.set_poll_answer("prev", (0,))
        event = self._make_event()

        chat_events = {
            date(2026, 1, 1): _make_event_mock("prev", date(2026, 1, 1)),
            date(2026, 1, 8): _make_event_mock("poll1", date(2026, 1, 8)),
        }
        context = _make_context(user_data, event, chat_events)

        await callback(self._make_update("poll1", user_id=42), context)

        self.assertEqual(event.user_played_streaks[42], 2)

    async def test_no_op_vote_gives_played_streak_zero_but_keeps_response_streak(self):
        user_data = UserData()
        user_data.set_poll_answer("prev", (0,))
        event = self._make_event()

        chat_events = {
            date(2026, 1, 1): _make_event_mock("prev", date(2026, 1, 1)),
            date(2026, 1, 8): _make_event_mock("poll1", date(2026, 1, 8)),
        }
        context = _make_context(user_data, event, chat_events)

        # 5 slots means option id 5 is No-op: a response, but not a slot pick
        await callback(self._make_update("poll1", user_id=42, option_ids=(5,)), context)

        self.assertEqual(event.user_played_streaks[42], 0)
        self.assertEqual(event.user_streaks[42], 2)

    async def test_played_streak_not_updated_on_retraction(self):
        user_data = UserData()
        event = self._make_event()
        context = _make_context(user_data, event, {date(2026, 1, 8): _make_event_mock("poll1", date(2026, 1, 8))})

        await callback(self._make_update("poll1", user_id=42, option_ids=()), context)

        self.assertNotIn(42, event.user_played_streaks)

    async def test_played_streak_respects_per_event_num_slots(self):
        # prev had 3 slots, so the user's option 3 there was No-op, breaking the played streak.
        user_data = UserData()
        user_data.set_poll_answer("prev", (3,))
        event = self._make_event()

        chat_events = {
            date(2026, 1, 1): _make_event_mock("prev", date(2026, 1, 1), num_slots=3),
            date(2026, 1, 8): _make_event_mock("poll1", date(2026, 1, 8), num_slots=5),
        }
        context = _make_context(user_data, event, chat_events)

        await callback(self._make_update("poll1", user_id=42, option_ids=(3,)), context)

        self.assertEqual(event.user_played_streaks[42], 1)
        self.assertEqual(event.user_streaks[42], 2)

    async def test_status_message_updated_after_played_streak_stored(self):
        user_data = UserData()
        event = self._make_event()
        context = _make_context(user_data, event, {date(2026, 1, 8): _make_event_mock("poll1", date(2026, 1, 8))})

        played_at_call_time = {}

        async def capture_played_streaks(bot, **_kwargs):
            played_at_call_time.update(event.user_played_streaks)

        event.update_status_message = capture_played_streaks

        await callback(self._make_update("poll1", user_id=5), context)

        self.assertIn(5, played_at_call_time)


class EventPollAnswerReplyTest(unittest.IsolatedAsyncioTestCase):
    """Every vote gets a chat reply saying what happened (first answer or a change, from what to
    what), plus banter for that exact path, and game votes are judged on how many slots they
    pick. See quips.build_vote_reply for the matrix."""

    def setUp(self):
        _patch_randomness(self)

    def _make_update(self, poll_id, user_id, option_ids, user_name="Alice"):
        update = MagicMock()
        update.poll_answer.poll_id = poll_id
        update.poll_answer.option_ids = option_ids
        update.poll_answer.user.id = user_id
        update.poll_answer.user.name = user_name
        return update

    def _make_event(self, chat_id=1, num_slots=5):
        event = MagicMock()
        event.completed = False
        event.chat_id = chat_id
        event.num_slots = num_slots
        event.user_streaks = {}
        event.user_played_streaks = {}
        return event

    def _context(self, user_data, event):
        return _make_context(user_data, event, {date(2026, 1, 8): _make_event_mock("poll1", date(2026, 1, 8))})

    def _sent(self, context):
        return [c.args[1] for c in context.bot.send_message.call_args_list]

    async def test_first_vote_for_some_slots_is_shamed(self):
        user_data, event = UserData(), self._make_event()
        context = self._context(user_data, event)

        # A slot plus Maybe Baby still only picks 1 of the 5 slots.
        await callback(self._make_update("poll1", 42, (0, 6)), context)

        context.bot.send_message.assert_called_once_with(
            event.chat_id, "🤨 Alice votes 1 of 5 slots\n— <SOME_SLOTS>", disable_notification=False
        )

    async def test_first_vote_for_every_slot_is_praised(self):
        user_data, event = UserData(), self._make_event()
        context = self._context(user_data, event)

        await callback(self._make_update("poll1", 42, (0, 1, 2, 3, 4)), context)

        context.bot.send_message.assert_called_once_with(
            event.chat_id, "👑 Alice votes ALL 5 slots!\n— <ALL_SLOTS>", disable_notification=False
        )

    async def test_first_game_vote_on_a_single_slot_poll_gets_the_classic_praise(self):
        user_data, event = UserData(), self._make_event(num_slots=1)
        context = self._context(user_data, event)

        await callback(self._make_update("poll1", 42, (0,)), context)

        context.bot.send_message.assert_called_once_with(
            event.chat_id, "🎉 Wow Alice, what a great job answering that poll!", disable_notification=False
        )

    async def test_vote_in_quiet_hours_is_answered_silently(self):
        user_data, event = UserData(), self._make_event()
        context = self._context(user_data, event)
        context.bot_data.get_chat.return_value.is_quiet.return_value = True

        await callback(self._make_update("poll1", 42, (0,)), context)

        self.assertIs(context.bot.send_message.call_args.kwargs["disable_notification"], True)

    async def test_first_no_op_vote(self):
        user_data, event = UserData(), self._make_event()
        context = self._context(user_data, event)

        # 5 slots means option id 5 is No-op.
        await callback(self._make_update("poll1", 42, (5,)), context)

        context.bot.send_message.assert_called_once_with(
            event.chat_id, "<Alice||No-op>\n— <FIRST_NO_OP>", disable_notification=False
        )

    async def test_first_maybe_vote(self):
        user_data, event = UserData(), self._make_event()
        context = self._context(user_data, event)

        # 5 slots means option id 6 is Maybe Baby.
        await callback(self._make_update("poll1", 42, (6,)), context)

        context.bot.send_message.assert_called_once_with(
            event.chat_id, "<Alice||Maybe>\n— <FIRST_MAYBE>", disable_notification=False
        )

    async def test_slot_to_slot_change_gets_the_suspicious_line(self):
        user_data, event = UserData(), self._make_event()
        user_data.set_poll_answer("poll1", (0,))
        context = self._context(user_data, event)

        await callback(self._make_update("poll1", 42, (1,)), context)

        context.bot.send_message.assert_called_once_with(
            event.chat_id, "🕵️ Hmm, suspicious... Alice changed their vote", disable_notification=False
        )

    async def test_adding_the_remaining_slots_is_praised(self):
        # Telegram changes a vote as retract-then-vote, so the previous pick is the last one.
        user_data, event = UserData(), self._make_event()
        user_data.set_poll_answer("poll1", (0, 1))
        user_data.set_poll_answer("poll1", ())
        context = self._context(user_data, event)

        await callback(self._make_update("poll1", 42, (0, 1, 2, 3, 4)), context)

        context.bot.send_message.assert_called_once_with(
            event.chat_id, "👑 Alice went from 2 to ALL 5 slots!\n— <ALL_SLOTS>", disable_notification=False
        )

    async def test_change_through_a_retraction_names_both_ends(self):
        # Telegram changes a vote as retract-then-vote: game -> () -> No-op.
        user_data, event = UserData(), self._make_event()
        context = self._context(user_data, event)

        await callback(self._make_update("poll1", 42, (0,)), context)
        await callback(self._make_update("poll1", 42, ()), context)
        await callback(self._make_update("poll1", 42, (5,)), context)

        self.assertEqual(
            self._sent(context),
            ["🤨 Alice votes 1 of 5 slots\n— <SOME_SLOTS>", "<Alice|game|No-op>\n— <GAME_TO_NO_OP>"],
        )

    async def test_switching_to_game_from_no_op_judges_the_slots(self):
        user_data, event = UserData(), self._make_event()
        user_data.set_poll_answer("poll1", (5,))
        user_data.set_poll_answer("poll1", ())
        context = self._context(user_data, event)

        await callback(self._make_update("poll1", 42, (3,)), context)

        context.bot.send_message.assert_called_once_with(
            event.chat_id,
            "<Alice|No-op|game>\n— <NO_OP_TO_GAME>\n🤨 Only 1 of 5 slots though — <SOME_SLOTS>",
            disable_notification=False,
        )

    async def test_a_retraction_sends_nothing_right_away(self):
        user_data, event = UserData(), self._make_event()
        user_data.set_poll_answer("poll1", (0,))
        context = self._context(user_data, event)

        await callback(self._make_update("poll1", 42, ()), context)

        context.bot.send_message.assert_not_called()

    async def test_unverified_voter_gets_the_badge_and_a_roast(self):
        user_data, event = UserData(), self._make_event()
        context = self._context(user_data, event)
        chat = context.bot_data.get_chat.return_value
        chat.is_unverified.side_effect = lambda user_id: user_id == 42
        chat.unverified = {42: "Will"}

        await callback(self._make_update("poll1", 42, (0,), user_name="Will"), context)

        context.bot.send_message.assert_called_once_with(
            event.chat_id, "🔞 Will votes game — <UNVERIFIED>", disable_notification=False
        )
        event.update_status_message.assert_awaited_once_with(context.bot, unverified={42: "Will"})


class EventPollAnswerClosedEventTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_vote_on_a_closed_event_is_ignored(self):
        """If stopping the poll failed it is still open in Telegram, but the recap is final."""
        user_data = UserData()
        event = MagicMock(completed=True, chat_id=1)
        context = _make_context(user_data, event)
        update = MagicMock()
        update.poll_answer.poll_id = "poll1"
        update.poll_answer.option_ids = (0,)

        await callback(update, context)

        event.update_answer.assert_not_called()
        event.update_status_message.assert_not_awaited()
        self.assertIsNone(user_data.get_poll_answer("poll1"))
        context.bot.send_message.assert_not_called()


class EventPollAnswerRetractionReplyTest(unittest.IsolatedAsyncioTestCase):
    """A vote that is retracted and not replaced within RETRACTION_REPLY_DELAY gets a reply."""

    def setUp(self):
        _patch_randomness(self)

    def _make_update(self, option_ids):
        update = MagicMock()
        update.poll_answer.poll_id = "poll1"
        update.poll_answer.option_ids = option_ids
        update.poll_answer.user.id = 42
        update.poll_answer.user.name = "Alice"
        return update

    def _make_event(self):
        event = MagicMock()
        event.chat_id = 1
        event.num_slots = 5
        event.cancelled = False
        event.completed = False
        event.user_streaks = {}
        event.user_played_streaks = {}
        return event

    async def test_retracting_a_vote_schedules_the_reply(self):
        user_data, event = UserData(), self._make_event()
        user_data.set_poll_answer("poll1", (0,))
        context = _make_context(user_data, event)
        context.job_queue.get_jobs_by_name.return_value = []

        await callback(self._make_update(()), context)

        context.job_queue.run_once.assert_called_once_with(
            retraction_reply_callback,
            when=RETRACTION_REPLY_DELAY,
            chat_id=1,
            user_id=42,
            name="vote_retracted:poll1:42",
            data="poll1",
        )

    async def test_retracting_without_an_earlier_vote_schedules_nothing(self):
        user_data, event = UserData(), self._make_event()
        context = _make_context(user_data, event)
        context.job_queue.get_jobs_by_name.return_value = []

        await callback(self._make_update(()), context)

        context.job_queue.run_once.assert_not_called()

    async def test_a_new_vote_cancels_the_pending_reply(self):
        user_data, event = UserData(), self._make_event()
        user_data.set_poll_answer("poll1", (0,))
        user_data.set_poll_answer("poll1", ())
        context = _make_context(user_data, event)
        pending = MagicMock()
        context.job_queue.get_jobs_by_name.return_value = [pending]

        await callback(self._make_update((5,)), context)

        context.job_queue.get_jobs_by_name.assert_called_with("vote_retracted:poll1:42")
        pending.schedule_removal.assert_called_once()

    def _job_context(self, user_data, event):
        context = MagicMock()
        context.job.data = "poll1"
        context.user_data = user_data
        context.bot_data.get_event.return_value = event
        # The chat_id every event from _make_event has.
        context.bot_data.get_chat.return_value.chat_id = 1
        context.bot_data.get_chat.return_value.is_unverified.return_value = False
        context.bot_data.get_chat.return_value.is_quiet.return_value = False
        context.bot.send_message = AsyncMock()
        return context

    def _retracted_user_data(self, answer):
        user_data = UserData()
        user = MagicMock()
        user.name = "Alice"
        user_data.init_or_update(user)
        user_data.set_poll_answer("poll1", answer)
        user_data.set_poll_answer("poll1", ())
        return user_data

    async def test_reply_names_what_was_pulled(self):
        event = self._make_event()
        context = self._job_context(self._retracted_user_data((6,)), event)

        await retraction_reply_callback(context)

        context.bot.send_message.assert_called_once_with(
            1, "<Alice|Maybe|>\n— <RETRACTED_MAYBE>", disable_notification=False
        )

    async def test_reply_in_quiet_hours_is_silent(self):
        context = self._job_context(self._retracted_user_data((6,)), self._make_event())
        context.bot_data.get_chat.return_value.is_quiet.return_value = True

        await retraction_reply_callback(context)

        self.assertIs(context.bot.send_message.call_args.kwargs["disable_notification"], True)

    async def test_no_reply_when_the_user_voted_again(self):
        user_data = self._retracted_user_data((0,))
        user_data.set_poll_answer("poll1", (1,))
        context = self._job_context(user_data, self._make_event())

        await retraction_reply_callback(context)

        context.bot.send_message.assert_not_called()

    async def test_no_reply_when_the_event_is_gone(self):
        context = self._job_context(self._retracted_user_data((0,)), None)

        await retraction_reply_callback(context)

        context.bot.send_message.assert_not_called()

    async def test_no_reply_when_the_event_completed_meanwhile(self):
        # Completing an event does not close its poll, so a vote can be pulled right before.
        event = self._make_event()
        event.completed = True
        context = self._job_context(self._retracted_user_data((0,)), event)

        await retraction_reply_callback(context)

        context.bot.send_message.assert_not_called()

    async def test_no_reply_when_the_event_was_cancelled(self):
        event = self._make_event()
        event.cancelled = True
        context = self._job_context(self._retracted_user_data((0,)), event)

        await retraction_reply_callback(context)

        context.bot.send_message.assert_not_called()


class EventPollAnswerGifTest(unittest.IsolatedAsyncioTestCase):
    """Dramatic swings sometimes go out as a GIF with the reply as its caption."""

    def setUp(self):
        _patch_randomness(self)
        # The handler sees the top-level gifs modules (pythonpath is ongabot/).
        moments = importlib.import_module("gifs.moments")
        moments.reset()
        self.addCleanup(moments.reset)
        for target, kwargs in (
            ("gifs.moments.random.random", {"return_value": 0.0}),
            ("gifs.send.pick_gif", {"new": AsyncMock(return_value=MagicMock(gif=MagicMock(mp4_url="u.mp4")))}),
        ):
            patcher = patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _event(self):
        event = MagicMock()
        event.chat_id = 1
        event.num_slots = 5
        event.completed = False
        event.cancelled = False
        event.user_streaks = {}
        event.user_played_streaks = {}
        return event

    def _update(self, option_ids):
        update = MagicMock()
        update.poll_answer.poll_id = "poll1"
        update.poll_answer.option_ids = option_ids
        update.poll_answer.user.id = 42
        update.poll_answer.user.name = "Alice"
        return update

    async def test_a_bail_goes_out_as_a_gif(self):
        user_data, event = UserData(), self._event()
        user_data.set_poll_answer("poll1", (0,))
        user_data.set_poll_answer("poll1", ())
        context = _make_context(user_data, event)
        context.bot.send_animation = AsyncMock()

        await callback(self._update((5,)), context)

        context.bot.send_animation.assert_awaited_once()
        args, kwargs = context.bot.send_animation.call_args
        self.assertEqual(args, (1, "u.mp4"))
        self.assertEqual(kwargs["caption"], "<Alice|game|No-op>\n— <GAME_TO_NO_OP>")
        self.assertIs(kwargs["disable_notification"], False)
        context.bot.send_message.assert_not_called()

    async def test_a_calm_vote_stays_text(self):
        context = _make_context(UserData(), self._event())
        context.bot.send_animation = AsyncMock()

        await callback(self._update((5,)), context)

        context.bot.send_animation.assert_not_awaited()
        context.bot.send_message.assert_awaited_once()

    async def test_a_pulled_game_vote_goes_out_as_a_gif(self):
        user_data = UserData()
        user = MagicMock()
        user.name = "Alice"
        user_data.init_or_update(user)
        user_data.set_poll_answer("poll1", (0,))
        user_data.set_poll_answer("poll1", ())
        context = MagicMock()
        context.job.data = "poll1"
        context.user_data = user_data
        context.bot_data.get_event.return_value = self._event()
        chat = context.bot_data.get_chat.return_value
        chat.chat_id = 1
        chat.is_unverified.return_value = False
        chat.is_quiet.return_value = False
        context.bot.send_animation = AsyncMock()
        context.bot.send_message = AsyncMock()

        await retraction_reply_callback(context)

        context.bot.send_animation.assert_awaited_once()
        self.assertEqual(context.bot.send_animation.call_args.kwargs["caption"], "<Alice|game|>\n— <RETRACTED_GAME>")
        context.bot.send_message.assert_not_called()


if __name__ == "__main__":
    unittest.main()
