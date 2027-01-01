# ONGAbot

The one and only ON/GA Telegram bot, available on Docker Hub ([tingvarsson/telegram.ongabot](https://hub.docker.com/r/tingvarsson/telegram.ongabot/))

Built on [python-telegram-bot](https://github.com/python-telegram-bot/python-telegram-bot)

## Setup

Local runs use dev bots, each with its own env file in `.env.d/` in the main checkout, named
after the bot. Any number works; every file there is one bot that `make run` can use:

```bash
mkdir -p .env.d
cp .env.example .env.d/ongadev2
cp .env.example .env.d/ongadev3
# edit each file: API_TOKEN, BOT_ADMINS, AUTHORIZED_CHAT_IDS, and CS2_MIN_MEMBERS=1 for a test group
```

### Creating a bot

1. In [@BotFather](https://t.me/BotFather), send `/newbot`. Pick a display name, then a username
   ending in `bot` (e.g. `ongadev3bot`). Put the token it replies with in `API_TOKEN`.
2. Leave commands, description and about text alone. The bot sets them itself on every start.
   Privacy mode can stay on too, because an admin bot sees every message anyway.
3. Create a test group for the bot, one group per bot, so two bots never both answer a command
   or post the same scheduled message. Add the bot to the group.
4. Make the bot an **administrator** with at least *Pin Messages*. It pins the weekly poll.
   Telegram may upgrade the group to a supergroup at this point, which **changes its chat ID**.
   Make the bot an admin before step 5.
5. Set `BOT_ADMINS` to your own Telegram user ID, start the bot with `make run BOT=<name>`, and
   send `/authorize` in the group. It replies with the chat ID: put that in
   `AUTHORIZED_CHAT_IDS` in the bot's env file. Once the group is authorized, bot admins can
   send `/debug` there to see what the bot has stored and scheduled for it. In a group that
   isn't authorized, `/debug` is refused even for a bot admin. Only you see the command and the
   answer. A Telegram app too old for that sends the command openly: the bot then deletes it, if
   it has *Delete Messages*, and answers in your private chat with it, if you have started one.

### Local Python environment

Recommended Python 3.15.

```bash
make venv
source venv/bin/activate
make install
make run
```

`make run` works from the main checkout and from any git worktree. It picks a dev bot and
prints which one it started (`ongadev2 → <branch>`):

- Re-running it restarts the bot this checkout used last, so it stays in the same test group.
- Otherwise it takes the first free bot, in name order. Several branches can be tested side by side.
- If every bot is in use by another checkout, it fails and says which branches hold them.
- `make run BOT=ongadev3` picks a bot explicitly and stops whatever is running on it.
- `make status` shows which branch each bot is running, and `make stop` stops this checkout's bot.

Each checkout keeps one database per bot, `ongabot-<bot>.db`. It starts empty and persists
across restarts, so bots never share data and a branch never touches another checkout's.
Set `AUTHORIZED_CHAT_IDS` in each bot's env file to its test group's ID (`/authorize`
replies with it), so a new, empty database is authorized from the first start.

`make prune` lists the worktrees and local branches whose PR is merged, and `make prune APPLY=1`
removes them. It keeps anything with uncommitted files, commits that aren't in the merged PR, or
a process running in it. A removed worktree's dev databases go with it.

### Docker

```bash
make docker-build
make docker-run
```

The image is also published on [Docker Hub](https://hub.docker.com/r/tingvarsson/telegram.ongabot/) and can be run directly:

```bash
docker run --rm --env API_TOKEN=your_token tingvarsson/telegram.ongabot:latest
```

#### Healthcheck

The image has a built-in `HEALTHCHECK`. Every minute the bot checks that Telegram has answered
its update polling within the last minute, and if so it refreshes a heartbeat file next to its
database (`<DB_PATH>.heartbeat`). The container is `healthy` while that file is less than
three minutes old. If the polling loop dies, the job queue stalls, the network drops, the token
is revoked or a second instance polls the same token, the heartbeat goes stale and the
container turns `unhealthy`.

```bash
docker ps                                                   # STATUS shows (healthy)
docker inspect --format '{{json .State.Health}}' <container> # last checks and their output
```

With Docker Compose, the healthcheck needs no extra config. Other services can wait for it:

```yaml
services:
  ongabot:
    image: tingvarsson/telegram.ongabot:latest
    restart: unless-stopped
    env_file: .env
    environment:
      DB_PATH: /data/ongabot.db
    volumes:
      - ./data:/data
  some-other-service:
    depends_on:
      ongabot:
        condition: service_healthy
```

Plain Docker and Compose only *report* `unhealthy`; they do not restart the container. To
restart on it, use an orchestrator or an autoheal-style container that watches health status.

#### Secrets from files

`API_TOKEN`, `LEETIFY_API_KEY`, `YOUTUBE_API_KEY` and `GIPHY_API_KEY` can each be read from a
file instead: set `<NAME>_FILE` to the file's path. The file holds the value alone: whitespace
around it is ignored, and a value with whitespace inside it is rejected. With Docker Compose
`secrets:`:

```yaml
services:
  ongabot:
    image: tingvarsson/telegram.ongabot:latest
    restart: unless-stopped
    env_file: .env # without the secrets: a variable that is set wins over its file
    environment:
      API_TOKEN_FILE: /run/secrets/api_token
      DB_PATH: /data/ongabot.db
    secrets:
      - api_token
    volumes:
      - ./data:/data

secrets:
  api_token:
    file: ./secrets/api_token # holds the token and nothing else
```

A file that is missing, unreadable, empty or rejected is logged as an error and counts as
unset. Without a token the bot exits. Without a YouTube key `/short` posts nothing, without a
Giphy key the GIF moments are plain text, and Leetify keeps working under its tighter anonymous
rate limits.

## CS2 match results

ONGAbot follows an event's evening as it happens. From the event's start time it checks
every 20 minutes for CS2 games the chat has played, posts a "CS2 results" message with the
maps, scores and each member's scoreboard as soon as the first match shows up, and edits
that same message as later matches land. The message is marked as updating live until no
new match has appeared for 90 minutes, at which point the night counts as over. `/cs2`
shows an event's results on demand.

A match only becomes visible once Leetify has processed its demo, so results trail the
actual games by a while.

Match data comes from the [Leetify public API](https://api-public-docs.cs-prod.leetify.com/).
Setting `LEETIFY_API_KEY` in `.env` is optional — the public API works without a key, but
anonymous requests face tighter rate limits. Get one at
[leetify.com/app/developer](https://leetify.com/app/developer).

### Setting it up for a chat

Each member runs `/linksteam` once, so the bot knows which Steam account is theirs:

```text
/linksteam 76561198034202275
/linksteam https://steamcommunity.com/profiles/76561198034202275
```

A vanity `steamcommunity.com/id/<name>` URL will not work — resolving it needs a Steam Web
API key, which this bot deliberately avoids. Open your profile and copy the numeric
`/profiles/` URL instead. `/unlinksteam` undoes it.

**Only one member per match needs an actual [Leetify](https://leetify.com/) account.**
Leetify's match-detail endpoint returns the full ten-player scoreboard whether or not those
players use Leetify, so one enrolled member is enough to reveal a whole lobby. Everyone else
only needs `/linksteam`.

A match is reported as an ONGA game when at least two linked members appear on its
scoreboard. Only Valve matchmaking counts — competitive and Premier. Matches are attributed
to an event by the server's local calendar date.

Set `CS2_MIN_MEMBERS=1` to lower that threshold. This is meant for a test deployment where
only one person has linked an account — at two, nothing can ever reach the threshold and the
feature looks broken. Leave it unset in a real chat: at 1 the bot reports every matchmaking
game any single member plays.

Per Leetify's [Developer Guidelines](https://leetify.com/blog/leetify-api-developer-guidelines/),
no Leetify data is stored: stats are fetched when a message is rendered and then discarded.
ONGAbot persists only its own derived facts — who was seen playing, and whether the results
have been posted.

## GIFs at big moments

ONGAbot marks the group's big moments with a GIF: a time slot reaching a full stack, a
dramatic vote swing (bailing from game to No-op, coming back from No-op, or quietly pulling a
game vote), the CS2 night's verdict when it had more wins or more losses, and the game-day
poke. The message the moment sends anyway becomes the GIF's caption. Swings are rationed: about
one in three gets a GIF, and at most one every 30 minutes per chat.

GIFs come from the [Giphy API](https://developers.giphy.com/), rated PG-13 at most. Set
`GIPHY_API_KEY` in `.env` to turn them on; a free beta key is plenty. Without one, or whenever
Giphy is unreachable, every moment goes out as plain text, as it did before. A chat that wants
none runs `/gifs off`.

GIFs are Powered by GIPHY.

## Code cleaners

For code formatting `black` is used, together with `flake8` and `pylint` for linting.

Run locally to format with

```bash
> make black
black .
All done! ✨ 🍰 ✨
13 files left unchanged.

```

Run locally to check code with

```bash
> make check
black . --diff --check
All done! ✨ 🍰 ✨
16 files would be left unchanged.
pylint ongabot

--------------------------------------------------------------------
Your code has been rated at 10.00/10 (previous run: 10.00/10, +0.00)

flake8 ongabot tests
mypy -p ongabot
Success: no issues found in 1 source file

```

Alternatively each checker individually with

```bash
> make black-check
black . --diff --check
All done! ✨ 🍰 ✨
13 files would be left unchanged.

> make pep8
flake8 ongabot tests

> make lint
pylint ongabot

--------------------------------------------------------------------
Your code has been rated at 10.00/10 (previous run: 10.00/10, +0.00)

> make mypy
mypy -p ongabot
Success: no issues found in 1 source file

```

## Releasing

Releases are created with `bump-my-version`. The `release` target runs all checks and tests before bumping, then opens a PR for the version commit:

```bash
make release PART=patch   # 0.2.0 → 0.2.1
make release PART=minor   # 0.2.0 → 0.3.0
make release PART=major   # 0.2.0 → 1.0.0
```

This will:

1. Run `make check` and `make test` (aborts if either fails)
2. Update the version in `ongabot/_version.py` and commit
3. Push the commit to a `release/vX.Y.Z` branch and open a PR

After the PR is merged, CI automatically creates the `vX.Y.Z` git tag and the Docker workflow publishes the versioned image and updates `latest` on Docker Hub.

## Tests

Tests are located under `tests`. Run tests locally with

```bash
> make test
pytest -v
==================================================== test session starts ====================================================
platform linux -- Python 3.9.2, pytest-6.2.2, py-1.10.0, pluggy-0.13.1 -- /home/silly/git/tingvarsson/telegram.ongabot/venv/bin/python3
cachedir: .pytest_cache
rootdir: /home/silly/git/tingvarsson/telegram.ongabot
collected 1 item

tests/test_neweventcommand.py::NewEventCommandTest::test_getUpcomingWednesdayDate PASSED                              [100%]

===================================================== 1 passed in 0.13s =====================================================

```
