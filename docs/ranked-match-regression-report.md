# Ranked match and Auto-LFG regression report

Reviewed main at `a8a7b28` on December 16, 2026 Pacific. All log times below are UTC. Scope covers Discord presence, voice rosters, Auto-LFG, GIF creation and scoring, delayed recovery, TribeMarkets, and related stats.cc and schedule jobs. Separate tournament, AI and moderation features were outside this review.

**First priority is to establish what Discord actually delivered for the Flex squad.** The two patches in `ce9413d` and `a8a7b28` address possible failures. Production evidence does not establish that either failure caused the missing Flex GIF or Auto-LFG. Start with finding 1, then use the deterministic reproductions below. No production posting is needed for these tests.

## Incident evidence

- On December 17 at 02:55–02:59, the voice database recorded Patrick (nosleep_rb6), Cany and MontyFly joining Flex: Gold-Diamond. The channel is enabled for Auto-LFG. At 02:56:15 and 02:58:34 the bot saw native Siege entries for Patrick and Cany with empty details. The old logger stopped scanning on the first native activity. That leaves the concurrent overlay status unknown.
- At 03:32:30 and 03:32:41 Reyna and ldballplayer moved from Flex to Quickmatch 1. At 03:33:37 ldballplayer reported a ranked operator pick on Chalet. At 03:33:45 the bot posted for the two members in that channel. Their GIF is consistent with the roster. It proves nothing about delivery in Flex.
- The first patch initialized at 03:39:01. Through the reported match end around 03:57 there were zero logged activity checks for the three Flex players. The other channel continued producing events. The second patch initialized at 04:00:56, after the reported match. Neither patch has a confirmed live Flex replay in the reviewed window.
- A previous success provides a control. On December 16 at 04:10:47, Ranked Flex on Chalet went from match ending to main menu. At 04:10:52 the bot logged one completed match and composed “Looking for 3 more.” The log precedes the Discord send. A message ID is stronger evidence of delivery.
- TribeMarkets is intentionally disabled by `db7aa72` in `deps/values.py:87–89`. The earlier deployment summaries overstated what could be verified. Keep the switch off during this work. Findings 6, 8 and 15 matter before any reactivation.

**Evidence labels** — Observed means the production journal or read-only database showed the behavior. Reproduced means a local call with synthetic inputs or mocked I/O demonstrated it. Code review means the failure follows from the current implementation and needs a failing test. Priorities reflect user impact and which paths are enabled.

## P1 — Missing, repeated or incorrect posts

### 1. The bot cannot explain a missing Flex event · Observed

`cogs/events.py:877–944`, `deps/siege.py:176–189,280–300`, `cogs/mod_basic.py:410–420`. The handler exits before logging activities if it cannot resolve the text channel or voice state. The diagnostic command shows just the selected source. A generic game name supplies no phase, map or end time. Neither a voice join nor a channel called Flex establishes a ranked start.

**Plan.** Add a bounded per-channel diagnostic for relevant voice members at join, ready and changed presence. Record both sources' relevant detail/state availability, which source won, phase, decision, and skip reason. Record confirmed send IDs. Avoid logging unrelated activities or message bodies. Compare the existing Discord cache with event history after reconnect. Check a known overlay user and a name-only user side by side. If neither source supplies detail, report unavailable coverage. Any alternative requiring a new live data source is a separate decision. Finished history can corroborate a game later.

**Pass.** A replay explains every skip, including absent detail, channel config, full squad, cooldown, active match and failed send. Name-only presence produces no false post. Simultaneous Flex and Quickmatch signals produce independent decisions.

### 2. The latest menu fix misses valid combinations · Reproduced

`deps/siege.py:400–403,505–513,572–594,612–636`. The top-level dispatcher routes some transitions to native parsing before the new mixed-source check runs. Results from `get_aggregation_all_activities` with one member follow.

