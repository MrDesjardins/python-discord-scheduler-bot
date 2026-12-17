"""Information about Siege"""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Mapping, Optional, Union

import discord

from deps.models import ActivityTransition, SiegeActivityAggregation
from deps.mybot import MyBot
from deps.log import print_log
from deps.tribemarkets import infer_map_name, unnamed_playlist_map

NO_RANK_ROLE = "Unranked"

# Maximum age for treating a stored activity transition as a new event. Past
# this, only the current state counts; otherwise any later presence update in
# the channel replays an old match start/end.
VOICE_TRANSITION_MAX_AGE_MINUTES = 10

siege_ranks = [
    "Legend",
    "Champion",
    "Diamond",
    "Emerald",
    "Platinum",
    "Gold",
    "Silver",
    "Bronze",
    "Copper",
    NO_RANK_ROLE,
]

# Competitive tiers used for LFG pings; Unranked is handled separately.
RANKED_LFG_RANKS = siege_ranks[:-1]
QUEUE_RANK_ORDER = [
    "Copper",
    "Bronze",
    "Silver",
    "Gold",
    "Platinum",
    "Emerald",
    "Diamond",
    "Champion",
    "Legend",
]

# Legend Division is a separate top ladder: its players also keep a normal
# ranked rank, so they can queue with the same ranks as a Champion.
QUEUE_COMPATIBLE_RANKS = {
    "Copper": ["Copper", "Bronze", "Silver", "Gold"],
    "Bronze": ["Copper", "Bronze", "Silver", "Gold", "Platinum"],
    "Silver": ["Copper", "Bronze", "Silver", "Gold", "Platinum", "Emerald"],
    "Gold": ["Copper", "Bronze", "Silver", "Gold", "Platinum", "Emerald", "Diamond"],
    "Platinum": ["Bronze", "Silver", "Gold", "Platinum", "Emerald", "Diamond", "Champion", "Legend"],
    "Emerald": ["Silver", "Gold", "Platinum", "Emerald", "Diamond", "Champion", "Legend"],
    "Diamond": ["Gold", "Platinum", "Emerald", "Diamond", "Champion", "Legend"],
    "Champion": ["Platinum", "Emerald", "Diamond", "Champion", "Legend"],
    "Legend": ["Platinum", "Emerald", "Diamond", "Champion", "Legend"],
}


def is_no_rank_role(role_name: str) -> bool:
    """Return True for the Discord role used when a player has no current ranked tier."""
    return role_name == NO_RANK_ROLE


def resolve_rank_role_name(rank: Optional[str]) -> str:
    """Map API labels to the Discord rank role name.

    Labels arrive in several spellings: Tracker.gg reports the tier alone
    ("Gold"), stats.cc reports the full division ("Gold II") and its champion
    tier as "Champions", and stats.cc pads a couple of divisions with a
    non-breaking space ("Diamond\\xa0II"). Comparing the raw label against
    ``siege_ranks`` therefore fell through to Unranked, so stats.cc profile
    setup and rank refreshes stripped the member's rank role instead of
    applying it (regression from d68bded's resolver when 92224ef made setup
    feed stats.cc's full labels into it). Match on the tier token instead.
    """
    if rank in siege_ranks:
        return rank
    if not isinstance(rank, str):
        return NO_RANK_ROLE
    tokens = rank.split()  # split on any whitespace; stats.cc uses \xa0
    token = tokens[0].lower() if tokens else ""
    if token in ("champion", "champions"):
        return "Champion"
    if token in ("legend", "legends", "legend-division"):
        return "Legend"
    for tier in siege_ranks:
        if tier.lower() == token:
            return tier
    return NO_RANK_ROLE


def get_color_for_rank(member: discord.Member) -> int:
    """Return a color per rank"""
    color_map = {
        "Legend": 0xFFD700,  # Gold
        "Champion": 0xFFC0CB,  # Pink
        "Diamond": 0x800080,  # Purple
        "Emerald": 0x008000,  # Green
        "Platinum": 0x00FFFF,  # Cyan
        "Gold": 0xFFFF00,  # Yellow
        "Silver": 0x808080,  # Gray
        "Bronze": 0xD2691E,  # Dark Orange
        "Copper": 0x8B0000,  # Dark Red
        NO_RANK_ROLE: 0x2F3136,  # Discord dark gray
    }
    for role in member.roles:
        if role.name in color_map:
            return color_map[role.name]

    return color_map[NO_RANK_ROLE]


