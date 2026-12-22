import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from nba_chat_app_clean import DefenseResearchRequest, NBAStatsLiteClient
from synergy_windows import PLAY_TYPES, WindowUnavailable, last_n_defense_comparison_rows


TARGET = 1610612744
OTHER = 1610612738
TEAM_IDS = [TARGET, OTHER, *range(1000, 1028)]


def write_snapshot(directory: Path, name: str, target_gp: int) -> None:
    rows = {}
    for play_type in PLAY_TYPES:
        entries = []
        for team_id in TEAM_IDS:
            is_target = team_id == TARGET
            is_tied_other = team_id == OTHER
            points = 10 if is_target and target_gp == 5 else 40 if is_target or is_tied_other else 60
            possessions = 10 if is_target and target_gp == 5 else 40 if is_target else 100 if is_tied_other and play_type == "Isolation" else 10
            entries.append({
                "TEAM_ID": team_id,
                "TEAM_NAME": "Golden State Warriors" if is_target else "Boston Celtics" if is_tied_other else f"Team {team_id}",
                "PLAY_TYPE": play_type,
                "GP": target_gp if is_target else 20,
                "PTS": points,
                "POSS": possessions,
                "FGM": 5 if is_target and target_gp == 5 else 20,
                "FGA": 10 if is_target and target_gp == 5 else 50 if is_target else 40,
                "FG_PCT": 0.5 if not is_target or target_gp == 5 else 0.4,
            })
        rows[play_type] = entries
    payload = {
        "season": "2026-27",
        "team_gp": {str(team_id): target_gp if team_id == TARGET else 20 for team_id in TEAM_IDS},
        "play_types": rows,
    }
    (directory / name).write_text(json.dumps(payload), encoding="utf-8")


def write_progress_snapshot(directory: Path, gp: int) -> None:
    rows = {}
    for play_type in PLAY_TYPES:
        rows[play_type] = [
            {
                "TEAM_ID": team_id,
                "TEAM_NAME": "Golden State Warriors" if team_id == TARGET else "Boston Celtics" if team_id == OTHER else f"Team {team_id}",
                "PLAY_TYPE": play_type,
                "PTS": gp * 2 if team_id == TARGET else 60,
                "POSS": gp * 3 if team_id == TARGET else 30,
                "FGM": gp if team_id == TARGET else 20,
                "FGA": gp * 3 if team_id == TARGET else 40,
                "FG_PCT": 0.333 if team_id == TARGET else 0.5,
            }
            for team_id in TEAM_IDS
        ]
    payload = {
        "season": "2026-27",
        "team_gp": {str(team_id): gp if team_id == TARGET else 20 for team_id in TEAM_IDS},
        "play_types": rows,
    }
    (directory / f"2026-27_202612{gp:02d}T120000Z.json").write_text(json.dumps(payload), encoding="utf-8")


