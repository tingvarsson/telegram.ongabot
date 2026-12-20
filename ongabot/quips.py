"""This module builds the chat reply sent right after someone votes in an event poll.

Every reply opens with a theatrical headline stating what happened - a first answer or a
change, and from what to what - followed by a hand-written line of banter for that exact path,
e.g. bailing from game to No-op, or a motivational one for coming back from No-op to game. A
game vote is also judged on how many of the poll's time slots it covers: every slot is
praised, only some is shamed. See build_vote_reply for the matrix, HEADLINES for the headlines
and BANTER_BY_PATH for which pool each path draws from.
"""

import logging
import random
from collections.abc import Hashable
from enum import Enum
from typing import Dict, List, Optional, Sequence, Tuple

_logger = logging.getLogger(__name__)

# Every pool holds exactly this many lines, so no path gets noticeably more repetitive.
POOL_SIZE = 30
# The banter follows a "— " on the line below the headline (or a short slot verdict lead), so
# it is kept to about one phone line on its own.
MAX_LINE_LENGTH = 60
# Every path rotates through this many headlines, see HEADLINES.
HEADLINES_PER_PATH = 3
# A headline, without the voter's name, stays within one phone line.
MAX_HEADLINE_LENGTH = 50


class Answer(Enum):
    """What a poll answer boils down to. The value is how the reply names it."""

    GAME = "game"
    MAYBE = "Maybe"
    NO_OP = "No-op"


def categorize(option_ids: Sequence[int], num_slots: int) -> Answer:
    """Boil a (possibly multi-option) answer down to one Answer.

    The poll's first num_slots options are time slots, followed by No-op and then Maybe Baby
    (see eventcreator._create_poll_options). Any time slot counts as game, the same rule as
    UserData.calculate_played_streak. Otherwise ticking Maybe Baby - even alongside No-op -
    is closer to "unsure" than to "no", so it counts as Maybe.
    """
    if any(option_id < num_slots for option_id in option_ids):
        return Answer.GAME
    if num_slots + 1 in option_ids:
        return Answer.MAYBE
    return Answer.NO_OP


def slot_count(option_ids: Sequence[int], num_slots: int) -> int:
    """How many of the poll's time slots an answer picks; see categorize for the option layout."""
    return sum(1 for option_id in option_ids if option_id < num_slots)


class Coverage(Enum):
    """How much of the evening a game vote covers."""

    ALL = "all"
    SOME = "some"


def _coverage(answer: Optional[Answer], slots: int, num_slots: int) -> Optional[Coverage]:
    """The slot coverage of a game answer, or None when there is nothing to judge.

    A non-game answer has no slots, a single-slot poll has nothing to choose between, and a
    caller that passes no slot count (slots=0) gets no verdict.
    """
    if answer is not Answer.GAME or num_slots < 2 or slots < 1:
        return None
    return Coverage.ALL if slots >= num_slots else Coverage.SOME


class Banter(Enum):
    """One pool of banter per path that gets one. Named after the path it is written for."""

    FIRST_MAYBE = "first_maybe"
    FIRST_NO_OP = "first_no_op"
    GAME_TO_MAYBE = "game_to_maybe"
    GAME_TO_NO_OP = "game_to_no_op"
    MAYBE_TO_NO_OP = "maybe_to_no_op"
    NO_OP_TO_MAYBE = "no_op_to_maybe"
    MAYBE_TO_GAME = "maybe_to_game"
    NO_OP_TO_GAME = "no_op_to_game"
    RETRACTED_GAME = "retracted_game"
    RETRACTED_MAYBE = "retracted_maybe"
    RETRACTED_NO_OP = "retracted_no_op"
    # Not tied to a path: every vote by a member the group voted unverified (see verification.py).
    UNVERIFIED = "unverified"
    # Not tied to a path either: the morning poke at everyone who has not voted (see poke.py).
    POKE = "poke"
    # Not tied to a path: the verdict on a game vote that picks every slot, or only some.
    ALL_SLOTS = "all_slots"
    SOME_SLOTS = "some_slots"


