"""
Ranking data access functions for analytics.

This module contains all top-N ranking functions that retrieve leaderboard-style
data across various metrics for users in the Discord server. These functions
filter users based on activity from a specified date and return the top N results.

All functions follow the pattern:
- Parameters: from_data (date) - filter users active since this date
              top (int) - number of results to return
- Returns: List of tuples containing user display names and metric values

Match leaderboards aggregate the ranked match rows collected from stats.cc (see
STATS_CC_ONLY_SINCE) and playstyle leaderboards aggregate the stats.cc playstyle
rounds. They never read the ``user_full_stats_info`` snapshot or ``operator_stats``:
both can hold tracker.gg lifetime totals, which mixed with collected counts made the
lists wrong.
"""

from datetime import date
from typing import Any

from deps.analytic_constants import STATS_CC_ONLY_SINCE
from deps.system_database import database_manager

ACTIVE_USER_IDS = "SELECT DISTINCT user_id FROM user_activity WHERE timestamp >= :from_data"
COLLECTED_RANKED_MATCH = (
    f"is_rollback = 0 AND LOWER(session_type) = 'ranked' AND match_timestamp >= '{STATS_CC_ONLY_SINCE}'"
)
# Ratio leaderboards need enough matches, or one lucky collected match tops the list.
MIN_MATCHES_FOR_RATIO = 10


def _fetch_ranked_match_ranking(
    value_columns: str, order_by: str, from_data: date, top: int, min_matches: int = 1
) -> list[Any]:
    """Rank active users on aggregates of their collected ranked matches.

    ``value_columns`` must alias one column as ``value``: users whose ``value`` is not
    positive, or who have fewer than ``min_matches`` matches, are left out. Rows are
    sorted on the ``order_by`` column, highest first.
    """
    query = f"""
    SELECT user_info.display_name, {value_columns}
    FROM user_full_match_info
    JOIN user_info ON user_info.id = user_full_match_info.user_id
    WHERE {COLLECTED_RANKED_MATCH}
        AND user_full_match_info.user_id IN ({ACTIVE_USER_IDS})
    GROUP BY user_full_match_info.user_id
    HAVING value > 0 AND COUNT(*) >= :min_matches
    ORDER BY {order_by} DESC, user_info.display_name ASC
    LIMIT :top_result;
    """
    return (
        database_manager.get_cursor()
        .execute(query, {"from_data": from_data.isoformat(), "top_result": top, "min_matches": min_matches})
        .fetchall()
    )


def _fetch_playstyle_match_ranking(playstyle_key: str, from_data: date, top: int) -> list[tuple[str, int]]:
    """Rank active users on the matches where a stats.cc playstyle was recorded.

    The table has one deduplicated row per match and playstyle, so counting
    distinct matches reports appearances; summing rounds_played would claim a
    round unit the source snapshots cannot reconstruct reliably.
    """
    query = f"""
    SELECT user_info.display_name, COUNT(DISTINCT user_match_playstyle_rounds.match_uuid) AS value
    FROM user_match_playstyle_rounds
    JOIN user_info ON user_info.id = user_match_playstyle_rounds.user_id
    WHERE user_match_playstyle_rounds.playstyle_key = :playstyle_key
        AND user_match_playstyle_rounds.user_id IN ({ACTIVE_USER_IDS})
    GROUP BY user_match_playstyle_rounds.user_id
    HAVING value > 0
    ORDER BY value DESC, user_info.display_name ASC
    LIMIT :top_result;
    """
    result = (
        database_manager.get_cursor()
        .execute(
            query,
            {"from_data": from_data.isoformat(), "top_result": top, "playstyle_key": playstyle_key},
        )
        .fetchall()
    )
    return [(row[0], row[1]) for row in result]


def data_access_fetch_top_ranked_matches_played(from_data: date, top: int) -> list[tuple[str, int]]:
    """Count of collected ranked matches."""
    result = _fetch_ranked_match_ranking("COUNT(*) AS value", "value", from_data, top)
    return [(row[0], row[1]) for row in result]


def data_access_fetch_top_win_rateranked_matches_played(from_data: date, top: int) -> list[tuple[str, float]]:
    """Win percentage over the collected ranked matches."""
    result = _fetch_ranked_match_ranking(
        "ROUND(100.0 * SUM(CASE WHEN has_win THEN 1 ELSE 0 END) / COUNT(*), 2) AS value",
        "value",
        from_data,
        top,
        MIN_MATCHES_FOR_RATIO,
    )
    return [(row[0], row[1]) for row in result]


def data_access_fetch_top_team_kill(from_data: date, top: int) -> list[tuple[str, int, int, float]]:
    """Team kills, matches and team kills per 100 matches over the collected ranked matches."""
    result = _fetch_ranked_match_ranking(
        "SUM(tk_count) AS value, COUNT(*), SUM(tk_count) * 100.0 / COUNT(*) AS pct",
        "pct",
        from_data,
        top,
        MIN_MATCHES_FOR_RATIO,
    )
    return [(row[0], row[1], row[2], row[3]) for row in result]


def data_access_fetch_top_kill_per_match_rank(from_data: date, top: int) -> list[tuple[str, float]]:
    """Average kills per collected ranked match."""
    result = _fetch_ranked_match_ranking(
        "ROUND(1.0 * SUM(kill_count) / COUNT(*), 2) AS value", "value", from_data, top, MIN_MATCHES_FOR_RATIO
    )
    return [(row[0], row[1]) for row in result]


