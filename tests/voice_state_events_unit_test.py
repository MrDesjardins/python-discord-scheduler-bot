"""
Unit tests for voice state event handling

Tests the critical bug fixes:
- Fix 1: Guild loop bug (single guild processing)
- Fix 2: Bot shutdown handler
- Fix 3: Cache race condition (locking)
- Fix 5: Channel move atomicity
"""

import asyncio
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock, Mock, patch, call
import pytest
import discord
from cogs.events import MyEventsCog, _match_start_fingerprint
from deps.bot_common_actions import (
    _choose_match_start_gif_result,
    send_match_start_gif,
    try_update_match_start_gif_with_result,
)
from deps.data_access import (
    MessageUnavailableError,
    data_access_update_voice_user_list,
    lock_voice_user_list,
)
from deps.models import ActivityTransition
from deps.siege import StatsCcRankedMatchEndResult
from deps.system_database import EVENT_CONNECT, EVENT_DISCONNECT


@pytest.fixture
def mock_bot():
    """Create a mock Discord bot"""
    bot = MagicMock()
    bot.guilds = []
    bot.user = MagicMock()
    bot.user.id = 123456789
    return bot


@pytest.fixture
def mock_guild():
    """Create a mock Discord guild"""
    guild = MagicMock(spec=discord.Guild)
    guild.id = 111111111
    guild.name = "Test Guild"
    return guild


@pytest.fixture
def mock_member(mock_guild):
    """Create a mock Discord member"""
    member = MagicMock(spec=discord.Member)
    member.id = 222222222
    member.display_name = "TestUser"
    member.bot = False
    member.guild = mock_guild
    return member


@pytest.fixture
def mock_voice_channel():
    """Create a mock voice channel"""
    channel = MagicMock(spec=discord.VoiceChannel)
    channel.id = 333333333
    channel.name = "Test Voice"
    channel.members = []
    return channel


@pytest.fixture
def mock_voice_state():
    """Create a mock voice state"""
    state = MagicMock(spec=discord.VoiceState)
    state.channel = None
    return state


class TestGuildLoopBug:
    """Test Fix 1: Guild loop bug - should only process member's guild"""

    @pytest.mark.asyncio
    async def test_user_join_voice_channel_single_guild(self, mock_bot, mock_guild, mock_member, mock_voice_channel):
        """Verify that joining a voice channel only creates ONE database entry"""

        # Setup: Bot has 3 guilds
        other_guild_1 = MagicMock(spec=discord.Guild)
        other_guild_1.id = 999999991
        other_guild_1.name = "Other Guild 1"

        other_guild_2 = MagicMock(spec=discord.Guild)
        other_guild_2.id = 999999992
        other_guild_2.name = "Other Guild 2"

        mock_bot.guilds = [mock_guild, other_guild_1, other_guild_2]

        cog = MyEventsCog(mock_bot)

        # Create voice states
        before = MagicMock(spec=discord.VoiceState)
        before.channel = None

        after = MagicMock(spec=discord.VoiceState)
        after.channel = mock_voice_channel
        # Solo member triggers LFG path, which fetches schedule text channel
        mock_voice_channel.members = [mock_member]

        # Mock data access functions
        with (
            patch("cogs.events.data_access_get_guild_voice_channel_ids") as mock_get_voice_channels,
            patch(
                "cogs.events.data_access_get_guild_active_private_channels", new_callable=AsyncMock
            ) as mock_private_channels,
            patch("cogs.events.data_access_get_guild_schedule_text_channel_id") as mock_get_schedule_channel,
            patch("cogs.events.insert_user_activity") as mock_insert,
            patch("cogs.events.data_access_update_voice_user_list") as mock_update_voice_list,
            patch("cogs.events.get_any_siege_activity") as mock_get_activity,
            patch("cogs.events.send_private_notification_following_user") as mock_send_notification,
            patch("cogs.events.send_notification_voice_channel", new_callable=AsyncMock) as mock_lfg,
        ):

            # Setup mocks
            mock_get_voice_channels.return_value = [mock_voice_channel.id]
            mock_private_channels.return_value = {}
            mock_get_schedule_channel.return_value = 444444444
            mock_get_activity.return_value = None
            mock_send_notification.return_value = None

            # Execute
            await cog.on_voice_state_update(mock_member, before, after)

            # Verify: insert_user_activity should be called ONCE (not 3 times)
            assert mock_insert.call_count == 1

            # Verify: Called with correct guild_id (member's guild, not others)
            call_args = mock_insert.call_args
            assert call_args[0][3] == mock_guild.id  # guild_id parameter

            # Verify: Only queried member's guild settings
            mock_get_voice_channels.assert_called_once_with(mock_guild.id)
            mock_get_schedule_channel.assert_called_once_with(mock_guild.id)
            mock_lfg.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_user_join_voice_channel_logs_without_lfg_or_schedule(
        self, mock_bot, mock_guild, mock_member, mock_voice_channel
    ):
        """Analytics run for any VoiceChannel; schedule is not required when LFG does not fire."""

        mock_bot.guilds = [mock_guild]
        cog = MyEventsCog(mock_bot)

        before = MagicMock(spec=discord.VoiceState)
        before.channel = None
        after = MagicMock(spec=discord.VoiceState)
        after.channel = mock_voice_channel
        mock_voice_channel.members = [mock_member, MagicMock(spec=discord.Member)]  # not alone: no LFG

        with (
            patch("cogs.events.data_access_get_guild_voice_channel_ids", return_value=[]),
            patch("cogs.events.data_access_get_guild_active_private_channels", new_callable=AsyncMock, return_value={}),
            patch("cogs.events.data_access_get_guild_schedule_text_channel_id") as mock_get_schedule_channel,
            patch("cogs.events.insert_user_activity") as mock_insert,
            patch("cogs.events.data_access_update_voice_user_list", new_callable=AsyncMock),
            patch("cogs.events.get_any_siege_activity", return_value=None),
            patch("cogs.events.send_private_notification_following_user", new_callable=AsyncMock),
            patch("cogs.events.send_notification_voice_channel", new_callable=AsyncMock) as mock_lfg,
        ):
            await cog.on_voice_state_update(mock_member, before, after)

            assert mock_insert.call_count == 1
            mock_get_schedule_channel.assert_not_called()
            mock_lfg.assert_not_called()

    @pytest.mark.asyncio
    async def test_bot_user_ignored(self, mock_bot, mock_guild, mock_member, mock_voice_channel):
        """Verify that bot users are ignored"""

        cog = MyEventsCog(mock_bot)

        # Make the member a bot
        mock_member.bot = True

        before = MagicMock(spec=discord.VoiceState)
        before.channel = None

        after = MagicMock(spec=discord.VoiceState)
        after.channel = mock_voice_channel

        with patch("cogs.events.insert_user_activity") as mock_insert:
            await cog.on_voice_state_update(mock_member, before, after)

            # Verify: No database insertion for bots
            mock_insert.assert_not_called()


class TestShutdownHandler:
    """Test Fix 2: Bot shutdown handler"""

    @pytest.mark.asyncio
    async def test_shutdown_cleanup(self, mock_bot, mock_guild, mock_member, mock_voice_channel):
        """Verify that bot shutdown creates DISCONNECT events for all users in voice"""

        # Setup: 2 users in voice channel
        user1 = MagicMock(spec=discord.Member)
        user1.id = 111
        user1.display_name = "User1"
        user1.bot = False

        user2 = MagicMock(spec=discord.Member)
        user2.id = 222
        user2.display_name = "User2"
        user2.bot = False

        bot_user = MagicMock(spec=discord.Member)
        bot_user.id = 333
        bot_user.display_name = "BotUser"
        bot_user.bot = True

        mock_voice_channel.members = [user1, user2, bot_user]
        mock_bot.guilds = [mock_guild]
        mock_guild.voice_channels = [mock_voice_channel]
        mock_guild.stage_channels = []

        cog = MyEventsCog(mock_bot)

        with patch("cogs.events.insert_user_activity") as mock_insert:
            # Execute
            await cog.on_close()

            # Verify: DISCONNECT events for 2 non-bot users (not the bot user)
            assert mock_insert.call_count == 2

            # Verify: Both users got DISCONNECT events
            calls = mock_insert.call_args_list
            user_ids = {call[0][0] for call in calls}
            events = {call[0][4] for call in calls}

            assert user_ids == {user1.id, user2.id}
            assert events == {EVENT_DISCONNECT}