# (previous answer, new answer) -> pool. None as previous means a first answer, None as new
# means the vote was retracted (and not replaced in time). Spelled out path by path rather
# than assembled, so every path that gets banter is visible here. A first game vote and a
# change within the same category are about the slots instead, see build_vote_reply, so they
# are absent.
BANTER_BY_PATH: Dict[Tuple[Optional[Answer], Optional[Answer]], Banter] = {
    (None, Answer.MAYBE): Banter.FIRST_MAYBE,
    (None, Answer.NO_OP): Banter.FIRST_NO_OP,
    (Answer.GAME, Answer.MAYBE): Banter.GAME_TO_MAYBE,
    (Answer.GAME, Answer.NO_OP): Banter.GAME_TO_NO_OP,
    (Answer.MAYBE, Answer.NO_OP): Banter.MAYBE_TO_NO_OP,
    (Answer.NO_OP, Answer.MAYBE): Banter.NO_OP_TO_MAYBE,
    (Answer.MAYBE, Answer.GAME): Banter.MAYBE_TO_GAME,
    (Answer.NO_OP, Answer.GAME): Banter.NO_OP_TO_GAME,
    (Answer.GAME, None): Banter.RETRACTED_GAME,
    (Answer.MAYBE, None): Banter.RETRACTED_MAYBE,
    (Answer.NO_OP, None): Banter.RETRACTED_NO_OP,
}

# The theatrical headline that opens the reply, per path in BANTER_BY_PATH. These are format
# templates: {name} is the voter, and {previous} and {new} are the answers at either end
# wherever the path has them, so every headline still says what was answered or switched.
HEADLINES: Dict[Tuple[Optional[Answer], Optional[Answer]], List[str]] = {
    (None, Answer.MAYBE): [
        "🎭 {name} steps into the spotlight... with a {new}",
        "🌫️ A mysterious {new} emerges from {name}",
        "🎻 Cue the violins: {name} votes {new}",
    ],
    (None, Answer.NO_OP): [
        "💀 TRAGEDY! {name} votes {new}",
        "🥀 Alas, poor {name} votes {new}",
        "📰 BREAKING: {name} votes {new}",
    ],
    (Answer.GAME, Answer.MAYBE): [
        "😰 GASP! {name} wobbles from {previous} to {new}",
        "🎭 Doubt creeps in! {name}: {previous} → {new}",
        "📉 {name} retreats from {previous} to {new}!",
    ],
    (Answer.GAME, Answer.NO_OP): [
        "🎭 BETRAYAL! {name} abandons {previous} for {new}!",
        "🔪 A knife in the back! {name}: {previous} → {new}",
        "💔 HEARTBREAK! {name} goes from {previous} to {new}",
    ],
    (Answer.MAYBE, Answer.NO_OP): [
        "🥀 The fence collapses! {name}: {previous} → {new}",
        "⚰️ RIP hope. {name} drops from {previous} to {new}",
        "🎭 The mask slips! {name}: {previous} → {new}",
    ],
    (Answer.NO_OP, Answer.MAYBE): [
        "👀 WAIT! {name} creeps from {previous} to {new}",
        "🌅 A glimmer! {name} goes from {previous} to {new}",
        "🎭 Hold the phone! {name}: {previous} → {new}",
    ],
    (Answer.MAYBE, Answer.GAME): [
        "🎺 HARK! {name} rises from {previous} to {new}!",
        "🔥 The crowd roars! {name}: {previous} → {new}!",
        "🦸 A hero steps up! {name}: {previous} → {new}!",
    ],
    (Answer.NO_OP, Answer.GAME): [
        "🚨 PLOT TWIST! {name} crawls back from {previous} to {new}!",
        "⚡ IT'S ALIVE! {name} rises from {previous} to {new}!",
        "🎆 MIRACLE! {name} flips from {previous} to {new}!",
    ],
    (Answer.GAME, None): [
        "😱 {name} yanks their {previous} vote into the void",
        "🕳️ VANISHED! {name}'s {previous} vote is gone",
        "🚪 {name} slips out, {previous} vote and all",
    ],
    (Answer.MAYBE, None): [
        "💨 POOF! {name}'s {previous} vote has evaporated",
        "👻 {name} ghosts their own {previous} vote",
        "🌫️ {name}'s {previous} vote fades into the mist",
    ],
    (Answer.NO_OP, None): [
        "🤯 SHOCK! {name} takes back their {previous} vote",
        "🎭 A twist! {name}'s {previous} vote is no more",
        "😮 {name} un-votes their {previous}. What now?",
    ],
}

