import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from nba_chat_app_clean import InsufficientDriveCoverage, NBAStatsLiteClient, _drive_defense_rankings_rows


class DriveCoverageTests(unittest.TestCase):
    def rank(self, counts, expected=(16, 1, 1)):
        team = dict(id=1, abbreviation="IND", full_name="Indiana Pacers")
        day = datetime(2026, 12, 1)
        windows = [(day, day, n) for n in expected]
        samples = [
            [dict(GP=n, DRIVES=40*n, DRIVE_FGM=8*n, DRIVE_FGA=16*n,
                  DRIVE_PTS=20*n, DRIVE_FTA=5*n)] if n else []
            for n in counts
        ]
        with patch("nba_chat_app_clean._drive_tracking_rows", side_effect=samples):
            return _drive_defense_rankings_rows(None, "2026-27", {"IND": team}, team, None, windows)

    def test_partial_coverage_uses_tracked_games(self):
        for counts in [(15, 1, 1), (16, 0, 1), (16, 1, 1)]:
            rows, info = self.rank(counts)
            self.assertEqual(info["requested_game_count"], 18)
            self.assertEqual(info["game_count"], sum(counts))
            self.assertEqual(rows[0]["PTS"], 20)
            self.assertEqual(rows[0]["POINTS_PER_DRIVE"], 0.5)

    def test_minimum_coverage(self):
        _, info = self.rank([9], [10])
        self.assertEqual(info["game_count"], 9)
        for tracked, expected in ((8, 10), (3, 5), (16, 18)):
            with self.assertRaisesRegex(InsufficientDriveCoverage, f"{tracked} of {expected}"):
                self.rank([tracked], [expected])

    def test_invalid_coverage(self):
        for counts in [(0, 0, 0), (17, 1, 1)]:
            with self.assertRaises(RuntimeError):
                self.rank(counts)

    def test_completed_game_log_retries_after_timeout(self):
        client = NBAStatsLiteClient()
        client._endpoint_cache = {}
        payload = {"resultSets": [{"headers": ["GAME_DATE", "WL"], "rowSet": [
            ["DEC 19, 2026", None], ["DEC 17, 2026", "W"],
        ]}]}
        with (
            patch.object(client, "_get_nba_endpoint", side_effect=TimeoutError),
            patch("playerstyles.fetch_stats_payload", return_value=payload) as fallback,
        ):
            games = client._completed_team_games("2026-27", 1610612742)
        self.assertEqual(fallback.call_args.args[0], "teamgamelog")
        self.assertEqual(games, [{"GAME_DATE": "DEC 17, 2026", "WL": "W"}])

    def test_timeout_uses_saved_comparison_with_live_target(self):
        teams = {str(i): dict(id=i, abbreviation=str(i), full_name=str(i)) for i in range(30)}
        target = teams["0"]
        sample = dict(GP=10, DRIVES=400, DRIVE_FGM=80, DRIVE_FGA=160, DRIVE_PTS=200, DRIVE_FTA=50)
        saved = datetime.now() - timedelta(hours=24)
        cached_row = dict(TEAM_ABBREVIATION="1", PLAY_TYPE="drives", PTS=24)

        def fetch(*args, OpponentTeamID, **kwargs):
            if OpponentTeamID == 1:
                raise TimeoutError("NBA tracking timed out")
            return [sample]

        with (
            patch("nba_chat_app_clean._recent_drive_comparisons", return_value={"1": (cached_row, saved)}),
            patch("nba_chat_app_clean._drive_tracking_rows", side_effect=fetch),
            self.assertLogs("nba_chat_app", level="WARNING"),
        ):
            rows, info = _drive_defense_rankings_rows(None, "2026-27", teams, target, None, [(saved, saved, 10)])
        self.assertEqual(len(rows), 30)
        self.assertEqual(rows[0]["PTS"], 20)
        self.assertEqual(rows[1]["PTS"], 24)
        self.assertEqual(info["game_count"], 10)
        self.assertEqual(info["reused_comparisons"], 1)
        self.assertEqual(info["oldest_saved_comparison_at"], saved.isoformat(timespec="minutes"))