def get_user_rank_siege(user: discord.Member) -> str:
    """
    Return the member's Siege rank from their roles.
    When multiple rank roles are present, use the highest competitive tier.
    """
    if user is None:
        return NO_RANK_ROLE

    member_ranks = [
        resolve_rank_role_name(role.name)
        for role in user.roles
        if role.name in siege_ranks or is_no_rank_role(role.name)
    ]
    if not member_ranks:
        return NO_RANK_ROLE
    return min(member_ranks, key=siege_ranks.index)


def get_user_rank_emoji(guild_emoji: dict[str, str], user: discord.Member) -> str:
    """
    Check the user's roles to determine their rank
    The function assumes the server has the standard rank roles and emojis, which might not be the case for your server
    """
    if guild_emoji is None:
        # Should never happen
        guild_emoji = {}

    if user is None:
        return get_guild_rank_emoji(guild_emoji, NO_RANK_ROLE)

    # Use get_user_rank_siege so a member temporarily carrying both Legend and
    # Champion (before role cleanup, or if role order is not by position) shows
    # the highest rank instead of whichever role Discord lists first.
    return get_guild_rank_emoji(guild_emoji, get_user_rank_siege(user))


def get_guild_rank_emoji(guild_emoji: dict[str, str], emoji_name: str) -> str:
    """
    Extract the full emoji code for Discord to use from the emoji name and the guild emoji dictionary
    which contain the unique ID for the emoji
    """
    entry = get_guild_rank_emoji_entry(guild_emoji, emoji_name)
    return f"<:{entry[0]}:{entry[1]}>" if entry else "N/A"


def get_guild_rank_emoji_entry(guild_emoji: dict[str, str], emoji_name: str) -> Optional[tuple[str, str]]:
    """
    ``(emoji name, emoji id)`` of the rank's custom emoji, falling back to the no-rank / Copper emoji;
    None when the guild has none of them. The id is what Discord's CDN needs to serve the icon image.
    """
    if guild_emoji is None:
        # Should never happen
        guild_emoji = {}

    display_name = resolve_rank_role_name(emoji_name)
    if display_name in siege_ranks and display_name in guild_emoji:
        return display_name, guild_emoji[display_name]

    for fallback_name in (NO_RANK_ROLE, "Copper"):
        if fallback_name in guild_emoji:
            return fallback_name, guild_emoji[fallback_name]
    return None


def get_siege_activity(member: discord.Member) -> Optional[discord.Activity]:
    """
    Get the siege activity from the member's activities
    The activity.detail will give information about where in the game the user is (e.g. in a match)
    """
    print_log(f"Checking activities for member {member.display_name}")
    for activity in member.activities:
        if isinstance(activity, discord.Activity):
            print_log(
                f"Activity found: {activity.name}, Details: {activity.details if activity.details else 'No details'}, State: {activity.state if activity.state else 'No state'}, Party: {activity.party if activity.party else 'No party'}, State: {activity.state if activity.state else 'No state'}, Type: {activity.type}, Images: {activity.large_image_text} / {activity.small_image_text}"
            )
            if activity.name == "Rainbow Six Siege" or activity.name == "Tom Clancy's Rainbow Six Siege X":
                return activity
    return None


# Native Siege matches whose end (back to "in MENU") means the players are ready for more.
# The game reports "UNRANKED match - Round 2 / 6" (prod log, Dec 2026) next to "RANKED match ...".
_NATIVE_LFG_MATCH_PREFIXES = ("RANKED match", "STANDARD match", "UNRANKED match")


