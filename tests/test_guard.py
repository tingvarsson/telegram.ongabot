import logging
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from telegram import Chat, Message, MessageEntity, Update, User
from telegram.ext import CommandHandler

from ongabot.botdata import BotData
from ongabot.handler import register_handlers
from ongabot.utils.guard import Need, requires
from tests.test_commands import _RecordingApplication


def _command_handlers():
    app = _RecordingApplication()
    register_handlers(app)
    return [handler for handler, _ in app.handlers if isinstance(handler, CommandHandler)]


def _edited_command(command, bot):
    """The update Telegram delivers when someone edits a /command they already sent."""
    text = f"/{command}"
    message = Message(
        message_id=1,
        date=datetime.now(timezone.utc),
        chat=Chat(-100123, Chat.SUPERGROUP),
        from_user=User(7, "Alice", is_bot=False),
        text=text,
        entities=[MessageEntity(MessageEntity.BOT_COMMAND, 0, len(text))],
    )
    message.set_bot(bot)
    return Update(1, edited_message=message)


def _callback(command):
    return next(h for h in _command_handlers() if command in h.commands).callback


class EditedCommandTest(unittest.IsolatedAsyncioTestCase):
    """Every registered command ignores an edit of itself: one ERROR line and nothing else."""

    async def test_an_edited_command_does_nothing(self):
        for handler in _command_handlers():
            for command in handler.commands:
                with self.subTest(command=command):
                    bot = MagicMock()
                    bot.username = "ongabot"
                    context = MagicMock()
                    context.bot = bot
                    context.args = []
                    update = _edited_command(command, bot)
                    # The edit does reach the handler, so it is the callback that has to stop it.
                    self.assertTrue(handler.check_update(update))

                    with self.assertLogs(level=logging.DEBUG) as logs:
                        await handler.callback(update, context)

                    errors = [r for r in logs.records if r.levelno >= logging.ERROR]
                    self.assertEqual([r.name for r in errors], [handler.callback.__module__])
                    self.assertIn(f"Received /{command} command without message", errors[0].getMessage())
                    self.assertEqual(bot.method_calls, [])
                    self.assertEqual(context.bot_data.method_calls, [])


class EditedAuthorizationTest(unittest.IsolatedAsyncioTestCase):
    """An edit must not change authorization, even one from a bot admin who could otherwise."""

    async def _send_edited(self, command, bot_data):
        handler = next(h for h in _command_handlers() if command in h.commands)
        context = MagicMock()
        context.bot_data = bot_data
        with patch(f"{handler.callback.__module__}.get_bot_admins", return_value=[7]):
            await handler.callback(_edited_command(command, MagicMock()), context)

    async def test_an_edited_authorize_leaves_the_chat_unauthorized(self):
        bot_data = BotData()

        await self._send_edited("authorize", bot_data)

        self.assertFalse(bot_data.is_authorized(-100123))

    async def test_an_edited_deauthorize_leaves_the_chat_authorized(self):
        bot_data = BotData()
        bot_data.authorize_chat(-100123)

        await self._send_edited("deauthorize", bot_data)

        self.assertTrue(bot_data.is_authorized(-100123))


class CommandNeedsTest(unittest.IsolatedAsyncioTestCase):
    """A few real commands: each stops for what it needs and for nothing else."""

    async def test_verify_and_unverify_answer_their_refusals_without_a_job_queue(self):
        for command in ("unverify", "verify"):
            with self.subTest(command=command):
                update = MagicMock()
                update.message.reply_text = AsyncMock()
                update.message.reply_to_message.forum_topic_created = None
                update.message.reply_to_message.from_user.is_bot = True
                context = MagicMock()
                context.job_queue = None

                await _callback(command)(update, context)

                update.message.reply_text.assert_awaited_once_with("Nice try. Bots are born verified.")

    async def _assert_stopped(self, command, context, missing):
        update = MagicMock()
        update.message.reply_text = AsyncMock()

        with self.assertLogs(level=logging.DEBUG) as logs:
            await _callback(command)(update, context)

        errors = [r.getMessage() for r in logs.records if r.levelno >= logging.ERROR]
        self.assertEqual(errors, [f"Received /{command} command without {missing}"])
        update.message.reply_text.assert_not_awaited()
        self.assertEqual(context.bot_data.method_calls, [])

    async def test_schedule_does_nothing_without_a_job_queue(self):
        context = MagicMock()
        context.job_queue = None
        context.args = []

        await self._assert_stopped("schedule", context, "job queue")

    async def test_linksteam_does_nothing_without_user_data(self):
        context = MagicMock()
        context.user_data = None
        context.args = []

        await self._assert_stopped("linksteam", context, "user data")


