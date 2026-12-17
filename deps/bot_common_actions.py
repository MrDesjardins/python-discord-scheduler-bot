"""Common Actions that the bots Cogs or Bots can invoke"""

# pylint: disable=line-too-long,too-many-locals,too-many-branches,too-many-statements
# pylint: disable=broad-exception-caught,too-many-return-statements,unused-import,too-many-lines

import asyncio
import io
import os
import tempfile
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from collections import Counter
from typing import Any, Dict, List, Mapping, Optional, Union
from gtts import gTTS  # type: ignore
import discord
from deps.browser_context_manager import is_browser_busy
from deps.browser import (
    download_full_matches_async,
    download_full_user_information_async,
    download_operator_stats_for_users_async,
)
from deps.analytic_data_access import (
    data_access_set_max_mmr,
    data_access_set_r6_tracker_id,
    fetch_user_info_by_user_id,
    get_active_user_info,
    insert_if_nonexistant_full_match_info,
    insert_if_nonexistant_full_user_info,
    recompute_all_user_full_stats_info_from_matches,
    recompute_user_full_stats_info_from_matches,
)
from deps.data_access_data_class import UserInfo
from deps.operator_stats_data_access import upsert_operator_stats
from deps.data_access import (
    data_access_add_list_member_stats,
    data_access_has_cached_r6tracker_current_season_rank,
    data_access_mark_r6tracker_matches_fetched,
    data_access_set_r6tracker_current_season_rank,
    data_access_were_r6tracker_matches_fetched,
    data_access_get_bot_voice_first_user,
    data_access_get_channel,
    data_access_get_daily_message_id,
    data_access_get_gaming_session_last_activity,
    data_access_get_gaming_session_text_channel_id,
    data_access_get_guild,
    data_access_get_guild_schedule_text_channel_id,
    data_access_get_guild_username_text_channel_id,
    data_access_get_guild_voice_channel_ids,
    data_access_get_last_bot_message_in_main_text_channel,
    data_access_get_list_member_stats,
    data_access_get_main_text_channel_id,
    data_access_get_member,
    data_access_get_message,
    data_access_get_message_for_update,
    MessageUnavailableError,
    data_access_get_pending_match_start_gif_message,
    data_access_set_pending_match_start_gif_message,
    data_access_clear_pending_match_start_gif_message,
    data_access_clear_match_gif_awaiting_result,
    data_access_get_match_gif_awaiting_result,
    data_access_list_match_gifs_awaiting_result,
    data_access_set_match_gif_awaiting_result,
    data_access_schedule_match_gif_cleanup,
    data_access_list_due_match_gif_cleanups,
    data_access_clear_match_gif_cleanup,
    data_access_set_last_match_start_gif_time,
    data_access_set_last_match_start_gif_finished_map,
    data_access_clear_last_match_start_gif_finished_map,
    data_access_get_r6tracker_current_season_rank,
    data_access_prefetch_r6tracker_current_season_ranks,
    data_access_get_r6tracker_max_rank,
    data_access_get_reaction_message,
    data_access_get_voice_user_list,
    data_access_get_voice_pending_events,
    data_access_increment_member_stats_attempts,
    data_access_set_daily_message_id,
    data_access_set_gaming_session_last_activity,
    data_access_set_last_bot_message_in_main_text_channel,
    data_access_set_reaction_message,
    data_acess_remove_list_member_stats,
)
from deps.mybot import MyBot
from deps.models import (
    ActivityTransition,
    SimpleUser,
    UserFullMatchStats,
    UserMatchInfoSessionAggregate,
    UserQueueForStats,
    UserWithUserInformation,
    UserWithUserMatchInfo,
)
from deps.log import print_error_log, print_log, print_warning_log
from deps.functions_model import get_empty_votes
from deps.functions_date import get_current_hour_eastern, is_today
from deps.functions import (
    get_last_schedule_message,
    get_url_user_profile_main,
    get_url_user_profile_overview,
    set_member_role_from_rank,
)
from deps.values import (
    COMMAND_ACTIVE_RANK_USER_ACCOUNT,
    COMMAND_INIT_USER,
    DELAY_BETWEEN_DISCORD_ACTIONS_SECONDS,
    MATCH_START_GIF_DEDUPLICATION_MINUTES,
    MATCH_START_GIF_DELETE_AFTER_SECONDS,
    MATCH_START_GIF_POST_MATCH_GRACE_MINUTES,
    MAX_STATS_QUEUE_ATTEMPTS,
    STATS_HOURS_WINDOW_IN_PAST,
    SUPPORTED_TIMES_STR,
    TRIBEMARKETS_ENABLED,
)
from deps.siege import (
    get_aggregation_all_activities,
    merge_pending_activity_transitions,
    get_color_for_rank,
    get_guild_rank_emoji,
    format_lfg_message,
    get_lfg_allowed_mentions,
    get_lfg_compatible_rank_roles,
    get_lfg_rank_role_mentions,
    get_lfg_user_mentions,
    get_user_rank_siege,
    get_statscc_activity,
    get_user_rank_emoji,
    parse_statscc_ranked_score_from_activity,
    resolve_rank_role_name,
    statscc_ranked_score_is_decided,
    StatsCcRankedMatchEndResult,
)
from deps.tribemarkets import (
    MatchMarket,
    TribeMarketsClient,
    build_market_title,
    format_vote_closed_message,
    format_vote_open_message,
    format_result_summary,
    infer_map_name,
    score_reached_close_threshold,
)
from deps.match_gif_r6_tracker import find_r6_tracker_match_for_gif, match_end_result_from_r6_tracker
from deps.tribemarkets_reconciliation import save_pending_market
from deps.tribemarkets_reconciliation import (
    MINIMUM_MARKET_AGE,
    PendingMarket,
    list_pending_markets,
    match_uuid_already_assigned,
    mark_attempted_market,
    mark_market_resolved,
    mark_reconciled_market,
    reconcile_match,
)
from deps.tracker_pacing import tracker_block_remaining_seconds
from deps.functions_r6_tracker import (
    current_season_rank_from_matches,
    get_user_gaming_session_stats,
    parse_operator_stats_from_json,
)
from deps.stats_cc import StatsCCClient, StatsCCUnavailable, stats_cc_is_primary, tracker_gg_is_used
from deps.functions_schedule import (
    adjust_reaction,
    get_daily_embed_message,
    auto_assign_user_to_daily_question,
    update_vote_message,
)


TRIBEMARKETS_MARKET_CREATE_TIMEOUT_SECONDS = 35
from deps.match_start_gif import (
    generate_match_end_static_summary,
    generate_match_start_gif,
    match_result_final_plain_summary,
    match_result_live_status_display,
)
from ui.schedule_buttons import ScheduleButtons
from ui.tribemarkets_vote import TribeMarketsVoteView


@dataclass
class RankRoleChange:
    """A current-season rank role change applied in one guild."""

    guild_id: int
    guild_name: str
    user_id: int
    display_name: str
    member_mention: str
    old_rank: str
    new_rank: str


@dataclass
class RankRefreshSummary:
    """Counts from refreshing current-season rank roles."""

    candidates: int = 0
    updated: int = 0
    skipped_no_account: int = 0
    skipped_not_in_guild: int = 0
    failed: int = 0
    changes: list[RankRoleChange] = field(default_factory=list)


async def send_daily_question_to_a_guild(bot: MyBot, guild: discord.Guild):
    """
    Send the daily schedule question to a specific guild
    If there is an existing message, we update. This is importantto have always the View connected to the callbacks
    So, if the bot disconnects, the view will be reconnected to the callback
    """
    guild_id = guild.id

    channel_id = await data_access_get_guild_schedule_text_channel_id(guild_id)
    if channel_id is None:
        print_error_log(f"\t⚠️ Channel id (schedule channel) not found for guild {guild.name}. Skipping.")
        return

    channel = await data_access_get_channel(channel_id)
    if channel is None:
        print_error_log(f"send_daily_question_to_a_guild: Channel not found for guild {guild.name}. Skipping.")
        return
    # last_message_id = await data_access_get_daily_message_id(guild_id)
    # last_message = None

    # ⚠️TEMPORARY CODE START
    # if last_message_id is None:
    last_message = await get_last_schedule_message(
        bot, channel
    )  # 23 just to make sure the script will create a new entry every 24 hours. Giving some buffer to avoid editing the message by the script
    if last_message is not None:
        # last_message_id = last_message.id
        if is_today(last_message.created_at):
            print_warning_log(
                f"\t⚠️ Daily message already in Discord for guild {guild.name}. Updating the message and skipping pushing a new message."
            )
            channel_message_votes = await data_access_get_reaction_message(guild_id, channel_id, last_message.id)
            if channel_message_votes is None:
                channel_message_votes = get_empty_votes()
            await update_vote_message(
                last_message, channel_message_votes, bot.guild_emoji
            )  # Will edit and make the buttons work again
            return
    # ⚠️TEMPORARY CODE END
    # if last_message_id is not None:
    #    last_message = await data_access_get_message(guild_id, channel_id, last_message_id)

    # if last_message is None:
    #     votes = None
    # else:
    #     votes = await data_access_get_reaction_message(guild_id, channel_id, last_message.id)

    # Votes can be none because last message was not there or the message was not voted yet
    votes = get_empty_votes()
    embed_msg = get_daily_embed_message(votes)  # The message to show (new or edited)
    view = ScheduleButtons(bot.guild_emoji, adjust_reaction)  # Always re-create the buttons for the callbacks
    message: discord.Message = await channel.send(content="", embed=embed_msg, view=view)
    await auto_assign_user_to_daily_question(guild_id, channel_id, message, bot.guild_emoji)
    data_access_set_daily_message_id(guild_id, message.id)
    print_log(f"\t✅ Daily new schedule message sent in guild {guild.name}")


async def check_voice_channel(bot: MyBot):
    """
    Run when the bot start and every X minutes to update the cache of the users in the voice channel and update the schedule
    """

    for guild in bot.guilds:
        guild_id = guild.id
        emoji_guild: Dict[str, str] = bot.guild_emoji.get(guild_id, {})
        if len(emoji_guild) == 0:
            print_warning_log(f"check_voice_channel: No emoji found for guild {guild.name}. Skipping.")
            continue
        text_channel_id = await data_access_get_guild_schedule_text_channel_id(guild_id)
        if text_channel_id is None:
            print_warning_log(f"check_voice_channel: Text channel not set for guild {guild.name}. Skipping.")
            continue
        voice_channel_ids = await data_access_get_guild_voice_channel_ids(guild_id)
        if voice_channel_ids is None:
            print_warning_log(f"check_voice_channel: Voice channel not set for guild {guild.name}. Skipping.")
            continue
        text_channel = await data_access_get_channel(text_channel_id)

        if text_channel is None:
            print_warning_log(
                f"check_voice_channel: Text channel configured but not found in the guild {guild.name}. Skipping."
            )
            continue
        # last_message_id = await data_access_get_daily_message_id(guild_id)
        last_message = await get_last_schedule_message(bot, text_channel)
        last_message_id = last_message.id if last_message is not None else None
        if last_message_id is None:
            print_warning_log(f"check_voice_channel: No message found in the channel {text_channel.name}. Skipping.")
            continue
        message_votes = await data_access_get_reaction_message(guild_id, text_channel_id, last_message_id)
        if not message_votes:
            message_votes = get_empty_votes()
        found_new_user = False
        for voice_channel_id in voice_channel_ids:
            voice_channel = await data_access_get_channel(voice_channel_id)
            if voice_channel is None:
                print_warning_log(
                    f"check_voice_channel: Voice channel configured but not found in the guild {guild.name}. Skipping."
                )
                continue

            users_in_channel = voice_channel.members  # List of users in the voice channel
            for user in users_in_channel:
                # Check if the user is a bot
                if user.bot:
                    continue
                # Check if the user already reacted
                current_hour_str = get_current_hour_eastern()
                if current_hour_str not in SUPPORTED_TIMES_STR:
                    # We support a limited amount of hours because of emoji constraints
                    print_log(f"check_voice_channel: Current hour {current_hour_str} not supported. Skipping.")
                    continue
                if any(user.id == u.user_id for u in message_votes[current_hour_str]):
                    # User already voted for the current hour
                    print_log(
                        f"check_voice_channel: User {user.id} already voted for {current_hour_str} in message {last_message_id}"
                    )
                    continue
                # Add the user to the message votes
                found_new_user = True

                message_votes.setdefault(current_hour_str, []).append(
                    SimpleUser(
                        user.id,
                        user.display_name,
                        get_user_rank_emoji(emoji_guild, user),
                    )
                )

        if found_new_user:
            print_log(f"check_voice_channel: Updating voice channel cache for {guild.name} and updating the message")
            # Always update the cache
            data_access_set_reaction_message(guild_id, text_channel_id, last_message_id, message_votes)
            last_discord_msg = await data_access_get_message(guild_id, text_channel_id, last_message_id)
            if last_discord_msg is None:
                print_log(
                    f"check_voice_channel: Discord message not found for {guild.name} and msg id {last_message_id}. Skipping."
                )
            else:
                await update_vote_message(last_discord_msg, message_votes, bot.guild_emoji)
                print_log(f"check_voice_channel: Updated voice channel cache for {guild.name}")