def get_aggregation_siege_activity(
    dict_users_activities: Mapping[int, Union[ActivityTransition, None]],
) -> SiegeActivityAggregation:
    """
    From the before and after activity detail, get the count of user from different transition to determine
    if we send a message or not
    Possible transition:
        CUSTOM_GAME match XXXXX
        RANKED match XXXXX
        Playing Map Training
        STANDARD match
        Looking for XXXXX match
        ARCADE match XXXXX
        VERSUS AI match XXXXX
        QUICK MATCH match XXXXX
    """
    count_in_menu = 0
    game_not_started = 0
    user_leaving = 0
    warming_up = 0
    done_warming_up_waiting_in_menu = 0
    done_match_waiting_in_menu = 0
    playing_rank = 0
    playing_standard = 0
    looking_ranked_match = 0
    stale_cutoff = datetime.now(timezone.utc) - timedelta(minutes=VOICE_TRANSITION_MAX_AGE_MINUTES)

    for user_id, activity_before_after in dict_users_activities.items():
        if activity_before_after is None:
            continue
        bef = activity_before_after.before
        aft = activity_before_after.after
        # An old transition is current state, not a fresh event. Without this
        # any later presence update in the channel replayed the previous match
        # end (prod Dec 2026: a 16-minute-old completion triggered Auto-LFG).
        if activity_before_after.updated_at is not None and activity_before_after.updated_at < stale_cutoff:
            bef = aft
        if bef is None and aft is None:
            game_not_started += 1
        if aft == "in MENU":
            count_in_menu += 1
        if aft is not None and (
            aft == "Playing Map Training"
            or aft == "Playing SHOOTING RANGE"
            or aft.startswith("ARCADE")
            or aft.startswith("VERSUS AI")
        ):
            warming_up += 1
        if bef is not None and aft is None:
            user_leaving += 1
        if (
            bef is not None
            and (
                bef == "Playing SHOOTING RANGE"
                or bef == "Playing Map Training"
                or bef.startswith("ARCADE")
                or bef.startswith("VERSUS AI")
            )
        ) and aft == "in MENU":
            done_warming_up_waiting_in_menu += 1
        if bef is not None and bef.startswith(_NATIVE_LFG_MATCH_PREFIXES) and aft == "in MENU":
            done_match_waiting_in_menu += 1
        if aft is not None and aft.startswith("RANKED match"):
            playing_rank += 1
        if aft is not None and aft.startswith(("STANDARD match", "UNRANKED match")):
            playing_standard += 1
        # Detect ranked match START. Native Siege can skip the "Looking for" state
        # and transition directly from the main menu when Discord misses an update.
        if (
            bef is not None
            and (bef.startswith("Looking for RANKED match") or bef == "in MENU")
            and aft is not None
            and aft.startswith("RANKED match")
        ):
            looking_ranked_match += 1

    return SiegeActivityAggregation(
        count_in_menu,
        game_not_started,
        user_leaving,
        warming_up,
        done_warming_up_waiting_in_menu,
        done_match_waiting_in_menu,
        playing_rank,
        playing_standard,
        looking_ranked_match,
    )


def get_statscc_activity(member: discord.Member) -> Optional[discord.Activity]:
    """
    Get the stats.cc activity from the member's activities.
    stats.cc is a companion app that reports Siege activity via Discord Rich Presence
    with different detail string formats than the native game.
    """
    for activity in member.activities:
        if isinstance(activity, discord.Activity):
            if activity.name == "stats.cc":
                return activity
    return None


def get_any_siege_activity(member: discord.Member) -> Optional[discord.Activity]:
    """Use native match details when available, otherwise use stats.cc details."""
    native_activity = get_siege_activity(member)
    if native_activity is not None and (native_activity.details or "").strip():
        return native_activity
    # The native-first rule from 421d5ca also accepted name-only Siege presence.
    # That can hide stats.cc's Ranked Flex operator-pick transition and skip the GIF and market.
    return get_statscc_activity(member) or native_activity


def _is_placeholder_detail(detail: Optional[str]) -> bool:
    """True when a source has no usable phase (missing, or sitting in a menu)."""
    if detail is None or not detail.strip():
        return True
    return _casefold_in(detail, (*_STATSCC_MAIN_MENU, "in MENU"))


def _select_presence_detail(
    native_activity: Optional[discord.Activity], statscc_activity: Optional[discord.Activity]
) -> Optional[str]:
    """Pick the source that actually reports the player's phase for this transition.

    Native Siege often freezes on "in MENU" while stats.cc already shows the
    operator pick/in-round phase (and vice versa). Preferring the non-placeholder
    source stops a stale overlay from hiding a start or faking an end.
    """
    native_detail = native_activity.details if native_activity is not None else None
    statscc_detail = statscc_activity.details if statscc_activity is not None else None
    if _is_placeholder_detail(native_detail) and not _is_placeholder_detail(statscc_detail):
        return statscc_detail
    return native_detail if native_detail is not None else statscc_detail