# Fixed headlines for the replies that are about the slots rather than a path: a first game
# vote, and a change within game that moves up to every slot or down from it.
FIRST_GAME_HEADLINES: Dict[Coverage, str] = {
    Coverage.ALL: "👑 {name} votes ALL {num_slots} slots!",
    Coverage.SOME: "🤨 {name} votes {slots} of {num_slots} slots",
}
SLOT_CHANGE_HEADLINES: Dict[Coverage, str] = {
    Coverage.ALL: "👑 {name} went from {previous_slots} to ALL {num_slots} slots!",
    Coverage.SOME: "📉 {name} went from all {num_slots} to {slots} of {num_slots} slots",
}
# The lead of the verdict line appended when someone switches to game from Maybe or No-op.
VERDICT_LEADS: Dict[Coverage, str] = {
    Coverage.ALL: "👑 ALL {num_slots} slots, too",
    Coverage.SOME: "🤨 Only {slots} of {num_slots} slots though",
}
# A first game vote on a single-slot poll, and a change that stays within one category.
CLASSIC_PRAISE = "🎉 Wow {name}, what a great job answering that poll!"
SUSPICIOUS = "🕵️ Hmm, suspicious... {name} changed their vote"

VERDICT_POOL: Dict[Coverage, Banter] = {Coverage.ALL: Banter.ALL_SLOTS, Coverage.SOME: Banter.SOME_SLOTS}

