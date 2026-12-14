"""
Test for the Tracker
"""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict
from unittest.mock import MagicMock

from deps.functions_r6_tracker import (
    current_season_rank_from_matches,
    get_user_gaming_session_stats,
    parse_json_user_info,
)
from deps.models import UserFullMatchStats, UserInformation


def get_test_data(dataset: int) -> Dict[str, Any]:
    """Pre-loaded real JSON file"""
    if dataset == 1:
        with open("./tests/tests_assets/full_user_stats_fridge.json", "r", encoding="utf8") as file:
            return json.loads(file.read())
    elif dataset == 8:
        with open("./tests/tests_assets/player_profile.json", "r", encoding="utf8") as file:
            return json.loads(file.read())
    return {}


def test_parsing_json_1():
    """Testing loading Fridge stats"""
    data = get_test_data(1)
    user_info: UserInformation = parse_json_user_info(1223, data)
    assert user_info.rank_deaths_count == 11983
    assert user_info.rank_kd_ratio == 1.23
    assert user_info.kd_ratio == 1.24
    assert user_info.quickmatch_kd_ratio == 1.27
    assert user_info.attacked_breacher_count == 976
    assert user_info.attacked_breacher_percentage == 8.71
    assert user_info.total_matches_played == 4439


def test_get_r6tracker_user_info():
    """Test to parse JSON to find the user info from the JSON file."""
    data = get_test_data(8)
    user_info: UserInformation = parse_json_user_info(1223, data)

    # Test user identification information
    assert user_info.user_id == 1223
    assert user_info.r6_tracker_user_uuid == "877a703b-0d29-4779-8fbf-ccd165c2b7f6"

    # Test general match stats from overview segment
    assert user_info.total_matches_played == 5609
    assert user_info.total_matches_won == 2826
    assert user_info.total_matches_lost == 2606
    assert user_info.total_matches_abandoned == 177
    assert user_info.time_played_seconds == 7316390
    assert user_info.total_kills == 20461
    assert user_info.total_deaths == 21605
    assert user_info.total_headshots == 7637
    assert user_info.total_headshots_missed == 8086
    assert user_info.headshot_percentage == 48.57
    assert user_info.total_wall_bang == 1168
    assert user_info.total_damage == 1649043
    assert user_info.total_assists == 3092
    assert user_info.total_team_kills == 127

    # Test performance ratios
    assert user_info.kd_ratio == 0.95
    assert user_info.kill_per_match == 3.65
    assert user_info.kill_per_minute == 0.17
    assert user_info.win_percentage == 50.38

    # Test attacker playstyles
    assert user_info.attacked_breacher_count == 5159
    assert user_info.attacked_fragger_count == 4598
    assert user_info.attacked_intel_count == 4289
    assert user_info.attacked_roam_count == 5159
    assert user_info.attacked_support_count == 5924
    assert user_info.attacked_utility_count == 4485

    # Test defender playstyles
    assert user_info.defender_debuffer_count == 4090
    assert user_info.defender_entry_denier_count == 4495
    assert user_info.defender_intel_count == 4801
    assert user_info.defender_support_count == 4371
    assert user_info.defender_trapper_count == 5577
    assert user_info.defender_utility_denier_count == 3459

    # Test ranked game mode stats
    assert user_info.rank_match_played == 2171
    assert user_info.rank_match_won == 1071
    assert user_info.rank_match_lost == 1094
    assert user_info.rank_match_abandoned == 6
    assert user_info.rank_kills_count == 7860
    assert user_info.rank_deaths_count == 9332
    assert user_info.rank_kd_ratio == 0.84
    assert user_info.rank_kill_per_match == 3.62
    assert user_info.rank_win_percentage == 49.33

    # Test arcade game mode stats
    assert user_info.arcade_match_played == 269
    assert user_info.arcade_match_won == 142
    assert user_info.arcade_match_lost == 88
    assert user_info.arcade_match_abandoned == 39
    assert user_info.arcade_kills_count == 4161
    assert user_info.arcade_deaths_count == 3050
    assert user_info.arcade_kd_ratio == 1.36
    assert user_info.arcade_kill_per_match == 15.47
    assert user_info.arcade_win_percentage == 52.79

    # Test quickmatch game mode stats
    assert user_info.quickmatch_match_played == 2986
    assert user_info.quickmatch_match_won == 1511
    assert user_info.quickmatch_match_lost == 1351
    assert user_info.quickmatch_match_abandoned == 124
    assert user_info.quickmatch_kills_count == 7774
    assert user_info.quickmatch_deaths_count == 8429
    assert user_info.quickmatch_kd_ratio == 0.92
    assert user_info.quickmatch_kill_per_match == 2.6
    assert user_info.quickmatch_win_percentage == 50.6