class TestCacheRaceCondition:
    """Test Fix 3: Cache race condition (locking)"""

    @pytest.mark.asyncio
    async def test_concurrent_cache_updates(self):
        """Verify that concurrent voice state changes don't corrupt cache"""

        guild_id = 12345
        channel_id = 67890
        user1_id = 111
        user2_id = 222

        with (
            patch("deps.data_access.get_cache") as mock_get_cache,
            patch("deps.data_access.set_cache") as mock_set_cache,
        ):

            # Setup: Empty cache initially
            mock_get_cache.return_value = {}

            # Simulate concurrent updates
            async def update_user1():
                await data_access_update_voice_user_list(guild_id, channel_id, user1_id, "Playing")

            async def update_user2():
                await data_access_update_voice_user_list(guild_id, channel_id, user2_id, "Menu")

            # Execute concurrently
            await asyncio.gather(update_user1(), update_user2())

            # Verify: set_cache was called at least twice (one per update)
            assert mock_set_cache.call_count >= 2

            # Verify: Lock exists (proves locking is in place)
            assert lock_voice_user_list is not None
            assert isinstance(lock_voice_user_list, asyncio.Lock)


class TestChannelMoveAtomicity:
    """Test Fix 5: Channel move atomicity"""

    @pytest.mark.asyncio
    async def test_user_move_between_channels(self, mock_bot, mock_guild, mock_member):
        """Verify that channel moves create atomic DISCONNECT+CONNECT"""

        cog = MyEventsCog(mock_bot)

        channel1 = MagicMock(spec=discord.VoiceChannel)
        channel1.id = 111111
        channel1.name = "Channel 1"

        channel2 = MagicMock(spec=discord.VoiceChannel)
        channel2.id = 222222
        channel2.name = "Channel 2"

        before = MagicMock(spec=discord.VoiceState)
        before.channel = channel1

        after = MagicMock(spec=discord.VoiceState)
        after.channel = channel2

        with (
            patch("cogs.events.data_access_get_guild_voice_channel_ids") as mock_get_voice_channels,
            patch("cogs.events.data_access_get_guild_active_private_channels", new_callable=AsyncMock, return_value={}),
            patch("cogs.events.data_access_get_guild_schedule_text_channel_id") as mock_get_schedule_channel,
            patch("cogs.events.database_manager") as mock_db_manager,
            patch("cogs.events.data_access_remove_voice_user_list") as mock_remove_voice_list,
            patch("cogs.events.data_access_update_voice_user_list") as mock_update_voice_list,
            patch("cogs.events.get_any_siege_activity") as mock_get_activity,
        ):

            # Setup mocks
            mock_get_voice_channels.return_value = [channel1.id, channel2.id]
            mock_get_schedule_channel.return_value = 444444444
            mock_get_activity.return_value = None

            # Mock transaction context manager
            mock_cursor = MagicMock()
            mock_transaction = MagicMock()
            mock_transaction.__enter__ = MagicMock(return_value=mock_cursor)
            mock_transaction.__exit__ = MagicMock(return_value=None)
            mock_db_manager.data_access_transaction.return_value = mock_transaction

            # Execute
            await cog.on_voice_state_update(mock_member, before, after)

            # Verify: Transaction was used
            mock_db_manager.data_access_transaction.assert_called_once()

            # Verify: Cursor execute was called (for INSERT statements)
            assert mock_cursor.execute.call_count >= 2  # At least DISCONNECT and CONNECT

            # Verify: Cache was updated after transaction
            mock_remove_voice_list.assert_called_once_with(mock_guild.id, channel1.id, mock_member.id)
            mock_update_voice_list.assert_called_once()


@pytest.mark.asyncio
async def test_presence_refresh_keeps_pending_auto_lfg_transition(
    mock_bot, mock_member, mock_voice_state, mock_voice_channel
):
    cog = MyEventsCog(mock_bot)
    mock_voice_state.channel = mock_voice_channel
    mock_member.voice = mock_voice_state
    mock_member.activities = [discord.Activity(name="Rainbow Six Siege", details="in MENU")]
    before = Mock(bot=False, guild=mock_member.guild, display_name=mock_member.display_name)
    before.activities = [discord.Activity(name="stats.cc", details="Match Ending: Ranked Flex on Chalet")]

    with (
        patch("cogs.events.data_access_get_main_text_channel_id", return_value=123),
        patch("cogs.events.data_access_get_channel", return_value=object()),
        patch("cogs.events.data_access_get_guild_voice_channel_ids", return_value=[mock_voice_channel.id]),
        patch("cogs.events.data_access_update_voice_user_list") as update_activity,
        patch.object(cog, "send_automatic_lfg_message_debounced") as schedule_lfg,
        patch.object(cog, "send_match_start_gif_debounced"),
    ):
        await cog.on_presence_update(before, mock_member)
        await cog.on_presence_update(mock_member, mock_member)

    update_activity.assert_awaited_once()
    guild_id, channel_id, member_id, transition = update_activity.await_args.args
    assert (guild_id, channel_id, member_id) == (mock_member.guild.id, mock_voice_channel.id, mock_member.id)
    assert (transition.before, transition.after) == ("Match Ending: Ranked Flex on Chalet", "in MENU")
    schedule_lfg.assert_awaited_once_with(mock_member.guild.id, mock_voice_channel.id)