async def send_notification_voice_channel(
    guild_id: int,
    member: discord.Member,
    voice_channel: Union[discord.VoiceChannel, discord.StageChannel],
    schedule_text_channel_id: int,
) -> None:
    """
    Send a notification to the user in the voice channel
    """
    is_enabled = await data_access_get_bot_voice_first_user(guild_id)
    if not is_enabled:
        return
    # Send DM to the user
    # await member.send(
    #     f"You're the only one in the voice channel: Feel free to message the Siege channel with \"/lfg\" to find other players and check the other players' schedule in <#{text_channel_id}>."
    # )
    channel_schedule: Optional[discord.TextChannel] = await data_access_get_channel(schedule_text_channel_id)
    channel_name = channel_schedule.name if channel_schedule is not None else "schedule"
    list_simple_users = await get_users_scheduled_today_current_hour(guild_id, get_current_hour_eastern())
    list_simple_users = list(filter(lambda x: x.user_id != member.id, list_simple_users))
    if len(list_simple_users) > 0:
        other_members = ", ".join([f"{user.display_name}" for user in list_simple_users])
        text_message = f"Hello {member.display_name}! {other_members} are scheduled to play at this time. Check the bot {channel_name} channel."
    else:
        # Check next hour
        list_simple_users = await get_users_scheduled_today_current_hour(guild_id, get_current_hour_eastern(1))
        list_simple_users = list(filter(lambda x: x.user_id != member.id, list_simple_users))
        if len(list_simple_users) > 0:
            other_members = ", ".join([f"{user.display_name}" for user in list_simple_users])
            text_message = f"Hello {member.display_name}! {other_members} are scheduled to play in the upcoming hour. Check the bot {channel_name} channel."
        else:
            text_message = f"Hello {member.display_name}! Use the slash lfg command in the rainbow six siege channel to find partners and check the {channel_name} channel."

    print_log(f"Sending voice message to {member.display_name}")
    temp_audio_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as temp_audio_file:
            temp_audio_path = temp_audio_file.name
        await asyncio.to_thread(gTTS(text_message, lang="en").save, temp_audio_path)

        # Connect to the voice channel
        if member.guild.voice_client is None:  # Bot isn't already in a channel
            voice_client: discord.VoiceClient = await voice_channel.connect()

            # Play the audio
            audio_source = discord.FFmpegPCMAudio(temp_audio_path)
            voice_client.play(audio_source)

            # Wait for the audio to finish playing
            while voice_client.is_playing():
                await asyncio.sleep(1)

            # Disconnect after playing the audio
            await voice_client.disconnect()
    finally:
        if temp_audio_path is not None and os.path.exists(temp_audio_path):
            os.remove(temp_audio_path)


async def get_users_scheduled_today_current_hour(guild_id: int, current_hour_str: str) -> List[SimpleUser]:
    """
    Get the list of users scheduled for the current day and hour
    current_hour_str: The current hour in the format "3am"
    """
    channel_id = await data_access_get_guild_schedule_text_channel_id(guild_id)
    if channel_id is None:
        print_warning_log(
            f"get_users_scheduled_today_current_hour: Text channel not set for guild {guild_id}. Skipping."
        )
        return []
    last_message_id = await data_access_get_daily_message_id(guild_id)

    if last_message_id is None:
        print_warning_log(
            f"get_users_scheduled_today_current_hour: No message id found for guild {guild_id}. Skipping."
        )
        return []

    # Cache all users for this message's reactions to avoid redundant API calls
    message_votes = await data_access_get_reaction_message(guild_id, channel_id, last_message_id)
    if message_votes is None:
        message_votes = get_empty_votes()
    if current_hour_str not in message_votes:
        return []
    return message_votes[current_hour_str]


async def adjust_role_from_ubisoft_max_account(
    guild: discord.Guild,
    member: discord.Member,
    ubisoft_connect_name: str,
    ubisoft_active_account: Union[str, None] = None,
) -> tuple[str, int]:
    """Adjust the server's role of a user based on their current ranked season rank."""
    rank_account = ubisoft_active_account or ubisoft_connect_name
    current_rank, _, max_rank, max_mmr = await fetch_current_and_max_rank_for_accounts(
        ubisoft_connect_name, rank_account
    )
    print_log(
        f"""adjust_role_from_ubisoft_max_account: R6 Tracker downloaded info for {member.display_name}; current rank for {rank_account}: {current_rank}, max rank for {ubisoft_connect_name}: {max_rank}"""
    )
    if not await set_member_role_from_current_rank(guild, member, current_rank):
        return ("", 0)

    text_channel_id = await data_access_get_guild_username_text_channel_id(guild.id)
    if text_channel_id is None:
        print_warning_log(
            f"adjust_role_from_ubisoft_max_account: Text channel not set for guild {guild.name}. Skipping."
        )
        return current_rank, max_mmr

    # Retrieve the moderator role by name
    mod_role = discord.utils.get(guild.roles, name="Mod")

    if mod_role is None:
        print_warning_log(f"adjust_role_from_ubisoft_max_account: Mod role not found in guild {guild.name}. Skipping.")
        return current_rank, max_mmr
    channel = await data_access_get_channel(text_channel_id)
    if ubisoft_active_account is None or channel is None:
        return current_rank, max_mmr
    active_msg = (
        "\nCurrently playing on the "
        f"[{ubisoft_active_account}]({get_url_user_profile_overview(ubisoft_active_account)}) account."
    )

    await channel.send(
        content=f"""{member.mention} main account is [{ubisoft_connect_name}]({get_url_user_profile_overview(ubisoft_connect_name)}) with max rank of `{max_rank}`. Current active rank is `{current_rank}`.{active_msg}\n{mod_role.mention} please confirm the max account belong to this person.""",
    )
    return current_rank, max_mmr


async def fetch_current_and_max_rank_for_accounts(
    ubisoft_connect_name: str,
    ubisoft_active_account: str,
) -> tuple[str, int, str, int]:
    """Fetch current active-account rank and max-account rank without changing Discord roles."""
    current_rank, current_rank_points = await fetch_current_season_rank_for_account(ubisoft_active_account)
    max_rank, max_mmr = await data_access_get_r6tracker_max_rank(ubisoft_connect_name, True)
    return current_rank, current_rank_points, max_rank, max_mmr


async def sync_member_current_rank_role(
    guild: discord.Guild,
    member: discord.Member,
    ubisoft_active_account: str,
) -> tuple[str, int]:
    """Fetch the active account's current season rank and sync the member's managed rank role."""
    current_rank, current_rank_points = await fetch_current_season_rank_for_account(ubisoft_active_account)
    if not await set_member_role_from_current_rank(guild, member, current_rank):
        return ("", 0)
    return current_rank, current_rank_points


async def fetch_current_season_rank_for_account(
    ubisoft_active_account: str, force_fetch: bool = True
) -> tuple[str, int]:
    """Fetch the active account's current season rank without changing Discord roles."""
    return await data_access_get_r6tracker_current_season_rank(ubisoft_active_account, force_fetch)


def _fetch_statscc_current_season_ranks_sync(accounts: List[str]) -> dict[str, tuple[str, int]]:
    with StatsCCClient() as client:
        return client.current_season_ranks(accounts)


async def fetch_statscc_current_season_ranks(accounts: List[str]) -> dict[str, tuple[str, int]]:
    """stats.cc profile ranks for several accounts, including the Legend Division record.

    The normal ranked sources (Tracker and our ranked match rows) cannot see the
    Legend ladder, so rank refresh asks stats.cc when a Champion/Legend member is
    involved. Blocking HTTP stays on a worker thread.
    """
    unique_accounts = list(dict.fromkeys(account for account in accounts if account))
    if not unique_accounts:
        return {}
    try:
        return await asyncio.to_thread(_fetch_statscc_current_season_ranks_sync, unique_accounts)
    except StatsCCUnavailable as e:
        print_warning_log(f"fetch_statscc_current_season_ranks: stats.cc unavailable: {e}")
    except Exception as e:  # pylint: disable=broad-exception-caught
        print_warning_log(f"fetch_statscc_current_season_ranks: unexpected error: {e}")
    return {}


async def set_member_role_from_current_rank(
    guild: discord.Guild,
    member: discord.Member,
    current_rank: str,
    *,
    allow_legend_demotion: bool = False,
) -> bool:
    """Apply an already-fetched current rank to a guild member."""
    print_log(f"set_member_role_from_current_rank: Setting current rank for {member.display_name}: {current_rank}")
    try:
        if allow_legend_demotion:
            await set_member_role_from_rank(guild, member, current_rank, allow_legend_demotion=True)
        else:
            await set_member_role_from_rank(guild, member, current_rank)
    except Exception as e:
        print_error_log(f"set_member_role_from_current_rank: Error setting role for {member.display_name}: {e}")
        return False
    return True


async def send_session_stats_directly(member: discord.Member, guild_id: int) -> None:
    """
    Get the statistic of a user and post it
    """
    await send_session_stats_to_queue(member, guild_id)
    await post_queued_user_stats(False)


async def _post_tribemarkets_vote_message_update(
    pending: PendingMarket,
    market: MatchMarket,
    *,
    summary: dict[str, Any] | None,
    provisional_text: str,
) -> None:
    """Update the Discord vote message once a market has a (pending) result.

    ``summary`` is the settled recap once TribeMarkets has finished its challenge
    window; until then it is ``None`` and ``provisional_text`` (if any) is shown.
    An empty ``provisional_text`` with no summary means "nothing new to say" and
    the message is left untouched. Shared by every reconciliation path so a
    settled market reaches Discord exactly once, with the buttons disabled.
    """
    if pending.vote_message_id is None:
        return
    if summary is None and not provisional_text:
        return
    message = await data_access_get_message(pending.guild_id, pending.text_channel_id, pending.vote_message_id)
    if message is None:
        return
    content = format_result_summary(summary, market.share_url) if summary is not None else provisional_text
    try:
        await message.edit(content=content, view=TribeMarketsVoteView(market, disabled=True))
    except discord.HTTPException as exc:
        print_warning_log(
            f"reconcile_pending_tribemarkets: could not update vote message for market {market.market_id}: {exc}"
        )


# Matches the periodic persist/rank-refresh job: a fetch within it already persisted the matches and the rank.
R6_TRACKER_FETCH_MEMORY_SECONDS = 4 * 60 * 60
# No ranked match is over this fast, so polling R6 Tracker earlier only burns a browser session.
MATCH_GIF_R6_TRACKER_MIN_AGE = timedelta(minutes=20)
# While stats.cc streams live scores it finishes the GIF itself; R6 Tracker only steps in past this age.
MATCH_GIF_STATSCC_PRIORITY = timedelta(minutes=60)
# Each poll is an R6 Tracker request, and the leave-voice fetch also finishes GIFs for free.
MATCH_GIF_R6_TRACKER_MAX_ATTEMPTS = 3


async def download_full_matches_remembering_ranks(
    users: List[UserQueueForStats], force_tracker: bool = False
) -> List[UserWithUserMatchInfo]:
    """
    Download match histories and remember the rank they show, so the periodic rank
    refresh does not need one extra R6 Tracker profile request per member.
    """
    fetched = await download_full_matches_async(users, force_tracker=force_tracker)
    played_after = datetime.now(timezone.utc) - timedelta(seconds=R6_TRACKER_FETCH_MEMORY_SECONDS)
    for user_matches in fetched:
        ubisoft_user_name = user_matches.user_request_stats.user_info.ubisoft_username_active
        rank = current_season_rank_from_matches(user_matches.match_stats, played_after)
        if ubisoft_user_name is not None and rank is not None:
            data_access_set_r6tracker_current_season_rank(ubisoft_user_name, rank, R6_TRACKER_FETCH_MEMORY_SECONDS)
    return fetched


