"""
Events cog for the bot
Events are actions that the bot listens and reacts to
"""

# pylint: disable=too-many-instance-attributes,too-many-arguments,too-many-locals
# pylint: disable=too-many-branches,too-many-statements,too-many-nested-blocks
# pylint: disable=broad-exception-caught,line-too-long,import-outside-toplevel

import os
import asyncio
import io
import hashlib
from contextlib import suppress
from typing import Any, cast
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv
from discord.ext import commands
import discord
from deps.ai.ai_bot_functions import split_message_at_paragraphs
from deps.ai.ai_functions import BotAISingleton
from deps.ai.graph_functions import GraphResponse
from deps.cache import start_periodic_cache_cleanup
from deps.analytic_data_access import insert_user_activity
from deps.analytic_data_access import fetch_user_info_by_user_id
from deps.data_access_data_class import UserInfo
from deps.system_database import EVENT_CONNECT, EVENT_DISCONNECT, database_manager
from deps.bot_common_actions import (
    _decided_result_payload,
    move_members_between_voice_channel,
    send_automatic_lfg_message,
    send_notification_voice_channel,
    send_session_stats_to_queue,
)
from deps.data_access import (
    data_access_get_channel,
    data_access_get_custom_game_voice_channels,
    data_access_get_guild_active_private_channels,
    data_access_get_guild_schedule_text_channel_id,
    data_access_get_guild_voice_channel_ids,
    data_access_get_main_text_channel_id,
    data_access_get_new_user_text_channel_id,
    data_access_remove_guild_active_private_channel,
    data_access_remove_voice_user_list,
    data_access_update_voice_user_list,
    data_access_get_voice_user_list,
    data_access_get_voice_pending_events,
    data_access_get_pending_match_start_gif_message,
    data_access_record_pending_match_start_gif_candidate,
    data_access_clear_pending_match_start_gif_message,
    data_access_get_last_match_start_gif_time,
    data_access_set_last_match_start_gif_time,
    data_access_clear_last_match_start_gif_time,
    data_access_get_last_match_start_gif_finished_map,
    data_access_clear_last_match_start_gif_finished_map,
)
from deps.log import print_log, print_warning_log, print_error_log
from deps.message_archive_data_access import (
    archive_deleted_message_payload,
    archive_message_edit,
    archive_message_payloads,
    delete_spooled_message_archive_jobs,
    fetch_spooled_message_archive_jobs,
    mark_message_deleted,
    mark_spooled_message_archive_jobs_failed,
    open_archive_connection,
    serialize_discord_message,
    spool_message_archive_jobs,
)
from deps.functions_here_hints import content_suggests_ten_man_lfg
from deps.mybot import MyBot
from deps.values import (
    COMMAND_CUSTOM_GAME_LFG,
    COMMAND_CUSTOM_GAME_SUBSCRIBE,
    COMMAND_LFG,
    MATCH_START_GIF_DEDUPLICATION_MINUTES,
)
from deps.models import ActivityTransition
from deps.siege import (
    casefold_startswith,
    get_any_siege_activity,
    get_siege_activity,
    get_aggregation_all_activities,
    get_statscc_activity,
    merge_pending_activity_transitions,
    get_user_rank_siege,
    is_statscc_ranked_between_rounds,
    is_statscc_ranked_detail,
    is_statscc_ranked_match_start,
    parse_statscc_ranked_score_from_activity,
    resolve_presence_transition_details,
    statscc_ranked_score_is_decided,
)
from deps.tribemarkets import infer_map_name
from deps.follow_functions import send_private_notification_following_user

load_dotenv()

ENV = os.getenv("ENV")

AUTOBAN_USER_IDS: set[int] = {
    1177820750636400711,
}
MESSAGE_ARCHIVE_BATCH_SIZE = 100
MESSAGE_ARCHIVE_QUEUE_MAX_SIZE = 1000
MESSAGE_ARCHIVE_QUEUE_WARNING_SIZE = 800
MESSAGE_ARCHIVE_DRAIN_TIMEOUT_SECONDS = 10
MESSAGE_ARCHIVE_STOP_TIMEOUT_SECONDS = 5
MESSAGE_ARCHIVE_SPOOL_POLL_SECONDS = 1
MESSAGE_ARCHIVE_SPOOL_BATCH_SIZE = 100
# A ranked Siege match cannot realistically last longer than this.  Past it, a
# re-detection with the same roster is a brand new match, not the live one, and
# must get its own GIF and its own TribeMarkets market.
MATCH_START_LIVE_MATCH_MAX_MINUTES = 50

# Bounded presence diagnostics: enough to reconstruct a missed GIF, not enough
# to drown the log. Counted per guild+channel for the process lifetime.
PRESENCE_DIAGNOSTIC_LIMIT_PER_CHANNEL = 20
_presence_diagnostic_counts: dict[tuple[int, int], int] = {}


def _is_ranked_match_activity(detail: str | None) -> bool:
    """Return whether an activity detail represents an active ranked match.

    Covers native Siege ("RANKED match ...") and every stats.cc ranked state
    (picking/banning/prep/in-round/match-ending, plus the bare "Ranked on <map>"
    between rounds). Comparisons fold case because stats.cc casing has changed.
    """
    if not detail:
        return False
    return (
        casefold_startswith(detail, ("RANKED match",))
        or is_statscc_ranked_between_rounds(detail)
        or is_statscc_ranked_detail(detail)
    )


def _ranked_match_participant_ids(user_activities: dict[int, Any]) -> set[int]:
    """Select players in the ranked match, excluding voice-channel spectators."""
    return {
        int(member_id)
        for member_id, transition in user_activities.items()
        if transition is not None
        and (
            _is_ranked_match_activity(getattr(transition, "before", None))
            or _is_ranked_match_activity(getattr(transition, "after", None))
        )
    }


def _ranked_match_start_map(user_activities: dict[int, Any]) -> str | None:
    """Map of a ranked match that is genuinely starting now, when stats.cc names one."""
    for transition in user_activities.values():
        if transition is None:
            continue
        after = getattr(transition, "after", None)
        if is_statscc_ranked_match_start(getattr(transition, "before", None), after):
            map_name = infer_map_name(after)
            if map_name:
                return map_name
    return None


def _match_start_fingerprint(guild_id: int, channel_id: int, member_ids: Any) -> str:
    """Build a stable identity for one ranked session in a voice channel."""
    participants = ",".join(str(member_id) for member_id in sorted(int(uid) for uid in member_ids))
    payload = f"{guild_id}:{channel_id}:{participants}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _is_loggable_voice_channel(channel: discord.abc.GuildChannel | None) -> bool:
    """Voice surfaces we record in user_activity and run follow notifications for."""
    return isinstance(channel, (discord.VoiceChannel, discord.StageChannel))


