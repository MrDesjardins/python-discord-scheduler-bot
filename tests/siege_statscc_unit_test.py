"""
Unit tests for stats.cc activity detection and aggregation
"""

from typing import Optional, Union
from unittest.mock import MagicMock

import discord

from deps.models import ActivityTransition
from deps.siege import (
    casefold_startswith,
    get_any_siege_activity,
    get_statscc_activity,
    get_aggregation_statscc_activity,
    get_aggregation_all_activities,
    is_statscc_ranked_between_rounds,
    is_statscc_ranked_detail,
    is_statscc_ranked_match_start,
    _is_statscc_detail,
    parse_statscc_ranked_match_ending,
    parse_statscc_ranked_score_from_activity,
    resolve_presence_transition_details,
    statscc_ranked_score_is_decided,
)


# --- casing-proof stats.cc string matching (stats.cc has changed detail casing before) ---


def test_casefold_startswith_is_case_insensitive() -> None:
    assert casefold_startswith("IN ROUND: Ranked on Villa", ("In round:",)) is True
    assert casefold_startswith("in round: ranked on villa", ("In round:",)) is True
    assert casefold_startswith(None, ("In round:",)) is False
    assert casefold_startswith("Prep Phase: Ranked", ("In round:", "Match Ending:")) is False


def test_statscc_predicates_ignore_casing() -> None:
    assert _is_statscc_detail("in queue") is True
    assert _is_statscc_detail("IN ROUND: Ranked on Bank") is True
    assert is_statscc_ranked_detail("MATCH ENDING: RANKED on Oregon") is True
    assert is_statscc_ranked_detail("in round: ranked on villa") is True


def test_statscc_aggregation_new_round_survives_casing_change() -> None:
    """A round transition must not count as a new match even if stats.cc changes casing."""
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("In Round: Ranked on Villa", "Picking Operators: Ranked on Villa"),
    }
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.looking_ranked_match == 0


# --- statscc_ranked_score_is_decided tests (documented 3-3 overtime rule, commit 2bf6c03) ---


def test_score_decided_regulation_wins() -> None:
    assert statscc_ranked_score_is_decided(4, 0) is True
    assert statscc_ranked_score_is_decided(4, 1) is True
    assert statscc_ranked_score_is_decided(4, 2) is True
    assert statscc_ranked_score_is_decided(1, 4) is True


def test_score_not_decided_mid_or_overtime_one_round_lead() -> None:
    assert statscc_ranked_score_is_decided(3, 2) is False
    assert statscc_ranked_score_is_decided(4, 3) is False  # mid-overtime, not first-to-4
    assert statscc_ranked_score_is_decided(4, 4) is False
    assert statscc_ranked_score_is_decided(5, 5) is False


def test_score_decided_overtime_at_five_rounds() -> None:
    assert statscc_ranked_score_is_decided(5, 4) is True
    assert statscc_ranked_score_is_decided(6, 5) is True


# --- get_statscc_activity tests ---


def _make_activity(name: str, details: str = "", state: Optional[str] = None) -> discord.Activity:
    """Create a real discord.Activity so isinstance checks work."""
    kw: dict = {"name": name, "details": details, "type": discord.ActivityType.playing}
    if state is not None:
        kw["state"] = state
    return discord.Activity(**kw)


def test_get_statscc_activity_found() -> None:
    """Test that stats.cc activity is detected"""
    activity = _make_activity("stats.cc", "At the Main Menu")
    member = MagicMock(spec=discord.Member)
    member.activities = [activity]
    result = get_statscc_activity(member)
    assert result is not None
    assert result.name == "stats.cc"


def test_get_statscc_activity_not_found() -> None:
    """Test that non-stats.cc activities are ignored"""
    activity = _make_activity("Rainbow Six Siege", "in MENU")
    member = MagicMock(spec=discord.Member)
    member.activities = [activity]
    result = get_statscc_activity(member)
    assert result is None


def test_get_statscc_activity_no_activities() -> None:
    """Test with no activities"""
    member = MagicMock(spec=discord.Member)
    member.activities = []
    result = get_statscc_activity(member)
    assert result is None