RANK_NOW = datetime(2026, 11, 3, 5, 0, tzinfo=timezone.utc)


def _ranked_match(minutes_ago: int, rank_points: int, rank_name: str, is_rollback: bool = False) -> Any:
    return SimpleNamespace(
        match_timestamp=RANK_NOW - timedelta(minutes=minutes_ago),
        is_rollback=is_rollback,
        rank_points=rank_points,
        rank_name=rank_name,
    )


def test_current_season_rank_from_matches_uses_newest_recent_match():
    matches = [_ranked_match(90, 3050, "PLATINUM V"), _ranked_match(30, 3120, "EMERALD V")]
    assert current_season_rank_from_matches(matches, RANK_NOW - timedelta(hours=4)) == ("Emerald", 3120)


def test_current_season_rank_from_matches_ignores_old_and_rollback_matches():
    matches = [_ranked_match(60 * 5, 3120, "EMERALD V"), _ranked_match(10, 3500, "DIAMOND V", is_rollback=True)]
    assert current_season_rank_from_matches(matches, RANK_NOW - timedelta(hours=4)) is None


def test_current_season_rank_from_matches_ignores_placement_matches():
    """Placement matches report 0 points and "Unknown"; they must not change the rank role"""
    assert current_season_rank_from_matches([_ranked_match(10, 0, "Unknown")], RANK_NOW - timedelta(hours=4)) is None


def test_current_season_rank_from_matches_skips_newer_solo_duo_match():
    """A Solo/Duo match after a Flex one carries no rank; the Flex rank still applies."""
    matches = [_ranked_match(60, 3120, "EMERALD V"), _ranked_match(10, 0, "Unknown")]
    assert current_season_rank_from_matches(matches, RANK_NOW - timedelta(hours=4)) == ("Emerald", 3120)


def test_session_rank_points_ignore_unrated_solo_duo_matches():
    """Newest-first session: Solo/Duo rows at either end must not report 0 starting or ending points."""
    newest_first = [
        _session_match(10, 0, 0),  # Solo/Duo
        _session_match(40, 3150, 30),  # Flex
        _session_match(80, 3120, 20),  # Flex
        _session_match(120, 0, 0),  # Solo/Duo
    ]
    aggregate = get_user_gaming_session_stats("Player", RANK_NOW - timedelta(hours=4), newest_first)
    assert aggregate is not None
    assert (aggregate.started_rank_points, aggregate.ended_rank_points, aggregate.match_count) == (3100, 3150, 4)


def _session_match(minutes_ago: int, rank_points: int, points_gained: int) -> UserFullMatchStats:
    match = MagicMock(spec=UserFullMatchStats)
    match.match_timestamp = RANK_NOW - timedelta(minutes=minutes_ago)
    match.is_rollback = False
    match.rank_points = rank_points
    match.points_gained = points_gained
    for count in (
        "has_win",
        "kill_count",
        "death_count",
        "assist_count",
        "tk_count",
        "ace_count",
        "kill_3_count",
        "kill_4_count",
        "clutches_win_count",
        "clutches_loss_count",
        "first_death_count",
        "first_kill_count",
    ):
        setattr(match, count, 0)
    return match


def test_current_season_rank_from_matches_with_unlabeled_points_is_unknown():
    assert current_season_rank_from_matches([_ranked_match(10, 3000, "Unknown")], RANK_NOW - timedelta(hours=4)) is None
