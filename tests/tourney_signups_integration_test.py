"""Verify that Tourney signup state survives reopening the persistent cache."""

import pytest

from cogs.mod_tourney import SignupPost
from deps import cache_data_access
from deps.system_database import DatabaseManager


@pytest.mark.asyncio
async def test_signup_scope_and_closure_survive_reopening_the_database(tmp_path, monkeypatch):
    database_path = str(tmp_path / "tourney.db")
    manager = DatabaseManager(database_path)
    monkeypatch.setattr(cache_data_access, "database_manager", manager)
    try:
        assert await SignupPost(channel_id=10, message_id=20).save(guild_id=1)
        assert await SignupPost(channel_id=11, message_id=21).save(guild_id=2)
        closed = SignupPost(channel_id=10, message_id=20, is_open=False)
        assert await closed.save(guild_id=1)

        manager.set_database_name(database_path)
        assert await SignupPost.load(guild_id=1) == closed
        assert await SignupPost.load(guild_id=2) == SignupPost(channel_id=11, message_id=21)
        assert await SignupPost.load(guild_id=3) is None
    finally:
        manager.get_conn().close()
