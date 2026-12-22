import json
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from curl_cffi import requests as curl_requests
from pybaseball import statcast, statcast_pitcher_percentile_ranks

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')


BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / 'cache'
SYNERGY_SNAPSHOT_PATH = CACHE_DIR / 'playerstyles_synergy_snapshot.json'
SHOT_SNAPSHOT_PATH = CACHE_DIR / 'playerstyles_shot_snapshot.json'
ZONE_SNAPSHOT_PATH = CACHE_DIR / 'zone_percentile_snapshot.json'
PLAYERSTYLES_STATUS_PATH = BASE_DIR / 'chat_ui' / 'playerstyles_snapshot_status.json'


# Cache variables
_off_cache = None
_def_cache = None

# Play type mapping used by NBA.com's live synergy endpoint.
offensive_play_types = {
    "Pick-and-Roll": "PRBallHandler",
    "Isolation": "Isolation",
    "Transition": "Transition",
    "Roll Man": "PRRollman",
    "Post-Up": "Postup",
    "Spot-Up": "Spotup",
    "Cut": "Cut",
    "Off Screen": "OffScreen",
    "Putbacks": "OffRebound",
    "Hand-Off": "Handoff",
}

defensive_play_types = {
    "Isolation": "Isolation",
    "Transition": "Transition",
    "Pick-and-Roll": "PRBallHandler",
    "Roll Man": "PRRollman",
    "Post-Up": "Postup",
    "Spot-Up": "Spotup",
    "Hand-Off": "Handoff",
    "Off Screen": "OffScreen",
    "Putbacks": "OffRebound",
}


def get_current_season():
    today = datetime.now()
    start_year = today.year if today.month >= 9 else today.year - 1
    end_year = (start_year + 1) % 100
    return f"{start_year}-{end_year:02d}"


def get_current_mlb_season():
    today = datetime.now()
    return today.year if today.month >= 3 else today.year - 1


def mlb_season_range(year):
    return f"{year}-03-01", f"{year}-11-30"


def _normalize_pitcher_name(value):
    if pd.isna(value):
        return ""
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.split())


def _extract_qualified_pitchers(year):
    percentile_df = statcast_pitcher_percentile_ranks(year)
    if percentile_df.empty or "player_id" not in percentile_df.columns:
        raise ValueError(f"No Savant pitcher percentile rows found for {year}.")

    qualified = percentile_df.copy()
    qualified["player_id"] = pd.to_numeric(qualified["player_id"], errors="coerce")
    qualified = qualified[qualified["player_id"].notna()].copy()
    qualified["player_id"] = qualified["player_id"].astype(int)

    name_column = next((column for column in ("player_name", "name") if column in qualified.columns), None)
    name_map = {}
    if name_column:
        for _, row in qualified[["player_id", name_column]].dropna().drop_duplicates(subset=["player_id"]).iterrows():
            name_map[int(row["player_id"])] = _normalize_pitcher_name(row[name_column])

    return qualified["player_id"].drop_duplicates().tolist(), name_map


