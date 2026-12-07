"""Standalone Tourney signups backed by a Discord role."""

import asyncio
from collections import defaultdict
from dataclasses import dataclass, replace
from io import BytesIO
from sqlite3 import Error as SQLiteError

import discord
from discord import app_commands
from discord.ext import commands

from deps.cache import get_cache, set_cache
from deps.log import print_error_log

TOURNEY_ROLE_ID = 1579259660849119242
POST_CACHE_KEY = "GuildTourneySignupPost"
MISSING_ROLE = "The Tourney signup role does not exist in this server."
ROLE_PERMISSIONS = "I need Manage Roles and a bot role above the Tourney role to update signups."
STORAGE_ERROR = "I couldn't access the saved Tourney signup state. Please try again later."
ROSTER_FIELD_PREFIX = "Signed up · "
ROSTER_FIELD_LIMIT = 1024


@dataclass(frozen=True)
class SignupPost:
    """The last signup post for a guild, kept even after signups close."""

    channel_id: int
    message_id: int
    is_open: bool = True

    @classmethod
    async def load(cls, guild_id: int) -> "SignupPost | None":
        """Read the current signup state from persistent storage."""
        record = await get_cache(False, f"{POST_CACHE_KEY}:{guild_id}")
        return cls(*record) if record is not None else None

    async def save(self, guild_id: int) -> bool:
        """Store the state without expiration and confirm the write succeeded."""
        set_cache(False, f"{POST_CACHE_KEY}:{guild_id}", (self.channel_id, self.message_id, self.is_open))
        # The cache logs write failures rather than raising. Don't report a publish or close that wasn't saved.
        return await self.load(guild_id) == self


