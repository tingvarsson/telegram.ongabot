import os
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from telegram import BotCommandScopeAllPrivateChats
from telegram.constants import ParseMode
from telegram.error import BadRequest, Conflict, NetworkError, TelegramError, TimedOut

from ongabot import ongabot
from ongabot.chat import Chat
from ongabot.ongabot import post_init, setup_bot_metadata
from ongabot.utils.polling import PollTracker
from ongabot.verification import VerificationVote
from tests.fake_clock import with_clock


class CompletePastEventsCallbackTest(unittest.IsolatedAsyncioTestCase):
    async def test_second_event_processed_when_closing_the_first_poll_fails(self):
        event1, event2 = _make_past_event("poll1", 1), _make_past_event("poll2", 2)
        chat = with_clock(MagicMock())
        chat.events = {event.event_date: event for event in (event1, event2)}
        chat.remove_pinned_poll = AsyncMock()
        context = _make_context(chat)
        context.bot.stop_poll = AsyncMock(side_effect=[TelegramError("poll has already been closed"), MagicMock()])

        await ongabot.complete_past_events_callback(context)

        for event in (event1, event2):
            event.mark_complete.assert_called_once()
            event.update_status_message.assert_awaited_once()
        # Both events should be unpinned regardless of the poll that could not be closed
        self.assertEqual(chat.remove_pinned_poll.call_count, 2)


class CompletePastEventsHappyPathTest(unittest.IsolatedAsyncioTestCase):
    async def test_events_completed_and_unpinned_on_success(self):
        event = MagicMock()
        event.completed = False
        event.event_date = date(2020, 1, 1)
        event.poll_id = "poll1"
        event.update_status_message = AsyncMock()

        chat = with_clock(MagicMock())
        chat.events = {date(2020, 1, 1): event}
        chat.remove_pinned_poll = AsyncMock()

        context = _make_context(chat)

        await ongabot.complete_past_events_callback(context)

        event.mark_complete.assert_called_once()
        event.update_status_message.assert_called_once_with(context.bot, unverified=chat.unverified)
        chat.remove_pinned_poll.assert_called_once_with("poll1")

    async def test_each_chat_completes_at_its_own_midnight(self):
        """Tokyo is already on the next day while UTC is still on the event's day."""
        event_date = date(2026, 10, 7)

        def chat_on(today):
            event = MagicMock(completed=False, cancelled=True, event_date=event_date, poll_id="poll")
            event.update_status_message = AsyncMock()
            chat = MagicMock(events={event_date: event})
            chat.today.return_value = today
            chat.remove_pinned_poll = AsyncMock()
            return chat, event

        tokyo_chat, tokyo_event = chat_on(date(2026, 10, 8))
        utc_chat, utc_event = chat_on(event_date)
        context = MagicMock()
        context.bot.stop_poll = AsyncMock()
        context.bot_data.chats = {1: tokyo_chat, 2: utc_chat}

        await ongabot.complete_past_events_callback(context)

        tokyo_event.mark_complete.assert_called_once()
        utc_event.mark_complete.assert_not_called()


def _make_past_event(poll_id: str, day: int, cancelled: bool = False):
    """A past, not-yet-completed event mock, with cancelled set explicitly.

    The recap guard reads event.cancelled, so it has to be a real bool rather than the
    truthy MagicMock attribute a bare mock would hand back.
    """
    event = MagicMock()
    event.completed = False
    event.cancelled = cancelled
    event.event_date = date(2020, 1, day)
    event.poll_id = poll_id
    event.update_status_message = AsyncMock()
    return event


def _make_context(chat):
    context = MagicMock()
    context.bot_data.chats = {"chat1": chat}
    context.bot.send_message = AsyncMock()
    context.bot.stop_poll = AsyncMock()
    return context