def resolve_presence_transition_details(
    before: discord.Member, after: discord.Member
) -> tuple[Optional[str], Optional[str]]:
    """Details for the before/after sides, each taken from its most informative source."""
    before_detail = _select_presence_detail(get_siege_activity(before), get_statscc_activity(before))
    after_detail = _select_presence_detail(get_siege_activity(after), get_statscc_activity(after))
    return before_detail, after_detail


_STATSCC_MATCH_END_SCORE_RE = re.compile(
    r"(?P<outcome>Winning|Losing|Tied)\s*:\s*(?P<a>\d+)\s*[-–]\s*(?P<b>\d+)",
    re.IGNORECASE,
)


def _details_allowed_for_statscc_ranked_score(details: str) -> bool:
    """
    True when stats.cc details plausibly describe ranked play where ``state`` may carry a live score.

    Includes ``Ranked on <map>`` (post-debounce presence often drops the ``Match Ending:`` prefix).
    """
    return is_statscc_ranked_detail(details) or is_statscc_ranked_between_rounds(details)


@dataclass(frozen=True)
class StatsCcRankedMatchEndResult:
    """Ranked match outcome parsed from stats.cc rich presence (in-round, match ending, or post-round)."""

    won: bool
    our_score: int
    their_score: int
    map_name: Optional[str] = None
    is_tie: bool = False
    #: True only when stats.cc shows ``Match Ending:`` AND the score is actually decided. Siege ranked
    #: is NOT first-to-4: a 3-3 tie goes to overtime that can run 4-3, 4-4, 5-4. A match is decided by a
    #: regulation win (>=4 rounds with a 2+ round lead, e.g. 4-0/4-1/4-2) or an overtime win (>=5 rounds
    #: and not tied, e.g. 5-4/6-5). Non-decided scores (4-3, 4-4, 5-5) stay live because ``Match Ending:``
    #: also appears between rounds.
    is_match_complete: bool = False


def statscc_ranked_score_is_decided(our_score: int, their_score: int) -> bool:
    """Whether a ranked round score can only belong to a finished match.

    Documented decision (commit 2bf6c03, "Fix premature Won status when ranked
    match goes to overtime"): Siege ranked is NOT first-to-4. A 3-3 tie goes to
    overtime, so 4-3 / 4-4 / 5-5 are still live and must keep animating instead
    of prematurely showing a Won/Loss result. A match is decided only by:
      - a regulation win: >= 4 rounds with a 2+ round lead (4-0, 4-1, 4-2), or
      - an overtime win:   >= 5 rounds and not tied (5-4, 6-5, ...).
    """
    high = max(our_score, their_score)
    lead = abs(our_score - their_score)
    decided_in_regulation = high >= 4 and lead >= 2
    decided_in_overtime = high >= 5 and our_score != their_score
    return decided_in_regulation or decided_in_overtime


def parse_statscc_ranked_score_from_activity(
    activity: Optional[discord.Activity],
) -> Optional[StatsCcRankedMatchEndResult]:
    """
    Parse win/loss/tie and round score from stats.cc when details indicate ranked play and ``state`` has a score.

    Works for ``Match Ending: Ranked on …``, ``In round: …``, bare ``Ranked on …``, etc., not only match end.
    """
    if activity is None or activity.name != "stats.cc":
        return None
    details = activity.details or ""
    if not _details_allowed_for_statscc_ranked_score(details):
        return None
    state = activity.state or ""
    score_match = _STATSCC_MATCH_END_SCORE_RE.search(state)
    if not score_match:
        return None
    outcome = score_match.group("outcome").casefold()
    our_score = int(score_match.group("a"))
    their_score = int(score_match.group("b"))
    is_tie = outcome == "tied"
    won = outcome == "winning" and not is_tie
    map_name = infer_map_name(details)
    # "Match Ending:" appears between rounds too (logs: 1-1 tied then Picking Operators), so the score
    # must also be decided (see statscc_ranked_score_is_decided) before we treat it as final.
    details_l = details.casefold()
    has_match_ending = details_l.startswith("match ending:")
    is_match_complete = bool(has_match_ending and statscc_ranked_score_is_decided(our_score, their_score))
    return StatsCcRankedMatchEndResult(
        won=won,
        our_score=our_score,
        their_score=their_score,
        map_name=map_name,
        is_tie=is_tie,
        is_match_complete=is_match_complete,
    )