def _matches_by_member(fetched_users: List[UserWithUserMatchInfo]) -> dict[int, list[UserFullMatchStats]]:
    """Index a batch of R6 Tracker histories by Discord member id."""
    matches: dict[int, list[UserFullMatchStats]] = {}
    for user_matches in fetched_users:
        user_id = user_matches.user_request_stats.user_info.id
        matches.setdefault(user_id, []).extend(user_matches.match_stats)
    return matches


def _rebuild_user_stats_from_matches(user_info: UserInfo, match_stats: List[UserFullMatchStats]) -> None:
    """Refresh the profile snapshot from collected match rows while stats.cc is the provider.

    With no fetched matches there is nothing new to aggregate and rebuilding would
    zero a user whose collection simply returned empty, so this is skipped.
    """
    if not stats_cc_is_primary() or not match_stats:
        return
    recompute_user_full_stats_info_from_matches(user_info, match_stats[0].r6_tracker_user_uuid)


async def _statscc_reports_live_score(record: dict[str, Any]) -> bool:
    """True while stats.cc is streaming the score of this GIF's match (it will post the final itself)."""
    pending = await data_access_get_pending_match_start_gif_message(record["guild_id"], record["voice_channel_id"])
    return (
        pending is not None
        and int(pending.get("message_id", 0)) == record["message_id"]
        and str(pending.get("last_result_key", "")).startswith("live:")
    )


async def _next_tracker_account(record: dict[str, Any]) -> Optional[UserInfo]:
    """One squad member's R6 Tracker account per poll, rotating so a private/stale profile cannot block it."""
    member_ids: list[int] = record["member_ids"]
    attempts = int(record.get("attempts", 0))
    for offset in range(len(member_ids)):
        user_info = await fetch_user_info_by_user_id(member_ids[(attempts + offset) % len(member_ids)])
        if user_info is not None and user_info.ubisoft_username_active is not None:
            return user_info
    return None


async def _fetch_r6_tracker_for_match_gifs(
    records: list[dict[str, Any]], matches_by_member: dict[int, list[UserFullMatchStats]]
) -> None:
    """Fetch R6 Tracker history for GIFs old enough to be finished that stats.cc is not handling."""
    if tracker_gg_is_used() and tracker_block_remaining_seconds() > 0:
        return  # Do not burn the GIFs' attempts while every request would be refused
    now = datetime.now(timezone.utc)
    queue: dict[int, UserQueueForStats] = {}
    for record in records:
        age = now - datetime.fromisoformat(record["started_at"])
        if age < MATCH_GIF_R6_TRACKER_MIN_AGE or int(record.get("attempts", 0)) >= MATCH_GIF_R6_TRACKER_MAX_ATTEMPTS:
            continue
        if age < MATCH_GIF_STATSCC_PRIORITY and await _statscc_reports_live_score(record):
            continue
        user_info = await _next_tracker_account(record)
        if user_info is None or user_info.id in matches_by_member:
            continue
        queue[user_info.id] = UserQueueForStats(user_info, record["guild_id"], now)
        remaining_seconds = int(MATCH_START_GIF_DELETE_AFTER_SECONDS - age.total_seconds())
        if remaining_seconds > 0:
            data_access_set_match_gif_awaiting_result(
                {**record, "attempts": int(record.get("attempts", 0)) + 1}, remaining_seconds
            )
    if queue:
        for user_matches in await download_full_matches_remembering_ranks(list(queue.values()), force_tracker=True):
            user_id = user_matches.user_request_stats.user_info.id
            matches_by_member.setdefault(user_id, []).extend(user_matches.match_stats)


async def finish_match_gifs_from_r6_tracker(fetched_users: Optional[List[UserWithUserMatchInfo]] = None) -> None:
    """Put the final score on match-start GIFs that stats.cc never finished, using R6 Tracker history.

    stats.cc is optional software; without it the "Match starting... Good luck!" message would never get a
    score. ``fetched_users`` is the normal leave-voice fetch (no extra browser session); the periodic task
    calls this without it and fetches one squad member per waiting GIF.
    """
    records = data_access_list_match_gifs_awaiting_result()
    if not records:
        return
    matches_by_member = _matches_by_member(fetched_users or [])
    if fetched_users is None:
        await _fetch_r6_tracker_for_match_gifs(records, matches_by_member)
    for record in records:
        try:
            match = find_r6_tracker_match_for_gif(
                datetime.fromisoformat(record["started_at"]), record["member_ids"], matches_by_member
            )
            if match is not None:
                await _finish_match_gif_from_r6_tracker(record, match)
        except Exception as exc:  # one message must not block the others
            print_error_log(f"finish_match_gifs_from_r6_tracker: message {record.get('message_id')}: {exc}")


async def _finish_match_gif_from_r6_tracker(record: dict[str, Any], match: UserFullMatchStats) -> None:
    """Replace the match-start GIF with the static final-score summary from an R6 Tracker match."""
    guild_id: int = record["guild_id"]
    voice_channel_id: int = record["voice_channel_id"]
    message_id: int = record["message_id"]
    try:
        guild = await data_access_get_guild(guild_id)
        if guild is None:
            return
        members_for_gif = [m for m in (guild.get_member(uid) for uid in record["member_ids"]) if m is not None]
        if not members_for_gif:
            data_access_clear_match_gif_awaiting_result(message_id)
            return

        result = match_end_result_from_r6_tracker(match)
        wl, _ = match_result_final_plain_summary(result, spaced_hyphen=False)
        media_bytes = await generate_match_end_static_summary(members_for_gif, result)
        if not media_bytes:
            return
        message = await data_access_get_message_for_update(guild_id, record["text_channel_id"], message_id)
        if message is None:
            data_access_clear_match_gif_awaiting_result(message_id)
            return
        # The awaits above give stats.cc a window to finish this same message first; its result stands.
        if await data_access_get_match_gif_awaiting_result(message_id) is None:
            print_log(f"_finish_match_gif_from_r6_tracker: message {message_id} was finished by stats.cc; skipping.")
            return

        new_content = f"🎮 Match starting in <#{voice_channel_id}>! Good luck!\n**{wl}**"
        if result.map_name:
            new_content += f" · {result.map_name}"
        attachment = discord.File(fp=io.BytesIO(media_bytes), filename="match_result.png", description=wl[:1024])
        await message.edit(content=new_content, attachments=[attachment])
        data_access_clear_match_gif_awaiting_result(message_id)
        pending = await data_access_get_pending_match_start_gif_message(guild_id, voice_channel_id)
        if pending is not None and int(pending.get("message_id", 0)) == message_id:
            # Stop stats.cc from later treating this finished message as the squad's live match.
            data_access_clear_pending_match_start_gif_message(guild_id, voice_channel_id)
        print_log(
            f"_finish_match_gif_from_r6_tracker: finished match message {message_id} with {wl} "
            f"(R6 Tracker match {match.match_uuid}) in guild {guild_id}"
        )
    except MessageUnavailableError as exc:
        # Keep the awaiting-result record: Discord being unreachable is not proof
        # the message was deleted, and the next poll must be able to finish it.
        print_warning_log(f"_finish_match_gif_from_r6_tracker: {exc}")
    except discord.NotFound:
        data_access_clear_match_gif_awaiting_result(message_id)
    except discord.HTTPException as exc:
        print_warning_log(f"_finish_match_gif_from_r6_tracker: HTTP error: {exc}")


async def delete_expired_match_start_gifs() -> None:
    """Delete GIFs whose deadline passed while the process was down.

    discord.py's ``delete_after`` is an in-process asyncio task; a restart loses
    it and the match-start GIF would otherwise stay in the channel forever.
    """
    for record in data_access_list_due_match_gif_cleanups():
        message_id = int(record["message_id"])
        try:
            message = await data_access_get_message_for_update(
                int(record["guild_id"]), int(record["channel_id"]), message_id
            )
            await message.delete()
        except MessageUnavailableError as exc:
            print_warning_log(f"delete_expired_match_start_gifs: {exc}")
            continue
        except discord.NotFound:
            pass
        except (discord.HTTPException, KeyError, TypeError, ValueError) as exc:
            print_warning_log(f"delete_expired_match_start_gifs: could not delete {message_id}: {exc}")
            continue
        data_access_clear_match_gif_cleanup(message_id)


async def reconcile_pending_tribemarkets(
    fetched_users: list[UserWithUserMatchInfo] | None = None,
) -> None:
    """Resolve markets whose Stats.cc final event was never observed.

    ``fetched_users`` is the result of the normal delayed session fetch, so the
    common leave-voice path does not open a second browser session.  Scheduled
    recovery calls this function without that argument; it fetches only the
    accounts belonging to still-pending markets.  R6 Tracker scraping is
    already isolated in ``download_full_matches_async`` (``asyncio.to_thread``)
    and must never run directly on the Discord event loop.
    """
    if not TRIBEMARKETS_ENABLED:
        return
    pending_markets = list_pending_markets()
    if not pending_markets:
        return

    matches_by_member: dict[int, list[UserFullMatchStats]] = {}
    if fetched_users:
        for user_matches in fetched_users:
            user_id = user_matches.user_request_stats.user_info.id
            matches_by_member.setdefault(user_id, []).extend(user_matches.match_stats)

    missing_ids = {
        member_id
        for pending in pending_markets
        for member_id in pending.member_ids
        if member_id not in matches_by_member
    }
    if missing_ids:
        fetch_queue: list[UserQueueForStats] = []
        for member_id in missing_ids:
            user_info = await fetch_user_info_by_user_id(member_id)
            if user_info is not None and user_info.ubisoft_username_active is not None:
                fetch_queue.append(UserQueueForStats(user_info, 0, datetime.now(timezone.utc)))
        if fetch_queue:
            fetched = await download_full_matches_remembering_ranks(fetch_queue, force_tracker=True)
            for user_matches in fetched:
                user_id = user_matches.user_request_stats.user_info.id
                matches_by_member.setdefault(user_id, []).extend(user_matches.match_stats)

    client = TribeMarketsClient()
    for pending in pending_markets:
        try:
            # A result was already submitted (by the live Stats.cc path or a prior
            # R6 Tracker reconciliation) and is only waiting out TribeMarkets'
            # 120-minute challenge window. Just poll for the settled recap - never
            # re-run the R6 Tracker scrape or overwrite the recorded evidence - and
            # only mark it resolved once that recap has reached Discord.
            if pending.resolution_source in ("stats.cc", "r6_tracker") and pending.market.get("result_submitted"):
                market = MatchMarket.from_dict(pending.market)
                summary = await client.get_result_summary(market)
                if summary is None:
                    mark_attempted_market(pending.market_id)
                    continue
                market.settlement_complete = True
                await _post_tribemarkets_vote_message_update(pending, market, summary=summary, provisional_text="")
                mark_reconciled_market(
                    pending.market_id,
                    match_uuid=pending.match_uuid,
                    map_name=pending.map_name or "Unknown",
                    resolution_source=pending.resolution_source,
                    status="matched",
                    market=market.as_dict(),
                )
                mark_market_resolved(pending.market_id)
                print_log(
                    f"reconcile_pending_tribemarkets: settled {pending.resolution_source} market "
                    f"{pending.market_id} and posted the result recap to Discord."
                )
                continue
            # reconcile_match also enforces MINIMUM_MARKET_AGE, but pre-checking here
            # lets a too-young market skip without burning a retry attempt (a plain
            # `continue`, not mark_attempted_market), so it is retried unpenalised.
            market_age = datetime.now(timezone.utc) - pending.started_at
            if market_age < MINIMUM_MARKET_AGE:
                print_log(
                    f"reconcile_pending_tribemarkets: deferred R6 Tracker fallback for market "
                    f"{pending.market_id}; age is {market_age.total_seconds():.0f}s, below the 10-minute safety gate."
                )
                continue
            result = reconcile_match(
                started_at=pending.started_at,
                member_ids=pending.member_ids,
                matches_by_member=matches_by_member,
            )
            if result is None:
                print_log(
                    f"reconcile_pending_tribemarkets: no confident R6 Tracker result for market "
                    f"{pending.market_id} (participants={len(pending.member_ids)})."
                )
                mark_attempted_market(pending.market_id)
                continue

            if match_uuid_already_assigned(result.match_uuid, exclude_market_id=pending.market_id):
                print_log(
                    f"reconcile_pending_tribemarkets: rejected match UUID {result.match_uuid} for market "
                    f"{pending.market_id}; UUID is already assigned to another market."
                )
                mark_attempted_market(pending.market_id)
                continue
            print_log(
                f"reconcile_pending_tribemarkets: accepted R6 Tracker match {result.match_uuid} for market "
                f"{pending.market_id}; confidence={result.confidence}, participants={result.participant_count}, "
                f"match_started={result.started_at.isoformat()}."
            )

            market = MatchMarket.from_dict(pending.market)
            enriched_title = build_market_title(pending.started_at, result.map_name, pending.member_names)
            await client.update_market_title(market, title=enriched_title)
            market.title = enriched_title
            market.vote_closed = await client.close_market(market)
            if not market.vote_closed:
                mark_attempted_market(pending.market_id)
                continue

            market.result_submitted = await client.submit_result(
                market,
                won=result.won,
                score=result.score or "unknown",
                map_name=result.map_name,
                member_names=list(pending.member_names),
                occurred_at=result.started_at,
                resolution_source="r6_tracker",
                match_uuid=result.match_uuid,
            )
            if not market.result_submitted:
                mark_reconciled_market(
                    pending.market_id,
                    match_uuid=result.match_uuid,
                    map_name=result.map_name,
                    resolution_source="r6_tracker",
                    status="matched",
                    market=market.as_dict(),
                )
                continue

            summary = await client.get_result_summary(market)
            market.settlement_complete = summary is not None
            await _post_tribemarkets_vote_message_update(
                pending,
                market,
                summary=summary,
                provisional_text=(
                    f"✅ Result recorded later from R6 Tracker: the squad "
                    f"{'won' if result.won else 'lost'} ({result.map_name}). "
                    f"Settlement is still being confirmed.\n{market.share_url}"
                ),
            )
            mark_reconciled_market(
                pending.market_id,
                match_uuid=result.match_uuid,
                map_name=result.map_name,
                resolution_source="r6_tracker",
                status="matched",
                market=market.as_dict(),
            )
            # Usually the challenge window is still open here, so the settled recap
            # is posted later by the poll-only branch above. Resolve now only if it
            # somehow already settled.
            if summary is not None:
                mark_market_resolved(pending.market_id)
        except Exception as exc:  # one market must not block the others
            mark_attempted_market(pending.market_id)
            print_warning_log(f"reconcile_pending_tribemarkets: failed market {pending.market_id}: {exc}")


