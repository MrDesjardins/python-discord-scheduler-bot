# stats.cc match provider

The default match-history provider is now stats.cc. Set `MATCH_STATS_PROVIDER=tracker`
to temporarily opt out and use Tracker for match history.

stats.cc per-round operator classifications are also persisted and are the only
source of the breacher and entry-fragger leaderboards.

## Daily stats under stats.cc

Match rows carry no provider marker, and tracker.gg fallback was removed on
2026-11-22. Everything below therefore uses only match rows from
`STATS_CC_ONLY_SINCE` (2026-11-23, in `deps/analytic_constants.py`) on; older rows
can be tracker.gg data.

When stats.cc is the provider, Tracker is never called. `user_full_stats_info` is
rebuilt from the stats.cc match rows (`recompute_user_full_stats_info_from_matches`)
when a user's matches are fetched, and the daily profile task rebuilds every stored
snapshot (`recompute_all_user_full_stats_info_from_matches`), so players without a
recent match do not keep tracker.gg lifetime totals. This keeps every consumer of that
snapshot (the match-start GIF, custom-match team balancing, `/userinfo`, and the AI
catalog) on stats.cc data. A player with no stats.cc match has a zeroed snapshot.

The daily leaderboards do not read that snapshot. They aggregate the stats.cc ranked,
non-rollback match rows (`user_full_match_info`) and the stats.cc playstyle rounds
(`user_match_playstyle_rounds`) directly. Win rate, kills per match and team-kill
rate need at least 10 matches. `operator_stats` (tracker.gg) is never read; mixing
tracker.gg lifetime totals with collected counts once put a lifetime total at the
top of the entry-fragger list.

Because stats.cc telemetry is ranked-only, the leaderboards say "collected" rather
than lifetime. Two daily stats are retired from the rotation:

- **17 (all-mode match count)** would duplicate **18 (ranked match count)**.
- **23 (wallbangs)** has no stats.cc source at all.

Fields stats.cc does not expose (wallbangs, damage, headshots missed,
attacker/defender round wins, arcade and quick-match splits) are written as 0 rather
than carrying stale Tracker values.

The client uses `https://api.stats.cc/siege/v2/profiles/{ubisoft-profile-id}/matches?playlist=ranked`,
`/matches/{match-id}`, and `/config`. These are undocumented website endpoints,
verified during the November 9, 2026 investigation. They may change.

Stored `r6_tracker_active_id` values are Ubisoft profile IDs and work here too.
Players without an ID, empty telemetry, or unsupported responses fall back to
Tracker. A failed HTTP request stops further stats.cc HTTP traffic for that batch.
Requests are serialized at least three seconds apart, with a 20 second timeout.
Each history is bounded to 20 matches; detail is fetched once per match per batch
to include operators and single-kill rounds.

Match IDs and end timestamps matched existing Tracker records in the production
comparison. The existing `(match_uuid, user_id)` duplicate protection is reused.
The recorded contract test covers a real match and the integration test verifies
all mapped fields survive SQLite insertion and retrieval.

## Coverage limits before making this the default

- stats.cc match telemetry can be absent or stale even when its Ubisoft profile
  is current. A nonempty history does not establish complete coverage. Compare
  recent playing sessions before enabling this broadly.
- Tracker's synthetic rollback records are not available as stats.cc matches.
  The adapter does not fabricate rollback entries.
- Surrender/forfeit flags come from explicit player outcomes in match detail.
  It does not infer surrender from a low score. Tracker can report disconnect
  counts differently around surrenders.
- Rankless placements stay `Unknown` with zero points so rank refresh cannot
  remove an existing role using an unranked placement record.
- Operators are deduplicated in round order; order may differ from Tracker.

This is an incremental migration, not a complete historical backfill tool. Existing
Tracker history remains available for other features and as a fallback while stats.cc
coverage accumulates. To revert, set `MATCH_STATS_PROVIDER=tracker` and restart.

The playstyle table starts empty on an existing installation; it fills as users' new
stats.cc match histories are collected. The first fetch is intentionally limited to
the provider's recent history, so older rounds are not reconstructed retroactively.