def parse_statscc_ranked_match_ending(activity: Optional[discord.Activity]) -> Optional[StatsCcRankedMatchEndResult]:
    """Backward-compatible alias for :func:`parse_statscc_ranked_score_from_activity`."""
    return parse_statscc_ranked_score_from_activity(activity)


# stats.cc is a third party and has quietly changed the casing of its rich-presence
# strings before ("In round:" briefly shipped as "In Round:", which the new-match
# guard missed and posted a phantom GIF/market). Every comparison against a stats.cc
# string below folds case instead of hard-coding each spelling. Keep the constants in
# their normal casing for readability; the helpers do the folding.
_STATSCC_MAIN_MENU = ("At the Main Menu", "Idle - at Main Menu")

# Exact stats.cc detail strings that are distinct from native Siege detail strings.
_STATSCC_DETAILS = ("At the Main Menu", "In Queue", "Match Started")

# Prefixes stats.cc uses while a player is inside a match (e.g. "Picking Operators: Ranked on Villa").
_STATSCC_MATCH_PREFIXES = (
    "Picking Operators:",
    "Banning Operators:",
    "Prep Phase:",
    "In round:",
    "Match Ending:",
)

_STATSCC_WARMUP = ("SHOOTING RANGE", "Map Training", "ARCADE", "VERSUS AI")


def casefold_startswith(text: Optional[str], prefixes: tuple[str, ...]) -> bool:
    """Case-insensitive :meth:`str.startswith` accepting several prefixes."""
    if not text:
        return False
    folded = text.casefold()
    return any(folded.startswith(prefix.casefold()) for prefix in prefixes)


def _casefold_in(text: Optional[str], options: tuple[str, ...]) -> bool:
    """Case-insensitive membership test."""
    return text is not None and any(text.casefold() == option.casefold() for option in options)


def _is_statscc_bare_playlist(detail: str, mode: str) -> bool:
    """True for the bare playlist shown between matches: ``Ranked``, ``Ranked Solo/Duo``, ``Ranked Flex``
    or ``Standard``: the mode plus at most one playlist word. A map (``Ranked Solo/Duo on Border``), a
    phase prefix or native Siege's ``RANKED match 1 of 2`` makes it something else.
    """
    pattern = rf"{re.escape(mode)}(?:\s+(?!match\b)[^\s:]+)?"
    return re.fullmatch(pattern, detail.strip(), re.IGNORECASE) is not None


def _is_statscc_mode_detail(detail: Optional[str], mode: str) -> bool:
    """True when a stats.cc detail describes an in-match state for ``mode`` (``Ranked``/``Standard``)."""
    if not detail:
        return False
    if _is_statscc_bare_playlist(detail, mode):
        return True
    # Whole word only: "Picking Operators: Unranked on Coastline" is not a ranked match.
    has_mode_word = re.search(rf"\b{re.escape(mode)}\b", detail, re.IGNORECASE) is not None
    return has_mode_word and casefold_startswith(detail, _STATSCC_MATCH_PREFIXES)


def is_statscc_ranked_detail(detail: Optional[str]) -> bool:
    """Return True if the stats.cc detail indicates a ranked match.

    A match phase on a known map with no playlist (``Match Ending: Kanal``) counts as ranked:
    stats.cc often drops the playlist since 2026-12-13.
    """
    if _is_statscc_mode_detail(detail, "Ranked"):
        return True
    return casefold_startswith(detail, _STATSCC_MATCH_PREFIXES) and unnamed_playlist_map(detail) is not None


def _is_statscc_standard_detail(detail: Optional[str]) -> bool:
    """Return True if the stats.cc detail indicates a non-ranked (Standard or Unranked) match."""
    return _is_statscc_mode_detail(detail, "Standard") or _is_statscc_mode_detail(detail, "Unranked")