async def send_session_stats_to_queue(member: discord.Member, guild_id: int) -> None:
    """
    Get the statistic of a user and add the request into a queue
    """

    if member.bot:
        return  # Ignore bot

    channel_id = await data_access_get_gaming_session_text_channel_id(guild_id)
    if channel_id is None:
        print_warning_log(f"send_session_stats_to_queue: Text channel not set for guild {guild_id}. Skipping.")
        return

    member_id = member.id
    member_name = member.display_name

    # Only perform the action if it wasn't done in the last hour
    current_time = datetime.now(timezone.utc)
    last_activity = await data_access_get_gaming_session_last_activity(member_id, guild_id)
    # Only shows the stats once per hour per user maximum
    if last_activity is not None and last_activity > current_time - timedelta(hours=1):
        print_log(f"User {member_name} already has stats in the last hour")
        return

    # Get the user ubisoft name
    user_info = await fetch_user_info_by_user_id(member_id)
    if user_info is None or user_info.ubisoft_username_active is None:
        print_log(f"User {member_name} has no active Ubisoft account set")
        return

    # Queue the request to get the user stats with the time which allows to delay the
    # transmission of about 5 minutes to avoid missing the last match
    user = UserQueueForStats(user_info, guild_id, current_time)
    await data_access_add_list_member_stats(user)
    print_log(f"User {member_name} added to the queue to get the stats")


async def post_queued_user_stats(check_time_delay: bool = True) -> None:
    """
    Get the stats for all the users in the queue and post it
    The function relies on opening a browser once and get all the users
    from the queue to get their stats at the same time
    """
    # Get all the user waiting even if it's not the time yet (might just got added but the task kicked in)
    list_users: Optional[List[UserQueueForStats]] = await data_access_get_list_member_stats()
    list_users = list_users if list_users is not None else []  # Avoid None
    # print_log(f"post_queued_user_stats: {len(list_users)} users in the queue before delta time")

    if check_time_delay:
        # Filter the list for only user who it's been at least 2 minutes since added to the queue
        # This is to avoid getting the stats too early and miss the last match
        current_time = datetime.now(timezone.utc)
        delta = current_time - timedelta(minutes=2)
        users = [
            user_in_list for user_in_list in list_users if user_in_list.time_queue < delta
        ]  # Keep user that has been there for -infinity to -2 minutes

        if len(users) == 0:
            # print_log("post_queued_user_stats: 0 user in the queue after delta time")
            return
        # print_log(f"post_queued_user_stats: {len(users)} users in the queue after delta time")
    else:
        users = list_users

    if len(users) == 0:
        return

    if tracker_gg_is_used() and (tracker_block_remaining_seconds() > 0 or is_browser_busy()):
        # Keep everyone queued without burning their attempts; they are posted once the block
        # lifts or the long daily collection releases the browser. stats.cc needs neither.
        return

    # Accumulate all the stats for all the users before posting them
    all_users_matches = await download_full_matches_remembering_ranks(users)

    # Post to the channel the stats for the users who disconnected
    for user_stats in all_users_matches:
        # Persist the data into the database
        try:
            insert_if_nonexistant_full_match_info(user_stats.user_request_stats.user_info, user_stats.match_stats)
            data_access_mark_r6tracker_matches_fetched(
                user_stats.user_request_stats.user_info.id, R6_TRACKER_FETCH_MEMORY_SECONDS
            )
            _rebuild_user_stats_from_matches(user_stats.user_request_stats.user_info, user_stats.match_stats)
        except Exception as e:
            print_error_log(f"post_queued_user_stats: Error persisting the data: {e}")
    try:
        # Reuse the just-fetched match history to finish match-start GIFs stats.cc never scored.
        await finish_match_gifs_from_r6_tracker(all_users_matches)
    except Exception as e:
        print_error_log(f"post_queued_user_stats: Error finishing match GIFs from R6 Tracker: {e}")
    try:
        # Reuse the just-fetched match history for delayed market resolution.
        # This keeps the normal leave-voice path to one R6 Tracker fetch.
        await reconcile_pending_tribemarkets(all_users_matches)
    except Exception as e:
        print_error_log(f"post_queued_user_stats: Error reconciling TribeMarkets: {e}")
    try:
        # Send the stats to the channel
        await send_channel_list_stats(all_users_matches)
    except Exception as e:
        print_error_log(f"post_queued_user_stats: Error sending the stats: {e}")

    # Anyone from this batch still in the queue failed (download or send): count the
    # attempt and drop users that keep failing so they cannot clog the queue forever
    await data_access_increment_member_stats_attempts(users, MAX_STATS_QUEUE_ATTEMPTS)


async def send_channel_list_stats(users_stats: List[UserWithUserMatchInfo]) -> None:
    """Post on the channel all the stats"""
    current_time = datetime.now(timezone.utc)
    last_hour = STATS_HOURS_WINDOW_IN_PAST
    time_past = current_time - timedelta(hours=last_hour)
    for user_stats in users_stats:
        user_info = user_stats.user_request_stats.user_info
        member_id = user_info.id
        guild_id = user_stats.user_request_stats.guild_id
        if user_info.ubisoft_username_active is None:
            print_log(f"send_channel_list_stats: User {user_info.display_name} has no active Ubisoft account set")
            await data_acess_remove_list_member_stats(user_stats.user_request_stats)
            continue
        if user_stats.account_not_found:
            # Deterministic failure (the username itself does not exist on tracker.gg): retrying
            # on later cycles cannot help, so notify the member once now instead of retrying.
            print_log(
                f"send_channel_list_stats: Ubisoft account '{user_info.ubisoft_username_active}' for "
                f"{user_info.display_name} not found on tracker.gg. Notifying the member."
            )
            await data_acess_remove_list_member_stats(user_stats.user_request_stats)
            channel_id = await data_access_get_gaming_session_text_channel_id(guild_id)
            if channel_id is None:
                print_warning_log(f"send_channel_list_stats: Text channel not set for guild {guild_id}. Skipping.")
                continue
            channel = await data_access_get_channel(channel_id)
            if channel is None:
                print_warning_log(f"send_channel_list_stats: Text channel not found for guild {guild_id}. Skipping.")
                continue
            member = await data_access_get_member(guild_id, member_id)
            if member is None:
                print_error_log(f"send_channel_list_stats: Member {member_id} not found in guild {guild_id}")
                continue
            try:
                await channel.send(
                    content=get_gaming_session_account_not_found_message(member, user_info.ubisoft_username_active)
                )
            except Exception as e:
                print_error_log(f"send_channel_list_stats: Error notifying account not found: {e}")
            continue
        try:
            aggregation: Optional[UserMatchInfoSessionAggregate] = get_user_gaming_session_stats(
                user_info.ubisoft_username_active, time_past, user_stats.match_stats
            )
            if aggregation is None:
                print_log(
                    f"""send_channel_list_stats: User {user_info.display_name} has no stats to show in the last {last_hour} hours. Overall stats found {len(users_stats)}"""
                )
                await data_acess_remove_list_member_stats(user_stats.user_request_stats)
                continue  # Skip to the next user

            channel_id = await data_access_get_gaming_session_text_channel_id(guild_id)
            if channel_id is None:
                print_warning_log(f"send_channel_list_stats: Text channel not set for guild {guild_id}. Skipping.")
                await data_acess_remove_list_member_stats(user_stats.user_request_stats)
                continue
            channel = await data_access_get_channel(channel_id)
            if channel is None:
                print_warning_log(f"send_channel_list_stats: Text channel not found for guild {guild_id}. Skipping.")
                await data_acess_remove_list_member_stats(user_stats.user_request_stats)
                continue
            member = await data_access_get_member(guild_id, member_id)
            if member is None:
                print_error_log(f"send_channel_list_stats: Member {member_id} not found in guild {guild_id}")
                await data_acess_remove_list_member_stats(user_stats.user_request_stats)
                continue  # Skip to the next user
            # We never sent the message, so we send it, add the reactions and save it in the cache
            embed_msg = get_gaming_session_user_embed_message(member, user_info, aggregation, last_hour)
        except Exception as e:
            # Keep the user in the queue: the next cycle retries and the attempt counter
            # bounds how many times a failing user is retried
            print_error_log(f"send_channel_list_stats: Error computing user stats: {e}")
            continue
        try:
            await channel.send(content="", embed=embed_msg)
            # Remove from the queue only after the message is delivered so a failed
            # send stays queued and is retried on the next cycle
            await data_acess_remove_list_member_stats(user_stats.user_request_stats)
            await data_access_set_gaming_session_last_activity(member_id, guild_id, current_time)
        except Exception as e:
            print_error_log(f"send_channel_list_stats: Error sending the user stats: {e}")
            continue  # Skip to the next user


def get_gaming_session_account_not_found_message(member: discord.Member, ubisoft_username: str) -> str:
    """Message asking a member to fix their Ubisoft username after tracker.gg reported it does not exist."""
    return (
        f"{member.mention} I could not fetch your stats: tracker.gg has no player named `{ubisoft_username}`. "
        "This usually means your Ubisoft account was renamed and the username saved for you is out of date.\n\n"
        f"To fix it, run one of these:\n"
        f"- **/{COMMAND_ACTIVE_RANK_USER_ACCOUNT}** `ubisoft_connect_name:<your current Ubisoft username>` - "
        "just updates the Ubisoft account used to fetch your match stats and rank, without touching anything else.\n"
        f"- **/{COMMAND_INIT_USER}** - redoes your whole profile setup (timezone, active account, and max rank "
        "account); use this if you haven't set up your profile in a while."
    )


