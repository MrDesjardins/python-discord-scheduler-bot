"""Test that touch the bet and the database"""

import json
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import call, patch
import pytest

from deps.analytic_functions import compute_users_weights
from deps.data_access_data_class import UserInfo
from deps.analytic_data_access import (
    data_access_fetch_attacker_fragger_count,
    data_access_fetch_time_played_siege,
    data_access_fetch_top_breacher,
    data_access_fetch_top_kill_per_match_rank,
    data_access_fetch_top_ranked_matches_played,
    data_access_fetch_top_team_kill,
    data_access_fetch_top_win_rateranked_matches_played,
    data_access_fetch_tk_count_by_user,
    data_access_fetch_user_full_match_info,
    data_access_fetch_user_full_user_info,
    fetch_all_user_activities,
    fetch_user_info_by_user_id_list,
    get_active_user_info,
    insert_if_nonexistant_full_match_info,
    insert_if_nonexistant_full_user_info,
    insert_user_activity,
    recompute_all_user_full_stats_info_from_matches,
    recompute_user_full_stats_info_from_matches,
    upsert_user_info,
)
from deps.system_database import DATABASE_NAME, DATABASE_NAME_TEST, EVENT_CONNECT, EVENT_DISCONNECT, database_manager
from deps.models import UserFullMatchStats
from deps.functions_r6_tracker import (
    parse_json_from_full_matches,
    parse_json_user_info,
)
from deps import analytic_data_access
from deps import analytic_match_data_access
from deps.operator_stats_data_access import upsert_operator_stats
from deps.stats_cc_playstyle_data_access import upsert_stats_cc_playstyle_rounds

fake_date = datetime(2024, 11, 1, 12, 30, 0, tzinfo=timezone.utc)
stats_cc_date = datetime(2026, 12, 1, 12, 30, 0, tzinfo=timezone.utc)  # After STATS_CC_ONLY_SINCE
CHANNEL1_ID = 100
CHANNEL2_ID = 200
GUILD_ID = 1000


# # Apply patch globally
# patcher = patch("deps.analytic_data_access.print_log", lambda *args, **kwargs: None)
# patcher.start()  # Start the patch before tests run
def get_test_data():
    """Load test data for all test cases."""
    with open("./tests/tests_assets/player_rank_history.json", "r", encoding="utf8") as file:
        data_1 = json.loads(file.read())
    with open("./tests/tests_assets/player3_rank_history.json", "r", encoding="utf8") as file:
        data_3 = json.loads(file.read())
    with open("./tests/tests_assets/player4_rank_history.json", "r", encoding="utf8") as file:
        data_4 = json.loads(file.read())
    with open("./tests/tests_assets/player5_rank_history.json", "r", encoding="utf8") as file:
        data_5 = json.loads(file.read())
    with open("./tests/tests_assets/player6_rank_history.json", "r", encoding="utf8") as file:
        data_6 = json.loads(file.read())
    return data_1, data_3, data_4, data_5, data_6


def get_user_full_info_test_data():
    """Load test data for user full info."""
    with open("./tests/tests_assets/player_profile.json", "r", encoding="utf8") as file:
        data_1 = json.loads(file.read())
    with open("./tests/tests_assets/player_profile2.json", "r", encoding="utf8") as file:
        data_2 = json.loads(file.read())
    return data_1, data_2


@pytest.fixture(autouse=True)
def setup_and_teardown():
    """Setup and Teardown for the test"""
    # Setup
    database_manager.set_database_name(DATABASE_NAME_TEST)
    database_manager.drop_all_tables()
    database_manager.init_database()

    # Yield control to the test functions
    yield

    # Teardown
    database_manager.set_database_name(DATABASE_NAME)


def test_user_not_in_user_info_table():
    """Testing when user does not have an entry in the info table"""
    users = fetch_user_info_by_user_id_list([1, 2, 3])
    assert users == [None, None, None]


def test_user_in_and_not_in_user_info_table():
    """Testing when 1 user in and 2 does not have an entry in the info table"""
    insert_user_activity(1, "user_1", 1, 1, EVENT_CONNECT, datetime(2024, 9, 20, 13, 20, 0, 6318))
    users = fetch_user_info_by_user_id_list([1, 2, 3])
    assert len(users) == 3
    assert users[0].id == 1
    assert users[1] is None
    assert users[2] is None


def test_get_only_user_active():
    """
    Insert many activity, get the active one and retrieve only the one in the between the time
    Return unique user
    Return max account if no active defined
    """
    upsert_user_info(1, "DiscordName1", "ubi_1_max", "ubi_1_active", None, "US/Eastern", 1000)
    upsert_user_info(2, "DiscordName2", "ubi_2_max", "ubi_2_active", None, "US/Eastern", 1500)
    upsert_user_info(3, "DiscordName2", "ubi_3_max", None, None, "US/Eastern", 1200)
    upsert_user_info(4, "DiscordName4", None, None, None, "US/Eastern", 800)
    insert_user_activity(
        1,
        "user_1",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_CONNECT,
        datetime(2024, 9, 20, 13, 20, 0, 0),
    )
    insert_user_activity(
        1,
        "user_1",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_CONNECT,
        datetime(2024, 9, 20, 13, 25, 0, 0),
    )
    insert_user_activity(
        2,
        "user_2",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_CONNECT,
        datetime(2024, 9, 20, 18, 20, 0, 0),
    )
    insert_user_activity(
        3,
        "user_3",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_CONNECT,
        datetime(2024, 9, 21, 6, 0, 0, 0),
    )
    insert_user_activity(
        4,
        "user_4",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_CONNECT,
        datetime(2024, 9, 20, 14, 0, 0, 0),
    )
    users = get_active_user_info(datetime(2024, 9, 20, 0, 0, 0, 0), datetime(2024, 9, 20, 19, 0, 0, 0))
    assert len(users) == 2
    assert users[0].id == 1
    assert users[1].id == 2


