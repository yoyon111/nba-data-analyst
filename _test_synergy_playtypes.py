import importlib.util
from pathlib import Path

module_path = Path(r"C:\Users\yon\Desktop\nba_sequential_chat\nba_chat_app_clean.py")
spec = importlib.util.spec_from_file_location("nba_chat_app_clean", module_path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

candidates = [
    "Transition",
    "PRBallHandler",
    "Spotup",
    "Isolation",
    "PRRollman",
    "Postup",
    "Misc",
    "OffRebound",
    "Cut",
    "Handoff",
    "OffScreen",
]
client = mod.NBAStatsLiteClient()
for play_type in candidates:
    params = {
        "LeagueID": "00",
        "PerMode": "PerGame",
        "PlayType": play_type,
        "PlayerOrTeam": "P",
        "SeasonType": "Regular Season",
        "SeasonYear": "2025-26",
        "TypeGrouping": "Offensive",
    }
    try:
        rows = client._get_nba_endpoint("synergyplaytypes", params)
        print(f"OK {play_type} rows={len(rows)}")
    except Exception as exc:
        print(f"FAIL {play_type} error={exc}")