def data_access_fetch_top_breacher(from_data: date, top: int) -> list[tuple[str, int]]:
    """Matches where the attacker-breacher playstyle was recorded."""
    return _fetch_playstyle_match_ranking("attacker-breacher", from_data, top)


def data_access_fetch_attacker_fragger_count(from_data: date, top: int) -> list[tuple[str, int]]:
    """Matches where the attacker-entry-fragger playstyle was recorded."""
    return _fetch_playstyle_match_ranking("attacker-entry-fragger", from_data, top)


def data_access_fetch_time_played_siege(from_data: date, top: int) -> list[tuple[str, int]]:
    """Whole hours spent in collected ranked matches."""
    result = _fetch_ranked_match_ranking("SUM(match_duration_ms) / 3600000 AS value", "value", from_data, top)
    return [(row[0], row[1]) for row in result]


def data_access_fetch_time_played_siege_on_server(from_data: date, top: int) -> list[tuple[str, int]]:
    """
    Get the total hours played on the server
    """
    query = """
    WITH
    user_sessions AS (
        SELECT
        user_id,
        channel_id,
        guild_id,
        timestamp AS connect_time,
        LEAD (timestamp) OVER (
            PARTITION BY
            user_id,
            channel_id,
            guild_id
            ORDER BY
            timestamp
        ) AS disconnect_time,
        event,
        LEAD (event) OVER (
            PARTITION BY
            user_id,
            channel_id,
            guild_id
            ORDER BY
            timestamp
        ) AS next_event
        FROM
        user_activity
        WHERE
        event in ('connect', 'disconnect')
        AND timestamp > :from_data
    )
    SELECT
    user1_info.display_name AS user1_display_name,
    SUM(
        CAST(
        (
            strftime ('%s', MIN(a.disconnect_time, b.disconnect_time)) - strftime ('%s', MAX(a.connect_time, b.connect_time))
        ) AS INTEGER
        )
    )/3600 AS total_overlap_seconds
    FROM
    user_sessions a
    JOIN user_sessions b ON a.guild_id = b.guild_id
    AND a.user_id < b.user_id -- Avoid duplicate comparisons
    AND a.connect_time < b.disconnect_time
    AND b.connect_time < a.disconnect_time
    AND a.event = 'connect'
    AND a.next_event = 'disconnect'
    AND b.event = 'connect'
    AND b.next_event = 'disconnect'
    LEFT JOIN user_info AS user1_info ON user1_info.id = a.user_id
    WHERE
    a.connect_time IS NOT NULL -- Ensure proper session pairing
    GROUP BY
    a.user_id
    ORDER BY
    total_overlap_seconds DESC
    LIMIT :top_result;
    """
    result = (
        database_manager.get_cursor().execute(
            query,
            {"from_data": from_data.isoformat(), "top_result": top},
        )
    ).fetchall()
    return [(row[0], row[1]) for row in result]


def data_access_fetch_time_duo_partners(from_data: date, top: int) -> list[tuple[str, str, int]]:
    """
    Get the total hours played with someone else
    """
    query = """
    WITH
    user_sessions AS (
        SELECT
        user_id,
        channel_id,
        guild_id,
        timestamp AS connect_time,
        LEAD (timestamp) OVER (
            PARTITION BY
            user_id,
            channel_id,
            guild_id
            ORDER BY
            timestamp
        ) AS disconnect_time,
        event,
        LEAD (event) OVER (
            PARTITION BY
            user_id,
            channel_id,
            guild_id
            ORDER BY
            timestamp
        ) AS next_event
        FROM
        user_activity
        WHERE
        event in ('connect', 'disconnect')
        AND timestamp > :from_data
    )
    SELECT
    user1_info.display_name AS user1_display_name,
    user2_info.display_name AS user2_display_name,
    SUM(
        CAST(
        (
            strftime ('%s', MIN(a.disconnect_time, b.disconnect_time)) - strftime ('%s', MAX(a.connect_time, b.connect_time))
        ) AS INTEGER
        )
    ) / 3600 AS total_overlap_seconds
    FROM
    user_sessions a
    JOIN user_sessions b ON a.guild_id = b.guild_id
    AND a.user_id < b.user_id -- Avoid duplicate comparisons
    AND a.connect_time < b.disconnect_time
    AND b.connect_time < a.disconnect_time
    AND a.event = 'connect'
    AND a.next_event = 'disconnect'
    AND b.event = 'connect'
    AND b.next_event = 'disconnect'
    LEFT JOIN user_info AS user1_info ON user1_info.id = a.user_id
    LEFT JOIN user_info AS user2_info ON user2_info.id = b.user_id
    WHERE
    a.connect_time IS NOT NULL -- Ensure proper session pairing
    GROUP BY
    a.user_id,
    b.user_id
    ORDER BY
    total_overlap_seconds DESC
    LIMIT :top_result;
    """
    result = (
        database_manager.get_cursor().execute(
            query,
            {"from_data": from_data.isoformat(), "top_result": top},
        )
    ).fetchall()
    return [(row[0], row[1], row[2]) for row in result]
