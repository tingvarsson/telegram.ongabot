"""The /debug message: what the bot has stored and scheduled for one chat.

Only the bot admin who asks sees it, but it may get copied elsewhere, so it never shows ids,
internal job names, file paths or anything about another chat.
"""

import logging
import os
from datetime import datetime, tzinfo
from typing import Iterable, List, Optional, Sequence

from telegram.ext import Job, JobQueue
from telegram.helpers import escape_markdown

from chat import Chat
from event import Event
from eventjob import TRIGGER_TIME
from utils.database import database_path

_logger = logging.getLogger(__name__)

# Open events and pending jobs listed before the rest is only counted. Far more than a chat
# normally has, and keeps the message well inside Telegram's length limit.
MAX_ROWS = 20

# What each job is called in the message, by how its name starts. Job names hold chat, poll and
# user ids, so they are never shown themselves.
_JOB_LABELS = {
    "weeky_event_": "Weekly poll",  # typo as in EventJob.job_name
    "cs2_sweep_": "CS2 results check",
    "poke_": "Game-day poke",
    "verification_vote:": "Close of a verification vote",
    "vote_retracted:": "Reply to a retracted vote",
}
_CATCHUP_SUFFIX = "_catchup"
_CATCHUP_LABEL = "Missed weekly poll"
OTHER_JOB = "Other job"


def _next_run_time(job: Job) -> Optional[datetime]:
    """When job runs next, or None. Job.next_t raises until the job queue has been started."""
    return getattr(job, "next_t", None)


def jobs_of_chat(job_queue: JobQueue, chat_id: int) -> List[Job]:
    """The pending jobs that belong to chat_id, soonest first, with those without a next run last.

    Every job the bot schedules for a chat carries its chat_id. Any other job is left out, since
    a name that merely looks like this chat's is no proof.
    """
    pending = job_queue.jobs()
    jobs = [job for job in pending if job.chat_id == chat_id]
    _logger.debug("%d of %d pending jobs belong to chat_id=%s", len(jobs), len(pending), chat_id)

    def sort_key(job: Job) -> "tuple[bool, float]":
        next_run = _next_run_time(job)
        return next_run is None, next_run.timestamp() if next_run else 0.0

    return sorted(jobs, key=sort_key)


def job_label(name: Optional[str]) -> str:
    """A readable name for a job, which gives away none of the ids in its real one."""
    for prefix, label in _JOB_LABELS.items():
        if name and name.startswith(prefix):
            return _CATCHUP_LABEL if name.endswith(_CATCHUP_SUFFIX) else label
    _logger.warning("No label for job name %r; showing it as %r", name, OTHER_JOB)
    return OTHER_JOB


def describe_database() -> str:
    """The size of the database file, or why there is none to show. Never includes its path."""
    path = database_path()
    try:
        size = os.path.getsize(path)
    except FileNotFoundError:
        # Normal for a new bot: the file is first written some time after the first start.
        _logger.info("No database file at %s", path)
        return "No database file"
    except OSError as e:
        _logger.warning("Could not read the size of the database file: %s", e)
        return "Can't read the database file"
    if size < 1024:
        return f"{size} bytes"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def _format_next_run(job: Job, tz: tzinfo) -> str:
    next_run = _next_run_time(job)
    return f"{next_run.astimezone(tz):%Y-%m-%d %H:%M}" if next_run else "no next run"


def _schedule_lines(chat: Chat, jobs: Iterable[Job]) -> List[str]:
    event_job = chat.event_job
    if event_job is None:
        return ["No schedule"]
    # A stored schedule without its job would never post a poll, so that is told apart.
    weekly = next((job for job in jobs if job.name == event_job.job_name), None)
    next_trigger = _format_next_run(weekly, chat.tz) if weekly else "not in the job queue"
    return [
        f"Every {event_job.trigger_on.capitalize()} at {TRIGGER_TIME:%H:%M}: poll for "
        f"{event_job.event_day.capitalize()} {event_job.start_time:%H:%M}, {event_job.num_slots} slots",
        f"Next trigger: {next_trigger}",
    ]


def _event_line(event: Event) -> str:
    votes = len(event.voted_user_ids())
    return f"{event.event_date} {event.start_time:%H:%M}: {votes} vote{'' if votes == 1 else 's'}"


def _listed(rows: Sequence[str], empty: str) -> List[str]:
    """rows as a bullet list cut at MAX_ROWS, or empty when there are none."""
    if not rows:
        return [empty]
    lines = [f"• {row}" for row in rows[:MAX_ROWS]]
    if len(rows) > MAX_ROWS:
        lines.append(f"and {len(rows) - MAX_ROWS} more")
    return lines


def render_debug_message(chat: Chat, jobs: Sequence[Job], database: str) -> str:
    """Render the MarkdownV2 reply to /debug, with every time in the chat's timezone.

    jobs are this chat's own (see jobs_of_chat) and database comes from describe_database.
    """
    tz = chat.tz
    events = sorted(chat.active_events, key=lambda event: event.event_date)
    sections = [
        ("Weekly schedule", _schedule_lines(chat, jobs)),
        ("Open events", _listed([_event_line(event) for event in events], "No open events")),
        (
            "Pending jobs",
            _listed([f"{job_label(job.name)}: {_format_next_run(job, tz)}" for job in jobs], "No pending jobs"),
        ),
        ("Database", [database]),
    ]
    blocks = ["*__Debug__*\n" + escape_markdown(f"Times are in {tz}", version=2)]
    blocks += [f"*{title}*\n" + escape_markdown("\n".join(lines), version=2) for title, lines in sections]
    return "\n\n".join(blocks)
