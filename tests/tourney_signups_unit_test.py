"""Behavior tests for the standalone Tourney signup flow."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import discord
import pytest
from discord import app_commands
from discord.ext import commands

from cogs import mod_tourney as tourney

GUILD_ID = 10
CHANNEL_ID = 20
MESSAGE_ID = 30
MEMBER_ID = 40


@pytest.fixture
def cache(monkeypatch):
    """Use a fake disk cache shared by multiple cog instances."""
    records = {}

    async def get_cache(in_memory, key):
        assert not in_memory
        return records.get(key)

    def set_cache(in_memory, key, value):
        assert not in_memory
        records[key] = value

    monkeypatch.setattr(tourney, "get_cache", get_cache)
    monkeypatch.setattr(tourney, "set_cache", set_cache)
    return records


@pytest.fixture
def discord_server():
    """Provide a fake Discord guild, channel, and member with mutable role state."""
    role = Mock(spec=discord.Role, id=tourney.TOURNEY_ROLE_ID)
    role.is_assignable.return_value = True

    member = Mock(spec=discord.Member, id=MEMBER_ID, display_name="Tester", name="tester")
    member.get_role.return_value = None

    async def add_role(*_args, **_kwargs):
        member.get_role.return_value = role

    async def remove_role(*_args, **_kwargs):
        member.get_role.return_value = None

    member.add_roles = AsyncMock(side_effect=add_role)
    member.remove_roles = AsyncMock(side_effect=remove_role)
    guild = Mock(spec=discord.Guild, id=GUILD_ID)
    guild.get_role.side_effect = lambda role_id: role if role_id == role.id else None
    guild.me.guild_permissions = discord.Permissions(manage_roles=True)
    guild.fetch_member = AsyncMock(return_value=member)
    guild.members = [member]
    channel = Mock(spec=discord.TextChannel, id=CHANNEL_ID, guild=guild)
    channel.permissions_for.return_value = discord.Permissions(
        view_channel=True, send_messages=True, embed_links=True, read_message_history=True
    )
    message = Mock(
        spec=discord.Message,
        id=MESSAGE_ID,
        channel=channel,
        jump_url="https://discord.com/channels/10/20/30",
        embeds=[],
    )
    message.edit = AsyncMock()
    channel.send = AsyncMock(return_value=message)
    channel.fetch_message = AsyncMock(return_value=message)
    return SimpleNamespace(guild=guild, channel=channel, message=message, member=member, role=role)


def interaction(guild, *, channel_id=CHANNEL_ID, message_id=MESSAGE_ID):
    return SimpleNamespace(
        guild=guild,
        channel_id=channel_id,
        message=SimpleNamespace(id=message_id),
        user=Mock(spec=discord.Member, id=MEMBER_ID),
        response=AsyncMock(),
        followup=AsyncMock(),
        permissions=discord.Permissions(administrator=True),
    )


def bot_for(server):
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())
    bot.get_partial_messageable = Mock(return_value=server.channel)
    return bot


def discord_error(status, error_type, code):
    return error_type(SimpleNamespace(status=status, reason="test error"), {"code": code, "message": "test error"})


@pytest.mark.asyncio
async def test_registered_commands_are_guild_admin_only_and_load_does_not_post(cache, discord_server):
    bot = bot_for(discord_server)
    await tourney.setup(bot)
    group = bot.tree.get_command("tourney")
    payload = group.to_dict(bot.tree)
    assert payload["dm_permission"] is False
    assert payload["default_member_permissions"] == discord.Permissions(administrator=True).value
    assert {command.name for command in group.commands} == {"publish", "roster", "close"}
    publish_option = next(option for option in payload["options"] if option["name"] == "publish")["options"][0]
    assert discord.ChannelType.news.value in publish_option["channel_types"]
    for command in group.commands:
        request = interaction(discord_server.guild)
        assert command.checks[0](request) is True
        request.permissions = discord.Permissions.none()
        with pytest.raises(app_commands.MissingPermissions):
            command.checks[0](request)
    (view,) = bot.persistent_views
    assert view.timeout is None
    assert {button.custom_id for button in view.children} == {"tourney:signup:join", "tourney:signup:withdraw"}
    assert not cache
    discord_server.channel.send.assert_not_awaited()
    await bot.remove_cog("TourneySignups")
    assert not bot.persistent_views


@pytest.mark.asyncio
async def test_join_withdraw_after_reload_use_fresh_role_state_and_reject_other_posts(cache, discord_server):
    server = discord_server
    first_bot = bot_for(server)
    await tourney.setup(first_bot)
    first_cog = first_bot.get_cog("TourneySignups")
    await first_cog.publish.callback(
        first_cog, interaction(server.guild), server.channel, "Bring your squad. @everyone"
    )
    payload = server.channel.send.call_args.kwargs
    assert "Bring your squad." in payload["embed"].description
    assert payload["allowed_mentions"].to_dict() == {"parse": []}
    assert payload["view"].is_finished()  # Only the unbound persistent dispatcher handles clicks.

    next_bot = bot_for(server)
    await tourney.setup(next_bot)
    (view,) = next_bot.persistent_views
    join, withdraw = view.children
    other_guild = Mock(spec=discord.Guild, id=GUILD_ID + 1)
    for outside in (
        interaction(server.guild, message_id=MESSAGE_ID + 1),
        interaction(server.guild, channel_id=CHANNEL_ID + 1),
        interaction(other_guild),
    ):
        await join.callback(outside)
        assert "no longer open" in outside.followup.send.call_args.args[0]
    server.guild.fetch_member.assert_not_awaited()
    other_guild.fetch_member.assert_not_called()

    for button in (join, join, withdraw, withdraw):
        request = interaction(server.guild)
        await button.callback(request)
        assert request.followup.send.call_args.kwargs["ephemeral"] is True
    server.guild.fetch_member.assert_awaited_with(MEMBER_ID)
    server.member.add_roles.assert_awaited_once_with(server.role, reason="Joined via the Tourney signup post")
    server.member.remove_roles.assert_awaited_once_with(server.role, reason="Withdrew via the Tourney signup post")
    assert not server.member.get_role(tourney.TOURNEY_ROLE_ID)

    # Each effective click edits the post, and the last one (withdrawal) leaves an empty list.
    joined_edit, withdrawn_edit = server.message.edit.await_args_list
    assert joined_edit.kwargs["embed"].fields[-1].name == "Signed up · 1"
    assert "Tester" in joined_edit.kwargs["embed"].fields[-1].value
    assert withdrawn_edit.kwargs["embed"].fields[-1].name == "Signed up · 0"
    assert withdrawn_edit.kwargs["embed"].fields[-1].value == "No one has joined yet."
    assert withdrawn_edit.kwargs["allowed_mentions"].to_dict() == {"parse": []}


@pytest.mark.asyncio
async def test_publish_refuses_duplicates_and_only_recovers_after_deletion(cache, discord_server):
    server = discord_server
    cog = tourney.TourneySignups(bot_for(server))
    await cog.publish.callback(cog, interaction(server.guild), server.channel)

    request = interaction(server.guild)
    await cog.publish.callback(cog, request, server.channel)
    assert "already open" in request.followup.send.call_args.args[0]
    server.channel.fetch_message.assert_awaited_once_with(MESSAGE_ID)

    server.channel.fetch_message.side_effect = discord_error(403, discord.Forbidden, 50001)
    request = interaction(server.guild)
    await cog.publish.callback(cog, request, server.channel)
    assert "couldn't check" in request.followup.send.call_args.args[0]
    server.channel.send.assert_awaited_once()

    server.channel.fetch_message.side_effect = discord_error(404, discord.NotFound, 10008)
    replacement = Mock(id=MESSAGE_ID + 1, channel=server.channel, jump_url="https://discord.com/channels/10/20/31")
    server.channel.send.return_value = replacement
    await cog.publish.callback(cog, interaction(server.guild), server.channel)
    assert server.channel.send.await_count == 2
    assert await tourney.SignupPost.load(GUILD_ID) == tourney.SignupPost(CHANNEL_ID, replacement.id)


@pytest.mark.asyncio
async def test_publish_requires_the_fixed_role_and_bot_permissions(cache, discord_server):
    server = discord_server
    cog = tourney.TourneySignups(bot_for(server))
    server.guild.get_role.side_effect = None
    server.guild.get_role.return_value = None
    request = interaction(server.guild)
    await cog.publish.callback(cog, request, server.channel)
    assert "role does not exist" in request.followup.send.call_args.args[0]
    server.guild.get_role.assert_called_with(tourney.TOURNEY_ROLE_ID)

    server.guild.get_role.return_value = server.role
    server.role.is_assignable.return_value = False
    request = interaction(server.guild)
    await cog.publish.callback(cog, request, server.channel)
    assert "Manage Roles" in request.followup.send.call_args.args[0]

    server.role.is_assignable.return_value = True
    server.channel.permissions_for.return_value.read_message_history = False
    request = interaction(server.guild)
    await cog.publish.callback(cog, request, server.channel)
    assert "Read Message History" in request.followup.send.call_args.args[0]
    server.channel.send.assert_not_awaited()
    assert not cache


@pytest.mark.asyncio
async def test_close_serializes_with_clicks_keeps_roles_and_retries_the_post_edit(cache, discord_server):
    server = discord_server
    cog = tourney.TourneySignups(bot_for(server))
    await cog.publish.callback(cog, interaction(server.guild), server.channel, "Details to keep")
    server.message.embeds = [server.channel.send.call_args.kwargs["embed"]]
    role_update_started = asyncio.Event()
    finish_role_update = asyncio.Event()
    close_deferred = asyncio.Event()

    async def delayed_add(*_args, **_kwargs):
        role_update_started.set()
        await finish_role_update.wait()
        server.member.get_role.return_value = server.role

    async def mark_close_deferred(*_args, **_kwargs):
        close_deferred.set()

    server.member.add_roles.side_effect = delayed_add
    server.message.edit.side_effect = discord_error(403, discord.Forbidden, 50013)
    closing = interaction(server.guild)
    closing.response.defer.side_effect = mark_close_deferred
    join_task = asyncio.create_task(cog.change_signup(interaction(server.guild), joining=True))
    await asyncio.wait_for(role_update_started.wait(), timeout=1)
    close_task = asyncio.create_task(cog.close.callback(cog, closing))
    await asyncio.wait_for(close_deferred.wait(), timeout=1)
    assert (await tourney.SignupPost.load(GUILD_ID)).is_open
    server.message.edit.assert_not_awaited()

    late_withdrawal = interaction(server.guild)
    withdraw_task = asyncio.create_task(cog.change_signup(late_withdrawal, joining=False))
    finish_role_update.set()
    await asyncio.gather(join_task, close_task, withdraw_task)
    assert "couldn't update the post" in closing.followup.send.call_args.args[0]
    assert "no longer open" in late_withdrawal.followup.send.call_args.args[0]
    assert not (await tourney.SignupPost.load(GUILD_ID)).is_open
    assert server.member.get_role(tourney.TOURNEY_ROLE_ID) is server.role
    server.member.remove_roles.assert_not_awaited()

    server.message.edit.side_effect = None
    await cog.close.callback(cog, interaction(server.guild))
    edit = server.message.edit.call_args.kwargs
    assert edit["view"] is None
    assert "SIGNUPS CLOSED" in edit["embed"].footer.text
    assert "Details to keep" in edit["embed"].description


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [0, 2, 100])
async def test_roster_enumerates_live_role_holders_and_attaches_a_large_list(discord_server, count):
    server = discord_server
    cog = tourney.TourneySignups(bot_for(server))
    request = interaction(server.guild)
    attachments = []

    async def fetch_members(*, limit):
        assert limit is None
        yield SimpleNamespace(get_role=lambda _id: None, name="excluded-member")
        for index in range(count):
            yield SimpleNamespace(
                id=1700000000000000000 + index,
                display_name=f"Player {index}",
                name=f"player{index}",
                get_role=lambda role_id: server.role if role_id == tourney.TOURNEY_ROLE_ID else None,
            )

    async def capture_attachment(*_args, **kwargs):
        if "file" in kwargs:
            attachments.append(kwargs["file"].fp.read().decode("utf-8"))

    server.guild.fetch_members = fetch_members
    request.followup.send.side_effect = capture_attachment
    await cog.roster.callback(cog, request)
    reply = request.followup.send.call_args
    assert f"Tourney roster · {count}" in reply.args[0]
    assert reply.kwargs["ephemeral"] is True
    assert reply.kwargs["allowed_mentions"].to_dict() == {"parse": []}
    if count == 0:
        assert "No members" in reply.args[0]
    elif count == 2:
        assert "Player 0 (`@player0`)" in reply.args[0]
        assert "Player 1 (`@player1`)" in reply.args[0]
    else:
        assert reply.kwargs["file"].filename == "tourney-roster.txt"
        assert attachments[0].count("(@player") == count
        assert "excluded-member" not in attachments[0]
