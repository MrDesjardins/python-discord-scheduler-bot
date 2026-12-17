"""
Unit tests for the stats message helpers
"""

from unittest.mock import MagicMock, patch

import pytest

from deps.functions_stats import (
    CODE_BLOCK_FENCE,
    available_daily_stats_numbers,
    build_msg_2_columns,
    fit_code_block_message,
    send_daily_stats_to_a_guild,
)


def test_available_daily_stats_numbers_skips_retired_stats_and_keeps_the_last_one():
    """17/23 have no stats.cc source and rollbacks are unsupported there; 27 is still posted."""
    with patch("deps.functions_stats.stats_cc_is_primary", return_value=True):
        numbers = available_daily_stats_numbers()
    assert 6 not in numbers
    assert 16 not in numbers
    assert 17 not in numbers
    assert 23 not in numbers
    assert numbers[-1] == 27
    assert len(numbers) == 24


def test_available_daily_stats_numbers_keeps_rollbacks_for_a_rollback_capable_provider():
    """A provider that flags rollbacks may still rotate the two rollback reports."""
    with patch("deps.functions_stats.stats_cc_is_primary", return_value=False):
        numbers = available_daily_stats_numbers()
    assert 6 in numbers
    assert 16 in numbers
    assert len(numbers) == 26


@pytest.mark.asyncio
async def test_send_daily_stats_reports_failure_for_a_retired_id() -> None:
    """The operator must not be told a retired id completed when nothing was sent."""
    guild = MagicMock()
    guild.id = 1
    guild.name = "guild"
    with patch("deps.functions_stats.stats_cc_is_primary", return_value=True):
        sent = await send_daily_stats_to_a_guild(guild, 17)
    assert sent is False


def test_fit_code_block_message_short_message_unchanged():
    """A message under the limit is returned as-is"""
    msg = f"Title\n{CODE_BLOCK_FENCE}row 1\nrow 2\n{CODE_BLOCK_FENCE}"
    assert fit_code_block_message(msg) == msg


def test_fit_code_block_message_drops_rows_and_keeps_block_closed():
    """A too-long table loses its last rows but still ends with a closed code block"""
    rows = "".join(f"row {i:04d}\n" for i in range(500))
    msg = f"Title\n{CODE_BLOCK_FENCE}{rows}{CODE_BLOCK_FENCE}"

    result = fit_code_block_message(msg, max_length=100)

    assert len(result) <= 100
    assert result.startswith(f"Title\n{CODE_BLOCK_FENCE}row 0000\n")
    assert result.endswith(f"\n{CODE_BLOCK_FENCE}")
    assert result.count(CODE_BLOCK_FENCE) == 2


def test_fit_code_block_message_on_real_stats_table():
    """A stats table with many long names fits in Discord's 2000 characters"""
    stats = [(f"player_with_a_long_name_{i}", i) for i in range(200)]
    msg = build_msg_2_columns("matches", "in the last 30 days", ["Name", "Count"], stats, 30)
    assert len(msg) > 2000

    result = fit_code_block_message(msg)

    assert len(result) <= 2000
    assert result.endswith(f"\n{CODE_BLOCK_FENCE}")
    assert result.count(CODE_BLOCK_FENCE) == 2


def test_build_msg_header_uses_actual_row_count():
    """A short list is not announced as a top 30 list"""
    msg = build_msg_2_columns("breaching count", "in the last 30 days", ["Name", "Count"], [("only", 5)], 30)
    assert "Here is the top 1 breaching count" in msg


def test_fit_code_block_message_without_code_block_is_cut():
    """A plain message is simply cut at the limit"""
    assert fit_code_block_message("a" * 3000) == "a" * 2000
