"""
Data Access Unit Tests using pytest
"""

from unittest.mock import patch
import asyncio
from datetime import datetime, timezone
import pytest
from deps.cache import remove_cache, set_cache
from deps.data_access import (
    KEY_QUEUE_USER_STATS,
    data_access_add_list_member_stats,
    data_access_get_list_member_stats,
    data_access_get_r6tracker_max_rank,
    data_access_increment_member_stats_attempts,
    data_acess_remove_list_member_stats,
)
from deps.browser_exceptions import BrowserStartupException, CircuitBreakerOpenException
from deps.models import UserQueueForStats
from deps.system_database import DATABASE_NAME, DATABASE_NAME_TEST, database_manager
from tests.mock_model import mock_user1, mock_user2

lock = asyncio.Lock()
DELAY_SECOND = 5  # Delay to avoid rate limiting
# stats.cc replaced tracker.gg; these live requests can hang behind its Cloudflare challenges.
skip_tracker_gg = pytest.mark.skip(reason="tracker.gg is no longer used; stats.cc is the provider")


async def get_r6tracker_max_rank_or_skip(ubisoft_user_name: str) -> tuple[str, int]:
    """Fetch live R6 Tracker rank, or skip when the local browser integration is unavailable."""
    try:
        return await data_access_get_r6tracker_max_rank(ubisoft_user_name, True)
    except (BrowserStartupException, CircuitBreakerOpenException) as e:
        pytest.skip(f"Live R6 Tracker browser integration unavailable: {e}")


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


@pytest.fixture(scope="function", autouse=True)
def setup_function():
    """Setup function"""
    remove_cache(True, KEY_QUEUE_USER_STATS)


@pytest.mark.no_parallel
@pytest.mark.asyncio
@patch("deps.data_access.datetime")
async def test_adding_two_members_stat_within_a_minute(mock_datetime):
    """Test adding two members stats within a minute"""
    async with lock:
        remove_cache(False, KEY_QUEUE_USER_STATS)
        time1 = datetime(2024, 11, 25, 11, 30, 0, tzinfo=timezone.utc)
        mock_datetime.now.return_value = time1
        user1 = UserQueueForStats(mock_user1, "Diamond", time1)
        await data_access_add_list_member_stats(user1)

        time2 = datetime(2024, 11, 25, 11, 31, 0, tzinfo=timezone.utc)
        mock_datetime.now.return_value = time2
        user2 = UserQueueForStats(mock_user2, "Diamond", time2)
        await data_access_add_list_member_stats(user2)

        list_users = await data_access_get_list_member_stats()
        mock_datetime.now.assert_called()
        assert len(list_users) == 2


@pytest.mark.no_parallel
@pytest.mark.asyncio
@patch("deps.data_access.datetime")
async def test_adding_two_members_stat_with_first_one_expired(mock_datetime):
    """Test adding two members stats with the first one expired"""
    async with lock:
        remove_cache(False, KEY_QUEUE_USER_STATS)
        time1 = datetime(2024, 11, 25, 10, 0, 0, tzinfo=timezone.utc)
        mock_datetime.now.return_value = time1
        user1 = UserQueueForStats(mock_user1, "Diamond", time1)
        await data_access_add_list_member_stats(user1)

        time2 = datetime(2024, 11, 25, 16, 31, 0, tzinfo=timezone.utc)
        mock_datetime.now.return_value = time2
        user2 = UserQueueForStats(mock_user2, "Diamond", time2)
        await data_access_add_list_member_stats(user2)

        list_users = await data_access_get_list_member_stats()
        mock_datetime.now.assert_called()
        assert len(list_users) == 1


@pytest.mark.no_parallel
@pytest.mark.asyncio
@patch("deps.data_access.datetime")
async def test_remove_expired_user(mock_datetime):
    """Test removing an expired user"""
    async with lock:
        remove_cache(False, KEY_QUEUE_USER_STATS)
        time1 = datetime(2024, 11, 25, 10, 0, 0, tzinfo=timezone.utc)
        mock_datetime.now.return_value = time1
        user1 = UserQueueForStats(mock_user1, "Diamond", time1)

        time2 = datetime(2024, 11, 25, 10, 1, 0, tzinfo=timezone.utc)
        mock_datetime.now.return_value = time2
        user2 = UserQueueForStats(mock_user2, "Diamond", time2)

        set_cache(True, KEY_QUEUE_USER_STATS, [user1, user2])
        await data_acess_remove_list_member_stats(user1)  # Remove one user (we sent the stats)

        list_users = await data_access_get_list_member_stats()
        assert len(list_users) == 1


@pytest.mark.no_parallel
@pytest.mark.asyncio
@patch("deps.data_access.print_warning_log")
@patch("deps.data_access.datetime")
async def test_adding_member_stat_logs_warning_for_evicted_stale_entry(mock_datetime, mock_warning):
    """A stale entry (>6 hours) evicted on add is logged loudly since its stats were never posted"""
    async with lock:
        remove_cache(False, KEY_QUEUE_USER_STATS)
        time1 = datetime(2024, 11, 25, 10, 0, 0, tzinfo=timezone.utc)
        mock_datetime.now.return_value = time1
        user1 = UserQueueForStats(mock_user1, "Diamond", time1)
        await data_access_add_list_member_stats(user1)

        time2 = datetime(2024, 11, 25, 16, 31, 0, tzinfo=timezone.utc)
        mock_datetime.now.return_value = time2
        user2 = UserQueueForStats(mock_user2, "Diamond", time2)
        await data_access_add_list_member_stats(user2)

        list_users = await data_access_get_list_member_stats()
        assert len(list_users) == 1
        mock_warning.assert_called_once()
        assert mock_user1.display_name in mock_warning.call_args[0][0]