def get_gaming_session_user_embed_message(
    member: discord.Member, user_info: UserInfo, aggregation: UserMatchInfoSessionAggregate, last_hour: int
) -> discord.Embed:
    """Create the stats message"""
    title = f"{member.display_name} Stats"
    embed = discord.Embed(
        title=title,
        description=f"""{member.mention} ({user_info.ubisoft_username_active}) played {aggregation.match_count} matches: {aggregation.match_win_count} wins and {aggregation.match_loss_count} losses.""",
        color=get_color_for_rank(member),
        timestamp=datetime.now(),
        url=get_url_user_profile_main(aggregation.ubisoft_username_active),
    )

    # Get the list of kill_death into a string with comma separated
    str_kda = "\n".join(
        f"""Match #{i+1} - {'won 🏆' if match.has_win else 'lose ☠'} - {match.map_name}: {match.kill_count}/{match.death_count}/{match.assist_count}"""
        for i, match in enumerate(reversed(aggregation.matches_recent))
    )
    if member.avatar is not None:
        embed.set_thumbnail(url=member.avatar.url)

    embed.add_field(name="Starting Pts", value=aggregation.started_rank_points, inline=True)
    diff = (
        "+" + str(aggregation.total_gained_points) + " ⭐"
        if aggregation.total_gained_points > 0
        else str(aggregation.total_gained_points)
    )
    embed.add_field(name="Ending Pts", value=f"{aggregation.ended_rank_points}", inline=True)
    embed.add_field(name="Pts Variation", value=diff, inline=True)
    embed.add_field(name="Kills", value=aggregation.total_kill_count, inline=True)
    embed.add_field(name="Deaths", value=aggregation.total_death_count, inline=True)
    embed.add_field(name="Assists", value=aggregation.total_assist_count, inline=True)
    embed.add_field(name="TK", value=aggregation.total_tk_count, inline=True)
    embed.add_field(name="3k round", value=add_star_if_above_value(aggregation.total_round_with_3k), inline=True)
    embed.add_field(name="4k round", value=add_star_if_above_value(aggregation.total_round_with_4k), inline=True)
    embed.add_field(
        name="Ace (5k) round", value=add_star_if_above_value(aggregation.total_round_with_aces), inline=True
    )
    embed.add_field(
        name="Clutch Wins", value=add_star_if_above_value(aggregation.total_clutches_win_count), inline=True
    )
    embed.add_field(name="Clutch Loss", value=aggregation.total_clutches_loss_count, inline=True)
    embed.add_field(name="First Kill", value=aggregation.total_first_kill_count, inline=True)
    embed.add_field(name="First Death", value=aggregation.total_first_death_count, inline=True)
    embed.add_field(name="Kill/Death/Asssist Per Match", value=str_kda, inline=False)
    embed.set_footer(text=f"Your stats for the last {last_hour} hours")
    return embed


def add_star_if_above_value(value: int, threshold: int = 0) -> str:
    """Add a star if the value is above the threshold"""
    return f"{value}{'⭐' if value > threshold else ''}"


async def send_automatic_lfg_message(bot: MyBot, guild_id: int, voice_channel_id: int) -> None:
    """
    Send a message to the main text channel about looking for group to play
    """

    dict_users: Mapping[int, ActivityTransition] = await data_access_get_voice_user_list(guild_id, voice_channel_id)
    if dict_users is None:
        # No user, nothing to do
        return

    # Get the text channel to send the message
    text_channel_main_siege_id = await data_access_get_main_text_channel_id(guild_id)
    if text_channel_main_siege_id is None:
        print_warning_log(
            f"send_automatic_lfg_message: Main Siege text channel id not set for guild id {guild_id}. Skipping."
        )
        return
    channel = await data_access_get_channel(text_channel_main_siege_id)
    if not channel:
        print_warning_log(
            f"send_automatic_lfg_message: Main Siege text channel not found for guild id {guild_id}. Skipping."
        )
        return

    # Commented because the dict_users might not have all users since the activity is optional in Discord. Better do the rule about the user count using the vc_channel.members (we sdo it below)
    # Check the number of users in the voice channel
    # user_count = len(dict_users)
    # if user_count == 0 or user_count >= 5:
    #     # No user or too many users, nothing to do
    #     # print_log(
    #     #     f"""send_automatic_lfg_message: User count {user_count} in guild id {guild_id} for voice channel {voice_channel_id}. Skipping."""
    #     # )
    #     return

    current_time = datetime.now(timezone.utc)
    last_message_time: Optional[datetime] = await data_access_get_last_bot_message_in_main_text_channel(
        guild_id, voice_channel_id
    )

    if last_message_time is not None:
        delta = current_time - last_message_time
        # To avoid spamming, we allow only one message every x minutes maximum
        if delta < timedelta(minutes=15):
            return

    # Get current voice channel information
    vc_channel = await data_access_get_channel(voice_channel_id)
    if vc_channel is None:
        print_warning_log(
            f"""send_automatic_lfg_message: Voice channel {voice_channel_id} not found for guild id {guild_id} . Skipping."""
        )
        return
    # Redundant check since we checked with the data_access_get_voice_user_list but we want to be sure
    human_members = [member for member in vc_channel.members if not member.bot]
    user_count_vc = len(human_members)
    if user_count_vc == 0 or user_count_vc >= 5:
        # print_log(
        #     f"send_automatic_lfg_message: {user_count_vc} users in the voice channel, no need to send the message."
        # )
        return
    needed_user = 5 - user_count_vc
    # At this point, we have 1 to 4 users in the voice channel, we still miss few to get 5
    try:
        pending_events = await data_access_get_voice_pending_events(guild_id, voice_channel_id)
        aggregation = get_aggregation_all_activities(merge_pending_activity_transitions(dict_users, pending_events))
        print_log(
            f"""send_automatic_lfg_message: count_in_menu {aggregation.count_in_menu}, game_not_started {aggregation.game_not_started}, user_leaving {aggregation.user_leaving}, warming_up {aggregation.warming_up}, done_warming_up {aggregation.done_warming_up_waiting_in_menu}, done_match_waiting_in_menu {aggregation.done_match_waiting_in_menu}, playing_rank {aggregation.playing_rank}, playing_standard {aggregation.playing_standard} for voice channel {voice_channel_id}"""
        )
        ready_to_play = aggregation.done_match_waiting_in_menu + aggregation.done_warming_up_waiting_in_menu
        already_playing = aggregation.playing_rank + aggregation.playing_standard
        if ready_to_play > 0 and ready_to_play > already_playing:
            list_users = get_lfg_user_mentions(bot, human_members, guild_id)
            rank_roles = get_lfg_compatible_rank_roles(vc_channel.guild, human_members)
            rank_mentions = get_lfg_rank_role_mentions(vc_channel.guild, human_members)
            lfg_message = format_lfg_message(
                list_users,
                rank_mentions,
                needed_user,
                f"<#{voice_channel_id}>",
                len(human_members),
            )
            print_log(lfg_message)
            await channel.send(
                lfg_message,
                allowed_mentions=get_lfg_allowed_mentions(rank_roles),
            )
            data_access_set_last_bot_message_in_main_text_channel(guild_id, voice_channel_id, current_time)
    except Exception as e:
        print_error_log(f"send_automatic_lfg_message: Error sending the message: {e}")
        return


async def get_currently_connected_user_ids(bot: MyBot) -> set[int]:
    """
    Get the user IDs of all users currently connected to voice channels across all guilds.
    Returns a set of Discord user IDs.
    """
    connected_user_ids = set()

    for guild in bot.guilds:
        voice_channel_ids = await data_access_get_guild_voice_channel_ids(guild.id)
        if voice_channel_ids is None:
            continue

        for voice_channel_id in voice_channel_ids:
            voice_channel = await data_access_get_channel(voice_channel_id)
            if voice_channel is None:
                continue

            for member in voice_channel.members:
                if not member.bot:  # Exclude bots
                    connected_user_ids.add(member.id)

    return connected_user_ids


async def persist_siege_matches_cross_guilds(
    from_time: datetime, to_time: datetime, bot: Optional[MyBot] = None, skip_recently_fetched: bool = False
) -> None:
    """
    Fetch and persist the matches between two dates for users who were active.
    If bot is provided, also includes users currently connected to voice channels.
    With skip_recently_fetched, users whose matches were persisted in the last
    R6_TRACKER_FETCH_MEMORY_SECONDS (usually when they left voice) are not fetched again.
    """
    # Get the list of users who were active between the time
    users: List[UserInfo] = get_active_user_info(from_time, to_time)
    user_ids_from_activity = {user.id for user in users}

    # If bot is provided, also include currently-connected users
    if bot is not None:
        connected_user_ids = await get_currently_connected_user_ids(bot)
        print_log(
            f"persist_siege_matches_cross_guilds: Found {len(connected_user_ids)} users currently connected to voice"
        )

        # Get UserInfo for connected users who aren't already in the activity list
        new_user_ids = connected_user_ids - user_ids_from_activity
        if new_user_ids:
            for user_id in new_user_ids:
                user_info = await fetch_user_info_by_user_id(user_id)
                if user_info is not None and user_info.ubisoft_username_active is not None:
                    users.append(user_info)
            print_log(
                f"persist_siege_matches_cross_guilds: Added {len(new_user_ids)} currently-connected users to the list"
            )

    # Log all users we found active
    print_log(
        f"persist_siege_matches_cross_guilds: Found {len(users)} total users (activity + connected) between {from_time} and {to_time}"
    )
    if skip_recently_fetched:
        users = [user for user in users if not await data_access_were_r6tracker_matches_fetched(user.id)]
        print_log(f"persist_siege_matches_cross_guilds: {len(users)} users not fetched recently")
    print_log(f"persist_siege_matches_cross_guilds: Users: {[user.display_name for user in users]}")
    if len(users) == 0:
        return
    users_stats: List[UserQueueForStats] = [UserQueueForStats(user, 0, from_time) for user in users]
    # Before the loop, start the browser and do a request to the R6 tracker to get the cookies
    # Then, in the loop, use the cookies to get the stats using the API
    all_users_matches = await download_full_matches_remembering_ranks(users_stats)

    # Persist the match info in the database
    # Persist the r6 tracker UUID in the user profile table if available

    # Use the matches that we downloaded
    for user_and_matches in all_users_matches:
        # Save the matches in the database
        user_info = user_and_matches.user_request_stats.user_info
        match_stats = user_and_matches.match_stats
        try:
            insert_if_nonexistant_full_match_info(user_info, match_stats)
            data_access_mark_r6tracker_matches_fetched(user_info.id, R6_TRACKER_FETCH_MEMORY_SECONDS)
            _rebuild_user_stats_from_matches(user_info, match_stats)
        except Exception as e:
            print_error_log(f"persist_siege_matches_cross_guilds: Error saving the match info: {e}")
            continue

        # Add r6 tracker UUID to the user profile table if available
        if user_info.r6_tracker_active_id is None and len(match_stats) > 0:
            # Update user with the R6 tracker if if it wasn't available before
            r6_id = match_stats[0].r6_tracker_user_uuid
            data_access_set_r6_tracker_id(user_info.id, r6_id)


async def get_active_user_info_with_connected_voice(
    from_time: datetime,
    to_time: datetime,
    bot: Optional[MyBot] = None,
) -> List[UserInfo]:
    """Return recently active users, optionally including users currently connected to configured voice channels."""
    users: List[UserInfo] = get_active_user_info(from_time, to_time)
    user_ids_from_activity = {user.id for user in users}

    if bot is None:
        return users

    connected_user_ids = await get_currently_connected_user_ids(bot)
    new_user_ids = connected_user_ids - user_ids_from_activity
    for user_id in new_user_ids:
        user_info = await fetch_user_info_by_user_id(user_id)
        if user_info is not None and user_info.ubisoft_username_active is not None:
            users.append(user_info)
    return users