class TestMatchStartGif:
    """Test match start GIF sending logic"""

    @pytest.mark.asyncio
    async def test_gif_sent_when_conditions_met(self, mock_bot, mock_guild):
        """Verify GIF is sent when 2+ users looking for ranked and 2+ users in channel"""

        cog = MyEventsCog(mock_bot)

        guild_id = mock_guild.id
        channel_id = 333333333

        # Mock: 3 users in channel, 2 just started ranked match (transitioned to RANKED match)
        user_activities = {
            111: ActivityTransition("Looking for RANKED match", "RANKED match"),
            222: ActivityTransition("Looking for RANKED match", "RANKED match"),
            333: ActivityTransition("in MENU", "Playing Map Training"),
        }

        with (
            patch("cogs.events.data_access_get_voice_user_list") as mock_get_users,
            patch("cogs.events.data_access_get_last_match_start_gif_time") as mock_get_last_time,
            patch("cogs.events.data_access_set_last_match_start_gif_time") as mock_set_last_time,
            patch("deps.bot_common_actions.send_match_start_gif") as mock_send_gif,
            patch("cogs.events.print_log") as mock_log,
        ):

            mock_get_users.return_value = user_activities
            mock_get_last_time.return_value = None  # No previous GIF sent

            # Execute
            await cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)

            # Verify: GIF was sent
            mock_send_gif.assert_called_once()
            assert mock_send_gif.call_args.args[:3] == (mock_bot, guild_id, channel_id)
            assert mock_send_gif.call_args.kwargs["match_fingerprint"]
            mock_set_last_time.assert_called_once()

    @pytest.mark.asyncio
    async def test_gif_not_sent_with_only_one_user(self, mock_bot, mock_guild):
        """Verify GIF is NOT sent when only 1 user in channel (even if looking for ranked)"""

        cog = MyEventsCog(mock_bot)

        guild_id = mock_guild.id
        channel_id = 333333333

        # Mock: Only 1 user in channel, looking for ranked
        user_activities = {
            111: ActivityTransition("in MENU", "Looking for RANKED match"),
        }

        with (
            patch("cogs.events.data_access_get_voice_user_list") as mock_get_users,
            patch("deps.bot_common_actions.send_match_start_gif") as mock_send_gif,
        ):

            mock_get_users.return_value = user_activities

            # Execute
            await cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)

            # Verify: GIF was NOT sent (only 1 user)
            mock_send_gif.assert_not_called()

    @pytest.mark.asyncio
    async def test_gif_not_sent_when_nobody_looking_for_ranked(self, mock_bot, mock_guild):
        """Verify GIF is NOT sent when nobody is looking for ranked match"""

        cog = MyEventsCog(mock_bot)

        guild_id = mock_guild.id
        channel_id = 333333333

        # Mock: 2 users in channel, but neither looking for ranked
        user_activities = {
            111: ActivityTransition("in MENU", "Playing Map Training"),
            222: ActivityTransition("in MENU", "Playing SHOOTING RANGE"),
        }

        with (
            patch("cogs.events.data_access_get_voice_user_list") as mock_get_users,
            patch("deps.bot_common_actions.send_match_start_gif") as mock_send_gif,
        ):

            mock_get_users.return_value = user_activities

            # Execute
            await cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)

            # Verify: GIF was NOT sent (nobody looking for ranked)
            mock_send_gif.assert_not_called()

    @pytest.mark.asyncio
    async def test_gif_respects_rate_limit(self, mock_bot, mock_guild):
        """Verify GIF respects 15-minute rate limit"""

        cog = MyEventsCog(mock_bot)

        guild_id = mock_guild.id
        channel_id = 333333333

        # Mock: 2 users starting ranked matches (would normally trigger GIF)
        user_activities = {
            111: ActivityTransition("Looking for RANKED match", "RANKED match"),
            222: ActivityTransition("Looking for RANKED match", "RANKED match"),
        }

        # Mock: GIF was sent 5 minutes ago (within 15-minute window)
        recent_time = datetime.now(timezone.utc) - timedelta(minutes=5)

        with (
            patch("cogs.events.data_access_get_voice_user_list") as mock_get_users,
            patch("cogs.events.data_access_get_last_match_start_gif_time") as mock_get_last_time,
            patch("deps.bot_common_actions.send_match_start_gif") as mock_send_gif,
            patch("cogs.events.print_log") as mock_log,
        ):

            mock_get_users.return_value = user_activities
            mock_get_last_time.return_value = recent_time

            # Execute
            await cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)

            # Verify: GIF was NOT sent (rate limited)
            mock_send_gif.assert_not_called()

    @pytest.mark.asyncio
    async def test_gif_sent_after_rate_limit_expires(self, mock_bot, mock_guild):
        """Verify GIF is sent after 15-minute rate limit expires"""

        cog = MyEventsCog(mock_bot)

        guild_id = mock_guild.id
        channel_id = 333333333

        # Mock: 3 users, 2 starting ranked matches
        user_activities = {
            111: ActivityTransition("Looking for RANKED match", "RANKED match"),
            222: ActivityTransition("Looking for RANKED match", "RANKED match"),
            333: ActivityTransition("in MENU", "Playing Map Training"),
        }

        # Mock: GIF was sent 21 minutes ago (outside the 20-minute fallback window)
        old_time = datetime.now(timezone.utc) - timedelta(minutes=21)

        with (
            patch("cogs.events.data_access_get_voice_user_list") as mock_get_users,
            patch("cogs.events.data_access_get_last_match_start_gif_time") as mock_get_last_time,
            patch("cogs.events.data_access_set_last_match_start_gif_time") as mock_set_last_time,
            patch("deps.bot_common_actions.send_match_start_gif") as mock_send_gif,
        ):

            mock_get_users.return_value = user_activities
            mock_get_last_time.return_value = old_time

            # Execute
            await cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)

            # Verify: GIF was sent (rate limit expired)
            mock_send_gif.assert_called_once()
            assert mock_send_gif.call_args.args[:3] == (mock_bot, guild_id, channel_id)
            assert mock_send_gif.call_args.kwargs["match_fingerprint"]
            mock_set_last_time.assert_called_once()

    @pytest.mark.asyncio
    async def test_stale_pending_match_does_not_suppress_new_match(self, mock_bot, mock_guild):
        """A missed final-result update must not block the next match indefinitely."""

        cog = MyEventsCog(mock_bot)
        guild_id = mock_guild.id
        channel_id = 333333333
        user_activities = {
            111: ActivityTransition("At the Main Menu", "Picking Operators: Ranked on Bank"),
            222: ActivityTransition("At the Main Menu", "Picking Operators: Ranked on Bank"),
        }
        old_time = datetime.now(timezone.utc) - timedelta(minutes=20)

        with (
            patch("cogs.events.data_access_get_voice_user_list", AsyncMock(return_value=user_activities)),
            patch(
                "cogs.events.data_access_get_pending_match_start_gif_message",
                AsyncMock(
                    return_value={
                        "message_id": 999,
                        "last_result_key": "live:LEADING:3-2:Bank",
                    }
                ),
            ),
            patch("cogs.events.data_access_get_last_match_start_gif_time", AsyncMock(return_value=old_time)),
            patch("cogs.events.data_access_set_last_match_start_gif_time", AsyncMock()),
            patch("cogs.events.data_access_clear_pending_match_start_gif_message") as mock_clear_pending,
            patch("deps.bot_common_actions.send_match_start_gif", AsyncMock(return_value=True)) as mock_send_gif,
        ):
            await cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)

        mock_clear_pending.assert_called_once_with(guild_id, channel_id)
        mock_send_gif.assert_awaited_once()
        assert mock_send_gif.await_args.args[:3] == (mock_bot, guild_id, channel_id)
        assert mock_send_gif.await_args.kwargs["match_fingerprint"]

    @pytest.mark.asyncio
    async def test_same_match_fingerprint_suppresses_overtime_duplicate(self, mock_bot, mock_guild):
        """An overtime match must reuse its existing GIF/market after the 20-minute fallback."""

        cog = MyEventsCog(mock_bot)
        guild_id = mock_guild.id
        channel_id = 333333333
        user_activities = {
            111: ActivityTransition("Ranked on Bank", "Picking Operators: Ranked on Bank"),
            222: ActivityTransition("Ranked on Bank", "Picking Operators: Ranked on Bank"),
        }
        fingerprint = _match_start_fingerprint(guild_id, channel_id, user_activities.keys())
        old_time = datetime.now(timezone.utc) - timedelta(minutes=25)

        with (
            patch("cogs.events.data_access_get_voice_user_list", AsyncMock(return_value=user_activities)),
            patch(
                "cogs.events.data_access_get_pending_match_start_gif_message",
                AsyncMock(
                    return_value={
                        "message_id": 999,
                        "last_result_key": "live:LEADING:3-2:Bank",
                        "match_fingerprint": fingerprint,
                        "match_participant_ids": [111, 222],
                        "started_at": old_time.isoformat(),
                    }
                ),
            ),
            patch("cogs.events.data_access_get_last_match_start_gif_time", AsyncMock(return_value=old_time)),
            patch("cogs.events.data_access_clear_pending_match_start_gif_message") as mock_clear_pending,
            patch("deps.bot_common_actions.send_match_start_gif", AsyncMock()) as mock_send_gif,
        ):
            await cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)

        mock_clear_pending.assert_not_called()
        mock_send_gif.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_new_match_after_stale_pending_sends_gif_and_market(self, mock_bot, mock_guild):
        """A new match with the same squad must not be suppressed by a long-finished prior match."""

        cog = MyEventsCog(mock_bot)
        guild_id = mock_guild.id
        channel_id = 333333333
        user_activities = {
            111: ActivityTransition("At the Main Menu", "Picking Operators: Ranked on Bank"),
            222: ActivityTransition("At the Main Menu", "Picking Operators: Ranked on Bank"),
        }
        fingerprint = _match_start_fingerprint(guild_id, channel_id, user_activities.keys())
        stale_time = datetime.now(timezone.utc) - timedelta(minutes=90)

        with (
            patch("cogs.events.data_access_get_voice_user_list", AsyncMock(return_value=user_activities)),
            patch(
                "cogs.events.data_access_get_pending_match_start_gif_message",
                AsyncMock(
                    return_value={
                        "message_id": 999,
                        "last_result_key": "live:LEADING:3-2:Bank",
                        "match_fingerprint": fingerprint,
                        "match_participant_ids": [111, 222],
                        "started_at": stale_time.isoformat(),
                    }
                ),
            ),
            patch("cogs.events.data_access_get_last_match_start_gif_time", AsyncMock(return_value=None)),
            patch("cogs.events.data_access_set_last_match_start_gif_time", AsyncMock()),
            patch("cogs.events.data_access_clear_pending_match_start_gif_message"),
            patch("deps.bot_common_actions.send_match_start_gif", AsyncMock(return_value=True)) as mock_send_gif,
        ):
            await cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)

        mock_send_gif.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_roster_subset_starts_new_match_after_rate_limit_window(self, mock_bot, mock_guild):
        """2 players of a former 5-stack starting a fresh match past the rate-limit window
        must get their own GIF/market even if the 5-stack's pending never went 'final:'."""

        cog = MyEventsCog(mock_bot)
        guild_id = mock_guild.id
        channel_id = 333333333
        user_activities = {
            111: ActivityTransition("At the Main Menu", "Picking Operators: Ranked on Bank"),
            222: ActivityTransition("At the Main Menu", "Picking Operators: Ranked on Bank"),
        }
        five_stack_fingerprint = _match_start_fingerprint(guild_id, channel_id, [111, 222, 333, 444, 555])
        started_25_min_ago = datetime.now(timezone.utc) - timedelta(minutes=25)

        with (
            patch("cogs.events.data_access_get_voice_user_list", AsyncMock(return_value=user_activities)),
            patch(
                "cogs.events.data_access_get_pending_match_start_gif_message",
                AsyncMock(
                    return_value={
                        "message_id": 999,
                        "last_result_key": "live:LEADING:3-2:Bank",
                        "match_fingerprint": five_stack_fingerprint,
                        "match_participant_ids": [111, 222, 333, 444, 555],
                        "started_at": started_25_min_ago.isoformat(),
                    }
                ),
            ),
            patch(
                "cogs.events.data_access_get_last_match_start_gif_time",
                AsyncMock(return_value=started_25_min_ago),
            ),
            patch("cogs.events.data_access_set_last_match_start_gif_time", AsyncMock()),
            patch("cogs.events.data_access_clear_pending_match_start_gif_message"),
            patch("deps.bot_common_actions.send_match_start_gif", AsyncMock(return_value=True)) as mock_send_gif,
        ):
            await cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)

        mock_send_gif.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_voice_channel_spectator_does_not_change_match_identity(self, mock_bot, mock_guild):
        """People joining to watch must not create another GIF or TribeMarkets market."""

        cog = MyEventsCog(mock_bot)
        guild_id = mock_guild.id
        channel_id = 333333333
        user_activities = {
            111: ActivityTransition("At the Main Menu", "Picking Operators: Ranked on Bank"),
            222: ActivityTransition("In round: Ranked on Bank", "Picking Operators: Ranked on Bank"),
            999: ActivityTransition(None, "Watching the match"),
        }
        fingerprint = _match_start_fingerprint(guild_id, channel_id, [111, 222])

        with (
            patch("cogs.events.data_access_get_voice_user_list", AsyncMock(return_value=user_activities)),
            patch(
                "cogs.events.data_access_get_pending_match_start_gif_message",
                AsyncMock(
                    return_value={
                        "message_id": 9999,
                        "last_result_key": "live:LEADING:3-2:Bank",
                        "match_fingerprint": fingerprint,
                        "match_participant_ids": [111, 222],
                        "started_at": datetime.now(timezone.utc).isoformat(),
                    }
                ),
            ),
            patch("cogs.events.data_access_get_last_match_start_gif_time", AsyncMock(return_value=None)),
            patch("deps.bot_common_actions.send_match_start_gif", AsyncMock()) as mock_send_gif,
        ):
            await cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)

        mock_send_gif.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_new_match_on_different_map_bypasses_post_match_grace(self, mock_bot, mock_guild):
        """Prod 2026-11-26: a Fortress match started 1m47s after the Kanal final."""

        cog = MyEventsCog(mock_bot)
        guild_id = mock_guild.id
        channel_id = 333333333
        user_activities = {
            111: ActivityTransition("Ranked", "Picking Operators: Ranked on Fortress"),
            222: ActivityTransition("Ranked", "Picking Operators: Ranked on Fortress"),
        }
        # Inside the 20-minute dedup window, but in the 2-minute post-match grace.
        grace_anchor = datetime.now(timezone.utc) - timedelta(minutes=19)

        with (
            patch("cogs.events.asyncio.sleep", AsyncMock()),
            patch("cogs.events.data_access_get_voice_user_list", AsyncMock(return_value=user_activities)),
            patch("cogs.events.data_access_get_pending_match_start_gif_message", AsyncMock(return_value=None)),
            patch("cogs.events.data_access_get_last_match_start_gif_time", AsyncMock(return_value=grace_anchor)),
            patch(
                "cogs.events.data_access_get_last_match_start_gif_finished_map",
                AsyncMock(return_value="Kanal"),
            ),
            patch("cogs.events.data_access_set_last_match_start_gif_time", AsyncMock()) as mock_set_time,
            patch("cogs.events.data_access_clear_last_match_start_gif_finished_map") as mock_clear_map,
            patch("deps.bot_common_actions.send_match_start_gif", AsyncMock(return_value=True)) as mock_send_gif,
        ):
            await cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)

        mock_send_gif.assert_awaited_once()
        mock_set_time.assert_awaited_once()
        mock_clear_map.assert_called_once_with(guild_id, channel_id)

    @pytest.mark.asyncio
    async def test_same_map_start_inside_post_match_grace_is_suppressed(self, mock_bot, mock_guild):
        """The grace still swallows a stale Picking blip that repeats the finished map."""

        cog = MyEventsCog(mock_bot)
        guild_id = mock_guild.id
        channel_id = 333333333
        user_activities = {
            111: ActivityTransition("Ranked", "Picking Operators: Ranked on Fortress"),
            222: ActivityTransition("Ranked", "Picking Operators: Ranked on Fortress"),
        }
        grace_anchor = datetime.now(timezone.utc) - timedelta(minutes=19)

        with (
            patch("cogs.events.asyncio.sleep", AsyncMock()),
            patch("cogs.events.data_access_get_voice_user_list", AsyncMock(return_value=user_activities)),
            patch("cogs.events.data_access_get_pending_match_start_gif_message", AsyncMock(return_value=None)),
            patch("cogs.events.data_access_get_last_match_start_gif_time", AsyncMock(return_value=grace_anchor)),
            patch(
                "cogs.events.data_access_get_last_match_start_gif_finished_map",
                AsyncMock(return_value="Fortress"),
            ),
            patch("cogs.events.data_access_set_last_match_start_gif_time", AsyncMock()) as mock_set_time,
            patch("deps.bot_common_actions.send_match_start_gif", AsyncMock(return_value=True)) as mock_send_gif,
        ):
            await cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)

        mock_send_gif.assert_not_awaited()
        mock_set_time.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_start_inside_post_match_grace_without_finished_map_is_suppressed(self, mock_bot, mock_guild):
        """Without a recorded finished map the grace stays conservative."""

        cog = MyEventsCog(mock_bot)
        guild_id = mock_guild.id
        channel_id = 333333333
        user_activities = {
            111: ActivityTransition("Ranked", "Picking Operators: Ranked on Fortress"),
            222: ActivityTransition("Ranked", "Picking Operators: Ranked on Fortress"),
        }
        grace_anchor = datetime.now(timezone.utc) - timedelta(minutes=19)

        with (
            patch("cogs.events.asyncio.sleep", AsyncMock()),
            patch("cogs.events.data_access_get_voice_user_list", AsyncMock(return_value=user_activities)),
            patch("cogs.events.data_access_get_pending_match_start_gif_message", AsyncMock(return_value=None)),
            patch("cogs.events.data_access_get_last_match_start_gif_time", AsyncMock(return_value=grace_anchor)),
            patch(
                "cogs.events.data_access_get_last_match_start_gif_finished_map",
                AsyncMock(return_value=None),
            ),
            patch("cogs.events.data_access_set_last_match_start_gif_time", AsyncMock()) as mock_set_time,
            patch("deps.bot_common_actions.send_match_start_gif", AsyncMock(return_value=True)) as mock_send_gif,
        ):
            await cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)

        mock_send_gif.assert_not_awaited()
        mock_set_time.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_multiple_users_looking_for_ranked(self, mock_bot, mock_guild):
        """Verify GIF is sent when multiple users are looking for ranked"""

        cog = MyEventsCog(mock_bot)

        guild_id = mock_guild.id
        channel_id = 333333333

        # Mock: 3 users in channel, 2 just started ranked match (transitioned to RANKED match)
        user_activities = {
            111: ActivityTransition("Looking for RANKED match", "RANKED match"),
            222: ActivityTransition("Looking for RANKED match", "RANKED match"),
            333: ActivityTransition("in MENU", "Playing Map Training"),
        }

        with (
            patch("cogs.events.data_access_get_voice_user_list") as mock_get_users,
            patch("cogs.events.data_access_get_last_match_start_gif_time") as mock_get_last_time,
            patch("cogs.events.data_access_set_last_match_start_gif_time") as mock_set_last_time,
            patch("deps.bot_common_actions.send_match_start_gif") as mock_send_gif,
        ):

            mock_get_users.return_value = user_activities
            mock_get_last_time.return_value = None

            # Execute
            await cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)

            # Verify: GIF was sent
            mock_send_gif.assert_called_once()
            assert mock_send_gif.call_args.args[:3] == (mock_bot, guild_id, channel_id)
            assert mock_send_gif.call_args.kwargs["match_fingerprint"]
            mock_set_last_time.assert_called_once()

    async def test_concurrent_presence_updates_send_only_one_gif(self) -> None:
        """Test that concurrent presence updates only result in one GIF being sent due to locking"""

        mock_bot = MagicMock()
        cog = MyEventsCog(mock_bot)
        guild_id = 111111111
        channel_id = 333333333

        # Setup: multiple users just started ranked match (use native Siege format)
        user_activities = {
            1: ActivityTransition("Looking for RANKED match", "RANKED match"),
            2: ActivityTransition("Looking for RANKED match", "RANKED match"),
            3: ActivityTransition("Looking for RANKED match", "RANKED match"),
        }

        # Simulate actual cache behavior: first call returns None, subsequent calls return a timestamp
        last_gif_time = None

        def get_last_time_side_effect(gid, cid):
            return last_gif_time

        def set_last_time_side_effect(gid, cid, time):
            nonlocal last_gif_time
            last_gif_time = time

        with (
            patch("cogs.events.data_access_get_voice_user_list") as mock_get_users,
            patch("cogs.events.data_access_get_last_match_start_gif_time") as mock_get_last_time,
            patch("cogs.events.data_access_set_last_match_start_gif_time") as mock_set_last_time,
            patch("deps.bot_common_actions.send_match_start_gif") as mock_send_gif,
        ):

            mock_get_users.return_value = user_activities
            mock_get_last_time.side_effect = get_last_time_side_effect
            mock_set_last_time.side_effect = set_last_time_side_effect

            # Execute: run multiple tasks concurrently (simulating rapid presence updates)
            tasks = [
                cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id),
                cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id),
                cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id),
            ]
            await asyncio.gather(*tasks)

            # Verify: GIF was sent exactly once despite multiple concurrent tasks
            assert mock_send_gif.call_count == 1, f"Expected 1 GIF to be sent, but got {mock_send_gif.call_count}"
            mock_send_gif.assert_called_once()
            assert mock_send_gif.call_args.args[:3] == (mock_bot, guild_id, channel_id)
            assert mock_send_gif.call_args.kwargs["match_fingerprint"]
            assert mock_set_last_time.call_count == 1

    async def test_concurrent_slow_match_start_send_reserves_before_posting(self) -> None:
        """Slow Discord sends should not allow a second queued task to post another GIF."""

        mock_bot = MagicMock()
        cog = MyEventsCog(mock_bot)
        guild_id = 111111111
        channel_id = 333333333
        user_activities = {
            1: ActivityTransition("Looking for RANKED match", "RANKED match"),
            2: ActivityTransition("Looking for RANKED match", "RANKED match"),
        }
        last_gif_time = None

        def get_last_time_side_effect(gid, cid):
            return last_gif_time

        def set_last_time_side_effect(gid, cid, time):
            nonlocal last_gif_time
            last_gif_time = time

        async def slow_send(*args, **kwargs):
            await asyncio.sleep(0.01)
            return True

        with (
            patch("cogs.events.asyncio.sleep", wraps=asyncio.sleep),
            patch("cogs.events.data_access_get_voice_user_list", AsyncMock(return_value=user_activities)),
            patch(
                "cogs.events.data_access_get_last_match_start_gif_time",
                AsyncMock(side_effect=get_last_time_side_effect),
            ),
            patch(
                "cogs.events.data_access_set_last_match_start_gif_time",
                AsyncMock(side_effect=set_last_time_side_effect),
            ),
            patch("cogs.events.data_access_clear_last_match_start_gif_time") as mock_clear,
            patch("deps.bot_common_actions.send_match_start_gif", AsyncMock(side_effect=slow_send)) as mock_send_gif,
        ):
            await asyncio.gather(
                cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id),
                cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id),
            )

            mock_send_gif.assert_awaited_once()
            assert mock_send_gif.await_args is not None
            assert mock_send_gif.await_args.args[:3] == (mock_bot, guild_id, channel_id)
            assert mock_send_gif.await_args.kwargs["match_fingerprint"]
            assert last_gif_time is not None
            mock_clear.assert_not_called()

    async def test_failed_match_start_send_clears_reservation(self) -> None:
        """If Discord send exits without posting, the reservation should not block a later retry."""

        mock_bot = MagicMock()
        cog = MyEventsCog(mock_bot)
        guild_id = 111111111
        channel_id = 333333333
        user_activities = {
            1: ActivityTransition("Looking for RANKED match", "RANKED match"),
            2: ActivityTransition("Looking for RANKED match", "RANKED match"),
        }

        with (
            patch("cogs.events.data_access_get_voice_user_list", AsyncMock(return_value=user_activities)),
            patch("cogs.events.data_access_get_last_match_start_gif_time", AsyncMock(return_value=None)),
            patch("cogs.events.data_access_set_last_match_start_gif_time", AsyncMock()) as mock_set_last_time,
            patch("cogs.events.data_access_clear_last_match_start_gif_time") as mock_clear,
            patch("deps.bot_common_actions.send_match_start_gif", AsyncMock(return_value=False)) as mock_send_gif,
        ):
            await cog.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)

            mock_send_gif.assert_awaited_once()
            assert mock_send_gif.await_args is not None
            assert mock_send_gif.await_args.args[:3] == (mock_bot, guild_id, channel_id)
            assert mock_send_gif.await_args.kwargs["match_fingerprint"]
            mock_set_last_time.assert_awaited_once()
            mock_clear.assert_called_once_with(guild_id, channel_id)

    @pytest.mark.asyncio
    async def test_match_gif_result_debounce_invokes_try_update(self, mock_bot, mock_guild):
        """After debounce sleep, ranked-score update task should call try_update_match_start_gif_with_result."""

        mock_bot.get_guild = MagicMock(return_value=mock_guild)
        cog = MyEventsCog(mock_bot)
        guild_id = mock_guild.id
        channel_id = 333333333

        with (
            patch("cogs.events.asyncio.sleep", new_callable=AsyncMock),
            patch("deps.bot_common_actions.try_update_match_start_gif_with_result", new_callable=AsyncMock) as mock_try,
        ):
            await cog.update_match_start_gif_result_debounced_cancellable_task(guild_id, channel_id)
            mock_try.assert_awaited_once_with(mock_bot, mock_guild, channel_id)

    @pytest.mark.asyncio
    async def test_try_update_match_start_gif_edits_message(self, mock_bot, mock_guild):
        """Match Ending + pending should post static PNG, Won 4-1 line, attachment description, clear pending."""

        voice_id = 333333333
        act = discord.Activity(
            name="stats.cc",
            details="Match Ending: Ranked on Oregon",
            state="Winning: 4 - 1",
            type=discord.ActivityType.playing,
        )
        m1 = MagicMock(spec=discord.Member)
        m1.id = 101
        m1.display_name = "PlayerOne"
        m1.voice = MagicMock()
        m1.voice.channel = MagicMock()
        m1.voice.channel.id = voice_id
        m1.activities = [act]

        def _get_member(uid: int):
            return m1 if uid == 101 else None

        mock_guild.get_member = MagicMock(side_effect=_get_member)

        pending = {"text_channel_id": 555, "message_id": 999, "member_ids": [101]}
        msg = MagicMock()
        msg.edit = AsyncMock()

        mock_static = AsyncMock(return_value=b"PNGBYTES")
        mock_gif = AsyncMock(return_value=b"GIFBYTES")

        with (
            patch(
                "deps.bot_common_actions.data_access_get_pending_match_start_gif_message",
                AsyncMock(return_value=pending),
            ),
            patch("deps.bot_common_actions.generate_match_end_static_summary", mock_static),
            patch("deps.bot_common_actions.generate_match_start_gif", mock_gif),
            patch("deps.bot_common_actions.data_access_get_message_for_update", AsyncMock(return_value=msg)),
            patch("deps.bot_common_actions.data_access_clear_pending_match_start_gif_message") as mock_clear,
        ):
            await try_update_match_start_gif_with_result(mock_bot, mock_guild, voice_id)
            msg.edit.assert_awaited_once()
            mock_static.assert_awaited_once()
            mock_gif.assert_not_awaited()
            call_kw = msg.edit.await_args.kwargs
            assert "attachments" in call_kw
            att = call_kw["attachments"][0]
            assert att.filename == "match_result.png"
            assert "**Won 4-1**" in call_kw["content"]
            assert att.description == "Won 4-1"
            mock_clear.assert_called_once_with(mock_guild.id, voice_id)

    @pytest.mark.asyncio
    async def test_try_update_match_start_gif_conflicting_final_scores_prefers_loss(self, mock_bot, mock_guild):
        """If stats.cc members disagree on a final 5-4, avoid a false positive Won label."""

        voice_id = 333333333
        winning_act = discord.Activity(
            name="stats.cc",
            details="Match Ending: Ranked on Oregon",
            state="Winning: 5 - 4",
            type=discord.ActivityType.playing,
        )
        losing_act = discord.Activity(
            name="stats.cc",
            details="Match Ending: Ranked on Oregon",
            state="Losing: 5 - 4",
            type=discord.ActivityType.playing,
        )
        m1 = MagicMock(spec=discord.Member)
        m1.id = 101
        m1.display_name = "PlayerOne"
        m1.voice = MagicMock()
        m1.voice.channel = MagicMock()
        m1.voice.channel.id = voice_id
        m1.activities = [winning_act]

        m2 = MagicMock(spec=discord.Member)
        m2.id = 202
        m2.display_name = "PlayerTwo"
        m2.voice = MagicMock()
        m2.voice.channel = MagicMock()
        m2.voice.channel.id = voice_id
        m2.activities = [losing_act]

        def _get_member(uid: int):
            if uid == 101:
                return m1
            if uid == 202:
                return m2
            return None

        mock_guild.get_member = MagicMock(side_effect=_get_member)

        pending = {"text_channel_id": 555, "message_id": 999, "member_ids": [101, 202]}
        msg = MagicMock()
        msg.edit = AsyncMock()

        with (
            patch(
                "deps.bot_common_actions.data_access_get_pending_match_start_gif_message",
                AsyncMock(return_value=pending),
            ),
            patch("deps.bot_common_actions.generate_match_end_static_summary", AsyncMock(return_value=b"PNGBYTES")),
            patch("deps.bot_common_actions.data_access_get_message_for_update", AsyncMock(return_value=msg)),
            patch("deps.bot_common_actions.data_access_clear_pending_match_start_gif_message"),
        ):
            await try_update_match_start_gif_with_result(mock_bot, mock_guild, voice_id)

            call_kw = msg.edit.await_args.kwargs
            assert "**Loss 5-4**" in call_kw["content"]
            assert "Oregon" in call_kw["content"]
            assert call_kw["attachments"][0].description == "Loss 5-4"

    @pytest.mark.asyncio
    async def test_try_update_match_start_gif_match_ending_low_score_stays_animated(self, mock_bot, mock_guild):
        """Match Ending at 1-0 must not use static PNG; message uses LEADING, not WINNING."""

        voice_id = 333333333
        act = discord.Activity(
            name="stats.cc",
            details="Match Ending: Ranked on Oregon",
            state="Winning: 1 - 0",
            type=discord.ActivityType.playing,
        )
        m1 = MagicMock(spec=discord.Member)
        m1.id = 101
        m1.display_name = "PlayerOne"
        m1.voice = MagicMock()
        m1.voice.channel = MagicMock()
        m1.voice.channel.id = voice_id
        m1.activities = [act]
        mock_guild.get_member = MagicMock(return_value=m1)
        pending = {"text_channel_id": 555, "message_id": 999, "member_ids": [101]}
        msg = MagicMock()
        msg.edit = AsyncMock()
        mock_static = AsyncMock(return_value=b"PNG")
        mock_gif = AsyncMock(return_value=b"GIF")

        with (
            patch(
                "deps.bot_common_actions.data_access_get_pending_match_start_gif_message",
                AsyncMock(return_value=pending),
            ),
            patch("deps.bot_common_actions.generate_match_end_static_summary", mock_static),
            patch("deps.bot_common_actions.generate_match_start_gif", mock_gif),
            patch("deps.bot_common_actions.data_access_get_message_for_update", AsyncMock(return_value=msg)),
            patch("deps.bot_common_actions.data_access_clear_pending_match_start_gif_message") as mock_clear,
            patch("deps.bot_common_actions.data_access_set_pending_match_start_gif_message") as mock_set_pending,
        ):
            await try_update_match_start_gif_with_result(mock_bot, mock_guild, voice_id)
            mock_gif.assert_awaited_once()
            mock_static.assert_not_awaited()
            assert "LEADING" in msg.edit.await_args.kwargs["content"]
            assert "`1-0`" in msg.edit.await_args.kwargs["content"]
            assert "Win 1-0" not in msg.edit.await_args.kwargs["content"]
            assert msg.edit.await_args.kwargs["attachments"][0].filename == "match_start.gif"
            assert msg.edit.await_args.kwargs["attachments"][0].description == "LEADING 1-0"
            mock_clear.assert_not_called()
            mock_set_pending.assert_called_once_with(
                mock_guild.id,
                voice_id,
                555,
                999,
                [101],
                last_result_key="live:LEADING:1-0:Oregon",
                match_map="Oregon",
            )

    @pytest.mark.asyncio
    async def test_try_update_match_start_gif_skips_duplicate_live_score(self, mock_bot, mock_guild):
        """A repeated live stats.cc score should not regenerate and re-edit the animated GIF."""

        voice_id = 333333333
        act = discord.Activity(
            name="stats.cc",
            details="Match Ending: Ranked on Oregon",
            state="Winning: 1 - 0",
            type=discord.ActivityType.playing,
        )
        m1 = MagicMock(spec=discord.Member)
        m1.id = 101
        m1.display_name = "PlayerOne"
        m1.voice = MagicMock()
        m1.voice.channel = MagicMock()
        m1.voice.channel.id = voice_id
        m1.activities = [act]
        mock_guild.get_member = MagicMock(return_value=m1)
        pending = {
            "text_channel_id": 555,
            "message_id": 999,
            "member_ids": [101],
            "last_result_key": "live:LEADING:1-0:Oregon",
        }
        msg = MagicMock()
        msg.edit = AsyncMock()
        mock_gif = AsyncMock(return_value=b"GIF")

        with (
            patch(
                "deps.bot_common_actions.data_access_get_pending_match_start_gif_message",
                AsyncMock(return_value=pending),
            ),
            patch("deps.bot_common_actions.generate_match_start_gif", mock_gif),
            patch("deps.bot_common_actions.data_access_get_message_for_update", AsyncMock(return_value=msg)),
            patch("deps.bot_common_actions.data_access_set_pending_match_start_gif_message") as mock_set_pending,
        ):
            await try_update_match_start_gif_with_result(mock_bot, mock_guild, voice_id)
            mock_gif.assert_not_awaited()
            msg.edit.assert_not_awaited()
            mock_set_pending.assert_not_called()

    @pytest.mark.asyncio
    async def test_try_update_match_start_gif_score_from_other_vc_member(self, mock_bot, mock_guild):
        """When GIF roster has no parseable stats.cc, use final score from another player in the same VC."""

        voice_id = 333333333
        m_primary = MagicMock(spec=discord.Member)
        m_primary.id = 101
        m_primary.display_name = "Primary"
        m_primary.bot = False
        m_primary.voice = MagicMock()
        m_primary.voice.channel = MagicMock()
        m_primary.voice.channel.id = voice_id
        m_primary.activities = []

        act_scout = discord.Activity(
            name="stats.cc",
            details="Ranked on Oregon",
            state="Winning: 7 - 5",
            type=discord.ActivityType.playing,
        )
        m_scout = MagicMock(spec=discord.Member)
        m_scout.id = 202
        m_scout.display_name = "Scout"
        m_scout.bot = False
        m_scout.voice = MagicMock()
        m_scout.voice.channel = MagicMock()
        m_scout.voice.channel.id = voice_id
        m_scout.activities = [act_scout]

        def _get_member(uid: int):
            if uid == 101:
                return m_primary
            if uid == 202:
                return m_scout
            return None

        mock_guild.get_member = MagicMock(side_effect=_get_member)

        pending = {"text_channel_id": 555, "message_id": 999, "member_ids": [101]}
        msg = MagicMock()
        msg.edit = AsyncMock()

        with (
            patch(
                "deps.bot_common_actions.data_access_get_pending_match_start_gif_message",
                AsyncMock(return_value=pending),
            ),
            patch(
                "deps.bot_common_actions._members_in_voice_channel",
                return_value=[m_primary, m_scout],
            ),
            patch("deps.bot_common_actions.generate_match_end_static_summary", AsyncMock(return_value=b"PNG")),
            patch("deps.bot_common_actions.generate_match_start_gif", AsyncMock(return_value=b"GIFBYTES")),
            patch("deps.bot_common_actions.data_access_get_message_for_update", AsyncMock(return_value=msg)),
            patch("deps.bot_common_actions.data_access_clear_pending_match_start_gif_message") as mock_clear,
            patch("deps.bot_common_actions.data_access_set_pending_match_start_gif_message") as mock_set_pending,
        ):
            await try_update_match_start_gif_with_result(mock_bot, mock_guild, voice_id)
            call_kw = msg.edit.await_args.kwargs
            assert "LEADING" in call_kw["content"]
            assert "`7-5`" in call_kw["content"]
            assert call_kw["attachments"][0].filename == "match_start.gif"
            assert call_kw["attachments"][0].description == "LEADING 7-5"
            mock_clear.assert_not_called()
            # 7-5 is a decided score, so it is stashed for match-end recovery.
            mock_set_pending.assert_called_once_with(
                mock_guild.id,
                voice_id,
                555,
                999,
                [101],
                last_result_key="live:LEADING:7-5:Oregon",
                last_decided_result={
                    "our_score": 7,
                    "their_score": 5,
                    "won": True,
                    "is_tie": False,
                    "map_name": "Oregon",
                },
                match_map="Oregon",
            )

    def test_choose_result_prefers_complete_over_live_majority(self):
        """A single decided 'Match Ending' reading beats a stale live majority (staggered presence)."""

        live = StatsCcRankedMatchEndResult(
            won=True, our_score=3, their_score=2, map_name="Villa", is_match_complete=False
        )
        final = StatsCcRankedMatchEndResult(
            won=True, our_score=4, their_score=2, map_name="Villa", is_match_complete=True
        )
        chosen = _choose_match_start_gif_result([live, live, live, final])
        assert chosen is not None
        assert chosen.is_match_complete is True
        assert (chosen.our_score, chosen.their_score) == (4, 2)

    @pytest.mark.asyncio
    async def test_try_update_recovers_final_score_when_match_end_frame_missed(self, mock_bot, mock_guild):
        """stats.cc dropped straight to the menu; the decided score stored mid-match settles the GIF."""

        voice_id = 333333333
        m1 = MagicMock(spec=discord.Member)
        m1.id = 101
        m1.display_name = "PlayerOne"
        m1.bot = False
        m1.voice = MagicMock()
        m1.voice.channel = MagicMock()
        m1.voice.channel.id = voice_id
        m1.activities = []  # back in the menu, nothing parseable
        mock_guild.get_member = MagicMock(return_value=m1)

        pending = {
            "text_channel_id": 555,
            "message_id": 999,
            "member_ids": [101],
            "last_decided_result": {
                "our_score": 4,
                "their_score": 1,
                "won": True,
                "is_tie": False,
                "map_name": "Clubhouse",
            },
        }
        msg = MagicMock()
        msg.edit = AsyncMock()

        with (
            patch(
                "deps.bot_common_actions.data_access_get_pending_match_start_gif_message",
                AsyncMock(return_value=pending),
            ),
            patch("deps.bot_common_actions._members_in_voice_channel", return_value=[m1]),
            patch("deps.bot_common_actions.generate_match_end_static_summary", AsyncMock(return_value=b"PNG")),
            patch("deps.bot_common_actions.data_access_get_message_for_update", AsyncMock(return_value=msg)),
            patch("deps.bot_common_actions.data_access_clear_pending_match_start_gif_message") as mock_clear,
            patch("deps.bot_common_actions.data_access_set_last_match_start_gif_time", AsyncMock()) as mock_set_time,
            patch(
                "deps.bot_common_actions.data_access_set_last_match_start_gif_finished_map", AsyncMock()
            ) as mock_set_map,
        ):
            await try_update_match_start_gif_with_result(mock_bot, mock_guild, voice_id)

        call_kw = msg.edit.await_args.kwargs
        assert "**Won 4-1**" in call_kw["content"]
        assert call_kw["attachments"][0].filename == "match_result.png"
        mock_clear.assert_called_once_with(mock_guild.id, voice_id)
        # Dedup window is re-anchored to match end so post-match presence noise
        # cannot spawn a phantom GIF/market before the next match.
        mock_set_time.assert_awaited_once()
        assert mock_set_time.await_args.args[:2] == (mock_guild.id, voice_id)
        # The finished map is remembered so the grace can let a different-map
        # next match through (prod 2026-11-26 Fortress-after-Kanal regression).
        mock_set_map.assert_awaited_once_with(mock_guild.id, voice_id, "Clubhouse")

    @pytest.mark.asyncio
    async def test_try_update_does_not_recover_from_undecided_stored_score(self, mock_bot, mock_guild):
        """A non-terminal stored score (4-3 overtime) must never settle the match on its own."""

        voice_id = 333333333
        m1 = MagicMock(spec=discord.Member)
        m1.id = 101
        m1.display_name = "PlayerOne"
        m1.bot = False
        m1.voice = MagicMock()
        m1.voice.channel = MagicMock()
        m1.voice.channel.id = voice_id
        m1.activities = []
        mock_guild.get_member = MagicMock(return_value=m1)

        pending = {
            "text_channel_id": 555,
            "message_id": 999,
            "member_ids": [101],
            "last_decided_result": {
                "our_score": 4,
                "their_score": 3,
                "won": True,
                "is_tie": False,
                "map_name": "Clubhouse",
            },
        }
        msg = MagicMock()
        msg.edit = AsyncMock()

        with (
            patch(
                "deps.bot_common_actions.data_access_get_pending_match_start_gif_message",
                AsyncMock(return_value=pending),
            ),
            patch("deps.bot_common_actions._members_in_voice_channel", return_value=[m1]),
            patch("deps.bot_common_actions.data_access_get_message_for_update", AsyncMock(return_value=msg)),
            patch("deps.bot_common_actions.data_access_clear_pending_match_start_gif_message") as mock_clear,
        ):
            await try_update_match_start_gif_with_result(mock_bot, mock_guild, voice_id)

        msg.edit.assert_not_awaited()
        mock_clear.assert_not_called()

    @pytest.mark.asyncio
    async def test_try_update_ignores_another_matches_score_on_a_different_map(self, mock_bot, mock_guild):
        """A second squad in the same VC must not put its score on this GIF."""

        voice_id = 333333333
        m1 = MagicMock(spec=discord.Member)
        m1.id = 101
        m1.display_name = "GifMember"
        m1.bot = False
        m1.voice = MagicMock()
        m1.voice.channel = MagicMock()
        m1.voice.channel.id = voice_id
        m1.activities = []

        other_act = discord.Activity(
            name="stats.cc",
            details="Match Ending: Ranked on Villa",
            state="Winning: 4 - 0",
            type=discord.ActivityType.playing,
        )
        m2 = MagicMock(spec=discord.Member)
        m2.id = 202
        m2.display_name = "OtherMatch"
        m2.bot = False
        m2.voice = MagicMock()
        m2.voice.channel = MagicMock()
        m2.voice.channel.id = voice_id
        m2.activities = [other_act]

        mock_guild.get_member = MagicMock(return_value=m1)
        pending = {
            "text_channel_id": 555,
            "message_id": 999,
            "member_ids": [101],
            "match_map": "Oregon",
        }
        msg = MagicMock()
        msg.edit = AsyncMock()

        with (
            patch(
                "deps.bot_common_actions.data_access_get_pending_match_start_gif_message",
                AsyncMock(return_value=pending),
            ),
            patch("deps.bot_common_actions._members_in_voice_channel", return_value=[m1, m2]),
            patch("deps.bot_common_actions.generate_match_end_static_summary", AsyncMock(return_value=b"PNG")),
            patch("deps.bot_common_actions.data_access_get_message_for_update", AsyncMock(return_value=msg)),
            patch("deps.bot_common_actions.data_access_clear_pending_match_start_gif_message") as mock_clear,
        ):
            await try_update_match_start_gif_with_result(mock_bot, mock_guild, voice_id)

        msg.edit.assert_not_awaited()
        mock_clear.assert_not_called()

    @pytest.mark.asyncio
    async def test_try_update_prefers_gif_roster_over_another_match(self, mock_bot, mock_guild):
        """The GIF's own members' evidence wins over a teammate in a different match."""

        voice_id = 333333333
        roster_act = discord.Activity(
            name="stats.cc",
            details="Match Ending: Ranked on Oregon",
            state="Winning: 5 - 4",
            type=discord.ActivityType.playing,
        )
        m1 = MagicMock(spec=discord.Member)
        m1.id = 101
        m1.display_name = "GifMember"
        m1.bot = False
        m1.voice = MagicMock()
        m1.voice.channel = MagicMock()
        m1.voice.channel.id = voice_id
        m1.activities = [roster_act]

        other_act = discord.Activity(
            name="stats.cc",
            details="Match Ending: Ranked on Villa",
            state="Winning: 4 - 0",
            type=discord.ActivityType.playing,
        )
        m2 = MagicMock(spec=discord.Member)
        m2.id = 202
        m2.display_name = "OtherMatch"
        m2.bot = False
        m2.voice = MagicMock()
        m2.voice.channel = MagicMock()
        m2.voice.channel.id = voice_id
        m2.activities = [other_act]

        mock_guild.get_member = MagicMock(return_value=m1)
        pending = {
            "text_channel_id": 555,
            "message_id": 999,
            "member_ids": [101],
            "match_map": "Oregon",
        }
        msg = MagicMock()
        msg.edit = AsyncMock()

        with (
            patch(
                "deps.bot_common_actions.data_access_get_pending_match_start_gif_message",
                AsyncMock(return_value=pending),
            ),
            patch("deps.bot_common_actions._members_in_voice_channel", return_value=[m1, m2]),
            patch("deps.bot_common_actions.generate_match_end_static_summary", AsyncMock(return_value=b"PNG")),
            patch("deps.bot_common_actions.data_access_get_message_for_update", AsyncMock(return_value=msg)),
            patch("deps.bot_common_actions.data_access_clear_pending_match_start_gif_message"),
        ):
            await try_update_match_start_gif_with_result(mock_bot, mock_guild, voice_id)

        call_kw = msg.edit.await_args.kwargs
        assert "**Won 5-4**" in call_kw["content"]
        assert "Oregon" in call_kw["content"]

    @pytest.mark.asyncio
    async def test_try_update_keeps_pending_when_message_fetch_is_transient(self, mock_bot, mock_guild):
        """A Discord hiccup must not discard the pending record that still has to post the result."""

        voice_id = 333333333
        act = discord.Activity(
            name="stats.cc",
            details="Match Ending: Ranked on Oregon",
            state="Winning: 5 - 4",
            type=discord.ActivityType.playing,
        )
        m1 = MagicMock(spec=discord.Member)
        m1.id = 101
        m1.display_name = "PlayerOne"
        m1.bot = False
        m1.voice = MagicMock()
        m1.voice.channel = MagicMock()
        m1.voice.channel.id = voice_id
        m1.activities = [act]
        mock_guild.get_member = MagicMock(return_value=m1)

        pending = {"text_channel_id": 555, "message_id": 999, "member_ids": [101]}

        with (
            patch(
                "deps.bot_common_actions.data_access_get_pending_match_start_gif_message",
                AsyncMock(return_value=pending),
            ),
            patch("deps.bot_common_actions.generate_match_end_static_summary", AsyncMock(return_value=b"PNG")),
            patch(
                "deps.bot_common_actions.data_access_get_message_for_update",
                AsyncMock(side_effect=MessageUnavailableError("Discord unavailable")),
            ),
            patch("deps.bot_common_actions.data_access_clear_pending_match_start_gif_message") as mock_clear,
        ):
            await try_update_match_start_gif_with_result(mock_bot, mock_guild, voice_id)

        mock_clear.assert_not_called()