POOLS: Dict[Banter, List[str]] = {
    # Fence-sitting.
    Banter.FIRST_MAYBE: [
        "Schrödinger's teammate: both in and out until observed",
        "the fence is comfy, apparently",
        "keeping everyone guessing, as is tradition",
        "a firm, confident, unwavering 'eh'",
        "we'll pencil you in. Very lightly.",
        "loading... please wait",
        "one foot in the lobby, one foot on the couch",
        "the official vote of people with a backup plan",
        "commitment issues, but make it a poll",
        "that's a 50/50 we can work with",
        "hovering over the accept button like it's a mine",
        "the Maybe Baby is strong with this one",
        "we'll save a seat. Probably.",
        "maybe is just yes with stage fright",
        "reserving the right to show up dramatically",
        "a true master of the soft commit",
        "holding every option open like a CT on a stack",
        "not a no! We'll take it.",
        "the heart says yes, the calendar says hmm",
        "consulting the stars, the family and the fridge",
        "we'll know more after the vibe check",
        "buying time like a force-buy round",
        "all the hope, none of the certainty",
        "check back later, results may vary",
        "flipped a coin and it landed on its edge",
        "noncommittal, but in a charming way",
        "the classic 'I'll see how I feel'",
        "somewhere between ready and asleep",
        "we'll leave the lobby door unlocked",
        "hope springs eternal",
    ],
    # Sitting it out.
    Banter.FIRST_NO_OP: [
        "off to witness protection for the night",
        "saving energy for absolutely nothing",
        "opened the group chat just to say no",
        "a hard pass, delivered with confidence",
        "the couch has claimed another one",
        "benched by their own coach",
        "respect the honesty, mourn the loss",
        "one fewer headset on the call tonight",
        "the squad will remember this",
        "sitting this one out like a lurker in spawn",
        "gone AFK before the match even started",
        "the most decisive vote in the whole poll",
        "declining the invite, loudly",
        "choosing peace. For tonight.",
        "No-op: does nothing, exactly as advertised",
        "going dark. Radio silence.",
        "their seat goes to the highest bidder",
        "rage-quit before the warmup",
        "at least they said it out loud",
        "someone has a life tonight, apparently",
        "choosing sleep over clutches",
        "leaving the lobby before it's even a lobby",
        "the bench appreciates the company",
        "we'll tell the stories without you",
        "a vote that simply says: nope",
        "unavailable, unbothered, unplugged",
        "sending thoughts and prayers instead of frags",
        "already in pajamas, probably",
        "zero rounds, zero regrets",
        "the lobby weeps quietly",
    ],
    # Going wobbly.
    Banter.GAME_TO_MAYBE: [
        "cold feet already?",
        "the confidence was short-lived",
        "downgraded from a yes to a shrug",
        "someone checked their calendar",
        "the commitment was nice while it lasted",
        "wobbling like a jiggle-peek",
        "from locked in to loosely attached",
        "the yes has developed a slight limp",
        "hedging bets like a seasoned gambler",
        "real life has entered the chat",
        "that slot looks lonely without you",
        "the schedule gods have spoken",
        "going from full buy to eco",
        "wait, what happened since that vote?",
        "the enthusiasm has left the building",
        "backpedaling at max walk speed",
        "one step back, still in the doorway",
        "the dream is alive, but on life support",
        "suddenly the vibes are uncertain",
        "retreating to the safety of the fence",
        "the yes got a little less yes",
        "we saw that, and we're choosing hope",
        "trading a sure thing for a maybe. Bold.",
        "demoted from starter to substitute",
        "second thoughts arriving right on schedule",
        "hold on, is this a slow-motion bail?",
        "the plan got downgraded to a draft",
        "turning a promise into a possibility",
        "falling back to the fence line",
        "the resolve cracked like cheap glass",
    ],
    # Bailing out.
    Banter.GAME_TO_NO_OP: [
        "cold feet, huh?",
        "bailed harder than a 1v5 retake",
        "the squad has been abandoned",
        "from locked in to logged off",
        "betrayal, in poll form",
        "Et tu, teammate?",
        "the slot is empty and so are our hearts",
        "left us hanging like a bad smoke",
        "from carry to couch in one click",
        "the team is down a player before warmup",
        "abandoned the match. Cooldown incoming.",
        "that's a rage-quit before the first round",
        "the promise was a bluff all along",
        "we had a deal!",
        "unsubscribed from game night",
        "full retreat, no smoke, no flash",
        "picked the couch over the crew",
        "a whole slot, gone just like that",
        "gone like a drop you forgot to pick up",
        "the lineup just got shorter",
        "a tragic turn of events",
        "the voice chat just went quiet",
        "and just like that, the squad shrinks",
        "switched sides mid-round",
        "packed up and left without a word",
        "the retreat was swift and merciless",
        "we'll remember this at the next draft",
        "that's a teamkill on game night",
        "leaving before the bomb even got planted",
        "the audacity, honestly",
    ],
    # The maybe was a no all along.
    Banter.MAYBE_TO_NO_OP: [
        "at least it's a clear no now",
        "the maybe was a no in a trench coat",
        "saw that coming from spawn",
        "the fence finally collapsed",
        "the suspense is over, and so is the hope",
        "the box has been opened. It's a no.",
        "thanks for the honesty, eventually",
        "the coin landed. Tails.",
        "maybe baby, now maybe not",
        "we all knew, but thanks for confirming",
        "from probably not to definitely not",
        "the soft no has hardened",
        "decisive at last, just in the wrong direction",
        "the vibe check came back negative",
        "the verdict is in: couch wins",
        "the maybe has been officially retired",
        "confirmed: not coming, not sorry",
        "we'll stop saving that seat now",
        "every maybe dies a little eventually",
        "picked a side at last. We'll live.",
        "the hope was fun while it lasted",
        "fell off the fence, on the couch side",
        "clarity achieved, attendance not",
        "the 'we'll see' has been seen",
        "the long goodbye is complete",
        "upgraded the uncertainty to a no",
        "at least the ending wasn't a twist",
        "the mystery is solved, sadly",
        "said maybe, meant no, now says no",
        "the loading screen is done: it's a no",
    ],
    # The door opens a crack.
    Banter.NO_OP_TO_MAYBE: [
        "the door is open a crack",
        "wait, is that a pulse?",
        "the couch is losing its grip",
        "from no to hmm. Progress!",
        "something stirs in the shadows",
        "the ice is melting",
        "a comeback arc is forming",
        "we see you peeking through the blinds",
        "not a yes, but we'll take the plot twist",
        "the lobby light is back on",
        "hope has entered the chat",
        "negotiations have reopened",
        "one small step toward the lobby",
        "second thoughts, and good ones this time",
        "the no has softened. Keep going.",
        "from hard pass to soft maybe",
        "we're so back (maybe)",
        "the witness protection program has a leak",
        "reconsidering, as they should",
        "the fence is closer to the lobby side",
        "a flicker of interest detected",
        "halfway out of the pajamas",
        "defrosting nicely",
        "the bench is getting restless",
        "the no is now under review",
        "a door, a crack, a glimmer",
        "one more nudge and they're in",
        "the plot thickens",
        "reconnecting... 50%",
        "maybe is the new yes, right?",
    ],
    # Motivational: hype for committing.
    Banter.MAYBE_TO_GAME: [
        "that's the spirit!",
        "finally, a straight answer. Let's go!",
        "the squad just got stronger",
        "commitment looks good on you",
        "left the fence behind. Legend.",
        "locked in. Love to see it.",
        "welcome to the lineup!",
        "that's what we like to hear",
        "the maybe grew up to be a yes",
        "full buy, no hesitation. Respect.",
        "decisive, heroic, ready to frag",
        "now we're talking!",
        "the lobby lights up",
        "that's a clutch decision right there",
        "certified teammate energy",
        "from maybe to MVP candidate",
        "the stars aligned. See you there!",
        "this is how legends are made",
        "backing the team when it counts",
        "one more gamer, infinite more hype",
        "said yes to the squad. Hero behavior.",
        "the vibe check passed with flying colors",
        "ready up, it's happening!",
        "the doubt is gone, the frags await",
        "that's the energy we needed",
        "your seat has been warmed for you",
        "the team roars in approval",
        "commitment unlocked!",
        "good call. Great call, actually.",
        "one step closer to a full five-stack",
    ],
    # Motivational: hype for the comeback.
    Banter.NO_OP_TO_GAME: [
        "the prodigal gamer returns!",
        "comeback of the season!",
        "the couch lost. The squad won.",
        "back from the dead and ready to frag",
        "redemption arc complete",
        "that's a reconnect we love to see",
        "from benched to starting lineup!",
        "never doubted you. Okay, briefly.",
        "the hero we needed tonight",
        "the lobby just got a lot louder",
        "plot twist of the week!",
        "respawned and ready",
        "a true legend changes plans for the team",
        "the no has been overruled. Welcome back!",
        "out of retirement for one more night",
        "pajamas off, headset on!",
        "the squad celebrates this U-turn",
        "from no-show to showtime",
        "choosing glory over sleep. Respect.",
        "out of witness protection and into the lobby",
        "that's a 1v5 clutch of a decision",
        "welcome back, soldier",
        "the comeback kid strikes again",
        "the bench is empty, the lobby is full",
        "saw the light. The RGB light.",
        "the team is whole again!",
        "turned it around like a pistol-round win",
        "the best kind of flip-flop",
        "hype levels rising!",
        "grab a seat, the party just got better",
    ],
    # Ghosting the lobby.
    Banter.RETRACTED_GAME: [
        "ghosting the lobby, are we?",
        "the slot has been vacated without notice",
        "gone without a trace or a goodbye",
        "vanished like a ninja defuse",
        "the vote evaporated. Suspicious.",
        "the checkbox is empty and so is the slot",
        "the seat is empty and nobody knows why",
        "disconnected. Reconnect pending?",
        "we'll wait by the lobby. Forever, maybe.",
        "silent exit, loud implications",
        "the vote got un-voted",
        "a vote was here. Now it's not.",
        "no yes, no no, just vibes",
        "Houdini would be proud",
        "this feels like the start of a bail",
        "the squad looks around nervously",
        "going stealth mode on game night",
        "the ctrl+z of commitments",
        "timed out like a bad connection",
        "the lineup has a mysterious gap",
        "we noticed. We always notice.",
        "packing up quietly, hoping nobody saw",
        "retreated without calling it",
        "the slot is up for grabs again",
        "sent to the shadow realm, apparently",
        "now you see it, now you don't",
        "that vote had a short, happy life",
        "left the server with no explanation",
        "the audacity of an empty checkbox",
        "unplugged from the plan, it seems",
    ],
    # Not even a maybe.
    Banter.RETRACTED_MAYBE: [
        "not even a maybe anymore",
        "too uncommitted even for maybe",
        "the fence got too crowded",
        "maybe has become maybe not, maybe",
        "from uncertain to unknown",
        "a new low in commitment",
        "the maybe went out to get milk",
        "even the fence was too much pressure",
        "the soft commit went softer",
        "wavering has evolved into vanishing",
        "the question mark just left",
        "an answer so vague it disappeared",
        "fading out like a flash in daylight",
        "undecided about being undecided",
        "a bold new level of undecided",
        "the fog of war thickens",
        "committed to not committing",
        "the Maybe Baby left the nursery",
        "the most maybe move possible",
        "now officially unknown",
        "the coin rolled under the couch",
        "somewhere between here and nowhere",
        "the maybe got cold feet too",
        "a vote of no confidence in their own vote",
        "that was a lot of hmm",
        "the hope meter just dropped",
        "answer pending, indefinitely",
        "from 50/50 to 0/0",
        "the ghost of a maybe lingers",
        "keeping us guessing at expert level",
    ],
    # Can't even commit to no.
    Banter.RETRACTED_NO_OP: [
        "can't even commit to no",
        "the no was too much commitment",
        "unsaying the no. Interesting...",
        "the no is gone. Is a yes coming?",
        "the door just creaked open",
        "an ex-no. A former no.",
        "the couch lost its grip for a moment",
        "undoing the no is basically a yes, right?",
        "we're choosing to read this as hope",
        "the no has left the building",
        "suspiciously close to changing their mind",
        "no longer a no. Not yet a yes.",
        "stay tuned for the next episode",
        "the rejection has been rejected",
        "a double negative, poll edition",
        "and now we're all left hoping",
        "the bench is empty. Where did they go?",
        "is this a comeback in slow motion?",
        "the veto has been vetoed",
        "we saw that little flicker of hope",
        "not coming, not not coming",
        "the decline was declined",
        "the lobby holds its breath",
        "un-no-ing is a bold strategy",
        "the no evaporated. Draw your own conclusions.",
        "a hard pass turned soft and disappeared",
        "maybe the couch wasn't that comfy",
        "rethinking the whole no thing",
        "a no-op on the no-op",
        "the refusal has been refunded",
    ],
    # Voted unverified by the group, so every vote gets carded.
    Banter.UNVERIFIED: [
        "does your mum know you're voting?",
        "please hand the phone back to your parents",
        "votes from minors are for decoration only",
        "past your bedtime, isn't it?",
        "the lobby is 18+, the ballot box apparently isn't",
        "cute. Now go finish your homework.",
        "ID please. No, the real one.",
        "noted, in crayon",
        "we'll need a note from a guardian for that",
        "the kids' table has its own poll",
        "adorable. Who taught you to vote?",
        "sippy cup in one hand, poll in the other",
        "recess is over, back to class",
        "the council remembers what you did",
        "your vote has been forwarded to your parents",
        "someone check this one's birth certificate",
        "big vote energy for someone this young",
        "screen time is almost up",
        "voting unsupervised again, are we?",
        "the babysitter has been notified",
        "that vote is pending age verification",
        "fake ID detected, vote logged anyway",
        "aww, they're learning democracy",
        "grounded, but still voting",
        "nap time first, games after",
        "the unverified have spoken. Nobody listened.",
        "mum said one game only",
        "juice box break before the first round?",
        "next time, put your age in the poll",
        "carded at the poll box, again",
    ],
    # The morning poke: nudging the silent ones towards the poll box.
    Banter.POKE: [
        "the poll won't vote for itself",
        "your thumbs still work, we checked",
        "one tap. That's all we ask.",
        "the lobby is lonely without you",
        "silence is not a valid answer",
        "the poll box misses you",
        "No-op is an answer too, you know",
        "we can see you reading this",
        "tick a box, any box",
        "four players is a sad number",
        "the stack won't fill itself",
        "vote now, apologise later",
        "your seat is getting cold",
        "the bot is watching. Always.",
        "Maybe Baby is right there, just saying",
        "democracy dies in darkness, and in unread polls",
        "friendly reminder, with menace",
        "the poll closes when the first round starts",
        "you had all week. The poll is still open.",
        "even the bot voted. Well, almost.",
        "your absence has been noted",
        "the CT spawn has a free spot",
        "boot up the phone, then boot up the game",
        "consider this your warmup round",
        "the ONE sees all non-voters",
        "rise and shine, it's game day",
        "skipping the poll won't skip the shame",
        "one vote closer to a full lobby",
        "don't make us ping you twice",
        "the scoreboard needs your name on it",
    ],
    # Every slot ticked: a standing ovation.
    Banter.ALL_SLOTS: [
        "a true servant of the squad",
        "now THAT is commitment",
        "every slot, every time. Legendary.",
        "the calendar bows before you",
        "flexibility so strong it should be illegal",
        "available from warmup to last call",
        "the scheduler's dream come true",
        "a full house of availability",
        "whenever we play, you're there. Hero.",
        "no slot left behind",
        "the hall of fame has a new plaque",
        "this is what peak teammate looks like",
        "an open calendar and an open heart",
        "the squad salutes you 🫡",
        "maximum availability unlocked",
        "the poll box sheds a single proud tear",
        "any time, any place, any round",
        "the ultimate yes",
        "free all night. As it should be.",
        "the five-stack's best friend",
        "time slots? You took them all.",
        "a clean sweep of the schedule",
        "flexible like a pro player's wrists",
        "the lobby can start whenever. Bless you.",
        "this vote deserves a standing ovation",
        "MVP of the poll, no contest",
        "the bot is genuinely moved",
        "no excuses, no limits, all slots",
        "the gold standard of voting",
        "the whole evening, pledged to the squad",
    ],
    # Only some slots ticked: available, with conditions.
    Banter.SOME_SLOTS: [
        "picky, picky. The lobby has a schedule too",
        "the other slots would like a word",
        "playing hard to get with the calendar",
        "a part-time hero, apparently",
        "available, terms and conditions apply",
        "commitment, but with an asterisk",
        "cherry-picking slots like it's a buffet",
        "the rest of the evening is mysteriously booked",
        "half in, half 'I have a thing'",
        "the unpicked slots weep in silence",
        "the fine print says: some restrictions apply",
        "a limited-time offer, apparently",
        "we'll schedule around your majesty",
        "the squad must bend to your timetable",
        "selective availability, how exclusive",
        "what's wrong with the other slots, hmm?",
        "would it kill you to tick one more?",
        "the scheduler sighs heavily",
        "a VIP with a very tight agenda",
        "slots left on the table, tsk tsk",
        "the flexibility of a brick wall",
        "only on your terms, as always",
        "trimming the evening like a bonsai",
        "shows up, but by appointment only",
        "so close to a full sweep. So close.",
        "the other slots were never even considered",
        "an availability window the size of a keyhole",
        "it's a start. A narrow one.",
        "we'll take what we can get, apparently",
        "the calendar has spoken, and it's stingy",
    ],
}