async def refresh_current_rank_roles_cross_guilds(  # pylint: disable=too-many-arguments
    from_time: datetime,
    to_time: datetime,
    bot: MyBot,
    guild: Optional[discord.Guild] = None,
    include_connected_voice: bool = True,
    fetch_missing_ranks: bool = True,
) -> RankRefreshSummary:
    """
    Refresh current-season rank roles for users who played, optionally including users in voice.
    Without fetch_missing_ranks, only users whose rank is already known (from a recent match
    download) are refreshed: anyone else has not played ranked since, so their rank is unchanged.
    """
    users = await get_active_user_info_with_connected_voice(
        from_time,
        to_time,
        bot if include_connected_voice else None,
    )
    if not fetch_missing_ranks:
        users = [
            user
            for user in users
            if user.ubisoft_username_active is not None
            and await data_access_has_cached_r6tracker_current_season_rank(user.ubisoft_username_active)
        ]
    print_log(f"refresh_current_rank_roles_cross_guilds: Refreshing rank roles for {len(users)} users")

    summary = RankRefreshSummary(candidates=len(users))
    guilds_to_refresh = [guild] if guild is not None else bot.guilds

    # Warm the rank cache with one browser session for everyone instead of one
    # browser per user, which starves the stats queue of the shared browser lock
    await data_access_prefetch_r6tracker_current_season_ranks(
        [user.ubisoft_username_active for user in users if user.ubisoft_username_active is not None]
    )

    current_ranks: dict[int, tuple[str, int]] = {}
    for user_info in users:
        if user_info.ubisoft_username_active is None:
            summary.skipped_no_account += 1
            continue
        try:
            current_ranks[user_info.id] = await fetch_current_season_rank_for_account(
                user_info.ubisoft_username_active,
                force_fetch=False,
            )
        except Exception as e:
            print_error_log(
                f"refresh_current_rank_roles_cross_guilds: Error fetching current rank for {user_info.display_name}: {e}"
            )
            summary.failed += 1

    # Legend Division is a separate top ladder that Tracker and our ranked match
    # rows report as Champion. Only Champion+ players can enter it, so ask
    # stats.cc for those accounts; the profile's legend_season_records is the
    # authority (present only while the player is Legend). This both promotes
    # new Legend players and allows a real Legend -> Champion drop.
    verified_with_statscc: set[int] = set()
    if stats_cc_is_primary():
        accounts_to_verify = [
            user_info.ubisoft_username_active
            for user_info in users
            if user_info.id in current_ranks
            and user_info.ubisoft_username_active is not None
            and resolve_rank_role_name(current_ranks[user_info.id][0]) == "Champion"
        ]
        statscc_ranks = await fetch_statscc_current_season_ranks(accounts_to_verify)
        for user_info in users:
            if user_info.ubisoft_username_active is None:
                continue
            verified_rank = statscc_ranks.get(user_info.ubisoft_username_active)
            if verified_rank is not None:
                current_ranks[user_info.id] = verified_rank
                verified_with_statscc.add(user_info.id)

    for user_info in users:
        if user_info.id not in current_ranks:
            continue
        current_rank, _ = current_ranks[user_info.id]
        found_member = False
        for target_guild in guilds_to_refresh:
            member = target_guild.get_member(user_info.id)
            if member is None:
                continue
            found_member = True
            old_rank = get_user_rank_siege(member)
            new_rank = resolve_rank_role_name(current_rank)
            try:
                if user_info.id in verified_with_statscc:
                    applied = await set_member_role_from_current_rank(
                        target_guild, member, current_rank, allow_legend_demotion=True
                    )
                else:
                    applied = await set_member_role_from_current_rank(target_guild, member, current_rank)
                if applied:
                    summary.updated += 1
                    if old_rank != new_rank:
                        summary.changes.append(
                            RankRoleChange(
                                guild_id=target_guild.id,
                                guild_name=target_guild.name,
                                user_id=member.id,
                                display_name=member.display_name,
                                member_mention=member.mention,
                                old_rank=old_rank,
                                new_rank=new_rank,
                            )
                        )
                else:
                    summary.failed += 1
            except Exception as e:
                print_error_log(
                    f"refresh_current_rank_roles_cross_guilds: Error refreshing {user_info.display_name} in {target_guild.name}: {e}"
                )
                summary.failed += 1
        if not found_member:
            summary.skipped_not_in_guild += 1
    await post_rank_change_notifications(bot, summary)
    return summary


async def post_rank_change_notifications(bot: MyBot, summary: RankRefreshSummary) -> None:
    """Post rank change announcements to the configured main Siege/LFG channel for each guild."""
    if len(summary.changes) == 0:
        return

    changes_by_guild: dict[int, list[RankRoleChange]] = {}
    guild_names: dict[int, str] = {}
    for change in summary.changes:
        changes_by_guild.setdefault(change.guild_id, []).append(change)
        guild_names[change.guild_id] = change.guild_name

    for guild_id, changes in changes_by_guild.items():
        channel_id = await data_access_get_main_text_channel_id(guild_id)
        if channel_id is None:
            print_warning_log(
                f"post_rank_change_notifications: Main Siege text channel id not set for guild {guild_names[guild_id]}. Skipping."
            )
            continue

        channel = await data_access_get_channel(channel_id)
        if channel is None:
            print_warning_log(
                f"post_rank_change_notifications: Main Siege text channel {channel_id} not found for guild {guild_names[guild_id]}. Skipping."
            )
            continue

        guild_emoji = bot.guild_emoji.get(guild_id, {})
        lines = [
            f"{change.member_mention}: "
            f"{get_guild_rank_emoji(guild_emoji, change.old_rank)} {change.old_rank} -> "
            f"{get_guild_rank_emoji(guild_emoji, change.new_rank)} {change.new_rank}"
            for change in changes[:20]
        ]
        if len(changes) > 20:
            lines.append(f"...and {len(changes) - 20} more rank change(s).")

        try:
            await channel.send(
                "Rank changes from active player refresh:\n" + "\n".join(lines),
                allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=False),
            )
        except Exception as e:
            print_error_log(
                f"post_rank_change_notifications: Error sending rank changes for guild {guild_names[guild_id]}: {e}"
            )


async def persist_matches_and_refresh_rank_roles(bot: MyBot, hours: int) -> None:
    """Persist Siege matches and refresh current-season rank roles for the last N hours."""
    now_utc = datetime.now(timezone.utc)
    begin_time = now_utc - timedelta(hours=hours)
    await persist_siege_matches_cross_guilds(begin_time, now_utc, bot, skip_recently_fetched=True)
    await refresh_current_rank_roles_cross_guilds(begin_time, now_utc, bot, fetch_missing_ranks=False)


async def fetch_and_persist_operator_stats(users: List[UserInfo]) -> None:
    """
    Fetch and persist operator statistics for all active users.
    Uses BrowserContextManager to fetch data with proper cookies and rate limiting.

    Args:
        users: List of UserInfo objects with r6_tracker_active_id
    """
    print_log(f"fetch_and_persist_operator_stats: Starting collection for {len(users)} users")

    # Download operator stats using BrowserContextManager (with built-in rate limiting)
    all_operator_data = await download_operator_stats_for_users_async(users)

    # Parse and store the data
    for user, operator_data in all_operator_data:
        try:
            # Parse the operator stats
            operator_stats = parse_operator_stats_from_json(operator_data, user.id)

            if operator_stats:
                # Store in database
                upsert_operator_stats(operator_stats)
                print_log(
                    f"fetch_and_persist_operator_stats: Saved {len(operator_stats)} operator stats for {user.display_name}"
                )
            else:
                print_log(f"fetch_and_persist_operator_stats: No operator stats found for {user.display_name}")

        except Exception as e:
            print_error_log(f"fetch_and_persist_operator_stats: Error processing stats for {user.display_name}: {e}")
            continue

    print_log(f"fetch_and_persist_operator_stats: Completed collection for {len(all_operator_data)} users")


async def persist_user_full_information_cross_guilds(from_time: datetime, to_time: datetime) -> None:
    """
    Fetch and persist the user full information between two dates
    """

    if stats_cc_is_primary():
        # stats.cc is the match provider: never open the Tracker browser. Rebuild every
        # snapshot from stats.cc match data instead, so players without a recent match
        # do not keep tracker.gg lifetime totals.
        print_log(
            "persist_user_full_information_cross_guilds: Skipping Tracker profile/operator refresh; "
            "rebuilding every snapshot from stats.cc match data"
        )
        recompute_all_user_full_stats_info_from_matches()
        return

    # Get the list of user who were active between the time
    users: List[UserInfo] = get_active_user_info(from_time, to_time)
    users_stats: List[UserQueueForStats] = [UserQueueForStats(user, 0, from_time) for user in users]
    # Before the loop, start the browser and do a request to the R6 tracker to get the cookies
    # Then, in the loop, use the cookies to get the stats using the API
    all_users = await download_full_user_information_async(users_stats)

    # Persist the full user information in the database
    for full_user_stats_info in all_users:
        # Save the matches in the database
        try:
            insert_if_nonexistant_full_user_info(
                full_user_stats_info.user_request_stats.user_info, full_user_stats_info.full_stats
            )
        except Exception as e:
            print_error_log(f"persist_user_full_information_cross_guilds: Error saving the user full stats info: {e}")
            continue

    # Fetch and persist operator statistics for all active users
    print_log("persist_user_full_information_cross_guilds: Starting operator stats collection...")
    await fetch_and_persist_operator_stats(users)


async def move_members_between_voice_channel(
    source_voice_channel: Union[discord.VoiceChannel, discord.StageChannel],
    target_voice_channel: Union[discord.VoiceChannel, discord.StageChannel],
) -> None:
    """
    Move all members from one voice channel to another
    """
    for member in source_voice_channel.members:
        try:
            await member.move_to(target_voice_channel)
            print_log(
                f"Moved member {member.display_name} from {source_voice_channel.name} to channel {target_voice_channel.name}"
            )
            await asyncio.sleep(DELAY_BETWEEN_DISCORD_ACTIONS_SECONDS)
        except Exception as e:
            print_error_log(f"Error moving member {member.display_name}: {e}")


def _members_in_voice_channel(guild: discord.Guild, voice_channel_id: int) -> list[discord.Member]:
    """Return connected members in a voice or stage channel, or empty list if channel is missing or wrong type."""
    ch = guild.get_channel(voice_channel_id)
    if isinstance(ch, (discord.VoiceChannel, discord.StageChannel)):
        return list(ch.members)
    return []


def _results_for_expected_map(
    results: list[StatsCcRankedMatchEndResult], expected_map: str | None
) -> list[StatsCcRankedMatchEndResult]:
    """Drop scores that name a different map than the one this GIF announced.

    stats.cc often omits the map mid-frame, so a missing map is kept. A known
    different map, however, is positive evidence of another match: prod showed a
    teammate's second game overwriting the first game's GIF because everyone in
    the voice channel was treated as being in the same match.
    """
    if not expected_map:
        return results
    normalized = expected_map.strip().casefold()
    return [r for r in results if not r.map_name or r.map_name.strip().casefold() == normalized]


def _choose_match_start_gif_result(
    results: list[StatsCcRankedMatchEndResult],
) -> Optional[StatsCcRankedMatchEndResult]:
    """Choose the squad's stats.cc result to render.

    A decided "Match Ending" reading (``is_match_complete``) wins over any number
    of still-live readings: at match end presence updates arrive staggered over
    several seconds (see statscc.txt) and the majority frequently still shows the
    previous round, which used to leave the GIF stuck on ``LEADING/TRAILING``.
    Among readings at the same completion level we take the most common one, then
    break ties toward a non-win to avoid a false positive victory (the original
    intent of this function, commit cf6e7f8). A premature or stale "Match Ending"
    is already guarded against upstream: ``is_match_complete`` also requires a
    decided score (see ``statscc_ranked_score_is_decided``).
    """
    if not results:
        return None
    counts = Counter(
        (
            r.is_match_complete,
            r.is_tie,
            r.won,
            r.our_score,
            r.their_score,
            r.map_name or "",
        )
        for r in results
    )
    best_key, _ = max(
        counts.items(),
        key=lambda item: (
            item[0][0],  # is_match_complete first: a decided result beats stale live majority
            item[1],  # then squad consensus
            not item[0][2],  # then prefer non-win on ties
            item[0][3] + item[0][4],
        ),
    )
    for result in results:
        key = (
            result.is_match_complete,
            result.is_tie,
            result.won,
            result.our_score,
            result.their_score,
            result.map_name or "",
        )
        if key == best_key:
            return result
    return results[0]


def _decided_result_payload(result: StatsCcRankedMatchEndResult) -> dict[str, Any]:
    """Serialisable snapshot of a decided score, stashed on the pending record."""
    return {
        "our_score": result.our_score,
        "their_score": result.their_score,
        "won": result.won,
        "is_tie": result.is_tie,
        "map_name": result.map_name or "",
    }