| Before | After | Actual | Required |
|---|---|---|---|
| Ranked Flex on Chalet | in MENU | 0 completed | 1 |
| Chalet | in MENU | 0 completed | 1 |
| Chalet | Idle - at Main Menu | 0 completed | 1 |
| Ranked Flex on Chalet | At the Main Menu | 1 completed | 1 |
| At the Main Menu | RANKED match - Round 1 / 6 | 0 playing, 0 starts | 1 playing, 1 start |
| Match Ending: Ranked Flex on Chalet | Ranked Flex on Chalet | 0 playing, 0 completed | 1 playing, 0 completed |

**Plan.** Classify each side using the known menu, phase, native and between-round predicates. Compute one transition per member. Preserve the bare-playlist handoff from `993b1f1`, map-only handling from `60673c3`, and the distinction between ranked and unranked. Test through the combined dispatcher and the actual Auto-LFG sender. Include interrupted warmup and ordinary next-round cases.

### 3. Native presence can still hide a Flex match · Reproduced

`deps/siege.py:293–300`, `cogs/events.py:897–944`. With native `in MENU` plus stats.cc `Picking Operators: Ranked Flex on Chalet`, either activity order selected the menu. Conversely, a switch from native in-round play to overlay operator picking counted a fresh start. `ce9413d` only covers blank native details.

**Plan.** Compare the providers' before/after pairs when both exist. Prefer fresh, specific transitions over an unchanged conflicting menu. Suppress stale overlay replays and preserve useful native-only updates. Test both orders, stale overlay with native progression, and native round → overlay pick within the same match. Require exactly one initial send.

### 4. The debounce loses real events and can replay old ones · Observed and code review

`cogs/events.py:903–944,970–979,1013–1025`, `deps/data_access.py:568–622`, `deps/bot_common_actions.py:1214–1265`. At 05:25:47 on December 16 a player returned to menu, requeued 2.096 seconds later, and the five-second check counted zero completions. That is a real fast requeue. Decide whether recruiting once already queued is desired. A second real change also overwrites an operator pick before the start check. Conversely, `a8a7b28` preserves the previous transition indefinitely while every presence update still schedules a GIF check. A different member can trigger an old completion after the 15-minute cooldown.

**Plan.** Separate the current state from pending start/end events. Consume each once, invalidate on leave or proven later phase, and recheck current eligibility before posting. Keep the existing cooldown. Test pick → prep within two seconds, menu → identical refresh, menu → queue, and one idle player plus another changing activity 16 minutes later. A stale transition must never generate a fresh post.

### 5. Auto-LFG and score tasks can erase their replacements · Reproduced

`cogs/events.py:951–979,1138–1172`. Schedule A, let it enter sleep, schedule B, then yield once. B was running but missing from `last_task` for both LFG and score updates. A's unconditional cleanup removed B. The GIF-start task retained B. A third update can leave two jobs active. Cancelling during a send or edit can also skip bookkeeping.

**Plan.** Reuse the identity check in `_detach_debounced_task`. Cancel only the wait. Serialize in-flight sends/edits by channel and recheck cooldown or message identity inside the lock. Test A/B/C bursts with controlled asyncio events plus an update during a blocked send. Expect one delivery, one cooldown write and no orphan tasks.

### 6. Results from another match can win · Reproduced and code review

`deps/bot_common_actions.py:1661–1709,1791–1803,1843–1852,1946–1956,2001–2050`. The sender slices the first five voice members. The pending record lacks a dedicated expected map. The updater combines roster scores with every other voice member before choosing a winner. A synthetic live Chalet 1–0 plus unrelated Oregon final 0–4 selected Oregon. The different-map check only protects an already-final record.

**Plan.** Persist the known normalized map and prioritize observed participants. Prefer roster evidence before the same-channel fallback. Exclude known conflicting maps and bots, retain fallback for a compatible late reporter, and handle old records missing map data. Preserve the valid final-over-live rule within the same match. Test two games in one channel, a spectator, five humans plus a bot, old records, and one true final against several stale live scores.