@patch.object(analytic_data_access, analytic_data_access.print_log.__name__)
def test_insert_if_nonexistant_user_full_stats_info(mock_log):
    """
    Test the insertion of statistic into the database
    """
    data_1, data_2 = get_user_full_info_test_data()
    mock_log.side_effect = None
    user_info = UserInfo(1, "DiscordName1", "ubi_1_max", "ubi_1_active", None, "US/Eastern", 0)
    user_info2 = UserInfo(2, "DiscordName1", "ubi_1_max", "ubi_1_active", None, "US/Eastern", 0)
    upsert_user_info(
        user_info.id,
        user_info.display_name,
        user_info.ubisoft_username_max,
        user_info.ubisoft_username_active,
        None,
        user_info.time_zone,
        user_info.max_mmr,
    )
    upsert_user_info(
        user_info2.id,
        user_info2.display_name,
        user_info2.ubisoft_username_max,
        user_info.ubisoft_username_active,
        None,
        user_info2.time_zone,
        user_info2.max_mmr,
    )
    user_full_1 = parse_json_user_info(user_info.id, data_1)
    user_full_2 = parse_json_user_info(user_info2.id, data_2)

    insert_if_nonexistant_full_user_info(user_info, user_full_1)
    insert_if_nonexistant_full_user_info(user_info2, user_full_2)


