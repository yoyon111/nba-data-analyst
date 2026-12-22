"""Build defensive play-type comparison rows from saved cumulative snapshots."""

from __future__ import annotations

import json
import math
from pathlib import Path


PLAY_TYPES = (
    "Isolation", "Transition", "PRBallHandler", "PRRollman", "Postup",
    "Spotup", "Handoff", "Cut", "OffScreen", "OffRebound", "Misc",
)
SNAPSHOT_DIR = Path(__file__).resolve().parent / "cache" / "synergy_daily_snapshots"


class WindowUnavailable(RuntimeError):
    """The saved snapshots cannot establish an exact game-count window."""


def _load(path: Path, season: str) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("season") != season or not isinstance(payload.get("team_gp"), dict):
        raise WindowUnavailable(f"Invalid Synergy snapshot: {path.name}")
    return payload


def _field_goal_points(row: dict):
    attempts, made = row.get("FGA"), row.get("FGM")
    if attempts == 0:
        return 0
    if attempts is None or made is None:
        return None
    if row.get("FG3M") is not None:
        return 2 * made + row["FG3M"]
    if row.get("EFG_PCT") is None:
        return None
    # Published eFG% has three decimals. Recover points only if the count is unique.
    estimate = 2 * attempts * row["EFG_PCT"]
    tolerance = attempts * 0.001 + 1e-9
    low = max(2 * made, math.ceil(estimate - tolerance))
    high = min(3 * made, math.floor(estimate + tolerance))
    return low if low == high else None


def _counts(row: dict, baseline: dict, divisor: int = 1) -> dict[str, float]:
    counts = {
        key: (float(row[key]) - float(baseline[key])) / divisor
        for key in ("PTS", "POSS", "FGM", "FGA")
        if row.get(key) is not None and baseline.get(key) is not None
    }
    points, before = _field_goal_points(row), _field_goal_points(baseline)
    if points is not None and before is not None:
        counts["FG_POINTS"] = (points - before) / divisor
    return counts


