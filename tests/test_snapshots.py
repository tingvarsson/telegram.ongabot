"""The text of every bot message, pinned in tests/snapshots/ so a change to one is a PR diff.

Each snapshot is the *visible* text a chat shows, with markup already applied, so the diff reads
like the message and not like escaped MarkdownV2. Whether the markup itself is valid is
test_message_markup's job. After an intended change, run `make snapshots` to rewrite the files,
then review the diff like any other code change.

The width test guards the other thing that only ever showed up on a phone: a code-block table
wider than a phone screen wraps every row and becomes unreadable.
"""

import difflib
import os
import re
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Dict, List, Tuple
from unittest.mock import patch

from telegram import User

from ongabot import quips
from ongabot.chat import Chat
from ongabot.cs2.format import format_session
from ongabot.cs2.patchnotesformat import render_patch_notes_html
from ongabot.cs2.session import Cs2Session
from ongabot.debug import render_debug_message
from ongabot.eventjob import EventJob
from ongabot.gifs.moments import cs2_verdict, stack_full_text
from ongabot.handler.shortcommandhandler import render_short_message
from ongabot.handler.updateeventcommandhandler import render_vote_again_message
from ongabot.poke import render_poke_message
from ongabot.shrink import render_shrink_message
from ongabot.utils import helper
from ongabot.utils.changelogformat import CHANGELOG_HEADING, render_changelog_html
from ongabot.utils.points import render_event_recap_message, render_leaderboard_message
from ongabot.utils.codeblock import LARGE_FONT_COLUMNS, SMALL_FONT_COLUMNS, SMALL_FONT_MIN_ROWS, visible_width
from ongabot.utils.statistics import render_statistics_message
from ongabot.verification import VerificationVote, badged, poll_question, verdict_text
from ongabot.youtube.selection import SelectedVideo, Window
from tests import message_fixtures
from tests.telegram_markup import check_html, check_markdown_v2, check_plain_text

SNAPSHOT_DIR = Path(__file__).parent / "snapshots"
UPDATE_SNAPSHOTS = os.environ.get("UPDATE_SNAPSHOTS") == "1"
MESSAGE_SEPARATOR = "\n\n---- next message ----\n\n"

# Some renders show dates in the server's local time on purpose (a patch note shows the date the
# group saw it), so the snapshots pin one zone. Otherwise a UTC CI runner renders the day before.
SNAPSHOT_TZ = "Europe/Stockholm"

# The phone limits (28 columns in the large code font, 34 in the small one it switches to at 7
# wide rows) were measured live; see ongabot/utils/codeblock.py.

# Code blocks allowed past the phone width, keyed by (render name, block index). Each is pinned
# at its width today, so it cannot get any wider unnoticed.
WIDE_CODE_BLOCKS: Dict[Tuple[str, int], int] = {
    # /statistics is the one deliberate exception: a wide tap-to-sort table read sideways.
    ("statistics", 0): 67,
    ("statistics", 1): 67,
}

# Fixed, so the snapshot changes when the renderer does and not when CHANGELOG.md grows.
SAMPLE_CHANGELOG = """## [1.4.0] - 2026-09-20

### Added

- `/cs2patches on` posts CS2 patch notes in the chat as Valve releases them.

### Fixed

- `/statistics` no longer wraps on narrow phones.

## [1.3.0] - 2026-09-01

### Changed

- **Banger Points** recap after every event, see [the rules](https://example.com/rules).
"""

_CODE_BLOCK_RE = re.compile(r"```\n?(.*?)```", re.DOTALL)
_MARKDOWN_ESCAPE_RE = re.compile(r"\\(.)")

# name -> (checker that returns the visible text, renderer returning the raw messages)
Render = Tuple[Callable[[str], str], Callable[[], List[str]]]


def _poll_status(state: str) -> List[str]:
    """The status message in one event state, with the last slot one short of, or at, a full stack."""
    event = message_fixtures.latest_event(message_fixtures.chat())
    event.completed = state != "open"
    event.cancelled = state == "cancelled"
    event.replaced = state == "replaced"
    event.poll.options[2].voter_count = 4 if state == "open" else 5
    return [event._create_status_message_text(chat_member_count=9)]


def _unverified_chat() -> Chat:
    """The fixture chat with its first voter and the hostile name voted unverified."""
    chat = message_fixtures.chat()
    chat.set_unverified(1, "Tommy", True)
    chat.set_unverified(4, message_fixtures.NASTY, True)
    return chat


