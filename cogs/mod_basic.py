"""
Basic moderator commands
"""

import asyncio
import io
from datetime import datetime, timedelta, timezone
import discord
from discord.ext import commands
from discord import app_commands
from cogs.events import MyEventsCog
from deps.app_command_checks import admin_only
from deps.bot_common_actions import refresh_current_rank_roles_cross_guilds, send_daily_question_to_a_guild
from deps.values import (
    COMMAND_AI_CONTEXT_CLEAR,
    COMMAND_AI_CONTEXT_EDIT,
    COMMAND_AI_CONTEXT_VIEW,
    COMMAND_DAILY_STATS,
    COMMAND_FORCE_SEND,
    COMMAND_GENERATE_AI_SUMMARY,
    COMMAND_GUILD_VOICE_CHANNEL_CURRENT_ACTIVITY,
    COMMAND_MOD_BOT_PERMISSION,
    COMMAND_REFRESH_ACTIVE_RANKS,
    COMMAND_RESET_RANK,
    COMMAND_TEST_JOIN,
    COMMAND_VERSION,
    COMMAND_RESET_CACHE,
    COMMAND_TRACKER_STATUS,
    COMMAND_GUILD_ENABLE_BOT_VOICE,
    COMMAND_TEST_MATCH_START_GIF,
    MATCH_START_GIF_DELETE_AFTER_SECONDS,
)
from deps.functions import (
    get_sha,
)
from deps.data_access import (
    data_access_get_channel,
    data_access_clear_guild_ai_context,
    data_access_get_custom_game_voice_channels,
    data_access_get_guild_ai_context,
    data_access_get_guild_voice_channel_ids,
    data_access_get_main_text_channel_id,
    data_access_reset_guild_cache,
    data_access_set_bot_voice_first_user,
)
from deps.mybot import MyBot
from deps.log import print_error_log, print_log, print_warning_log
from deps.siege import (
    NO_RANK_ROLE,
    get_any_siege_activity,
    get_siege_activity,
    get_statscc_activity,
    is_no_rank_role,
    parse_statscc_ranked_score_from_activity,
    siege_ranks,
)
from deps.functions_stats import send_daily_stats_to_a_guild
from deps.match_start_gif import generate_match_start_gif
from deps.tracker_block_alert import build_tracker_block_message
from deps.tracker_pacing import tracker_block_consecutive_blocks, tracker_block_remaining_seconds
from deps.tracker_probe import STATE_LABELS, probe_tracker_api
from deps.ai.ai_functions import BotAISingleton
from deps.ai.ai_bot_functions import split_message_at_paragraphs
from ui.tracker_block_view import TrackerBlockView


