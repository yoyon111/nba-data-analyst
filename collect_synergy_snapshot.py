"""Save an immutable, season-cumulative NBA Synergy defensive snapshot.

Run once per day after games have been processed. A snapshot is written only
after every defensive play-type request succeeds.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from nba_chat_app_clean import CURRENT_SEASON, NBAStatsLiteClient, _format_season


PLAY_TYPES = (
    "Isolation", "Transition", "PRBallHandler", "PRRollman", "Postup",
    "Spotup", "Handoff", "Cut", "OffScreen", "OffRebound", "Misc",
)
SNAPSHOT_DIR = Path(__file__).resolve().parent / "cache" / "synergy_daily_snapshots"
STATUS_PATH = Path(__file__).resolve().parent / "chat_ui" / "synergy_snapshot_status.json"


def _team_gp(rows_by_play_type: dict[str, list[dict]]) -> tuple[dict[str, int], dict[str, list[int]]]:
    values: dict[str, set[int]] = {}
    for rows in rows_by_play_type.values():
        for row in rows:
            team_id = str(row.get("TEAM_ID") or "")
            if team_id and row.get("GP") is not None:
                values.setdefault(team_id, set()).add(int(row["GP"]))
    consistent = {team_id: next(iter(counts)) for team_id, counts in values.items() if len(counts) == 1}
    inconsistent = {team_id: sorted(counts) for team_id, counts in values.items() if len(counts) != 1}
    return consistent, inconsistent


def collect(season: str = CURRENT_SEASON, directory: Path = SNAPSHOT_DIR) -> dict:
    season = _format_season(season)
    client = NBAStatsLiteClient()
    rows_by_play_type = {}
    for play_type in PLAY_TYPES:
        rows = client._get_nba_endpoint(
            "synergyplaytypes",
            {
                "LeagueID": "00", "PerMode": "Totals", "PlayType": play_type,
                "PlayerOrTeam": "T", "SeasonType": "Regular Season",
                "SeasonYear": season, "TypeGrouping": "Defensive",
            },
        )
        if not rows:
            raise RuntimeError(f"Synergy returned no defensive {play_type} rows; snapshot not saved")
        rows_by_play_type[play_type] = rows
    game_counts, inconsistent = _team_gp(rows_by_play_type)
    if inconsistent:
        raise RuntimeError(f"Inconsistent GP across play types: {inconsistent}; snapshot not saved")
    if len(game_counts) != 30:
        raise RuntimeError(f"Expected 30 teams, found {len(game_counts)}; snapshot not saved")

    directory.mkdir(parents=True, exist_ok=True)
    previous_files = sorted(directory.glob(f"{season}_*.json"))
    previous = json.loads(previous_files[-1].read_text(encoding="utf-8")) if previous_files else None
    previous_counts = (previous or {}).get("team_gp", {})
    gp_changes = {
        team_id: gp - int(previous_counts[team_id])
        for team_id, gp in game_counts.items() if team_id in previous_counts
    }
    if any(change < 0 for change in gp_changes.values()):
        raise RuntimeError("A team GP decreased since the prior snapshot; snapshot not saved")

    captured_at = datetime.now(timezone.utc)
    payload = {
        "captured_at_utc": captured_at.isoformat(timespec="seconds"),
        "season": season,
        "source": "stats.nba.com/stats/synergyplaytypes",
        "scope": "team defensive regular season cumulative totals",
        "team_gp": game_counts,
        "gp_change_since_previous": gp_changes,
        "previous_snapshot": previous_files[-1].name if previous_files else None,
        "play_types": rows_by_play_type,
    }
    filename = f"{season}_{captured_at:%Y%m%dT%H%M%SZ}.json"
    target = directory / filename
    if target.exists():
        raise RuntimeError(f"Snapshot already exists: {target}")
    temporary = directory / f".{filename}.tmp"
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(target)
    status = {
        "available": True,
        "captured_at_utc": payload["captured_at_utc"],
        "season": season,
    }
    temporary_status = STATUS_PATH.with_suffix(".json.tmp")
    temporary_status.write_text(json.dumps(status), encoding="utf-8")
    temporary_status.replace(STATUS_PATH)
    print(json.dumps({
        "snapshot": str(target), "season": season,
        "teams_updated": sum(change > 0 for change in gp_changes.values()),
        "teams_with_multiple_new_games": [team_id for team_id, change in gp_changes.items() if change > 1],
        "baseline": previous is None,
    }))
    return payload


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--season", default=CURRENT_SEASON)
    args = parser.parse_args()
    collect(args.season)
