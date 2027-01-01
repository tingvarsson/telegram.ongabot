"""Every message builder emits markup Telegram accepts, whatever users call themselves.

Names, poll options and patch-note text are the untrusted parts of a message: a stray '_',
'<' or '&' in any of them used to surface only live, as "Can't parse entities". Each test here
renders a builder with that input at its worst and runs the result through the checker in
tests.telegram_markup.
"""

import asyncio
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from ongabot import ongabot, poke, quips, shrink
from ongabot.chat import Chat
from ongabot.cs2.format import format_session
from ongabot.debug import render_debug_message
from ongabot.eventjob import EventJob
from ongabot.handler import timezonecommandhandler
from ongabot.handler.updateeventcommandhandler import render_vote_again_message
from ongabot.cs2.patchnotesformat import render_patch_notes_html
from ongabot.cs2.steamnews import SteamNewsItem
from ongabot.utils import helper
from ongabot.utils.changelogformat import CHANGELOG_HEADING, render_changelog_html
from ongabot.utils.points import render_event_recap_message, render_leaderboard_message
from ongabot.utils.statistics import SORT_COLUMNS, render_statistics_message
from tests import message_fixtures
from tests.message_fixtures import NASTY
from tests.telegram_markup import check_html, check_markdown_v2, check_plain_text

REPO_ROOT = Path(__file__).parent.parent


class HtmlBuildersTest(unittest.TestCase):
    def test_whole_real_changelog_renders_valid_html(self):
        raw = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        messages = render_changelog_html(raw, headline=CHANGELOG_HEADING)
        self.assertGreater(len(messages), 1, "the full changelog should need several messages")
        for message in messages:
            check_html(message)

    def test_changelog_with_hostile_text_renders_valid_html(self):
        raw = f"## [1.2.3] - 2026-09-24\n\n### Added\n\n- `/cs2` {NASTY} **{NASTY}** [x]({NASTY})\n"
        for message in render_changelog_html(raw, headline=CHANGELOG_HEADING):
            check_html(message)

    def test_real_patch_notes_render_valid_html(self):
        items = message_fixtures.steam_patch_notes()
        for message in render_patch_notes_html(items):
            check_html(message)

    def test_hostile_patch_note_renders_valid_html(self):
        item = SteamNewsItem(
            gid="1",
            title=NASTY,
            url=f"https://store.steampowered.com/news/?q={NASTY}",
            contents=f"[p]{NASTY}[/p][list][*]{NASTY}[/list][url={NASTY}]{NASTY}[/url]",
            date=1_790_000_000,
            tags=("patchnotes",),
        )
        for message in render_patch_notes_html([item]):
            check_html(message)


class VersionAnnouncementTest(unittest.IsolatedAsyncioTestCase):
    async def test_announcement_of_the_whole_changelog_is_valid_html(self):
        bot = AsyncMock()
        bot_data = MagicMock(authorized_chats={42})
        delta = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        with patch("ongabot.ongabot.get_changelog_delta", return_value=delta):
            await ongabot._announce_new_version(bot, bot_data, "0.1.0", "9.9.9<&>")

        self.assertGreater(bot.send_message.call_count, 1)
        for call in bot.send_message.call_args_list:
            check_html(call.kwargs["text"])


class MarkdownV2BuildersTest(unittest.TestCase):
    def setUp(self):
        self.chat = message_fixtures.chat()
        self.latest = message_fixtures.latest_event(self.chat)

    def test_poll_status_message(self):
        for state in ("open", "completed", "cancelled", "replaced"):
            with self.subTest(state=state):
                self.latest.completed = state != "open"
                self.latest.cancelled = state == "cancelled"
                self.latest.replaced = state == "replaced"
                check_markdown_v2(self.latest._create_status_message_text(chat_member_count=9))

    def test_vote_again_message(self):
        check_markdown_v2(render_vote_again_message(self.latest, message_fixtures.users()))

    def test_statistics_for_every_sort(self):
        for column in SORT_COLUMNS:
            with self.subTest(sort_by=column.key):
                text, _ = render_statistics_message(self.chat, sort_by=column.key)
                check_markdown_v2(text)

    def test_leaderboard(self):
        check_markdown_v2(render_leaderboard_message(self.chat))

    def test_event_recap(self):
        for event in self.chat.events.values():
            with self.subTest(event_date=event.event_date):
                check_markdown_v2(render_event_recap_message(self.chat, event))

    def test_debug(self):
        self.latest.completed = False
        self.chat.event_job = EventJob(message_fixtures.CHAT_ID)
        # Weekday names are free text as far as the renderer knows, and so is the database line.
        self.chat.event_job.trigger_on = NASTY
        jobs = [
            SimpleNamespace(name=name, next_t=next_t)
            for name in (self.chat.event_job.job_name, "poke_42_2026-09-16", NASTY)
            for next_t in (datetime(2026, 9, 20, 18, 0, tzinfo=timezone.utc), None)
        ]
        for chat, chat_jobs in ((self.chat, jobs), (Chat(message_fixtures.CHAT_ID), [])):
            with self.subTest(jobs=len(chat_jobs)):
                check_markdown_v2(render_debug_message(chat, chat_jobs, NASTY))

    def test_cs2_results(self):
        for live in (False, True):
            with self.subTest(live=live):
                check_markdown_v2(format_session(message_fixtures.cs2_session(), live=live))

    def test_cs2_results_with_hostile_map_name(self):
        session = message_fixtures.cs2_session()
        hostile = replace(session, matches=[replace(match, map_name=f"de_{NASTY}") for match in session.matches])
        check_markdown_v2(format_session(hostile))


