import os
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from telegram import Chat as TelegramChat
from telegram import Message, Update, User
from telegram.constants import ParseMode
from telegram.ext import ApplicationBuilder

from ongabot.botdata import BotData
from ongabot.eventjob import EventJob
from ongabot.handler.debugcommandhandler import callback
from tests import message_fixtures
from tests.message_fixtures import CHAT_ID
from tests.telegram_markup import check_markdown_v2

MODULE = "ongabot.handler.debugcommandhandler"
ADMIN_ID = 7
OTHER_CHAT_ID = 4242


def _only_for(user_id):
    """The fields that make an answer visible to one user only."""
    return {
        "ephemeral_message_parameters": {"receiver_user_id": user_id},
        "reply_parameters": {"ephemeral_message_id": 55},
    }


def _update(user_id=ADMIN_ID):
    update = MagicMock()
    update.message.chat.type = TelegramChat.SUPERGROUP
    update.message.from_user.id = user_id
    update.message.api_kwargs = {"ephemeral_message_id": 55}
    update.message.reply_text = AsyncMock()
    update.effective_chat.id = CHAT_ID
    update.effective_user.id = user_id
    return update


def _context(bot_data, jobs=()):
    context = MagicMock()
    context.bot_data = bot_data
    context.job_queue.jobs.return_value = jobs
    return context


def _state(value):
    """A copy of value to compare with later: the bot's own objects and containers, all the way down.

    Anything else is kept as it is. That covers Telegram's objects, which can't be changed in
    place, and the mocks standing in for polls and answers.
    """
    if isinstance(value, dict):
        return {key: _state(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_state(item) for item in value]
    if isinstance(value, set):
        return set(value)
    # By name: the bot imports chat.Chat and the tests ongabot.chat.Chat, which are two classes.
    if type(value).__name__ in ("BotData", "Chat", "Event", "EventData", "EventJob"):
        return type(value).__name__, _state(vars(value))
    return value


class DebugCommandHandlerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"DB_PATH": "/nonexistent/secret-name.db", "BOT_TIMEZONE": "UTC"})
        env.start()
        self.addCleanup(env.stop)

    async def _run(self, update, context):
        with patch(f"{MODULE}.get_bot_admins", return_value={ADMIN_ID}):
            await callback(update, context)

    def _reply(self, update):
        update.message.reply_text.assert_awaited_once()
        call = update.message.reply_text.await_args
        self.assertEqual(call.kwargs, {"parse_mode": ParseMode.MARKDOWN_V2, "api_kwargs": _only_for(ADMIN_ID)})
        return check_markdown_v2(call.args[0])

    async def test_a_non_admin_is_refused_like_authorize(self):
        update = _update(user_id=8)
        context = _context(BotData())

        await self._run(update, context)

        update.message.reply_text.assert_awaited_once_with(
            "You are not allowed to do that.", parse_mode=None, api_kwargs=_only_for(8)
        )
        context.job_queue.jobs.assert_not_called()

    async def test_an_unknown_chat_is_answered_but_not_created(self):
        update = _update()
        bot_data = BotData()

        await self._run(update, _context(bot_data))

        text = self._reply(update)
        self.assertIn("No schedule", text)
        self.assertIn("No database file", text)
        self.assertNotIn("secret-name", text)
        self.assertEqual(bot_data.chats, {})

    async def test_an_edited_message_is_ignored(self):
        message = Message(
            message_id=1,
            date=datetime.now(timezone.utc),
            chat=TelegramChat(CHAT_ID, TelegramChat.SUPERGROUP),
            from_user=User(ADMIN_ID, "Alice", is_bot=False),
            text="/debug",
        )
        bot = AsyncMock()
        message.set_bot(bot)
        context = _context(BotData())

        with self.assertLogs(MODULE, "ERROR") as logs:
            await self._run(Update(1, edited_message=message), context)

        self.assertIn("Received /debug command without message", logs.output[0])
        self.assertEqual(bot.mock_calls, [])
        context.job_queue.jobs.assert_not_called()

    async def test_shows_this_chat_from_a_running_job_queue_and_no_other(self):
        """Against PTB's own JobQueue, so the job attributes used here are the real ones."""
        bot_data = BotData()
        chat = message_fixtures.chat()
        chat.timezone_name = "Europe/Stockholm"
        message_fixtures.latest_event(chat).completed = False
        chat.event_job = EventJob(CHAT_ID)
        other = bot_data.get_chat(OTHER_CHAT_ID)
        other_event = message_fixtures.event(datetime(2031, 1, 1).date(), [], [])
        other_event.completed = False
        other.events[other_event.event_date] = other_event
        bot_data.chats[CHAT_ID] = chat

        queue = ApplicationBuilder().token("1:test").build().job_queue
        await queue.start()
        self.addAsyncCleanup(queue.stop, False)
        weekly = chat.schedule_event_job(queue, AsyncMock())
        queue.run_once(
            AsyncMock(), when=datetime(2031, 1, 1, tzinfo=timezone.utc), chat_id=OTHER_CHAT_ID, name="poke_x"
        )
        queue.run_repeating(AsyncMock(), interval=3600, name="cs2_sweeps")
        jobs_before = {job.name: job.next_t for job in queue.jobs()}
        state_before = _state(bot_data)

        update = _update()
        context = _context(bot_data)
        context.job_queue = queue
        await self._run(update, context)

        text = self._reply(update)
        self.assertIn(f"Next trigger: {weekly.next_t:%Y-%m-%d %H:%M}", text)
        self.assertIn(f"Weekly poll: {weekly.next_t:%Y-%m-%d %H:%M}", text)
        self.assertIn("2026-09-16 18:30: 3 votes", text)
        self.assertNotIn("Game-day poke", text)
        self.assertNotIn("2031", text)
        self.assertNotIn("Other job", text)
        # Read-only: the queue and everything stored are as they were.
        self.assertEqual({job.name: job.next_t for job in queue.jobs()}, jobs_before)
        self.assertEqual(_state(bot_data), state_before)


if __name__ == "__main__":
    unittest.main()