def _poll_status_unverified() -> List[str]:
    chat = _unverified_chat()
    event = message_fixtures.latest_event(chat)
    event.completed = False
    return [event._create_status_message_text(chat_member_count=9, unverified=chat.unverified)]


def _vote_again() -> List[str]:
    """The message after /updateevent, tagging everyone whose vote went with the old poll."""
    chat = _unverified_chat()
    return [render_vote_again_message(message_fixtures.latest_event(chat), message_fixtures.users(), chat.unverified)]


def _verification_votes() -> List[str]:
    """Both poll questions, then the verdict for every outcome."""
    messages = [poll_question("Will", unverify=True), poll_question("Will", unverify=False)]
    for unverify in (True, False):
        vote = VerificationVote("p", 1, 1, 42, "Will", unverify, datetime(2026, 9, 30, tzinfo=timezone.utc))
        messages += [verdict_text(vote, yes=3, no=1), verdict_text(vote, yes=2, no=0)]
    return messages


def _event_recap() -> List[str]:
    chat = message_fixtures.chat()
    return [render_event_recap_message(chat, message_fixtures.latest_event(chat))]


def _vote_replies() -> List[str]:
    """One reply per path in the vote-reply matrix, banter and headlines pinned to each pool's
    first line, plus the slot verdicts on a 5-slot poll."""
    first_line = lambda kind: quips.POOLS[kind][0]  # noqa: E731
    first_headline = lambda path: quips.HEADLINES[path][0]  # noqa: E731
    with (
        patch("ongabot.quips.next_banter", side_effect=first_line),
        patch("ongabot.quips.next_headline", side_effect=first_headline),
    ):
        replies = [quips.build_vote_reply("Alice", None, new) for new in quips.Answer]
        replies += [quips.build_vote_reply("Alice", previous, new) for previous in quips.Answer for new in quips.Answer]
        replies += [quips.build_retraction_reply("Alice", previous) for previous in quips.Answer]
        # The slot verdicts: every slot, some slots, switching in to game, moving up and down.
        game = quips.Answer.GAME
        replies += [
            quips.build_vote_reply("Alice", None, game, slots=5, num_slots=5),
            quips.build_vote_reply("Alice", None, game, slots=2, num_slots=5),
            quips.build_vote_reply("Alice", quips.Answer.MAYBE, game, slots=1, num_slots=5),
            quips.build_vote_reply("Alice", quips.Answer.NO_OP, game, slots=5, num_slots=5),
            quips.build_vote_reply("Alice", game, game, slots=5, previous_slots=2, num_slots=5),
            quips.build_vote_reply("Alice", game, game, slots=3, previous_slots=5, num_slots=5),
        ]
        # An unverified voter: the badge, and the roast pool on every path.
        replies += [
            quips.build_vote_reply(badged("Will", True), None, quips.Answer.GAME, unverified=True),
            quips.build_retraction_reply(badged("Will", True), quips.Answer.MAYBE, unverified=True),
        ]
    return replies


def _poke() -> List[str]:
    """The morning poke at every fixture user, with the unverified ones badged."""
    chat = _unverified_chat()
    event = message_fixtures.latest_event(chat)
    with patch("ongabot.poke.next_banter", return_value=quips.POOLS[quips.Banter.POKE][0]):
        return [render_poke_message(event, message_fixtures.users(), chat.unverified)]


def _gif_captions() -> List[str]:
    """The texts only the GIF moments send: the full-stack celebration, and the CS2 verdict for
    a won and a lost night (the other moments caption a message that is pinned elsewhere)."""
    session = message_fixtures.cs2_session()
    nights = [Cs2Session(session.event_date, [match]) for match in session.matches]
    return [stack_full_text("19.10")] + [cs2_verdict(night)[1] for night in nights]


def _shorts() -> List[str]:
    """Both /short header shapes: the weekly Gaming chart, and topics widened to the month."""
    weekly = SelectedVideo(
        video_id="dQw4w9WgXcQ",
        title="Weekly",
        url="https://www.youtube.com/shorts/dQw4w9WgXcQ",
        view_count=12_400_000,
        rank=3,
        window=Window.WEEK,
        topics=(),
    )
    topical = SelectedVideo(
        video_id="oHg5SJYRHA0",
        title="Topical",
        url="https://www.youtube.com/shorts/oHg5SJYRHA0",
        view_count=3_100_000,
        rank=1,
        window=Window.MONTH,
        topics=("counter", "strike"),
    )
    return [render_short_message(weekly, []), render_short_message(topical, ["counter", "strike"])]