### 7. The same squad can lose its next GIF for 50 minutes · Reproduced

`cogs/events.py:126–156,1033–1097`. A 26-minute-old pending Oregon game with a live score and the same participant fingerprint suppressed a new Chalet operator pick. The fingerprint uses guild, channel and roster only. The two-minute different-map exception relies on a previously recorded final. A missed final can therefore defeat it.

**Plan.** Identify a new game using reliable transition and normalized map evidence even when the prior final was missed. Retain the previous per-message recovery record. Test identical roster on a new map, same-map reconnect, genuine requeue, subset after 20 minutes and same-map post-final blip. Preserve the reasons behind `1394782` and `7efe575`. Avoid blanket timeout reductions.

### 8. A GIF timeout is recorded as a success · Reproduced

`deps/bot_common_actions.py:1812–1858,1940–1982`, `cogs/events.py:1110–1129`. Mocking a timeout with markets disabled yielded return value `True`, message ID `0` and a success log. The caller retains the send reservation. A late Discord acceptance is also possible.

**Plan.** Distinguish confirmed delivery, uncertain timeout and market-only state. Check for late delivery before retrying. Preserve actual market metadata independently. Test timeout with switch off, timeout with an existing market, late success and a failed state write after a successful post. Require one real message ID or an explicit unresolved outcome.

### 9. A short final frame can vanish · Code review

`cogs/events.py:922–944,1156–1165`, `deps/bot_common_actions.py:2028–2035,2299–2306`. The callback parses the score but schedules only IDs. A decisive frame followed by menu within four seconds can disappear before the reread. Recovery only helps if a decided score was already stored. Separately, a delayed edit from an older game can overwrite or clear a newer game's channel record.

**Plan.** Save a validated candidate against the matching message before the debounce. Revalidate identity when committing edits or clearing state. Test a 4–1 final visible for one second, no prior decided frame, conflicting map, and a new game starting while the previous edit waits. Keep 3–3, 4–3 and 4–4 live.

## P2 — Recovery, scheduling and data accuracy

### 10. Temporary Discord failures can discard recovery · Code review

`deps/data_access.py:77–91` converts all fetch HTTP errors to `None`. Callers at `deps/bot_common_actions.py:724–727,2223–2228` clear recovery or pending state on that result. Distinguish confirmed deletion from transient failures for these callers. Test 503 followed by success, missing channel cache, restricted access and actual 404. Preserve other consumers of the shared helper.

### 11. Restart loses context and timers · Observed and code review

`cogs/events.py:521–579`, `cogs/tasks.py:53–79`, `deps/bot_common_actions.py:260–265,1832–1853`, `deps/data_access.py:568–578,746–815`. The 04:00:55 schedule check skipped because emoji initialization finished later. The next loop is 16 minutes away. Voice transitions are memory-only. Pending scores persisted across restart, as the 04:01:32 update shows. Discord's delayed deletion is an in-process task, so a restart can leave posts beyond the intended 90 minutes.

**Plan.** Gate the first schedule check on completed guild setup. Seed current voice state without synthesizing match starts. Persist deletion deadlines independently of final-score records if the 90-minute lifetime must survive restarts. Test reboot during a live match and after finalization. Confirm a single schedule refresh, continued score edits and eventual cleanup.

### 12. Auto-LFG can count bots as players · Code review

`deps/bot_common_actions.py:1232–1265`. Four humans plus a bot hit the full-stack guard. Three humans plus a bot produce a 3/5 roster asking for one. Calculate vacancies and rank mentions from the same human roster. Test zero, three, four and five humans with a bot present. Check the actual outgoing content and allowed mentions.

### 13. Recovery accepts Unranked and stale live markers · Reproduced and code review

`deps/match_gif_r6_tracker.py:37–44`, `deps/bot_common_actions.py:631–676`. The substring check accepted an `Unranked` fixture. A historical `live:` key counts as ongoing activity until the GIF is 60 minutes old, even if updates stopped. Three ten-minute polls can exhaust attempts before a long game completes if no live score was received. Use explicit ranked types, track freshness and exercise simulated ages 20–90 minutes. Preserve strict stats.cc provider behavior from `8658748`. All sampled production non-rollback rows were Ranked.

