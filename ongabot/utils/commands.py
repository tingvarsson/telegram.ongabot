"""Canonical command descriptions and usage strings for all ONGAbot commands.

Handlers import their own USAGE from here; create_help_text() assembles briefs from ALL_COMMANDS.
This module has no imports from bot code, avoiding circular dependencies.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class CommandInfo:
    """
    Simple struct to hold command info for help text and usage instructions.
    """

    command: str
    brief: str  # one-liner shown in /help
    usage: str  # multi-line shown on bad input
    menu_description: str  # short phrase shown in Telegram command menu
    # Also answered in a private chat with the bot. A group command sent there reads the
    # sender's group (see utils/dm.py), so the reply stays out of the group chat.
    private: bool = False
    # Sent from a group's command menu without the group seeing it. The handler must answer with
    # reply_privately (utils/privatereply.py), or the answer gives it away.
    ephemeral: bool = False


HELP = CommandInfo(
    command="help",
    brief="/help - Get some aid in needing times",
    usage="/help",
    menu_description="Get some aid in needing times",
    private=True,
)

CHANGELOG = CommandInfo(
    command="changelog",
    brief="/changelog - Show recent changelog entries",
    usage="/changelog [n]\n\nShow the n most recent changelog entries (default 1).",
    menu_description="Show recent changelog entries",
)

ONGA = CommandInfo(
    command="onga",
    brief="/onga - This is the way, let me show you",
    usage="/onga",
    menu_description="This is the way, let me show you",
)

NEWEVENT = CommandInfo(
    command="newevent",
    brief="/newevent [day=<date|weekday>] [time=<HH:MM>] [slots=<n>] - "
    "Create a new event poll (defaults: wednesday, 18:30, 5 slots)",
    usage=(
        "Usage: /newevent [day=<date|weekday>] [time=<HH:MM>] [slots=<n>]\n"
        "  day: weekday name (next occurrence), YYYY-MM-DD, or dd.mm.yyyy (default: wednesday)\n"
        "  time: start time of first slot, e.g. 18:30 (default: 18:30)\n"
        "  slots: number of 40-min time slots (default: 5)\n"
        "  Times are in the chat's timezone (see /timezone).\n\n"
        "Examples:\n"
        "  /newevent\n"
        "  /newevent day=friday\n"
        "  /newevent day=friday time=19:00 slots=3"
    ),
    menu_description="Create event poll [day=..] [time=..] [slots=..]",
)

CANCELEVENT = CommandInfo(
    command="cancelevent",
    brief="/cancelevent [<date|weekday>] - Cancel an active event",
    usage=(
        "Usage: /cancelevent [<date|weekday>] (or target_date=<date|weekday>)\n"
        "  Specify a date if multiple events are active.\n"
        "  Accepts: weekday name (next occurrence), YYYY-MM-DD, or dd.mm.yyyy\n\n"
        "Examples:\n"
        "  /cancelevent\n"
        "  /cancelevent wednesday\n"
        "  /cancelevent target_date=2026-05-10"
    ),
    menu_description="Cancel active event [target_date=..]",
)

UPDATEEVENT = CommandInfo(
    command="updateevent",
    brief="/updateevent [target_date=<date|weekday>] [day=<date|weekday>] [time=<HH:MM>] [slots=<n>]"
    " - Update an active event",
    usage=(
        "Usage: /updateevent [target_date=<date|weekday>] [day=<date|weekday>] [time=<HH:MM>] [slots=<n>]\n"
        "  Unspecified args are unchanged. Posts a new poll and closes the old one, so everyone votes again.\n"
        "  target_date: select event by its current date (required if multiple events are active)\n"
        "  day: new event date — weekday name (next occurrence), YYYY-MM-DD, or dd.mm.yyyy\n"
        "  time: new start time, e.g. 20:00\n"
        "  slots: new number of 40-min slots\n"
        "  At least one of day/time/slots must be provided.\n"
        "  Times are in the chat's timezone (see /timezone).\n\n"
        "Examples:\n"
        "  /updateevent time=20:00\n"
        "  /updateevent target_date=2026-05-07 day=2026-05-14\n"
        "  /updateevent target_date=2026-05-07 time=20:00 slots=4"
    ),
    menu_description="Update active event [target_date=..] [day=..] [time=..] [slots=..]",
)

SCHEDULE = CommandInfo(
    command="schedule",
    brief="/schedule [trigger_on=<weekday>] [day=<weekday>] [time=<HH:MM>] [slots=<n>]"
    " - Schedule weekly poll creation (defaults: sunday → wednesday, 18:30, 5 slots)",
    usage=(
        "Usage: /schedule [trigger_on=<day>] [day=<day>] [time=<HH:MM>] [slots=<n>]\n"
        "  trigger_on: weekday to trigger poll creation (default: sunday)\n"
        "  day: weekday the poll refers to (default: wednesday)\n"
        "  time: start time of first slot (default: 18:30)\n"
        "  slots: number of 40-min time slots (default: 5)\n"
        "  Times are in the chat's timezone (see /timezone).\n\n"
        "Examples:\n"
        "  /schedule\n"
        "  /schedule trigger_on=sunday day=wednesday\n"
        "  /schedule trigger_on=sunday day=wednesday time=19:00 slots=4"
    ),
    menu_description="Schedule weekly polls [trigger_on=..] [day=..] [time=..] [slots=..]",
)

RESCHEDULE = CommandInfo(
    command="reschedule",
    brief="/reschedule [trigger_on=<weekday>] [day=<weekday>] [time=<HH:MM>] [slots=<n>] - Update the weekly schedule",
    usage=(
        "Usage: /reschedule [trigger_on=<day>] [day=<day>] [time=<HH:MM>] [slots=<n>]\n"
        "  Unspecified args inherit from the current schedule.\n"
        "  trigger_on: weekday to trigger poll creation\n"
        "  day: weekday the poll refers to\n"
        "  time: start time of first slot\n"
        "  slots: number of 40-min time slots\n"
        "  Times are in the chat's timezone (see /timezone).\n\n"
        "Examples:\n"
        "  /reschedule time=20:00\n"
        "  /reschedule trigger_on=monday day=thursday"
    ),
    menu_description="Update weekly schedule [trigger_on=..] [day=..] [time=..] [slots=..]",
)

DESCHEDULE = CommandInfo(
    command="deschedule",
    brief="/deschedule - Remove the weekly schedule",
    usage="/deschedule",
    menu_description="Remove the weekly schedule",
)

TIMEZONE = CommandInfo(
    command="timezone",
    brief="/timezone [<zone>|default] - Show or set the chat's timezone",
    usage=(
        "Usage: /timezone [<zone>|default]\n"
        "  No argument: show the chat's timezone and local time.\n"
        "  zone: an IANA timezone name, e.g. Europe/Stockholm or UTC\n"
        "  default: follow the bot's default timezone again\n"
        "  Weekly polls, event times, game-day pokes, CS2 results and the silent\n"
        "  night hours (23:00-07:00 by default) all follow it.\n\n"
        "Examples:\n"
        "  /timezone\n"
        "  /timezone Europe/Stockholm\n"
        "  /timezone default"
    ),
    menu_description="Show or set the chat's timezone [zone|default]",
)

AUTHORIZE = CommandInfo(
    command="authorize",
    brief="/authorize - Authorize this chat to use ONGAbot (bot admins only)",
    usage="/authorize",
    menu_description="Authorize this chat (admins only)",
)

DEAUTHORIZE = CommandInfo(
    command="deauthorize",
    brief="/deauthorize - Deauthorize this chat from using ONGAbot (bot admins only)",
    usage="/deauthorize",
    menu_description="Deauthorize this chat (admins only)",
)

DEBUG = CommandInfo(
    command="debug",
    brief="/debug - Show this chat's schedule, events, jobs and database size, only to you"
    " (bot admins only, in authorized chats)",
    usage="/debug",
    menu_description="Show this chat's bot state, only to you (admins only)",
    ephemeral=True,
)

STATISTICS = CommandInfo(
    command="statistics",
    brief="/statistics - Show all-time participation statistics for the group",
    usage="/statistics",
    menu_description="Show all-time participation statistics",
    private=True,
)

LEADERBOARD = CommandInfo(
    command="leaderboard",
    brief="/leaderboard - Show the Banger Points leaderboard for the group",
    usage="/leaderboard",
    menu_description="Show the Banger Points leaderboard",
    private=True,
)

SHRINK = CommandInfo(
    command="shrink",
    brief="/shrink [@username] - Lie down on the couch: a diagnosis from your voting history",
    usage=(
        "Usage: /shrink [@username]\n"
        "  Diagnoses you from your voting history in the group.\n"
        "  Reply to someone's message with /shrink, or mention them,\n"
        "  to diagnose them instead.\n"
        "  In a private chat with the bot it always diagnoses you.\n\n"
        "Examples:\n"
        "  /shrink\n"
        "  /shrink @username"
    ),
    menu_description="Get diagnosed from your voting history [@username]",
    private=True,
)

LINKSTEAM = CommandInfo(
    command="linksteam",
    brief="/linksteam <steam64|profile URL> - Link your Steam account so your CS2 games are recognised",
    usage=(
        "Usage: /linksteam <steam64|profile URL>\n"
        "  Accepts a 17-digit Steam64, or a https://steamcommunity.com/profiles/<id> URL.\n"
        "  A vanity /id/<name> URL cannot be used - open your profile and copy the\n"
        "  numeric /profiles/ URL instead.\n\n"
        "Examples:\n"
        "  /linksteam 76561198034202275\n"
        "  /linksteam https://steamcommunity.com/profiles/76561198034202275"
    ),
    menu_description="Link your Steam account for CS2 results",
    private=True,
)

UNLINKSTEAM = CommandInfo(
    command="unlinksteam",
    brief="/unlinksteam - Unlink your Steam account",
    usage="/unlinksteam",
    menu_description="Unlink your Steam account",
    private=True,
)

CS2 = CommandInfo(
    command="cs2",
    brief="/cs2 [<date|weekday>] - Show the CS2 results for a date",
    usage=(
        "Usage: /cs2 [<date|weekday>] (or target_date=<date|weekday>)\n"
        "  Defaults to the most recent completed event.\n"
        "  Works for any date, not just ones with a saved event.\n"
        "  Accepts: weekday name (next occurrence), YYYY-MM-DD, or dd.mm.yyyy\n\n"
        "Examples:\n"
        "  /cs2\n"
        "  /cs2 2026-09-02\n"
        "  /cs2 target_date=2026-09-02"
    ),
    menu_description="Show CS2 results for a date [target_date=..]",
    private=True,
)

CS2PATCHES = CommandInfo(
    command="cs2patches",
    brief="/cs2patches on|off - Post CS2 patch notes in this chat as Valve releases them",
    usage=(
        "Usage: /cs2patches on|off\n"
        "  on: post each new CS2 patch note in this chat, starting with the latest one\n"
        "  off: stop posting CS2 patch notes in this chat"
    ),
    menu_description="Post CS2 patch notes here [on|off]",
)

SHORT = CommandInfo(
    command="short",
    brief="/short [topics] - Post one of this week's top gaming Shorts, or the best Short on your topics",
    usage=(
        "Usage: /short [topics]\n"
        "  No topics: one of this week's most-viewed Shorts in YouTube's Gaming category.\n"
        "  Topics: the most-viewed Short on those topics this week, widening to the past\n"
        "  month and then all time when nothing new turns up. Up to 100 characters.\n"
        "  Never repeats a Short this chat has had in the last 30 days.\n\n"
        "Examples:\n"
        "  /short\n"
        "  /short counter strike"
    ),
    menu_description="Post a top YouTube Short [topics..]",
)

GIFS = CommandInfo(
    command="gifs",
    brief="/gifs [on|off] - Show or switch the GIFs the bot adds to its big moments",
    usage=(
        "Usage: /gifs [on|off]\n"
        "  No argument: show whether GIFs are on in this chat.\n"
        "  on: add a GIF to the big moments - a full stack,\n"
        "  bails and comebacks, the CS2 night's verdict and the\n"
        "  game-day poke. On by default.\n"
        "  off: no GIFs - the moments go out as plain text,\n"
        "  and the CS2 verdict is skipped"
    ),
    menu_description="Show or switch GIFs at big moments [on|off]",
)

UNVERIFY = CommandInfo(
    command="unverify",
    brief="/unverify @user - Start a 1-hour group vote to revoke a member's age verification",
    usage=(
        "Usage: reply to a member's message with /unverify, or /unverify @username\n"
        "  Starts a 1-hour Yes/No poll. It passes with at least 3 yes and more yes than no.\n"
        "  An unverified member gets a 🔞 badge and the bot roasts their event votes.\n"
        "  @username only works for members who have voted on an event before.\n\n"
        "Examples:\n"
        "  /unverify @william\n"
        "  /unverify (as a reply to their message)"
    ),
    menu_description="Vote to revoke a member's age verification",
)

VERIFY = CommandInfo(
    command="verify",
    brief="/verify @user - Start a 1-hour group vote to restore a member's age verification",
    usage=(
        "Usage: reply to a member's message with /verify, or /verify @username\n"
        "  Starts a 1-hour Yes/No poll. It passes with at least 3 yes and more yes than no,\n"
        "  and removes the 🔞 badge.\n"
        "  @username only works for members who have voted on an event before.\n\n"
        "Examples:\n"
        "  /verify @william\n"
        "  /verify (as a reply to their message)"
    ),
    menu_description="Vote to restore a member's age verification",
)

BOT_SHORT_DESCRIPTION = "ONGAbot - the only bot you'll ever need"

BOT_DESCRIPTION = (
    "ONGAbot helps group chats organize recurring events with Telegram polls. "
    "Create event polls, manage weekly schedules, and track participation — "
    "all without leaving your chat."
)

# Ordered for help text assembly
ALL_COMMANDS = [
    HELP,
    CHANGELOG,
    ONGA,
    NEWEVENT,
    CANCELEVENT,
    UPDATEEVENT,
    SCHEDULE,
    RESCHEDULE,
    DESCHEDULE,
    TIMEZONE,
    AUTHORIZE,
    DEAUTHORIZE,
    DEBUG,
    STATISTICS,
    LEADERBOARD,
    SHRINK,
    CS2,
    CS2PATCHES,
    SHORT,
    GIFS,
    UNVERIFY,
    VERIFY,
    LINKSTEAM,
    UNLINKSTEAM,
]

# The commands a private chat with the bot answers, in help order: the private /help and the
# private command menu list exactly these.
PRIVATE_COMMANDS = [cmd for cmd in ALL_COMMANDS if cmd.private]

# Command names let through the authorization gate in a private chat. /start is not in
# ALL_COMMANDS (it is hidden from /help and the menu) but is the first thing Telegram sends
# when someone opens the bot, so it must pass too.
PRIVATE_COMMAND_NAMES = frozenset({"start"} | {cmd.command for cmd in PRIVATE_COMMANDS})