def test_ranked_flex_start_with_name_only_native_presence() -> None:
    member = MagicMock(spec=discord.Member)
    native = _make_activity("Rainbow Six Siege")

    def details_with_statscc(details: str) -> Optional[str]:
        member.activities = [native, _make_activity("stats.cc", details)]
        activity = get_any_siege_activity(member)
        return activity.details if activity else None

    waiting = details_with_statscc("Ranked Flex")
    picking = details_with_statscc("Picking Operators: Ranked Flex on Chalet")
    between_rounds = details_with_statscc("Ranked Flex on Chalet")

    assert get_aggregation_all_activities({1: ActivityTransition(waiting, picking)}).looking_ranked_match == 1
    assert get_aggregation_all_activities({1: ActivityTransition(between_rounds, picking)}).looking_ranked_match == 0


def test_get_any_siege_activity_preserves_native_presence_when_usable_or_alone() -> None:
    member = MagicMock(spec=discord.Member)
    native = _make_activity("Rainbow Six Siege", "RANKED match - Round 1 / 6")
    member.activities = [native, _make_activity("stats.cc", "At the Main Menu")]
    assert get_any_siege_activity(member) is native

    native.details = None
    member.activities = [native]
    assert get_any_siege_activity(member) is native


def test_presence_resolution_prefers_live_statscc_over_frozen_native_menu() -> None:
    """Native stuck on "in MENU" must not hide stats.cc's real operator-pick start."""
    before = MagicMock(spec=discord.Member)
    before.activities = [
        _make_activity("Rainbow Six Siege", "in MENU"),
        _make_activity("stats.cc", "In Queue"),
    ]
    after = MagicMock(spec=discord.Member)
    after.activities = [
        _make_activity("Rainbow Six Siege", "in MENU"),
        _make_activity("stats.cc", "Picking Operators: Ranked Flex on Chalet"),
    ]

    before_detail, after_detail = resolve_presence_transition_details(before, after)
    assert before_detail == "In Queue"
    assert after_detail == "Picking Operators: Ranked Flex on Chalet"


def test_presence_resolution_reports_completion_when_native_returns_to_menu() -> None:
    """stats.cc shows the last in-round frame while native already returned to menu."""
    before = MagicMock(spec=discord.Member)
    before.activities = [
        _make_activity("Rainbow Six Siege", "in MENU"),
        _make_activity("stats.cc", "In round: Ranked Flex on Chalet"),
    ]
    after = MagicMock(spec=discord.Member)
    after.activities = [
        _make_activity("Rainbow Six Siege", "in MENU"),
        _make_activity("stats.cc", "At the Main Menu"),
    ]

    before_detail, after_detail = resolve_presence_transition_details(before, after)
    assert before_detail == "In round: Ranked Flex on Chalet"
    assert after_detail == "in MENU"


def test_presence_resolution_does_not_replay_unchanged_statscc_match() -> None:
    """Both sides sitting in the same in-round frame produce no event."""
    before = MagicMock(spec=discord.Member)
    before.activities = [
        _make_activity("Rainbow Six Siege", "in MENU"),
        _make_activity("stats.cc", "In round: Ranked Flex on Chalet"),
    ]
    after = MagicMock(spec=discord.Member)
    after.activities = [
        _make_activity("Rainbow Six Siege", "in MENU"),
        _make_activity("stats.cc", "In round: Ranked Flex on Chalet"),
    ]

    assert resolve_presence_transition_details(before, after) == (
        "In round: Ranked Flex on Chalet",
        "In round: Ranked Flex on Chalet",
    )


def test_auto_lfg_counts_returns_to_menu_across_presence_sources() -> None:
    transitions = {
        1: ActivityTransition("Match Ending: Ranked Flex on Chalet", "in MENU"),
        2: ActivityTransition("RANKED match - Round 4 / 6", "At the Main Menu"),
        3: ActivityTransition("Match Ending: Ranked Flex on Chalet", "Ranked Flex on Chalet"),
        4: ActivityTransition("Chalet", "At the Main Menu"),
    }
    assert get_aggregation_all_activities(transitions).done_match_waiting_in_menu == 3


def test_ranked_map_presence_routes_to_auto_lfg() -> None:
    for before, after in (
        ("Ranked Flex on Chalet", "in MENU"),
        ("Chalet", "in MENU"),
        ("Chalet", "Idle - at Main Menu"),
    ):
        assert get_aggregation_all_activities({1: ActivityTransition(before, after)}).done_match_waiting_in_menu == 1
    activity = ActivityTransition("Match Ending: Ranked Flex on Chalet", "Ranked Flex on Chalet")
    assert get_aggregation_all_activities({1: activity}).playing_rank == 1