class CompletePastEventsRecapTest(unittest.IsolatedAsyncioTestCase):
    """The Banger Points recap posted when the daily sweep completes an event."""

    def _make_chat(self, *events):
        chat = with_clock(MagicMock())
        chat.chat_id = 42
        chat.events = {event.event_date: event for event in events}
        chat.remove_pinned_poll = AsyncMock()
        return chat

    async def test_recap_sent_for_a_newly_completed_event(self):
        event = _make_past_event("poll1", 1)
        chat = self._make_chat(event)
        context = _make_context(chat)

        with patch("ongabot.ongabot.render_event_recap_message", return_value="RECAP") as render:
            await ongabot.complete_past_events_callback(context)

        render.assert_called_once_with(chat, event)
        context.bot.send_message.assert_awaited_once()
        args, kwargs = context.bot.send_message.call_args
        self.assertEqual(args[0], 42)
        self.assertEqual(args[1], "RECAP")
        self.assertEqual(kwargs["parse_mode"], ParseMode.MARKDOWN_V2)
        self.assertIs(kwargs["disable_notification"], False)

    async def test_the_poll_is_closed_before_the_recap(self):
        """The recap must score the votes Telegram had when the poll closed."""
        event = _make_past_event("poll1", 1)
        chat = self._make_chat(event)
        context = _make_context(chat)
        final_poll = context.bot.stop_poll.return_value

        with patch("ongabot.ongabot.render_event_recap_message", return_value="RECAP") as render:
            render.side_effect = lambda *_: event.update_poll.assert_called_once_with(final_poll) or "RECAP"
            await ongabot.complete_past_events_callback(context)

        context.bot.send_message.assert_awaited_once()

    async def test_recap_in_quiet_hours_is_silent(self):
        # Completion runs just after the chat's midnight, so this is the usual case.
        chat = self._make_chat(_make_past_event("poll1", 1))
        chat.is_quiet.return_value = True
        context = _make_context(chat)

        with patch("ongabot.ongabot.render_event_recap_message", return_value="RECAP"):
            await ongabot.complete_past_events_callback(context)

        self.assertIs(context.bot.send_message.call_args.kwargs["disable_notification"], True)

    async def test_recap_not_resent_on_a_second_sweep(self):
        event = _make_past_event("poll1", 1)
        # The real mark_complete sets the flag; that is what gates the branch on re-runs,
        # including the run_once sweep 5s after every restart.
        event.mark_complete = MagicMock(side_effect=lambda: setattr(event, "completed", True))
        chat = self._make_chat(event)
        context = _make_context(chat)

        with patch("ongabot.ongabot.render_event_recap_message", return_value="RECAP"):
            await ongabot.complete_past_events_callback(context)
            await ongabot.complete_past_events_callback(context)

        context.bot.send_message.assert_awaited_once()

    async def test_no_recap_for_a_cancelled_event(self):
        event = _make_past_event("poll1", 1, cancelled=True)
        chat = self._make_chat(event)
        context = _make_context(chat)

        with patch("ongabot.ongabot.render_event_recap_message") as render:
            await ongabot.complete_past_events_callback(context)

        render.assert_not_called()
        context.bot.send_message.assert_not_awaited()
        # The event is still completed and unpinned, just not announced.
        event.mark_complete.assert_called_once()
        chat.remove_pinned_poll.assert_awaited_once_with("poll1")

    async def test_failed_recap_does_not_abort_the_rest_of_the_sweep(self):
        event1 = _make_past_event("poll1", 1)
        event2 = _make_past_event("poll2", 2)
        chat = self._make_chat(event1, event2)
        context = _make_context(chat)
        context.bot.send_message = AsyncMock(side_effect=[TelegramError("forbidden"), None])

        with patch("ongabot.ongabot.render_event_recap_message", return_value="RECAP"):
            await ongabot.complete_past_events_callback(context)

        event1.mark_complete.assert_called_once()
        event2.mark_complete.assert_called_once()
        self.assertEqual(context.bot.send_message.await_count, 2)


class RestrictDbPermissionsTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o022))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "ongabot.db"

    def test_an_existing_database_is_locked_down(self):
        self.path.touch(mode=0o644)
        ongabot.restrict_db_permissions(str(self.path))
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_a_database_created_later_is_private_from_the_start(self):
        ongabot.restrict_db_permissions(str(self.path))
        self.path.write_text("x")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_a_failed_chmod_does_not_stop_the_bot(self):
        with patch("os.chmod", side_effect=PermissionError("not the owner")):
            with self.assertLogs("ongabot.ongabot", level="WARNING"):
                ongabot.restrict_db_permissions(str(self.path))