# Per-pool shuffled decks, dealt from the end, and the line each pool dealt last. Kept in
# memory only - after a restart every pool is simply reshuffled. Keyed by any pool key, so
# other banter (see shrink.py) deals from the same machinery.
_bags: Dict[Hashable, List[str]] = {}
_last: Dict[Hashable, str] = {}


def deal(key: Hashable, lines: Sequence[str]) -> str:
    """Deal the next line from the pool of lines stored under key.

    Lines come from a shuffled deck, so every line is used before any repeats, and a fresh
    shuffle never starts with the line that was just dealt.
    """
    bag = _bags.get(key)
    if not bag:
        bag = list(lines)
        random.shuffle(bag)
        # Dealt from the end: swap the previous deck's last line away from the top.
        if len(bag) > 1 and bag[-1] == _last.get(key):
            bag[0], bag[-1] = bag[-1], bag[0]
        _bags[key] = bag
        _logger.debug("Reshuffled banter pool %s", key)
    line = bag.pop()
    _last[key] = line
    return line


def next_banter(kind: Banter) -> str:
    """Deal the next line from kind's pool, all POOL_SIZE lines before any repeats."""
    return deal(kind, POOLS[kind])


def next_headline(path: Tuple[Optional[Answer], Optional[Answer]]) -> str:
    """Deal the next headline template for path, rotating through all of them before repeats."""
    return deal(("headline", path), HEADLINES[path])