# --- _is_statscc_detail tests ---


def test_is_statscc_detail_main_menu() -> None:
    assert _is_statscc_detail("At the Main Menu") is True


def test_is_statscc_detail_in_queue() -> None:
    assert _is_statscc_detail("In Queue") is True


def test_is_statscc_detail_match_started() -> None:
    assert _is_statscc_detail("Match Started") is True


def test_is_statscc_detail_ranked() -> None:
    assert _is_statscc_detail("Ranked") is True


def test_is_statscc_detail_standard() -> None:
    assert _is_statscc_detail("Standard") is True


def test_is_statscc_detail_picking_operators() -> None:
    assert _is_statscc_detail("Picking Operators: Ranked on Villa") is True


def test_is_statscc_detail_in_round() -> None:
    assert _is_statscc_detail("In round: Ranked on Coastline") is True


def test_is_statscc_detail_match_ending() -> None:
    assert _is_statscc_detail("Match Ending: Ranked on Bank") is True


def test_is_statscc_detail_banning_operators() -> None:
    assert _is_statscc_detail("Banning Operators: Ranked on Clubhouse") is True


def test_is_statscc_detail_prep_phase() -> None:
    assert _is_statscc_detail("Prep Phase: Ranked on Oregon") is True


def test_is_statscc_detail_siege_format() -> None:
    """Native Siege details should NOT match"""
    assert _is_statscc_detail("in MENU") is False
    assert _is_statscc_detail("RANKED match 1 of 2") is False
    assert _is_statscc_detail("Looking for RANKED match") is False
    assert _is_statscc_detail("Playing Map Training") is False


def test_is_statscc_detail_none() -> None:
    assert _is_statscc_detail(None) is False


# --- get_aggregation_statscc_activity tests ---


def test_statscc_aggregation_no_data() -> None:
    dict_users_activities: dict[int, ActivityTransition] = {}
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.count_in_menu == 0
    assert result.game_not_started == 0
    assert result.user_leaving == 0
    assert result.playing_rank == 0
    assert result.looking_ranked_match == 0


def test_statscc_aggregation_none_entry() -> None:
    dict_users_activities: dict[int, Union[ActivityTransition, None]] = {1: None}
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.count_in_menu == 0
    assert result.game_not_started == 0


def test_statscc_aggregation_both_none() -> None:
    dict_users_activities: dict[int, ActivityTransition] = {1: ActivityTransition(None, None)}
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.game_not_started == 1


def test_statscc_aggregation_at_main_menu() -> None:
    dict_users_activities: dict[int, ActivityTransition] = {1: ActivityTransition(None, "At the Main Menu")}
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.count_in_menu == 1
    assert result.game_not_started == 0


def test_statscc_aggregation_in_queue() -> None:
    """Menu to In Queue should NOT count as looking_ranked_match (ambiguous - could be any mode)"""
    dict_users_activities: dict[int, ActivityTransition] = {1: ActivityTransition("At the Main Menu", "In Queue")}
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.looking_ranked_match == 0  # Changed: "In Queue" is ambiguous, don't count it


def test_statscc_aggregation_picking_operators_ranked() -> None:
    """Transition to 'Picking Operators: Ranked' should count as match start AND playing ranked"""
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("In Queue", "Picking Operators: Ranked on Villa")
    }
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.looking_ranked_match == 1  # Match just started!
    assert result.playing_rank == 1  # Now playing ranked


def test_statscc_aggregation_playing_ranked() -> None:
    """Bare 'Ranked' detail without transition info"""
    dict_users_activities: dict[int, ActivityTransition] = {1: ActivityTransition("In Queue", "Ranked")}
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.playing_rank == 1
    assert result.looking_ranked_match == 0  # No clear match start indicator


def test_statscc_aggregation_in_round_ranked() -> None:
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("Picking Operators: Ranked on Villa", "In round: Ranked on Villa")
    }
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.playing_rank == 1


def test_statscc_aggregation_match_ending_ranked() -> None:
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("In round: Ranked on Villa", "Match Ending: Ranked on Villa")
    }
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.playing_rank == 1


def test_statscc_aggregation_ranked_done_back_to_menu() -> None:
    """Ranked match done, back to menu"""
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("Match Ending: Ranked on Villa", "At the Main Menu")
    }
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.done_match_waiting_in_menu == 1
    assert result.count_in_menu == 1