def _recover_completed_result_from_pending(
    pending: Mapping[str, Any],
) -> Optional[StatsCcRankedMatchEndResult]:
    """Finalize from the last decided score seen mid-match.

    stats.cc flips ``Match Ending:`` -> ``At the Main Menu`` inside a single
    presence tick (see statscc.txt), so the debounced read almost always misses
    the terminal frame and the "Won 4-1" summary never posts. When every squad
    member has left ranked (``parsed_result is None``) we fall back to the
    decided score captured while the live GIF was still animating. The score is
    re-checked with ``statscc_ranked_score_is_decided`` so a non-terminal
    snapshot (4-3, 3-3) can never settle a match or a TribeMarkets market.
    """
    raw = pending.get("last_decided_result")
    if not isinstance(raw, dict):
        return None
    try:
        our_score = int(raw["our_score"])
        their_score = int(raw["their_score"])
    except (KeyError, TypeError, ValueError):
        return None
    if not statscc_ranked_score_is_decided(our_score, their_score):
        return None
    return StatsCcRankedMatchEndResult(
        won=bool(raw.get("won")),
        our_score=our_score,
        their_score=their_score,
        map_name=(raw.get("map_name") or None),
        is_tie=bool(raw.get("is_tie")),
        is_match_complete=True,
    )


async def send_match_start_gif(
    bot: MyBot,
    guild_id: int,
    voice_channel_id: int,
    started_at: datetime | None = None,
    match_fingerprint: str | None = None,
    match_participant_ids: list[int] | None = None,
) -> bool:
    """
    Generate and send match start GIF to main text channel.

    Args:
        bot: Bot instance
        guild_id: Guild ID
        voice_channel_id: Voice channel ID where the match is starting
    """
    try:
        started_at = started_at or datetime.now(timezone.utc)
        # Get voice channel and members
        vc_channel = await data_access_get_channel(voice_channel_id)
        if not vc_channel or not vc_channel.members:
            print_log(f"send_match_start_gif: No voice channel or members found for channel {voice_channel_id}")
            return False

        # Get text channel
        text_channel_id = await data_access_get_main_text_channel_id(guild_id)
        if text_channel_id is None:
            print_log(f"send_match_start_gif: No main text channel id for guild {guild_id}")
            return False
        text_channel = await data_access_get_channel(text_channel_id)
        if not text_channel:
            print_log(f"send_match_start_gif: No main text channel found for guild {guild_id}")
            return False

        # Generate GIF
        print_log(f"send_match_start_gif: Generating GIF for {len(vc_channel.members)} members in {vc_channel.name}")
        members_for_gif = list(vc_channel.members[:5])
        map_name = next(
            (
                inferred_map
                for member in members_for_gif
                if (inferred_map := infer_map_name(getattr(get_statscc_activity(member), "details", None)))
            ),
            None,
        )
        gif_bytes = await generate_match_start_gif(
            members_for_gif, guild_id, bot.guild_emoji.get(guild_id, {}), map_name=map_name
        )

        if not gif_bytes:
            print_log("send_match_start_gif: GIF generation returned no data")
            return False

        # Send to Discord with automatic deletion
        file = discord.File(fp=io.BytesIO(gif_bytes), filename="match_start.gif")

        async def send_discord_message(*args: Any, **kwargs: Any) -> Any:
            """Bound a Discord send without waiting for a cancellation-resistant request."""
            send_task = asyncio.create_task(text_channel.send(*args, **kwargs))
            done, _ = await asyncio.wait({send_task}, timeout=15)
            if not done:
                send_task.cancel()

                def consume_late_result(task: asyncio.Task[Any]) -> None:
                    if not task.cancelled():
                        try:
                            task.exception()
                        except asyncio.CancelledError:
                            pass

                send_task.add_done_callback(consume_late_result)
                raise asyncio.TimeoutError("Discord message send exceeded 15 seconds")
            return send_task.result()

        sent_message: discord.Message | None = None
        try:
            sent_message = await send_discord_message(
                f"🎮 Match starting in <#{voice_channel_id}>! Good luck!",
                file=file,
                delete_after=MATCH_START_GIF_DELETE_AFTER_SECONDS,
            )
            if sent_message is None:
                raise RuntimeError("Discord returned no GIF message")
            print_log(
                f"send_match_start_gif: Posted GIF message {sent_message.id} in channel {text_channel.id}; "
                "starting TribeMarkets handoff"
            )
            data_access_set_match_gif_awaiting_result(
                {
                    "guild_id": guild_id,
                    "voice_channel_id": voice_channel_id,
                    "text_channel_id": text_channel.id,
                    "message_id": sent_message.id,
                    "member_ids": [m.id for m in members_for_gif],
                    "started_at": started_at.astimezone(timezone.utc).isoformat(),
                },
                MATCH_START_GIF_DELETE_AFTER_SECONDS,
            )
            data_access_schedule_match_gif_cleanup(
                guild_id,
                text_channel.id,
                sent_message.id,
                datetime.now(timezone.utc) + timedelta(seconds=MATCH_START_GIF_DELETE_AFTER_SECONDS),
            )
        except asyncio.TimeoutError:
            print_error_log(
                "send_match_start_gif: GIF send timed out after 15 seconds; " "continuing with TribeMarkets handoff"
            )
        market: MatchMarket | None = None
        if TRIBEMARKETS_ENABLED:
            try:
                market = await asyncio.wait_for(
                    TribeMarketsClient().create_match_market(
                        guild_id=guild_id,
                        voice_channel_id=voice_channel_id,
                        member_names=[member.display_name for member in members_for_gif if not member.bot],
                        started_at=started_at,
                        map_name=map_name,
                    ),
                    timeout=TRIBEMARKETS_MARKET_CREATE_TIMEOUT_SECONDS,
                )
                if market is not None:
                    print_log(
                        f"send_match_start_gif: Created TribeMarkets market {market.market_id}; "
                        f"share URL {market.share_url}"
                    )
            except asyncio.TimeoutError:
                print_warning_log(
                    "send_match_start_gif: TribeMarkets market creation timed out after "
                    f"{TRIBEMARKETS_MARKET_CREATE_TIMEOUT_SECONDS} seconds"
                )
            except Exception as exc:
                print_warning_log(f"send_match_start_gif: TribeMarkets market unavailable: {exc}")

        if market is not None:
            vote_content = format_vote_open_message(market)
            vote_embed = discord.Embed(
                title="TribeMarkets market",
                description=f"[Open the market]({market.share_url})",
                url=market.share_url,
                color=discord.Color.blurple(),
            )
            # Use a thumbnail so Discord does not render the full-size social
            # preview image from the market page.
            vote_embed.set_thumbnail(url="https://tribemarkets.com/tribemarkets-logo.png")
            try:
                vote_message = None
                for attempt in range(1, 3):
                    try:
                        vote_message = await send_discord_message(
                            vote_content,
                            embed=vote_embed,
                            view=TribeMarketsVoteView(market),
                            delete_after=MATCH_START_GIF_DELETE_AFTER_SECONDS,
                        )
                        break
                    except (discord.HTTPException, asyncio.TimeoutError) as exc:
                        status = getattr(exc, "status", "timeout")
                        print_warning_log(
                            f"send_match_start_gif: Vote message attempt {attempt}/2 failed for market "
                            f"{market.market_id} ({status}): {exc}"
                        )
                        if attempt == 1:
                            await asyncio.sleep(1)
                if vote_message is None:
                    raise RuntimeError("Discord returned no vote message")
                market.vote_message_id = vote_message.id
                print_log(
                    f"send_match_start_gif: Posted TribeMarkets vote message {vote_message.id} "
                    f"for market {market.market_id} with Yes/No buttons"
                )
            except Exception as exc:  # pylint: disable=broad-exception-caught
                print_error_log(
                    f"send_match_start_gif: Could not post TribeMarkets vote message for market "
                    f"{market.market_id}: {exc}"
                )
                try:
                    fallback_message = await send_discord_message(
                        f"🗳️ TribeMarkets market ready: {market.share_url}",
                        delete_after=MATCH_START_GIF_DELETE_AFTER_SECONDS,
                    )
                    print_warning_log(
                        f"send_match_start_gif: Posted fallback market link message {fallback_message.id} "
                        f"for market {market.market_id}; interactive buttons were unavailable"
                    )
                except Exception as fallback_exc:  # pylint: disable=broad-exception-caught
                    print_error_log(
                        f"send_match_start_gif: Fallback market link also failed for market "
                        f"{market.market_id}: {fallback_exc}"
                    )
        if sent_message is None:
            # A timed-out send may still land later, but we have no message ID, so
            # there is nothing an update/recovery flow can ever edit. Recording a
            # pending GIF with message_id 0 made the caller report success and
            # suppressed the retry, leaving the squad with a market but no GIF.
            # Market metadata is still persisted below for delayed reconciliation.
            print_warning_log(
                "send_match_start_gif: GIF delivery was not confirmed; preserving only market metadata "
                "and reporting the send as unsuccessful"
            )
        else:
            data_access_set_pending_match_start_gif_message(
                guild_id,
                voice_channel_id,
                text_channel.id,
                sent_message.id,
                [m.id for m in members_for_gif],
                market=market.as_dict() if market is not None else None,
                started_at=started_at,
                match_fingerprint=match_fingerprint,
                match_participant_ids=match_participant_ids,
                match_map=map_name,
            )
        if market is not None:
            # The cache entry drives the short-lived GIF edits.  The durable
            # record drives delayed R6 Tracker reconciliation after users leave
            # voice, after restart, or during the daily fetch.
            try:
                save_pending_market(
                    market=market.as_dict(),
                    guild_id=guild_id,
                    voice_channel_id=voice_channel_id,
                    text_channel_id=text_channel.id,
                    vote_message_id=market.vote_message_id,
                    member_ids=[member.id for member in members_for_gif],
                    member_names=[member.display_name for member in members_for_gif if not member.bot],
                    started_at=started_at,
                )
            except Exception as exc:  # cache fallback still preserves the live GIF flow
                print_error_log(f"send_match_start_gif: Could not persist TribeMarkets reconciliation state: {exc}")
        if sent_message is None:
            return False
        print_log(
            f"send_match_start_gif: Successfully sent GIF to {text_channel.name} "
            f"(will auto-delete after {MATCH_START_GIF_DELETE_AFTER_SECONDS // 60} minutes)"
        )
        return True

    except Exception as e:
        print_error_log(f"send_match_start_gif: Error: {e}")
        return False