@patch.object(analytic_data_access, analytic_data_access.print_log.__name__)
def test_insert_if_nonexistant_user_full_stats_info_then_fetch_back(mock_log):
    """
    Test the insertion of statistic into the database
    """
    data_1, _ = get_user_full_info_test_data()
    mock_log.side_effect = None
    user_info = UserInfo(1, "DiscordName1", "ubi_1_max", "ubi_1_active", None, "US/Eastern", 0)

    upsert_user_info(
        user_info.id,
        user_info.display_name,
        user_info.ubisoft_username_max,
        user_info.ubisoft_username_active,
        None,
        user_info.time_zone,
        user_info.max_mmr,
    )

    user_full_1 = parse_json_user_info(user_info.id, data_1)

    insert_if_nonexistant_full_user_info(user_info, user_full_1)
    result = data_access_fetch_user_full_user_info(user_info.id)
    assert result is not None
    assert result.user_id == user_full_1.user_id
    assert result.r6_tracker_user_uuid == user_full_1.r6_tracker_user_uuid
    assert result.total_matches_played == user_full_1.total_matches_played
    assert result.total_matches_won == user_full_1.total_matches_won
    assert result.total_matches_lost == user_full_1.total_matches_lost
    assert result.total_matches_abandoned == user_full_1.total_matches_abandoned
    assert result.time_played_seconds == user_full_1.time_played_seconds
    assert result.total_kills == user_full_1.total_kills
    assert result.total_deaths == user_full_1.total_deaths
    assert result.total_attacker_round_wins == user_full_1.total_attacker_round_wins
    assert result.total_defender_round_wins == user_full_1.total_defender_round_wins
    assert result.total_headshots == user_full_1.total_headshots
    assert result.total_headshots_missed == user_full_1.total_headshots_missed
    assert result.headshot_percentage == user_full_1.headshot_percentage
    assert result.total_wall_bang == user_full_1.total_wall_bang
    assert result.total_damage == user_full_1.total_damage
    assert result.total_assists == user_full_1.total_assists
    assert result.total_team_kills == user_full_1.total_team_kills
    assert result.attacked_breacher_count == user_full_1.attacked_breacher_count
    assert result.attacked_breacher_percentage == user_full_1.attacked_breacher_percentage
    assert result.attacked_fragger_count == user_full_1.attacked_fragger_count
    assert result.attacked_fragger_percentage == user_full_1.attacked_fragger_percentage
    assert result.attacked_intel_count == user_full_1.attacked_intel_count
    assert result.attacked_intel_percentage == user_full_1.attacked_intel_percentage
    assert result.attacked_roam_count == user_full_1.attacked_roam_count
    assert result.attacked_roam_percentage == user_full_1.attacked_roam_percentage
    assert result.attacked_support_count == user_full_1.attacked_support_count
    assert result.attacked_support_percentage == user_full_1.attacked_support_percentage
    assert result.attacked_utility_count == user_full_1.attacked_utility_count
    assert result.attacked_utility_percentage == user_full_1.attacked_utility_percentage
    assert result.defender_debuffer_count == user_full_1.defender_debuffer_count
    assert result.defender_debuffer_percentage == user_full_1.defender_debuffer_percentage
    assert result.defender_entry_denier_count == user_full_1.defender_entry_denier_count
    assert result.defender_entry_denier_percentage == user_full_1.defender_entry_denier_percentage
    assert result.defender_intel_count == user_full_1.defender_intel_count
    assert result.defender_intel_percentage == user_full_1.defender_intel_percentage
    assert result.defender_support_count == user_full_1.defender_support_count
    assert result.defender_support_percentage == user_full_1.defender_support_percentage
    assert result.defender_trapper_count == user_full_1.defender_trapper_count
    assert result.defender_trapper_percentage == user_full_1.defender_trapper_percentage
    assert result.defender_utility_denier_count == user_full_1.defender_utility_denier_count
    assert result.defender_utility_denier_percentage == user_full_1.defender_utility_denier_percentage
    assert result.kd_ratio == user_full_1.kd_ratio
    assert result.kill_per_match == user_full_1.kill_per_match
    assert result.kill_per_minute == user_full_1.kill_per_minute
    assert result.win_percentage == user_full_1.win_percentage
    assert result.rank_match_played == user_full_1.rank_match_played
    assert result.rank_match_won == user_full_1.rank_match_won
    assert result.rank_match_lost == user_full_1.rank_match_lost
    assert result.rank_match_abandoned == user_full_1.rank_match_abandoned
    assert result.rank_kills_count == user_full_1.rank_kills_count
    assert result.rank_deaths_count == user_full_1.rank_deaths_count
    assert result.rank_kd_ratio == user_full_1.rank_kd_ratio
    assert result.rank_kill_per_match == user_full_1.rank_kill_per_match
    assert result.rank_win_percentage == user_full_1.rank_win_percentage
    assert result.arcade_match_played == user_full_1.arcade_match_played
    assert result.arcade_match_won == user_full_1.arcade_match_won
    assert result.arcade_match_lost == user_full_1.arcade_match_lost
    assert result.arcade_match_abandoned == user_full_1.arcade_match_abandoned
    assert result.arcade_kills_count == user_full_1.arcade_kills_count
    assert result.arcade_deaths_count == user_full_1.arcade_deaths_count
    assert result.arcade_kd_ratio == user_full_1.arcade_kd_ratio
    assert result.arcade_kill_per_match == user_full_1.arcade_kill_per_match
    assert result.arcade_win_percentage == user_full_1.arcade_win_percentage
    assert result.quickmatch_match_played == user_full_1.quickmatch_match_played
    assert result.quickmatch_match_won == user_full_1.quickmatch_match_won
    assert result.quickmatch_match_lost == user_full_1.quickmatch_match_lost
    assert result.quickmatch_match_abandoned == user_full_1.quickmatch_match_abandoned
    assert result.quickmatch_kills_count == user_full_1.quickmatch_kills_count
    assert result.quickmatch_deaths_count == user_full_1.quickmatch_deaths_count
    assert result.quickmatch_kd_ratio == user_full_1.quickmatch_kd_ratio
    assert result.quickmatch_kill_per_match == user_full_1.quickmatch_kill_per_match
    assert result.quickmatch_win_percentage == user_full_1.quickmatch_win_percentage


@patch.object(analytic_data_access, analytic_data_access.print_log.__name__)
def test_update_keeps_last_non_zero_playstyle_and_round_wins(mock_log):
    """
    tracker.gg sometimes sends 0 for lifetime counters. A refresh must not erase the
    previous non-zero values, while still updating the counters that did come back.
    """
    data_1, _ = get_user_full_info_test_data()
    mock_log.side_effect = None
    user_info = UserInfo(1, "DiscordName1", "ubi_1_max", "ubi_1_active", None, "US/Eastern", 0)
    upsert_user_info(
        user_info.id,
        user_info.display_name,
        user_info.ubisoft_username_max,
        user_info.ubisoft_username_active,
        None,
        user_info.time_zone,
        user_info.max_mmr,
    )

    first = parse_json_user_info(user_info.id, data_1)
    insert_if_nonexistant_full_user_info(user_info, first)
    expected_breacher = first.attacked_breacher_count
    expected_fragger = first.attacked_fragger_count
    expected_time = first.time_played_seconds

    second = parse_json_user_info(user_info.id, data_1)
    second.total_matches_played = 1234
    second.attacked_breacher_count = 0
    second.attacked_breacher_percentage = 0.0
    second.attacked_fragger_count = 0
    second.attacked_fragger_percentage = 0.0
    second.time_played_seconds = 0

    insert_if_nonexistant_full_user_info(user_info, second)

    result = data_access_fetch_user_full_user_info(user_info.id)
    assert result is not None
    assert result.total_matches_played == 1234
    assert result.attacked_breacher_count == expected_breacher
    assert result.attacked_fragger_count == expected_fragger
    assert result.time_played_seconds == expected_time