def is_statscc_ranked_between_rounds(detail: Optional[str]) -> bool:
    """True for the bare between-rounds detail ``Ranked on <map>``, ``Ranked Flex on <map>``
    or ``Ranked Solo/Duo on <map>``, and the bare map (``Nighthaven Labs``) when stats.cc names
    no playlist. A bare playlist without a map (``Ranked Solo/Duo``) is the match handoff, not a
    round of the current match.
    """
    if casefold_startswith(detail, _STATSCC_MATCH_PREFIXES):
        return False
    if casefold_startswith(detail, ("Ranked",)) and infer_map_name(detail) is not None:
        return True
    return unnamed_playlist_map(detail) is not None


def _is_statscc_ranked_in_progress_detail(detail: Optional[str]) -> bool:
    """True when the player is already inside a ranked match, so a following
    ``Picking Operators: Ranked`` is the next round rather than a new match.

    Bare ``Ranked`` is intentionally excluded: it also shows during match handoff,
    and treating it as in-progress hid the real ``Ranked`` -> ``Picking Operators``
    new-match transition (commit 993b1f1).
    """
    return casefold_startswith(detail, _STATSCC_MATCH_PREFIXES) or is_statscc_ranked_between_rounds(detail)


def is_statscc_ranked_match_start(before: Optional[str], after: Optional[str]) -> bool:
    """True when ``after`` is the first ``Picking Operators`` of a genuinely new ranked match.

    Single source of truth for the ``looking_ranked_match`` aggregation and the
    match-start GIF grace check. A transition from ``In round:``, ``Ranked on
    <map>`` or ``Match Ending:`` is the next round of the match already being
    tracked, never a new match.
    """
    return (
        casefold_startswith(after, ("Picking Operators:",))
        and is_statscc_ranked_detail(after)
        and not _is_statscc_ranked_in_progress_detail(before)
    )


def _is_statscc_detail(detail: Optional[str]) -> bool:
    """Return True if the detail string matches stats.cc patterns (distinct from native Siege patterns)."""
    if detail is None:
        return False
    if _casefold_in(detail, _STATSCC_DETAILS):
        return True
    if casefold_startswith(detail, _STATSCC_MATCH_PREFIXES):
        return True
    return _is_statscc_bare_playlist(detail, "Ranked") or _is_statscc_bare_playlist(detail, "Standard")


def _is_statscc_any_match_detail(detail: Optional[str]) -> bool:
    """True for any in-match stats.cc detail, whatever the playlist.

    Since 2026-12-13 (prod log) stats.cc often drops the playlist: ``Match Ending: Kanal``,
    ``In round: Nighthaven Labs``. The phase prefix still proves the player is in a match.
    """
    return (
        is_statscc_ranked_detail(detail)
        or _is_statscc_standard_detail(detail)
        or casefold_startswith(detail, _STATSCC_MATCH_PREFIXES)
    )


def _is_statscc_warmup(detail: Optional[str]) -> bool:
    """Return True if the stats.cc detail indicates a warmup activity."""
    return casefold_startswith(detail, _STATSCC_WARMUP)


