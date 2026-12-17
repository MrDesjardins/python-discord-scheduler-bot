"""Experimental stats.cc match-history adapter; no browser or tracker.gg cookies required."""

import os
import threading
import time
from collections import Counter
from typing import Any
from datetime import datetime, timezone
from uuid import UUID
from urllib.parse import quote

import requests

from deps.data_access_data_class import UserInfo
from deps.models import UserFullMatchStats

API_ROOT = "https://api.stats.cc/siege/v2"

# Siege split ranked into Ranked Flex (stats.cc slug ``ranked``) and Ranked Solo/Duo (``ranked-solo``),
# verified live on 2026-12-13. Each playlist has its own match history; both are ranked play and are
# stored as ``session_type="Ranked"``. Flex is the community's real rank: only its ``ranked_session``
# and ``ranked_season_records`` feed rank names, points and roles. Solo/Duo matches keep their match
# stats but carry no rank, like a placement match, so they never move a rank role.
FLEX_PLAYLIST = "ranked"
RANKED_PLAYLISTS = (FLEX_PLAYLIST, "ranked-solo")


def match_stats_provider() -> str:
    """Return the configured match provider, defaulting to stats.cc."""
    return os.getenv("MATCH_STATS_PROVIDER", "statscc").strip().lower()


def stats_cc_is_primary() -> bool:
    """Whether match collection should use stats.cc instead of Tracker."""
    return match_stats_provider() in {"statscc", "statscc_with_tracker_fallback"}


def tracker_fallback_is_enabled() -> bool:
    """Whether a stats.cc failure may fall back to the legacy Tracker collector (explicit opt-in only)."""
    # ``statscc`` is strict: tracker.gg blocks the bot with Warden challenges, and one
    # user without stats.cc data must not trigger escalating blocks for everyone.
    return match_stats_provider() == "statscc_with_tracker_fallback"


def tracker_gg_is_used() -> bool:
    """Whether match collection may contact tracker.gg at all."""
    return not stats_cc_is_primary() or tracker_fallback_is_enabled()


class StatsCCUnavailable(Exception):
    """The provider cannot return a complete, trustworthy history for this account."""


def _display(config: dict, group: str, slug: str) -> str:
    return config[group][slug]["display"]


def _parse_time(value: str) -> datetime:
    """Parse a stats.cc ISO timestamp such as ``2026-12-13T05:22:49.259Z``."""
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _current_season_slug(config: dict, now: datetime) -> str:
    """Return the live season slug from its start timestamp, not the JSON key order."""
    seasons = {k: v for k, v in config["seasons"].items() if _parse_time(v["started_at"]) <= now}
    return max(seasons, key=lambda k: _parse_time(seasons[k]["started_at"]))


def _current_rank_display_and_points(config: dict, profile: dict, season: str) -> tuple[str, int]:
    """Current-season rank label and points, preferring the Legend Division record.

    Legend Division is a separate ladder: stats.cc publishes it in
    ``legend_season_records`` only while the player is in it, and the normal
    ``ranked_season_records`` keeps showing that same player's Champion rank.
    Reading only the normal record therefore assigns Champion to a Legend player
    (verified with ObeyGN on 2026-11-20). Check the Legend record first.

    ``ranked_season_records`` is Ranked Flex; ``ranked_solo_season_records`` is deliberately ignored.
    """
    for records_name in ("legend_season_records", "ranked_season_records"):
        record = (profile.get(records_name) or {}).get(season)
        if record:
            return (_display(config, "ranks", record["rank"]).upper(), int(record.get("rank_points", 0) or 0))
    return ("UNRANKED", 0)