class MyEventsCog(commands.Cog):
    """
    Main events cog for the bot
    """

    lock = asyncio.Lock()

    def __init__(self, bot: MyBot):
        self.bot = bot
        self.last_task: dict[str, asyncio.Task] = {}
        self.last_task_lock = asyncio.Lock()  # Protect concurrent access to last_task dictionary
        self.match_start_gif_locks: dict[str, asyncio.Lock] = {}
        self.match_start_gif_locks_creation_lock = asyncio.Lock()
        self.cleanup_task: asyncio.Task | None = None  # Store reference to prevent garbage collection
        self.synced_guild_ids: set[int] = set()
        # Track repeated private-channel deletion access failures to prune stale entries.
        self.private_channel_delete_failures: dict[tuple[int, int], int] = {}
        self.message_archive_queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue(
            maxsize=MESSAGE_ARCHIVE_QUEUE_MAX_SIZE
        )
        self.message_archive_worker_task: asyncio.Task | None = None
        self.message_archive_queue_warning_logged = False
        # Start True so the worker drains any spool left by a previous run; the worker clears it
        # once a spool poll comes back empty, avoiding a per-second database hit while idle.
        self.message_archive_has_spooled_jobs = True

    def _record_private_channel_delete_failure(self, guild_id: int, channel_id: int) -> int:
        key = (guild_id, channel_id)
        current = self.private_channel_delete_failures.get(key, 0) + 1
        self.private_channel_delete_failures[key] = current
        return current

    def _clear_private_channel_delete_failure(self, guild_id: int, channel_id: int) -> None:
        self.private_channel_delete_failures.pop((guild_id, channel_id), None)

    def _start_message_archive_worker(self) -> None:
        if self.message_archive_worker_task is None or self.message_archive_worker_task.done():
            self.message_archive_worker_task = asyncio.create_task(self._message_archive_worker())

    async def _stop_message_archive_worker(self) -> None:
        if self.message_archive_worker_task is None:
            return
        try:
            await asyncio.wait_for(
                self.message_archive_queue.join(),
                timeout=MESSAGE_ARCHIVE_DRAIN_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            pending_jobs = self.message_archive_queue.qsize()
            print_error_log(
                "Message archive worker did not drain before shutdown timeout; "
                f"cancelling with {pending_jobs} queued jobs remaining."
            )
            self.message_archive_worker_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.message_archive_worker_task
            self.message_archive_worker_task = None
            return

        await self.message_archive_queue.put(("stop", None))
        try:
            await asyncio.wait_for(
                self.message_archive_worker_task,
                timeout=MESSAGE_ARCHIVE_STOP_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            print_error_log("Message archive worker did not stop cleanly; cancelling worker task.")
            self.message_archive_worker_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.message_archive_worker_task
        self.message_archive_worker_task = None

    async def _enqueue_message_archive_job(self, job: tuple[str, Any]) -> None:
        self._start_message_archive_worker()
        if (
            self.message_archive_queue.qsize() >= MESSAGE_ARCHIVE_QUEUE_WARNING_SIZE
            and not self.message_archive_queue_warning_logged
        ):
            self.message_archive_queue_warning_logged = True
            print_warning_log(
                "Message archive queue is near capacity; gateway handlers will apply backpressure until writes catch up."
            )
        try:
            self.message_archive_queue.put_nowait(job)
        except asyncio.QueueFull:
            print_warning_log("Message archive queue is full; spooling archive job for durable retry.")
            try:
                await asyncio.to_thread(spool_message_archive_jobs, [job], "queue_full")
                self.message_archive_has_spooled_jobs = True
            except Exception as e:
                print_error_log(f"Failed to spool archive job from full queue: {e}")

    async def _message_archive_worker(self) -> None:
        while True:
            try:
                job = await asyncio.wait_for(
                    self.message_archive_queue.get(),
                    timeout=MESSAGE_ARCHIVE_SPOOL_POLL_SECONDS,
                )
            except asyncio.TimeoutError:
                await self._drain_spooled_message_archive_jobs()
                continue

            if job[0] == "stop":
                self.message_archive_queue.task_done()
                return

            jobs = [job]
            while len(jobs) < MESSAGE_ARCHIVE_BATCH_SIZE:
                try:
                    next_job = self.message_archive_queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                if next_job[0] == "stop":
                    self.message_archive_queue.task_done()
                    await self.message_archive_queue.put(next_job)
                    break
                jobs.append(next_job)

            try:
                await asyncio.to_thread(self._process_message_archive_jobs_sync, jobs)
                if self.message_archive_queue.qsize() < MESSAGE_ARCHIVE_QUEUE_WARNING_SIZE:
                    self.message_archive_queue_warning_logged = False
            except Exception as e:
                print_error_log(f"Message archive worker failed to persist batch of {len(jobs)} jobs: {e}")
                try:
                    await asyncio.to_thread(spool_message_archive_jobs, jobs, f"worker_failed: {e}")
                    self.message_archive_has_spooled_jobs = True
                except Exception as spool_error:
                    print_error_log(f"Message archive worker failed to spool failed batch: {spool_error}")
            finally:
                for _ in jobs:
                    self.message_archive_queue.task_done()

            if self.message_archive_queue.empty():
                await self._drain_spooled_message_archive_jobs()

    async def _drain_spooled_message_archive_jobs(self) -> None:
        """Retry durable spool jobs, skipping the database hit when none are known to be pending."""
        if not self.message_archive_has_spooled_jobs:
            return
        try:
            fetched = await asyncio.to_thread(self._process_spooled_message_archive_jobs_sync)
        except Exception as e:
            print_error_log(f"Message archive worker failed while processing spooled jobs: {e}")
            return
        # Only stop polling once the spool is genuinely empty. A non-empty read may include jobs
        # that failed and remain queued for retry, so we must keep draining until nothing is left.
        if fetched == 0:
            self.message_archive_has_spooled_jobs = False

    @staticmethod
    def _process_message_archive_jobs_with_conn(jobs: list[tuple[str, Any]], archive_conn) -> None:
        pending_create_payloads: list[dict[str, Any]] = []

        def flush_create_payloads() -> None:
            if pending_create_payloads:
                archive_message_payloads(pending_create_payloads, event_type="create", conn=archive_conn)
                pending_create_payloads.clear()

        for kind, payload in jobs:
            if kind == "create":
                pending_create_payloads.append(payload)
                continue

            flush_create_payloads()
            if kind == "edit":
                before_payload, after_payload = payload
                archive_message_edit(before_payload, after_payload, conn=archive_conn)
            elif kind == "delete_payload":
                archive_deleted_message_payload(payload, conn=archive_conn)
            elif kind == "delete_marker":
                message_id, channel_id, guild_id = payload
                mark_message_deleted(message_id, channel_id, guild_id, conn=archive_conn)
            else:
                print_warning_log(f"Unknown message archive job kind: {kind}")

        if pending_create_payloads:
            flush_create_payloads()

    @staticmethod
    def _process_message_archive_jobs_sync(jobs: list[tuple[str, Any]]) -> None:
        with open_archive_connection() as archive_conn:
            MyEventsCog._process_message_archive_jobs_with_conn(jobs, archive_conn)

    @staticmethod
    def _process_spooled_message_archive_jobs_sync() -> int:
        """Retry durable spool jobs on a single shared connection. Returns the number fetched."""
        with open_archive_connection() as archive_conn:
            spooled_jobs = fetch_spooled_message_archive_jobs(
                limit=MESSAGE_ARCHIVE_SPOOL_BATCH_SIZE,
                conn=archive_conn,
            )

            for spool_id, job in spooled_jobs:
                try:
                    MyEventsCog._process_message_archive_jobs_with_conn([job], archive_conn)
                except Exception as e:
                    print_error_log(f"Message archive spool retry failed for job {spool_id}: {e}")
                    try:
                        mark_spooled_message_archive_jobs_failed([spool_id], str(e), conn=archive_conn)
                    except Exception as mark_error:
                        print_error_log(
                            f"Message archive spool failed to record retry failure for job {spool_id}: {mark_error}"
                        )
                else:
                    delete_spooled_message_archive_jobs([spool_id], conn=archive_conn)

        return len(spooled_jobs)

    @staticmethod
    async def _ban_autoban_user(
        guild: discord.Guild,
        user: discord.abc.Snowflake,
        user_label: str,
        context: str,
    ) -> bool:
        try:
            await guild.ban(user, reason="User is on the bot autoban list.")
            print_log(f"{context}: Autobanned user {user_label} in guild {guild.name}({guild.id}).")
            return True
        except discord.Forbidden as e:
            print_warning_log(
                f"{context}: Missing permission to autoban user {user_label} in guild {guild.name}({guild.id}): {e}"
            )
        except discord.HTTPException as e:
            print_error_log(
                f"{context}: Discord API error autobanning user {user_label} in guild {guild.name}({guild.id}): {e}"
            )
        return False

    @staticmethod
    def _log_channel_move_sync(
        member_id: int,
        member_display_name: str,
        old_channel_id: int,
        new_channel_id: int,
        guild_id: int,
        move_time: datetime,
    ) -> None:
        """Helper to log channel move in database (runs in thread pool)"""
        with database_manager.data_access_transaction() as cursor:
            # Upsert user_info
            cursor.execute(
                """
                INSERT INTO user_info(id, display_name)
                VALUES(:user_id, :user_display_name)
                ON CONFLICT(id) DO UPDATE SET display_name = :user_display_name
                WHERE id = :user_id;
                """,
                {"user_id": member_id, "user_display_name": member_display_name},
            )

            # Insert DISCONNECT from old channel
            cursor.execute(
                """
                INSERT INTO user_activity (user_id, channel_id, guild_id, event, timestamp)
                VALUES (:user_id, :channel_id, :guild_id, :event, :time)
                """,
                {
                    "user_id": member_id,
                    "channel_id": old_channel_id,
                    "guild_id": guild_id,
                    "event": EVENT_DISCONNECT,
                    "time": move_time.isoformat(),
                },
            )

            # Insert CONNECT to new channel
            cursor.execute(
                """
                INSERT INTO user_activity (user_id, channel_id, guild_id, event, timestamp)
                VALUES (:user_id, :channel_id, :guild_id, :event, :time)
                """,
                {
                    "user_id": member_id,
                    "channel_id": new_channel_id,
                    "guild_id": guild_id,
                    "event": EVENT_CONNECT,
                    "time": move_time.isoformat(),
                },
            )

    @staticmethod
    def _normalize_message_mentions(message: discord.Message) -> str:
        """
        Replace raw Discord mention tokens with stable display names for AI prompts.
        """
        content = message.content
        for mentioned_user in message.mentions:
            replacement = f"@{mentioned_user.display_name}"
            content = content.replace(f"<@{mentioned_user.id}>", replacement)
            content = content.replace(f"<@!{mentioned_user.id}>", replacement)
            content = content.replace(mentioned_user.mention, replacement)
        return content

    @staticmethod
    def _build_ai_reply_contents(status_prefix: str, mention: str, response: str, max_length: int = 2000) -> list[str]:
        """
        Build Discord-safe payloads for the edited placeholder and any follow-up messages.
        """
        prefix = f"{status_prefix} {mention} "
        followup_prefix = "Follow-up from the first part of the edited message:\n"
        if len(prefix) >= max_length:
            return [prefix[:max_length]]

        body_max_length = min(max_length - len(prefix), max_length - len(followup_prefix))
        if body_max_length <= 0:
            return [prefix[:max_length]]

        response_chunks = split_message_at_paragraphs(response, max_length=body_max_length)
        if not response_chunks:
            response_chunks = [""]

        contents = [prefix + response_chunks[0]]
        contents.extend(followup_prefix + chunk for chunk in response_chunks[1:])
        return contents

    @staticmethod
    async def _resolve_user_mentions(message: discord.Message, bot_user_id: int) -> list[UserInfo]:
        """
        Resolve mentioned Discord users into UserInfo-like identities for AI prompts.
        """
        resolved_mentions: list[UserInfo] = []
        seen_user_ids: set[int] = set()

        for mentioned_user in message.mentions:
            if mentioned_user.id == bot_user_id or mentioned_user.id in seen_user_ids:
                continue

            seen_user_ids.add(mentioned_user.id)
            user_info = await fetch_user_info_by_user_id(mentioned_user.id)
            if user_info is None:
                user_info = UserInfo(
                    id=mentioned_user.id,
                    display_name=mentioned_user.display_name,
                    ubisoft_username_max=None,
                    ubisoft_username_active=None,
                    r6_tracker_active_id=None,
                    time_zone="US/Eastern",
                    max_mmr=0,
                )
            else:
                user_info = UserInfo(
                    id=user_info.id,
                    display_name=mentioned_user.display_name,
                    ubisoft_username_max=user_info.ubisoft_username_max,
                    ubisoft_username_active=user_info.ubisoft_username_active,
                    r6_tracker_active_id=user_info.r6_tracker_active_id,
                    time_zone=user_info.time_zone,
                    max_mmr=user_info.max_mmr,
                )
            resolved_mentions.append(user_info)

        return resolved_mentions

    @commands.Cog.listener()
    async def on_ready(self):
        """Main function to run when the bot is ready"""
        bot = self.bot
        self._start_message_archive_worker()
        print_log(f"{bot.user} has connected to Discord!")
        print_log(f"Bot latency: {bot.latency} seconds")
        tasks = []
        # Load ai data
        await BotAISingleton().bot.load_initial_value()
        print_log("✅ AI Counted loaded")
        for guild in bot.guilds:
            print_log(f"Checking in guild: {guild.name} ({guild.id}) - Created the {guild.created_at}")
            print_log(f"\tGuild {guild.name} has {guild.member_count} members, setting the commands")
            guild_obj = discord.Object(id=guild.id)

            # commands_reg = await bot.tree.fetch_commands(guild=guild_obj)
            # for command in commands_reg:
            #     print_log(f"\tDeleting command {command.name}")
            #     await bot.tree.remove_command(command=command.name, guild=guild_obj)

            if guild.id not in self.synced_guild_ids:
                bot.tree.copy_global_to(guild=guild_obj)
                synced = await bot.tree.sync(guild=guild_obj)
                self.synced_guild_ids.add(guild.id)
                print_log(f"\tSynced {len(synced)} commands for guild {guild.name}.")

                commands_reg = await bot.tree.fetch_commands(guild=guild_obj)
                names = [command.name for command in commands_reg]
                sorted_names = sorted(names)
                for command in sorted_names:
                    print_log(f"\t✅ /{command}")
            else:
                print_log(f"\tCommands already synced for guild {guild.name}. Skipping.")

            for user_id in AUTOBAN_USER_IDS:
                member = guild.get_member(user_id)
                if member is not None:
                    user: discord.abc.Snowflake = member
                    user_label = f"{member.display_name}({member.id})"
                else:
                    user = discord.Object(id=user_id)
                    user_label = str(user_id)
                await self._ban_autoban_user(guild, user, user_label, "on_ready")

            bot.guild_emoji[guild.id] = {}
            for emoji in guild.emojis:
                bot.guild_emoji[guild.id][emoji.name] = emoji.id
                print_log(f"Guild emoji: {emoji.name} -> {emoji.id}")

        # Start cleanup task that runs in background
        # Store reference to prevent garbage collection
        if self.cleanup_task is None or self.cleanup_task.done():
            self.cleanup_task = start_periodic_cache_cleanup()
            print_log("✅ Started periodic cache cleanup task")

        # After a restart the in-memory voice map is empty. Without seeding it,
        # the first presence refresh looks like a fresh match start and posts a
        # duplicate GIF / re-runs Auto-LFG.
        await self._seed_voice_activity_state()

        # Running all tasks concurrently and waiting for them to finish
        if tasks:
            await asyncio.gather(*tasks)
        self.bot.setup_completed.set()
        print_log("✅ on_ready() completed, bot is fully initialized.")

    async def _seed_voice_activity_state(self) -> None:
        """Record current presence as the baseline so a restart cannot replay events."""
        for guild in self.bot.guilds:
            voice_channel_ids = await data_access_get_guild_voice_channel_ids(guild.id)
            if not voice_channel_ids:
                continue
            for voice_channel_id in voice_channel_ids:
                voice_channel = await data_access_get_channel(voice_channel_id)
                if voice_channel is None:
                    continue
                existing = await data_access_get_voice_user_list(guild.id, voice_channel_id)
                if existing:
                    # on_ready also fires on gateway reconnects; never overwrite
                    # live transitions that are already being tracked.
                    continue
                for member in voice_channel.members:
                    if member.bot:
                        continue
                    activity = get_any_siege_activity(member)
                    detail = activity.details if activity is not None else None
                    await data_access_update_voice_user_list(
                        guild.id,
                        voice_channel_id,
                        member.id,
                        ActivityTransition(detail, detail),
                    )
        print_log("✅ Seeded voice activity baseline for restart safety.")

    def check_bot_permissions(self, channel: discord.TextChannel) -> dict:
        """Check the bot permissions in a specific channel"""
        bot_permissions = channel.permissions_for(channel.guild.me)

        permissions = {
            "read_messages": bot_permissions.read_messages,
            "send_messages": bot_permissions.send_messages,
            "manage_messages": bot_permissions.manage_messages,
            "add_reactions": bot_permissions.add_reactions,
            "read_message_history": bot_permissions.read_message_history,
            "mention_everyone": bot_permissions.mention_everyone,
        }

        return permissions

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        """
        Check if the user is the only one in the voice channel
        """
        if member.bot:
            return  # Ignore bot

        guild = member.guild
        guild_id = guild.id

        # Fetch all active private channels once; used for deletion below
        active_private_channels = await data_access_get_guild_active_private_channels(guild_id)
        all_private_ids: set[int] = set(active_private_channels.keys())

        # Always delete a private channel when it becomes empty, regardless of guild config
        left_channel = before.channel if (before.channel is not None and after.channel != before.channel) else None
        if left_channel is not None and left_channel.id in all_private_ids:
            try:
                # Discord can momentarily keep the leaving member in before.channel.members.
                # Treat a channel with only the leaving member as effectively empty.
                members = list(left_channel.members)
                is_effectively_empty = len(members) == 0 or (
                    len(members) == 1 and any(m.id == member.id for m in members)
                )
                if is_effectively_empty:
                    bot_member = guild.me
                    if bot_member is None:
                        print_warning_log(
                            f"on_voice_state_update: Cannot delete private channel {left_channel.id} in guild {guild_id} because bot member is unavailable."
                        )
                    else:
                        bot_permissions = left_channel.permissions_for(bot_member)
                        if not bot_permissions.view_channel or not bot_permissions.manage_channels:
                            missing: list[str] = []
                            if not bot_permissions.view_channel:
                                missing.append("View Channel")
                            if not bot_permissions.manage_channels:
                                missing.append("Manage Channels")
                            print_warning_log(
                                "on_voice_state_update: Cannot delete private channel "
                                f"{left_channel.id} in guild {guild_id}; missing {', '.join(missing)}."
                            )
                        else:
                            await left_channel.delete(reason="Private channel is empty")
                            await data_access_remove_guild_active_private_channel(guild_id, left_channel.id)
                            self._clear_private_channel_delete_failure(guild_id, left_channel.id)
                        if not bot_permissions.view_channel or not bot_permissions.manage_channels:
                            failure_count = self._record_private_channel_delete_failure(guild_id, left_channel.id)
                            if failure_count >= 3:
                                await data_access_remove_guild_active_private_channel(guild_id, left_channel.id)
                                self._clear_private_channel_delete_failure(guild_id, left_channel.id)
                                print_warning_log(
                                    "on_voice_state_update: Removed stale private channel entry after repeated "
                                    f"missing-access deletion failures for channel {left_channel.id} in guild {guild_id}."
                                )
            except discord.NotFound:
                await data_access_remove_guild_active_private_channel(guild_id, left_channel.id)
                self._clear_private_channel_delete_failure(guild_id, left_channel.id)
            except discord.Forbidden as e:
                failure_count = self._record_private_channel_delete_failure(guild_id, left_channel.id)
                print_warning_log(
                    "on_voice_state_update: Missing access deleting private channel "
                    f"{left_channel.id} in guild {guild_id} (attempt {failure_count}/3): {e}"
                )
                if failure_count >= 3:
                    await data_access_remove_guild_active_private_channel(guild_id, left_channel.id)
                    self._clear_private_channel_delete_failure(guild_id, left_channel.id)
                    print_warning_log(
                        "on_voice_state_update: Removed stale private channel entry after repeated "
                        f"forbidden deletion failures for channel {left_channel.id} in guild {guild_id}."
                    )
            except Exception as e:
                print_error_log(f"on_voice_state_update: Error deleting private channel: {e}")

        lfg_voice_channel_ids = await data_access_get_guild_voice_channel_ids(guild_id)
        lfg_voice_channel_ids_set: set[int] = set(lfg_voice_channel_ids) if lfg_voice_channel_ids is not None else set()

        # Log user activity (all voice/stage channels). LFG stays admin-configured only (below).
        try:
            if before.channel is None and after.channel is not None:
                # User joined a voice channel
                if _is_loggable_voice_channel(after.channel):
                    channel_id = after.channel.id
                    insert_user_activity(
                        member.id,
                        member.display_name,
                        channel_id,
                        guild_id,
                        EVENT_CONNECT,
                        datetime.now(timezone.utc),
                    )

                    # Add the user to the voice channel list with the current siege activity detail
                    user_activity = get_any_siege_activity(member)
                    await data_access_update_voice_user_list(
                        guild_id,
                        after.channel.id,
                        member.id,
                        user_activity.details if user_activity else None,
                    )

                    # When a user joins a voice channel, notify users who follow this member (any loggable VC)
                    try:
                        await send_private_notification_following_user(self.bot, member.id, guild_id, channel_id)
                    except Exception as e:
                        print_error_log(f"on_voice_state_update: Error sending follow notification: {e}")

            elif before.channel is not None and after.channel is None:
                # User left a voice channel
                if _is_loggable_voice_channel(before.channel):
                    channel_id = before.channel.id
                    await asyncio.to_thread(
                        insert_user_activity,
                        member.id,
                        member.display_name,
                        channel_id,
                        guild_id,
                        EVENT_DISCONNECT,
                        datetime.now(timezone.utc),
                    )
                try:
                    await send_session_stats_to_queue(member, guild_id)
                except Exception as e:
                    print_error_log(f"on_voice_state_update: Error sending user stats: {e}")

                # Remove the user from the voice channel list (after.channel is None)
                await data_access_remove_voice_user_list(guild_id, before.channel.id, member.id)

            elif before.channel is not None and after.channel is not None and before.channel.id != after.channel.id:
                # User switched between voice channels
                before_loggable = _is_loggable_voice_channel(before.channel)
                after_loggable = _is_loggable_voice_channel(after.channel)
                try:
                    move_time = datetime.now(timezone.utc)
                    if before_loggable and after_loggable:
                        await asyncio.to_thread(
                            self._log_channel_move_sync,
                            member.id,
                            member.display_name,
                            before.channel.id,
                            after.channel.id,
                            guild_id,
                            move_time,
                        )
                    elif before_loggable:
                        await asyncio.to_thread(
                            insert_user_activity,
                            member.id,
                            member.display_name,
                            before.channel.id,
                            guild_id,
                            EVENT_DISCONNECT,
                            move_time,
                        )
                    elif after_loggable:
                        await asyncio.to_thread(
                            insert_user_activity,
                            member.id,
                            member.display_name,
                            after.channel.id,
                            guild_id,
                            EVENT_CONNECT,
                            move_time,
                        )
                except Exception as e:
                    print_error_log(f"on_voice_state_update: Error logging channel move: {e}")

                # Update voice user list cache (always, regardless of tracking)
                await data_access_remove_voice_user_list(guild_id, before.channel.id, member.id)
                user_activity = get_any_siege_activity(member)
                await data_access_update_voice_user_list(
                    guild_id,
                    after.channel.id,
                    member.id,
                    user_activity.details if user_activity else None,
                )
        except Exception as e:
            print_error_log(f"on_voice_state_update: Error logging user activity: {e}")

        # LFG notification (only for admin-configured voice channels; schedule channel required for that only)
        if after.channel is not None and after.channel.id in lfg_voice_channel_ids_set:
            if len(after.channel.members) == 1:
                schedule_text_channel_id = await data_access_get_guild_schedule_text_channel_id(guild_id)
                if schedule_text_channel_id is None:
                    print_warning_log(
                        f"Schedule text channel not set for guild {guild.name}; cannot send LFG notification."
                    )
                else:
                    await send_notification_voice_channel(
                        guild_id,
                        member,
                        after.channel,
                        schedule_text_channel_id,
                    )

    async def handle_bot_shutdown(self) -> None:
        """
        Handle bot shutdown by closing all open voice sessions.
        Ensures every CONNECT event has a matching DISCONNECT.
        """
        print_log("Bot shutting down - closing all open voice sessions")

        for guild in self.bot.guilds:
            guild_id = guild.id
            voice_like_channels: list[discord.VoiceChannel | discord.StageChannel] = [
                *guild.voice_channels,
                *guild.stage_channels,
            ]
            for channel in voice_like_channels:
                try:
                    for member in channel.members:
                        if not member.bot:
                            await asyncio.to_thread(
                                insert_user_activity,
                                member.id,
                                member.display_name,
                                channel.id,
                                guild_id,
                                EVENT_DISCONNECT,
                                datetime.now(timezone.utc),
                            )
                            print_log(f"Shutdown cleanup: Disconnected {member.display_name} from {channel.name}")
                except Exception as e:
                    print_error_log(f"on_close: Error processing channel {channel.id} in guild {guild_id}: {e}")

        print_log("Shutdown cleanup completed")
        await self._stop_message_archive_worker()

    async def on_close(self) -> None:
        """Backward-compatible shutdown entrypoint used by tests and manual callers."""
        await self.handle_bot_shutdown()

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        """
        Send message to new user
        """
        print_log("on_member_join called")
        if member.bot:
            return  # Ignore bot
        if member.id in AUTOBAN_USER_IDS:
            await self._ban_autoban_user(
                member.guild,
                member,
                f"{member.display_name}({member.id})",
                "on_member_join",
            )
            return
        guild_id = member.guild.id
        if guild_id is None:
            print_warning_log("on_member_join: Guild ID not found. Skipping.")
            return
        text_channel_new_user_id = await data_access_get_new_user_text_channel_id(guild_id)
        if text_channel_new_user_id is None:
            print_warning_log(f"on_member_join: New user text channel not set for guild {member.guild.name}. Skipping.")
            return
        channel = await data_access_get_channel(text_channel_new_user_id)
        if channel is None:
            print_warning_log(
                f"on_member_join: New user text channel not found for guild {member.guild.name}. Skipping."
            )
            return

        text_channel_id = await data_access_get_guild_schedule_text_channel_id(guild_id)
        if text_channel_id is None:
            print_warning_log(f"on_member_join: Schedule text channel not set for guild {member.guild.name}. Skipping.")
            return
        # Send message into the text channel with mention to the user to welcome them
        await channel.send(
            f"""Welcome {member.mention} to the server! Use the command `/setupprofile` (in any text channel) to set up your profile which will give you a role and access to many voice channels. You can check who plan to play in the schedule channel <#{text_channel_id}>. When ready to play, join a voice channel and then use the command `/lfg` to find other players."""
        )
        print_log(f"on_member_join: New user message sent to {member.display_name} in guild {member.guild.name}.")

    @commands.Cog.listener()
    async def on_presence_update(self, before: discord.Member, after: discord.Member):
        """Keep track of user activity"""
        if before.bot:
            return  # Ignore bot
        guild_id = before.guild.id
        guild_name = before.guild.name
        text_channel_main_siege_id = await data_access_get_main_text_channel_id(guild_id)
        if text_channel_main_siege_id is None:
            print_warning_log(
                f"on_presence_update: Main Siege text channel id not set for guild {guild_name}. Skipping."
            )
            return
        channel = await data_access_get_channel(text_channel_main_siege_id)
        if not channel:
            print_warning_log(f"on_presence_update: New user text channel not found for guild {guild_name}. Skipping.")
            return

        # Check if the member is in a voice channel
        if not after.voice or not after.voice.channel:
            return  # Ignore users not in a voice channel

        # Check for activity changes. Resolve native vs stats.cc per side: one
        # overlay can freeze in the menu while the other already shows the phase.
        before_details, after_details = resolve_presence_transition_details(before, after)

        if before_details != after_details:
            diagnostic_key = (guild_id, after.voice.channel.id)
            diagnostic_count = _presence_diagnostic_counts.get(diagnostic_key, 0)
            if diagnostic_count < PRESENCE_DIAGNOSTIC_LIMIT_PER_CHANNEL:
                _presence_diagnostic_counts[diagnostic_key] = diagnostic_count + 1
                native_before = get_siege_activity(before)
                native_after = get_siege_activity(after)
                statscc_before = get_statscc_activity(before)
                statscc_after = get_statscc_activity(after)
                print_log(
                    "on_presence_update diagnostic: "
                    f"guild={guild_id} channel={after.voice.channel.id} user={after.id} "
                    f"native_before={native_before.details if native_before else None!r} "
                    f"native_after={native_after.details if native_after else None!r} "
                    f"statscc_before={statscc_before.details if statscc_before else None!r} "
                    f"statscc_after={statscc_after.details if statscc_after else None!r} "
                    f"chosen_before={before_details!r} chosen_after={after_details!r}"
                )
            message = f"on_presence_update: User {after.display_name} changed activity from {before_details} to {after_details}"
            print_log(message)
            # A later presence update with the same detail used to erase an unprocessed
            # match-to-menu or match-start transition during the five-second debounce.
            await data_access_update_voice_user_list(
                guild_id,
                after.voice.channel.id,
                after.id,
                ActivityTransition(before_details, after_details),
            )

            # Automatic LFG uses the same mod-configured voice channels as schedule pings.
            lfg_voice_channel_ids = await data_access_get_guild_voice_channel_ids(guild_id)
            if lfg_voice_channel_ids and after.voice.channel.id in lfg_voice_channel_ids:
                await self.send_automatic_lfg_message_debounced(guild_id, after.voice.channel.id)

        await self.send_match_start_gif_debounced(guild_id, after.voice.channel.id)

        # stats.cc ranked score changes: debounce then update pending match-start GIF (in-round or match end)
        after_stats_cc = get_statscc_activity(after)
        before_stats_cc = get_statscc_activity(before)
        parsed_ranked_after = (
            parse_statscc_ranked_score_from_activity(after_stats_cc) if after_stats_cc is not None else None
        )
        parsed_ranked_before = (
            parse_statscc_ranked_score_from_activity(before_stats_cc) if before_stats_cc is not None else None
        )
        # Save a decided score before the five-second debounce: stats.cc's final
        # frame often disappears first, and the debounced re-read then sees only
        # the menu. The write is pinned to the pending message id so a late write
        # for an old match cannot land on a newer match's record.
        if parsed_ranked_after is not None and statscc_ranked_score_is_decided(
            parsed_ranked_after.our_score, parsed_ranked_after.their_score
        ):
            pending_candidate = await data_access_get_pending_match_start_gif_message(guild_id, after.voice.channel.id)
            if pending_candidate is not None:
                await data_access_record_pending_match_start_gif_candidate(
                    guild_id,
                    after.voice.channel.id,
                    int(pending_candidate.get("message_id", 0)),
                    _decided_result_payload(parsed_ranked_after),
                )
        schedule_gif_result_update = False
        if parsed_ranked_after is not None and after_stats_cc is not None:
            before_state = before_stats_cc.state if before_stats_cc else None
            after_state = after_stats_cc.state
            before_details_cc = before_stats_cc.details if before_stats_cc else None
            after_details_cc = after_stats_cc.details
            if before_state != after_state or before_details_cc != after_details_cc:
                schedule_gif_result_update = True
        elif parsed_ranked_before is not None and parsed_ranked_after is None:
            # Lost parseable ranked score (menu, queue, activity cleared) — schedule one more read so we can
            # still pick up the final score from debounced member fetch or from another player in the VC.
            schedule_gif_result_update = True
        if schedule_gif_result_update:
            await self.update_match_start_gif_result_debounced(guild_id, after.voice.channel.id)

        # Check that the detail variables exist BEFORE checking their contents
        # if before_details and after_details and after.voice and after.voice.channel:
        #     if "CUSTOM GAME match" in before_details and "MENU" in after_details:
        #         await self.auto_move_custom_game_debounced(guild_id, after.voice.channel.id)

    async def send_automatic_lfg_message_debounced(self, guild_id: int, channel_id: int) -> None:
        """
        Handle the request for a automatic message but if there is already a request, cancel it and wait again.
        The goal is to debounce and only act on the last operation
        """
        key = f"lfg-{guild_id}-{channel_id}"
        async with self.last_task_lock:
            if key in self.last_task:
                task = self.last_task.get(key)
                if task is not None:
                    task.cancel()  # Cancel any pending execution
            self.last_task[key] = asyncio.create_task(
                self.send_automatic_lfg_message_debounced_cancellable_task(guild_id, channel_id)
            )

    async def send_automatic_lfg_message_debounced_cancellable_task(self, guild_id: int, channel_id: int) -> None:
        """
        A task that can be cancelled and will wait for X seconds before sending the automatic message
        """
        try:
            await asyncio.sleep(5)  # Wait
            await self._detach_debounced_task(f"lfg-{guild_id}-{channel_id}")
            await send_automatic_lfg_message(
                self.bot, guild_id, channel_id
            )  # Send the actual command to see if we can send a message (depending of everyone state)
        except asyncio.CancelledError:
            pass  # Task was cancelled, cleanup will happen in finally
        finally:
            # A cancelled predecessor must not remove its replacement from the debounce map.
            await self._detach_debounced_task(f"lfg-{guild_id}-{channel_id}")

    async def send_match_start_gif_debounced(self, guild_id: int, channel_id: int) -> None:
        """
        Handle the request for match start GIF generation with debouncing.
        The goal is to debounce and only act on the last operation.
        """
        key = f"matchstartgif-{guild_id}-{channel_id}"
        async with self.last_task_lock:
            if key in self.last_task:
                task = self.last_task.get(key)
                if task is not None:
                    task.cancel()  # Cancel any pending execution
            self.last_task[key] = asyncio.create_task(
                self.send_match_start_gif_debounced_cancellable_task(guild_id, channel_id)
            )

    async def send_match_start_gif_debounced_cancellable_task(self, guild_id: int, channel_id: int) -> None:
        """
        A task that can be cancelled and will wait for X seconds before checking if a ranked match started.
        Only the wait is cancellable: once it ends, the task detaches from the debounce map so a later
        presence update cannot cancel it mid-send (the GIF would post but its pending record would never
        be saved, leaving the "Good luck" message without a score forever).
        """
        lock_key = f"{guild_id}:{channel_id}"
        task_key = f"matchstartgif-{guild_id}-{channel_id}"

        # Ensure we have a lock for this channel BEFORE the sleep
        # Use a creation lock to prevent race condition where multiple tasks create separate locks
        async with self.match_start_gif_locks_creation_lock:
            if lock_key not in self.match_start_gif_locks:
                self.match_start_gif_locks[lock_key] = asyncio.Lock()

        try:
            await asyncio.sleep(5)  # Wait for all presence updates to settle
            await self._detach_debounced_task(task_key)

            # Use a lock to prevent multiple GIFs from being sent simultaneously for the same channel
            async with self.match_start_gif_locks[lock_key]:
                # Check if 1+ users just started a ranked match (not just queuing, but actually in match)
                # We detect this by looking for users who transitioned TO ranked-specific states like
                # "Picking Operators: Ranked on..." which indicates match actually started
                user_activities = await data_access_get_voice_user_list(guild_id, channel_id)
                pending_events = await data_access_get_voice_pending_events(guild_id, channel_id)
                aggregation = get_aggregation_all_activities(
                    merge_pending_activity_transitions(user_activities, pending_events)
                )
                number_users = len(user_activities)
                if aggregation.looking_ranked_match >= 1 and number_users >= 1:
                    print_log(f"Detected ranked match start in guild {guild_id}, channel {channel_id}. Sending GIF.")
                    participant_ids = _ranked_match_participant_ids(user_activities)
                    match_fingerprint = _match_start_fingerprint(guild_id, channel_id, participant_ids)
                    pending = await data_access_get_pending_match_start_gif_message(guild_id, channel_id)
                    pending_result_key = str(pending.get("last_result_key", "")) if pending else ""
                    pending_fingerprint = str(pending.get("match_fingerprint", "")) if pending else ""
                    pending_participant_ids = {
                        int(member_id) for member_id in (pending.get("match_participant_ids", []) if pending else [])
                    }
                    last_time = await data_access_get_last_match_start_gif_time(guild_id, channel_id)
                    rate_limited = last_time is not None and (datetime.now(timezone.utc) - last_time) <= timedelta(
                        minutes=MATCH_START_GIF_DEDUPLICATION_MINUTES
                    )
                    if rate_limited:
                        finished_map = await data_access_get_last_match_start_gif_finished_map(guild_id, channel_id)
                        new_match_map = _ranked_match_start_map(user_activities)
                        # Prod 2026-11-26 04:21: the Kanal final re-anchored the dedup window
                        # with a 2-minute post-match grace, then a real Fortress match started
                        # 1m47s later and lost its GIF entirely. The grace (added in 1394782)
                        # only exists to swallow stats.cc's stale "Picking Operators" blip for
                        # the match that just ended, and that blip carries the finished map. A
                        # different map is a genuinely new match and must not be suppressed.
                        if (
                            finished_map
                            and new_match_map
                            and finished_map.strip().casefold() != new_match_map.strip().casefold()
                        ):
                            print_log(
                                f"Match start GIF grace bypassed for new match on {new_match_map} in guild "
                                f"{guild_id}, channel {channel_id} (previous match was on {finished_map})."
                            )
                            rate_limited = False
                    pending_started_at: datetime | None = None
                    if pending is not None and pending.get("started_at"):
                        with suppress(ValueError, TypeError):
                            pending_started_at = datetime.fromisoformat(str(pending["started_at"]))
                    pending_match_could_be_live = pending_started_at is not None and (
                        datetime.now(timezone.utc) - pending_started_at
                    ) <= timedelta(minutes=MATCH_START_LIVE_MATCH_MAX_MINUTES)
                    # Suppress only a genuine duplicate of the pending match, never a real
                    # new match. Two ways it is a duplicate:
                    #   - exact same roster while that match could still be live (a debounce
                    #     re-fire, or a mid-match reconnect by the whole squad); or
                    #   - a subset of the roster, but only inside the short rate-limit
                    #     window. Past that window a shrunk roster (e.g. 2 of a former
                    #     5-stack) is a new match and must get its own GIF + market, even
                    #     if the previous pending record never reached a 'final:' state.
                    roster_is_known = bool(participant_ids and pending_participant_ids)
                    same_active_match = (
                        pending is not None
                        and not pending_result_key.startswith("final:")
                        and roster_is_known
                        and (
                            (pending_fingerprint == match_fingerprint and pending_match_could_be_live)
                            or (participant_ids.issubset(pending_participant_ids) and rate_limited)
                        )
                    )
                    if same_active_match:
                        print_log(
                            f"Ranked match start already belongs to active match {match_fingerprint[:12]} in guild "
                            f"{guild_id}, channel {channel_id}; skipping duplicate GIF and market."
                        )
                        return
                    if pending is not None and not rate_limited:
                        # Past the dedup window this pending record is either stale (stats.cc
                        # missed the final frame, or a restart) or a settled 'final:' record
                        # from the previous match. Neither may suppress this new match or be
                        # left for try_update_match_start_gif_with_result to overwrite in
                        # place - the next match gets its own GIF and its own market.
                        data_access_clear_pending_match_start_gif_message(guild_id, channel_id)
                        print_log(
                            f"Cleared previous match handoff for guild {guild_id}, channel {channel_id} "
                            f"({pending_result_key or 'no result yet'}); starting a fresh GIF + market."
                        )
                    if not rate_limited:
                        from deps.bot_common_actions import send_match_start_gif

                        reserved_at = datetime.now(timezone.utc)
                        await data_access_set_last_match_start_gif_time(guild_id, channel_id, reserved_at)
                        # A fresh GIF now owns the dedup window: the previous match's map
                        # must not be able to bypass this window with a stale comparison.
                        data_access_clear_last_match_start_gif_finished_map(guild_id, channel_id)
                        print_log(
                            f"Reserved match start GIF send for guild {guild_id}, channel {channel_id} at {reserved_at.isoformat()}."
                        )
                        sent = await send_match_start_gif(
                            self.bot,
                            guild_id,
                            channel_id,
                            started_at=reserved_at,
                            match_fingerprint=match_fingerprint,
                            match_participant_ids=sorted(participant_ids),
                        )
                        if sent:
                            print_log(f"Posted match start GIF for guild {guild_id}, channel {channel_id}.")
                        else:
                            data_access_clear_last_match_start_gif_time(guild_id, channel_id)
                            data_access_clear_last_match_start_gif_finished_map(guild_id, channel_id)
                            print_log(
                                f"Match start GIF send did not post for guild {guild_id}, channel {channel_id}. Reservation cleared."
                            )
                    else:
                        print_log(
                            f"Match start GIF recently sent for guild {guild_id}, channel {channel_id}. Skipping."
                        )
        except asyncio.CancelledError:
            # Task was cancelled during sleep, this is expected
            pass
        except Exception as e:
            print_error_log(f"send_match_start_gif_debounced_cancellable_task: {e}")
        finally:
            await self._detach_debounced_task(task_key)

    async def _detach_debounced_task(self, task_key: str) -> None:
        """Drop the current task from the debounce map, unless a newer task already replaced it."""
        async with self.last_task_lock:
            if self.last_task.get(task_key) is asyncio.current_task():
                self.last_task.pop(task_key, None)

    async def update_match_start_gif_result_debounced(self, guild_id: int, channel_id: int) -> None:
        """Debounce stats.cc ranked score updates so multiple members do not race GIF regeneration."""
        key = f"matchgifresult-{guild_id}-{channel_id}"
        async with self.last_task_lock:
            if key in self.last_task:
                task = self.last_task.get(key)
                if task is not None:
                    task.cancel()
            self.last_task[key] = asyncio.create_task(
                self.update_match_start_gif_result_debounced_cancellable_task(guild_id, channel_id)
            )

    async def update_match_start_gif_result_debounced_cancellable_task(self, guild_id: int, channel_id: int) -> None:
        """Debounce result GIF updates so one ranked result produces one final image update."""
        try:
            await asyncio.sleep(4)
            await self._detach_debounced_task(f"matchgifresult-{guild_id}-{channel_id}")
            guild = self.bot.get_guild(guild_id)
            if guild is None:
                return
            from deps.bot_common_actions import try_update_match_start_gif_with_result

            await try_update_match_start_gif_with_result(self.bot, guild, channel_id)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            print_error_log(f"update_match_start_gif_result_debounced_cancellable_task: {e}")
        finally:
            # A cancelled predecessor must not remove its replacement from the debounce map.
            await self._detach_debounced_task(f"matchgifresult-{guild_id}-{channel_id}")

    async def auto_move_custom_game_debounced(self, guild_id: int, channel_id: int) -> None:
        """
        Handle the request for auto move custom game but if there is already a request, cancel it and wait again.
        The goal is to debounce and only act on the last operation
        """
        key = f"customgame-{guild_id}-{channel_id}"
        async with self.last_task_lock:
            if key in self.last_task:
                task = self.last_task.get(key)
                if task is not None:
                    task.cancel()  # Cancel any pending execution
            self.last_task[key] = asyncio.create_task(
                self.auto_move_custom_game_debounced_cancellable_task(guild_id, channel_id)
            )

    async def auto_move_custom_game_debounced_cancellable_task(self, guild_id: int, channel_id: int) -> None:
        """
        A task that can be cancelled and will wait for X seconds before sending the automatic message
        """
        try:
            lobby_channel_id, team1_channel_id, team2_channel_id = await data_access_get_custom_game_voice_channels(
                guild_id
            )
            if lobby_channel_id is None or team1_channel_id is None or team2_channel_id is None:
                print_warning_log(
                    f"auto_move_custom_game_debounced_cancellable_task: Custom game channel ids not configured for guild {guild_id}. Skipping."
                )
                return
            lobby_channel = await data_access_get_channel(lobby_channel_id)
            team1_channel = await data_access_get_channel(team1_channel_id)
            team2_channel = await data_access_get_channel(team2_channel_id)
            if lobby_channel is None or team1_channel is None or team2_channel is None:
                print_warning_log(
                    f"auto_move_custom_game_debounced_cancellable_task: One of the custom game channels not found for guild {guild_id}. Skipping."
                )
                return
            if channel_id not in [team1_channel.id, team2_channel.id]:
                print_warning_log(
                    f"auto_move_custom_game_debounced_cancellable_task: Channel {channel_id} is not a custom game team channel for guild {guild_id}. Skipping."
                )
                return
            await asyncio.sleep(
                2
            )  # Wait since many people might have the same update (10 people playing the custom game)
            # Voice channels; stubs type data_access_get_channel as TextChannel-only.
            await move_members_between_voice_channel(cast(Any, team1_channel), cast(Any, lobby_channel))
            await move_members_between_voice_channel(cast(Any, team2_channel), cast(Any, lobby_channel))
        except asyncio.CancelledError:
            pass  # Task was cancelled, cleanup will happen in finally
        except Exception as e:
            print_error_log(f"auto_move_custom_game_debounced_cancellable_task: Error moving custom game users: {e}")
        finally:
            async with self.last_task_lock:
                self.last_task.pop(
                    f"customgame-{guild_id}-{channel_id}", None
                )  # Remove the last task for the guild/channel

    @commands.Cog.listener()
    async def on_message(self, message) -> None:
        """
        Make the bot aware if someone mentions it in a message
        """
        # Ignore messages from the bot itself (do not archive the bot's own output)
        if message.author == self.bot.user:
            return

        await self._enqueue_message_archive_job(("create", serialize_discord_message(message, "gateway")))

        # @here education: mention_everyone is set for both @here and @everyone; only nudge on literal @here
        if (
            message.guild is not None
            and not message.author.bot
            and isinstance(message.channel, (discord.TextChannel, discord.Thread))
            and message.mention_everyone
            and "@here" in message.content
        ):
            if content_suggests_ten_man_lfg(message.content):
                reply = (
                    f"{message.author.mention} For 10-man / custom game LFG, `@here` is not the usual pattern — "
                    f"use `/{COMMAND_CUSTOM_GAME_LFG}` to ping subscribers and `/{COMMAND_CUSTOM_GAME_SUBSCRIBE}` "
                    "to join the notification list."
                )
            else:
                reply = (
                    f"{message.author.mention} For general LFG, try `/{COMMAND_LFG}` instead of `@here` "
                    "(you need to be in a voice channel for that command to work)."
                )
            try:
                await message.channel.send(reply)
            except discord.Forbidden as e:
                print_warning_log(f"on_message @here hint: missing permission to send in channel: {e}")
            except discord.HTTPException as e:
                print_error_log(f"on_message @here hint: HTTP error sending reply: {e}")

        # Check if the bot was mentioned
        if self.bot.user in message.mentions:
            if BotAISingleton().bot.is_running():
                await message.channel.send(
                    message.author.mention + " I am already working on a inquiry. Give me more time and try later."
                )
            else:
                message_ref = await message.channel.send(
                    message.author.mention
                    + " Hi! I am here to help you. Please wait a moment (might take a minute) while I process your request... I will edit this message with the response if I can figure it out."
                )
                try:
                    before_replied_msg = []
                    if message.reference is not None:
                        try:
                            replied_message = await message.channel.fetch_message(message.reference.message_id)
                        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                            replied_message = None
                        if replied_message is not None:
                            before_replied_msg = [
                                msg async for msg in message.channel.history(limit=8, before=replied_message.created_at)
                            ]
                    current_replied_msg = [message]
                    last_messages_channel = [msg async for msg in message.channel.history(limit=8)]
                    messages: list[discord.Message] = before_replied_msg + current_replied_msg + last_messages_channel
                    messages = list({m.id: m for m in messages}.values())
                    messages.sort(key=lambda m: m.created_at)
                    context = "\n".join(
                        f"{m.author.display_name} said: {self._normalize_message_mentions(m)}" for m in messages
                    )
                    user_rank = get_user_rank_siege(message.author)
                    bot_user = self.bot.user
                    if bot_user is None:
                        return
                    resolved_mentions = await self._resolve_user_mentions(message, bot_user.id)
                    response = await asyncio.to_thread(
                        lambda: asyncio.run(
                            BotAISingleton().bot.generate_answer_when_mentioning_bot(
                                message.guild.id if message.guild is not None else None,
                                context,
                                self._normalize_message_mentions(message),
                                resolved_mentions,
                                message.author.display_name,
                                message.author.id,
                                user_rank,
                            )
                        )
                    )
                    if response is not None:
                        response_text = response.text if isinstance(response, GraphResponse) else response
                        contents = self._build_ai_reply_contents("✅", message.author.mention, response_text)
                        edit_content = contents[0]
                        followup_contents = contents[1:]
                        print_log(
                            "on_message: Editing AI placeholder with successful response "
                            f"(message_id={message_ref.id}, response_len={len(response_text)}, "
                            f"content_len={len(edit_content)}, followup_count={len(followup_contents)})."
                        )
                        await message_ref.edit(
                            content=edit_content,
                            allowed_mentions=discord.AllowedMentions.none(),
                        )
                        print_log(f"on_message: Successfully edited AI response message {message_ref.id}.")
                        if isinstance(response, GraphResponse):
                            await message.channel.send(
                                content="Graph attached.",
                                file=discord.File(fp=io.BytesIO(response.image_bytes), filename=response.filename),
                                allowed_mentions=discord.AllowedMentions.none(),
                            )
                        for index, followup_content in enumerate(followup_contents, start=1):
                            await message.channel.send(
                                content=followup_content,
                                allowed_mentions=discord.AllowedMentions.none(),
                            )
                            print_log(
                                "on_message: Successfully sent AI follow-up message "
                                f"{index}/{len(followup_contents)} for placeholder {message_ref.id}."
                            )
                    else:
                        content = self._build_ai_reply_contents(
                            "⛔",
                            message.author.mention,
                            "I am sorry, I could not process your request.",
                        )[0]
                        print_log(
                            f"on_message: Editing AI placeholder with failure response (message_id={message_ref.id})."
                        )
                        await message_ref.edit(
                            content=content,
                            allowed_mentions=discord.AllowedMentions.none(),
                        )
                        print_log(f"on_message: Successfully edited AI failure message {message_ref.id}.")
                except Exception as e:
                    print_error_log(f"on_message: Error processing message: {e}")
                    content = self._build_ai_reply_contents(
                        "⛔",
                        message.author.mention,
                        "I am sorry, I encountered an error while processing your request.",
                    )[0]
                    try:
                        await message_ref.edit(
                            content=content,
                            allowed_mentions=discord.AllowedMentions.none(),
                        )
                        print_log(f"on_message: Successfully edited AI error message {message_ref.id}.")
                    except Exception as edit_error:
                        print_error_log(f"on_message: Failed to edit AI error message {message_ref.id}: {edit_error}")
        # Make sure other commands still work
        await self.bot.process_commands(message)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        """Archive edited message content for moderation investigations."""
        if after.author == self.bot.user:
            return
        await self._enqueue_message_archive_job(
            (
                "edit",
                (
                    serialize_discord_message(before, "gateway"),
                    serialize_discord_message(after, "gateway"),
                ),
            )
        )

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message) -> None:
        """Retain cached message content and mark it deleted."""
        if message.author == self.bot.user:
            return
        await self._enqueue_message_archive_job(("delete_payload", serialize_discord_message(message, "gateway")))

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        """Mark deleted messages even when the full message was not cached."""
        cached_message = getattr(payload, "cached_message", None)
        if cached_message is not None:
            if cached_message.author == self.bot.user:
                return
            await self._enqueue_message_archive_job(
                ("delete_payload", serialize_discord_message(cached_message, "gateway"))
            )
        else:
            await self._enqueue_message_archive_job(
                (
                    "delete_marker",
                    (
                        payload.message_id,
                        payload.channel_id,
                        payload.guild_id,
                    ),
                )
            )


async def setup(bot):
    """Setup function to add this cog to the bot"""
    await bot.add_cog(MyEventsCog(bot))