class TestSendMatchStartGif:
    """The send reports success only when Discord confirmed a GIF message."""

    @pytest.mark.asyncio
    async def test_timed_out_send_is_not_reported_as_posted(self, mock_bot):
        vc_channel = MagicMock()
        vc_channel.id = 333
        vc_channel.name = "Flex"
        vc_channel.members = [MagicMock(id=101, display_name="A", bot=False)]
        text_channel = MagicMock()
        text_channel.id = 555
        text_channel.name = "general"
        text_channel.send = AsyncMock(return_value=MagicMock(id=999))

        async def fake_wait(tasks, timeout=None):
            return set(), tasks

        mock_bot.guild_emoji = {}

        with (
            patch(
                "deps.bot_common_actions.data_access_get_channel",
                AsyncMock(side_effect=lambda channel_id: vc_channel if channel_id == 333 else text_channel),
            ),
            patch("deps.bot_common_actions.data_access_get_main_text_channel_id", AsyncMock(return_value=555)),
            patch("deps.bot_common_actions.generate_match_start_gif", AsyncMock(return_value=b"GIF")),
            patch("deps.bot_common_actions.asyncio.wait", fake_wait),
            patch("deps.bot_common_actions.data_access_set_pending_match_start_gif_message") as mock_set_pending,
        ):
            sent = await send_match_start_gif(mock_bot, 111, 333)

        assert sent is False
        mock_set_pending.assert_not_called()