def test_statscc_aggregation_ranked_bare_done_back_to_menu() -> None:
    """Bare 'Ranked' detail done, back to menu"""
    dict_users_activities: dict[int, ActivityTransition] = {1: ActivityTransition("Ranked", "At the Main Menu")}
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.done_match_waiting_in_menu == 1
    assert result.count_in_menu == 1


def test_all_activities_ranked_playlist_done_back_to_menu() -> None:
    """Since the ranked split, the handoff is 'Ranked Solo/Duo' / 'Ranked Flex': back to menu must still trigger LFG."""
    dict_users_activities: dict[int, Union[ActivityTransition, None]] = {
        1: ActivityTransition("Ranked Solo/Duo", "At the Main Menu"),
        2: ActivityTransition("Ranked Flex", "Idle - at Main Menu"),
    }
    result = get_aggregation_all_activities(dict_users_activities)
    assert result.done_match_waiting_in_menu == 2
    assert result.playing_rank == 0


def test_all_activities_unranked_done_back_to_menu() -> None:
    """An Unranked match is not ranked, but finishing one and returning to menu is still ready to play."""
    dict_users_activities: dict[int, Union[ActivityTransition, None]] = {
        1: ActivityTransition("Match Ending: Unranked on Coastline", "At the Main Menu"),
        2: ActivityTransition("At the Main Menu", "In round: Unranked on Coastline"),
    }
    result = get_aggregation_all_activities(dict_users_activities)
    assert result.done_match_waiting_in_menu == 1
    assert result.playing_rank == 0
    assert result.playing_standard == 1


def test_all_activities_match_without_playlist_done_back_to_menu() -> None:
    """Since 2026-12-13 stats.cc drops the playlist ("Match Ending: Coastline"); LFG must still fire (prod log)."""
    dict_users_activities: dict[int, Union[ActivityTransition, None]] = {
        1: ActivityTransition("Match Ending: Coastline", "At the Main Menu"),
        2: ActivityTransition("Prep Phase: Nighthaven Labs", "In round: Nighthaven Labs"),
    }
    result = get_aggregation_all_activities(dict_users_activities)
    assert result.done_match_waiting_in_menu == 1
    # An unnamed playlist on a known map is treated as ranked (Flex and Solo/Duo are ranked)
    assert (result.playing_rank, result.playing_standard) == (1, 0)


def test_native_unranked_match_done_back_to_menu() -> None:
    """The game reports "UNRANKED match - Round 2 / 6" (prod log); finishing one is ready to play."""
    dict_users_activities: dict[int, Union[ActivityTransition, None]] = {
        1: ActivityTransition("UNRANKED match - Round 6 / 6 -Match point", "in MENU"),
        2: ActivityTransition("in MENU", "UNRANKED match - Round 1 / 6"),
    }
    result = get_aggregation_all_activities(dict_users_activities)
    assert result.done_match_waiting_in_menu == 1
    assert (result.playing_rank, result.playing_standard) == (0, 1)


def test_bare_ranked_playlist_is_statscc_ranked() -> None:
    assert _is_statscc_detail("Ranked Solo/Duo") is True
    assert is_statscc_ranked_detail("Ranked Flex") is True
    assert is_statscc_ranked_detail("Ranked Solo/Duo on Border") is False  # between rounds, has its own check
    assert is_statscc_ranked_detail("Unranked") is False


def test_statscc_aggregation_standard_done_back_to_menu() -> None:
    """Standard match done, back to menu"""
    dict_users_activities: dict[int, ActivityTransition] = {1: ActivityTransition("Standard", "At the Main Menu")}
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.done_match_waiting_in_menu == 1
    assert result.count_in_menu == 1


def test_statscc_aggregation_user_leaving() -> None:
    dict_users_activities: dict[int, ActivityTransition] = {1: ActivityTransition("At the Main Menu", None)}
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.user_leaving == 1


def test_statscc_aggregation_playing_standard() -> None:
    dict_users_activities: dict[int, ActivityTransition] = {1: ActivityTransition("In Queue", "Standard")}
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.playing_standard == 1


