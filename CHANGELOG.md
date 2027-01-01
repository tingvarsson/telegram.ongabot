# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.18.0] - 2027-01-01

### Added

- The bot token and API keys can be read from files, such as Docker secrets, by setting
  `API_TOKEN_FILE` and friends.
- `/debug` shows bot admins the chat's schedule, open events, pending jobs and database size.
  Only the one who sends it sees the command and the answer.

### Fixed

- Editing an old `/authorize` or `/deauthorize` message no longer changes whether the chat is authorized.
- Commands from a chat that isn't authorized no longer run when the bot fails to send its refusal.
- The log no longer shows the bot token when Telegram rejects it at startup.

## [1.17.0] - 2026-12-31

### Added

- The status message shows how close each time slot is to a full stack: `18.30 (3/5)`, and
  `19.10 (6) ✅` once it has five votes.

### Changed

- An event's poll closes at midnight after the event, right before the points recap, so the
  recap is final. Votes on a finished event no longer count.
- `/cancelevent` closes the poll at once, and the status message says the event is cancelled.
- `/updateevent` posts the new poll first, then closes the old one, marks it as replaced and tags
  everyone who had voted so they can vote again. If the new poll can't be posted, the event stays
  as it was.
- `/newevent` and `/updateevent` can reuse the date of a cancelled event without `force=true`,
  but never the date of an event that has been played.
- The "first newb to the poll box" mention and its bonus point pass to the next voter in line
  when the first one pulls their vote. This also applies to past events.
- The recap and the GIF captions say "full stack" for five votes on a time slot.
- The bot makes its database file readable by its own user only.

### Fixed

- A status message that could not be posted with its poll is posted on the next vote, and a
  failed status update no longer swallows the reply to a vote.
- CS2 results are no longer posted for an event that was cancelled that evening.
- `/updateevent` on the day of an event no longer makes the bot poke everyone a second time.
- The number of non-voting infidels can't go below zero.
- Messages about a date that is already taken no longer show stray backticks.

## [1.16.0] - 2026-12-20

### Added

- The Docker image reports whether the bot is healthy, for Docker and Docker Compose health
  checks.

### Fixed

- Commands that take `key=value` arguments reject a key given twice instead of silently using
  the last one.
- `/deschedule` and `/reschedule` work on a schedule whose weekly job had stopped, instead of
  reporting a failure (`/reschedule` used to drop the schedule altogether).

## [1.15.1] - 2026-11-05

### Changed

- Logs now show each command, button tap and vote instead of background noise.

## [1.15.0] - 2026-11-04

### Changed

- The bot now runs on Python 3.15.

## [1.14.0] - 2026-10-14

### Added

- The bot marks the big moments with a GIF: a slot hitting a full five-stack (now announced
  too), bails and comebacks, the CS2 night's verdict and the game-day poke. `/gifs off` turns
  them off.

### Changed

- Between 23:00 and 07:00 group time the bot posts silently, so the nightly wrap-up, patch
  notes and other late messages no longer buzz anyone's phone. The game-day poke never goes
  out before 07:00.
- Vote replies are far more dramatic, and game votes are now judged on slots: tick every slot
  and you're praised, tick only some and you're shamed.

## [1.13.0] - 2026-09-30

### Added

- On game day morning, if no slot has a full five-stack yet, the bot pokes the regulars who
  haven't voted.
- `/timezone` shows or sets the group's timezone. Weekly polls, event times, game-day pokes,
  the nightly wrap-up and CS2 results all follow it. Until a group sets one, it gets the bot's
  default (UTC unless configured).

### Fixed

- A weekly poll missed because the bot restarted after its trigger time is now created when
  the bot comes back.

## [1.12.0] - 2026-09-30

### Added

- `/unverify @user` starts a one-hour group vote to revoke someone's age verification, and
  `/verify` votes it back. Unverified members get a 🔞 next to their name and every vote they
  cast gets roasted.
- `/shrink` puts you on the couch: a diagnosis from your voting history. Reply to someone, or
  mention them, to diagnose them instead. It also works in a private chat with the bot.

## [1.11.0] - 2026-09-29

### Changed