def get_aggregation_statscc_activity(
    dict_users_activities: Mapping[int, Union[ActivityTransition, None]],
) -> SiegeActivityAggregation:
    """
    From the before and after activity detail for stats.cc, get the count of users
    from different transitions to determine if we send a message or not.
    stats.cc detail strings:
        "At the Main Menu"
        "In Queue"
        "Match Started"
        "Ranked"
        "Picking Operators: Ranked on <map>"
        "Banning Operators: Ranked on <map>"
        "Prep Phase: Ranked on <map>"
        "In round: Ranked on <map>"
        "Match Ending: Ranked on <map>"
    """
    count_in_menu = 0
    game_not_started = 0
    user_leaving = 0
    warming_up = 0
    done_warming_up_waiting_in_menu = 0
    done_match_waiting_in_menu = 0
    playing_rank = 0
    playing_standard = 0
    looking_ranked_match = 0
    stale_cutoff = datetime.now(timezone.utc) - timedelta(minutes=VOICE_TRANSITION_MAX_AGE_MINUTES)

    for user_id, activity_before_after in dict_users_activities.items():
        if activity_before_after is None:
            continue
        bef = activity_before_after.before
        aft = activity_before_after.after
        # Same staleness rule as native: never replay an old completion.
        if activity_before_after.updated_at is not None and activity_before_after.updated_at < stale_cutoff:
            bef = aft
        if bef is None and aft is None:
            game_not_started += 1
        if _casefold_in(aft, ("At the Main Menu",)):
            count_in_menu += 1
        if bef is not None and aft is None:
            user_leaving += 1
        # Discord can switch between stats.cc and native details at the menu boundary.
        # Mixed transitions route here. The overlay can also show the bare map before the menu.
        if _casefold_in(aft, (*_STATSCC_MAIN_MENU, "in MENU")) and (
            _is_statscc_any_match_detail(bef)
            or is_statscc_ranked_between_rounds(bef)
            or casefold_startswith(bef, _NATIVE_LFG_MATCH_PREFIXES)
        ):
            done_match_waiting_in_menu += 1

        # Warming up done
        if _is_statscc_warmup(bef) and _casefold_in(aft, _STATSCC_MAIN_MENU):
            done_warming_up_waiting_in_menu += 1

        # Currently in a ranked match; any other match (including an unnamed playlist) counts as standard
        if is_statscc_ranked_detail(aft) or is_statscc_ranked_between_rounds(aft):
            playing_rank += 1
        elif _is_statscc_any_match_detail(aft):
            playing_standard += 1
        # Detect ranked match START: a transition INTO "Picking Operators: Ranked ..."
        # from a state that is not already inside a ranked match. Between rounds the
        # player passes through "In round: ...", "Ranked on <map>", etc.; only a genuine
        # new match comes from queue / menu / warmup / a bare "Ranked" handoff.
        if is_statscc_ranked_match_start(bef, aft):
            looking_ranked_match += 1
        # NOTE: We don't count "In Queue" as looking_ranked_match for stats.cc
        # because stats.cc doesn't specify which mode (ranked/standard/deathmatch/etc.)

    return SiegeActivityAggregation(
        count_in_menu,
        game_not_started,
        user_leaving,
        warming_up,
        done_warming_up_waiting_in_menu,
        done_match_waiting_in_menu,
        playing_rank,
        playing_standard,
        looking_ranked_match,
    )


def get_aggregation_all_activities(
    dict_users_activities: Mapping[int, Union[ActivityTransition, None]],
) -> SiegeActivityAggregation:
    """
    Combined aggregation that handles both native Siege and stats.cc detail strings.
    For each user, determines if the details are stats.cc format or Siege format
    and applies the appropriate logic, accumulating into a single SiegeActivityAggregation.
    """
    siege_users: dict[int, Union[ActivityTransition, None]] = {}
    statscc_users: dict[int, Union[ActivityTransition, None]] = {}

    for user_id, activity_before_after in dict_users_activities.items():
        if activity_before_after is None:
            siege_users[user_id] = None
            continue
        # Check if either detail string is a stats.cc pattern
        if (
            _is_statscc_detail(activity_before_after.before)
            or _is_statscc_detail(activity_before_after.after)
            # Map-only and ranked-map presence otherwise falls through to native parsing,
            # which misses the return to menu after stats.cc drops its phase prefix.
            or is_statscc_ranked_between_rounds(activity_before_after.before)
            or is_statscc_ranked_between_rounds(activity_before_after.after)
        ):
            statscc_users[user_id] = activity_before_after
        else:
            siege_users[user_id] = activity_before_after

    siege_agg = get_aggregation_siege_activity(siege_users)
    statscc_agg = get_aggregation_statscc_activity(statscc_users)

    return SiegeActivityAggregation(
        siege_agg.count_in_menu + statscc_agg.count_in_menu,
        siege_agg.game_not_started + statscc_agg.game_not_started,
        siege_agg.user_leaving + statscc_agg.user_leaving,
        siege_agg.warming_up + statscc_agg.warming_up,
        siege_agg.done_warming_up_waiting_in_menu + statscc_agg.done_warming_up_waiting_in_menu,
        siege_agg.done_match_waiting_in_menu + statscc_agg.done_match_waiting_in_menu,
        siege_agg.playing_rank + statscc_agg.playing_rank,
        siege_agg.playing_standard + statscc_agg.playing_standard,
        siege_agg.looking_ranked_match + statscc_agg.looking_ranked_match,
    )