class TestMatchStartGifDebounce:
    """A presence update must not cancel a GIF send that is already past the debounce wait."""

    @pytest.mark.asyncio
    async def test_presence_update_during_send_does_not_cancel_it(self, mock_bot):
        """Prod 2026-11-01: the GIF posted but the cancelled send never saved its pending record."""
        cog = MyEventsCog(mock_bot)
        guild_id, channel_id = 111, 333
        user_activities = {
            1: ActivityTransition("Looking for RANKED match", "RANKED match"),
            2: ActivityTransition("Looking for RANKED match", "RANKED match"),
        }
        send_started = asyncio.Event()
        release_send = asyncio.Event()
        completed_sends = []

        async def slow_send(*_args, **_kwargs):
            send_started.set()
            await release_send.wait()
            completed_sends.append(True)
            return True

        real_sleep = asyncio.sleep
        with (
            patch("cogs.events.asyncio.sleep", AsyncMock()),
            patch("cogs.events.data_access_get_voice_user_list", AsyncMock(return_value=user_activities)),
            patch("cogs.events.data_access_get_pending_match_start_gif_message", AsyncMock(return_value=None)),
            patch(
                "cogs.events.data_access_get_last_match_start_gif_time",
                AsyncMock(side_effect=[None, datetime.now(timezone.utc)]),
            ),
            patch("cogs.events.data_access_set_last_match_start_gif_time", AsyncMock()),
            patch("deps.bot_common_actions.send_match_start_gif", side_effect=slow_send),
        ):
            await cog.send_match_start_gif_debounced(guild_id, channel_id)
            first_task = cog.last_task[f"matchstartgif-{guild_id}-{channel_id}"]
            await send_started.wait()

            # A teammate's presence changes mid-send: this used to cancel the first task.
            await cog.send_match_start_gif_debounced(guild_id, channel_id)
            release_send.set()
            await first_task
            await real_sleep(0)
            second_task = cog.last_task.get(f"matchstartgif-{guild_id}-{channel_id}")
            if second_task is not None:
                await second_task

        assert completed_sends == [True]
