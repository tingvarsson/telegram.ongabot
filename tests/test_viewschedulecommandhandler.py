"""/viewschedule shows this chat's weekly schedule without changing it."""

import unittest
from datetime import time
from unittest.mock import AsyncMock, MagicMock

from ongabot.botdata import BotData
from ongabot.eventjob import EventJob
from ongabot.handler.viewschedulecommandhandler import callback

CHAT_ID = 42


class ViewScheduleCommandTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.update = MagicMock()
        self.update.effective_chat.id = CHAT_ID
        self.update.message.reply_text = AsyncMock()
        self.context = MagicMock()
        self.context.bot_data = BotData()

    async def test_shows_the_weekly_schedule_in_the_chats_timezone(self):
        chat = self.context.bot_data.get_chat(CHAT_ID)
        chat.set_timezone("Asia/Tokyo")
        job = EventJob(CHAT_ID, trigger_on="monday", event_day="thursday", start_time=time(19, 15), num_slots=3)
        chat.set_event_job(job)

        await callback(self.update, self.context)

        self.update.message.reply_text.assert_awaited_once_with(
            "Weekly schedule (Asia/Tokyo)\n"
            "Poll opens every Monday at 20:00\n"
            "First event slot: Thursday at 19:15\n"
            "Slots: 3"
        )
        self.assertIs(chat.event_job, job)
        self.assertEqual(self.context.job_queue.mock_calls, [])

    async def test_no_schedule_points_to_schedule(self):
        chat = self.context.bot_data.get_chat(CHAT_ID)

        await callback(self.update, self.context)

        self.update.message.reply_text.assert_awaited_once_with("No schedule exists. Use /schedule first.")
        self.assertIsNone(chat.event_job)
        self.assertEqual(self.context.job_queue.mock_calls, [])

    async def test_unknown_chat_stays_empty_even_when_another_chat_has_a_schedule(self):
        other_id = CHAT_ID + 1
        self.context.bot_data.get_chat(other_id).set_event_job(EventJob(other_id))

        await callback(self.update, self.context)

        self.update.message.reply_text.assert_awaited_once_with("No schedule exists. Use /schedule first.")
        self.assertNotIn(CHAT_ID, self.context.bot_data.chats)

    async def test_missing_chat_is_ignored(self):
        self.update.effective_chat = None

        with self.assertLogs(level="ERROR"):
            await callback(self.update, self.context)

        self.update.message.reply_text.assert_not_awaited()