@pytest.mark.no_parallel
@pytest.mark.asyncio
async def test_increment_attempts_only_touches_attempted_users():
    """Only the users that were attempted this cycle get their failure counter incremented"""
    async with lock:
        remove_cache(False, KEY_QUEUE_USER_STATS)
        time1 = datetime.now(timezone.utc)
        user1 = UserQueueForStats(mock_user1, 100, time1)
        user2 = UserQueueForStats(mock_user2, 100, time1)
        set_cache(True, KEY_QUEUE_USER_STATS, [user1, user2])

        await data_access_increment_member_stats_attempts([user1], 5)

        list_users = await data_access_get_list_member_stats()
        assert len(list_users) == 2
        attempts_by_id = {user.user_info.id: user.attempts for user in list_users}
        assert attempts_by_id[mock_user1.id] == 1
        assert attempts_by_id[mock_user2.id] == 0


@pytest.mark.no_parallel
@pytest.mark.asyncio
async def test_increment_attempts_drops_user_after_max_attempts():
    """A user failing max_attempts cycles is removed from the queue"""
    async with lock:
        remove_cache(False, KEY_QUEUE_USER_STATS)
        time1 = datetime.now(timezone.utc)
        user1 = UserQueueForStats(mock_user1, 100, time1)
        user2 = UserQueueForStats(mock_user2, 100, time1)
        set_cache(True, KEY_QUEUE_USER_STATS, [user1, user2])

        await data_access_increment_member_stats_attempts([user1], 2)
        list_users = await data_access_get_list_member_stats()
        assert len(list_users) == 2  # First failure: still queued

        await data_access_increment_member_stats_attempts([user1], 2)
        list_users = await data_access_get_list_member_stats()
        assert len(list_users) == 1  # Second failure: dropped
        assert list_users[0].user_info.id == mock_user2.id


@pytest.mark.no_parallel
@pytest.mark.asyncio
async def test_increment_attempts_with_empty_queue_does_nothing():
    """Incrementing attempts on an empty queue is a no-op"""
    async with lock:
        remove_cache(True, KEY_QUEUE_USER_STATS)
        user1 = UserQueueForStats(mock_user1, 100, datetime.now(timezone.utc))
        await data_access_increment_member_stats_attempts([user1], 5)
        list_users = await data_access_get_list_member_stats()
        assert list_users is None or len(list_users) == 0


@skip_tracker_gg
async def test_data_access_get_r6tracker_max_rank_test_diamond() -> None:
    """
    Test the function to get the max rank from R6Tracker
    """

    result = await get_r6tracker_max_rank_or_skip("noSleep_rb6")
    # Add a delay between each individual test of 5 seconds to avoid spamming the TRN API
    await asyncio.sleep(DELAY_SECOND)
    assert result == ("Diamond", 4343)


@skip_tracker_gg
async def test_data_access_get_r6tracker_max_rank_test_platinum() -> None:
    """
    Test the function to get the max rank from R6Tracker
    """

    result = await get_r6tracker_max_rank_or_skip("LebronsCock")
    # Add a delay between each individual test of 5 seconds to avoid spamming the TRN API
    await asyncio.sleep(DELAY_SECOND)
    assert result == ("Platinum", 3211)


@skip_tracker_gg
async def test_data_access_get_r6tracker_max_rank_test_does_not_exist() -> None:
    """
    Test the function to get the max rank from R6Tracker
    """

    result = await get_r6tracker_max_rank_or_skip("DoesNotExist123000Name")
    # Add a delay between each individual test of 5 seconds to avoid spamming the TRN API
    await asyncio.sleep(DELAY_SECOND)
    assert result == ("Copper", 0)


@skip_tracker_gg
async def test_data_access_get_r6tracker_max_rank_test_champion() -> None:
    """
    Test the function to get the max rank from R6Tracker
    """

    result = await get_r6tracker_max_rank_or_skip("Funkyshmug")
    # Add a delay between each individual test of 5 seconds to avoid spamming the TRN API
    await asyncio.sleep(DELAY_SECOND)
    assert result == ("Champion", 4561)


@skip_tracker_gg
async def test_data_access_get_r6tracker_max_rank_test_emerald_period() -> None:
    """
    Test the function to get the max rank from R6Tracker
    """

    result = await get_r6tracker_max_rank_or_skip("Adahdf.")
    # Add a delay between each individual test of 5 seconds to avoid spamming the TRN API
    await asyncio.sleep(DELAY_SECOND)
    assert result == ("Emerald", 3787)


@skip_tracker_gg
async def test_data_access_get_r6tracker_max_rank_test_gold() -> None:
    """
    Test the function to get the max rank from R6Tracker
    """

    result = await get_r6tracker_max_rank_or_skip("J0hn_Th1cc")
    # Add a delay between each individual test of 5 seconds to avoid spamming the TRN API
    await asyncio.sleep(DELAY_SECOND)
    assert result == ("Gold", 0)