def _compute_zone_pct_percentiles(df, qualified_ids, name_map, year):
    if df.empty or "pitcher" not in df.columns or "zone" not in df.columns:
        raise ValueError("Statcast season pull did not include pitcher/zone columns.")

    working = df[["pitcher", "zone"]].copy()
    working["pitcher"] = pd.to_numeric(working["pitcher"], errors="coerce")
    working["zone"] = pd.to_numeric(working["zone"], errors="coerce")
    working = working[working["pitcher"].notna() & working["zone"].notna()].copy()
    working["pitcher"] = working["pitcher"].astype(int)
    working = working[working["pitcher"].isin(set(qualified_ids))].copy()
    if working.empty:
        raise ValueError(f"No qualified pitcher zone rows found for {year}.")

    working["in_zone"] = working["zone"].between(1, 9, inclusive="both")
    grouped = (
        working.groupby("pitcher", sort=False)
        .agg(zone_pitch_count=("zone", "size"), in_zone_count=("in_zone", "sum"))
        .reset_index()
    )
    grouped["zone_pct"] = (grouped["in_zone_count"] / grouped["zone_pitch_count"]) * 100.0
    grouped["zone_pct_percentile"] = grouped["zone_pct"].rank(pct=True, method="average") * 100.0
    grouped = grouped.sort_values(["zone_pct_percentile", "zone_pct", "pitcher"], ascending=[False, False, True]).reset_index(drop=True)

    records = []
    for _, row in grouped.iterrows():
        pitcher_id = int(row["pitcher"])
        records.append(
            {
                "player_id": pitcher_id,
                "pitcher_name": name_map.get(pitcher_id, str(pitcher_id)),
                "season": int(year),
                "zone_pct": round(float(row["zone_pct"]), 2),
                "zone_pct_percentile": round(float(row["zone_pct_percentile"]), 2),
                "zone_pitch_count": int(row["zone_pitch_count"]),
            }
        )
    return records


def save_zone_snapshot(season=None):
    year = int(season or get_current_mlb_season())
    start_date, end_date = mlb_season_range(year)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    print(f"Loading Savant-qualified pitcher pool for {year}...")
    qualified_ids, name_map = _extract_qualified_pitchers(year)
    print(f"Found {len(qualified_ids)} Savant-qualified pitchers for {year}.")

    print(f"Downloading league-wide Statcast pitch data for {year} ({start_date} to {end_date})...")
    season_df = statcast(start_dt=start_date, end_dt=end_date)
    records = _compute_zone_pct_percentiles(season_df, qualified_ids, name_map, year)

    payload = {
        "season": year,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source": "custom same-season Zone% percentile using Savant-qualified pitchers from statcast_pitcher_percentile_ranks",
        "records": records,
    }
    ZONE_SNAPSHOT_PATH.write_text(json.dumps(payload, ensure_ascii=True), encoding="utf-8")
    print(f"Saved Zone% snapshot to {ZONE_SNAPSHOT_PATH}")
    return ZONE_SNAPSHOT_PATH


def save_synergy_snapshot(season=None):
    season = season or get_current_season()
    load_all_data()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "season": season,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "offense": {},
        "defense": {},
    }
    for display_name, canonical_code in offensive_play_types.items():
        df = (_off_cache or {}).get(display_name)
        payload["offense"][canonical_code] = [] if df is None else df.to_dict("records")
    for display_name, canonical_code in defensive_play_types.items():
        df = (_def_cache or {}).get(display_name)
        payload["defense"][canonical_code] = [] if df is None else df.to_dict("records")
    missing_offense = [name for name, rows in payload["offense"].items() if not rows]
    incomplete_defense = [name for name, rows in payload["defense"].items() if len(rows) != 30]
    if missing_offense or incomplete_defense:
        raise RuntimeError(
            f"Incomplete playerstyles Synergy data: offense={missing_offense}, defense={incomplete_defense}"
        )
    temporary = SYNERGY_SNAPSHOT_PATH.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=True), encoding="utf-8")
    temporary.replace(SYNERGY_SNAPSHOT_PATH)
    print(f"Saved synergy snapshot to {SYNERGY_SNAPSHOT_PATH}")
    return SYNERGY_SNAPSHOT_PATH


def build_stats_headers():
    return {
        "Host": "stats.nba.com",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/134.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "keep-alive",
        "Origin": "https://www.nba.com",
        "Referer": "https://www.nba.com/",
        "x-nba-stats-origin": "stats",
        "x-nba-stats-token": "true",
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-site",
    }