class PlainTextBuildersTest(unittest.TestCase):
    def test_help_text_fits_one_message(self):
        check_plain_text(helper.create_help_text())

    def test_every_vote_reply_is_valid_plain_text(self):
        # Sent without a parse mode, so a nasty name needs no escaping; every banter line is
        # still run through the checker once, via the path that uses its pool.
        for (previous, new), kind in quips.BANTER_BY_PATH.items():
            for line in quips.POOLS[kind]:
                with patch("ongabot.quips.next_banter", return_value=line), self.subTest(kind=kind, line=line):
                    if new is None:
                        check_plain_text(quips.build_retraction_reply(NASTY, previous))
                    else:
                        check_plain_text(quips.build_vote_reply(NASTY, previous, new))

    def test_every_slot_verdict_is_valid_plain_text(self):
        # Every slot-verdict shape on a 5-slot poll, with every line of the verdict pools.
        game = quips.Answer.GAME
        shapes = [
            (None, 5, 0),
            (None, 2, 0),
            (game, 5, 2),
            (game, 3, 5),
            (quips.Answer.MAYBE, 5, 0),
            (quips.Answer.NO_OP, 1, 0),
        ]
        for kind in (quips.Banter.ALL_SLOTS, quips.Banter.SOME_SLOTS):
            for line in quips.POOLS[kind]:
                for previous, slots, previous_slots in shapes:
                    with patch("ongabot.quips.next_banter", return_value=line), self.subTest(line=line):
                        check_plain_text(
                            quips.build_vote_reply(
                                NASTY, previous, game, slots=slots, previous_slots=previous_slots, num_slots=5
                            )
                        )

    def test_every_poke_is_valid_html(self):
        chat = message_fixtures.chat()
        event = message_fixtures.latest_event(chat)
        users = message_fixtures.users()
        for line in quips.POOLS[quips.Banter.POKE]:
            with self.subTest(line=line), patch("ongabot.poke.next_banter", return_value=line):
                check_html(poke.render_poke_message(event, users, unverified={users[-1].id}))

    def test_every_shrink_session_is_valid_plain_text(self):
        # Sent without a parse mode too; every treatment line is checked under the nasty name.
        chat = message_fixtures.chat()
        patient = next(user for user in message_fixtures.users() if user.first_name == NASTY)
        for diagnosis, lines in shrink.TREATMENTS.items():
            for line in lines:
                with (
                    patch("ongabot.shrink.diagnose", return_value=(diagnosis, "findings")),
                    patch("ongabot.shrink.deal", return_value=line),
                    self.subTest(diagnosis=diagnosis, line=line),
                ):
                    check_plain_text(shrink.render_shrink_message(chat, user=patient))

    def test_timezone_replies_are_valid_plain_text(self):
        # The zone name is the untrusted part: an unknown one is echoed back, however long.
        for args in ([], ["Asia/Tokyo"], ["default"], [NASTY * 200]):
            with self.subTest(args=args[:1] and args[0][:20]):
                update = MagicMock()
                update.message.reply_text = AsyncMock()
                context = MagicMock(args=args)
                context.bot_data.get_chat.return_value = Chat(message_fixtures.CHAT_ID)
                asyncio.run(timezonecommandhandler.callback(update, context))
                check_plain_text(update.message.reply_text.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