def _with_banter(headline: str, banter: str) -> str:
    """Put the banter on its own line under the headline."""
    return f"{headline}\n— {banter}"


def build_vote_reply(  # pylint: disable=too-many-arguments
    name: str,
    previous: Optional[Answer],
    new: Answer,
    unverified: bool = False,
    *,
    slots: int = 0,
    previous_slots: int = 0,
    num_slots: int = 0,
) -> str:
    """Build the reply to a vote. previous is None for a user's first answer to the poll.

    slots and previous_slots are how many time slots the new and the previous answer pick, out
    of the poll's num_slots, see slot_count. They decide the slot verdict on a game vote:
    - a first game vote is all about the slots: praise for every slot, shame for only some
    - a change within game that crosses between every slot and only some is judged the same
      way; any other change within one category gets the suspicious line
    - every other path gets its headline and banter, plus a verdict line if it ends on game
    A single-slot poll has no verdict, and its first game vote gets the classic praise.

    An unverified voter gets a plain lead on every path, including the ones that normally
    keep a fixed line, followed by a line from the UNVERIFIED pool and no verdict.
    """
    if unverified:
        return _unverified_vote_reply(name, previous, new)

    counts = {"name": name, "slots": slots, "previous_slots": previous_slots, "num_slots": num_slots}
    coverage = _coverage(new, slots, num_slots)
    _logger.debug("Vote reply for %s: %s of %s slots, coverage=%s", name, slots, num_slots, coverage)
    if previous is None and new is Answer.GAME:
        if coverage is None:
            return CLASSIC_PRAISE.format(**counts)
        return _with_banter(FIRST_GAME_HEADLINES[coverage].format(**counts), next_banter(VERDICT_POOL[coverage]))
    if previous is new:
        before = _coverage(previous, previous_slots, num_slots)
        if coverage is not None and before is not None and coverage is not before:
            return _with_banter(SLOT_CHANGE_HEADLINES[coverage].format(**counts), next_banter(VERDICT_POOL[coverage]))
        # Covers slot-to-slot moves, like 19.00 -> 19.40, as well as re-voting the same thing.
        return SUSPICIOUS.format(**counts)

    path = (previous, new)
    _logger.debug("Vote reply for %s uses banter pool %s", name, BANTER_BY_PATH[path].name)
    headline = next_headline(path).format(name=name, previous=previous.value if previous else "", new=new.value)
    reply = _with_banter(headline, next_banter(BANTER_BY_PATH[path]))
    if coverage is not None:
        # Switching to game from Maybe or No-op: the hype line stays, the slots get judged too.
        reply += f"\n{VERDICT_LEADS[coverage].format(**counts)} — {next_banter(VERDICT_POOL[coverage])}"
    return reply


def _unverified_vote_reply(name: str, previous: Optional[Answer], new: Answer) -> str:
    """A plain lead saying what happened, followed by a roast from the UNVERIFIED pool."""
    if previous is None:
        lead = f"{name} votes {new.value}"
    elif previous is new:
        lead = f"{name} changed their vote"
    else:
        lead = f"{name} went from {previous.value} to {new.value}"
    _logger.debug("Vote reply for unverified %s uses banter pool %s", name, Banter.UNVERIFIED.name)
    return f"{lead} — {next_banter(Banter.UNVERIFIED)}"


def build_retraction_reply(name: str, previous: Answer, unverified: bool = False) -> str:
    """Build the reply to a vote that was retracted and not replaced in time."""
    if unverified:
        return f"{name} pulled their {previous.value} vote — {next_banter(Banter.UNVERIFIED)}"
    path = (previous, None)
    headline = next_headline(path).format(name=name, previous=previous.value, new="")
    return _with_banter(headline, next_banter(BANTER_BY_PATH[path]))