class UneditedCommandTest(unittest.IsolatedAsyncioTestCase):
    """The guard lets a normal message through, without asking for more than the command uses."""

    async def _send(self, command, bot_data, user=True):
        update = MagicMock()
        update.message.reply_text = AsyncMock()
        update.message.reply_photo = AsyncMock()
        update.effective_chat.id = -100123
        if user:
            update.effective_user.id = 7
        else:
            update.effective_user = None
        context = MagicMock()
        context.bot_data = bot_data
        context.user_data = None
        context.job_queue = None
        callback = _callback(command)
        with patch(f"{callback.__module__}.get_bot_admins", return_value=[7], create=True):
            await callback(update, context)
        return update.message

    async def test_start_and_help_reply_without_a_user(self):
        for command in ("start", "help"):
            with self.subTest(command=command):
                message = await self._send(command, MagicMock(), user=False)

                message.reply_text.assert_awaited_once()

    async def test_onga_replies_without_a_user(self):
        message = await self._send("onga", MagicMock(), user=False)

        message.reply_photo.assert_awaited_once()

    async def test_authorize_authorizes_the_chat(self):
        bot_data = BotData()

        message = await self._send("authorize", bot_data)

        self.assertTrue(bot_data.is_authorized(-100123))
        message.reply_text.assert_awaited_once()

    async def test_deauthorize_deauthorizes_the_chat(self):
        bot_data = BotData()
        bot_data.authorize_chat(-100123)

        message = await self._send("deauthorize", bot_data)

        self.assertFalse(bot_data.is_authorized(-100123))
        message.reply_text.assert_awaited_once()

    async def test_authorization_commands_do_nothing_without_a_user(self):
        for command in ("authorize", "deauthorize"):
            with self.subTest(command=command):
                bot_data = MagicMock()

                message = await self._send(command, bot_data, user=False)

                message.reply_text.assert_not_awaited()
                self.assertEqual(bot_data.method_calls, [])


class RequiresTest(unittest.IsolatedAsyncioTestCase):
    """What an edited message cannot produce: a missing user, user data or job queue."""

    async def _run(self, needs, **missing):
        inner = AsyncMock()
        inner.__module__ = __name__
        inner.__name__ = "inner"
        update = MagicMock()
        context = MagicMock()
        for name in missing.get("update", ()):
            setattr(update, name, None)
        for name in missing.get("context", ()):
            setattr(context, name, None)
        guarded = requires("cmd", *needs)(inner)
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger(__name__).debug("so assertLogs has a record when nothing is missing")
            await guarded(update, context)
        errors = [(r.name, r.getMessage()) for r in logs.records if r.levelno >= logging.ERROR]
        return inner, errors

    async def test_runs_the_callback_when_nothing_is_missing(self):
        inner, errors = await self._run(tuple(Need))

        inner.assert_awaited_once()
        self.assertEqual(errors, [])

    async def test_names_the_one_thing_missing(self):
        cases = [
            (Need.USER, {"update": ["effective_user"]}, "user"),
            (Need.USER_DATA, {"context": ["user_data"]}, "user data"),
            (Need.JOB_QUEUE, {"context": ["job_queue"]}, "job queue"),
        ]
        for need, missing, name in cases:
            with self.subTest(need=need):
                inner, errors = await self._run((need,), **missing)

                inner.assert_not_awaited()
                self.assertEqual(errors, [(__name__, f"Received /cmd command without {name}")])

    async def test_names_everything_missing_in_one_line(self):
        inner, errors = await self._run(
            tuple(Need),
            update=["message", "effective_chat", "effective_user"],
            context=["user_data", "job_queue"],
        )

        inner.assert_not_awaited()
        self.assertEqual(
            errors, [(__name__, "Received /cmd command without message, chat, user, user data, job queue")]
        )

    async def test_ignores_what_the_command_does_not_need(self):
        inner, errors = await self._run((), update=["effective_user"], context=["user_data", "job_queue"])

        inner.assert_awaited_once()
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