def test_statscc_aggregation_new_round_not_new_match() -> None:
    """Test that starting a new round (from Match Ending to Picking Operators) is NOT counted as new match"""
    # Bug scenario: Users are losing 2-3, match ends, they start round 6 (picking operators)
    # This should NOT trigger match start GIF
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition(
            "Match Ending: Ranked on Nighthaven Labs", "Picking Operators: Ranked on Nighthaven Labs"
        ),
        2: ActivityTransition(
            "Match Ending: Ranked on Nighthaven Labs", "Picking Operators: Ranked on Nighthaven Labs"
        ),
    }
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.looking_ranked_match == 0  # Should be 0, not 2 (this is a new round, not new match)
    assert result.playing_rank == 2  # Both users are playing ranked


def test_statscc_aggregation_new_round_from_in_round_state() -> None:
    """'In round: Ranked on ...' -> 'Picking Operators' is the next round, not a new match.

    Regression: the guard used the wrong casing ('In Round:') and missed this
    transition, which posted a phantom GIF/market right after a match finished.
    """
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("In round: Ranked on Villa", "Picking Operators: Ranked on Villa"),
        2: ActivityTransition("In round: Ranked on Villa", "Picking Operators: Ranked on Villa"),
    }
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.looking_ranked_match == 0


def test_statscc_aggregation_new_round_from_generic_ranked_state() -> None:
    """Test that transitioning from generic 'Ranked on...' state to Picking Operators is NOT a new match"""
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("Ranked on Nighthaven Labs", "Picking Operators: Ranked on Nighthaven Labs"),
    }
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.looking_ranked_match == 0  # Not a new match, just continuing
    assert result.playing_rank == 1


def test_statscc_aggregation_new_round_from_bare_ranked_state() -> None:
    """A bare Ranked state must allow the next match handoff to be detected."""
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("Ranked", "Picking Operators: Ranked on Nighthaven Labs"),
    }
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.looking_ranked_match == 1


def test_statscc_aggregation_new_round_from_split_ranked_playlists() -> None:
    """Ranked Flex / Ranked Solo/Duo between rounds is the same match, not a new one (prod log, Dec 12)."""
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("Ranked Solo/Duo on Border", "Picking Operators: Ranked Solo/Duo on Border"),
        2: ActivityTransition("Ranked Flex on Oregon", "Picking Operators: Ranked Flex on Oregon"),
    }
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.looking_ranked_match == 0
    assert result.playing_rank == 2


def test_statscc_aggregation_new_match_from_bare_split_ranked_playlist() -> None:
    """A bare playlist without a map is the match handoff, so the next Picking Operators is a new match."""
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("Ranked Solo/Duo", "Picking Operators: Ranked Solo/Duo on Border"),
        2: ActivityTransition("In Queue", "Picking Operators: Ranked Flex on Oregon"),
    }
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.looking_ranked_match == 2


def test_statscc_unranked_is_not_ranked() -> None:
    assert is_statscc_ranked_detail("Picking Operators: Unranked on Coastline") is False
    assert is_statscc_ranked_detail("In round: Unranked on Coastline") is False
    assert is_statscc_ranked_between_rounds("Unranked on Coastline") is False
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("Unranked on Coastline", "Picking Operators: Unranked on Coastline"),
    }
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.looking_ranked_match == 0
    assert result.playing_rank == 0


def test_statscc_ranked_between_rounds() -> None:
    assert is_statscc_ranked_between_rounds("Ranked on Villa") is True
    assert is_statscc_ranked_between_rounds("Ranked Solo/Duo on Border") is True
    assert is_statscc_ranked_between_rounds("ranked flex on Kafe Dostoyevsky") is True
    assert is_statscc_ranked_between_rounds("Ranked Solo/Duo") is False
    assert is_statscc_ranked_between_rounds("Ranked") is False
    assert is_statscc_ranked_between_rounds("Picking Operators: Ranked Flex on Oregon") is False
    assert is_statscc_ranked_between_rounds(None) is False


def test_statscc_aggregation_actual_new_match_from_queue() -> None:
    """Test that transitioning from In Queue to Picking Operators IS a new match"""
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("In Queue", "Picking Operators: Ranked on Nighthaven Labs"),
        2: ActivityTransition("At the Main Menu", "Picking Operators: Ranked on Nighthaven Labs"),
    }
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.looking_ranked_match == 2  # Both started new matches
    assert result.playing_rank == 2


def test_statscc_aggregation_multiple_users() -> None:
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("At the Main Menu", "In Queue"),
        2: ActivityTransition("At the Main Menu", "In Queue"),
        3: ActivityTransition(None, "At the Main Menu"),
    }
    result = get_aggregation_statscc_activity(dict_users_activities)
    assert result.looking_ranked_match == 0  # Changed: "In Queue" is ambiguous
    assert result.count_in_menu == 1