class PostInitSchedulingFailsTest(unittest.IsolatedAsyncioTestCase):
    async def test_no_exception_propagates_when_schedule_all_event_jobs_raises(self):
        application = MagicMock()
        application.bot = AsyncMock()
        application.bot_data.schedule_all_event_jobs.side_effect = Exception("corrupt data")
        application.job_queue = MagicMock()

        # Should not raise
        await post_init(application)

        # Hourly event cleanup (from right after boot), the hourly CS2 sweep and poke
        # schedulers, the CS2 patch-notes poll and the healthcheck heartbeat are all registered.
        scheduled = [
            call.kwargs["name"]
            for calls in (
                application.job_queue.run_once.call_args_list,
                application.job_queue.run_daily.call_args_list,
                application.job_queue.run_repeating.call_args_list,
            )
            for call in calls
        ]
        self.assertEqual(
            sorted(scheduled),
            [
                "complete_past_events",
                "cs2_patchnotes_sweep",
                "cs2_sweeps",
                "healthcheck_heartbeat",
                "poke_schedule",
            ],
        )


class _HeartbeatFileTest(unittest.IsolatedAsyncioTestCase):
    """Points DB_PATH, and so the heartbeat file, into a temp dir."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(tmp.cleanup)
        db_path = os.path.join(tmp.name, "ongabot.db")
        env = patch.dict(os.environ, {"DB_PATH": db_path})
        env.start()
        self.addCleanup(env.stop)
        self.heartbeat = Path(db_path + ".heartbeat")


class HeartbeatCallbackTest(_HeartbeatFileTest):
    def _context(self, silence):
        """A job context whose tracker last saw getUpdates answered `silence` seconds ago."""
        tracker = MagicMock(spec=PollTracker)
        tracker.seconds_since_success.return_value = silence
        context = MagicMock()
        context.job.data = {"healthy": None, "polls": tracker}
        return context

    async def test_writes_heartbeat_while_getupdates_is_answered(self):
        context = self._context(silence=5)
        await ongabot.heartbeat_callback(context)
        self.assertTrue(self.heartbeat.exists())
        self.assertTrue(context.job.data["healthy"])

    async def test_no_heartbeat_before_the_first_getupdates_answer(self):
        context = self._context(silence=None)
        with self.assertLogs("ongabot.ongabot", level="WARNING") as logs:
            await ongabot.heartbeat_callback(context)
        self.assertFalse(self.heartbeat.exists())
        self.assertIn("has not answered getUpdates yet", logs.output[0])

    async def test_no_heartbeat_once_polling_has_gone_quiet(self):
        context = self._context(silence=ongabot.POLL_MAX_SILENCE.total_seconds() + 1)
        with self.assertLogs("ongabot.ongabot", level="WARNING") as logs:
            await ongabot.heartbeat_callback(context)
        self.assertFalse(self.heartbeat.exists())
        self.assertIn("last answered getUpdates 61s ago", logs.output[0])

    async def test_no_heartbeat_when_file_cannot_be_written(self):
        context = self._context(silence=5)
        with patch.dict(os.environ, {"DB_PATH": "/nonexistent-dir/ongabot.db"}):
            with self.assertLogs("ongabot.ongabot", level="WARNING") as logs:
                await ongabot.heartbeat_callback(context)
        self.assertIn("cannot write", logs.output[0])
        self.assertFalse(context.job.data["healthy"])

    async def test_logs_only_when_health_flips(self):
        context = self._context(silence=5)
        tracker = context.job.data["polls"]
        with self.assertLogs("ongabot.ongabot", level="INFO") as logs:
            await ongabot.heartbeat_callback(context)
            await ongabot.heartbeat_callback(context)
            tracker.seconds_since_success.return_value = 600
            await ongabot.heartbeat_callback(context)
            await ongabot.heartbeat_callback(context)
            tracker.seconds_since_success.return_value = 5
            await ongabot.heartbeat_callback(context)
        # healthy, stopped, recovered - the repeated states log nothing at INFO or above.
        self.assertEqual([record.levelname for record in logs.records], ["INFO", "WARNING", "INFO"])

    async def test_post_init_hands_the_job_the_poll_tracker(self):
        application = MagicMock()
        application.bot = AsyncMock()
        application.job_queue = MagicMock()

        await post_init(application)

        heartbeat = [
            call
            for call in application.job_queue.run_repeating.call_args_list
            if call.kwargs["name"] == "healthcheck_heartbeat"
        ]
        self.assertIs(heartbeat[0].kwargs["data"]["polls"], ongabot.POLL_TRACKER)


class ClearStaleHeartbeatTest(_HeartbeatFileTest):
    def test_removes_a_stale_heartbeat(self):
        self.heartbeat.write_text("stale", encoding="utf-8")
        ongabot.clear_stale_heartbeat()
        self.assertFalse(self.heartbeat.exists())

    def test_a_heartbeat_it_cannot_remove_does_not_stop_startup(self):
        with patch.object(ongabot, "clear_heartbeat", side_effect=PermissionError("read-only")):
            with self.assertLogs("ongabot.ongabot", level="WARNING") as logs:
                ongabot.clear_stale_heartbeat()
        self.assertIn("stale heartbeat", logs.output[0])


class PostInitVerificationVotesTest(unittest.IsolatedAsyncioTestCase):
    async def test_open_verification_votes_get_their_close_jobs_back(self):
        chat = Chat(1)
        chat.add_verification_vote(VerificationVote("vote1", 1, 100, 42, "Will", True, datetime.now(timezone.utc)))
        application = MagicMock()
        application.bot = AsyncMock()
        application.bot_data.chats = {1: chat}
        application.job_queue = MagicMock()

        await post_init(application)

        names = [call.kwargs["name"] for call in application.job_queue.run_once.call_args_list]
        self.assertIn("verification_vote:vote1", names)


class PostInitMetadataWiringTest(unittest.IsolatedAsyncioTestCase):
    async def test_post_init_registers_bot_metadata(self):
        application = MagicMock()
        application.bot_data.schedule_all_event_jobs.return_value = None
        application.job_queue = MagicMock()
        application.bot = AsyncMock()

        await post_init(application)

        self.assertEqual(application.bot.set_my_commands.await_count, 2)
        application.bot.set_my_description.assert_called_once()
        application.bot.set_my_short_description.assert_called_once()

    async def test_post_init_registers_bot_metadata_when_job_queue_unavailable(self):
        application = MagicMock()
        application.bot_data.schedule_all_event_jobs.return_value = None
        application.job_queue = None
        application.bot = AsyncMock()

        await post_init(application)

        self.assertEqual(application.bot.set_my_commands.await_count, 2)
        application.bot.set_my_description.assert_called_once()
        application.bot.set_my_short_description.assert_called_once()


class SetupBotMetadataTest(unittest.IsolatedAsyncioTestCase):
    async def test_calls_all_three_api_methods_on_success(self):
        bot = AsyncMock()
        await setup_bot_metadata(bot)
        self.assertEqual(bot.set_my_commands.await_count, 2)
        bot.set_my_description.assert_called_once()
        bot.set_my_short_description.assert_called_once()

    async def test_private_chat_menu_lists_only_private_commands(self):
        bot = AsyncMock()
        await setup_bot_metadata(bot)
        private_call = bot.set_my_commands.await_args_list[1]
        self.assertIsInstance(private_call.kwargs["scope"], BotCommandScopeAllPrivateChats)
        self.assertEqual(
            [command.command for command in private_call.args[0]],
            ["help", "statistics", "leaderboard", "shrink", "cs2", "linksteam", "unlinksteam"],
        )

    async def test_only_debug_is_sent_without_the_group_seeing_it(self):
        bot = AsyncMock()
        await setup_bot_metadata(bot)
        group_menu = [command.to_dict() for command in bot.set_my_commands.await_args_list[0].args[0]]
        self.assertEqual([entry["command"] for entry in group_menu if entry.get("is_ephemeral")], ["debug"])

    async def test_continues_when_set_my_commands_raises(self):
        bot = AsyncMock()
        bot.set_my_commands.side_effect = TelegramError("network error")
        await setup_bot_metadata(bot)  # must not raise
        bot.set_my_description.assert_called_once()
        bot.set_my_short_description.assert_called_once()

    async def test_continues_when_set_my_description_raises(self):
        bot = AsyncMock()
        bot.set_my_description.side_effect = TelegramError("network error")
        await setup_bot_metadata(bot)  # must not raise
        self.assertEqual(bot.set_my_commands.await_count, 2)
        bot.set_my_short_description.assert_called_once()

    async def test_continues_when_set_my_short_description_raises(self):
        bot = AsyncMock()
        bot.set_my_short_description.side_effect = TelegramError("network error")
        await setup_bot_metadata(bot)  # must not raise
        self.assertEqual(bot.set_my_commands.await_count, 2)
        bot.set_my_description.assert_called_once()


class AnnounceNewVersionTest(unittest.IsolatedAsyncioTestCase):
    async def test_sends_message_to_all_authorized_chats(self):
        bot = AsyncMock()
        bot_data = MagicMock()
        bot_data.authorized_chats = {101, 202}

        await ongabot._announce_new_version(bot, bot_data, "1.1.0", "1.2.0")

        self.assertEqual(bot.send_message.call_count, 2)
        sent_chat_ids = {call.kwargs["chat_id"] for call in bot.send_message.call_args_list}
        self.assertEqual(sent_chat_ids, {101, 202})

    async def test_a_chat_in_quiet_hours_gets_it_silently(self):
        bot = AsyncMock()
        bot_data = MagicMock()
        bot_data.authorized_chats = {101, 202}
        bot_data.is_quiet.side_effect = lambda chat_id: chat_id == 101

        await ongabot._announce_new_version(bot, bot_data, "1.1.0", "1.2.0")

        silent = {
            call.kwargs["chat_id"]: call.kwargs["disable_notification"] for call in bot.send_message.call_args_list
        }
        self.assertEqual(silent, {101: True, 202: False})

    async def test_continues_when_one_chat_raises_telegram_error(self):
        from telegram.error import TelegramError

        bot = AsyncMock()
        bot.send_message.side_effect = [TelegramError("forbidden"), None]
        bot_data = MagicMock()
        bot_data.authorized_chats = {101, 202}

        await ongabot._announce_new_version(bot, bot_data, "1.1.0", "1.2.0")

        self.assertEqual(bot.send_message.call_count, 2)

    async def test_message_contains_new_version(self):
        bot = AsyncMock()
        bot_data = MagicMock()
        bot_data.authorized_chats = {101}

        await ongabot._announce_new_version(bot, bot_data, "1.1.0", "1.2.0")

        text = bot.send_message.call_args.kwargs["text"]
        self.assertIn("1.2.0", text)

    async def _announce_with_delta(self, bot):
        """Announce a real changelog delta - the repo CHANGELOG.md is not readable from here."""
        bot_data = MagicMock()
        bot_data.authorized_chats = {101}
        delta = "## [1.2.0] - 2026-05-24\n\n### Fixed\n\n- Big fix\n"
        with patch("ongabot.ongabot.get_changelog_delta", return_value=delta):
            await ongabot._announce_new_version(bot, bot_data, "1.1.0", "1.2.0")

    async def test_announcement_is_sent_as_html(self):
        bot = AsyncMock()
        await self._announce_with_delta(bot)
        self.assertEqual(bot.send_message.call_args.kwargs["parse_mode"], ParseMode.HTML)

    async def test_announcement_collapses_the_changelog_body(self):
        """The upgrade notice is pushed unprompted to every chat, so it must stay small."""
        bot = AsyncMock()
        await self._announce_with_delta(bot)
        self.assertIn("<blockquote", bot.send_message.call_args.kwargs["text"])

    async def test_announcement_keeps_the_version_line_visible_above_the_blockquote(self):
        bot = AsyncMock()
        await self._announce_with_delta(bot)
        text = bot.send_message.call_args.kwargs["text"]
        self.assertIn("1.2.0", text.split("<blockquote")[0])

    async def test_announcement_disables_link_previews(self):
        bot = AsyncMock()
        await self._announce_with_delta(bot)
        self.assertTrue(bot.send_message.call_args.kwargs["link_preview_options"].is_disabled)

    async def test_a_rejected_html_announcement_falls_back_to_plain_text(self):
        bot = AsyncMock()
        bot.send_message.side_effect = [BadRequest("can't parse entities"), None]
        await self._announce_with_delta(bot)
        self.assertEqual(bot.send_message.call_count, 2)
        self.assertIsNone(bot.send_message.call_args.kwargs.get("parse_mode"))
        self.assertNotIn("<blockquote", bot.send_message.call_args.kwargs["text"])
        self.assertIn("Big fix", bot.send_message.call_args.kwargs["text"])

    async def test_no_messages_sent_when_no_authorized_chats(self):
        bot = AsyncMock()
        bot_data = MagicMock()
        bot_data.authorized_chats = set()

        await ongabot._announce_new_version(bot, bot_data, "1.1.0", "1.2.0")

        bot.send_message.assert_not_called()


class PostInitVersionTrackingTest(unittest.IsolatedAsyncioTestCase):
    def _make_application(self, stored_version):
        application = MagicMock()
        application.bot = AsyncMock()
        application.bot_data.last_known_version = stored_version
        application.bot_data.authorized_chats = {101}
        application.bot_data.schedule_all_event_jobs.return_value = None
        application.job_queue = MagicMock()
        return application

    async def test_announces_when_version_changed(self):
        application = self._make_application(stored_version="1.1.0")
        with patch.object(ongabot, "CURRENT_VERSION", "1.2.0"):
            await post_init(application)
        application.bot.send_message.assert_called_once()

    async def test_no_announcement_when_version_unchanged(self):
        application = self._make_application(stored_version="1.2.0")
        with patch.object(ongabot, "CURRENT_VERSION", "1.2.0"):
            await post_init(application)
        application.bot.send_message.assert_not_called()

    async def test_no_announcement_on_first_run_stores_version(self):
        application = self._make_application(stored_version=None)
        with patch.object(ongabot, "CURRENT_VERSION", "1.2.0"):
            await post_init(application)
        application.bot.send_message.assert_not_called()
        self.assertEqual(application.bot_data.last_known_version, "1.2.0")

    async def test_updates_stored_version_after_announcement(self):
        application = self._make_application(stored_version="1.1.0")
        with patch.object(ongabot, "CURRENT_VERSION", "1.2.0"):
            await post_init(application)
        self.assertEqual(application.bot_data.last_known_version, "1.2.0")

    async def test_no_announcement_on_dev_build(self):
        application = self._make_application(stored_version="1.2.0")
        with patch.object(ongabot, "CURRENT_VERSION", "1.2.0+dev"):
            await post_init(application)
        application.bot.send_message.assert_not_called()
        self.assertEqual(application.bot_data.last_known_version, "1.2.0")

    async def test_dev_build_does_not_seed_version_when_none(self):
        application = self._make_application(stored_version=None)
        with patch.object(ongabot, "CURRENT_VERSION", "1.2.0+dev"):
            await post_init(application)
        application.bot.send_message.assert_not_called()
        self.assertIsNone(application.bot_data.last_known_version)


class ErrorHandlerTest(unittest.IsolatedAsyncioTestCase):
    async def test_logs_the_traceback_at_error_level(self):
        try:
            raise RuntimeError("boom")
        except RuntimeError as e:
            raised = e
        context = MagicMock()
        context.error = raised

        with self.assertLogs(ongabot.logger, level="ERROR") as logs:
            await ongabot.error("the update", context)

        record = logs.records[0]
        self.assertEqual(record.levelname, "ERROR")
        self.assertIs(record.exc_info[1], raised)
        self.assertIn("Traceback", logs.output[0])

    async def test_a_polling_network_error_is_one_warning_line(self):
        # run_polling hands getUpdates failures over with no update and no job
        for raised in (NetworkError("Bad Gateway"), TimedOut(), Conflict("terminated by other")):
            with self.subTest(error=type(raised).__name__):
                context = MagicMock()
                context.job = None
                context.error = raised

                with self.assertLogs(ongabot.logger, level="WARNING") as logs:
                    await ongabot.error(None, context)

                self.assertEqual(len(logs.records), 1)
                record = logs.records[0]
                self.assertEqual(record.levelname, "WARNING")
                self.assertIsNone(record.exc_info)
                self.assertIn(str(raised), record.getMessage())

    async def test_a_network_error_in_a_handler_or_job_keeps_the_traceback(self):
        for update, job in (("the update", None), (None, MagicMock(name="job"))):
            with self.subTest(update=update, job=job):
                context = MagicMock()
                context.job = job
                context.error = NetworkError("Bad Gateway")

                with self.assertLogs(ongabot.logger, level="WARNING") as logs:
                    await ongabot.error(update, context)

                record = logs.records[0]
                self.assertEqual(record.levelname, "ERROR")
                self.assertIs(record.exc_info[1], context.error)

    async def test_any_other_polling_error_keeps_the_traceback(self):
        context = MagicMock()
        context.job = None
        context.error = RuntimeError("boom")

        with self.assertLogs(ongabot.logger, level="WARNING") as logs:
            await ongabot.error(None, context)

        self.assertEqual(logs.records[0].levelname, "ERROR")


if __name__ == "__main__":
    unittest.main()