- `/short` posts one of this week's most-viewed gaming Shorts when you ask for it, and
  `/short <topics>` the most-viewed Short on those topics. It never repeats one within a month.
  The daily automatic Short, its reaction-based topic learning and `/topics` are gone.

## [1.10.0] - 2026-09-25

### Added

- The reply to your vote now says whether you answered or switched, and from what to what. It
  teases you for Maybe, No-op or pulling your vote, and cheers you on for switching to game.
- `/cs2patches on` posts CS2 patch notes in the chat as Valve releases them, starting with
  the latest one, each collapsed so it doesn't flood the chat. `/cs2patches off` stops them.
- `/statistics`, `/leaderboard`, `/cs2` and `/topics` also work in a private chat with the
  bot, so you can check your group's numbers without posting in it. `/linksteam` and
  `/unlinksteam` work there too.

### Fixed

- CS2 results and the Banger Points recap no longer wrap on a phone held upright.

## [1.9.0] - 2026-09-23

### Added

- The bot now shares a YouTube Short once a day, at a different time each day, picking
  topics it learns the chat likes from the reactions you leave on it. `/topics` shows what
  it's picked up on so far for your chat.

### Changed

- `/cs2` now shows results for any date, not just ones with a saved event.
- `/cs2` and `/cancelevent` now also accept their date directly, without the
  `target_date=` prefix (e.g. `/cs2 2026-09-02`).

## [1.8.0] - 2026-09-20

### Changed

- CS2 results now follow the night as it happens: posted as soon as Leetify has
  the first match and edited as later ones land, marked as updating live until
  90 minutes pass with no new match.
- CS2 results and Banger Points tables are narrower and tighter, so they stop
  cutting off on a phone screen and lose the blank lines padding every table.
  The win/loss record (wins, losses, draws, with overtime broken out per
  outcome) now sits right under the Session heading with a colour marker.
- The post-event Banger Points recap is now a Form/All-time leaderboard
  snapshot: each member's points gained and rank movement, instead of a flat
  scorer list. `/leaderboard` shows the same Form and All-time boards, and
  both it and `/cs2` reply without quoting the triggering command.
- Changelog messages are much smaller and properly formatted: each release is
  one header line with its notes collapsed into a tap-to-expand quote.
- `pytest` finds `ongabot/` without a `PYTHONPATH=` prefix. No user-facing
  effect.

## [1.7.0] - 2026-08-31

### Added

- **CS2 match results.** ONGAbot looks up the CS2 games played on an event's
  date and posts a "CS2 results" message: the night's record
  (`3 matches · 2W 1L · 1 OT`), a session table combining each member's stats
  across every match they played, and a full ten-player scoreboard per match
  with map, score, outcome and end time. Data comes from the
  [Leetify public API][leetify-api]; nothing from Leetify is stored. Only Valve
  matchmaking counts (competitive and Premier), and a match is an ONGA game
  when at least 2 linked members appear on its scoreboard. Only one member per
  match needs an actual Leetify account - see the README for setup.
- `/linksteam <steam64|profile URL>` and `/unlinksteam`. Opt-in and per user,
  since linking publishes your match stats to the chat. A vanity `/id/<name>`
  URL is rejected: resolving it needs a Steam Web API key.
- `/cs2 [target_date=<date|weekday>]` shows an event's results on demand,
  defaulting to the most recent completed event.