class SynergyWindowTests(unittest.TestCase):
    def test_last_15_and_player_filter_are_mutually_exclusive(self):
        with self.assertRaisesRegex(ValueError, "either recent games or a full-season"):
            DefenseResearchRequest(
                defensive_team="Golden State Warriors", synergy_scope="last15",
                synergy_player="A Player", synergy_presence="with",
            )
        request = DefenseResearchRequest(
            defensive_team="Golden State Warriors", synergy_scope="season",
            synergy_player="A Player", synergy_presence="with",
        )
        self.assertEqual(request.synergy_presence, "with")

    def test_custom_recent_window_uses_exact_snapshot_boundary(self):
        request = DefenseResearchRequest(defensive_team="Golden State Warriors", synergy_scope="last5")
        self.assertEqual(request.synergy_scope, "last5")
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for gp in (5, 10):
                write_progress_snapshot(directory, gp)
            rows = last_n_defense_comparison_rows("2026-27", TARGET, games=5, directory=directory)
            target = next(row for row in rows if row["TEAM_ID"] == TARGET and row["PLAY_TYPE"] == "Isolation")
            self.assertEqual(target["GP"], 5)

    def test_last_15_replaces_only_target_and_ranks_by_window_fg_percentage(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            write_snapshot(directory, "2026-27_20261101T120000Z.json", 5)
            write_snapshot(directory, "2026-27_20261201T120000Z.json", 20)
            rows = last_n_defense_comparison_rows("2026-27", TARGET, directory=directory)
            target = next(row for row in rows if row["TEAM_ID"] == TARGET and row["PLAY_TYPE"] == "Isolation")
            other = next(row for row in rows if row["TEAM_ID"] == OTHER and row["PLAY_TYPE"] == "Isolation")
            self.assertEqual(target["PTS"], 2)
            self.assertEqual(other["PTS"], 2)
            self.assertEqual(target["PPP"], 1)
            self.assertEqual(other["PPP"], 0.4)
            self.assertEqual(target["FG_PCT"], 0.375)
            self.assertEqual(other["FG_PCT"], 0.5)
            formatted = NBAStatsLiteClient()._format_team_play_types(rows, "Golden State Warriors")
            self.assertIn("Isolation defense_rank[1/30]", formatted)

    def test_player_window_rebuilds_fg_percentage(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for gp in (5, 6, 7, 8):
                write_progress_snapshot(directory, gp)
            rows = last_n_defense_comparison_rows(
                "2026-27", TARGET, games=None, directory=directory, selected_game_positions={6, 8},
            )
            row = next(row for row in rows if row["TEAM_ID"] == TARGET and row["PLAY_TYPE"] == "Isolation")
            self.assertEqual(row["PPP"], 2 / 3)
            self.assertEqual((row["FGM"], row["FGA"], row["FG_PCT"]), (2, 6, 0.333))

    def test_exact_gp_boundary_is_required(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            write_snapshot(directory, "2026-27_20261201T120000Z.json", 20)
            with self.assertRaisesRegex(WindowUnavailable, "GP 5"):
                last_n_defense_comparison_rows("2026-27", TARGET, directory=directory)

    def test_last_15_fallback_prefers_16_then_14_games(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for gp in (14, 16, 30):
                write_progress_snapshot(directory, gp)
            def target_row():
                rows = last_n_defense_comparison_rows("2026-27", TARGET, directory=directory)
                return next(row for row in rows if row["TEAM_ID"] == TARGET and row["PLAY_TYPE"] == "Isolation")
            self.assertEqual(target_row()["GP"], 16)
            self.assertEqual(target_row()["PTS"], 2)
            (directory / "2026-27_20261214T120000Z.json").unlink()
            self.assertEqual(target_row()["GP"], 14)
            self.assertEqual(target_row()["PTS"], 2)
            write_progress_snapshot(directory, 15)
            self.assertEqual(target_row()["GP"], 15)

    def test_player_selected_games_use_individual_gp_deltas(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for gp in range(5, 21):
                write_progress_snapshot(directory, gp)
            rows = last_n_defense_comparison_rows(
                "2026-27", TARGET, games=None, directory=directory, selected_game_positions={6, 8},
            )
            target = next(row for row in rows if row["TEAM_ID"] == TARGET and row["PLAY_TYPE"] == "Isolation")
            self.assertEqual(target["GP"], 2)
            self.assertEqual(target["PTS"], 2)
            self.assertEqual(target["POSS"], 6)
            (directory / "2026-27_20261207T120000Z.json").unlink()
            partial_rows = last_n_defense_comparison_rows(
                "2026-27", TARGET, games=None, directory=directory, selected_game_positions={6, 8},
            )
            partial_target = next(row for row in partial_rows if row["TEAM_ID"] == TARGET and row["PLAY_TYPE"] == "Isolation")
            self.assertEqual(partial_target["GP"], 1)
            self.assertEqual(partial_target["PTS"], 2)
            self.assertEqual(partial_target["POSS"], 3)
            with self.assertRaisesRegex(WindowUnavailable, "No selected player games"):
                last_n_defense_comparison_rows(
                    "2026-27", TARGET, games=None, directory=directory, selected_game_positions={8},
                )

    def test_consecutive_player_games_need_only_outer_boundaries(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for gp in (5, 6, 8, 20):
                write_progress_snapshot(directory, gp)
            rows = last_n_defense_comparison_rows(
                "2026-27", TARGET, games=None, directory=directory,
                selected_game_positions={6, 7, 8},
            )
            target = next(row for row in rows if row["TEAM_ID"] == TARGET and row["PLAY_TYPE"] == "Isolation")
            self.assertEqual(target["GP"], 3)
            self.assertEqual(target["PTS"], 2)
            self.assertEqual(target["POSS"], 9)
            (directory / "2026-27_20261208T120000Z.json").unlink()
            partial_rows = last_n_defense_comparison_rows(
                "2026-27", TARGET, games=None, directory=directory,
                selected_game_positions={6, 7, 8},
            )
            partial_target = next(row for row in partial_rows if row["TEAM_ID"] == TARGET and row["PLAY_TYPE"] == "Isolation")
            self.assertEqual(partial_target["GP"], 1)

    def test_season_player_filter_uses_games_outside_last_15(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for gp in range(5, 31):
                write_progress_snapshot(directory, gp)
            rows = last_n_defense_comparison_rows(
                "2026-27", TARGET, games=None, directory=directory,
                selected_game_positions={9, 24},
            )
            target = next(row for row in rows if row["TEAM_ID"] == TARGET and row["PLAY_TYPE"] == "Isolation")
            self.assertEqual(target["GP"], 2)
            self.assertEqual(target["PTS"], 2)
            self.assertEqual(target["POSS"], 6)
            partial_rows = last_n_defense_comparison_rows(
                "2026-27", TARGET, games=None, directory=directory,
                selected_game_positions={5, 9},
            )
            partial_target = next(row for row in partial_rows if row["TEAM_ID"] == TARGET and row["PLAY_TYPE"] == "Isolation")
            self.assertEqual(partial_target["GP"], 2)
            first_only_rows = last_n_defense_comparison_rows(
                "2026-27", TARGET, games=None, directory=directory,
                selected_game_positions={5},
            )
            first_only_target = next(row for row in first_only_rows if row["TEAM_ID"] == TARGET and row["PLAY_TYPE"] == "Isolation")
            self.assertEqual(first_only_target["GP"], 1)

    def test_first_snapshot_counts_as_one_selected_game(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            write_progress_snapshot(directory, 5)
            write_progress_snapshot(directory, 20)
            first_path = directory / "2026-27_20261205T120000Z.json"
            first = json.loads(first_path.read_text(encoding="utf-8"))
            for rows in first["play_types"].values():
                next(row for row in rows if row["TEAM_ID"] == TARGET)["PTS"] = 20
            first_path.write_text(json.dumps(first), encoding="utf-8")
            rows = last_n_defense_comparison_rows(
                "2026-27", TARGET, games=None, directory=directory,
                selected_game_positions={2, 4, 5},
            )
            target = next(row for row in rows if row["TEAM_ID"] == TARGET and row["PLAY_TYPE"] == "Isolation")
            self.assertEqual(target["GP"], 1)
            self.assertEqual(target["PTS"], 4)
            self.assertEqual(target["POSS"], 3)
            with self.assertRaisesRegex(WindowUnavailable, "No selected player games"):
                last_n_defense_comparison_rows(
                    "2026-27", TARGET, games=None, directory=directory,
                    selected_game_positions={2, 4},
                )

    def test_player_presence_only_counts_appearances_for_defensive_team(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            write_progress_snapshot(directory, 20)
            client = NBAStatsLiteClient()
            client._endpoint_cache = {}
            client._find_player_id = lambda name, season: 7
            team_games = [
                {"Game_ID": str(gp), "GAME_DATE": f"NOV {gp:02d}, 2026", "WL": "W"}
                for gp in range(1, 21)
            ]
            player_games = [
                {"Game_ID": "6", "MIN": "25:00", "MATCHUP": "GSW @ BOS"},
                {"Game_ID": "8", "MIN": "31", "TEAM_ID": TARGET},
                {"Game_ID": "9", "MIN": "0:00", "MATCHUP": "GSW vs. BOS"},
                {"Game_ID": "12", "MIN": "34", "MATCHUP": "BOS vs. GSW"},
            ]
            client._get_nba_endpoint = lambda endpoint, params, **kwargs: (
                list(reversed(team_games)) if endpoint == "teamgamelog" else player_games
            )
            with patch("nba_chat_app_clean.SYNERGY_DAILY_SNAPSHOT_DIR", directory):
                self.assertEqual(
                    client._synergy_player_game_positions("2026-27", TARGET, "A Player", "with"),
                    {6, 8},
                )
                self.assertEqual(
                    client._synergy_player_game_positions("2026-27", TARGET, "A Player", "without"),
                    set(range(1, 21)) - {6, 8},
                )


if __name__ == "__main__":
    unittest.main()