def merge_pending_activity_transitions(
    dict_users_activities: Mapping[int, Union[ActivityTransition, None]],
    pending_events: Optional[List[ActivityTransition]],
) -> dict[int, Union[ActivityTransition, None]]:
    """Add overwritten-but-unprocessed transitions for aggregation only.

    Synthetic negative keys keep them apart from the live per-member state so
    participant/roster lookups never see them.
    """
    merged: dict[int, Union[ActivityTransition, None]] = dict(dict_users_activities)
    if not pending_events:
        return merged
    for index, event in enumerate(pending_events):
        merged[-(index + 1)] = event
    return merged


def get_list_users_with_rank(bot: MyBot, members: List[discord.Member], guild_id: int) -> str:
    """
    Return a list of users with their rank in a voice channel
    """
    list_users = ""
    for member in members:
        rank = get_user_rank_emoji(bot.guild_emoji.get(guild_id, {}), member)
        list_users += f"{rank} {member.mention}, "
    list_users = list_users[:-2]
    return list_users


def get_lfg_user_mentions(bot: MyBot, members: List[discord.Member], guild_id: int) -> str:
    """Return comma-separated mentions with rank emojis for non-bot members in a voice channel."""
    human_members = [member for member in members if not member.bot]
    return get_list_users_with_rank(bot, human_members, guild_id)


def get_adjacent_rank_names(rank: str) -> list[str]:
    """
    Return rank role names that can queue with the given rank.
    Unranked players only ping Unranked.
    """
    rank = resolve_rank_role_name(rank)
    if rank == NO_RANK_ROLE:
        return [NO_RANK_ROLE]
    return QUEUE_COMPATIBLE_RANKS.get(rank, [NO_RANK_ROLE])


def get_lfg_compatible_rank_roles(guild: discord.Guild, members: List[discord.Member]) -> List[discord.Role]:
    """
    Return guild rank roles that can queue with every ranked member in the voice channel.
    """
    member_ranks = [get_user_rank_siege(member) for member in members if not member.bot]
    if not member_ranks:
        return []

    compatible_rank_sets = [set(get_adjacent_rank_names(rank)) for rank in member_ranks]
    compatible_ranks = set.intersection(*compatible_rank_sets)
    ordered_ranks = [rank for rank in QUEUE_RANK_ORDER if rank in compatible_ranks]
    if NO_RANK_ROLE in compatible_ranks:
        ordered_ranks.append(NO_RANK_ROLE)
    roles = [next((role for role in guild.roles if role.name == rank_name), None) for rank_name in ordered_ranks]
    return [role for role in roles if role is not None]


def get_lfg_rank_role_mentions(guild: discord.Guild, members: List[discord.Member]) -> str:
    """
    Return role mentions that can queue with every ranked member in the voice channel.
    """
    return ", ".join(role.mention for role in get_lfg_compatible_rank_roles(guild, members))


def format_lfg_message(
    users_text: str,
    rank_mentions: str,
    needed: int,
    voice_channel_mention: str,
    current_count: int,
) -> str:
    """Build a compact, block-style LFG message.

    Readers scan an LFG post for three things: how many are missing, who is
    already sitting in voice, and which ranks get pinged. The old single
    sentence ("@A, @B are in the voice channel: ... and need N more people")
    buried those facts and read like prose. This layout puts the headline first
    and gives each fact its own labelled line, with players above the ping so
    the human names lead and the role mentions land as the call to action.
    """
    target = current_count + needed
    pinging = rank_mentions if rank_mentions else "_none compatible_"
    lines = [
        f"🎮 **Looking for {needed} more** · {current_count}/{target} in voice",
        f"> 🔊 **Voice:** {voice_channel_mention}",
        f"> 👥 **Players:** {users_text}",
        f"> 📣 **Pinging:** {pinging}",
    ]
    return "\n".join(lines)


def get_lfg_allowed_mentions(rank_roles: List[discord.Role]) -> discord.AllowedMentions:
    """Allowed mentions for LFG messages; explicit role IDs override the bot's roles=False default."""
    return discord.AllowedMentions(
        everyone=False,
        users=True,
        roles=rank_roles if rank_roles else False,
    )