@patch.object(analytic_data_access, analytic_data_access.print_log.__name__)
def test_update_does_not_copy_counters_to_a_new_active_account(mock_log):
    """A new Ubisoft account must start with its own zero counters."""
    data_1, _ = get_user_full_info_test_data()
    mock_log.side_effect = None
    user_info = UserInfo(1, "DiscordName1", "ubi_1_max", "ubi_1_active", None, "US/Eastern", 0)
    upsert_user_info(
        user_info.id,
        user_info.display_name,
        user_info.ubisoft_username_max,
        user_info.ubisoft_username_active,
        None,
        user_info.time_zone,
        user_info.max_mmr,
    )

    first = parse_json_user_info(user_info.id, data_1)
    insert_if_nonexistant_full_user_info(user_info, first)

    second = parse_json_user_info(user_info.id, data_1)
    second.r6_tracker_user_uuid = "a-different-account"
    second.attacked_breacher_count = 0
    second.attacked_breacher_percentage = 0.0
    second.time_played_seconds = 0
    insert_if_nonexistant_full_user_info(user_info, second)

    result = data_access_fetch_user_full_user_info(user_info.id)
    assert result is not None
    assert result.r6_tracker_user_uuid == "a-different-account"
    assert result.attacked_breacher_count == 0
    assert result.time_played_seconds == 0


def _match_for_recompute(
    match_uuid: str,
    has_win: bool,
    kills: int,
    deaths: int,
    tk: int,
    rounds: int,
    session_type: str = "Ranked",
    is_rollback: bool = False,
    match_timestamp: datetime = stats_cc_date,
):
    return UserFullMatchStats(
        id=None,
        user_id=1,
        match_uuid=match_uuid,
        match_timestamp=match_timestamp,
        match_duration_ms=1_800_000,
        data_center="US East",
        session_type=session_type,
        map_name="Villa",
        is_surrender=False,
        is_forfeit=False,
        is_rollback=is_rollback,
        r6_tracker_user_uuid="uuid-recompute",
        ubisoft_username="ubi",
        operators="Ace",
        round_played_count=rounds,
        round_won_count=rounds if has_win else 0,
        round_lost_count=0 if has_win else rounds,
        round_disconnected_count=0,
        kill_count=kills,
        death_count=deaths,
        assist_count=0,
        head_shot_count=0,
        tk_count=tk,
        ace_count=0,
        first_kill_count=0,
        first_death_count=0,
        clutches_win_count=0,
        clutches_loss_count=0,
        clutches_win_count_1v1=0,
        clutches_win_count_1v2=0,
        clutches_win_count_1v3=0,
        clutches_win_count_1v4=0,
        clutches_win_count_1v5=0,
        clutches_lost_count_1v1=0,
        clutches_lost_count_1v2=0,
        clutches_lost_count_1v3=0,
        clutches_lost_count_1v4=0,
        clutches_lost_count_1v5=0,
        kill_1_count=0,
        kill_2_count=0,
        kill_3_count=0,
        kill_4_count=0,
        kill_5_count=0,
        rank_points=3000,
        rank_name="Gold",
        points_gained=10,
        rank_previous=2990,
        kd_ratio=0,
        head_shot_percentage=0,
        kills_per_round=0,
        deaths_per_round=0,
        assists_per_round=0,
        has_win=has_win,
    )


def test_recompute_user_full_stats_info_from_matches():
    """The profile snapshot is rebuilt from stats.cc-era match + playstyle rows only."""
    user_info = UserInfo(1, "Rebuilt", None, "ubi", "uuid-recompute", "UTC", 0)
    matches = [
        _match_for_recompute("m1", True, 10, 5, 1, 5),
        _match_for_recompute("m2", False, 4, 6, 1, 4),
        _match_for_recompute("tracker-era", True, 30, 0, 5, 5, match_timestamp=fake_date),
    ]
    insert_if_nonexistant_full_match_info(user_info, matches)
    upsert_stats_cc_playstyle_rounds(
        [
            SimpleNamespace(match_uuid="tracker-era", user_id=1, playstyle_rounds={"attacker-breacher": 9}),
            SimpleNamespace(match_uuid="m1", user_id=1, playstyle_rounds={"attacker-breacher": 2}),
            SimpleNamespace(
                match_uuid="m2",
                user_id=1,
                playstyle_rounds={"attacker-breacher": 1, "attacker-entry-fragger": 3},
            ),
        ]
    )

    recompute_user_full_stats_info_from_matches(user_info, "uuid-recompute")

    result = data_access_fetch_user_full_user_info(user_info.id)
    assert result is not None
    assert result.total_matches_played == 2
    assert result.total_matches_won == 1
    assert result.total_matches_lost == 1
    assert result.time_played_seconds == 3600
    assert result.total_kills == 14
    assert result.total_deaths == 11
    assert result.total_team_kills == 2
    assert result.win_percentage == 50.0
    assert result.kill_per_match == 7.0
    assert result.rank_match_played == 2
    assert result.rank_win_percentage == 50.0
    assert result.rank_kill_per_match == 7.0
    assert result.attacked_breacher_count == 3
    assert result.attacked_breacher_percentage == 33.33
    assert result.attacked_fragger_count == 3
    assert result.attacked_fragger_percentage == 33.33
    # Fields stats.cc cannot provide are cleared instead of carrying stale values.
    assert result.total_wall_bang == 0
    assert result.total_damage == 0