class TourneySignupView(discord.ui.View):
    """Persistent buttons shared by all Tourney signup posts."""

    def __init__(self, cog: "TourneySignups") -> None:
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Join Tourney", style=discord.ButtonStyle.primary, custom_id="tourney:signup:join")
    async def join(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        """Give the clicking player the Tourney role."""
        await self.cog.change_signup(interaction, joining=True)

    @discord.ui.button(label="Withdraw", style=discord.ButtonStyle.secondary, custom_id="tourney:signup:withdraw")
    async def withdraw(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        """Remove the clicking player's Tourney role."""
        await self.cog.change_signup(interaction, joining=False)


def _role_members(guild: discord.Guild) -> list[discord.Member]:
    """Return the guild's cached members that currently hold the Tourney role.

    Use the member cache (the bot enables the Members intent) instead of fetch_members:
    the latter paginates the whole guild with a 1 request/second budget, which is too
    slow to run on every signup click.
    """
    return [member for member in guild.members if member.get_role(TOURNEY_ROLE_ID) is not None]


def _sorted_members(members: list[discord.Member]) -> list[discord.Member]:
    """Sort a roster by display name, then id, for a stable post listing."""
    return sorted(members, key=lambda member: (member.display_name.casefold(), member.id))


def _roster_value(members: list[discord.Member]) -> str:
    """Render members as a compact bullet list that fits one Discord embed field."""
    if not members:
        return "No one has joined yet."
    names = [
        f"• {discord.utils.escape_markdown(discord.utils.escape_mentions(member.display_name))}" for member in members
    ]
    shown: list[str] = []
    for index, name in enumerate(names):
        remaining = len(names) - index - 1
        trailer = f"\n…and {remaining} more" if remaining else ""
        candidate = "\n".join([*shown, name])
        if shown and len(candidate) + len(trailer) > ROSTER_FIELD_LIMIT:
            break
        shown.append(name)
    value = "\n".join(shown)
    remaining = len(names) - len(shown)
    if remaining:
        value += f"\n…and {remaining} more"
    return value


def _roster_field(members: list[discord.Member]) -> tuple[str, str]:
    """Build the name and value for the signed-up list field."""
    return f"{ROSTER_FIELD_PREFIX}{len(members)}", _roster_value(members)


def _signup_embed(details: str | None = None, members: list[discord.Member] | None = None) -> discord.Embed:
    description = "The Tourney role marks your entry and gives you access as Tourney channels open."
    if details and details.strip():
        description += f"\n\n**Announcement**\n{details.strip()}"
    embed = (
        discord.Embed(title="🏆 Tourney Signups", description=description, color=discord.Color.blurple())
        .add_field(
            name="How to sign up",
            value=(
                "**Join Tourney** to sign up and get the Tourney role.\n"
                "**Withdraw** to cancel your entry and remove the role."
            ),
            inline=False,
        )
        .set_footer(text="TOURNEY  •  SIGNUPS OPEN")
    )
    if members is not None:
        name, value = _roster_field(members)
        embed.add_field(name=name, value=value, inline=False)
    return embed


def _role_is_assignable(guild: discord.Guild, role: discord.Role) -> bool:
    bot_member = guild.me
    return bot_member is not None and bot_member.guild_permissions.manage_roles and role.is_assignable()


@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
class TourneySignups(commands.GroupCog, group_name="tourney", group_description="Manage standalone Tourney signups"):
    """Publish, inspect, and close role-backed signups without creating a bracket."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.signup_view: TourneySignupView | None = None
        self._locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def cog_load(self) -> None:
        """Register a fallback for existing posts without sending any messages."""
        self.signup_view = TourneySignupView(self)
        self.bot.add_view(self.signup_view)

    async def cog_unload(self) -> None:
        """Unregister the fallback when the cog is removed or reloaded."""
        if self.signup_view is not None:
            self.signup_view.stop()

    @app_commands.command(name="publish")
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.describe(channel="Text channel for the signup post", details="Optional announcement details")
    async def publish(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        details: app_commands.Range[str, 1, 1500] | None = None,
    ) -> None:
        """Publish a Tourney signup post with Join Tourney and Withdraw buttons."""
        guild = interaction.guild
        if guild is None or channel.guild.id != guild.id:
            await interaction.response.send_message("Choose a text channel in this server.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        response = await self.publish_post(channel, details)
        await interaction.followup.send(response, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    async def publish_post(self, channel: discord.TextChannel, details: str | None = None) -> str:
        """Publish to a guild channel, serializing with clicks and other administrative actions."""
        guild = channel.guild
        try:
            async with self._locks[guild.id]:
                return await self._publish_post(guild, channel, details)
        except SQLiteError as exc:
            print_error_log(f"Tourney: could not publish signup in guild {guild.id}: {exc}")
            return STORAGE_ERROR

    async def _publish_post(self, guild: discord.Guild, channel: discord.TextChannel, details: str | None) -> str:
        role = guild.get_role(TOURNEY_ROLE_ID)
        if role is None:
            return MISSING_ROLE
        bot_member = guild.me
        if bot_member is None or not _role_is_assignable(guild, role):
            return ROLE_PERMISSIONS

        conflict = await self._publish_conflict(guild.id)
        if conflict:
            return conflict
        permissions = channel.permissions_for(bot_member)
        if not all(
            (
                permissions.view_channel,
                permissions.send_messages,
                permissions.embed_links,
                permissions.read_message_history,
            )
        ):
            return "In that channel, I need View Channel, Send Messages, Embed Links, and Read Message History."

        # Stop the rendering copy so only the cog-level persistent view handles clicks.
        view = TourneySignupView(self)
        view.stop()
        try:
            message = await channel.send(
                embed=_signup_embed(details, _sorted_members(_role_members(guild))),
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            return "I couldn't publish the signup post. Check the channel and my permissions, then try again."
        return await self._save_published_post(guild.id, message)

    async def _publish_conflict(self, guild_id: int) -> str | None:
        existing = await SignupPost.load(guild_id)
        if not existing or not existing.is_open:
            return None
        try:
            message = await self._fetch_post(guild_id, existing)
        except discord.NotFound as exc:
            # Only a missing channel (10003) or message (10008) frees the active signup slot.
            if exc.code in (10003, 10008):
                return None
            return "I couldn't confirm the existing signup post was deleted. Please try again later."
        except discord.HTTPException:
            return "I couldn't check the existing signup post. Make sure I can view its channel and read history."
        return f"A Tourney signup post is already open: {message.jump_url}. Close it before publishing again."

    async def _save_published_post(self, guild_id: int, message: discord.Message) -> str:
        try:
            if await SignupPost(message.channel.id, message.id).save(guild_id):
                return f"Tourney signups are open: {message.jump_url}"
        except SQLiteError as exc:
            print_error_log(f"Tourney: could not save published signup in guild {guild_id}: {exc}")

        try:
            await message.delete()
        except discord.HTTPException:
            return f"I couldn't confirm the signup was saved or remove the post. Please delete it: {message.jump_url}"
        return "I couldn't save the signup post, so I removed it. Please try again later."

    @app_commands.command(name="roster")
    @app_commands.checks.has_permissions(administrator=True)
    async def roster(self, interaction: discord.Interaction) -> None:
        """Privately list the members who currently hold the Tourney role."""
        guild = interaction.guild
        if guild is None or guild.get_role(TOURNEY_ROLE_ID) is None:
            await interaction.response.send_message(MISSING_ROLE, ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        try:
            members = [member async for member in guild.fetch_members(limit=None) if member.get_role(TOURNEY_ROLE_ID)]
        except (discord.HTTPException, discord.ClientException):
            await interaction.followup.send(
                "I couldn't fetch the full Tourney roster. Please try again later.", ephemeral=True
            )
            return
        members.sort(key=lambda member: (member.display_name.casefold(), member.id))
        header = f"**Tourney roster · {len(members)}**"
        mentions = discord.AllowedMentions.none()
        if not members:
            await interaction.followup.send(
                f"{header}\nNo members have the Tourney role.", ephemeral=True, allowed_mentions=mentions
            )
            return

        roster = "\n".join(
            f"• {discord.utils.escape_markdown(discord.utils.escape_mentions(member.display_name))} (`@{member.name}`)"
            for member in members
        )
        inline_roster = f"{header}\n{roster}"
        if len(inline_roster) <= 2000:
            await interaction.followup.send(inline_roster, ephemeral=True, allowed_mentions=mentions)
            return

        rows = "\n".join(f"{member.display_name} (@{member.name}, {member.id})" for member in members)
        with BytesIO(f"Tourney roster · {len(members)}\n\n{rows}\n".encode("utf-8")) as roster_data:
            try:
                await interaction.followup.send(
                    header,
                    file=discord.File(roster_data, "tourney-roster.txt"),
                    ephemeral=True,
                    allowed_mentions=mentions,
                )
            except discord.HTTPException:
                await interaction.followup.send(
                    f"{header}\nI couldn't attach the roster. Try again in a channel where I can attach files.",
                    ephemeral=True,
                )

    @app_commands.command(name="close")
    @app_commands.checks.has_permissions(administrator=True)
    async def close(self, interaction: discord.Interaction) -> None:
        """Close Tourney signups and keep existing Tourney roles."""
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Use this command in the server.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        try:
            async with self._locks[guild.id]:
                response = await self._close_post(guild.id)
        except SQLiteError as exc:
            print_error_log(f"Tourney: could not close signup in guild {guild.id}: {exc}")
            response = STORAGE_ERROR
        await interaction.followup.send(response, ephemeral=True)

    async def _close_post(self, guild_id: int) -> str:
        post = await SignupPost.load(guild_id)
        if post is None:
            return "There isn't a Tourney signup post in this server."

        # Freeze the buttons before editing Discord, so a failed edit or a restart can't reopen signups.
        if post.is_open and not await replace(post, is_open=False).save(guild_id):
            return STORAGE_ERROR
        try:
            message = await self._fetch_post(guild_id, post)
            embed = message.embeds[0].copy() if message.embeds else _signup_embed()
            embed.clear_fields()
            embed.add_field(name="Signups closed", value="Already signed up? You keep your Tourney role.", inline=False)
            embed.set_footer(text="TOURNEY  •  SIGNUPS CLOSED")
            await message.edit(embed=embed, view=None, allowed_mentions=discord.AllowedMentions.none())
        except discord.NotFound:
            return "Tourney signups are closed and roles were kept. The signup post was deleted."
        except discord.HTTPException:
            return (
                "Tourney signups are closed and roles were kept, but I couldn't update the post. "
                "Run `/tourney close` again before publishing a replacement, or delete the old post: "
                f"https://discord.com/channels/{guild_id}/{post.channel_id}/{post.message_id}"
            )
        return "Tourney signups are closed. Existing Tourney roles were kept."

    async def _fetch_post(self, guild_id: int, post: SignupPost) -> discord.Message:
        channel = self.bot.get_partial_messageable(post.channel_id, guild_id=guild_id)
        return await channel.fetch_message(post.message_id)

    async def change_signup(self, interaction: discord.Interaction, *, joining: bool) -> None:
        """Apply a click only to the exact active guild, channel, and message."""
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild, message = interaction.guild, interaction.message
        response = "This Tourney signup post is no longer open."
        if guild is not None and message is not None and isinstance(interaction.user, discord.Member):
            try:
                # The same guild lock gates publishes and closes. Recheck state inside it to reject queued stale clicks.
                async with self._locks[guild.id]:
                    post = await SignupPost.load(guild.id)
                    if (
                        post
                        and post.is_open
                        and (post.channel_id, post.message_id) == (interaction.channel_id, message.id)
                    ):
                        response, changed = await self._change_role(guild, interaction.user.id, joining=joining)
                        if changed is not None:
                            await self._refresh_roster(guild, post, changed, joining=joining)
            except SQLiteError as exc:
                print_error_log(f"Tourney: could not check signup state in guild {guild.id}: {exc}")
                response = STORAGE_ERROR
        await interaction.followup.send(response, ephemeral=True)

    async def _change_role(
        self, guild: discord.Guild, member_id: int, *, joining: bool
    ) -> tuple[str, discord.Member | None]:
        """Apply the role change and return the response plus the changed member, if any."""
        role = guild.get_role(TOURNEY_ROLE_ID)
        if role is None:
            return MISSING_ROLE, None
        if not _role_is_assignable(guild, role):
            return ROLE_PERMISSIONS, None

        try:
            # The button payload can predate an earlier queued click; fetch the member after taking the lock.
            member = await guild.fetch_member(member_id)
            has_role = member.get_role(TOURNEY_ROLE_ID) is not None
            if has_role == joining:
                message = (
                    "You're already signed up for the Tourney." if joining else "You're not signed up for the Tourney."
                )
                return message, None
            if joining:
                await member.add_roles(role, reason="Joined via the Tourney signup post")
            else:
                await member.remove_roles(role, reason="Withdrew via the Tourney signup post")
        except (discord.Forbidden, discord.NotFound):
            return (
                "I couldn't change your Tourney role. Ask an administrator to check the role and my permissions.",
                None,
            )
        except discord.HTTPException:
            return "Discord couldn't update your Tourney signup right now. Please try again.", None
        return (
            (
                "You're signed up! Your Tourney role gives you access as Tourney channels open."
                if joining
                else "You've withdrawn from the Tourney. The Tourney role was removed."
            ),
            member,
        )

    async def _refresh_roster(
        self, guild: discord.Guild, post: SignupPost, member: discord.Member, *, joining: bool
    ) -> None:
        """Edit the signup post so its signed-up list matches the current role holders."""
        try:
            message = await self._fetch_post(guild.id, post)
        except (discord.NotFound, discord.HTTPException) as exc:
            print_error_log(f"Tourney: could not fetch signup post to update roster in guild {guild.id}: {exc}")
            return

        # The gateway member cache can lag this click, so fold the member we just changed in explicitly.
        members = [holder for holder in _role_members(guild) if holder.id != member.id]
        if joining:
            members.append(member)

        embed = message.embeds[0].copy() if message.embeds else _signup_embed()
        # Drop any previous roster field before adding the fresh one so repeated clicks don't stack lists.
        for index in range(len(embed.fields) - 1, -1, -1):
            if (embed.fields[index].name or "").startswith(ROSTER_FIELD_PREFIX):
                embed.remove_field(index)
        name, value = _roster_field(_sorted_members(members))
        embed.add_field(name=name, value=value, inline=False)
        try:
            await message.edit(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except (discord.NotFound, discord.HTTPException) as exc:
            print_error_log(f"Tourney: could not update signup roster in guild {guild.id}: {exc}")


async def setup(bot: commands.Bot) -> None:
    """Load the Tourney signup cog."""
    await bot.add_cog(TourneySignups(bot))