async def try_update_match_start_gif_with_result(bot: MyBot, guild: discord.Guild, voice_channel_id: int) -> None:
    """
    If a pending match-start GIF exists and stats.cc reports a ranked score, replace the message attachment.

    In-round updates keep pending metadata so later score ticks can edit the same message (animated GIF).
    When stats.cc details are ``Match Ending:`` (``is_match_complete``), posts a static PNG (``Win 4-1`` / ``Loss 1-4`` / ``Tie 2-2`` style). Pending market metadata remains until the result has been submitted successfully. In-progress lines keep ``LEADING`` / ``TRAILING`` plus `` `score` `` in the message and attachment description.
    """
    try:
        pending = await data_access_get_pending_match_start_gif_message(guild.id, voice_channel_id)
        if not pending:
            return
        raw_ids = pending.get("member_ids")
        if not isinstance(raw_ids, list):
            return
        member_ids = [int(x) for x in raw_ids]

        expected_map = pending.get("match_map")
        if not expected_map and isinstance(pending.get("market"), dict):
            expected_map = pending["market"].get("map_name")
        roster_results: list[StatsCcRankedMatchEndResult] = []
        other_results: list[StatsCcRankedMatchEndResult] = []
        seen_member_ids: set[int] = set()
        for uid in member_ids:
            member = guild.get_member(uid)
            if (
                member is None
                or member.voice is None
                or member.voice.channel is None
                or member.voice.channel.id != voice_channel_id
            ):
                continue
            seen_member_ids.add(member.id)
            act = get_statscc_activity(member)
            member_result = parse_statscc_ranked_score_from_activity(act)
            if member_result is not None:
                roster_results.append(member_result)

        # Fallback: anyone in the same VC may still show the final score on stats.cc after the GIF
        # roster drops "Match Ending" / ranked details first (common with debounce + per-user presence).
        for vm in _members_in_voice_channel(guild, voice_channel_id):
            if vm.bot or vm.id in seen_member_ids:
                continue
            act = get_statscc_activity(vm)
            member_result = parse_statscc_ranked_score_from_activity(act)
            if member_result is not None:
                other_results.append(member_result)

        # Evidence from the GIF's own roster always wins: a different player in
        # the same voice channel may be streaming another ranked match (they were
        # never in the GIF). When the announced map is known, a result naming a
        # different map belongs to that other match as well and is discarded, so
        # the pending record's own decided score can settle this GIF instead.
        filtered_roster = _results_for_expected_map(roster_results, expected_map)
        if filtered_roster:
            parsed_result = _choose_match_start_gif_result(filtered_roster)
        else:
            filtered_other = _results_for_expected_map(other_results, expected_map)
            if other_results and not filtered_other:
                print_log(
                    "try_update_match_start_gif_with_result: rejected result(s) streamed by another "
                    f"match (expected map {expected_map}) for guild {guild.id}, channel {voice_channel_id}"
                )
            parsed_result = _choose_match_start_gif_result(filtered_other)
        if parsed_result is None:
            # Nobody is showing a ranked score any more (match ended, everyone back
            # in the menu). Finalize from the decided score captured mid-match.
            parsed_result = _recover_completed_result_from_pending(pending)
            if parsed_result is None:
                return
            print_log(
                "try_update_match_start_gif_with_result: recovered final score "
                f"{parsed_result.our_score}-{parsed_result.their_score} from pending record "
                f"for guild {guild.id}, channel {voice_channel_id} (stats.cc dropped the match-end frame)"
            )

        pending_result_key = str(pending.get("last_result_key", ""))
        was_already_final = pending_result_key.startswith("final:")
        finished_map = (
            pending_result_key.split(":", 3)[3] if was_already_final and pending_result_key.count(":") >= 3 else ""
        )
        different_map = bool(finished_map and parsed_result.map_name and parsed_result.map_name != finished_map)
        is_next_match = different_map or (
            not parsed_result.is_match_complete and (parsed_result.our_score + parsed_result.their_score) <= 3
        )
        if was_already_final and is_next_match:
            # This pending record already posted its final result; a fresh low score
            # (or a different map) is the squad's NEXT match. Leave it for
            # send_match_start_gif to give that match its own GIF and its own
            # TribeMarkets market rather than overwriting the finished one here (and
            # hammering its now-closed market with title edits).
            print_log(
                "try_update_match_start_gif_with_result: ignoring next-match score "
                f"{parsed_result.our_score}-{parsed_result.their_score} "
                f"({parsed_result.map_name or 'unknown map'}) for guild {guild.id}, "
                f"channel {voice_channel_id}; the tracked match is already finalized."
            )
            return

        members_for_gif: List[discord.Member] = []
        for uid in member_ids:
            m = guild.get_member(uid)
            if m is not None:
                members_for_gif.append(m)
        if not members_for_gif:
            print_log(
                "try_update_match_start_gif_with_result: could not resolve any members; clearing pending GIF metadata"
            )
            data_access_clear_pending_match_start_gif_message(guild.id, voice_channel_id)
            return

        market: MatchMarket | None = None
        raw_market = pending.get("market")
        if TRIBEMARKETS_ENABLED and isinstance(raw_market, dict):
            try:
                market = MatchMarket.from_dict(raw_market)
            except (KeyError, TypeError, ValueError) as exc:
                print_warning_log(f"try_update_match_start_gif_with_result: invalid market metadata: {exc}")

        market_client: TribeMarketsClient | None = None
        if market is not None:
            try:
                market_client = TribeMarketsClient()
            except ValueError as exc:
                print_warning_log(f"try_update_match_start_gif_with_result: invalid TribeMarkets settings: {exc}")

        score_compact = f"{parsed_result.our_score}-{parsed_result.their_score}"
        if (
            market is not None
            and market_client is not None
            and parsed_result.map_name
            and (
                market.title is None
                or "Map pending" in market.title
                or "Will the squad win?" in market.title
                or parsed_result.map_name not in market.title
            )
        ):
            enriched_title = build_market_title(
                (
                    datetime.fromisoformat(pending["started_at"])
                    if pending.get("started_at")
                    else datetime.now(timezone.utc)
                ),
                parsed_result.map_name,
                [member.display_name for member in members_for_gif if not member.bot],
            )
            if await market_client.update_market_title(market, title=enriched_title):
                market.title = enriched_title
        if market is not None and market_client is not None and not market.vote_closed:
            should_close = score_reached_close_threshold(
                parsed_result.our_score,
                parsed_result.their_score,
                threshold=market_client.settings.close_score,
            )
            if should_close and await market_client.close_market(market):
                market.vote_closed = True
                vote_summary = await market_client.get_result_summary(market)
                if market.vote_message_id is not None:
                    vote_message = await data_access_get_message(
                        guild.id,
                        int(pending["text_channel_id"]),
                        market.vote_message_id,
                    )
                    if vote_message is not None:
                        try:
                            await vote_message.edit(
                                content=format_vote_closed_message(vote_summary, score_compact, market.share_url),
                                view=TribeMarketsVoteView(market, disabled=True),
                            )
                        except discord.HTTPException as exc:
                            print_warning_log(f"Could not update closed TribeMarkets vote message: {exc}")

        if (
            market is not None
            and market_client is not None
            and parsed_result.is_match_complete
            and not market.result_submitted
        ):
            if not market.vote_closed:
                market.vote_closed = await market_client.close_market(market)
            if market.vote_closed:
                market.result_submitted = await market_client.submit_result(
                    market,
                    won=parsed_result.won,
                    score=score_compact,
                    map_name=parsed_result.map_name,
                    member_names=[member.display_name for member in members_for_gif if not member.bot],
                    occurred_at=datetime.now(timezone.utc),
                )
                if market.result_submitted:
                    mark_reconciled_market(
                        market.market_id,
                        match_uuid=None,
                        map_name=parsed_result.map_name or "Unknown",
                        resolution_source="stats.cc",
                        status="matched",
                        market=market.as_dict(),
                    )
        if (
            market is not None
            and market_client is not None
            and parsed_result.is_match_complete
            and market.result_submitted
            and not market.settlement_complete
        ):
            summary = await market_client.get_result_summary(market)
            if summary is not None:
                market.settlement_complete = True
                mark_market_resolved(market.market_id)

            if market.vote_message_id is not None:
                vote_message = await data_access_get_message(
                    guild.id,
                    int(pending["text_channel_id"]),
                    market.vote_message_id,
                )
                if vote_message is not None:
                    try:
                        content = (
                            format_result_summary(summary, market.share_url)
                            if summary is not None
                            else (
                                f"✅ Result recorded: the squad {'won' if parsed_result.won else 'lost'} "
                                f"({score_compact}). Settlement is still being confirmed.\n"
                                f"{market.share_url}"
                            )
                        )
                        await vote_message.edit(content=content, view=TribeMarketsVoteView(market, disabled=True))
                    except discord.HTTPException as exc:
                        print_warning_log(f"Could not update resolved TribeMarkets vote message: {exc}")

        if parsed_result.is_match_complete:
            wl, _ = match_result_final_plain_summary(parsed_result, spaced_hyphen=False)
            media_bytes = await generate_match_end_static_summary(members_for_gif, parsed_result)
            media_filename = "match_result.png"
            result_log = "static match summary PNG"
        else:
            wl, _ = match_result_live_status_display(parsed_result)
            result_key = f"live:{wl}:{score_compact}:{parsed_result.map_name or ''}"
            if pending.get("last_result_key") == result_key:
                print_log(
                    f"try_update_match_start_gif_with_result: skipped duplicate live result {result_key} "
                    f"for message {pending.get('message_id')} in guild {guild.id}"
                )
                return
            media_bytes = await generate_match_start_gif(
                members_for_gif,
                guild.id,
                bot.guild_emoji.get(guild.id, {}),
                match_result=parsed_result,
            )
            media_filename = "match_start.gif"
            result_log = "animated match GIF"
        if not media_bytes:
            print_log("try_update_match_start_gif_with_result: media generation returned no data")
            return

        text_channel_id = int(pending["text_channel_id"])
        message_id = int(pending["message_id"])
        message = await data_access_get_message_for_update(guild.id, text_channel_id, message_id)
        if message is None:
            data_access_clear_pending_match_start_gif_message(guild.id, voice_channel_id)
            return

        new_content = f"🎮 Match starting in <#{voice_channel_id}>! Good luck!\n**{wl}**"
        if not parsed_result.is_match_complete:
            new_content += f" `{parsed_result.our_score}-{parsed_result.their_score}`"
        if parsed_result.map_name:
            new_content += f" · {parsed_result.map_name}"

        if parsed_result.is_match_complete:
            att_desc = wl[:1024]
            attachment = discord.File(
                fp=io.BytesIO(media_bytes),
                filename=media_filename,
                description=att_desc,
            )
        else:
            score_compact = f"{parsed_result.our_score}-{parsed_result.their_score}"
            attachment = discord.File(
                fp=io.BytesIO(media_bytes),
                filename=media_filename,
                description=f"{wl} {score_compact}"[:1024],
            )

        await message.edit(
            content=new_content,
            attachments=[attachment],
        )
        result_key = (
            f"final:{wl}:{score_compact}:{parsed_result.map_name or ''}"
            if parsed_result.is_match_complete
            else result_key
        )
        if parsed_result.is_match_complete:
            data_access_clear_match_gif_awaiting_result(message_id)
        if parsed_result.is_match_complete and not was_already_final:
            # Re-anchor the dedup window to the END of the match, but keep only the
            # short post-match grace: stats.cc emits round-transition and re-queue
            # presence for a minute or two after a match, and a stray
            # "Picking Operators: Ranked" blip must not spawn a second GIF + market.
            # Past that grace, though, a genuine next match has to get its own GIF
            # and its own TribeMarkets market instead of overwriting this one.
            grace_anchor = datetime.now(timezone.utc) - timedelta(
                minutes=MATCH_START_GIF_DEDUPLICATION_MINUTES - MATCH_START_GIF_POST_MATCH_GRACE_MINUTES
            )
            await data_access_set_last_match_start_gif_time(guild.id, voice_channel_id, grace_anchor)
            # The grace only swallows a same-map blip. Remember which map just
            # finished so the next start can tell a stale "Picking Operators" blip
            # for this match from a genuinely new match on a different map. Prod
            # 2026-11-26: a Fortress match started 1m47s after the Kanal final and
            # was suppressed for the whole match because only the time was checked.
            if parsed_result.map_name:
                await data_access_set_last_match_start_gif_finished_map(
                    guild.id, voice_channel_id, parsed_result.map_name
                )
            else:
                data_access_clear_last_match_start_gif_finished_map(guild.id, voice_channel_id)
        if parsed_result.is_match_complete and (
            market is None or (market.result_submitted and market.settlement_complete)
        ):
            data_access_clear_pending_match_start_gif_message(guild.id, voice_channel_id)
        else:
            pending_kwargs: dict[str, Any] = {"last_result_key": result_key}
            if market is not None:
                pending_kwargs["market"] = market.as_dict()
            if pending.get("match_fingerprint"):
                pending_kwargs["match_fingerprint"] = pending["match_fingerprint"]
            if pending.get("match_participant_ids"):
                pending_kwargs["match_participant_ids"] = pending["match_participant_ids"]
            # Keep the announced map so later frames can reject another match's score.
            announced_map = pending.get("match_map") or parsed_result.map_name
            if announced_map:
                pending_kwargs["match_map"] = announced_map
            if pending.get("started_at"):
                with suppress(ValueError, TypeError):
                    pending_kwargs["started_at"] = datetime.fromisoformat(str(pending["started_at"]))
            # Remember the decided score while the GIF is still live so we can post the
            # final summary even if stats.cc never gives us a readable "Match Ending" frame.
            if not parsed_result.is_match_complete and statscc_ranked_score_is_decided(
                parsed_result.our_score, parsed_result.their_score
            ):
                pending_kwargs["last_decided_result"] = _decided_result_payload(parsed_result)
            elif isinstance(pending.get("last_decided_result"), dict):
                pending_kwargs["last_decided_result"] = pending["last_decided_result"]
            data_access_set_pending_match_start_gif_message(
                guild.id, voice_channel_id, text_channel_id, message_id, member_ids, **pending_kwargs
            )
        print_log(
            f"try_update_match_start_gif_with_result: updated match message {message_id} "
            f"({result_log}) in guild {guild.id}"
        )
    except MessageUnavailableError as e:
        # Transient Discord failure: keep the pending record so the next pass can
        # finish this GIF instead of losing its result forever.
        print_warning_log(f"try_update_match_start_gif_with_result: {e}")
    except discord.NotFound:
        data_access_clear_pending_match_start_gif_message(guild.id, voice_channel_id)
    except discord.HTTPException as e:
        print_error_log(f"try_update_match_start_gif_with_result: HTTP error: {e}")
    except Exception as e:
        print_error_log(f"try_update_match_start_gif_with_result: {e}")