def test_recompute_all_replaces_stale_tracker_snapshots():
    """A snapshot whose user has no stats.cc match loses its tracker.gg totals but keeps its account id."""
    data_1, _ = get_user_full_info_test_data()
    user_info = UserInfo(1, "Stale", None, "ubi", None, "UTC", 0)
    upsert_user_info(user_info.id, user_info.display_name, None, "ubi", None, "UTC", 0)
    tracker_snapshot = parse_json_user_info(user_info.id, data_1)
    tracker_snapshot.r6_tracker_user_uuid = "uuid-stale"
    tracker_snapshot.attacked_fragger_count = 1603
    insert_if_nonexistant_full_user_info(user_info, tracker_snapshot)
    assert data_access_fetch_user_full_user_info(user_info.id).total_matches_played > 0

    recompute_all_user_full_stats_info_from_matches()

    result = data_access_fetch_user_full_user_info(user_info.id)
    assert result is not None
    assert result.r6_tracker_user_uuid == "uuid-stale"
    assert result.total_matches_played == 0
    assert result.attacked_fragger_count == 0


@patch.object(analytic_data_access, analytic_data_access.print_log.__name__)
def test_playstyle_leaderboards_use_only_stats_cc_rounds(mock_log):
    """
    tracker.gg lifetime playstyle counters and operator aggregates are ignored, so a
    user with only those is left out instead of outranking the stats.cc rounds.
    """
    mock_log.side_effect = None
    recently = datetime.now(timezone.utc)
    from_date = recently.date() - timedelta(days=30)
    data_1, _ = get_user_full_info_test_data()

    users = []
    for user_id, name in ((1, "Tracked"), (2, "OperatorOnly"), (3, "StatsCC")):
        upsert_user_info(user_id, name, None, None, None, "US/Eastern", 0)
        insert_user_activity(user_id, name, CHANNEL1_ID, GUILD_ID, EVENT_CONNECT, recently)
        users.append(UserInfo(user_id, name, None, None, None, "US/Eastern", 0))

    tracked = parse_json_user_info(1, data_1)
    tracked.r6_tracker_user_uuid = "uuid-tracked"
    tracked.attacked_breacher_count = 500
    tracked.attacked_fragger_count = 1603
    insert_if_nonexistant_full_user_info(users[0], tracked)

    operator_row = {
        "user_id": 2,
        "session_type": "ranked",
        "side": "attacker",
        "gamemode": "pvp_ranked",
        "matches_played": 10,
        "matches_won": 6,
        "matches_lost": 4,
        "win_percentage": 60.0,
        "time_played": 7200,
        "rounds_played": 40,
        "rounds_won": 25,
        "rounds_lost": 15,
        "round_win_pct": 62.5,
        "kills": 20,
        "deaths": 10,
        "kd_ratio": 2.0,
        "kills_per_game": 2.0,
        "kills_per_round": 0.5,
    }
    upsert_operator_stats([{**operator_row, "operator_name": "thermite"}, {**operator_row, "operator_name": "ash"}])

    upsert_stats_cc_playstyle_rounds(
        [
            SimpleNamespace(
                match_uuid="statscc-match",
                user_id=3,
                playstyle_rounds={"attacker-breacher": 7, "attacker-entry-fragger": 3},
            )
        ]
    )

    assert data_access_fetch_top_breacher(from_date, 10) == [("StatsCC", 7)]
    assert data_access_fetch_attacker_fragger_count(from_date, 10) == [("StatsCC", 3)]


@patch.object(analytic_data_access, analytic_data_access.print_log.__name__)
def test_match_leaderboards_aggregate_collected_ranked_matches_not_the_snapshot(mock_log):
    """
    A stale tracker.gg snapshot is ignored; only collected ranked, non-rollback
    matches count.
    """
    mock_log.side_effect = None
    recently = datetime.now(timezone.utc)
    from_date = recently.date() - timedelta(days=30)
    data_1, _ = get_user_full_info_test_data()
    user_info = UserInfo(1, "Collected", None, "ubi", "uuid-recompute", "UTC", 0)
    upsert_user_info(user_info.id, user_info.display_name, None, "ubi", None, "UTC", 0)
    insert_user_activity(user_info.id, user_info.display_name, CHANNEL1_ID, GUILD_ID, EVENT_CONNECT, recently)

    stale_snapshot = parse_json_user_info(user_info.id, data_1)
    stale_snapshot.r6_tracker_user_uuid = "uuid-recompute"
    insert_if_nonexistant_full_user_info(user_info, stale_snapshot)

    wins = [_match_for_recompute(f"win{i}", True, 10, 5, 1, 5) for i in range(5)]
    losses = [_match_for_recompute(f"loss{i}", False, 4, 6, 1, 4) for i in range(5)]
    insert_if_nonexistant_full_match_info(
        user_info,
        wins
        + losses
        + [
            _match_for_recompute("unranked", True, 30, 0, 5, 5, session_type="Standard"),
            _match_for_recompute("rollback", True, 30, 0, 5, 5, is_rollback=True),
            _match_for_recompute("tracker-era", True, 30, 0, 5, 5, match_timestamp=fake_date),
        ],
    )

    # One lucky match is counted but stays out of the ratio leaderboards.
    lucky = UserInfo(2, "Lucky", None, "ubi2", None, "UTC", 0)
    upsert_user_info(lucky.id, lucky.display_name, None, "ubi2", None, "UTC", 0)
    insert_user_activity(lucky.id, lucky.display_name, CHANNEL1_ID, GUILD_ID, EVENT_CONNECT, recently)
    lucky_match = _match_for_recompute("lucky", True, 30, 0, 5, 5)
    lucky_match.user_id = lucky.id
    insert_if_nonexistant_full_match_info(lucky, [lucky_match])

    assert data_access_fetch_top_ranked_matches_played(from_date, 10) == [("Collected", 10), ("Lucky", 1)]
    assert data_access_fetch_top_win_rateranked_matches_played(from_date, 10) == [("Collected", 50.0)]
    assert data_access_fetch_top_kill_per_match_rank(from_date, 10) == [("Collected", 7.0)]
    assert data_access_fetch_top_team_kill(from_date, 10) == [("Collected", 10, 10, 100.0)]
    assert data_access_fetch_time_played_siege(from_date, 10) == [("Collected", 5)]