def parse_match(match: dict, detail: dict, config: dict, user: UserInfo) -> UserFullMatchStats:
    """Translate a finished ranked match, rejecting incomplete or mismatched records."""
    profile_id = user.r6_tracker_active_id
    if match["id"] != detail["id"] or match["playlist"] not in RANKED_PLAYLISTS or match["end_reason"] != "finished":
        raise StatsCCUnavailable("Match is incomplete, canceled, or mismatched")
    player = match["player_summary"]
    if player["profile_id"] != profile_id:
        raise StatsCCUnavailable("Match belongs to another profile")
    if player["outcome"] not in ("win", "loss", "surrender", "forfeit", "abandon"):
        raise StatsCCUnavailable("Unsupported match outcome")
    rounds = [p for r in detail["rounds"] for p in r["player_summaries"] if p["profile_id"] == profile_id]
    if not rounds or len(rounds) < player["rounds"]:
        raise StatsCCUnavailable("Missing per-round player detail")
    operators = dict.fromkeys(_display(config, "operators", p["operator"]) for p in rounds if p.get("operator"))
    playstyle_rounds: Counter[str] = Counter()
    for player_round in rounds:
        operator = config["operators"].get(player_round.get("operator"), {})
        for playstyle in operator.get("playstyles", []):
            # stats.cc has used both the concise ``attacker-fragger`` label and
            # Tracker's ``attacker-entry-fragger`` label in different config
            # snapshots. Store one canonical key so the leaderboard never misses
            # entry-fragger rounds because of provider naming drift.
            normalized = str(playstyle).casefold().replace("_", "-")
            if normalized == "attacker-fragger":
                normalized = "attacker-entry-fragger"
            playstyle_rounds[normalized] += 1
    ended = _parse_time(match["ended_at"])
    started = _parse_time(match["started_at"])
    if ended.tzinfo is None or started.tzinfo is None or ended < started:
        raise StatsCCUnavailable("Invalid match timestamps")
    # Solo/Duo has its own ladder (``ranked_solo_session``); only Flex rank is tracked.
    rank = (match.get("ranked_session") or {}) if match["playlist"] == FLEX_PLAYLIST else {}
    points = rank.get("rank_points", 0) or 0
    delta = rank.get("rank_points_delta", 0) or 0
    kills, deaths, assists = player["kills"], player["deaths"], player["assists"]
    count = player["rounds"]
    family = config["datacenters"][match["datacenter"]]["family"]
    center = _display(config, "datacenter_families", family)
    center = {
        "Europe West": "EU West",
        "Europe Central": "EU Central",
        "Europe North": "EU North",
        "US Central": "Central US",
        "Asia Northeast": "AP North East",
        "Asia Southeast": "South East Asia",
        "South America": "Brazil South",
    }.get(center, center)
    map_name = _display(config, "maps", match["map"])
    # Production parity on 2026-11-09: TRN timestamps are match END times. Using
    # started_at moves games into the wrong daily/session summary window.
    # Keep canonical map/rank names so existing grouping and rank roles still work.
    values = dict(
        id=None,
        match_uuid=match["id"],
        user_id=user.id,
        match_timestamp=ended,
        match_duration_ms=round((ended - started).total_seconds() * 1000),
        data_center=center,
        session_type="Ranked",
        map_name="Clubhouse" if map_name == "Club House" else map_name,
        # A short finished game can be a surrender by the OTHER team. Until the
        # provider supplies an explicit match-wide flag, do not guess from scores.
        is_surrender=any(p.get("outcome") == "surrender" for p in detail["player_summaries"]),
        is_forfeit=any(p.get("outcome") == "forfeit" for p in detail["player_summaries"]),
        is_rollback=False,
        r6_tracker_user_uuid=profile_id,
        ubisoft_username=player["username"],
        operators=",".join(operators),
        round_played_count=count,
        round_won_count=player["round_wins"],
        round_lost_count=player["round_losses"],
        round_disconnected_count=player["round_abandons"],
        kill_count=kills,
        death_count=deaths,
        assist_count=assists,
        head_shot_count=player["headshots"],
        tk_count=player["team_kills"],
        ace_count=player["kills_5k"],
        first_kill_count=player["opening_kills"],
        first_death_count=player["opening_deaths"],
        kill_1_count=sum(p["kills"] == 1 for p in rounds),
        rank_points=points,
        rank_name=_display(config, "ranks", rank["rank"]).upper() if points else "Unknown",
        points_gained=delta,
        rank_previous=points - delta,
        kd_ratio=round(kills / max(deaths, 1), 2),
        head_shot_percentage=round(100 * player["headshots"] / kills, 2) if kills else 0,
        kills_per_round=round(kills / count, 2) if count else 0,
        deaths_per_round=round(deaths / count, 2) if count else 0,
        assists_per_round=round(assists / count, 2) if count else 0,
        has_win=player["outcome"] == "win",
        playstyle_rounds=dict(playstyle_rounds),
    )
    for size in range(1, 6):
        values[f"clutches_win_count_1v{size}"] = player[f"clutch_1v{size}_wins"]
        values[f"clutches_lost_count_1v{size}"] = player[f"clutch_1v{size}_losses"]
    values["clutches_win_count"] = sum(player[f"clutch_1v{s}_wins"] for s in range(1, 6))
    values["clutches_loss_count"] = sum(player[f"clutch_1v{s}_losses"] for s in range(1, 6))
    for size in range(2, 6):
        values[f"kill_{size}_count"] = player[f"kills_{size}k"]
    return UserFullMatchStats(**values)