def fetch_synergy_data(play_type_code, player_or_team, type_grouping, season=None, retries=3):
    params = {
        "LeagueID": "00",
        "PerMode": "PerGame",
        "PlayerOrTeam": player_or_team,
        "SeasonType": "Regular Season",
        "SeasonYear": season or get_current_season(),
        "PlayType": play_type_code,
        "TypeGrouping": type_grouping,
    }

    last_error = None
    for attempt in range(1, retries + 1):
        try:
            response = curl_requests.get(
                "https://stats.nba.com/stats/synergyplaytypes",
                params=params,
                headers=build_stats_headers(),
                impersonate="chrome",
                timeout=45,
            )
            response.raise_for_status()
            payload = response.json()
            result_sets = payload.get("resultSets") or []
            if not result_sets:
                raise ValueError("NBA response did not contain resultSets")

            result_set = result_sets[0]
            headers = result_set.get("headers", [])
            rows = result_set.get("rowSet", [])
            return pd.DataFrame(rows, columns=headers)
        except Exception as exc:
            last_error = exc
            if attempt < retries:
                wait_seconds = 2 * attempt
                print(f"Attempt {attempt} failed for {play_type_code} ({type_grouping}); retrying in {wait_seconds}s...")
                time.sleep(wait_seconds)

    raise last_error


def fetch_stats_payload(endpoint, params, retries=6, timeout=60):
    last_error = None
    for attempt in range(1, retries + 1):
        try:
            response = curl_requests.get(
                f"https://stats.nba.com/stats/{endpoint}",
                params=params,
                headers=build_stats_headers(),
                impersonate="chrome",
                timeout=timeout,
            )
            response.raise_for_status()
            return response.json()
        except Exception as exc:
            last_error = exc
            if attempt < retries:
                wait_seconds = min(30, 4 * attempt)
                print(f"Attempt {attempt} failed for {endpoint}; retrying in {wait_seconds}s...")
                time.sleep(wait_seconds)
    raise last_error


def _extract_shot_location_result_set(payload):
    result_sets = payload.get("resultSets") or payload.get("resultSet") or []
    if isinstance(result_sets, dict):
        return result_sets
    if isinstance(result_sets, list) and result_sets:
        return result_sets[0]
    raise ValueError("Shot location payload missing result set")


def _normalize_shot_location_rows(payload, base_columns):
    result_set = _extract_shot_location_result_set(payload)
    header_meta = result_set.get("headers") or []
    rows = result_set.get("rowSet") or []
    if len(header_meta) < 2 or not isinstance(header_meta[0], dict) or not isinstance(header_meta[1], dict):
        raise ValueError("Unexpected shot location header format")
    zone_names = [str(name) for name in (header_meta[0].get("columnNames") or [])]
    normalized_rows = []
    for row in rows:
        if len(row) < len(base_columns):
            continue
        entry = {column: row[index] for index, column in enumerate(base_columns)}
        zone_values = row[len(base_columns):]
        zones = []
        for zone_index, zone_name in enumerate(zone_names):
            if not zone_name or zone_name == "Backcourt":
                continue
            start = zone_index * 3
            if start + 2 >= len(zone_values):
                break
            zones.append(
                {
                    "GROUP_VALUE": zone_name,
                    "FGM": zone_values[start],
                    "FGA": zone_values[start + 1],
                    "FG_PCT": zone_values[start + 2],
                }
            )
        entry["zones"] = zones
        normalized_rows.append(entry)
    return normalized_rows


def fetch_player_shot_location_rows(season=None):
    season = season or get_current_season()
    payload = fetch_stats_payload(
        "leaguedashplayershotlocations",
        {
            "College": "",
            "Conference": "",
            "Country": "",
            "DateFrom": "",
            "DateTo": "",
            "DistanceRange": "By Zone",
            "Division": "",
            "DraftPick": "",
            "DraftYear": "",
            "GameScope": "",
            "GameSegment": "",
            "Height": "",
            "LastNGames": 0,
            "LeagueID": "00",
            "Location": "",
            "MeasureType": "Base",
            "Month": 0,
            "OpponentTeamID": 0,
            "Outcome": "",
            "PORound": 0,
            "PaceAdjust": "N",
            "PerMode": "Totals",
            "Period": 0,
            "PlayerExperience": "",
            "PlayerPosition": "",
            "PlusMinus": "N",
            "Rank": "N",
            "Season": season,
            "SeasonSegment": "",
            "SeasonType": "Regular Season",
            "ShotClockRange": "",
            "StarterBench": "",
            "TeamID": "",
            "VsConference": "",
            "VsDivision": "",
            "Weight": "",
        },
        retries=8,
        timeout=75,
    )
    return _normalize_shot_location_rows(payload, ["PLAYER_ID", "PLAYER_NAME", "TEAM_ID", "TEAM_ABBREVIATION", "AGE", "PLAYER_FIRST_NAME"] )


