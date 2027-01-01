import os
import tempfile
import unittest
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from ongabot import ongabot, poke, verification
from ongabot.chat import Chat
from ongabot.debug import MAX_ROWS, OTHER_JOB, describe_database, job_label, jobs_of_chat, render_debug_message
from ongabot.eventjob import EventJob
from ongabot.handler import eventpollanswerhandler
from tests import message_fixtures
from tests.message_fixtures import CHAT_ID
from tests.telegram_markup import check_markdown_v2

OTHER_CHAT_ID = 4242  # starts with CHAT_ID, so matching on a job-name prefix would mix them up
UTC = timezone.utc


def _job(name, next_t=datetime(2026, 9, 20, 18, 0, tzinfo=UTC), chat_id=CHAT_ID):
    return SimpleNamespace(name=name, next_t=next_t, chat_id=chat_id)


def _queue(*jobs):
    queue = MagicMock()
    queue.jobs.return_value = jobs
    return queue


def _render(chat, jobs=(), database="1.0 KB"):
    return check_markdown_v2(render_debug_message(chat, jobs, database))


def _chat(zone="Europe/Stockholm"):
    chat = Chat(CHAT_ID)
    chat.timezone_name = zone
    return chat


class JobsOfChatTest(unittest.TestCase):
    def test_keeps_only_jobs_tied_to_the_chat(self):
        mine = _job("poke_42_2026-09-16")
        queue = _queue(mine, _job("poke_4242_2026-09-16", chat_id=OTHER_CHAT_ID), _job("cs2_sweeps", chat_id=None))

        self.assertEqual(jobs_of_chat(queue, CHAT_ID), [mine])

    def test_a_job_naming_the_chat_without_its_id_is_left_out(self):
        self.assertEqual(jobs_of_chat(_queue(_job("poke_42_2026-09-16", chat_id=None)), CHAT_ID), [])

    def test_sorts_by_next_run_with_unscheduled_jobs_last(self):
        late = _job("late", datetime(2026, 9, 21, tzinfo=UTC))
        early = _job("early", datetime(2026, 9, 20, tzinfo=UTC))
        never = _job("never", None)

        self.assertEqual(jobs_of_chat(_queue(never, late, early), CHAT_ID), [early, late, never])


class JobLabelTest(unittest.TestCase):
    """The jobs scheduled in _scheduled_names() each have a label, and an unlabelled job is not named.

    That list is kept by hand: add any new function that schedules a job for a chat to it.
    """

    def _scheduled_names(self):
        queue = MagicMock()
        queue.get_jobs_by_name.return_value = []
        now = datetime.now(UTC)
        tomorrow = (now + timedelta(days=1)).date()

        # Its last trigger was missed, which also schedules the catch-up job.
        chat = Chat(CHAT_ID)
        chat.event_job = EventJob(CHAT_ID)
        chat.event_job.last_triggered_on = date(2026, 9, 6)
        chat.schedule_event_job(queue, MagicMock(), now=datetime(2026, 9, 14, 9, 0, tzinfo=UTC))

        ongabot.schedule_cs2_sweep(queue, CHAT_ID, tomorrow, time(18, 30), UTC)
        event = message_fixtures.event(tomorrow, [], [])
        event.completed = False
        poke.schedule_poke(queue, CHAT_ID, event, now)
        verification.schedule_close(
            queue, verification.VerificationVote("p1", CHAT_ID, 1, 1, "Will", True, now + timedelta(hours=1))
        )
        eventpollanswerhandler._schedule_retraction_reply(queue, CHAT_ID, "p1", 7)
        calls = queue.run_daily.call_args_list + queue.run_repeating.call_args_list + queue.run_once.call_args_list
        for call in calls:
            self.assertEqual(call.kwargs["chat_id"], CHAT_ID)
        return [call.kwargs["name"] for call in calls]

    def test_every_scheduled_job_has_its_own_label(self):
        names = self._scheduled_names()

        labels = [job_label(name) for name in names]

        self.assertEqual(len(names), 6)
        self.assertNotIn(OTHER_JOB, labels)
        self.assertEqual(len(set(labels)), len(names))

    def test_an_unknown_job_is_not_named(self):
        for name in ("secret_internal_42", "", None):
            with self.subTest(name=name):
                self.assertEqual(job_label(name), OTHER_JOB)


