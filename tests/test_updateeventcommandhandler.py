import unittest
from datetime import date, time, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from telegram.error import TelegramError

from ongabot.chat import Chat
from ongabot.handler.updateeventcommandhandler import callback
from tests import message_fixtures
from tests.telegram_markup import check_markdown_v2


def _make_active_event(poll_id, event_date, start_time=time(18, 30), num_slots=5):
    event = MagicMock()
    event.poll_id = poll_id
    event.event_date = event_date
    event.start_time = start_time
    event.num_slots = num_slots
    event.completed = False
    return event


TARGET_DATE = date(2026, 6, 4)
OTHER_DATE = date(2026, 6, 11)


class UpdateEventReplaceTest(unittest.IsolatedAsyncioTestCase):
    """The new poll is posted first; only then is the old one closed and its voters tagged."""

    def setUp(self):
        self.chat = Chat(message_fixtures.CHAT_ID)
        self.chat.is_quiet = lambda: False
        self.chat.today = lambda: TARGET_DATE
        self.users = message_fixtures.users()
        # A slot, a No-op, nothing yet and a pulled vote.
        self.old = self._add_event("old", TARGET_DATE, self.users, [(0,), (3,), (), (1,)])

        new_poll = message_fixtures.event(OTHER_DATE, [], []).poll
        new_poll.id = "new"
        self.bot = AsyncMock()
        self.bot.get_chat_member_count.return_value = 9
        self.bot.send_poll.return_value = MagicMock(poll=new_poll, message_id=70, pin=AsyncMock())
        self.bot.send_message.return_value = MagicMock(message_id=71)

    def _add_event(self, poll_id, event_date, members=(), picks=()):
        event = message_fixtures.event(event_date, list(members), list(picks))
        event.poll_id = poll_id
        event.completed = False
        event.poll_message_id = 10
        event.status_message_id = 11
        self.chat.add_event(event)
        return event

    async def _update(self, *args):
        update = MagicMock()
        update.message.reply_text = AsyncMock()
        context = MagicMock(args=[f"target_date={TARGET_DATE}", *args], bot=self.bot)
        context.bot_data.get_chat.return_value = self.chat
        await callback(update, context)
        return [call.args[0] for call in update.message.reply_text.call_args_list]

    async def test_moves_the_event_and_closes_the_old_poll(self):
        self.assertEqual(await self._update(f"day={OTHER_DATE}"), [])

        self.assertEqual(list(self.chat.events), [OTHER_DATE])
        self.assertEqual(self.chat.events[OTHER_DATE].poll_id, "new")
        self.assertTrue(self.old.replaced)
        self.assertTrue(self.old.completed)
        self.assertFalse(self.old.cancelled)
        self.bot.stop_poll.assert_awaited_once_with(message_fixtures.CHAT_ID, 10)
        self.assertEqual(self.bot.edit_message_text.call_args.kwargs["message_id"], 11)
        self.assertIn("Event replaced", self.bot.edit_message_text.call_args.kwargs["text"])
        order = [name for name, _, _ in self.bot.mock_calls]
        self.assertLess(order.index("send_poll"), order.index("stop_poll"))

    async def test_everyone_with_a_vote_is_tagged(self):
        self.chat.set_unverified(1, "Tommy", True)

        await self._update("time=20:00")

        call = self.bot.send_message.call_args
        text = check_markdown_v2(call.args[1])
        self.assertIn("2026-06-04 20:00", text)
        for user in self.users:
            self.assertEqual(f"tg://user?id={user.id})" in call.args[1], user.first_name != "Émile")
        self.assertIn("🔞 Tommy", text)
        self.assertIs(call.kwargs["disable_notification"], False)

    async def test_nobody_to_tag_sends_no_message(self):
        self.old.poll_answers = {}
        await self._update("time=20:00")
        # Only the new event's status message.
        self.bot.send_message.assert_awaited_once()

    async def test_a_failed_tag_message_is_only_logged(self):
        self.bot.send_message.side_effect = [MagicMock(message_id=71), TelegramError("flood")]
        with self.assertLogs("ongabot.handler.updateeventcommandhandler", level="WARNING"):
            await self._update("time=20:00")
        self.assertTrue(self.old.replaced)

    async def test_a_failed_poll_leaves_the_event_alone(self):
        self.bot.send_poll.side_effect = TelegramError("flood")

        replies = await self._update(f"day={OTHER_DATE}")

        self.assertIn("unchanged", replies[0])
        self.assertIs(self.chat.events[TARGET_DATE], self.old)
        self.assertFalse(self.old.completed)
        self.bot.stop_poll.assert_not_awaited()

    async def test_the_new_date_must_not_be_open_or_played(self):
        other = self._add_event("other", OTHER_DATE)
        for completed, expected in ((False, "/cancelevent"), (True, "already been played")):
            with self.subTest(completed=completed):
                other.completed = completed
                replies = await self._update(f"day={OTHER_DATE}")
                self.assertIn(expected, replies[0])
        self.bot.send_poll.assert_not_awaited()
        self.assertFalse(self.old.completed)

    async def test_an_event_that_is_over_is_left_to_the_midnight_sweep(self):
        self.chat.today = lambda: TARGET_DATE + timedelta(days=1)
        replies = await self._update(f"day={OTHER_DATE}")
        self.assertIn("is over", replies[0])
        self.bot.send_poll.assert_not_awaited()
        self.assertIs(self.chat.events[TARGET_DATE], self.old)

    async def test_the_new_date_may_be_a_cancelled_one(self):
        self._add_event("other", OTHER_DATE).mark_cancelled()
        self.assertEqual(await self._update(f"day={OTHER_DATE}"), [])
        self.assertEqual(self.chat.events[OTHER_DATE].poll_id, "new")


class UpdateEventMultipleCandidatesTest(unittest.IsolatedAsyncioTestCase):
    """Without target_date, every active event is a candidate and none may be updated."""

    async def _run_with_two_active_events(self):
        # Passed out of chronological order to prove the listing is sorted, not incidental.
        later = _make_active_event("p2", date(2026, 6, 11), time(20, 0))
        earlier = _make_active_event("p1", date(2026, 6, 4), time(18, 30))

        chat = MagicMock()
        chat.active_events = [later, earlier]
        chat.get_event_by_date.return_value = None
        chat.remove_pinned_poll = AsyncMock()

        update = MagicMock()
        update.effective_chat.id = 1
        update.message.reply_text = AsyncMock()
        context = MagicMock()
        context.args = ["slots=3"]
        context.bot_data.get_chat.return_value = chat

        with patch("ongabot.handler.updateeventcommandhandler.create_event", AsyncMock()) as create:
            await callback(update, context)
        return update, chat, create, earlier, later

    async def test_lists_every_candidate_in_chronological_order(self):
        update, _, _, earlier, later = await self._run_with_two_active_events()

        update.message.reply_text.assert_called_once()
        msg = update.message.reply_text.call_args[0][0]
        self.assertIn("Multiple active events match", msg)
        self.assertIn("target_date=", msg)
        self.assertIn(str(earlier.event_date), msg)
        self.assertIn(str(later.event_date), msg)
        self.assertIn("18:30", msg)
        self.assertIn("20:00", msg)
        self.assertLess(msg.index(str(earlier.event_date)), msg.index(str(later.event_date)))

    async def test_updates_nothing_while_the_choice_is_ambiguous(self):
        _, chat, create, _, _ = await self._run_with_two_active_events()

        chat.remove_event.assert_not_called()
        create.assert_not_called()


if __name__ == "__main__":
    unittest.main()