def _shrink_sessions() -> List[str]:
    """One /shrink session per fixture user, then strangers with no file (as sender and by name) and a bot."""
    chat = message_fixtures.chat()
    with patch("ongabot.shrink.deal", side_effect=lambda _key, lines: lines[0]):
        replies = [render_shrink_message(chat, user=user) for user in message_fixtures.users()]
    replies.append(render_shrink_message(chat, user=User(id=77, first_name="Stranger", is_bot=False)))
    replies.append(render_shrink_message(chat, username="stranger"))
    replies.append(render_shrink_message(chat, user=User(id=99, first_name="ONGAbot", is_bot=True)))
    return replies


def _debug() -> List[str]:
    """/debug in a chat with everything in it, then in one the bot has nothing on."""
    chat = message_fixtures.chat()
    chat.timezone_name = SNAPSHOT_TZ
    chat.event_job = EventJob(message_fixtures.CHAT_ID)
    event = message_fixtures.latest_event(chat)
    event.completed = False
    jobs = [
        SimpleNamespace(name=name, next_t=next_t)
        for name, next_t in (
            ("vote_retracted:p:3", datetime(2026, 9, 15, 10, 0, tzinfo=timezone.utc)),
            ("verification_vote:p", datetime(2026, 9, 15, 10, 42, tzinfo=timezone.utc)),
            (f"poke_42_{event.event_date}", datetime(2026, 9, 16, 6, 30, tzinfo=timezone.utc)),
            (f"cs2_sweep_42_{event.event_date}", datetime(2026, 9, 16, 16, 30, tzinfo=timezone.utc)),
            (chat.event_job.job_name, datetime(2026, 9, 20, 18, 0, tzinfo=timezone.utc)),
            ("something_new_42", None),
        )
    ]
    return [
        render_debug_message(chat, jobs, "1.4 MB"),
        render_debug_message(Chat(message_fixtures.CHAT_ID), [], "No database file"),
    ]


def _help(private: bool = False) -> List[str]:
    # The help text ends with the version, which every release bumps.
    with patch.object(helper, "__version__", "1.2.3"):
        return [helper.create_help_text(private=private)]


RENDERS: Dict[str, Render] = {
    "poll_status_open": (check_markdown_v2, lambda: _poll_status("open")),
    "poll_status_complete": (check_markdown_v2, lambda: _poll_status("complete")),
    "poll_status_cancelled": (check_markdown_v2, lambda: _poll_status("cancelled")),
    "poll_status_replaced": (check_markdown_v2, lambda: _poll_status("replaced")),
    "vote_again": (check_markdown_v2, _vote_again),
    "statistics": (check_markdown_v2, lambda: [render_statistics_message(message_fixtures.chat())[0]]),
    "poll_status_unverified": (check_markdown_v2, _poll_status_unverified),
    "leaderboard": (check_markdown_v2, lambda: [render_leaderboard_message(message_fixtures.chat())]),
    "leaderboard_unverified": (check_markdown_v2, lambda: [render_leaderboard_message(_unverified_chat())]),
    "verification_votes": (check_plain_text, _verification_votes),
    "event_recap": (check_markdown_v2, _event_recap),
    "cs2_results": (check_markdown_v2, lambda: [format_session(message_fixtures.cs2_session())]),
    "cs2_results_live": (check_markdown_v2, lambda: [format_session(message_fixtures.cs2_session(), live=True)]),
    "changelog": (check_html, lambda: render_changelog_html(SAMPLE_CHANGELOG, headline=CHANGELOG_HEADING)),
    "patch_note": (check_html, lambda: render_patch_notes_html(message_fixtures.steam_patch_notes()[:1])),
    "debug": (check_markdown_v2, _debug),
    "help": (check_plain_text, _help),
    "help_private": (check_plain_text, lambda: _help(private=True)),
    "vote_replies": (check_plain_text, _vote_replies),
    "poke": (check_html, _poke),
    "gif_captions": (check_plain_text, _gif_captions),
    "short": (check_plain_text, _shorts),
    "shrink": (check_plain_text, _shrink_sessions),
}


def visible_text(name: str) -> str:
    """What a chat shows for one render: every message's visible text, in order."""
    check, render = RENDERS[name]
    return MESSAGE_SEPARATOR.join(check(message) for message in render()) + "\n"