def fetch_team_defense_shot_location_rows(season=None, season_segment="", *, team_id="", last_games=0,
                                       date_from="", date_to="", per_mode="PerGame", retries=8, timeout=75):
    season = season or get_current_season()
    payload = fetch_stats_payload(
        "leaguedashteamshotlocations",
        {
            "Conference": "",
            "DateFrom": date_from,
            "DateTo": date_to,
            "DistanceRange": "By Zone",
            "Division": "",
            "GameScope": "",
            "GameSegment": "",
            "LastNGames": last_games,
            "LeagueID": "00",
            "Location": "",
            "MeasureType": "Opponent",
            "Month": 0,
            "OpponentTeamID": 0,
            "Outcome": "",
            "PORound": 0,
            "PaceAdjust": "N",
            "PerMode": per_mode,
            "Period": 0,
            "PlayerExperience": "",
            "PlayerPosition": "",
            "PlusMinus": "N",
            "Rank": "N",
            "Season": season,
            "SeasonSegment": season_segment,
            "SeasonType": "Regular Season",
            "ShotClockRange": "",
            "StarterBench": "",
            "TeamID": team_id,
            "VsConference": "",
            "VsDivision": "",
        },
        retries=retries,
        timeout=timeout,
    )
    return _normalize_shot_location_rows(payload, ["TEAM_ID", "TEAM_NAME"])


def save_shot_snapshot(season=None, season_segment="", *, team_gp=None):
    season = season or get_current_season()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "season": season,
        "season_segment": season_segment,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "offense": fetch_player_shot_location_rows(season),
        "defense": fetch_team_defense_shot_location_rows(season, season_segment),
    }
    if not payload["offense"] or len(payload["defense"]) != 30:
        raise RuntimeError(
            f"Incomplete playerstyles shot data: offense={len(payload['offense'])}, "
            f"defense={len(payload['defense'])}"
        )
    if team_gp and not season_segment:
        for team in payload["defense"]:
            team["GP"] = team_gp.get(str(team["TEAM_ID"]))
    temporary = SHOT_SNAPSHOT_PATH.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=True), encoding="utf-8")
    temporary.replace(SHOT_SNAPSHOT_PATH)
    print(f"Saved shot snapshot to {SHOT_SNAPSHOT_PATH}")
    return SHOT_SNAPSHOT_PATH


def save_playerstyles_snapshots(season=None, *, team_gp=None):
    season = season or get_current_season()
    save_synergy_snapshot(season=season)
    save_shot_snapshot(season=season, team_gp=team_gp)
    status = {
        "available": True,
        "completed_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "season": season,
    }
    temporary = PLAYERSTYLES_STATUS_PATH.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(status, ensure_ascii=True), encoding='utf-8')
    temporary.replace(PLAYERSTYLES_STATUS_PATH)
    print(f"Playerstyles snapshots complete: {status['completed_at_utc']}")
    return status


def load_all_data():
    global _off_cache, _def_cache

    if _off_cache is None:
        print("Scraping offensive data...")
        _off_cache = {
            play_type: get_offensive_stats(play_type)
            for play_type in offensive_play_types
        }

    if _def_cache is None:
        print("Scraping defensive data...")
        _def_cache = {
            play_type: get_defensive_stats(play_type)
            for play_type in defensive_play_types
        }


def normalize_text(text):
    """Remove accents and convert to lowercase for matching"""
    text = str(text).lower()
    text = ''.join(c for c in unicodedata.normalize('NFD', text)
                   if unicodedata.category(c) != 'Mn')
    return text