# --- get_aggregation_all_activities tests ---


def test_all_activities_mixed_siege_and_statscc() -> None:
    """Test mixed voice channel with both native Siege and stats.cc users"""
    dict_users_activities: dict[int, Union[ActivityTransition, None]] = {
        1: ActivityTransition("Looking for RANKED match", "RANKED match"),  # Native Siege - match start!
        2: ActivityTransition("In Queue", "Picking Operators: Ranked on Villa"),  # stats.cc - match start!
        3: ActivityTransition(None, "At the Main Menu"),  # stats.cc - just joined
    }
    result = get_aggregation_all_activities(dict_users_activities)
    assert result.looking_ranked_match == 2  # Both native Siege and stats.cc match starts
    assert result.playing_rank == 2  # Both now playing ranked
    assert result.count_in_menu == 1  # 1 from stats.cc


def test_all_activities_only_siege() -> None:
    """All native Siege users - one match start, one already playing"""
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("Looking for RANKED match", "RANKED match"),  # Match start!
        2: ActivityTransition("RANKED match", "RANKED match"),  # Already playing
    }
    result = get_aggregation_all_activities(dict_users_activities)
    assert result.looking_ranked_match == 1  # Only user 1's match started
    assert result.playing_rank == 2  # Both playing ranked


def test_all_activities_only_statscc() -> None:
    """All stats.cc users"""
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("At the Main Menu", "In Queue"),  # Not counted
        2: ActivityTransition("In Queue", "Ranked"),  # Playing rank
    }
    result = get_aggregation_all_activities(dict_users_activities)
    assert result.looking_ranked_match == 0  # Changed: "In Queue" not counted
    assert result.playing_rank == 1


def test_all_activities_none_entries() -> None:
    """None entries handled correctly"""
    dict_users_activities: dict[int, Union[ActivityTransition, None]] = {
        1: None,
        2: ActivityTransition("in MENU", "RANKED match"),
    }
    result = get_aggregation_all_activities(dict_users_activities)
    assert result.playing_rank == 1


def test_all_activities_done_match_mixed() -> None:
    """Done match transitions from both sources"""
    dict_users_activities: dict[int, ActivityTransition] = {
        1: ActivityTransition("RANKED match 1 of 2", "in MENU"),  # Native Siege
        2: ActivityTransition("Match Ending: Ranked on Villa", "At the Main Menu"),  # stats.cc
    }
    result = get_aggregation_all_activities(dict_users_activities)
    assert result.done_match_waiting_in_menu == 2
    assert result.count_in_menu == 2


# --- parse_statscc_ranked_match_ending ---


def test_parse_statscc_ranked_match_ending_winning() -> None:
    act = _make_activity("stats.cc", "Match Ending: Ranked on Oregon", state="Winning: 4 - 1")
    r = parse_statscc_ranked_match_ending(act)
    assert r is not None
    assert r.won is True
    assert r.is_tie is False
    assert r.our_score == 4
    assert r.their_score == 1
    assert r.map_name == "Oregon"
    assert r.is_match_complete is True
    assert parse_statscc_ranked_score_from_activity(act) == r


def test_parse_statscc_ranked_match_ending_losing_en_dash() -> None:
    act = _make_activity("stats.cc", "Match Ending: Ranked on Bank", state="Losing: 1 \u2013 4")
    r = parse_statscc_ranked_match_ending(act)
    assert r is not None
    assert r.won is False
    assert r.is_tie is False
    assert r.our_score == 1
    assert r.their_score == 4
    assert r.map_name == "Bank"
    assert r.is_match_complete is True


def test_parse_statscc_ranked_score_tied_match_ending_low_not_complete() -> None:
    """stats.cc uses Match Ending between rounds; low ties must not trigger final PNG."""
    act = _make_activity("stats.cc", "Match Ending: Ranked on Border", state="Tied: 2 - 2")
    r = parse_statscc_ranked_score_from_activity(act)
    assert r is not None
    assert r.is_tie is True
    assert r.our_score == 2
    assert r.their_score == 2
    assert r.map_name == "Border"
    assert r.is_match_complete is False