### 14. One invalid history timestamp can abort a batch · Reproduced

`deps/stats_cc.py:58–60,265–300`, `deps/browser.py:37–55`. A valid Flex history plus a cancelled Solo/Duo row with null `ended_at` raised `AttributeError` during sorting, before unfinished rows were filtered. Filter incomplete entries first and validate timestamps before sorting. Test a malformed finished row, duplicate UUIDs across histories and a healthy second account. Keep invalid data distinguishable from an empty history. Preserve the existing rate-limit stop rule.

### 15. Delayed market resolution can select the previous game · Reproduced, disabled path

`deps/tribemarkets_reconciliation.py:92–145`, `deps/stats_cc.py:135–143`. At age 65 minutes, two 25-minute games for one player ending at −2 and +25 minutes relative to market creation selected the earlier game. The ranking compares end timestamps to the desired start, and accepts Unranked by substring. Reuse start estimation where duration is reliable, check ranked type and reject rollbacks. Test back-to-back games with opposite outcomes, missing duration, duplicate assignments and conflicting teammates. Keep existing minimum ages and settlement checks. Run with a fake client.

### 16. Daily and map statistics can mislead · Observed and code review

- `deps/functions_stats.py:52–61,122–126,161–165` still rotates rollback reports 6 and 16. The adapter sets `is_rollback=False`. Production had zero rollback rows in 740 rows since November 23. Gate these reports by provider capability. The last recorded rollback was November 3.
- `cogs/mod_basic.py:422–437` reports completion even when retired IDs 17 or 23 fall through to an error in `deps/functions_stats.py:197–199`. Validate IDs and report the actual delivery outcome.
- `deps/stats_cc.py:100,154` deduplicates operators within a match. `deps/analytic_match_data_access.py:127–154` counts tokens as round appearances and includes every non-rollback mode. Specify the unit shown and test three uses in one game, legacy rows, and mixed modes. Previously deduplicated rows cannot reconstruct exact round counts.

## Implementation order and verification

1. Add diagnostics and failing replays for 1–5 first. Compare against the prior known-good Flex sequence. Establish what should happen on immediate requeue before changing that policy.
2. Address 6–10 in small changes with independent commits. Use message identity across all writers, including delayed history. Preserve legacy pending records and tests for matching-map fallback.
3. Handle 11–14 and 16 separately. Keep 15 isolated behind the existing switch. Read `AGENTS.md`, `CLAUDE.md`, `.claude/rules/` and the relevant blame before each algorithm change. Include incident rationale at the decision point and in the commit.
4. Exercise the complete path from `on_presence_update` through a controlled clock and mocked Discord send/edit. Existing tests often stop at scheduling or inject an already-computed transition. In particular, `tests/voice_state_events_unit_test.py:402–426` tests queueing despite its one-player title. Include a true solo start, two channels in parallel, a full stack, a failed upload, and restart recovery.
5. After an authorized rollout, verify one real Flex match by correlating channel, match start, delivery ID, score edits, final image, return to menu and Auto-LFG send or explicit skip. A successful service restart or a different squad's GIF cannot establish this.

**Baseline** — 234 tests passed, one dependency deprecation warning. The synthetic reproductions above ran separately. Run from the project root under WSL.

```sh
.venv/bin/python -m pytest -q \
  tests/siege_unit_test.py tests/siege_statscc_unit_test.py \
  tests/voice_state_events_unit_test.py tests/match_start_gif_unit_test.py \
  tests/match_gif_r6_tracker_unit_test.py tests/tribemarkets_unit_test.py \
  tests/tribemarkets_reconciliation_unit_test.py tests/stats_cc_unit_test.py \
  tests/functions_stats_unit_test.py
```