def get_offensive_stats(play_type, player_name=None):
    play_type_code = offensive_play_types[play_type]

    try:
        print(f"Loading {play_type} stats for season {get_current_season()}...")
        df = fetch_synergy_data(play_type_code, player_or_team="P", type_grouping="offensive")

        if df.empty:
            print(f"No offensive rows returned for {play_type}.")
            return None

        desired_cols = {
            "TEAM_ABBREVIATION": "TEAM",
            "PLAYER_NAME": "PLAYER",
            "PLAY_TYPE": "PLAY_TYPE",
            "POSS_PCT": "POSS_PCT",
            "FREQ": "FREQ",
            "PTS": "PTS",
        }
        available_cols = [col for col in desired_cols if col in df.columns]
        if not available_cols:
            print(f"None of the expected columns found for {play_type}!")
            return None

        df = df[available_cols].rename(columns=desired_cols)
        for numeric_col in ["POSS_PCT", "FREQ", "PTS"]:
            if numeric_col in df.columns:
                df[numeric_col] = pd.to_numeric(df[numeric_col], errors="coerce")

        sort_col = "POSS_PCT" if "POSS_PCT" in df.columns else ("FREQ" if "FREQ" in df.columns else "PTS")
        df = df.sort_values(by=sort_col, ascending=False, na_position="last").reset_index(drop=True)
        df["Play_Type"] = play_type
        print(f"Scraped {len(df)} offensive rows from {play_type}")

        if player_name:
            if "PLAYER" not in df.columns:
                print(f"PLAYER column not found for {play_type}, cannot filter by name!")
                return None
            player_df = df[df["PLAYER"].str.contains(player_name, case=False, na=False)]
            return None if player_df.empty else player_df

        return df

    except Exception as e:
        print(f"Error scraping {play_type}: {e}")
        return None


def get_defensive_stats(play_type):
    play_type_code = defensive_play_types[play_type]

    try:
        print(f"Loading {play_type} defensive stats for season {get_current_season()}...")
        df = fetch_synergy_data(play_type_code, player_or_team="T", type_grouping="defensive")

        if df.empty:
            print(f"No defensive rows returned for {play_type}.")
            return None

        desired_cols = {
            "TEAM_ABBREVIATION": "TEAM",
            "PLAY_TYPE": "PLAY_TYPE",
            "PPP": "PPP",
            "POSS_PCT": "POSS_PCT",
            "FREQ": "FREQ",
            "PTS": "PTS",
        }
        available_cols = [col for col in desired_cols if col in df.columns]
        if "TEAM_ABBREVIATION" not in df.columns or len(available_cols) < 2:
            print(f"Missing expected columns for {play_type} defense!")
            return None

        df = df[available_cols].rename(columns=desired_cols)
        for numeric_col in ["PPP", "POSS_PCT", "FREQ", "PTS"]:
            if numeric_col in df.columns:
                df[numeric_col] = pd.to_numeric(df[numeric_col], errors="coerce")

        sort_col = "PTS" if "PTS" in df.columns else "PPP"
        df = df.sort_values(by=sort_col, ascending=False, na_position="last").reset_index(drop=True)
        df["RANK"] = df.index + 1
        df["Play_Type"] = play_type
        print(f"Scraped {len(df)} teams from {play_type} defense")
        return df

    except Exception as e:
        print(f"Error scraping {play_type} defense: {e}")
        return None


def get_player_data(player_name):
    load_all_data()

    results = []
    for play_type, df in _off_cache.items():
        if df is None:
            continue

        if "PLAYER" in df.columns:
            matched = df[df["PLAYER"].str.contains(player_name, case=False, na=False)]
            if not matched.empty:
                pts = float(matched.iloc[0]["PTS"])
                results.append((play_type, pts))

    return results