def test_parse_statscc_match_ending_tied_1_1_not_complete() -> None:
    act = _make_activity("stats.cc", "Match Ending: Ranked on Fortress", state="Tied: 1 - 1")
    r = parse_statscc_ranked_score_from_activity(act)
    assert r is not None
    assert r.is_tie is True
    assert r.is_match_complete is False


def test_parse_statscc_ranked_score_tied_match_ending_high_not_complete() -> None:
    """A 4-4 tie is overtime, not a final result (ranked never ends tied); it must stay live."""
    act = _make_activity("stats.cc", "Match Ending: Ranked on Border", state="Tied: 4 - 4")
    r = parse_statscc_ranked_score_from_activity(act)
    assert r is not None
    assert r.is_tie is True
    assert r.is_match_complete is False


def test_parse_statscc_ranked_overtime_one_round_lead_not_complete() -> None:
    """Winning 4-3 is mid-overtime (not first-to-4), so it must not be reported as a final win."""
    act = _make_activity("stats.cc", "Match Ending: Ranked on Coastline", state="Winning: 4 - 3")
    r = parse_statscc_ranked_score_from_activity(act)
    assert r is not None
    assert r.won is True
    assert r.our_score == 4
    assert r.their_score == 3
    assert r.is_match_complete is False


def test_parse_statscc_ranked_overtime_win_at_five_complete() -> None:
    """Reaching 5 rounds in overtime (5-4) decides the match."""
    act = _make_activity("stats.cc", "Match Ending: Ranked on Coastline", state="Winning: 5 - 4")
    r = parse_statscc_ranked_score_from_activity(act)
    assert r is not None
    assert r.won is True
    assert r.our_score == 5
    assert r.their_score == 4
    assert r.is_match_complete is True


def test_parse_statscc_ranked_regulation_win_two_round_lead_complete() -> None:
    """A regulation 4-2 win (2-round lead) is decided."""
    act = _make_activity("stats.cc", "Match Ending: Ranked on Kafe", state="Winning: 4 - 2")
    r = parse_statscc_ranked_score_from_activity(act)
    assert r is not None
    assert r.is_match_complete is True


def test_parse_statscc_ranked_overtime_tie_at_five_not_complete() -> None:
    """A 5-5 overtime tie is still live and must not be treated as final."""
    act = _make_activity("stats.cc", "Match Ending: Ranked on Kafe", state="Tied: 5 - 5")
    r = parse_statscc_ranked_score_from_activity(act)
    assert r is not None
    assert r.is_tie is True
    assert r.is_match_complete is False


def test_parse_statscc_ranked_score_tied_ranked_on_details_only() -> None:
    act = _make_activity("stats.cc", "Ranked on Border", state="Tied: 2 - 2")
    r = parse_statscc_ranked_score_from_activity(act)
    assert r is not None
    assert r.is_tie is True
    assert r.our_score == 2
    assert r.their_score == 2
    assert r.map_name == "Border"
    assert r.is_match_complete is False


def test_parse_statscc_ranked_score_winning_in_round_details() -> None:
    act = _make_activity("stats.cc", "Ranked on Nighthaven Labs", state="Winning: 3 - 2")
    r = parse_statscc_ranked_score_from_activity(act)
    assert r is not None
    assert r.won is True
    assert r.is_tie is False
    assert r.our_score == 3
    assert r.their_score == 2
    assert r.map_name == "Nighthaven Labs"
    assert r.is_match_complete is False


def test_parse_statscc_ranked_score_split_ranked_playlists() -> None:
    between_rounds = _make_activity("stats.cc", "Ranked Solo/Duo on Border", state="Winning: 1 - 0")
    r = parse_statscc_ranked_score_from_activity(between_rounds)
    assert r is not None
    assert (r.our_score, r.their_score, r.map_name) == (1, 0, "Border")

    match_end = _make_activity("stats.cc", "Match Ending: Ranked Flex on Kafe Dostoyevsky", state="Winning: 4 - 1")
    r = parse_statscc_ranked_score_from_activity(match_end)
    assert r is not None
    assert r.map_name == "Kafe Dostoyevsky"
    assert r.is_match_complete is True