class DescribeDatabaseTest(unittest.TestCase):
    def _describe(self, path):
        with patch.dict(os.environ, {"DB_PATH": str(path)}):
            return describe_database()

    def test_shows_the_size_in_a_readable_unit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bot.db"
            for size, shown in ((0, "0 bytes"), (812, "812 bytes"), (1536, "1.5 KB"), (3 * 1024 * 1024, "3.0 MB")):
                with self.subTest(size=size):
                    path.write_bytes(b"x" * size)
                    self.assertEqual(self._describe(path), shown)

    def test_a_missing_file_says_so_without_its_path(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(self._describe(Path(directory) / "nope.db"), "No database file")

    def test_an_unreadable_file_says_so_without_its_path(self):
        with patch("ongabot.debug.os.path.getsize", side_effect=PermissionError("/secret/bot.db")):
            self.assertEqual(self._describe("/secret/bot.db"), "Can't read the database file")


class RenderDebugMessageTest(unittest.TestCase):
    def test_an_empty_chat_says_what_is_missing(self):
        text = _render(Chat(CHAT_ID), database="No database file")

        for missing in ("No schedule", "No open events", "No pending jobs", "No database file"):
            self.assertIn(missing, text)

    def test_shows_the_schedule_and_its_next_trigger_in_the_chats_timezone(self):
        chat = _chat()
        chat.event_job = EventJob(CHAT_ID, "sunday", "wednesday", time(19, 0), 4)

        text = _render(chat, [_job(chat.event_job.job_name)])

        self.assertIn("Every Sunday at 20:00: poll for Wednesday 19:00, 4 slots", text)
        self.assertIn("Next trigger: 2026-09-20 20:00", text)
        self.assertIn("Times are in Europe/Stockholm", text)

    def test_the_catch_up_job_is_not_the_next_trigger(self):
        chat = _chat()
        chat.event_job = EventJob(CHAT_ID)

        text = _render(chat, [_job(f"{chat.event_job.job_name}_catchup")])

        self.assertIn("Next trigger: not in the job queue", text)

    def test_a_job_without_a_next_run_says_so(self):
        chat = _chat()
        chat.event_job = EventJob(CHAT_ID)

        text = _render(chat, [_job(chat.event_job.job_name, None)])

        self.assertIn("Next trigger: no next run", text)
        self.assertIn("Weekly poll: no next run", text)

    def test_a_job_whose_scheduler_has_not_started_has_no_next_run(self):
        # PTB's Job.next_t raises AttributeError until the JobQueue is started.
        text = _render(_chat(), [SimpleNamespace(name="poke_42_2026-09-16", chat_id=CHAT_ID)])

        self.assertIn("no next run", text)

    def test_follows_the_bot_default_zone_when_the_chat_has_none(self):
        with patch.dict(os.environ, {"BOT_TIMEZONE": "Asia/Tokyo"}):
            text = _render(Chat(CHAT_ID), [_job("poke_42_2026-09-16")])

        self.assertIn("Times are in Asia/Tokyo", text)
        self.assertIn("2026-09-21 03:00", text)

    def test_lists_open_events_by_date_with_their_votes(self):
        chat = message_fixtures.chat()
        latest = message_fixtures.latest_event(chat)
        latest.completed = False
        later = message_fixtures.event(latest.event_date + timedelta(days=7), message_fixtures.users()[:1], [(0,)])
        later.completed = False
        # Added first, so the order shown can't come from the dict.
        chat.events = {later.event_date: later, **chat.events}

        text = _render(chat)

        # Three of the four answers on the latest event are votes, one is retracted.
        self.assertIn("2026-09-16 18:30: 3 votes\n", text)
        self.assertIn("2026-09-23 18:30: 1 vote\n", text)
        self.assertLess(text.index("2026-09-16"), text.index("2026-09-23"))
        self.assertNotIn("2026-09-09", text)  # completed

    def test_never_shows_ids_or_names(self):
        chat = message_fixtures.chat()
        chat.chat_id = -100987654
        message_fixtures.latest_event(chat).completed = False
        names = ["poke_-100987654_x", "vote_retracted:poll-77:555", "verification_vote:poll-77", "odd_-100987654"]

        text = _render(chat, [_job(name) for name in names])

        for private in ("987654", "555", "poll-", "odd", "Tommy"):
            self.assertNotIn(private, text)

    def test_long_lists_are_cut_and_fit_one_message(self):
        chat = message_fixtures.chat()
        chat.event_job = EventJob(CHAT_ID)
        users = message_fixtures.users()
        for day in range(200):
            event = message_fixtures.event(date(2027, 1, 1) + timedelta(days=day), users, [(0,)] * 4)
            event.completed = False
            chat.events[event.event_date] = event
        jobs = [_job(f"poke_42_{n}") for n in range(300)]

        raw = render_debug_message(chat, jobs, "1.0 KB")
        text = check_markdown_v2(raw)

        self.assertLessEqual(len(raw), 4096)
        self.assertIn(f"and {200 - MAX_ROWS} more", text)
        self.assertIn(f"and {300 - MAX_ROWS} more", text)

    def test_times_follow_daylight_saving(self):
        winter = datetime(2026, 12, 20, 19, 0, tzinfo=ZoneInfo("UTC"))

        self.assertIn("2026-12-20 20:00", _render(_chat(), [_job("poke_42_x", winter)]))


if __name__ == "__main__":
    unittest.main()