@patch.object(analytic_data_access, analytic_data_access.print_log.__name__)
def test_stats_cc_playstyle_rounds_are_deduplicated_in_breacher_ranking(mock_log):
    """Repeated stats.cc history fetches must not inflate the leaderboard."""
    mock_log.side_effect = None
    recently = datetime.now(timezone.utc)
    user = UserInfo(1, "StatsCCPlayer", None, None, None, "US/Eastern", 0)
    upsert_user_info(user.id, user.display_name, None, None, None, user.time_zone, user.max_mmr)
    insert_user_activity(user.id, user.display_name, CHANNEL1_ID, GUILD_ID, EVENT_CONNECT, recently)

    match = parse_json_user_info(user.id, get_user_full_info_test_data()[0])
    match.r6_tracker_user_uuid = "uuid-statscc"
    match.attacked_breacher_count = 0
    match.attacked_fragger_count = 0
    insert_if_nonexistant_full_user_info(user, match)

    # Use a minimal stats.cc-like object to exercise the deduplication table.
    match = SimpleNamespace(
        match_uuid="statscc-match",
        user_id=user.id,
        playstyle_rounds={"attacker-breacher": 7},
    )

    upsert_stats_cc_playstyle_rounds([match])
    upsert_stats_cc_playstyle_rounds([match])

    assert data_access_fetch_top_breacher(recently.date() - timedelta(days=30), 10) == [("StatsCCPlayer", 7)]


@patch.object(analytic_data_access, analytic_data_access.print_log.__name__)
def test_insert_if_nonexistant_full_match_info(mock_log):
    """
    Test the insertion of statistic into the database
    """
    data_1, data_3, data_4, data_5, data_6 = get_test_data()
    mock_log.side_effect = None
    user_info = UserInfo(1, "DiscordName1", "ubi_1_max", "ubi_1_active", None, "US/Eastern", 0)
    upsert_user_info(
        user_info.id,
        user_info.display_name,
        user_info.ubisoft_username_max,
        user_info.ubisoft_username_active,
        None,
        user_info.time_zone,
        user_info.max_mmr,
    )
    matches_1 = parse_json_from_full_matches(data_1, user_info)
    matches_3 = parse_json_from_full_matches(data_3, user_info)
    matches_4 = parse_json_from_full_matches(data_4, user_info)
    matches_5 = parse_json_from_full_matches(data_5, user_info)
    matches_6 = parse_json_from_full_matches(data_6, user_info)

    insert_if_nonexistant_full_match_info(user_info, matches_1)
    insert_if_nonexistant_full_match_info(user_info, matches_3)
    insert_if_nonexistant_full_match_info(user_info, matches_4)
    insert_if_nonexistant_full_match_info(user_info, matches_5)
    insert_if_nonexistant_full_match_info(user_info, matches_6)


def test_insert_if_nonexistant_no_match():
    """
    Test if there isn't any match to insert
    """

    user_info = UserInfo(1, "DiscordName1", "ubi_1_max", "ubi_1_active", None, "US/Eastern", 0)
    upsert_user_info(
        user_info.id,
        user_info.display_name,
        user_info.ubisoft_username_max,
        user_info.ubisoft_username_active,
        None,
        user_info.time_zone,
        user_info.max_mmr,
    )

    insert_if_nonexistant_full_match_info(user_info, [])


@patch.object(analytic_match_data_access, analytic_match_data_access.print_log.__name__)
def test_insert_if_nonexistant_with_duplicate(mock_log):
    """
    Test if there isn't any match to insert
    """
    # Get only one data
    data_1 = get_test_data()[0]
    data_1["data"]["matches"] = data_1["data"]["matches"][:1]
    mock_log.side_effect = None

    user_info = UserInfo(1, "DiscordName1", "ubi_1_max", "ubi_1_active", None, "US/Eastern", 0)
    upsert_user_info(
        user_info.id,
        user_info.display_name,
        user_info.ubisoft_username_max,
        user_info.ubisoft_username_active,
        None,
        user_info.time_zone,
        user_info.max_mmr,
    )

    matches_1 = parse_json_from_full_matches(data_1, user_info)
    insert_if_nonexistant_full_match_info(user_info, matches_1)
    # Reset all the calls
    mock_log.reset_mock()
    insert_if_nonexistant_full_match_info(user_info, matches_1)
    mock_log.assert_called_once_with(
        "insert_if_nonexistant_full_match_info: Found 0 new matches to insert out of 1 for DiscordName1"
    )