class StatsCCClient:
    """Bounded HTTP reads with shared pacing; no automatic retries after a block."""

    _lock = threading.Lock()
    _last_request = float("-inf")

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "python-discord-scheduler-bot", "Accept": "application/json"})
        # Anonymous profile lookups were verified live on 2026-11-10. Keep
        # credentials optional so onboarding works while API access is pending.
        api_key = os.getenv("STATS_CC_API_KEY")
        if api_key:
            self.session.headers["x-api-key"] = api_key
        self.config = None
        self.details = {}
        self.failed = False

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.session.close()

    def _get(self, path: str):
        if self.failed:
            raise StatsCCUnavailable("stats.cc HTTP requests stopped for this batch")
        with self._lock:
            wait = 3 - (time.monotonic() - StatsCCClient._last_request)
            if wait > 0:
                time.sleep(wait)
            StatsCCClient._last_request = time.monotonic()
            try:
                response = self.session.get(f"{API_ROOT}/{path}", timeout=20)
                response.raise_for_status()
                return response.json()
            except (requests.RequestException, ValueError) as exc:
                # A challenge/429 must stop this batch, rather than issuing the
                # same failing HTTP request once for every queued player.
                self.failed = True
                raise StatsCCUnavailable(f"stats.cc request failed: {path}") from exc

    def setup_profile(self, max_account: str, active_account: str) -> tuple[str, str, int]:
        """Resolve identity and ranks without the browser that can stall profile setup."""
        try:
            active = self._get(f"profiles/pc/{quote(active_account, safe='')}")
            highest = (
                active
                if max_account.casefold() == active_account.casefold()
                else self._get(f"profiles/pc/{quote(max_account, safe='')}")
            )
            profile_id = str(UUID(active["id"]))
            config = self._get("config")
            now = datetime.now(timezone.utc)
            current = _current_season_slug(config, now)
            rank, _ = _current_rank_display_and_points(config, active, current)
            peak = max((r["max_rank_points"] for r in highest["ranked_season_records"].values()), default=0)
            return profile_id, rank, peak
        except (KeyError, TypeError, ValueError) as exc:
            raise StatsCCUnavailable("Unsupported stats.cc profile response") from exc

    def current_season_ranks(self, accounts: list[str]) -> dict[str, tuple[str, int]]:
        """Current-season ranks for several accounts, using one HTTP session and one config read.

        Used by the rank-role refresh to see Legend Division, which Tracker and our
        ranked match rows cannot report.
        """
        config = self._get("config")
        current = _current_season_slug(config, datetime.now(timezone.utc))
        result: dict[str, tuple[str, int]] = {}
        for account in accounts:
            profile = self._get(f"profiles/pc/{quote(account, safe='')}")
            result[account] = _current_rank_display_and_points(config, profile, current)
        return result

    def _ranked_history(self, profile_id: str) -> list[dict]:
        """Recent matches of every ranked playlist, newest first; each playlist has its own history."""
        history: list[dict] = []
        for playlist in RANKED_PLAYLISTS:
            matches = self._get(f"profiles/{profile_id}/matches?playlist={playlist}")
            if not isinstance(matches, list) or not all(isinstance(match, dict) for match in matches):
                raise StatsCCUnavailable("Malformed match history")
            # Cancelled games may lack an end timestamp and must not abort a valid batch.
            history.extend(match for match in matches if match.get("end_reason") == "finished")
        try:
            return sorted(history, key=lambda match: _parse_time(match["ended_at"]), reverse=True)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise StatsCCUnavailable("Malformed finished match timestamp") from exc

    def download_matches(self, user: UserInfo) -> list[UserFullMatchStats]:
        """Fetch recent overlay matches. Empty/unsupported accounts must use another source."""
        try:
            profile_id = str(UUID(user.r6_tracker_active_id or ""))
            history = self._ranked_history(profile_id)
            # Empty is not proof of inactivity: non-overlay users may have no match
            # telemetry at stats.cc even while their Ubisoft profile is up to date.
            if not history:
                raise StatsCCUnavailable("No stats.cc match telemetry")
            if self.config is None:
                self.config = self._get("config")
            result = []
            for match in history[:20]:
                if match.get("end_reason") != "finished":
                    continue
                match_id = str(UUID(match["id"]))
                # Teammates share match IDs; fetch each finished match once per batch.
                if match_id not in self.details:
                    self.details[match_id] = self._get(f"matches/{match_id}")
                detail = self.details[match_id]
                result.append(parse_match(match, detail, self.config, user))
            if not result:
                raise StatsCCUnavailable("No completed ranked matches")
            return result
        except (KeyError, TypeError, ValueError) as exc:
            raise StatsCCUnavailable("Unsupported stats.cc response or missing profile ID") from exc