def last_n_defense_comparison_rows(
    season: str, team_id: int, games: int | None = 15, directory: Path = SNAPSHOT_DIR,
    selected_game_positions: set[int] | None = None,
) -> list[dict]:
    """Return 30-team rows: target's selected games, others' season to date.

    Window FG% comes from the sum of field goals made divided by attempts.
    Percentages are never subtracted from cumulative snapshots. For player filters, the first
    cumulative snapshot intentionally contributes one average synthetic game
    when its recorded GP is selected; earlier games are ignored.
    """
    paths = sorted(directory.glob(f"{season}_*.json"))
    if not paths:
        raise WindowUnavailable(f"No saved Synergy snapshots for {season}")
    current = _load(paths[-1], season)
    team_key = str(team_id)
    current_gp = current["team_gp"].get(team_key)
    if current_gp is None:
        raise WindowUnavailable(f"Team {team_id} is missing from the latest Synergy snapshot")
    current_gp = int(current_gp)
    boundary_gp = current_gp - games if games is not None else 0
    if games is not None and boundary_gp < 0:
        raise WindowUnavailable(f"Need {games} games of history; latest snapshot has GP {current_gp}")
    boundary = None
    if selected_game_positions is None:
        candidate_windows = (games, games + 1, games - 1) if games == 15 else (games,)
        for window_games in candidate_windows:
            candidate_boundary_gp = current_gp - window_games
            if candidate_boundary_gp < 0:
                continue
            for path in reversed(paths[:-1]):
                candidate = _load(path, season)
                candidate_gp = candidate["team_gp"].get(team_key)
                if candidate_gp is not None and int(candidate_gp) == candidate_boundary_gp:
                    boundary = candidate
                    boundary_gp = candidate_boundary_gp
                    break
            if boundary is not None:
                break
    if selected_game_positions is None and boundary is None:
        raise WindowUnavailable(
            f"No snapshot at GP {current_gp - games} for team {team_id}"
            + (f" or fallback GP {current_gp - games - 1}/{current_gp - games + 1}" if games == 15 else "")
        )

    selected_deltas: dict[str, dict[str, float]] | None = None
    usable_game_count = 0
    if selected_game_positions is not None:
        valid_positions = set(range(boundary_gp + 1, int(current_gp) + 1))
        if not selected_game_positions or not selected_game_positions <= valid_positions:
            raise WindowUnavailable("No qualifying games in the selected season window")
        snapshots_by_gp = {}
        for path in paths:
            candidate = _load(path, season)
            gp = candidate["team_gp"].get(team_key)
            if gp is not None:
                snapshots_by_gp[int(gp)] = candidate
        selected_deltas = {play_type: dict.fromkeys(("PTS", "POSS", "FGM", "FGA", "FG_POINTS"), 0.0) for play_type in PLAY_TYPES}
        first_saved_gp = min(snapshots_by_gp)
        if first_saved_gp > 0 and first_saved_gp in selected_game_positions:
            first_snapshot = snapshots_by_gp[first_saved_gp]
            for play_type in PLAY_TYPES:
                first_rows = first_snapshot.get("play_types", {}).get(play_type) or []
                first_row = next((r for r in first_rows if str(r.get("TEAM_ID")) == team_key), None)
                if first_row is None:
                    raise WindowUnavailable(f"Missing {play_type} data in the first team snapshot")
                selected_deltas[play_type] = _counts(
                    first_row, dict.fromkeys(("PTS", "POSS", "FGM", "FGA"), 0), first_saved_gp,
                )
            usable_game_count += 1
        later_games = sorted(gp for gp in selected_game_positions if gp > first_saved_gp)
        runs: list[tuple[int, int]] = []
        for gp in later_games:
            if runs and gp == runs[-1][1] + 1:
                runs[-1] = (runs[-1][0], gp)
            else:
                runs.append((gp, gp))
        for start_gp, end_gp in runs:
            boundaries = sorted(gp for gp in snapshots_by_gp if start_gp - 1 <= gp <= end_gp)
            if len(boundaries) < 2:
                continue
            before_gp, after_gp = boundaries[0], boundaries[-1]
            before = snapshots_by_gp[before_gp]
            after = snapshots_by_gp[after_gp]
            run_deltas = {}
            for play_type in PLAY_TYPES:
                before_rows = before.get("play_types", {}).get(play_type) or []
                after_rows = after.get("play_types", {}).get(play_type) or []
                before_row = next((r for r in before_rows if str(r.get("TEAM_ID")) == team_key), None)
                after_row = next((r for r in after_rows if str(r.get("TEAM_ID")) == team_key), None)
                if before_row is None or after_row is None:
                    break
                delta = _counts(after_row, before_row)
                if any(value < 0 for value in delta.values()):
                    raise WindowUnavailable(f"Negative {play_type} delta from GP {before_gp} to {after_gp} suggests a revision")
                run_deltas[play_type] = delta
            if len(run_deltas) != len(PLAY_TYPES):
                continue
            usable_game_count += after_gp - before_gp
            for play_type, delta in run_deltas.items():
                previous = selected_deltas[play_type]
                selected_deltas[play_type] = {key: previous[key] + delta[key] for key in previous.keys() & delta.keys()}
        if usable_game_count == 0:
            raise WindowUnavailable("No selected player games have usable before-and-after Synergy snapshots")

    current_by_type: dict[str, dict[str, dict]] = {}
    boundary_by_type: dict[str, dict] = {}
    season_possessions: dict[str, float] = {}
    for play_type in PLAY_TYPES:
        current_rows = current.get("play_types", {}).get(play_type)
        boundary_rows = boundary.get("play_types", {}).get(play_type) if boundary is not None else None
        if not isinstance(current_rows, list) or (selected_game_positions is None and not isinstance(boundary_rows, list)):
            raise WindowUnavailable(f"Missing {play_type} data in a saved snapshot")
        indexed = {str(row.get("TEAM_ID")): row for row in current_rows}
        if len(indexed) != 30:
            raise WindowUnavailable(f"Expected 30 teams for {play_type}, found {len(indexed)}")
        current_by_type[play_type] = indexed
        baseline = next((row for row in boundary_rows if str(row.get("TEAM_ID")) == team_key), None) if boundary_rows is not None else None
        if team_key not in indexed or (selected_game_positions is None and baseline is None):
            raise WindowUnavailable(f"Missing team {team_id} {play_type} data at a window boundary")
        boundary_by_type[play_type] = baseline
        for key, row in indexed.items():
            season_possessions[key] = season_possessions.get(key, 0.0) + float(row["POSS"])

    window_possessions = sum(
        selected_deltas[play_type]["POSS"] if selected_deltas is not None
        else float(current_by_type[play_type][team_key]["POSS"]) - float(boundary_by_type[play_type]["POSS"])
        for play_type in PLAY_TYPES
    )
    if window_possessions <= 0:
        raise WindowUnavailable("The selected team's window has no Synergy possessions")

    comparison_rows = []
    for play_type in PLAY_TYPES:
        for key, row in current_by_type[play_type].items():
            gp = int(current["team_gp"].get(key, 0))
            if gp <= 0:
                raise WindowUnavailable(f"Team {key} has no valid GP in the latest snapshot")
            item = dict(row)
            item["PLAY_TYPE"] = play_type
            if key == team_key:
                baseline = boundary_by_type[play_type]
                delta = selected_deltas[play_type] if selected_deltas is not None else _counts(row, baseline)
                if any(value < 0 for value in delta.values()):
                    raise WindowUnavailable(f"Negative {play_type} delta suggests a Synergy revision")
                points, possessions = delta["PTS"], delta["POSS"]
                made, attempts = delta.get("FGM"), delta.get("FGA")
                item["FGM"], item["FGA"] = made, attempts
                item["FG_PCT"] = round(made / attempts, 3) if made is not None and attempts and made <= attempts else None
                field_points = delta.get("FG_POINTS")
                item["EFG_PCT"] = round(field_points / (2 * attempts), 3) if field_points is not None and attempts else None
                games_used = usable_game_count if selected_game_positions is not None else current_gp - boundary_gp
                item["PPP"] = points / possessions if possessions else None
                item["PTS"] = points / games_used
                item["FGM_PER_GAME"] = made / games_used if made is not None else None
                item["FGA_PER_GAME"] = attempts / games_used if attempts is not None else None
                item["POSS"] = possessions
                item["FREQ"] = possessions / window_possessions
                item["GP"] = games_used
            else:
                denominator = season_possessions[key]
                possessions = float(row["POSS"])
                item["PPP"] = float(row["PTS"]) / possessions if possessions else None
                item["PTS"] = float(row["PTS"]) / gp
                item["FGM_PER_GAME"] = float(row["FGM"]) / gp if row.get("FGM") is not None else None
                item["FGA_PER_GAME"] = float(row["FGA"]) / gp if row.get("FGA") is not None else None
                item["FREQ"] = float(row["POSS"]) / denominator if denominator > 0 else 0.0
            comparison_rows.append(item)
    return comparison_rows
