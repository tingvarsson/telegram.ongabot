import unittest
from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

from ongabot.chat import Chat
from ongabot.handler.neweventcommandhandler import _parse_args, callback

# A Sunday; the default event day, wednesday, is three days later.
TODAY = date(2026, 10, 4)


class NewEventForceArgTest(unittest.TestCase):
    def test_the_retired_force_arg_is_accepted_and_changes_nothing(self):
        for value in ("true", "false"):
            with self.subTest(value=value):
                self.assertEqual(
                    vars(_parse_args(["day=friday", f"force={value}"], TODAY)), vars(_parse_args(["day=friday"], TODAY))
                )


class NewEventDateArgTest(unittest.TestCase):
    def test_defaults_to_the_coming_wednesday_from_today(self):
        data = _parse_args([], TODAY)
        self.assertEqual(data.event_date, date(2026, 10, 7))

    def test_weekday_counts_from_today(self):
        data = _parse_args(["day=friday"], TODAY)
        self.assertEqual(data.event_date, date(2026, 10, 9))


class NewEventCallbackTest(unittest.IsolatedAsyncioTestCase):
    async def test_may_take_over_a_cancelled_date(self):
        update = MagicMock()
        update.message = MagicMock()
        update.effective_chat.id = 42
        context = MagicMock()
        context.args = []
        context.bot_data.get_chat.return_value = Chat(42)

        mock_create = AsyncMock(return_value=None)
        with patch("ongabot.handler.neweventcommandhandler.create_event", mock_create):
            await callback(update, context)

        mock_create.assert_called_once()
        self.assertIs(mock_create.call_args.kwargs["take_cancelled_date"], True)


if __name__ == "__main__":
    unittest.main()
