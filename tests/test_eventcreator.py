import unittest
from dataclasses import replace
from datetime import date, time
from unittest.mock import AsyncMock, MagicMock, patch

from telegram.error import TelegramError

from ongabot import eventcreator
from ongabot.chat import Chat
from ongabot.eventdata import EventData
from ongabot.eventjob import EventJob
from tests import message_fixtures


class CreateEventSendPollFailsTest(unittest.IsolatedAsyncioTestCase):
    async def test_returns_early_when_send_poll_raises(self):
        context = MagicMock()
        context.bot.send_poll = AsyncMock(side_effect=TelegramError("network error"))
        chat = MagicMock()
        chat.get_event_by_date.return_value = None
        context.bot_data.get_chat.return_value = chat
        event_data = EventData(date(2026, 6, 3), time(18, 30), 5)

        await eventcreator.create_event(context, 123, event_data)

        context.bot.send_poll.assert_called_once()
        chat.add_event.assert_not_called()


class CreateEventSendStatusFailsTest(unittest.IsolatedAsyncioTestCase):
    async def test_event_still_added_when_send_status_message_raises(self):
        poll_message = MagicMock()
        poll_message.pin = AsyncMock()
        context = MagicMock()
        context.bot.send_poll = AsyncMock(return_value=poll_message)
        chat = MagicMock()
        chat.get_event_by_date.return_value = None
        context.bot_data.get_chat.return_value = chat
        event_data = EventData(date(2026, 6, 3), time(18, 30), 5)

        with patch("ongabot.eventcreator.Event") as MockEvent:
            mock_event = MagicMock()
            mock_event.send_status_message = AsyncMock(side_effect=TelegramError("forbidden"))
            MockEvent.return_value = mock_event

            await eventcreator.create_event(context, 123, event_data)

        chat.add_event.assert_called_once_with(mock_event)


class CreateEventPinFailsTest(unittest.IsolatedAsyncioTestCase):
    async def test_event_added_but_not_pinned_when_pin_raises(self):
        poll_message = MagicMock()
        poll_message.pin = AsyncMock(side_effect=TelegramError("forbidden"))
        context = MagicMock()
        context.bot.send_poll = AsyncMock(return_value=poll_message)
        chat = MagicMock()
        chat.get_event_by_date.return_value = None
        context.bot_data.get_chat.return_value = chat
        event_data = EventData(date(2026, 6, 3), time(18, 30), 5)

        with patch("ongabot.eventcreator.Event") as MockEvent:
            mock_event = MagicMock()
            mock_event.send_status_message = AsyncMock()
            MockEvent.return_value = mock_event

            await eventcreator.create_event(context, 123, event_data)

        chat.add_event.assert_called_once_with(mock_event)
        chat.set_pinned_poll.assert_not_called()


class CreateEventHappyPathTest(unittest.IsolatedAsyncioTestCase):
    async def test_event_added_and_pinned_on_success(self):
        poll_message = MagicMock()
        poll_message.pin = AsyncMock()
        context = MagicMock()
        context.bot.send_poll = AsyncMock(return_value=poll_message)
        chat = MagicMock()
        chat.get_event_by_date.return_value = None
        context.bot_data.get_chat.return_value = chat
        event_data = EventData(date(2026, 6, 3), time(18, 30), 5)

        with patch("ongabot.eventcreator.Event") as MockEvent:
            mock_event = MagicMock()
            mock_event.send_status_message = AsyncMock()
            MockEvent.return_value = mock_event

            await eventcreator.create_event(context, 123, event_data)

        chat.add_event.assert_called_once_with(mock_event)
        poll_message.pin.assert_called_once_with(disable_notification=True)
        chat.set_pinned_poll.assert_called_once()

    async def test_poll_and_status_follow_quiet_hours(self):
        """A catch-up poll after a night-time restart must not buzz the group."""
        for quiet in (False, True):
            with self.subTest(quiet=quiet):
                poll_message = MagicMock()
                poll_message.pin = AsyncMock()
                context = MagicMock()
                context.bot.send_poll = AsyncMock(return_value=poll_message)
                chat = MagicMock()
                chat.get_event_by_date.return_value = None
                chat.is_quiet.return_value = quiet
                context.bot_data.get_chat.return_value = chat

                with patch("ongabot.eventcreator.Event") as MockEvent:
                    mock_event = MagicMock()
                    mock_event.send_status_message = AsyncMock()
                    MockEvent.return_value = mock_event

                    await eventcreator.create_event(context, 123, EventData(date(2026, 6, 3), time(18, 30), 5))

                self.assertIs(context.bot.send_poll.call_args.kwargs["disable_notification"], quiet)
                mock_event.send_status_message.assert_awaited_once_with(context.bot, disable_notification=quiet)