- Optional `LEETIFY_API_KEY` (raises Leetify's rate limits) and
  `CS2_MIN_MEMBERS` (default 2) environment variables.

### Fixed

- Table name columns no longer shift out of line for names containing emoji,
  CJK characters or combining marks. Cells were padded by `len()`, which counts
  code points rather than monospace columns; names are now measured by grapheme
  cluster. Also affects `/statistics` and `/leaderboard`.

[leetify-api]: https://api-public-docs.cs-prod.leetify.com/

## [1.6.0] - 2026-08-31

### Fixed

- `/statistics` Played Streak (`PStk`) showed 0 for every user on data predating
  1.5.0: it was read from the latest event's stored `user_played_streaks` map,
  which only 1.5.0 onwards ever wrote. Both streaks are now derived from the
  event history, so they are correct for all existing data.

### Added

- New `/leaderboard` command showing **Banger Points**, a single score per user
  that weights each vote by how much it mattered rather than just counting
  votes. Picking the winning slot pays a clutch bonus, scaled by how close that
  slot was to quorum and topped up when the vote landed on quorum exactly.
  Picking more slots helps with diminishing returns, propping up an unpopular
  slot earns a rarity bonus, "No-op" beats ghosting, and answering first pays.
  Two standings are shown: **Form**, the rolling last 20 events, and All-time.
- A Banger Points recap is posted to the chat when an event completes, showing
  what the poll decided, who scored what and why, and the top 5 of the Form
  table. It is a snapshot at completion time - a late vote can still change an
  event's points afterwards, and `/leaderboard` recomputes live.

## [1.5.0] - 2026-08-31

### Fixed

- `make mypy` now type-checks all 34 modules instead of only the entry point:
  `mypy -p ongabot` resolved to the `ongabot/ongabot.py` module alone, so type
  errors anywhere else passed CI unnoticed. The five errors this uncovered are
  fixed; none affected runtime behavior.

### Changed

- Bumped `python-telegram-bot` from 22.7 to 22.8. Development tooling (black,
  mypy, pylint, pytest) and GitHub Actions were updated alongside it, with no
  user-facing effect.
- `/statistics` now shows first names only in the User Statistics table (a last
  initial is added when two users share a first name), making the table two
  columns narrower.
- `/statistics` `Avg` column is now the average number of slots picked per event
  the user could actually play, instead of per response. Answering "No-op" no
  longer drags the average down.
- `/statistics` "Average number of Bangers per event" now counts only the users
  who picked at least one slot, instead of everyone who answered the poll.
- `/statistics` slot popularity rows now merge near-identical times, so a start
  time that drifts between events (e.g. 20.30 and 20.40) is reported as one
  `20.30-20.40` row instead of two half-count rows.
- `/statistics` streak column is relabelled Response Streak (`RStk`), making it
  explicit that it counts events answered at all - "No-op" and "Maybe Baby </3"
  included - rather than events actually played.
- The ★ next to a voter in the poll status message now shows their played
  streak instead of their response streak, so the star means showing up.

### Added

- `/statistics` User Statistics gains a Played Streak column (`PStk`): the
  number of consecutive most-recent events in which the user picked an actual
  time slot. Sortable like every other column. A user who answers every poll
  with "No-op" now has a long Response Streak but a Played Streak of 0.

- `/statistics` Chat Statistics now includes "Average number of Bangers per
  slot" - all slot picks spread over every slot offered, i.e. how many players a
  single time slot typically draws.

## [1.4.0] - 2026-08-30

### Added

- `/statistics` shows all-time participation statistics in two sections: a
  Chat Statistics table (total/answered events with a % of total, average
  number of Bangers per event with a % of known chat users, and per-slot
  popularity, all in one aligned table with no header row) and a sortable
  User Statistics table with one row per user (response count and rate,
  current streak, "played" count and rate for actual slot picks, total
  slots picked, Maybe Baby/No-op counts, and a "didn't bother answer"
  count). Tap the buttons below the user table to re-sort it by any column.

## [1.3.1] - 2026-08-30

### Fixed

- Docker release builds now build from the actual checked-out ref instead of a
  remote git context tied to the triggering commit. Without an explicit `context: .`,
  `docker/build-push-action` silently ignored the `ref` passed to reusable workflow
  `_docker-build.yml`, so the nightly `latest` refresh rebuilt from `master`'s current
  tip instead of the pinned release tag — clobbering the clean release image with
  whatever `+dev` state `master` was in.

## [1.3.0] - 2026-07-09

### Added

- `/changelog [n]` shows the n most recent changelog entries (default 1)
- On development builds, `/changelog` shows the `[Unreleased]` section
- `/help` marks development builds with `(development build)` after the version
- `BotData.last_known_version` persists the last-seen release across restarts

### Changed

- Startup version announcement is skipped on development builds and only fires on
  clean release upgrades
- Deployments predating version tracking are migrated to a `1.2.0` starting point so
  the next release announces its delta
- Development builds carry a `+dev` version suffix (e.g. `1.2.0+dev`)

## [1.2.0] - 2026-05-24

### Fixed

- Events stuck at `0001-01-01` (sentinel date) from the initial broken v1.1.0 migration are
  now retroactively re-keyed to their real event dates on next load, by re-parsing the poll
  question text. Events whose questions cannot be parsed remain at their sentinel date unchanged.

## [1.1.0] - 2026-05-24

### Added

- User participation streak shown in bot responses (#290)
- Bot commands, description, and short description registered at startup via `set_my_*` API (#292)

### Fixed

- Migration of old polls no longer discards events due to date collisions on `0001-01-01`.
  The real event date is now recovered from the poll question text (`When: YYYY-MM-DD HH:MM`).
  For the rare case where parsing fails, duplicate events receive unique surrogate keys so
  all poll statistics are preserved.

### Changed

- Docker images now include OCI metadata labels: `version`, `revision`, `created`, `source`, `title`
  - Release images: `version` is the clean semver (e.g. `1.0.2`)
  - Edge/PR images: `version` includes the short commit SHA (e.g. `1.0.2-abc1234`)
- Removed redundant `nightly` Docker tag; `edge` is the single rolling non-release tag
- Event storage refactored to date-keyed `Chat.events` dict with `force=True` support (#293)

### Fixed

- Surgical `TelegramError` handling in poll/unpin callbacks; startup guard prevents job scheduling before bot is ready (#288)

## [1.0.2] - 2026-05-09

### CI

- Nightly Docker builds produce `edge` (latest commit) and versioned release tags (#285)

## [1.0.1] - 2026-05-09

No user-facing changes (version bump only).

## [1.0.0] - 2026-05-09

### Added

- Authorization system restricting bot commands to authorized users (#272)
- Flexible event creation with configurable day, time, and number of slots (#277)
- Custom `ContextTypes` and persistent event jobs that survive bot restarts (#129)
- Automatic scheduling of recurring event polls (#48)
- `Event` class with status message tracking in the group chat (#114)
- First responder's name displayed in event status message (#123)
- Static type checking with mypy (#42)

### Changed

- Updated runtime to Python 3.14 (#275)
- Updated to python-telegram-bot 22.7 (#273)
- Docker base image switched from `python:3.9-alpine` to `python:3.14-slim` (#253)

### Fixed

- Guard against `None` event in poll handler callbacks (#280)
- `@log` and `@log.method` decorators are now async-aware (#278)
- Correct ordering of answers displayed in status message (#258)
- Status message correctly updated when poll closes (#257)
- Failed poll message unpinning caught and handled gracefully (#122)
- Poll answer handling differentiates new/changed answers and ignores retractions (#41)
- "Maybe" answer no longer incorrectly processed (#128)

### CI

- Coverage enforcement with configurable minimum threshold and pip caching (#281)
- `bump-my-version` integrated for version management; Docker image tag semantics fixed (#282)

## [0.1.0] - 2021-03-15

Initial release — basic Telegram bot for recurring event polls in group chats.

[Unreleased]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.18.0...HEAD
[1.18.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.17.0...v1.18.0
[1.17.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.16.0...v1.17.0
[1.16.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.15.1...v1.16.0
[1.15.1]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.15.0...v1.15.1
[1.15.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.14.0...v1.15.0
[1.14.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.13.0...v1.14.0
[1.13.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.12.0...v1.13.0
[1.12.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.11.0...v1.12.0
[1.11.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.10.0...v1.11.0
[1.10.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.9.0...v1.10.0
[1.9.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.8.0...v1.9.0
[1.8.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.7.0...v1.8.0
[1.7.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.6.0...v1.7.0
[1.6.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.5.0...v1.6.0
[1.5.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.3.1...v1.4.0
[1.3.1]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.3.0...v1.3.1
[1.3.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.0.2...v1.1.0
[1.0.2]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/tingvarsson/telegram.ongabot/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/tingvarsson/telegram.ongabot/compare/v0.1.0...v1.0.0
[0.1.0]: https://github.com/tingvarsson/telegram.ongabot/releases/tag/v0.1.0