@patch.object(analytic_match_data_access, analytic_match_data_access.print_log.__name__)
def test_insert_if_nonexistant_with_no_duplicate(mock_log):
    """
    Test if there isn't any match to insert
    """
    # Get only one data
    data_1 = get_test_data()[0]
    all_matches = data_1["data"]["matches"]
    data_1["data"]["matches"] = all_matches[:1]
    mock_log.side_effect = None

    user_info = UserInfo(1, "DiscordName1", "ubi_1_max", "ubi_1_active", None, "US/Eastern", 0)
    upsert_user_info(
        user_info.id,
        user_info.display_name,
        user_info.ubisoft_username_max,
        user_info.ubisoft_username_active,
        None,
        user_info.time_zone,
        user_info.max_mmr,
    )
    mock_log.reset_mock()
    matches_1 = parse_json_from_full_matches(data_1, user_info)
    insert_if_nonexistant_full_match_info(user_info, matches_1)
    # Reset all the calls
    mock_log.reset_mock()
    data_1["data"]["matches"] = all_matches[1:2]
    matches_1 = parse_json_from_full_matches(data_1, user_info)
    insert_if_nonexistant_full_match_info(user_info, matches_1)

    mock_log.assert_has_calls(
        [
            call("insert_if_nonexistant_full_match_info: Found 1 new matches to insert out of 1 for DiscordName1"),
            call(
                "insert_if_nonexistant_full_match_info: Inserted match 1 for DiscordName1. Match id 9681f59e-80db-4b2e-b54b-3631af76b074 and user id 1"
            ),
        ]
    )


@patch.object(analytic_match_data_access, analytic_match_data_access.print_log.__name__)
def test_insert_if_nonexistant_with_no_match(mock_log):
    """
    Test if there isn't any match to insert
    """
    # Get only one data
    data_1 = get_test_data()[0]
    data_1["data"]["matches"] = []
    mock_log.side_effect = None

    user_info = UserInfo(1, "DiscordName1", "ubi_1_max", "ubi_1_active", None, "US/Eastern", 0)
    upsert_user_info(
        user_info.id,
        user_info.display_name,
        user_info.ubisoft_username_max,
        user_info.ubisoft_username_active,
        None,
        user_info.time_zone,
        user_info.max_mmr,
    )

    matches_1 = parse_json_from_full_matches(data_1, user_info)
    insert_if_nonexistant_full_match_info(user_info, matches_1)
    mock_log.assert_called_once_with(
        "insert_if_nonexistant_full_match_info: No user-match pair to insert, leaving the function early"
    )


def test_two_users_same_channels():
    """Insert two users in the same channel and calculate the weight"""
    insert_user_activity(
        10,
        "user_10",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_CONNECT,
        datetime(2024, 9, 20, 13, 20, 0, 6318),
    )
    insert_user_activity(
        11,
        "user_11",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_CONNECT,
        datetime(2024, 9, 20, 13, 20, 0, 6318),
    )
    insert_user_activity(
        10,
        "user_10",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_DISCONNECT,
        datetime(2024, 9, 20, 13, 50, 0, 6318),
    )
    insert_user_activity(
        11,
        "user_11",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_DISCONNECT,
        datetime(2024, 9, 20, 13, 50, 0, 6318),
    )
    activity_data = fetch_all_user_activities()
    user_weights = compute_users_weights(activity_data)
    assert user_weights == {(10, 11, 100): 1800.0}


def test_many_users_same_channel():
    """Insert four users in the same channel and calculate the weight"""
    insert_user_activity(
        2,
        "user_2",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_CONNECT,
        datetime(2024, 9, 20, 13, 20, 0, 6318),
    )
    insert_user_activity(
        3,
        "user_3",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_CONNECT,
        datetime(2024, 9, 20, 13, 21, 0, 6318),
    )
    insert_user_activity(
        2,
        "user_2",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_DISCONNECT,
        datetime(2024, 9, 20, 13, 30, 0, 6318),
    )
    insert_user_activity(
        4,
        "user_4",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_CONNECT,
        datetime(2024, 9, 20, 13, 31, 0, 6318),
    )
    insert_user_activity(
        3,
        "user_3",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_DISCONNECT,
        datetime(2024, 9, 20, 13, 32, 0, 6318),
    )
    insert_user_activity(
        4,
        "user_4",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_DISCONNECT,
        datetime(2024, 9, 20, 13, 33, 0, 6318),
    )
    insert_user_activity(
        1,
        "user_1",
        CHANNEL1_ID,
        GUILD_ID,
        EVENT_DISCONNECT,
        datetime(2024, 9, 20, 13, 38, 0, 6318),
    )
    activity_data = fetch_all_user_activities()
    user_weights = compute_users_weights(activity_data)
    assert user_weights == {(2, 3, 100): 540.0, (3, 4, 100): 60.0}