class ModBasic(commands.Cog):
    """Basic moderator commands"""

    def __init__(self, bot: MyBot):
        self.bot = bot

    async def _send_ephemeral_text_chunks(
        self, interaction: discord.Interaction, title: str, text: str, empty_message: str
    ) -> None:
        """
        Send long ephemeral text by splitting it into Discord-safe chunks.
        """
        normalized_text = text.strip()
        if normalized_text == "":
            await interaction.followup.send(empty_message, ephemeral=True)
            return

        chunks = split_message_at_paragraphs(normalized_text, max_length=1800)
        for index, chunk in enumerate(chunks):
            prefix = f"{title}\n" if index == 0 else ""
            await interaction.followup.send(prefix + f"```text\n{chunk}\n```", ephemeral=True)

    @staticmethod
    def _is_admin_or_mod(member: discord.Member) -> bool:
        """Return True when a member is an administrator or has the Mod role."""
        if member.guild_permissions.administrator:
            return True
        return any(role.name == "Mod" for role in member.roles)

    @staticmethod
    def _bot_can_manage_member_roles(guild: discord.Guild, member: discord.Member) -> bool:
        """
        Return True when the bot may add or remove roles on this member.
        Fails for the guild owner and members whose top role is at or above the bot's top role (e.g. Mods).
        """
        if member.id == guild.owner_id:
            return False
        bot_member = guild.me
        if bot_member is None:
            return False
        return member.top_role.position < bot_member.top_role.position

    @staticmethod
    def _bot_manageable_roles(guild: discord.Guild, roles: list[discord.Role]) -> list[discord.Role]:
        """Return roles the bot is allowed to assign or remove (below bot top role, not managed)."""
        bot_member = guild.me
        if bot_member is None:
            return []
        return [role for role in roles if not role.managed and role.position < bot_member.top_role.position]

    @app_commands.command(name=COMMAND_VERSION)
    @admin_only
    async def show_version(self, interaction: discord.Interaction):
        """Show the version of the bot"""
        await interaction.response.defer(ephemeral=True)
        sha = get_sha()
        await interaction.followup.send(f"Version: {sha}", ephemeral=True)

    @app_commands.command(name=COMMAND_TRACKER_STATUS)
    @admin_only
    async def tracker_status(self, interaction: discord.Interaction):
        """Check whether tracker.gg is reachable right now with one live request"""
        await interaction.response.defer(ephemeral=True)
        remaining = tracker_block_remaining_seconds()
        lines = []
        if remaining > 0:
            lines.append(
                f"Cooldown: {remaining / 60:.0f} min left "
                f"({tracker_block_consecutive_blocks()} Warden block(s) in a row)."
            )
        else:
            lines.append("Cooldown: none.")
        result = await asyncio.to_thread(probe_tracker_api)
        lines.append(f"Probe: {STATE_LABELS.get(result['state'], result['state'])} - {result['detail']}")
        if result["state"] == "challenge":
            lines.append(build_tracker_block_message(remaining))
        if result["state"] in ("challenge", "blocked"):
            await interaction.followup.send("\n".join(lines), ephemeral=True, view=TrackerBlockView())
            return
        await interaction.followup.send("\n".join(lines), ephemeral=True)

    @app_commands.command(name=COMMAND_RESET_CACHE)
    @admin_only
    async def reset_cache(self, interaction: discord.Interaction):
        """
        An administrator can reset the cache for the guild
        """
        if interaction.guild is None:
            print_error_log(
                f"reset_cache: No guild available for user {interaction.user.display_name}({interaction.user.id})."
            )
            await interaction.response.send_message("Cannot perform this operation in this guild.", ephemeral=True)
            return
        guild = interaction.guild
        guild_id = guild.id
        if interaction.user.id == guild.owner_id:
            data_access_reset_guild_cache(guild_id)
            await interaction.response.send_message("Cached flushed", ephemeral=True)
        else:
            await interaction.response.send_message(
                "Only the owner of the guild can reset the cache",
                ephemeral=True,
            )

    @app_commands.command(name=COMMAND_RESET_RANK)
    async def reset_rank_roles(self, interaction: discord.Interaction):
        """
        Reset all human guild members to the Unranked role for the start of a new season.
        Bot accounts are not modified.
        """
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            print_error_log(
                f"reset_rank_roles: No guild available for user {interaction.user.display_name}({interaction.user.id})."
            )
            await interaction.response.send_message("Cannot perform this operation in this guild.", ephemeral=True)
            return
        if not self._is_admin_or_mod(interaction.user):
            await interaction.response.send_message(
                "Only administrators or users with the Mod role can reset ranks.",
                ephemeral=True,
            )
            return

        guild = interaction.guild
        no_rank_role = next((role for role in guild.roles if role.name == NO_RANK_ROLE), None)
        if no_rank_role is None:
            await interaction.response.send_message(
                f"The guild does not have a role named `{NO_RANK_ROLE}`.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        updated_count = 0
        skipped_count = 0
        skipped_hierarchy_count = 0
        failed_count = 0
        rank_role_names = set(siege_ranks)
        bot_member = guild.me
        if bot_member is None:
            await interaction.followup.send("Bot member is not available in this guild.", ephemeral=True)
            return
        if no_rank_role.position >= bot_member.top_role.position:
            await interaction.followup.send(
                f"The bot's highest role must be above `{NO_RANK_ROLE}` to reset ranks.",
                ephemeral=True,
            )
            return
        members_by_id = {member.id: member for member in guild.members}
        try:
            async for member in guild.fetch_members(limit=None):
                members_by_id[member.id] = member
        except discord.Forbidden:
            print_warning_log(f"reset_rank_roles: Missing permission to fetch all members in {guild.name}.")
            await interaction.followup.send(
                "Could not fetch the full member list, so the rank reset was aborted.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as e:
            print_warning_log(f"reset_rank_roles: Could not fetch all members in {guild.name}: {e}")
            await interaction.followup.send(
                "Could not fetch the full member list, so the rank reset was aborted.",
                ephemeral=True,
            )
            return

        human_members = [member for member in members_by_id.values() if not member.bot]
        bots_ignored = len(members_by_id) - len(human_members)

        reset_reason = "Mod reset ranks for the start of a new season."

        for member in human_members:
            if not self._bot_can_manage_member_roles(guild, member):
                skipped_hierarchy_count += 1
                print_log(
                    f"reset_rank_roles: Skipping {member.display_name} in {guild.name} "
                    f"(top role {member.top_role.name} is not below the bot role)."
                )
                continue

            rank_roles_to_remove = self._bot_manageable_roles(
                guild,
                [role for role in member.roles if role.name in rank_role_names and not is_no_rank_role(role.name)],
            )
            needs_unranked = no_rank_role not in member.roles
            if len(rank_roles_to_remove) == 0 and not needs_unranked:
                skipped_count += 1
                continue

            try:
                if rank_roles_to_remove:
                    try:
                        await member.remove_roles(*rank_roles_to_remove, reason=reset_reason)
                    except discord.Forbidden:
                        for role in rank_roles_to_remove:
                            await member.remove_roles(role, reason=reset_reason)
                if needs_unranked:
                    await member.add_roles(no_rank_role, reason=reset_reason)
                updated_count += 1
                if updated_count % 25 == 0:
                    await asyncio.sleep(1)
            except discord.Forbidden:
                failed_count += 1
                managed_role_names = [role.name for role in member.roles if role.managed]
                print_warning_log(
                    f"reset_rank_roles: Missing permission to update rank roles for {member.display_name} "
                    f"in {guild.name} (bot top role position {bot_member.top_role.position}, "
                    f"member top role {member.top_role.name} position {member.top_role.position}, "
                    f"managed roles on member: {managed_role_names or 'none'}, "
                    f"rank roles targeted: {[role.name for role in rank_roles_to_remove]})."
                )
            except discord.HTTPException as e:
                failed_count += 1
                print_error_log(f"reset_rank_roles: Failed updating {member.display_name} in {guild.name}: {e}")

        summary = (
            f"Rank reset complete. Updated {updated_count} human member(s), "
            f"skipped {skipped_count} (already {NO_RANK_ROLE}), failed {failed_count}."
        )
        if skipped_hierarchy_count:
            summary += (
                f" Skipped {skipped_hierarchy_count} member(s) whose top role is Mod/admin "
                f"(above the bot — reset those manually or raise the bot role)."
            )
        if bots_ignored:
            summary += f" Ignored {bots_ignored} bot(s)."
        await interaction.followup.send(summary, ephemeral=True)

    @app_commands.command(name=COMMAND_REFRESH_ACTIVE_RANKS)
    @app_commands.describe(hours="How many hours back to look for active players (default 24)")
    async def refresh_active_rank_roles(
        self,
        interaction: discord.Interaction,
        hours: app_commands.Range[int, 1, 168] = 24,
    ):
        """
        Refresh current-season rank roles for users active in this guild over the selected window.
        """
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            print_error_log(
                f"refresh_active_rank_roles: No guild available for user "
                f"{interaction.user.display_name}({interaction.user.id})."
            )
            await interaction.response.send_message("Cannot perform this operation in this guild.", ephemeral=True)
            return
        if not self._is_admin_or_mod(interaction.user):
            await interaction.response.send_message(
                "Only administrators or users with the Mod role can refresh active ranks.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        end_time = datetime.now(timezone.utc)
        begin_time = end_time - timedelta(hours=hours)
        summary = await refresh_current_rank_roles_cross_guilds(
            begin_time,
            end_time,
            self.bot,
            guild=interaction.guild,
            include_connected_voice=False,
        )
        await interaction.followup.send(
            "Rank refresh complete for users active in the last "
            f"{hours} hour(s). Candidates: {summary.candidates}, updated: {summary.updated}, "
            f"skipped no linked active account: {summary.skipped_no_account}, "
            f"skipped not in this guild: {summary.skipped_not_in_guild}, failed: {summary.failed}.",
            ephemeral=True,
        )

    @app_commands.command(name=COMMAND_GUILD_ENABLE_BOT_VOICE)
    @admin_only
    async def enable_voice_bot(self, interaction: discord.Interaction, enable: bool):
        """Activate or deactivate the bot voice message"""
        if interaction.guild is None:
            print_error_log(
                f"enable_voice_bot: No guild available for user {interaction.user.display_name}({interaction.user.id})."
            )
            await interaction.response.send_message("Cannot perform this operation in this guild.", ephemeral=True)
            return
        guild = interaction.guild
        data_access_set_bot_voice_first_user(guild.id, enable)
        await interaction.response.send_message(f"The bot status to voice is {enable}", ephemeral=True)

    @app_commands.command(name=COMMAND_FORCE_SEND)
    @admin_only
    async def force_send_daily(self, interaction: discord.Interaction):
        """Apply the schedule for user who scheduled using the /addschedule command"""
        if interaction.guild is None:
            print_error_log(
                f"force_send_daily: No guild available for user {interaction.user.display_name}({interaction.user.id})."
            )
            await interaction.response.send_message("Cannot perform this operation in this guild.", ephemeral=True)
            return
        guild = interaction.guild
        await interaction.response.defer(ephemeral=True)
        await send_daily_question_to_a_guild(self.bot, guild)
        await interaction.followup.send("Force sending", ephemeral=True)

    @app_commands.command(name=COMMAND_TEST_JOIN)
    @admin_only
    async def test_join(self, interaction: discord.Interaction):
        """
        Simulate a member joining the server for local testing.
        """
        if interaction.guild is None:
            print_error_log(
                f"test_join: No guild available for user {interaction.user.display_name}({interaction.user.id})."
            )
            await interaction.response.send_message("Cannot perform this operation in this guild.", ephemeral=True)
            return
        guild = interaction.guild
        if interaction.user.id == guild.owner_id:
            fake_member = interaction.user  # Use the command invoker as the fake member
            cog = self.bot.cogs.get("MyEventsCog")
            if cog is None or not isinstance(cog, MyEventsCog) or not isinstance(fake_member, discord.Member):
                print_error_log("test_join: MyEventsCog not found. Skipping.")
                await interaction.response.send_message("MyEventsCog not found. Skipping.", ephemeral=True)
                return
            await cog.on_member_join(fake_member)

    @app_commands.command(name=COMMAND_GUILD_VOICE_CHANNEL_CURRENT_ACTIVITY)
    @admin_only
    async def check_activity(self, interaction: discord.Interaction):
        """Apply the schedule for user who scheduled using the /addschedule command"""
        if interaction.guild is None:
            print_error_log(
                f"check_activity: No guild available for user {interaction.user.display_name}({interaction.user.id})."
            )
            await interaction.response.send_message("Cannot perform this operation in this guild.", ephemeral=True)
            return
        guild = interaction.guild
        await interaction.response.defer(ephemeral=True)
        voice_channel_ids = await data_access_get_guild_voice_channel_ids(interaction.guild.id)
        if voice_channel_ids is None:
            print_warning_log(f"check_activity:`Voice channel not set for guild {guild.name}. Skipping.")
            await interaction.followup.send("No voice channel found", ephemeral=True)
            return

        msg = []
        for voice_channel_id in voice_channel_ids:
            voice_channel = await data_access_get_channel(voice_channel_id)
            # voice_channel = discord.utils.get(interaction.guild.voice_channels, id=voice_channel_id)
            if voice_channel is None:
                print_warning_log(
                    f"check_activity: Voice channel configured but not found in the guild {guild.name}. Skipping."
                )
                continue
            for member in voice_channel.members:
                activity = get_any_siege_activity(member)
                if activity is None:
                    continue
                native = get_siege_activity(member)
                statscc = get_statscc_activity(member)
                parsed_ranked = parse_statscc_ranked_score_from_activity(statscc) if statscc else None
                score = ""
                if parsed_ranked is not None:
                    score = f" ranked_score={parsed_ranked.our_score}-{parsed_ranked.their_score}"
                msg.append(
                    f"{voice_channel.name} has {member.display_name} playing {activity.name} and {activity.details}"
                    f" [chosen={activity.name!r} native={native.details if native else None!r}"
                    f" stats.cc={statscc.details if statscc else None!r}{score}]"
                )
        if len(msg) == 0:
            await interaction.followup.send("No activity found", ephemeral=True)
        else:
            msg_str = "\n".join(msg)
            await interaction.followup.send(msg_str, ephemeral=True)

    @app_commands.command(name=COMMAND_DAILY_STATS)
    @admin_only
    async def send_stats_to_server(self, interaction: discord.Interaction, stats_id: int):
        """
        Send a specific stats to the server
        """
        if interaction.guild is None:
            print_error_log(
                f"""send_stats_to_server: No guild available for user {interaction.user.display_name}({interaction.user.id})."""
            )
            await interaction.response.send_message("Cannot perform this operation in this guild.", ephemeral=True)
            return
        guild = interaction.guild
        await interaction.response.defer(ephemeral=True)
        sent = await send_daily_stats_to_a_guild(guild, stats_id)
        if sent:
            await interaction.followup.send(f"Stats {stats_id} sent.", ephemeral=True)
        else:
            await interaction.followup.send(
                f"Stats {stats_id} was not sent: the id is retired or unavailable for the current data provider.",
                ephemeral=True,
            )

    @app_commands.command(name=COMMAND_GENERATE_AI_SUMMARY)
    @admin_only
    async def generate_ai_summary(self, interaction: discord.Interaction, hours: int = 24):
        """
        Generate an AI summary of the matches.
        """
        if interaction.guild is None:
            print_error_log(
                f"""generate_ai_summary: No guild available for user {interaction.user.display_name}({interaction.user.id})."""
            )
            await interaction.response.send_message("Cannot perform this operation in this guild.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        if guild is None:
            print_error_log("generate_ai_summary: Guild is None.")
            return
        guild_id = guild.id
        channel_id = await data_access_get_main_text_channel_id(guild_id)
        if channel_id is None:
            print_error_log(
                f"\t⚠️ generate_ai_summary: Channel id (main text) not found for guild {guild.name}. Skipping."
            )
            return
        channel = await data_access_get_channel(channel_id)
        if channel is None:
            print_error_log(f"\t⚠️ generate_ai_summary: Channel not found for guild {guild.name}. Skipping.")
            return

        msg = await BotAISingleton().generate_message_summary_matches_async(guild.id, hours)
        if msg == "":
            await interaction.followup.send("Error while generating the summary", ephemeral=True)
            return
        # Split the message into chunks at paragraph boundaries to avoid breaking mid-paragraph
        chunks = split_message_at_paragraphs(msg)
        # Send each chunk as a separate message
        for chunk in chunks:
            await channel.send(content=chunk)
        await interaction.followup.send("Done", ephemeral=True)

    @app_commands.command(name=COMMAND_AI_CONTEXT_VIEW)
    @admin_only
    async def view_ai_context(self, interaction: discord.Interaction):
        """
        Display the permanent AI context configured for this guild.
        """
        if interaction.guild is None:
            await interaction.response.send_message("Cannot perform this operation in this guild.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        context = await data_access_get_guild_ai_context(interaction.guild.id)
        await self._send_ephemeral_text_chunks(
            interaction,
            "Current permanent AI context:",
            "" if context is None else context,
            "No permanent AI context is configured for this guild.",
        )

    @app_commands.command(name=COMMAND_AI_CONTEXT_EDIT)
    @app_commands.describe(instruction="Describe how to add, rewrite, or remove permanent AI knowledge")
    @admin_only
    async def edit_ai_context(self, interaction: discord.Interaction, instruction: str):
        """
        Update the permanent AI context using a natural-language instruction.
        """
        if interaction.guild is None:
            await interaction.response.send_message("Cannot perform this operation in this guild.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        updated_context = await BotAISingleton().update_guild_ai_context(interaction.guild.id, instruction)
        if updated_context is None:
            await interaction.followup.send(
                "Failed to update the permanent AI context because the new value could not be persisted.",
                ephemeral=True,
            )
            return

        if updated_context == "":
            await interaction.followup.send(
                "Permanent AI context updated. The document is now empty.",
                ephemeral=True,
            )
            return

        await self._send_ephemeral_text_chunks(
            interaction,
            "Permanent AI context updated:",
            updated_context,
            "Permanent AI context updated. The document is now empty.",
        )

    @app_commands.command(name=COMMAND_AI_CONTEXT_CLEAR)
    @app_commands.describe(confirm="Set to true to clear the permanent AI context for this guild")
    @admin_only
    async def clear_ai_context(self, interaction: discord.Interaction, confirm: bool = False):
        """
        Clear the permanent AI context configured for this guild.
        """
        if interaction.guild is None:
            await interaction.response.send_message("Cannot perform this operation in this guild.", ephemeral=True)
            return

        if not confirm:
            await interaction.response.send_message(
                "Permanent AI context was not cleared. Pass confirm=true to clear it.",
                ephemeral=True,
            )
            return

        data_access_clear_guild_ai_context(interaction.guild.id)
        await interaction.response.send_message("Permanent AI context cleared.", ephemeral=True)

    @app_commands.command(name=COMMAND_MOD_BOT_PERMISSION)
    @admin_only
    async def mod_bot_permission(self, interaction: discord.Interaction):
        """
        Check the bot permissions in the server.
        """
        if interaction.guild is None:
            print_error_log(
                f"""mod_bot_permission: No guild available for user {interaction.user.display_name}({interaction.user.id})."""
            )
            await interaction.response.send_message("Cannot perform this operation in this guild.", ephemeral=True)
            return
        guild = interaction.guild
        await interaction.response.defer(ephemeral=True)
        bot_member = guild.me
        if bot_member is None:
            print_error_log(f"mod_bot_permission: Bot member not found in guild {guild.name}.")
            await interaction.followup.send("Bot member not found in this guild.", ephemeral=True)
            return
        permissions = bot_member.guild_permissions
        perm_list = [perm for perm, value in permissions if value]
        perm_str = "\n".join(perm_list)
        await interaction.followup.send(f"Bot permissions in this guild:\n{perm_str}", ephemeral=True)
        # Check for the 10-man custom game required permissions
        guild = interaction.guild
        guild_id = guild.id
        lobby_channel_id, team1_channel_id, team2_channel_id = await data_access_get_custom_game_voice_channels(
            guild_id
        )
        if lobby_channel_id is None or team1_channel_id is None or team2_channel_id is None:
            await interaction.followup.send(
                "Custom game voice channels are not configured for this server.", ephemeral=True
            )
            return
        lobby_channel = await data_access_get_channel(lobby_channel_id)
        team1_channel = await data_access_get_channel(team1_channel_id)
        team2_channel = await data_access_get_channel(team2_channel_id)
        if lobby_channel is None or team1_channel is None or team2_channel is None:
            await interaction.followup.send(
                "Could not load custom game voice channels (channels missing).", ephemeral=True
            )
            return
        permissions_lobby = lobby_channel.permissions_for(bot_member)
        permissions_team1 = team1_channel.permissions_for(bot_member)
        permissions_team2 = team2_channel.permissions_for(bot_member)
        perm_list_lobby = [perm for perm, value in permissions_lobby if value]
        perm_list_team1 = [perm for perm, value in permissions_team1 if value]
        perm_list_team2 = [perm for perm, value in permissions_team2 if value]
        key = "move_members"
        await interaction.followup.send(
            f"Bot permissions to move members voice channels:\n"
            f"Lobby: {key in perm_list_lobby}\n"
            f"Team 1: {key in perm_list_team1}\n"
            f"Team 2: {key in perm_list_team2}",
            ephemeral=True,
        )

    @app_commands.command(name=COMMAND_TEST_MATCH_START_GIF)
    @app_commands.describe(
        member1="First member",
        member2="Second member (optional)",
        member3="Third member (optional)",
        member4="Fourth member (optional)",
        member5="Fifth member (optional)",
    )
    @admin_only
    async def test_match_start_gif(
        self,
        interaction: discord.Interaction,
        member1: discord.Member,
        member2: discord.Member | None = None,
        member3: discord.Member | None = None,
        member4: discord.Member | None = None,
        member5: discord.Member | None = None,
    ):
        """Test the match start GIF generation with specified members"""
        await interaction.response.defer(ephemeral=True)

        # Collect all provided members
        members = [m for m in [member1, member2, member3, member4, member5] if m is not None]

        if not members:
            await interaction.followup.send("❌ You must specify at least one member!", ephemeral=True)
            return

        try:
            # Get main text channel
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.followup.send("This command must be used in a server.", ephemeral=True)
                return
            text_channel_id = await data_access_get_main_text_channel_id(guild_id)
            if text_channel_id is None:
                await interaction.followup.send(
                    "❌ Main text channel not configured! Use /modtextmainchannel first.", ephemeral=True
                )
                return
            text_channel = await data_access_get_channel(text_channel_id)

            if not text_channel:
                await interaction.followup.send(
                    "❌ Main text channel not configured! Use /modtextmainchannel first.", ephemeral=True
                )
                return

            # Generate GIF
            await interaction.followup.send(
                f"🎨 Generating match start GIF for {len(members)} member(s)...", ephemeral=True
            )

            gif_bytes = await generate_match_start_gif(members, guild_id, self.bot.guild_emoji.get(guild_id, {}))

            if not gif_bytes:
                await interaction.followup.send("❌ Failed to generate GIF!", ephemeral=True)
                return

            # Send to Discord with automatic deletion
            file = discord.File(fp=io.BytesIO(gif_bytes), filename="match_start_test.gif")
            await text_channel.send(
                f"🎮 **Test Match Start GIF** (triggered by {interaction.user.mention})\n"
                f"Players: {', '.join([m.mention for m in members])}",
                file=file,
                delete_after=MATCH_START_GIF_DELETE_AFTER_SECONDS,
            )

            await interaction.followup.send(
                f"✅ Match start GIF posted to {text_channel.mention}!\n"
                f"Generated for {len(members)} member(s). "
                f"(Auto-deletes after {MATCH_START_GIF_DELETE_AFTER_SECONDS // 60} minutes)",
                ephemeral=True,
            )

        except Exception as e:
            print_error_log(f"test_match_start_gif: Error: {e}")
            await interaction.followup.send(f"❌ Error generating GIF: {str(e)}", ephemeral=True)


async def setup(bot):
    """Setup function to add this cog to the bot"""
    await bot.add_cog(ModBasic(bot))