def code_blocks(markdown_v2: str) -> List[List[str]]:
    """The lines of each ``` block in a MarkdownV2 message, unescaped."""
    return [_MARKDOWN_ESCAPE_RE.sub(r"\1", block).splitlines() for block in _CODE_BLOCK_RE.findall(markdown_v2)]


_saved_tz = None
_saved_bot_tz = None


def setUpModule():  # pylint: disable=invalid-name  # unittest's hook name
    global _saved_tz, _saved_bot_tz  # pylint: disable=global-statement
    _saved_tz = os.environ.get("TZ")
    os.environ["TZ"] = SNAPSHOT_TZ
    time.tzset()
    # Patch-note dates are rendered in the bot's default zone rather than the host's.
    _saved_bot_tz = os.environ.get("BOT_TIMEZONE")
    os.environ["BOT_TIMEZONE"] = SNAPSHOT_TZ


def tearDownModule():  # pylint: disable=invalid-name  # unittest's hook name
    if _saved_tz is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = _saved_tz
    time.tzset()
    if _saved_bot_tz is None:
        os.environ.pop("BOT_TIMEZONE", None)
    else:
        os.environ["BOT_TIMEZONE"] = _saved_bot_tz


class SnapshotTest(unittest.TestCase):
    maxDiff = None

    def test_every_message_matches_its_snapshot(self):
        for name in RENDERS:
            with self.subTest(message=name):
                self._check_snapshot(name, visible_text(name))

    def test_no_stale_snapshot_files(self):
        on_disk = {path.stem for path in SNAPSHOT_DIR.glob("*.txt")}
        self.assertEqual(on_disk - set(RENDERS), set(), "snapshot files no render produces - delete them")

    def _check_snapshot(self, name: str, actual: str) -> None:
        path = SNAPSHOT_DIR / f"{name}.txt"
        if UPDATE_SNAPSHOTS:
            SNAPSHOT_DIR.mkdir(exist_ok=True)
            path.write_text(actual, encoding="utf-8")
            return
        if not path.exists():
            self.fail(f"no snapshot {path.name} yet - run `make snapshots` and review it")
        expected = path.read_text(encoding="utf-8")
        if actual != expected:
            diff = difflib.unified_diff(
                expected.splitlines(keepends=True),
                actual.splitlines(keepends=True),
                fromfile=f"snapshots/{path.name}",
                tofile="rendered now",
            )
            self.fail(f"{name} changed - if intended, run `make snapshots`:\n{''.join(diff)}")


class PhoneWidthTest(unittest.TestCase):
    def test_code_blocks_fit_a_phone(self):
        for name, (check, render) in RENDERS.items():
            if check is not check_markdown_v2:
                continue
            blocks = [block for message in render() for block in code_blocks(message)]
            for index, block in enumerate(blocks):
                if (name, index) in WIDE_CODE_BLOCKS:
                    continue
                widths = [visible_width(line) for line in block]
                with self.subTest(message=name, block=index):
                    self.assertLessEqual(max(widths), SMALL_FONT_COLUMNS, f"too wide for a phone: {block}")
                    if max(widths) > LARGE_FONT_COLUMNS:
                        wide_rows = sum(width > LARGE_FONT_COLUMNS for width in widths)
                        self.assertGreaterEqual(
                            wide_rows, SMALL_FONT_MIN_ROWS, f"too few wide rows for the small font: {block}"
                        )

    def test_wide_exceptions_stay_within_their_width(self):
        for (name, index), limit in WIDE_CODE_BLOCKS.items():
            _, render = RENDERS[name]
            block = [block for message in render() for block in code_blocks(message)][index]
            with self.subTest(message=name, block=index):
                self.assertLessEqual(max(visible_width(line) for line in block), limit)

    def test_wide_exceptions_still_exist(self):
        # An exception whose table is gone or renumbered would silently gate the wrong block.
        for name, index in WIDE_CODE_BLOCKS:
            _, render = RENDERS[name]
            blocks = [block for message in render() for block in code_blocks(message)]
            self.assertLess(index, len(blocks), f"{name} has no code block {index}")

    def test_code_blocks_are_unescaped(self):
        text = "*t*\n```\nK\\-D  1\\.5\n```\nmid\n```\nx\\`y\n```"
        self.assertEqual(code_blocks(text), [["K-D  1.5"], ["x`y"]])


if __name__ == "__main__":
    unittest.main()