def test_analytic_insert_and_fetch_full_match_info_for_user() -> None:
    """
    Create a stats and fetch it
    """
    user_info: UserInfo = UserInfo(1, "user1", "user1#1234", "user1", None, "US/Pacific", 0)
    list_matches: list[UserFullMatchStats] = [
        UserFullMatchStats(
            id=None,
            user_id=1,
            match_uuid="match-uuid-1",
            match_timestamp=fake_date,
            match_duration_ms=60000,
            data_center="US East",
            session_type="ranked",
            map_name="villa",
            is_surrender=False,
            is_forfeit=False,
            is_rollback=False,
            r6_tracker_user_uuid="111-222-333-444",
            ubisoft_username="noSleep_rb6",
            operators="ace,bandit",
            round_played_count=3,
            round_won_count=3,
            round_lost_count=0,
            round_disconnected_count=0,
            kill_count=5,
            death_count=1,
            assist_count=2,
            head_shot_count=2,
            tk_count=0,
            ace_count=0,
            first_kill_count=1,
            first_death_count=1,
            clutches_win_count=0,
            clutches_loss_count=0,
            clutches_win_count_1v1=0,
            clutches_win_count_1v2=0,
            clutches_win_count_1v3=0,
            clutches_win_count_1v4=0,
            clutches_win_count_1v5=0,
            clutches_lost_count_1v1=0,
            clutches_lost_count_1v2=0,
            clutches_lost_count_1v3=0,
            clutches_lost_count_1v4=0,
            clutches_lost_count_1v5=0,
            kill_1_count=1,
            kill_2_count=1,
            kill_3_count=1,
            kill_4_count=1,
            kill_5_count=1,
            rank_points=4567,
            rank_name="Diamond 3",
            points_gained=23,
            rank_previous=4544,
            kd_ratio=0.7,
            head_shot_percentage=0.34,
            kills_per_round=1,
            deaths_per_round=2,
            assists_per_round=1,
            has_win=True,
        )
    ]
    insert_if_nonexistant_full_match_info(user_info, list_matches)
    result = data_access_fetch_user_full_match_info(user_info.id)
    assert result is not None
    assert len(result) == 1

    # A match stored before the playstyle table existed (or whose playstyle write
    # failed) is healed on the next fetch: the upsert runs for every fetched match,
    # not only for newly inserted rows.
    result[0].playstyle_rounds = {"attacker-breacher": 2}
    insert_if_nonexistant_full_match_info(user_info, result)
    playstyle_rows = (
        database_manager.get_cursor()
        .execute("SELECT match_uuid, playstyle_key, rounds_played FROM user_match_playstyle_rounds")
        .fetchall()
    )
    assert playstyle_rows == [("match-uuid-1", "attacker-breacher", 2)]


def test_fetch_tk() -> None:
    """Test that we can fetch the tk"""
    # Arrange
    user_info: UserInfo = UserInfo(1, "user1", "user1#1234", "user1", None, "US/Pacific", 0)
    list_matches: list[UserFullMatchStats] = [
        UserFullMatchStats(
            id=None,
            user_id=user_info.id,
            match_uuid="match-uuid-1",
            match_timestamp=fake_date,
            match_duration_ms=60000,
            data_center="US East",
            session_type="ranked",
            map_name="villa",
            is_surrender=False,
            is_forfeit=False,
            is_rollback=False,
            r6_tracker_user_uuid="111-222-333-444",
            ubisoft_username="noSleep_rb6",
            operators="ace,bandit",
            round_played_count=3,
            round_won_count=3,
            round_lost_count=0,
            round_disconnected_count=0,
            kill_count=5,
            death_count=1,
            assist_count=2,
            head_shot_count=2,
            tk_count=1,
            ace_count=0,
            first_kill_count=1,
            first_death_count=1,
            clutches_win_count=0,
            clutches_loss_count=0,
            clutches_win_count_1v1=0,
            clutches_win_count_1v2=0,
            clutches_win_count_1v3=0,
            clutches_win_count_1v4=0,
            clutches_win_count_1v5=0,
            clutches_lost_count_1v1=0,
            clutches_lost_count_1v2=0,
            clutches_lost_count_1v3=0,
            clutches_lost_count_1v4=0,
            clutches_lost_count_1v5=0,
            kill_1_count=1,
            kill_2_count=1,
            kill_3_count=1,
            kill_4_count=1,
            kill_5_count=1,
            rank_points=4567,
            rank_name="Diamond 3",
            points_gained=23,
            rank_previous=4544,
            kd_ratio=0.7,
            head_shot_percentage=0.34,
            kills_per_round=1,
            deaths_per_round=2,
            assists_per_round=1,
            has_win=True,
        )
    ]
    insert_if_nonexistant_full_match_info(user_info, list_matches)
    insert_user_activity(
        user_info.id, user_info.display_name, 1, 1, EVENT_CONNECT, fake_date
    )  # Need to have activity to be part of the fetching operation
    # Act
    result = data_access_fetch_tk_count_by_user(fake_date)
    # Assert
    assert result is not None
    assert len(result) == 1
