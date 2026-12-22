import unittest

from nba_chat_app_clean import DefenseResearchRequest, NBAStatsLiteClient


class ShotZoneLastGamesTests(unittest.TestCase):
    def test_backcourt_and_aggregate_do_not_inflate_corner_rankings(self):
        from playerstyles import _normalize_shot_location_rows

        payload = {"resultSet": {
            "headers": [{"columnNames": ["Left Corner 3", "Right Corner 3", "Backcourt", "Corner 3"]}, {}],
            "rowSet": [[1, 2, 5, .4, 3, 6, .5, 0, 1, 0, 5, 11, .455]],
        }}
        zones = _normalize_shot_location_rows(payload, ["TEAM_ID"])[0]["zones"]
        self.assertEqual(zones[-1]["FGA"], 11)
        totals = NBAStatsLiteClient()._player_shot_zone_totals(zones)
        self.assertEqual(totals["corner_3_shot_volume"], (11, 5))

    def test_last_15_uses_live_filtered_zone_totals(self):
        client = NBAStatsLiteClient()
        client._endpoint_cache = {}
        client._get_nba_endpoint = lambda endpoint, params, **kwargs: [{"WL": "W"} for _ in range(15)]
        seen = {}

        def zone_rows(season, team_id, **params):
            seen.update(params)
            return [
                {"GROUP_VALUE": "Restricted Area", "FGA": 30},
                {"GROUP_VALUE": "In The Paint (Non-RA)", "FGA": 15},
                {"GROUP_VALUE": "Mid-Range", "FGA": 15},
                {"GROUP_VALUE": "Left Corner 3", "FGA": 10},
                {"GROUP_VALUE": "Right Corner 3", "FGA": 5},
                {"GROUP_VALUE": "Above the Break 3", "FGA": 25},
            ]

        client._opponent_zone_rows = zone_rows
        profile = client._team_opponent_zones_last_games("Golden State Warriors", "2026-27", 1610612744)
        self.assertEqual(seen["last_games"], 15)
        self.assertIn("rim_shot_defense[FGA_per_game=2.0, volume_share=30.0%]", profile)
        self.assertIn("corner_3_shot_defense[FGA_per_game=1.0, volume_share=15.0%]", profile)

    def test_last_15_does_not_require_a_player(self):
        request = DefenseResearchRequest(defensive_team="Golden State Warriors", shot_zone_presence="last15")
        self.assertEqual(request.shot_zone_presence, "last15")

    def test_custom_game_count_reaches_live_zone_query(self):
        client = NBAStatsLiteClient()
        client._endpoint_cache = {}
        client._get_nba_endpoint = lambda endpoint, params, **kwargs: [{"WL": "W"} for _ in range(12)]
        seen = {}
        def zone_rows(season, team_id, **params):
            seen.update(params)
            return [{"GROUP_VALUE": "Restricted Area", "FGA": 24}]
        client._opponent_zone_rows = zone_rows
        profile = client._team_opponent_zones_last_games("Golden State Warriors", "2026-27", 1610612744, games=6)
        self.assertEqual(seen["last_games"], 6)
        self.assertIn("FGA_per_game=4.0", profile)
        request = DefenseResearchRequest(defensive_team="Golden State Warriors", shot_zone_presence="last6")
        self.assertEqual(request.shot_zone_presence, "last6")

    def test_without_player_ignores_game_in_progress(self):
        client = NBAStatsLiteClient()
        client._endpoint_cache = {}
        client._find_player_id = lambda name, season: 123
        logs = {
            "teamgamelog": [
                {"Game_ID": "3", "GAME_DATE": "DEC 08, 2026", "WL": None},
                {"Game_ID": "2", "GAME_DATE": "DEC 05, 2026", "WL": "W"},
                {"Game_ID": "4", "GAME_DATE": "DEC 01, 2026", "WL": "L"},
                {"Game_ID": "1", "GAME_DATE": "NOV 29, 2026", "WL": "L"},
            ],
            "playergamelog": [
                {"Game_ID": "2", "MIN": 24, "MATCHUP": "BOS @ NYK"},
                {"Game_ID": "4", "MIN": 32, "MATCHUP": "NYK @ BOS"},
            ],
        }
        client._get_nba_endpoint = lambda endpoint, params, **kwargs: logs[endpoint]

        def zone_rows(season, team_id, date_from, date_to):
            self.assertEqual((date_from, date_to), ("11/29/2026", "12/01/2026"))
            return [{"GROUP_VALUE": "Restricted Area", "FGA": 20, "FGM": 10}]

        client._opponent_zone_rows = zone_rows
        rows, count = client._presence_opponent_zone_totals("Boston Celtics", "2026-27", 1610612738, "Mitchell Robinson", "without")
        self.assertEqual(count, 2)
        self.assertEqual(rows[0]["FGA"], 20)

    def test_invalid_game_counts_are_rejected(self):
        for count in ("last0", "last83", "last3.5", "last"):
            with self.subTest(count=count), self.assertRaises(ValueError):
                DefenseResearchRequest(defensive_team="Golden State Warriors", shot_zone_presence=count)


if __name__ == "__main__":
    unittest.main()