def get_team_defense_data(team_name):
    load_all_data()

    results = []
    for play_type, df in _def_cache.items():
        if df is None:
            continue

        matched = df[df["TEAM"].str.contains(team_name, case=False, na=False)]
        if not matched.empty:
            row = matched.iloc[0]
            results.append((play_type, float(row["PPP"]), int(row["RANK"])))

    return results


def main():
    if "--zone-ranker" in sys.argv:
        season = None
        index = sys.argv.index("--season") if "--season" in sys.argv else -1
        if index != -1 and index + 1 < len(sys.argv):
            season = sys.argv[index + 1]
        save_zone_snapshot(season=season)
        return

    load_all_data()

    if not _off_cache:
        print("No offensive data was successfully scraped.")
        return

    save_playerstyles_snapshots()
    all_offensive_stats = _off_cache
    all_defensive_stats = _def_cache or {}

    while True:
        player = input("\nEnter a player name to search (or press Enter to exit): ").strip()
        if not player:
            print("Exiting program.")
            break

        player_data = []
        player_team = None
        search_parts = player.lower().split()

        for play_type, df in all_offensive_stats.items():
            if 'PLAYER' in df.columns and 'PTS' in df.columns and 'TEAM' in df.columns:
                def matches_player(name):
                    name_lower = str(name).lower()
                    return all(part in name_lower for part in search_parts)

                player_stats = df[df['PLAYER'].apply(matches_player)]
                if not player_stats.empty:
                    for _, row in player_stats.iterrows():
                        player_data.append({
                            "Play_Type": play_type,
                            "TEAM": row['TEAM'],
                            "PTS": row['PTS']
                        })
                        if player_team is None:
                            player_team = row['TEAM']

        if not player_data:
            print(f"No data found for {player} across any play type.")
            continue

        team_groups = {}
        for entry in player_data:
            team = entry['TEAM']
            if team not in team_groups:
                team_groups[team] = []
            team_groups[team].append(entry)

        print(f"\n{'=' * 60}")
        print(f"Play type points for {player} (grouped by team, sorted by points):")
        print(f"{'=' * 60}")
        for team in team_groups:
            print(f"\nTeam: {team}")
            sorted_team_data = sorted(team_groups[team], key=lambda x: x["PTS"], reverse=True)
            for entry in sorted_team_data:
                print(f"  {entry['Play_Type']}: {entry['PTS']} PTS")

        team_search = input("\nEnter a team name to see their defensive rankings (or press Enter to skip): ").strip()
        if not team_search:
            continue

        player_play_types = set(entry['Play_Type'] for entry in player_data)

        print(f"\n{'=' * 60}")
        print(f"Defensive PPP Rankings for teams matching '{team_search}':")
        print(f"(Showing only play types where {player} has offensive stats)")
        print(f"{'=' * 60}")

        found_team = False
        team_defense_data = []

        for play_type, df in all_defensive_stats.items():
            if play_type not in player_play_types:
                continue

            team_stats = df[df['TEAM'].str.contains(team_search, case=False, na=False)]
            if not team_stats.empty:
                found_team = True
                for _, row in team_stats.iterrows():
                    team_defense_data.append({
                        "Play_Type": play_type,
                        "TEAM": row['TEAM'],
                        "RANK": row['RANK'],
                        "PPP": row['PPP']
                    })

        if not found_team:
            print(f"No team found matching '{team_search}'")
        else:
            defense_by_team = {}
            for entry in team_defense_data:
                team = entry['TEAM']
                if team not in defense_by_team:
                    defense_by_team[team] = []
                defense_by_team[team].append(entry)

            for team_name, rankings in defense_by_team.items():
                print(f"\n{team_name} Defensive Rankings (lower rank = worse defense):")

                defense_map = {entry['Play_Type']: entry for entry in rankings}

                for entry in sorted_team_data:
                    play_type = entry['Play_Type']
                    if play_type in defense_map:
                        defense_entry = defense_map[play_type]
                        print(f"  {play_type}: Rank #{defense_entry['RANK']} ({defense_entry['PPP']:.2f} PPP)")


if __name__ == "__main__":
    main()

