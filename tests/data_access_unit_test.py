"""Unit tests for data access helpers."""

from unittest.mock import ANY, AsyncMock, patch

from deps.data_access import (
    data_access_get_r6tracker_current_season_rank,
    data_access_record_pending_match_start_gif_candidate,
)


async def test_current_season_rank_uses_persistent_cache() -> None:
    """Current-season rank lookups use the DB-backed cache so deploys can reuse recent results."""
    with (
        patch("deps.data_access.remove_cache") as mock_remove_cache,
        patch("deps.data_access.get_cache", new_callable=AsyncMock, return_value=("Gold", 3123)) as mock_get_cache,
        patch("deps.data_access._download_current_season_rank_sync") as mock_download,
    ):
        result = await data_access_get_r6tracker_current_season_rank(" Player.Name ", force_fetch=False)

    assert result == ("Gold", 3123)
    mock_remove_cache.assert_not_called()
    mock_download.assert_not_called()
    mock_get_cache.assert_awaited_once_with(
        False,
        "R6TrackerCurrentSeasonRank:player.name",
        ANY,
        ttl_in_seconds=7200,
    )


async def test_current_season_rank_force_fetch_clears_persistent_cache() -> None:
    """Explicit current-rank refreshes clear the persistent cache before fetching."""
    with (
        patch("deps.data_access.remove_cache") as mock_remove_cache,
        patch("deps.data_access.get_cache", new_callable=AsyncMock, return_value=("Emerald", 3839)) as mock_get_cache,
    ):
        result = await data_access_get_r6tracker_current_season_rank("Player.Name", force_fetch=True)

    assert result == ("Emerald", 3839)
    mock_remove_cache.assert_called_once_with(False, "R6TrackerCurrentSeasonRank:player.name")
    mock_get_cache.assert_awaited_once_with(
        False,
        "R6TrackerCurrentSeasonRank:player.name",
        ANY,
        ttl_in_seconds=7200,
    )


async def test_record_match_start_candidate_requires_the_same_message() -> None:
    """A late candidate write for an old match must not land on a newer match's record."""
    pending = {"text_channel_id": 555, "message_id": 999, "member_ids": [1]}
    with (
        patch("deps.data_access.get_cache", new_callable=AsyncMock, return_value=pending),
        patch("deps.data_access.set_cache") as mock_set_cache,
    ):
        stored = await data_access_record_pending_match_start_gif_candidate(
            111, 333, 1000, {"our_score": 4, "their_score": 1}
        )

    assert stored is False
    mock_set_cache.assert_not_called()


async def test_record_match_start_candidate_updates_the_pending_record() -> None:
    """A decided frame is saved immediately, before the debounced re-read can miss it."""
    pending = {"text_channel_id": 555, "message_id": 999, "member_ids": [1]}
    candidate = {"our_score": 4, "their_score": 1, "won": True, "is_tie": False, "map_name": "Oregon"}
    with (
        patch("deps.data_access.get_cache", new_callable=AsyncMock, return_value=pending),
        patch("deps.data_access.set_cache") as mock_set_cache,
    ):
        stored = await data_access_record_pending_match_start_gif_candidate(111, 333, 999, candidate)

    assert stored is True
    written = mock_set_cache.call_args.args[2]
    assert written["last_decided_result"] == candidate
    assert written["message_id"] == 999


async def test_record_match_start_candidate_ignores_finalized_record() -> None:
    """A score after the GIF already shows a final result must not reopen it."""
    pending = {
        "text_channel_id": 555,
        "message_id": 999,
        "member_ids": [1],
        "last_result_key": "final:Won:4-1:Oregon",
    }
    with (
        patch("deps.data_access.get_cache", new_callable=AsyncMock, return_value=pending),
        patch("deps.data_access.set_cache") as mock_set_cache,
    ):
        stored = await data_access_record_pending_match_start_gif_candidate(111, 333, 999, {"our_score": 5})

    assert stored is False
    mock_set_cache.assert_not_called()