# Prod log 2026-12-14 04:02-04:18 UTC: stats.cc named no playlist. Only the transition out of
# the queue (None) into "Picking Operators" is a new match; each later round starts from the bare map.
_UNNAMED_PLAYLIST_SESSION = [
    ("Prep Phase: Coastline", "In round: Coastline"),
    ("In round: Coastline", "Match Ending: Coastline"),
    ("Match Ending: Coastline", "Coastline"),
    ("Coastline", "Picking Operators: Coastline"),
    ("Picking Operators: Coastline", "Banning Operators: Coastline"),
    ("Match Ending: Coastline", "At the Main Menu"),
    ("At the Main Menu", "In Queue"),
    ("In Queue", None),
    (None, "Picking Operators: Nighthaven Labs"),
    ("Picking Operators: Nighthaven Labs", "Banning Operators: Nighthaven Labs"),
    ("Match Ending: Nighthaven Labs", "Nighthaven Labs"),
    ("Nighthaven Labs", "Picking Operators: Nighthaven Labs"),
]


def test_unnamed_playlist_session_starts_one_ranked_match() -> None:
    starts = [after for before, after in _UNNAMED_PLAYLIST_SESSION if is_statscc_ranked_match_start(before, after)]
    assert starts == ["Picking Operators: Nighthaven Labs"]


def test_unnamed_playlist_match_is_ranked_but_other_playlists_are_not() -> None:
    assert is_statscc_ranked_detail("Match Ending: Kafe Dostoyevsky") is True
    assert is_statscc_ranked_between_rounds("Nighthaven Labs") is True
    assert is_statscc_ranked_detail("Prep Phase: Quick Match") is False
    assert is_statscc_ranked_between_rounds("Quick Match") is False
    assert is_statscc_ranked_between_rounds("At the Main Menu") is False
    assert is_statscc_ranked_between_rounds("Unranked on Coastline") is False


def test_parse_statscc_ranked_score_unnamed_playlist() -> None:
    match_end = _make_activity("stats.cc", "Match Ending: Lair", state="Losing: 1 - 4")
    r = parse_statscc_ranked_score_from_activity(match_end)
    assert r is not None
    assert (r.won, r.our_score, r.their_score, r.map_name, r.is_match_complete) == (False, 1, 4, "Lair", True)

    between_rounds = _make_activity("stats.cc", "Nighthaven Labs", state="Winning: 3 - 1")
    r = parse_statscc_ranked_score_from_activity(between_rounds)
    assert r is not None
    assert (r.map_name, r.is_match_complete) == ("Nighthaven Labs", False)


def test_parse_statscc_ranked_score_ignores_unranked() -> None:
    act = _make_activity("stats.cc", "Match Ending: Unranked on Coastline", state="Winning: 4 - 1")
    assert parse_statscc_ranked_score_from_activity(act) is None


def test_parse_statscc_ranked_match_ending_wrong_activity_name() -> None:
    act = _make_activity("Rainbow Six Siege", "Match Ending: Ranked on Bank", state="Winning: 1 - 0")
    assert parse_statscc_ranked_match_ending(act) is None


def test_parse_statscc_match_ending_early_score_not_match_complete() -> None:
    """Match Ending with 1-0 is still parsed but must not trigger final PNG (not enough rounds)."""
    act = _make_activity("stats.cc", "Match Ending: Ranked on Oregon", state="Winning: 1 - 0")
    r = parse_statscc_ranked_score_from_activity(act)
    assert r is not None
    assert r.won is True
    assert r.our_score == 1
    assert r.their_score == 0
    assert r.is_match_complete is False


def test_parse_statscc_match_ending_3_0_not_complete_without_tie() -> None:
    act = _make_activity("stats.cc", "Match Ending: Ranked on Oregon", state="Winning: 3 - 0")
    r = parse_statscc_ranked_score_from_activity(act)
    assert r is not None
    assert r.is_match_complete is False


def test_parse_statscc_ranked_match_ending_in_round_ranked_details() -> None:
    act = _make_activity("stats.cc", "In round: Ranked on Villa", state="Winning: 3 - 1")
    r = parse_statscc_ranked_match_ending(act)
    assert r is not None
    assert r.won is True
    assert r.our_score == 3
    assert r.their_score == 1
    assert r.map_name == "Villa"
    assert r.is_match_complete is False


def test_parse_statscc_ranked_match_ending_missing_state() -> None:
    act = _make_activity("stats.cc", "Match Ending: Ranked on Villa", state="")
    assert parse_statscc_ranked_match_ending(act) is None


def test_parse_statscc_ranked_match_ending_none_activity() -> None:
    assert parse_statscc_ranked_match_ending(None) is None
