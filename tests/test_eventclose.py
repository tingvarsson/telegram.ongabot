import unittest
from datetime import date
from unittest.mock import AsyncMock, MagicMock

from telegram.error import TelegramError

from ongabot.chat import Chat
from ongabot.eventclose import close_event
from tests import message_fixtures


class CloseEventTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.event = message_fixtures.event(date(2026, 6, 3), [], [])
        self.event.poll_message_id = 10
        self.event.status_message_id = 11
        self.chat = Chat(message_fixtures.CHAT_ID)
        self.pinned = MagicMock(message_id=12, unpin=AsyncMock())
        self.chat.set_pinned_poll(self.event.poll_id, self.pinned)
        self.bot = AsyncMock()
        self.bot.get_chat_member_count.return_value = 9
        self.final_poll = message_fixtures.event(date(2026, 6, 3), [], []).poll
        self.bot.stop_poll.return_value = self.final_poll

    async def test_stops_the_poll_and_shows_and_unpins_the_final_state(self):
        await close_event(self.bot, self.chat, self.event, self.event.mark_complete)

        self.bot.stop_poll.assert_awaited_once_with(message_fixtures.CHAT_ID, 10)
        self.assertIs(self.event.poll, self.final_poll)
        self.bot.edit_message_text.assert_awaited_once()
        self.assertEqual(self.chat.pinned_polls, {})

    async def test_a_vote_that_arrives_while_the_poll_is_stopped_still_counts(self):
        """Votes on a completed event are ignored, so it is only marked once the poll is stopped."""
        self.event.completed = False
        seen = []

        async def stop_poll(*_args):
            seen.append(self.event.completed)
            return self.final_poll

        self.bot.stop_poll.side_effect = stop_poll
        self.assertTrue(await close_event(self.bot, self.chat, self.event, self.event.mark_complete))
        self.assertEqual(seen, [False])
        self.assertTrue(self.event.completed)

    async def test_an_event_from_before_the_message_id_was_stored_uses_its_pin(self):
        self.event.poll_message_id = 0
        await close_event(self.bot, self.chat, self.event, self.event.mark_complete)
        self.bot.stop_poll.assert_awaited_once_with(message_fixtures.CHAT_ID, 12)

    async def test_an_unknown_poll_message_only_skips_the_stop(self):
        self.event.poll_message_id = 0
        self.chat.pinned_polls.clear()
        with self.assertLogs("ongabot.eventclose", level="WARNING"):
            await close_event(self.bot, self.chat, self.event, self.event.mark_complete)
        self.bot.stop_poll.assert_not_awaited()
        self.bot.edit_message_text.assert_awaited_once()

    async def test_a_poll_that_can_not_be_stopped_does_not_hold_up_the_rest(self):
        before = self.event.poll
        self.bot.stop_poll.side_effect = TelegramError("message with poll to stop not found")
        with self.assertLogs("ongabot.eventclose", level="WARNING"):
            self.assertFalse(await close_event(self.bot, self.chat, self.event, self.event.mark_complete))
        self.assertIs(self.event.poll, before)
        self.bot.edit_message_text.assert_awaited_once()
        self.assertEqual(self.chat.pinned_polls, {})


if __name__ == "__main__":
    unittest.main()