class CreateEventActiveConflictTest(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_when_active_event_exists_for_date(self):
        context = MagicMock()
        context.bot.send_message = AsyncMock()
        active_event = MagicMock()
        active_event.completed = False
        active_event.cancelled = False
        chat = MagicMock()
        chat.get_event_by_date.return_value = active_event
        context.bot_data.get_chat.return_value = chat
        event_data = EventData(date(2026, 6, 3), time(18, 30), 5)

        await eventcreator.create_event(context, 123, event_data)

        context.bot.send_poll.assert_not_called()
        context.bot.send_message.assert_called_once()
        msg = context.bot.send_message.call_args[0][1]
        self.assertIn("/cancelevent", msg)


EVENT_DATA = EventData(date(2026, 6, 3), time(18, 30), 5)


def _context(chat, poll_id="new"):
    """A context whose bot posts polls with poll_id in message 70, and everything else fine."""
    poll = message_fixtures.event(EVENT_DATA.event_date, [], []).poll
    poll.id = poll_id
    context = MagicMock()
    context.bot = AsyncMock()
    context.bot.get_chat_member_count.return_value = 5
    context.bot.send_message.return_value = MagicMock(message_id=71)
    context.bot.send_poll.return_value = MagicMock(poll=poll, message_id=70, pin=AsyncMock())
    context.bot_data.get_chat.return_value = chat
    return context


class CreateEventTakenDateTest(unittest.IsolatedAsyncioTestCase):
    """What a date that already has a closed event allows."""

    def setUp(self):
        self.chat = Chat(123)
        self.chat.today = lambda: EVENT_DATA.event_date
        self.old = message_fixtures.event(EVENT_DATA.event_date, [], [])
        self.old.completed = False
        self.chat.add_event(self.old)
        self.context = _context(self.chat)

    async def test_the_weekly_schedule_does_not_bring_back_a_cancelled_event(self):
        self.old.mark_cancelled()

        self.assertIsNone(await eventcreator.create_event(self.context, 123, EVENT_DATA))

        self.context.bot.send_poll.assert_not_called()
        self.assertIn("/newevent day=2026-06-03", self.context.bot.send_message.call_args.args[1])
        self.assertIs(self.chat.get_event_by_date(EVENT_DATA.event_date), self.old)

    async def test_a_command_takes_over_a_cancelled_date(self):
        self.old.mark_cancelled()

        event = await eventcreator.create_event(self.context, 123, EVENT_DATA, take_cancelled_date=True)

        self.assertIs(self.chat.get_event_by_date(EVENT_DATA.event_date), event)
        self.assertEqual((event.poll_message_id, event.status_message_id), (70, 71))

    async def test_a_played_event_is_never_overwritten(self):
        self.old.mark_complete()

        self.assertIsNone(await eventcreator.create_event(self.context, 123, EVENT_DATA, take_cancelled_date=True))

        self.context.bot.send_poll.assert_not_called()
        self.assertIn("already been played", self.context.bot.send_message.call_args.args[1])
        self.assertIs(self.chat.get_event_by_date(EVENT_DATA.event_date), self.old)

    async def test_a_replaced_event_stays_when_the_new_poll_fails(self):
        self.context.bot.send_poll.side_effect = TelegramError("flood")

        self.assertIsNone(await eventcreator.create_event(self.context, 123, EVENT_DATA, replaces=self.old))

        self.assertIs(self.chat.get_event_by_date(EVENT_DATA.event_date), self.old)

    async def test_a_date_taken_while_the_poll_was_sent_drops_the_new_poll(self):
        """The weekly job can create the same date while a command waits for Telegram."""
        moved = replace(EVENT_DATA, event_date=date(2026, 6, 4))
        weekly = message_fixtures.event(moved.event_date, [], [])
        weekly.completed = False
        poll_message = self.context.bot.send_poll.return_value
        poll_message.delete = AsyncMock()

        async def send_poll(*_args, **_kwargs):
            self.chat.add_event(weekly)
            return poll_message

        self.context.bot.send_poll.side_effect = send_poll

        with self.assertLogs("ongabot.eventcreator", level="WARNING"):
            self.assertIsNone(await eventcreator.create_event(self.context, 123, moved, replaces=self.old))

        poll_message.delete.assert_awaited_once()
        self.assertIn("already exists", self.context.bot.send_message.call_args.args[1])
        self.assertIs(self.chat.events[EVENT_DATA.event_date], self.old)
        self.assertIs(self.chat.events[moved.event_date], weekly)

    async def test_a_replacement_on_the_same_date_is_not_poked_again(self):
        self.old.poked = True
        event = await eventcreator.create_event(self.context, 123, EVENT_DATA, replaces=self.old)
        self.assertTrue(event.poked)

    async def test_a_replacement_on_another_date_gets_its_own_poke(self):
        self.old.poked = True
        moved = replace(EVENT_DATA, event_date=date(2026, 6, 4))
        event = await eventcreator.create_event(self.context, 123, moved, replaces=self.old)
        self.assertFalse(event.poked)


class CreateEventCallbackTest(unittest.IsolatedAsyncioTestCase):
    """The weekly job's callback: the poll for the chat's coming event day, from its local today."""

    async def test_creates_the_poll_for_the_coming_event_day_and_records_the_run(self):
        sunday = date(2026, 10, 4)
        chat = Chat(123)
        chat.set_event_job(EventJob(123))
        context = MagicMock()
        context.job.chat_id = 123
        context.bot_data.get_chat.return_value = chat

        with patch.object(Chat, "today", return_value=sunday):
            with patch("ongabot.eventcreator.create_event", AsyncMock()) as create:
                await eventcreator.create_event_callback(context)

        self.assertEqual(create.await_args.args[2].event_date, date(2026, 10, 7))
        self.assertEqual(chat.event_job.last_triggered_on, sunday)

    async def test_a_second_trigger_on_the_same_local_day_is_skipped(self):
        """/timezone to a zone further west makes today's 20:00 come round again."""
        sunday = date(2026, 10, 4)
        chat = Chat(123)
        chat.set_event_job(EventJob(123))
        chat.event_job.last_triggered_on = sunday
        context = MagicMock()
        context.job.chat_id = 123
        context.bot_data.get_chat.return_value = chat

        with patch.object(Chat, "today", return_value=sunday):
            with patch("ongabot.eventcreator.create_event", AsyncMock()) as create:
                await eventcreator.create_event_callback(context)

        create.assert_not_awaited()

    async def test_nothing_without_a_schedule(self):
        context = MagicMock()
        context.job.chat_id = 123
        context.bot_data.get_chat.return_value = Chat(123)

        with patch("ongabot.eventcreator.create_event", AsyncMock()) as create:
            await eventcreator.create_event_callback(context)

        create.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
