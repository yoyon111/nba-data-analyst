from __future__ import annotations

import asyncio
import copy
import difflib
from concurrent.futures import ThreadPoolExecutor, as_completed
import gzip
import html
import json
import logging
import os
import random
import re
import secrets
import socket
import threading
import time
import traceback
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Tuple

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from readability import Document
from pydantic import BaseModel, Field, field_validator, model_validator
import trafilatura
import justext

from claude_balance import get_claude_balance, record_claude_usage, set_claude_balance
from service_balances import get_service_balances, record_api_response, set_service_balance
from synergy_windows import SNAPSHOT_DIR as SYNERGY_DAILY_SNAPSHOT_DIR
from synergy_windows import PLAY_TYPES as SYNERGY_PLAY_TYPES
from synergy_windows import WindowUnavailable, last_n_defense_comparison_rows

try:
    from playerstyles import SYNERGY_SNAPSHOT_PATH as PLAYERSTYLES_SYNERGY_SNAPSHOT_PATH
    from playerstyles import SHOT_SNAPSHOT_PATH as PLAYERSTYLES_SHOT_SNAPSHOT_PATH
except Exception:
    PLAYERSTYLES_SYNERGY_SNAPSHOT_PATH = Path(__file__).resolve().parent / "cache" / "playerstyles_synergy_snapshot.json"
    PLAYERSTYLES_SHOT_SNAPSHOT_PATH = Path(__file__).resolve().parent / "cache" / "playerstyles_shot_snapshot.json"

try:
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
    from playwright.sync_api import sync_playwright
except Exception:
    PlaywrightTimeoutError = Exception
    sync_playwright = None

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("nba_chat_app")
logger.setLevel(logging.INFO)

BASE_DIR = Path(__file__).resolve().parent
CHAT_UI_DIR = BASE_DIR / "chat_ui"
RUNS_DIR = BASE_DIR / "runs"
MATCHUP_ARCHIVE_DIR = RUNS_DIR / "matchup_tables"
RUNS_INDEX_PATH = RUNS_DIR / "index.html"
RUNS_JSON_PATH = RUNS_DIR / "runs.json"
SAVED_RUNS_LOCK = threading.RLock()
OVER_BLACKLIST_PATH = RUNS_DIR / "over_blacklist.json"
OVER_BLACKLIST_LOCK = threading.RLock()
DEFENSE_RESEARCH_CACHE_PATH = RUNS_DIR / "defense_research_cache.json"
SEARCH_RUNS_DIR = RUNS_DIR / "search_only"
OFFENSE_PRACTICE_RUNS_DIR = RUNS_DIR / "offense_practice"
APP_ICON_PATH = BASE_DIR / "AppIcon.ico"
CURRENT_SEASON = "2026-27"
OFFENSE_PRACTICE_CONTEXT_SEASON = "2026-27"
DEFAULT_OPENAI_MODEL = "gpt-6-astra"
DEFAULT_ANTHROPIC_MODEL = "claude-opus-5-5"
ANALYSIS_MODELS = frozenset({"gpt-6-astra", "claude-fable-5-1", "claude-opus-5-5"})
NBA_STATS_CACHE_TTL_S = int(os.getenv("NBA_STATS_CACHE_TTL_S", "900"))
NBA_STATS_HTTP_TIMEOUT_S = int(os.getenv("NBA_STATS_HTTP_TIMEOUT_S", "30"))
OPTIONAL_NBA_STATS_HTTP_TIMEOUT_S = int(os.getenv("OPTIONAL_NBA_STATS_HTTP_TIMEOUT_S", "12"))
MODEL_API_TIMEOUT_S = int(os.getenv("MODEL_API_TIMEOUT_S", "300"))
ARTICLE_FETCH_MAX_RETRIES = 1
LUNA_MAX_RETRIES = 1
ARTICLE_PARSER_LOCK = threading.Lock()
ARTICLE_FETCH_TIMEOUT_S = 20
ARTICLE_FETCH_RETRY_DEADLINE_S = 30
PLAYWRIGHT_FALLBACK_SLOTS = threading.BoundedSemaphore(10)
PLAYWRIGHT_FALLBACK_QUEUE_WAIT_S = 120
LUNA_CALL_TIMEOUT_S = 30
LUNA_RETRY_DEADLINE_S = 40
HELPER_MODEL = os.getenv("HELPER_MODEL", "gpt-6-luna")
HELPER_REASONING_EFFORT = os.getenv("HELPER_REASONING_EFFORT", "medium")
FINAL_RESEARCH_MODEL = os.getenv("FINAL_RESEARCH_MODEL", "claude-opus-5-5")
FINAL_RESEARCH_REASONING_EFFORT = os.getenv("FINAL_RESEARCH_REASONING_EFFORT", "medium")
DEFENSE_SOURCE_CUTOFF = date(2026, 10, 21)
DEFENSE_RESEARCH_FORMAT = "final-15-combined-scout-report-v73-start-date-only"
ARTICLE_DEDUPE_EMBEDDING_MODEL = "text-embedding-3-small"
DEFENSE_STRUCTURED_SEASON_SEGMENT = ""
OFFENSE_STRUCTURED_SEASON_SEGMENT = ""


def _defense_research_date() -> date:
    return date.today()
MAX_EXTRACTED_ARTICLE_CHARS = 25_000
FINAL_DEFENSE_ARTICLE_COUNT = 15
SEARCH_ONLY_SCORECARDS_ONLY = False
SEARCH_ONLY_REPORT_PAUSED = False
BROWSER_EXTRACTOR_DIR = BASE_DIR / "browser_extractor"
BROWSER_EXTRACTOR_TOKEN_PATH = BROWSER_EXTRACTOR_DIR / ".token"
BROWSER_EXTRACTOR_QUEUE_WAIT_S = 120
BROWSER_EXTRACTOR_ACTIVE_WAIT_S = 45
BROWSER_EXTRACTOR_QUEUE_LIMIT = 30
BROWSER_EXTRACTOR_LOCK = threading.Lock()
BROWSER_EXTRACTOR_JOBS: Dict[str, Dict[str, Any]] = {}
BROWSER_EXTRACTOR_LAST_SEEN = 0.0
EXA_SCHEME_RESULT_COUNTS = (20, 10, 10, 10)
EXA_CONTEXT_RESULT_COUNTS = (15, 20, 10, 10)
EXA_EXCLUDED_DOMAINS = [
    "nbaplaybook.com",
    "facebook.com",
    "www.facebook.com",
    "m.facebook.com",
    "x.com",
    "www.x.com",
    "twitter.com",
    "www.twitter.com",
    "instagram.com",
    "www.instagram.com",
    "tiktok.com",
    "www.tiktok.com",
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
    "reddit.com",
    "www.reddit.com",
    "old.reddit.com",
]
BRAVE_EXCLUDED_DOMAINS = (
    "nbaplaybook.com",
    "youtube.com",
    "youtu.be",
    "reddit.com",
    "instagram.com",
    "twitter.com",
    "x.com",
)
BRAVE_EXCLUSION_GOGGLE = "\n".join(
    f"$discard,site={domain}" for domain in BRAVE_EXCLUDED_DOMAINS
)


def _load_browser_extractor_token() -> str:
    BROWSER_EXTRACTOR_DIR.mkdir(exist_ok=True)
    if BROWSER_EXTRACTOR_TOKEN_PATH.exists():
        token = BROWSER_EXTRACTOR_TOKEN_PATH.read_text(encoding="utf-8").strip()
    else:
        token = secrets.token_urlsafe(32)
        BROWSER_EXTRACTOR_TOKEN_PATH.write_text(token, encoding="utf-8")
    config_path = BROWSER_EXTRACTOR_DIR / "config.js"
    config = f"self.BROWSER_EXTRACTOR_TOKEN = {json.dumps(token)};\n"
    if not config_path.exists() or config_path.read_text(encoding="utf-8") != config:
        config_path.write_text(config, encoding="utf-8")
    return token


BROWSER_EXTRACTOR_TOKEN = _load_browser_extractor_token()


def _request_browser_extraction(
    url: str, cancel_check: Optional[Callable[[], bool]] = None,
    progress_log: Optional[Callable[[str], None]] = None,
) -> Tuple[str, str, str, str, str]:
    """Ask the user's browser for visible article text when server extraction fails."""
    with BROWSER_EXTRACTOR_LOCK:
        if time.monotonic() - BROWSER_EXTRACTOR_LAST_SEEN > 45:
            return "", "", "Chrome extraction extension is not connected", "", ""
        if len(BROWSER_EXTRACTOR_JOBS) >= BROWSER_EXTRACTOR_QUEUE_LIMIT:
            return "", "", "Chrome extraction queue is full", "", ""
        job_id = uuid.uuid4().hex
        job: Dict[str, Any] = {
            "id": job_id, "url": url, "created": time.monotonic(),
            "claimed": 0.0, "event": threading.Event(), "result": None,
        }
        BROWSER_EXTRACTOR_JOBS[job_id] = job
    if progress_log:
        progress_log(f"Chrome fallback queued | url={url}")
    completed = False
    claimed_logged = False
    timeout_detail = ""
    while True:
        if cancel_check and cancel_check():
            break
        if job["event"].is_set():
            completed = True
            break
        now = time.monotonic()
        with BROWSER_EXTRACTOR_LOCK:
            claimed_at = float(job["claimed"])
        if claimed_at:
            if not claimed_logged and progress_log:
                progress_log(f"Chrome fallback started after {claimed_at - job['created']:.1f}s in queue | url={url}")
            claimed_logged = True
            if now - claimed_at >= BROWSER_EXTRACTOR_ACTIVE_WAIT_S:
                timeout_detail = f"Chrome extraction timed out after {now - claimed_at:.1f}s of tab work"
                break
        elif now - job["created"] >= BROWSER_EXTRACTOR_QUEUE_WAIT_S:
            timeout_detail = f"Chrome extraction queue wait timed out after {now - job['created']:.1f}s"
            break
        job["event"].wait(0.5)
    with BROWSER_EXTRACTOR_LOCK:
        BROWSER_EXTRACTOR_JOBS.pop(job_id, None)
        result = job.get("result") if completed else None
    if not isinstance(result, dict):
        if progress_log and timeout_detail:
            progress_log(f"{timeout_detail} | url={url}")
        return "", "", timeout_detail or "Chrome extraction cancelled", "", ""
    if progress_log:
        progress_log(f"Chrome fallback finished in {time.monotonic() - job['created']:.1f}s | url={url}")
    return (
        str(result.get("text") or ""),
        str(result.get("published_date") or ""),
        str(result.get("error") or ""),
        str(result.get("page_title") or ""),
        str(result.get("page_url") or ""),
    )


def _browser_extraction_mismatch(
    expected_title: str, expected_url: str, page_title: str, page_url: str,
) -> str:
    if page_url and _source_url_key(page_url) != _source_url_key(expected_url):
        return f"Chrome opened a different URL: {page_url}"
    if not page_title:
        return ""
    def words(value: str) -> set[str]:
        normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
        return {
            word for word in re.findall(r"[a-z0-9]+", normalized.lower())
            if len(word) >= 4 and word not in {"with", "from", "that", "this", "their", "suns", "phoenix", "news", "nba"}
        }
    expected_words = words(expected_title)
    page_words = words(page_title)
    if len(expected_words) >= 3 and len(page_words) >= 3 and len(expected_words & page_words) < 2:
        return f"Chrome displayed a different article: {page_title}"
    return ""

TEAM_NAME_ALIASES = {
    "hawks": "atlanta hawks",
    "celtics": "boston celtics",
    "nets": "brooklyn nets",
    "hornets": "charlotte hornets",
    "bulls": "chicago bulls",
    "cavs": "cleveland cavaliers",
    "cavaliers": "cleveland cavaliers",
    "mavs": "dallas mavericks",
    "mavericks": "dallas mavericks",
    "nuggets": "denver nuggets",
    "pistons": "detroit pistons",
    "warriors": "golden state warriors",
    "rockets": "houston rockets",
    "pacers": "indiana pacers",
    "clippers": "la clippers",
    "los angeles clippers": "la clippers",
    "lakers": "los angeles lakers",
    "grizzlies": "memphis grizzlies",
    "heat": "miami heat",
    "bucks": "milwaukee bucks",
    "wolves": "minnesota timberwolves",
    "timberwolves": "minnesota timberwolves",
    "pelicans": "new orleans pelicans",
    "knicks": "new york knicks",
    "thunder": "oklahoma city thunder",
    "okc": "oklahoma city thunder",
    "magic": "orlando magic",
    "sixers": "philadelphia 76ers",
    "76ers": "philadelphia 76ers",
    "suns": "phoenix suns",
    "blazers": "portland trail blazers",
    "trailblazers": "portland trail blazers",
    "trail blazers": "portland trail blazers",
    "kings": "sacramento kings",
    "spurs": "san antonio spurs",
    "raptors": "toronto raptors",
    "jazz": "utah jazz",
    "wizards": "washington wizards",
}

TEAM_ABBREVIATION_ALIASES = {
    "ATL": "atlanta hawks",
    "BOS": "boston celtics",
    "BKN": "brooklyn nets",
    "CHA": "charlotte hornets",
    "CHI": "chicago bulls",
    "CLE": "cleveland cavaliers",
    "DAL": "dallas mavericks",
    "DEN": "denver nuggets",
    "DET": "detroit pistons",
    "GSW": "golden state warriors",
    "HOU": "houston rockets",
    "IND": "indiana pacers",
    "LAC": "la clippers",
    "LAL": "los angeles lakers",
    "MEM": "memphis grizzlies",
    "MIA": "miami heat",
    "MIL": "milwaukee bucks",
    "MIN": "minnesota timberwolves",
    "NOP": "new orleans pelicans",
    "NYK": "new york knicks",
    "OKC": "oklahoma city thunder",
    "ORL": "orlando magic",
    "PHI": "philadelphia 76ers",
    "PHX": "phoenix suns",
    "POR": "portland trail blazers",
    "SAC": "sacramento kings",
    "SAS": "san antonio spurs",
    "TOR": "toronto raptors",
    "UTA": "utah jazz",
    "WAS": "washington wizards",
}


TEAM_SEARCH_NAMES = {
    "atlanta hawks": "hawks",
    "boston celtics": "celtics",
    "brooklyn nets": "nets",
    "charlotte hornets": "hornets",
    "chicago bulls": "bulls",
    "cleveland cavaliers": "cavaliers",
    "dallas mavericks": "mavericks",
    "denver nuggets": "nuggets",
    "detroit pistons": "pistons",
    "golden state warriors": "warriors",
    "houston rockets": "rockets",
    "indiana pacers": "pacers",
    "la clippers": "clippers",
    "los angeles lakers": "lakers",
    "memphis grizzlies": "grizzlies",
    "miami heat": "heat",
    "milwaukee bucks": "bucks",
    "minnesota timberwolves": "timberwolves",
    "new orleans pelicans": "pelicans",
    "new york knicks": "knicks",
    "oklahoma city thunder": "thunder",
    "orlando magic": "magic",
    "philadelphia 76ers": "sixers",
    "phoenix suns": "suns",
    "portland trail blazers": "blazers",
    "sacramento kings": "kings",
    "san antonio spurs": "spurs",
    "toronto raptors": "raptors",
    "utah jazz": "jazz",
    "washington wizards": "wizards",
}

NBA_HEADERS = {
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
    "Referer": "https://www.nba.com/",
    "Origin": "https://www.nba.com",
    "x-nba-stats-origin": "stats",
    "x-nba-stats-token": "true",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-site",
}

PODCAST_DIRECTORY_DOMAINS = {
    "podcasts.apple.com",
    "open.spotify.com",
    "podcastaddict.com",
    "podchaser.com",
}

JUNK_DOMAINS = {
    "reddit.com",
    "www.reddit.com",
    "youtube.com",
    "www.youtube.com",
    "youtu.be",
    "facebook.com",
    "www.facebook.com",
    "m.facebook.com",
    "instagram.com",
    "www.instagram.com",
    "tiktok.com",
    "www.tiktok.com",
    "wikipedia.org",
    "www.wikipedia.org",
    "2kratings.com",
    "www.2kratings.com",
    "nba2klab.com",
    "www.nba2klab.com",
    "statmuse.com",
    "www.statmuse.com",
    "nbaplaybook.com",
    "www.nbaplaybook.com",
}

LOW_VALUE_PATTERNS = [
    "gamelog",
    "game logs",
    "stats per game",
    "advancedstats",
    "advanced stats",
    "player profile",
    "player bio",
    "fantasy outlook",
    "/stats/player/",
    "/player/",
    "watch/video",
    "x-factor",
    "game notes",
    "/film-room",
    "film room archive",
    "category archive",
    "/category/",
    "/tag/",
    "/nba/team/_/name/",
    "scores, stats and highlights",
    ".pdf",
    "sitemap",
]

NON_NBA_SPORT_MARKERS = [
    "nfl",
    "nhl",
    "mlb",
    "super bowl",
    "seahawks",
    "blackhawks",
    "patriots",
    "flyers",
    "devils",
    "surface-to-air",
    "mim-23 hawk",
]

DEFENSE_SCHEME_MARKERS = [
    "defense",
    "defensive",
    "scheme",
    "coverage",
    "base coverage",
    "drop",
    "switch",
    "hedge",
    "ice",
    "at the level",
    "nail",
    "help",
    "low man",
    "tag",
    "x-out",
    "rear contest",
    "rim protection",
    "point of attack",
    "transition defense",
    "film",
    "film room",
    "breakdown",
    "coach quotes",
    "press conference",
]

def _http_json(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    payload: Optional[Dict[str, Any]] = None,
    timeout: int = 45,
) -> Dict[str, Any]:
    body = None
    request_headers = {"Accept": "application/json"}
    if headers:
        request_headers.update(headers)
    if payload is not None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        request_headers["Content-Type"] = "application/json"

    request = urllib.request.Request(url, data=body, method=method, headers=request_headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw_bytes = response.read()
        encoding = str(response.headers.get("Content-Encoding", "")).lower()
        if encoding == "gzip":
            raw_bytes = gzip.decompress(raw_bytes)
        elif encoding == "deflate":
            raw_bytes = zlib.decompress(raw_bytes)
        elif raw_bytes[:2] == b"\x1f\x8b":
            raw_bytes = gzip.decompress(raw_bytes)
        result = json.loads(raw_bytes.decode("utf-8"))
        if isinstance(result, dict):
            try:
                record_api_response(url, payload, result)
            except Exception:
                logger.exception("Could not save API provider usage")
        return result


def _format_season(season: str) -> str:
    return season if re.fullmatch(r"\d{4}-\d{2}", season or "") else CURRENT_SEASON


def _normalize_name(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", (value or ""))
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "", ascii_only.lower())


def _strip_name_suffix_tokens(value: str) -> str:
    tokens = re.findall(r"[a-z0-9]+", (value or "").lower())
    suffixes = {"jr", "sr", "ii", "iii", "iv", "v"}
    while tokens and tokens[-1] in suffixes:
        tokens.pop()
    return "".join(tokens)


def _names_match_loose(left: str, right: str) -> bool:
    left_norm = _normalize_name(left)
    right_norm = _normalize_name(right)
    if left_norm == right_norm:
        return True
    left_stripped = _strip_name_suffix_tokens(left)
    right_stripped = _strip_name_suffix_tokens(right)
    return bool(left_stripped and right_stripped and left_stripped == right_stripped)


def _canonical_team_name(value: str) -> str:
    cleaned = " ".join((value or "").lower().split())
    return TEAM_NAME_ALIASES.get(cleaned, cleaned)


def _team_search_name(value: str) -> str:
    canonical = _canonical_team_name(value)
    return canonical or value.strip()


def _canonical_team_identity(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    abbreviation_match = TEAM_ABBREVIATION_ALIASES.get(raw.upper())
    if abbreviation_match:
        return _normalize_name(abbreviation_match)
    return _normalize_name(_canonical_team_name(raw))


def _safe_snippet(value: Any, limit: int = 900) -> str:
    text = str(value or "").strip().replace("\r", " ").replace("\n", " ")
    return text[:limit]


def _safe_text_block(value: Any, limit: int = 5000) -> str:
    text = str(value or "").strip().replace("\r", " ").replace("\n", " ")
    return text[:limit]


ARTICLE_BOILERPLATE_PATTERNS = [
    r"NOTE TO USER:.*?(?=(?:[A-Z][a-z]+ ){2,}|$)",
    r"Getty Images License Agreement.*?(?=(?:[A-Z][a-z]+ ){2,}|$)",
    r"Unlike an obituary, Memoriam submissions.*",
    r"Please call \d{3}-\d{3}-\d{4}.*",
    r"HOURS:\s*Monday.*",
    r"Advertiser Content.*",
]


def _clean_article_text(text: str) -> str:
    cleaned = html.unescape(str(text or ""))
    for pattern in ARTICLE_BOILERPLATE_PATTERNS:
        cleaned = re.sub(pattern, " ", cleaned, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"\b(?:Photo by|AP Photo|Getty Images)\b.*?(?=(?:[A-Z][a-z]+ ){2,}|$)", " ", cleaned, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _looks_like_article_body(text: str) -> bool:
    cleaned = _clean_article_text(text)
    if len(cleaned) < 500:
        return False
    lowered = cleaned.lower()
    junk_markers = [
        "memoriam submissions",
        "please call",
        "hours: monday",
        "getty images license agreement",
    ]
    if sum(marker in lowered for marker in junk_markers) >= 2:
        return False
    sentence_count = len(re.findall(r"[.!?]\s+", cleaned))
    if sentence_count < 4:
        return False
    repeated_headers = len(re.findall(r"\bby [A-Z][a-z]+ [A-Z][a-z]+\b", cleaned))
    if repeated_headers >= 4 and len(cleaned) < 1500:
        return False
    return True


def _extract_json_ld_article(html_text: str) -> str:
    """Extracts article body from JSON-LD structured data using safe non-mutating flattening."""
    def _flatten_json(data: Any) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        if isinstance(data, list):
            for item in data:
                items.extend(_flatten_json(item))
        elif isinstance(data, dict):
            items.append(data)
            if "@graph" in data:
                items.extend(_flatten_json(data["@graph"]))
        return items

    try:
        matches = re.findall(
            r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
            html_text,
            re.DOTALL | re.IGNORECASE,
        )
        for match in matches:
            try:
                data = json.loads(match.strip())
                all_nodes = _flatten_json(data)
                for node in all_nodes:
                    if node.get("@type") in ("NewsArticle", "Article", "BlogPosting"):
                        body = node.get("articleBody")
                        if body and len(str(body)) > 300:
                            return html.unescape(str(body)).strip()
            except Exception:
                continue
    except Exception:
        pass
    return ""


def _extract_next_data_page_article(html_text: str, url: str) -> str:
    """Read the article owned by this URL, not a longer related story in Next.js data."""
    match = re.search(
        r'<script[^>]*id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
        html_text,
        re.DOTALL | re.IGNORECASE,
    )
    if not match:
        return ""
    try:
        page = json.loads(match.group(1).strip())["props"]["pageProps"]["pageObject"]
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return ""
    if not isinstance(page, dict) or page.get("type") != "article":
        return ""
    requested_slug = urllib.parse.urlsplit(url).path.rstrip("/").split("/")[-1].lower()
    page_slug = str(page.get("slug") or "").strip().lower()
    if not requested_slug or page_slug != requested_slug:
        return ""
    blocks = page.get("contentStructured")
    if not isinstance(blocks, list):
        return ""
    paragraphs: List[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        text = block.get("text")
        if not isinstance(text, str) or not text.strip():
            raw_html = block.get("html")
            text = re.sub(r"(?s)<[^>]+>", " ", raw_html) if isinstance(raw_html, str) else ""
        cleaned = _clean_article_text(text)
        if cleaned:
            paragraphs.append(cleaned)
    return "\n\n".join(paragraphs)


def _extract_next_data_article(html_text: str) -> str:
    """Extracts article-like text from Next.js hydration data when present."""
    match = re.search(
        r'<script[^>]*id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
        html_text,
        re.DOTALL | re.IGNORECASE,
    )
    if not match:
        return ""
    try:
        data = json.loads(match.group(1).strip())
    except Exception:
        return ""

    def _walk_json(value: Any, depth: int = 0) -> str:
        if depth > 12:
            return ""
        best = ""
        if isinstance(value, str):
            cleaned = _clean_article_text(re.sub(r"(?s)<[^>]+>", " ", value))
            if _looks_like_article_body(cleaned) and len(cleaned) > len(best):
                best = cleaned
        elif isinstance(value, list):
            for item in value:
                candidate = _walk_json(item, depth + 1)
                if len(candidate) > len(best):
                    best = candidate
        elif isinstance(value, dict):
            priority_keys = (
                "articleBody",
                "body",
                "bodyText",
                "content",
                "text",
                "description",
                "html",
                "story",
                "article",
            )
            for key in priority_keys:
                if key in value:
                    candidate = _walk_json(value.get(key), depth + 1)
                    if len(candidate) > len(best):
                        best = candidate
            for key, item in value.items():
                if key in priority_keys:
                    continue
                candidate = _walk_json(item, depth + 1)
                if len(candidate) > len(best):
                    best = candidate
        return best

    return _walk_json(data)


def _is_reversed_corruption(text: str) -> bool:
    """Detects text that appears to be reversed or severely garbled.

    Samples start, middle, and end of the text so corruption buried deep in a
    long article body is not missed.  Uses word-level recognition rather than
    digrams: real English prose contains a high proportion of common words;
    reversed text does not.
    """
    if not text or len(text) < 100:
        return False

    # Common short English words that are unambiguous — not valid reversed either
    _COMMON_WORDS = frozenset({
        "the", "a", "an", "and", "or", "but", "in", "on", "at", "to",
        "of", "for", "is", "was", "are", "were", "be", "been", "has",
        "have", "had", "he", "she", "it", "they", "we", "you", "his",
        "her", "its", "that", "this", "with", "from", "by", "as", "not",
        "if", "but", "all", "so", "do", "did", "will", "would", "can",
        "could", "more", "also", "than", "then", "when", "out", "up",
        "about", "into", "said", "game", "team", "player", "season",
        "points", "defense", "coach", "after", "their", "them", "what",
    })

    def _word_recognition_rate(sample: str) -> float:
        tokens = re.findall(r"[a-z]{2,}", sample.lower())
        if not tokens:
            return 1.0  # empty window = not corrupt, don't penalize short text
        hits = sum(1 for t in tokens if t in _COMMON_WORDS)
        return hits / len(tokens)

    n = len(text)
    window = min(400, n // 3)

    # Three non-overlapping samples: start, middle, end
    samples = [
        text[:window],
        text[n // 2 - window // 2 : n // 2 + window // 2],
        text[max(0, n - window):],
    ]

    rates = [_word_recognition_rate(s) for s in samples]
    # A healthy English article sample hits ~15%+ common words.
    # Reversed text typically scores <4%.  Flag if ANY sample window looks
    # corrupted — this catches corruption buried in the middle of long articles
    # (the Hawks AJC failure mode) rather than requiring a majority.
    bad_samples = sum(1 for r in rates if r < 0.04)
    return bad_samples >= 1


def _extract_meta_snippet(html_text: str) -> str:
    """Extracts og:description or meta description as a last-resort fallback snippet."""
    for pattern in (
        r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\'](.*?)["\']',
        r'<meta[^>]+content=["\'](.*?)["\'][^>]+property=["\']og:description["\']',
        r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']',
        r'<meta[^>]+content=["\'](.*?)["\'][^>]+name=["\']description["\']',
    ):
        match = re.search(pattern, html_text, re.IGNORECASE | re.DOTALL)
        if match:
            snippet = html.unescape(match.group(1)).strip()
            if len(snippet) > 40:
                return snippet
    return ""


def _extract_trafilatura_text(html_text: str, url: str) -> str:
    try:
        extracted = trafilatura.extract(
            html_text,
            url=url,
            include_comments=False,
            include_tables=False,
            include_images=False,
            favor_precision=True,
            output_format="txt",
        ) or ""
    except Exception:
        return ""
    return _clean_article_text(extracted)


def _extract_readability_text(html_text: str) -> str:
    try:
        readable_html = Document(html_text).summary()
        readable_text = re.sub(r"(?is)<script.*?>.*?</script>", " ", readable_html)
        readable_text = re.sub(r"(?is)<style.*?>.*?</style>", " ", readable_text)
        readable_text = re.sub(r"(?s)<[^>]+>", " ", readable_text)
        return _clean_article_text(readable_text)
    except Exception:
        return ""


def _extract_justext_text(html_text: str) -> str:
    try:
        paragraphs = justext.justext(html_text, justext.get_stoplist("English"))
    except Exception:
        return ""
    kept = [para.text for para in paragraphs if not para.is_boilerplate and str(para.text or "").strip()]
    return _clean_article_text("\n\n".join(kept))


def _paragraph_cleanup(text: str) -> str:
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", str(text or "")) if part.strip()]
    cleaned_parts: List[str] = []
    junk_patterns = [
        r"cookie|privacy|terms of use",
        r"subscribe|sign up|newsletter",
        r"advertisement|advertiser content|sponsored|partner content",
        r"photo:|credit:|image source:",
        r"related stories|recommended|read more|see more",
        r"getty images license agreement|note to user|memoriam|please call|hours:",
    ]
    for paragraph in paragraphs:
        lowered = paragraph.lower()
        if any(re.search(pattern, lowered) for pattern in junk_patterns):
            continue
        word_count = len(paragraph.split())
        if word_count < 4 and not re.search(r"[.!?]$", paragraph):
            continue
        cleaned_parts.append(paragraph)
    return _clean_article_text("\n\n".join(cleaned_parts))


def _score_extracted_candidate(text: str, url: str) -> float:
    cleaned = _paragraph_cleanup(text)
    if not _looks_like_article_body(cleaned):
        return float("-inf")
    paragraphs = [part for part in re.split(r"\n\s*\n", cleaned) if part.strip()]
    chars = len(cleaned)
    linkish = cleaned.count("http") + cleaned.count("www.")
    junk_hits = sum(
        marker in cleaned.lower()
        for marker in [
            "advertiser content",
            "see more",
            "related stories",
            "getty images license agreement",
            "memoriam",
            "please call",
            "hours:",
        ]
    )
    repeated_line_ratio = 0.0
    if paragraphs:
        unique_paragraphs = {part.strip().lower() for part in paragraphs}
        repeated_line_ratio = 1.0 - (len(unique_paragraphs) / max(1, len(paragraphs)))
    score = 0.0
    score += min(chars / 400.0, 12.0)
    score += min(len(paragraphs) * 0.7, 8.0)
    score -= linkish * 1.5
    score -= junk_hits * 3.0
    score -= repeated_line_ratio * 8.0
    if re.search(r"/20\d{2}/\d{1,2}/\d{1,2}/", str(url or "").lower()):
        score += 1.0
    return score


def _extract_article_candidates(html_text: str, url: str) -> List[Dict[str, Any]]:
    with ARTICLE_PARSER_LOCK:
        return _extract_article_candidates_unlocked(html_text, url)


def _extract_article_candidates_unlocked(html_text: str, url: str) -> List[Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = []
    candidate_builders = [
        ("page_article", lambda: _extract_next_data_page_article(html_text, url)),
        ("next_data", lambda: _extract_next_data_article(html_text)),
        ("json_ld", lambda: _extract_json_ld_article(html_text)),
        ("trafilatura", lambda: _extract_trafilatura_text(html_text, url)),
        ("readability", lambda: _extract_readability_text(html_text)),
    ]
    for label, builder in candidate_builders:
        extractor_started_at = time.time()
        print(f"[extractor] start url={url} extractor={label}", flush=True)
        raw_text = builder()
        cleaned_text = _paragraph_cleanup(raw_text)
        score = _score_extracted_candidate(cleaned_text, url)
        if label == "page_article" and score != float("-inf"):
            score += 100.0
        print(
            f"[extractor] complete url={url} extractor={label} in {time.time() - extractor_started_at:.1f}s "
            f"raw_chars={len(str(raw_text or ''))} cleaned_chars={len(cleaned_text)} score={score}",
            flush=True,
        )
        candidates.append(
            {
                "extractor": label,
                "raw_text": raw_text,
                "cleaned_text": cleaned_text,
                "score": score,
                "accepted": score != float("-inf"),
            }
        )
    return candidates


def _extract_article_text(html_text: str, url: str, *, allow_meta_fallback: bool = True) -> str:
    best_text = ""
    best_score = float("-inf")
    for candidate in _extract_article_candidates(html_text, url):
        candidate_text = str(candidate.get("cleaned_text") or "")
        # Pre-filter: skip candidates that appear reversed or severely corrupted
        if _is_reversed_corruption(candidate_text):
            continue
        score = float(candidate.get("score", float("-inf")))
        if score > best_score:
            best_score = score
            best_text = candidate_text
    if best_score == float("-inf"):
        if allow_meta_fallback:
            return _extract_meta_snippet(html_text)
        return ""
    return best_text


def _fetch_rendered_html(url: str, timeout: int = 20) -> str:
    if not sync_playwright or not url.startswith("http"):
        return ""
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(user_agent=NBA_HEADERS["User-Agent"])
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
                try:
                    page.wait_for_load_state("networkidle", timeout=4000)
                except PlaywrightTimeoutError:
                    pass
                html_text = page.content()
            finally:
                page.close()
                browser.close()
    except Exception:
        return ""
    return html_text


def _fetch_rendered_page_text(url: str, timeout: int = 20) -> str:
    return _fetch_rendered_page_text_unlimited(url, timeout=timeout)


def _fetch_rendered_page_text_unlimited(url: str, timeout: int = 20) -> str:
    if not sync_playwright or not url.startswith("http"):
        return ""
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(user_agent=NBA_HEADERS["User-Agent"])
            captured_payloads: List[bytes] = []
            slug = urllib.parse.urlsplit(url).path.rstrip("/").split("/")[-1].lower()

            def _handle_response(response: Any) -> None:
                try:
                    response_url = str(getattr(response, "url", "") or "")
                    lowered = response_url.lower()
                    headers = response.headers or {}
                    content_type = str(headers.get("content-type") or headers.get("Content-Type") or "")
                    likely_content_response = any(
                        signal in lowered
                        for signal in ("/_next/data/", "/api/article", "/api/content", "/graphql", "/cms/")
                    ) or ("json" in content_type.lower()) or (slug and slug in lowered)
                    if not likely_content_response:
                        return
                    body = response.body()
                    print(
                        f"[browser-net] method={getattr(getattr(response, 'request', None), 'method', 'unknown')} "
                        f"url={response_url} content_type={content_type} bytes={len(body) if body else 0} "
                        f"slug_match={slug in lowered if slug else False}",
                        flush=True,
                    )
                    if body:
                        captured_payloads.append(body)
                except Exception:
                    return

            page.on("response", _handle_response)
            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
                if response is not None and response.status == 429:
                    retry_after = response.headers.get("retry-after", "0")
                    raise ArticleRateLimitError(
                        f"too many download requests (HTTP 429) from {urllib.parse.urlsplit(url).netloc}",
                        retry_after_s=float(retry_after) if str(retry_after).replace(".", "", 1).isdigit() else 0.0,
                    )
                if response is not None and response.status >= 500:
                    raise ArticleTransientError(f"article website returned HTTP {response.status}")
                try:
                    page.wait_for_load_state("networkidle", timeout=4000)
                except PlaywrightTimeoutError:
                    pass
                html_text = page.content()
                if html_text:
                    extracted = _extract_article_text(html_text, url, allow_meta_fallback=False)
                    if extracted:
                        return extracted
                for selector in ("article", "main", "body"):
                    try:
                        rendered_text = page.locator(selector).first.inner_text(timeout=3000)
                    except Exception:
                        continue
                    cleaned_text = _clean_article_text(rendered_text)
                    if len(cleaned_text) >= 300 and re.search(r"[.!?]\s", cleaned_text):
                        return cleaned_text
                for payload in captured_payloads:
                    try:
                        data = json.loads(payload.decode("utf-8", errors="ignore"))
                    except Exception:
                        continue
                    network_text = _extract_next_data_article(json.dumps(data))
                    if network_text and _looks_like_article_body(network_text):
                        return network_text
            finally:
                page.close()
                browser.close()
    except (ArticleRateLimitError, ArticleTransientError):
        raise
    except PlaywrightTimeoutError as exc:
        raise ArticleTransientError(f"browser article download timed out: {exc}") from exc
    except Exception:
        return ""
    return ""


def _split_lines(value: str) -> List[str]:
    return [line.strip() for line in (value or "").splitlines() if line.strip()]


def _offensive_player_name_and_note(value: str) -> Tuple[str, str]:
    player = str(value or "").strip()
    match = re.fullmatch(r"(.+?)\s*\((.+)\)\s*", player)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    return player, ""


DEFAULT_OVER_BLACKLIST = ["Josh Hart", "Donovan Mitchell", "Myles Turner"]


def _over_blacklist_key(name: str) -> str:
    key = _normalize_name(name)
    return "mylesturner" if key == "myylesturner" else key


def _load_over_blacklist() -> List[str]:
    with OVER_BLACKLIST_LOCK:
        if not OVER_BLACKLIST_PATH.exists():
            return list(DEFAULT_OVER_BLACKLIST)
        payload = json.loads(OVER_BLACKLIST_PATH.read_text(encoding="utf-8"))
        if not isinstance(payload, list) or not all(isinstance(name, str) for name in payload):
            raise ValueError("Invalid over blacklist file")
        return payload


def _save_over_blacklist(players: List[str]) -> None:
    OVER_BLACKLIST_PATH.parent.mkdir(exist_ok=True)
    temporary_path = OVER_BLACKLIST_PATH.with_name(f"{OVER_BLACKLIST_PATH.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary_path.write_text(json.dumps(players, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary_path.replace(OVER_BLACKLIST_PATH)
    finally:
        temporary_path.unlink(missing_ok=True)


def _banned_over_players(players: List[str]) -> List[str]:
    blacklist = {_over_blacklist_key(name): name for name in _load_over_blacklist()}
    matches = []
    for player in players:
        name, _ = _offensive_player_name_and_note(player)
        banned_name = blacklist.get(_over_blacklist_key(name))
        if banned_name and banned_name not in matches:
            matches.append(banned_name)
    return matches


def _extract_text_content(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts: List[str] = []
        for item in value:
            if isinstance(item, dict) and item.get("type") == "text":
                text = str(item.get("text") or "").strip()
                if text:
                    parts.append(text)
        return "\n".join(parts).strip()
    return ""


def _describe_anthropic_content(value: Any) -> str:
    if not isinstance(value, list):
        return f"content_type={type(value).__name__}"
    parts: List[str] = []
    for idx, item in enumerate(value, start=1):
        if isinstance(item, dict):
            item_type = str(item.get("type") or "unknown")
            keys = ",".join(sorted(str(key) for key in item.keys()))
            parts.append(f"{idx}:{item_type}[{keys}]")
        else:
            parts.append(f"{idx}:{type(item).__name__}")
    return " | ".join(parts) if parts else "content=[]"


def _strip_json_fences(value: str) -> str:
    text = (value or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, count=1)
        text = re.sub(r"\s*```$", "", text, count=1)
    return text.strip()


def _anthropic_reasoning_settings(model: str, reasoning_effort: str) -> Dict[str, Any]:
    normalized_model = (model or "").strip().lower()
    normalized = (reasoning_effort or "").strip().lower()
    always_thinking = normalized_model in {"claude-fable-5-1", "claude-opus-5-5"}
    effort_map: Dict[str, str] = {
        "low": "low",
        "medium": "medium",
        "high": "high",
        "xhigh": "xhigh" if always_thinking else "high",
        "max": "max",
    }
    if normalized == "none":
        if always_thinking:
            normalized = "low"
        else:
            return {
                "thinking": {"type": "disabled"},
                "output_config": {"effort": "low"},
            }
    effort = effort_map.get(normalized, "medium")
    return {
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": effort},
    }


def _source_domain(result: Dict[str, Any]) -> str:
    url = str(result.get("url") or "").lower()
    if "://" not in url:
        return ""
    return url.split("://", 1)[1].split("/", 1)[0].lower()


def _combined_source_text(result: Dict[str, Any]) -> str:
    return " ".join(str(result.get(key, "")).lower() for key in ("title", "url", "snippet", "published_date"))


def _best_source_summary(result: Dict[str, Any], limit: int = 320) -> str:
    text = str(result.get("raw_text") or result.get("snippet") or "").strip()
    if not text:
        return ""
    cleaned = re.sub(r"\s+", " ", text).strip()
    return _safe_snippet(cleaned, limit=limit)


def _is_homepage_or_root(url: str) -> bool:
    if not url or "://" not in url:
        return True
    path = url.split("://", 1)[1].split("/", 1)
    return len(path) == 1 or not path[1].strip()


def _is_section_landing_page(url: str) -> bool:
    if not url or "://" not in url:
        return False
    path = "/" + url.split("://", 1)[1].split("/", 1)[1].strip("/") if "/" in url.split("://", 1)[1] else "/"
    lowered = path.lower()
    if re.search(r"/20\d{2}/\d{1,2}/\d{1,2}/", lowered):
        return False
    section_markers = [
        "/category/",
        "/tag/",
        "/archive/",
        "/archives/",
        "/film-room",
    ]
    if any(marker in lowered for marker in section_markers):
        return True
    tail = lowered.rsplit("/", 1)[-1]
    if tail in {"film-room", "categories", "category", "tags", "tag", "archive", "archives"}:
        return True
    if tail.endswith("-film-room"):
        return True
    return False


def _try_parse_date_string(value: str) -> Optional[date]:
    text = (value or "").strip()
    if not text:
        return None
    cleaned = re.sub(r"\s+", " ", text).strip()
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d", "%Y/%m/%d", "%Y/%m", "%Y-%m", "%B %Y", "%b %Y"):
        try:
            parsed = datetime.strptime(cleaned, fmt)
            day = parsed.day if "%d" in fmt else 1
            return date(parsed.year, parsed.month, day)
        except ValueError:
            continue
    return None


def _extract_html_publication_date(html_text: str) -> Optional[date]:
    """Read publication metadata from the article page, not surrounding links."""
    date_fields = {
        "article:published_time", "datepublished", "pubdate", "publishdate",
        "publication_date", "dc.date.issued", "parsely-pub-date",
    }
    for tag in re.findall(r"(?is)<meta\b[^>]*>", html_text):
        attributes = {
            key.lower(): html.unescape(value)
            for key, _, value in re.findall(r'([\w:-]+)\s*=\s*([\'\"])(.*?)\2', tag, re.DOTALL)
        }
        if not date_fields.intersection(
            str(attributes.get(key) or "").lower() for key in ("property", "name", "itemprop")
        ):
            continue
        value = str(attributes.get("content") or "")
        parsed = _try_parse_date_string(value[:10]) or _try_parse_date_string(value)
        if parsed:
            return parsed
    match = re.search(r'(?is)[\'\"]datePublished[\'\"]\s*:\s*[\'\"]([^\'\"]+)', html_text)
    if match:
        return _try_parse_date_string(html.unescape(match.group(1))[:10])
    return None


def _extract_url_date(url: str) -> Optional[date]:
    match = re.search(r"/(20\d{2})/(0?[1-9]|1[0-2])(?:/(0?[1-9]|[12]\d|3[01]))?/", str(url or ""))
    if not match:
        return None
    year = int(match.group(1))
    month = int(match.group(2))
    day = int(match.group(3) or 1)
    try:
        return date(year, month, day)
    except ValueError:
        return date(year, month, 1)


def _infer_source_date(result: Dict[str, Any], *, reference_date: Optional[date] = None) -> Optional[date]:
    ref = reference_date or date.today()
    url = str(result.get("url") or "")
    url_date = _extract_url_date(url)
    published = str(result.get("published_date") or "").strip()
    if published:
        parsed = _try_parse_date_string(published)
        if parsed:
            if url_date and abs((parsed - url_date).days) > 31:
                return url_date
            return parsed
        relative_match = re.search(r"(\d+)\s+(day|week|month|year)s?\s+ago", published.lower())
        if relative_match:
            amount = int(relative_match.group(1))
            unit = relative_match.group(2)
            delta_days = {
                "day": amount,
                "week": amount * 7,
                "month": amount * 30,
                "year": amount * 365,
              }[unit]
            parsed_relative = ref - timedelta(days=delta_days)
            if url_date and abs((parsed_relative - url_date).days) > 31:
                return url_date
            return parsed_relative

    haystack = " ".join(
        str(result.get(key) or "")
        for key in ("title", "url", "snippet", "raw_text")
    )

    for match in re.finditer(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec|January|February|March|April|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}\b", haystack, re.IGNORECASE):
        parsed = _try_parse_date_string(match.group(0))
        if parsed:
            if url_date and abs((parsed - url_date).days) > 31:
                return url_date
            return parsed

    if url_date:
        return url_date

    return None


def _filter_sources_by_date_range(
    items: List[Dict[str, Any]],
    *,
    start_date: date = DEFENSE_SOURCE_CUTOFF,
    end_date: Optional[date] = None,
) -> List[Dict[str, Any]]:
    kept: List[Dict[str, Any]] = []
    for item in items:
        inferred = _infer_source_date(item, reference_date=date.today())
        if inferred is None or inferred < start_date or (end_date is not None and inferred > end_date):
            continue
        updated = dict(item)
        if not str(updated.get("published_date") or "").strip():
            updated["published_date"] = inferred.isoformat()
        kept.append(updated)
    return kept


def _looks_current_season(result: Dict[str, Any]) -> bool:
    start_year = int(CURRENT_SEASON[:4])
    tokens = {CURRENT_SEASON, CURRENT_SEASON.replace("-", "/"), f"/{start_year}/", f"/{start_year + 1}/"}
    return any(token in _combined_source_text(result) for token in tokens)


def _looks_recent_style_window(result: Dict[str, Any]) -> bool:
    start_year = int(CURRENT_SEASON[:4])
    previous_season = f"{start_year - 1}-{start_year % 100:02d}"
    tokens = {previous_season, previous_season.replace("-", "/"), f"/{start_year - 1}/"}
    return _looks_current_season(result) or any(token in _combined_source_text(result) for token in tokens)


def _is_podcast_directory(result: Dict[str, Any]) -> bool:
    host = (urllib.parse.urlsplit(str(result.get("url") or "")).hostname or "").lower()
    return any(host == domain or host.endswith("." + domain) for domain in PODCAST_DIRECTORY_DOMAINS)


def _looks_like_podcast_listing(text: str) -> bool:
    lowered = text.lower()
    return (
        len(re.findall(r"\bepisode\s+\d+\b", lowered)) >= 3
        and lowered.count("topics discussed include") >= 3
    )


def _is_junk_result(result: Dict[str, Any]) -> bool:
    if _is_podcast_directory(result):
        return True
    domain = _source_domain(result)
    haystack = _combined_source_text(result)
    if domain in JUNK_DOMAINS:
        return True
    if any(re.search(rf"(?<![a-z0-9]){re.escape(marker)}(?![a-z0-9])", haystack) for marker in NON_NBA_SPORT_MARKERS):
        return True
    if _is_homepage_or_root(str(result.get("url") or "")):
        return True
    if _is_section_landing_page(str(result.get("url") or "")):
        return True
    if any(pattern in haystack for pattern in LOW_VALUE_PATTERNS):
        return True
    if _is_reference_result(result):
        return True
    return False


def _is_reference_result(result: Dict[str, Any]) -> bool:
    haystack = _combined_source_text(result)
    url_path = urllib.parse.urlsplit(str(result.get("url") or "")).path.lower()
    if re.search(r"/(?:standings|schedule|lineups|splits)(?:/|$)", url_path):
        return True
    reference_markers = [
        "basketball-reference",
        "statmuse",
        "craftednba",
        "wikipedia",
        "team leaders",
        "/stats/",
        "/nba/team/stats/",
        "/nba/team/_/name/",
        "/nba/player/_/",
        "regular season stats",
        "advanced stats",
        "team stats",
        "gamelog",
        "game logs",
    ]
    return any(marker in haystack for marker in reference_markers)


def _safe_float(value: Any) -> Optional[float]:
    try:
        if value in (None, ""):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _format_pct(value: Any) -> str:
    parsed = _safe_float(value)
    if parsed is None:
        return "N/A"
    if parsed <= 1:
        parsed *= 100
    return f"{parsed:.1f}%"


def _format_rank_value(rank_value: Any, total: int = 30) -> str:
    parsed = _safe_float(rank_value)
    if parsed is None:
        return "N/A"
    rank_int = int(round(parsed))
    rank_int = max(1, min(total, rank_int))
    return f"{rank_int}/{total}"


def _pace_context_from_fastest_rank(rank_value: Any) -> str:
    parsed = _safe_float(rank_value)
    if parsed is None:
        return "unknown"
    rank_int = int(round(parsed))
    if rank_int <= 6:
        return "very fast"
    if rank_int <= 12:
        return "somewhat fast"
    if rank_int <= 18:
        return "average"
    if rank_int <= 24:
        return "somewhat slow"
    return "very slow"


SHOT_VOLUME_ZONES = {
    "rim_shot_volume": ("Restricted Area",),
    "in_the_paint_shot_volume": ("In The Paint (Non-RA)",),
    "midrange_shot_volume": ("Mid-Range",),
    "corner_3_shot_volume": ("Left Corner 3", "Right Corner 3"),
    "above_break_3_shot_volume": ("Above the Break 3",),
}


class NBAStatsLiteClient:
    _cache_lock = threading.Lock()
    _endpoint_cache: Dict[Tuple[str, str], Dict[str, Any]] = {}
    _dataset_cache: Dict[Tuple[str, str], Dict[str, Any]] = {}
    _inflight_requests: Dict[Tuple[str, str], threading.Event] = {}
    _players_cache: Dict[str, List[Dict[str, Any]]] = {}
    _team_rows_cache: Dict[str, List[Dict[str, Any]]] = {}
    _team_defense_shot_area_avg_cache: Dict[Tuple[str, str], Dict[str, Dict[str, float]]] = {}
    _team_defense_shot_area_rank_cache: Dict[Tuple[str, str], Dict[str, Dict[int, int]]] = {}

    @classmethod
    def clear_runtime_caches(cls) -> None:
        with cls._cache_lock:
            cls._endpoint_cache.clear()
            cls._dataset_cache.clear()
            cls._players_cache.clear()
            cls._team_rows_cache.clear()
            cls._team_defense_shot_area_avg_cache.clear()
            cls._team_defense_shot_area_rank_cache.clear()

    @classmethod
    def _cache_key(cls, endpoint: str, params: Dict[str, Any]) -> Tuple[str, str]:
        return endpoint, urllib.parse.urlencode(sorted(params.items()), doseq=True)

    @classmethod
    def _get_cached_payload(
        cls,
        cache: Dict[Tuple[str, str], Dict[str, Any]],
        key: Tuple[str, str],
        fetcher: Callable[[], Any],
    ) -> Any:
        stale_value: Any = None
        should_fetch = False
        event: Optional[threading.Event] = None
        while True:
            with cls._cache_lock:
                entry = cache.get(key)
                now = time.time()
                if entry:
                    stale_value = entry.get("value")
                    if entry.get("expires_at", 0.0) > now:
                        return stale_value
                event = cls._inflight_requests.get(key)
                if event is None:
                    event = threading.Event()
                    cls._inflight_requests[key] = event
                    should_fetch = True
                    break
            event.wait(timeout=60)
        if not should_fetch:
            return stale_value
        try:
            value = fetcher()
            # Publish the result before waking other lanes requesting the same data.
            with cls._cache_lock:
                cache[key] = {"value": value, "expires_at": time.time() + NBA_STATS_CACHE_TTL_S}
            return value
        except Exception:
            if stale_value is not None:
                return stale_value
            raise
        finally:
            with cls._cache_lock:
                active_event = cls._inflight_requests.pop(key, None)
                if active_event:
                    active_event.set()

    def _get_nba_endpoint(self, endpoint: str, params: Dict[str, Any], *, timeout: Optional[int] = None) -> List[Dict[str, Any]]:
        key = self._cache_key(endpoint, params)

        def fetch() -> Dict[str, Any]:
            query = urllib.parse.urlencode(params)
            return _http_json(
                f"https://stats.nba.com/stats/{endpoint}?{query}",
                headers=NBA_HEADERS,
                timeout=timeout or NBA_STATS_HTTP_TIMEOUT_S,
            )

        payload = self._get_cached_payload(self._endpoint_cache, key, fetch)
        result_sets = payload.get("resultSets") or payload.get("resultSet") or []
        if isinstance(result_sets, dict):
            headers = result_sets.get("headers", [])
            rows = result_sets.get("rowSet", [])
            return [dict(zip(headers, row)) for row in rows]
        if result_sets:
            first = result_sets[0]
            headers = first.get("headers", [])
            rows = first.get("rowSet", [])
            return [dict(zip(headers, row)) for row in rows]
        return []

    def _traditional_box_score(self, game_id: str) -> Dict[str, Any]:
        params = {"GameID": game_id, "EndPeriod": 0, "EndRange": 0, "RangeType": 0,
                  "StartPeriod": 0, "StartRange": 0}
        key = self._cache_key("boxscoretraditionalv3", params)

        def fetch():
            url = "https://stats.nba.com/stats/boxscoretraditionalv3?" + urllib.parse.urlencode(params)
            return _http_json(url, headers=NBA_HEADERS, timeout=OPTIONAL_NBA_STATS_HTTP_TIMEOUT_S)["boxScoreTraditional"]

        return self._get_cached_payload(self._endpoint_cache, key, fetch)

    def _get_nba_datasets(self, endpoint: str, params: Dict[str, Any], *, timeout: Optional[int] = None) -> Dict[str, List[Dict[str, Any]]]:
        key = self._cache_key(endpoint, params)

        def fetch() -> Dict[str, Any]:
            query = urllib.parse.urlencode(params)
            return _http_json(
                f"https://stats.nba.com/stats/{endpoint}?{query}",
                headers=NBA_HEADERS,
                timeout=timeout or NBA_STATS_HTTP_TIMEOUT_S,
            )

        payload = self._get_cached_payload(self._dataset_cache, key, fetch)
        result_sets = payload.get("resultSets") or payload.get("resultSet") or []
        datasets: Dict[str, List[Dict[str, Any]]] = {}
        if isinstance(result_sets, dict):
            name = str(result_sets.get("name") or "default")
            headers = result_sets.get("headers", [])
            rows = result_sets.get("rowSet", [])
            datasets[name] = [dict(zip(headers, row)) for row in rows]
            return datasets
        for index, item in enumerate(result_sets):
            name = str(item.get("name") or f"dataset_{index}")
            headers = item.get("headers", [])
            rows = item.get("rowSet", [])
            datasets[name] = [dict(zip(headers, row)) for row in rows]
        return datasets

    def _load_players(self, season: str) -> List[Dict[str, Any]]:
        season = _format_season(season)
        key = ("commonallplayers_local", season)

        def fetch() -> List[Dict[str, Any]]:
            last_error: Optional[Exception] = None
            for attempt in range(1, 3):
                started_at = time.time()
                print(f"[lookup] commonallplayers start season={season} attempt={attempt}", flush=True)
                try:
                    rows = self._get_nba_endpoint(
                        "commonallplayers",
                        {"IsOnlyCurrentSeason": 1, "LeagueID": "00", "Season": season},
                    )
                    print(f"[lookup] commonallplayers complete season={season} attempt={attempt} in {time.time() - started_at:.1f}s", flush=True)
                    return rows
                except Exception as exc:
                    last_error = exc
                    print(f"[lookup] commonallplayers failed season={season} attempt={attempt} error={exc} in {time.time() - started_at:.1f}s", flush=True)
            raise last_error or RuntimeError("commonallplayers failed")

        rows = self._get_cached_payload(self._players_cache, key, fetch)
        print(f"[lookup] commonallplayers fresh result season={season} rows={len(rows)}", flush=True)
        return rows

    def _find_player_id(self, player_name: str, season: str, player_rows: Optional[List[Dict[str, Any]]] = None) -> Optional[int]:
        started_at = time.time()
        print(f"[lookup] find_player_id start player={player_name} season={season}", flush=True)
        target = _normalize_name(player_name)
        best_match = None
        rows = player_rows if isinstance(player_rows, list) else self._load_players(season)
        for row in rows:
            full_name = row.get("DISPLAY_FIRST_LAST") or row.get("DISPLAY_LAST_COMMA_FIRST") or ""
            if _names_match_loose(full_name, player_name):
                best_match = row
                break
            if target and target in _normalize_name(full_name):
                best_match = row
        if not best_match:
            print(f"[lookup] find_player_id miss player={player_name} season={season} in {time.time() - started_at:.1f}s", flush=True)
            return None
        print(f"[lookup] find_player_id hit player={player_name} season={season} person_id={int(best_match.get('PERSON_ID'))} in {time.time() - started_at:.1f}s", flush=True)
        return int(best_match.get("PERSON_ID"))

    def _select_player_stat_row(
        self,
        rows: List[Dict[str, Any]],
        player_id: int,
        preferred_team: str = "",
    ) -> Optional[Dict[str, Any]]:
        matching_rows = [row for row in rows if int(row.get("PLAYER_ID", 0) or 0) == player_id]
        if not matching_rows:
            return None
        preferred_identity = _canonical_team_identity(preferred_team)
        if preferred_identity:
            for row in matching_rows:
                row_team = str(row.get("TEAM_ABBREVIATION") or row.get("TEAM") or row.get("TEAM_NAME") or "")
                if row_team and _canonical_team_identity(row_team) == preferred_identity:
                    return row
        non_tot_rows = []
        for row in matching_rows:
            row_team = str(row.get("TEAM_ABBREVIATION") or row.get("TEAM") or row.get("TEAM_NAME") or "").strip().upper()
            if row_team and row_team != "TOT":
                non_tot_rows.append(row)
        if non_tot_rows:
            return max(non_tot_rows, key=lambda item: _safe_float(item.get("GP")) or 0.0)
        for row in matching_rows:
            row_team = str(row.get("TEAM_ABBREVIATION") or row.get("TEAM") or row.get("TEAM_NAME") or "").strip().upper()
            if row_team == "TOT":
                return row
        return matching_rows[0]

    def _find_team_row(self, team_name: str, season: str) -> Optional[Dict[str, Any]]:
        season = _format_season(season)
        if season not in self._team_rows_cache:
            self._team_rows_cache[season] = self._get_nba_endpoint(
                "leaguedashteamstats",
                {
                    "Conference": "",
                    "DateFrom": "",
                    "DateTo": "",
                    "Division": "",
                    "GameScope": "",
                    "GameSegment": "",
                    "LastNGames": 0,
                    "LeagueID": "00",
                    "Location": "",
                    "MeasureType": "Advanced",
                    "Month": 0,
                    "OpponentTeamID": 0,
                    "Outcome": "",
                    "PORound": 0,
                    "PaceAdjust": "N",
                    "PerMode": "PerGame",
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
                    "TeamID": 0,
                    "TwoWay": 0,
                    "VsConference": "",
                    "VsDivision": "",
                },
            )
        target = _canonical_team_identity(team_name)
        for row in self._team_rows_cache[season]:
            row_name = _normalize_name(str(row.get("TEAM_NAME", "")))
            if row_name == target or target in row_name:
                return row
        return None

    def _find_team_id(self, team_name: str, season: str) -> Optional[int]:
        row = self._find_team_row(team_name, season)
        if not row:
            return None
        try:
            return int(row.get("TEAM_ID"))
        except (TypeError, ValueError):
            return None

    def _common_dashboard_params(self, season: str) -> Dict[str, Any]:
        return {
            "DateFrom": "",
            "DateTo": "",
            "GameSegment": "",
            "LastNGames": 0,
            "LeagueID": "",
            "Location": "",
            "Month": 0,
            "OpponentTeamID": 0,
            "Outcome": "",
            "PORound": 0,
            "PaceAdjust": "N",
            "PerMode": "PerGame",
            "Period": 0,
            "PlusMinus": "N",
            "Rank": "N",
            "Season": season,
            "SeasonSegment": "",
            "SeasonType": "Regular Season",
            "ShotClockRange": "",
            "VsConference": "",
            "VsDivision": "",
        }

    def _opponent_dashboard_rows(self, season, per_mode):
        return self._get_nba_endpoint("leaguedashteamstats", {
            **self._common_dashboard_params(season), "PerMode": per_mode,
            "Conference": "", "Division": "", "GameScope": "", "LeagueID": "00",
            "MeasureType": "Opponent", "PlayerExperience": "", "PlayerPosition": "",
            "SeasonSegment": DEFENSE_STRUCTURED_SEASON_SEGMENT, "StarterBench": "",
            "TeamID": 0, "TwoWay": 0,
        })

    def _opponent_per_game_rows(self, season):
        return self._opponent_dashboard_rows(season, "PerGame")

    def _first_dataset(self, datasets: Dict[str, List[Dict[str, Any]]], *names: str) -> List[Dict[str, Any]]:
        lowered = {key.lower(): value for key, value in datasets.items()}
        for name in names:
            if name.lower() in lowered:
                return lowered[name.lower()]
        return []

    def _find_group_value_row(self, rows: List[Dict[str, Any]], group_value: str) -> Optional[Dict[str, Any]]:
        target = _normalize_name(group_value)
        for row in rows:
            if _normalize_name(str(row.get("GROUP_VALUE", ""))) == target:
                return row
        return None

    def _player_shot_zone_totals(self, rows: List[Dict[str, Any]]) -> Dict[str, Tuple[float, float]]:
        totals = {}
        for label, groups in SHOT_VOLUME_ZONES.items():
            combined_fga = 0.0
            combined_fgm = 0.0
            found = False
            for group in groups:
                row = self._find_group_value_row(rows, group)
                if not row:
                    continue
                fga = _safe_float(row.get("FGA"))
                fgm = _safe_float(row.get("FGM"))
                if fga is None or fgm is None:
                    continue
                combined_fga += fga
                combined_fgm += fgm
                found = True
            if not found:
                continue
            totals[label] = combined_fga, combined_fgm
        return totals

    def _format_player_shot_profile(
        self,
        rows: List[Dict[str, Any]],
        games_played: Optional[float] = None,
    ) -> str:
        totals = self._player_shot_zone_totals(rows)
        total_zone_fga = sum(fga for fga, _ in totals.values())
        zone_volume_by_label = {label: fga for label, (fga, _) in totals.items()}
        zone_points_per_game_by_label = {
            label: fgm * (3 if label in {"corner_3_shot_volume", "above_break_3_shot_volume"} else 2) / games_played
            for label, (_, fgm) in totals.items()
        } if games_played and games_played > 0 else {}
        broad_profile_zone_count = 0
        if total_zone_fga:
            broad_profile_zone_count = sum(
                1
                for zone_volume in zone_volume_by_label.values()
                if (zone_volume / total_zone_fga) >= 0.15
            )
        include_zone_points_per_game = broad_profile_zone_count >= 4
        zone_entries: List[Tuple[float, str]] = []
        for label, fga in zone_volume_by_label.items():
            volume_share = (fga / total_zone_fga) if total_zone_fga else None
            detail_parts = []
            if volume_share is not None:
                detail_parts.append(f"volume_share={_format_pct(volume_share)}")
            if include_zone_points_per_game:
                detail_parts.append(f"points_per_game={zone_points_per_game_by_label.get(label, 0.0):.1f}")
            part = f"{label}[{', '.join(detail_parts)}]"
            zone_entries.append((volume_share or 0.0, part))
        zone_entries.sort(key=lambda item: item[0], reverse=True)
        return " | ".join(part for _, part in zone_entries)

    def _get_league_team_defense_shot_area_averages(
        self,
        season: str,
        season_segment: str,
    ) -> Tuple[Dict[str, float], Dict[str, float], Dict[str, float]]:
        season = _format_season(season)
        cache_key = (season, season_segment or "")
        cached = self._team_defense_shot_area_avg_cache.get(cache_key)
        if isinstance(cached, dict) and all(key in cached for key in ("averages", "fga", "fgm")):
            return (
                dict(cached.get("averages", {})),
                dict(cached.get("fga", {})),
                dict(cached.get("fgm", {})),
            )

        team_rows = self._team_rows_cache.get(season)
        if not team_rows:
            team_rows = self._get_nba_endpoint(
                "leaguedashteamstats",
                {
                    "Conference": "",
                    "DateFrom": "",
                    "DateTo": "",
                    "Division": "",
                    "GameScope": "",
                    "GameSegment": "",
                    "LastNGames": 0,
                    "LeagueID": "00",
                    "Location": "",
                    "MeasureType": "Advanced",
                    "Month": 0,
                    "OpponentTeamID": 0,
                    "Outcome": "",
                    "PORound": 0,
                    "PaceAdjust": "N",
                    "PerMode": "PerGame",
                    "Period": 0,
                    "PlayerExperience": "",
                    "PlayerPosition": "",
                    "PlusMinus": "N",
                    "Rank": "N",
                    "Season": season,
                    "SeasonSegment": DEFENSE_STRUCTURED_SEASON_SEGMENT,
                    "SeasonType": "Regular Season",
                    "ShotClockRange": "",
                    "StarterBench": "",
                    "TeamID": 0,
                    "TwoWay": 0,
                    "VsConference": "",
                    "VsDivision": "",
                },
            )
            self._team_rows_cache[season] = team_rows

        zone_fga: Dict[str, float] = {}
        zone_fgm: Dict[str, float] = {}
        for row in team_rows:
            team_id = int(row.get("TEAM_ID", 0) or 0)
            if not team_id:
                continue
            datasets = self._get_nba_datasets(
                "teamdashboardbyshootingsplits",
                {
                    **self._common_dashboard_params(season),
                    "LeagueID": "",
                    "MeasureType": "Defense",
                    "TeamID": team_id,
                    "SeasonSegment": season_segment,
                },
            )
            for zone_row in self._first_dataset(datasets, "ShotAreaTeamDashboard"):
                group = str(zone_row.get("GROUP_VALUE") or "").strip()
                if not group:
                    continue
                zone_fga[group] = zone_fga.get(group, 0.0) + (_safe_float(zone_row.get("FGA")) or 0.0)
                zone_fgm[group] = zone_fgm.get(group, 0.0) + (_safe_float(zone_row.get("FGM")) or 0.0)

        averages = {
            group: (zone_fgm[group] / zone_fga[group])
            for group in zone_fga
            if zone_fga.get(group)
        }
        self._team_defense_shot_area_avg_cache[cache_key] = {
            "averages": averages,
            "fga": zone_fga,
            "fgm": zone_fgm,
        }
        return averages, zone_fga, zone_fgm

    def _get_league_team_defense_shot_area_ranks(
        self,
        season: str,
        season_segment: str,
    ) -> Dict[str, Dict[int, int]]:
        season = _format_season(season)
        cache_key = (season, season_segment or "")
        cached = self._team_defense_shot_area_rank_cache.get(cache_key)
        if cached:
            return cached

        team_rows = self._team_rows_cache.get(season)
        if not team_rows:
            team_rows = self._get_nba_endpoint(
                "leaguedashteamstats",
                {
                    "Conference": "",
                    "DateFrom": "",
                    "DateTo": "",
                    "Division": "",
                    "GameScope": "",
                    "GameSegment": "",
                    "LastNGames": 0,
                    "LeagueID": "00",
                    "Location": "",
                    "MeasureType": "Advanced",
                    "Month": 0,
                    "OpponentTeamID": 0,
                    "Outcome": "",
                    "PORound": 0,
                    "PaceAdjust": "N",
                    "PerMode": "PerGame",
                    "Period": 0,
                    "PlayerExperience": "",
                    "PlayerPosition": "",
                    "PlusMinus": "N",
                    "Rank": "N",
                    "Season": season,
                    "SeasonSegment": DEFENSE_STRUCTURED_SEASON_SEGMENT,
                    "SeasonType": "Regular Season",
                    "ShotClockRange": "",
                    "StarterBench": "",
                    "TeamID": 0,
                    "TwoWay": 0,
                    "VsConference": "",
                    "VsDivision": "",
                },
            )
            self._team_rows_cache[season] = team_rows

        zone_team_rows: Dict[str, List[Tuple[int, float, float]]] = {}
        for row in team_rows:
            team_id = int(row.get("TEAM_ID", 0) or 0)
            if not team_id:
                continue
            datasets = self._get_nba_datasets(
                "teamdashboardbyshootingsplits",
                {
                    **self._common_dashboard_params(season),
                    "LeagueID": "",
                    "MeasureType": "Defense",
                    "TeamID": team_id,
                    "SeasonSegment": season_segment,
                },
            )
            for zone_row in self._first_dataset(datasets, "ShotAreaTeamDashboard"):
                group = str(zone_row.get("GROUP_VALUE") or "").strip()
                if not group:
                    continue
                zone_team_rows.setdefault(group, []).append(
                    (
                        team_id,
                        _safe_float(zone_row.get("FGA")) or 0.0,
                        _safe_float(zone_row.get("FG_PCT")) or 0.0,
                    )
                )

        ranks: Dict[str, Dict[int, int]] = {}
        for group, entries in zone_team_rows.items():
            sorted_entries = sorted(entries, key=lambda item: (item[1], item[2], item[0]))
            group_ranks: Dict[int, int] = {}
            previous_key: Optional[Tuple[float, float]] = None
            current_rank = 0
            for index, (team_id, fgm, fg_pct) in enumerate(sorted_entries, start=1):
                current_key = (fgm, fg_pct)
                if previous_key is None or current_key != previous_key:
                    current_rank = index
                    previous_key = current_key
                group_ranks[team_id] = current_rank
            ranks[group] = group_ranks

        left_corner_entries = zone_team_rows.get("Left Corner 3", [])
        right_corner_entries = zone_team_rows.get("Right Corner 3", [])
        if left_corner_entries or right_corner_entries:
            corner_totals: Dict[int, Dict[str, float]] = {}
            for team_id, fga, fg_pct in left_corner_entries + right_corner_entries:
                bucket = corner_totals.setdefault(team_id, {"fga": 0.0, "fgm": 0.0})
                bucket["fga"] += fga
                bucket["fgm"] += fga * fg_pct
            combined_entries: List[Tuple[int, float, float]] = []
            for team_id, totals in corner_totals.items():
                total_fga = totals["fga"]
                if total_fga <= 0:
                    continue
                total_fg_pct = totals["fgm"] / total_fga
                combined_entries.append((team_id, total_fga, total_fg_pct))
            sorted_entries = sorted(combined_entries, key=lambda item: (item[1], item[2], item[0]))
            group_ranks: Dict[int, int] = {}
            previous_key: Optional[Tuple[float, float]] = None
            current_rank = 0
            for index, (team_id, fga, fg_pct) in enumerate(sorted_entries, start=1):
                current_key = (fga, fg_pct)
                if previous_key is None or current_key != previous_key:
                    current_rank = index
                    previous_key = current_key
                group_ranks[team_id] = current_rank
            ranks["Corner 3"] = group_ranks

        self._team_defense_shot_area_rank_cache[cache_key] = ranks
        return ranks

    def _format_team_allowed_shot_profile(
        self,
        rows: List[Dict[str, Any]],
        season: str,
        season_segment: str,
        team_id: Optional[int],
    ) -> str:
        mappings = [
            ("rim_shot_defense", ("Restricted Area",), "Restricted Area"),
            ("in_the_paint_shot_defense", ("In The Paint (Non-RA)",), "In The Paint (Non-RA)"),
            ("midrange_shot_defense", ("Mid-Range",), "Mid-Range"),
            ("corner_3_shot_defense", ("Left Corner 3", "Right Corner 3"), "Corner 3"),
            ("above_break_3_shot_defense", ("Above the Break 3",), "Above the Break 3"),
        ]
        league_zone_ranks = self._get_league_team_defense_shot_area_ranks(season, season_segment)
        parts = []
        for label, groups, rank_group in mappings:
            combined_fga = 0.0
            found = False
            for group in groups:
                row = self._find_group_value_row(rows, group)
                if not row:
                    continue
                fga = _safe_float(row.get("FGA"))
                if fga is None:
                    continue
                combined_fga += fga
                found = True
            if not found:
                continue
            part = label
            if team_id and rank_group in league_zone_ranks and team_id in league_zone_ranks[rank_group]:
                part = f"{label}_rank[{_format_rank_value(league_zone_ranks[rank_group][team_id])}]"
            parts.append(part)
        return " | ".join(parts)

    def _top_unique_play_type_rows(self, rows: List[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
        unique_rows: Dict[str, Dict[str, Any]] = {}
        for row in sorted(rows, key=lambda item: _safe_float(item.get("FREQ")) or _safe_float(item.get("POSS_PCT")) or 0.0, reverse=True):
            play_type = _normalize_name(str(row.get("PLAY_TYPE", "")).strip())
            if not play_type or play_type in unique_rows:
                continue
            unique_rows[play_type] = row
            if len(unique_rows) >= limit:
                break
        return list(unique_rows.values())

    def _format_player_play_types(
        self,
        rows: Any,
        player_name: str,
        preferred_team: str = "",
        free_throws_points_per_game: Optional[float] = None,
        *, usage_by_type: Optional[Dict[str, float]] = None,
    ) -> str:
        if not rows:
            return ""
        preferred_identity = _canonical_team_identity(preferred_team)
        play_type_aliases = {
            _normalize_name("Transition"): "Transition",
            _normalize_name("Isolation"): "Isolation",
            _normalize_name("PRBallHandler"): "PRBallHandler",
            _normalize_name("P&R Ball Handler"): "PRBallHandler",
            _normalize_name("PRRollman"): "PRRollman",
            _normalize_name("P&R Roll Man"): "PRRollman",
            _normalize_name("Postup"): "Postup",
            _normalize_name("Post Up"): "Postup",
            _normalize_name("Spotup"): "Spotup",
            _normalize_name("Spot Up"): "Spotup",
            _normalize_name("Handoff"): "Handoff",
            _normalize_name("Cut"): "Cut",
            _normalize_name("OffScreen"): "OffScreen",
            _normalize_name("Off Screen"): "OffScreen",
            _normalize_name("OffRebound"): "Putback",
            _normalize_name("Putbacks"): "Putback",
            _normalize_name("Putback"): "Putback",
            _normalize_name("Misc"): "Misc",
        }
        preferred = [
            "Transition",
            "Isolation",
            "PRBallHandler",
            "PRRollman",
            "Postup",
            "Spotup",
            "Handoff",
            "Cut",
            "OffScreen",
            "Putback",
            "Misc",
        ]
        best_rows_by_play_type: Dict[str, Dict[str, Any]] = {}
        if isinstance(rows, dict):
            for requested_play_type, play_type_rows in rows.items():
                canonical_play_type = play_type_aliases.get(_normalize_name(str(requested_play_type).strip()))
                if not canonical_play_type:
                    continue
                player_rows = []
                filtered_rows = []
                for row in play_type_rows or []:
                    row_player = str(row.get("PLAYER_NAME") or row.get("PLAYER") or "")
                    if row_player and not _names_match_loose(row_player, player_name):
                        continue
                    player_rows.append(row)
                    row_team = str(row.get("TEAM_ABBREVIATION") or row.get("TEAM") or row.get("TEAM_NAME") or "")
                    if preferred_identity and row_team and _canonical_team_identity(row_team) != preferred_identity:
                        continue
                    filtered_rows.append(row)
                candidate_player_rows = filtered_rows or player_rows
                if not candidate_player_rows:
                    continue
                best_row = max(candidate_player_rows, key=lambda item: _safe_float(item.get("FREQ")) or _safe_float(item.get("POSS_PCT")) or 0.0)
                row_copy = dict(best_row)
                row_copy["PLAY_TYPE_CANONICAL"] = canonical_play_type
                best_rows_by_play_type[canonical_play_type] = row_copy
        else:
            player_filtered = []
            filtered = []
            for row in rows:
                row_player = str(row.get("PLAYER_NAME") or row.get("PLAYER") or "")
                if row_player and not _names_match_loose(row_player, player_name):
                    continue
                player_filtered.append(row)
                row_team = str(row.get("TEAM_ABBREVIATION") or row.get("TEAM") or row.get("TEAM_NAME") or "")
                if preferred_identity and row_team and _canonical_team_identity(row_team) != preferred_identity:
                    continue
                filtered.append(row)
            candidate_rows = filtered or player_filtered
            filtered_with_codes = []
            for row in candidate_rows:
                normalized_play_type = _normalize_name(str(row.get("PLAY_TYPE", "")).strip())
                canonical_play_type = play_type_aliases.get(normalized_play_type)
                if not canonical_play_type:
                    continue
                row_copy = dict(row)
                row_copy["PLAY_TYPE_CANONICAL"] = canonical_play_type
                filtered_with_codes.append(row_copy)
            for row in filtered_with_codes:
                canonical_play_type = str(row.get("PLAY_TYPE_CANONICAL") or "")
                existing = best_rows_by_play_type.get(canonical_play_type)
                current_freq = _safe_float(row.get("FREQ")) or _safe_float(row.get("POSS_PCT")) or 0.0
                existing_freq = (_safe_float(existing.get("FREQ")) or _safe_float(existing.get("POSS_PCT")) or 0.0) if existing else None
                if existing is None or current_freq > (existing_freq or 0.0):
                    best_rows_by_play_type[canonical_play_type] = row
        if not best_rows_by_play_type:
            return ""
        if usage_by_type is not None:
            for play_type, row in best_rows_by_play_type.items():
                share = _safe_float(row.get("POSS_PCT"))
                if share is None:
                    share = _safe_float(row.get("FREQ"))
                if share is not None and 0 <= share <= 1:
                    usage_by_type[play_type] = share
        ranked_rows = list(best_rows_by_play_type.items())
        if free_throws_points_per_game is not None:
            ranked_rows.append(
                (
                    "Free throws",
                    {
                        "PTS": free_throws_points_per_game,
                    },
                )
            )
        ranked_rows = sorted(
            ranked_rows,
            key=lambda item: (
                _safe_float(item[1].get("PTS")) or 0.0,
                _safe_float(item[1].get("FREQ")) or _safe_float(item[1].get("POSS_PCT")) or 0.0,
            ),
            reverse=True,
        )
        parts = []
        for play_type, row in ranked_rows[:5]:
            points_per_game = _safe_float(row.get("PTS"))
            segment = play_type
            if points_per_game is not None:
                segment += f" points_per_game={points_per_game:.1f}"
            parts.append(segment)
        return " | ".join(parts)

    @staticmethod
    def _rank_synergy_defenses(rows: List[Dict[str, Any]], stat: str = "FG_PCT"):
        ranked = sorted(
            (row for row in rows if _safe_float(row.get(stat)) is not None),
            key=lambda row: (_safe_float(row[stat]), str(row.get("TEAM_ABBREVIATION") or row.get("TEAM") or "")),
        )
        previous = None
        for index, row in enumerate(ranked, start=1):
            value = _safe_float(row[stat])
            if value != previous:
                rank = index
                previous = value
            yield rank, row

    def _format_team_play_types(
        self,
        rows: List[Dict[str, Any]],
        team_name: str,
        free_throws_allowed_rank: Optional[int] = None,
    ) -> str:
        if not rows:
            return ""
        target = _canonical_team_identity(team_name)
        filtered = []
        for row in rows:
            row_team = str(row.get("TEAM_NAME") or row.get("TEAM") or row.get("TEAM_ABBREVIATION") or "")
            if row_team and _canonical_team_identity(row_team) != target:
                continue
            filtered.append(row)
        candidate_rows = filtered or rows
        preferred = [
            "Transition",
            "Isolation",
            "PRBallHandler",
            "PRRollman",
            "Postup",
            "Spotup",
            "Handoff",
            "Cut",
            "OffScreen",
            "Putback",
            "Misc",
        ]
        normalized_preferred = {_normalize_name(item): item for item in preferred}
        picked = self._top_unique_play_type_rows(candidate_rows, len(candidate_rows))
        parts = []
        for row in picked:
            raw_play_type = str(row.get("PLAY_TYPE", "")).strip()
            play_type = normalized_preferred.get(_normalize_name(raw_play_type), raw_play_type or "Unknown")
            segment = play_type
            same_play_type_rows = [
                candidate
                for candidate in rows
                if _normalize_name(str(candidate.get("PLAY_TYPE", "")).strip()) == _normalize_name(raw_play_type)
            ]
            play_type_rank = next((
                rank for rank, candidate in self._rank_synergy_defenses(same_play_type_rows)
                if _canonical_team_identity(str(candidate.get("TEAM_NAME") or candidate.get("TEAM")
                                                or candidate.get("TEAM_ABBREVIATION") or "")) == target
            ), None)
            if play_type_rank is not None:
                segment += f" defense_rank[{_format_rank_value(play_type_rank)}]"
            parts.append(segment)
        if free_throws_allowed_rank is not None:
            parts.append(f"Free throws defense_rank[{_format_rank_value(free_throws_allowed_rank)}]")
        return " | ".join(parts)

    def _competition_rank_for_team_stat(
        self,
        rows: List[Dict[str, Any]],
        team_name: str,
        stat_key: str,
        *,
        higher_is_better: bool = False,
    ) -> Optional[int]:
        target = _canonical_team_identity(team_name)
        ranked_rows = sorted(
            (row for row in rows if _safe_float(row.get(stat_key)) is not None),
            key=lambda item: -_safe_float(item.get(stat_key)) if higher_is_better else _safe_float(item.get(stat_key)),
        )
        rank: Optional[int] = None
        previous_value: Optional[float] = None
        for index, row in enumerate(ranked_rows, start=1):
            current_value = _safe_float(row.get(stat_key))
            if previous_value is None or current_value != previous_value:
                rank = index
                previous_value = current_value
            row_team = _canonical_team_identity(str(row.get("TEAM_NAME") or row.get("TEAM") or row.get("TEAM_ABBREVIATION") or ""))
            if row_team == target:
                return rank
        return None

    def _get_player_synergy_rows(self, season: str) -> List[Dict[str, Any]]:
        season = _format_season(season)
        play_types = ["Isolation", "Transition", "PRBallHandler", "PRRollman", "Postup", "Spotup", "Handoff", "Cut", "OffScreen", "OffRebound", "Misc"]
        combined: List[Dict[str, Any]] = []
        for play_type in play_types:
            rows = self._get_nba_endpoint(
                "synergyplaytypes",
                {
                    "LeagueID": "00",
                    "PerMode": "PerGame",
                    "PlayType": play_type,
                    "PlayerOrTeam": "P",
                    "SeasonType": "Regular Season",
                    "SeasonYear": season,
                    "TypeGrouping": "Offensive",
                },
            )
            for row in rows:
                row_copy = dict(row)
                row_copy.setdefault("PLAY_TYPE", play_type)
                combined.append(row_copy)
        return combined

    def _get_team_defense_synergy_rows(self, season: str) -> List[Dict[str, Any]]:
        season = _format_season(season)
        snapshots = sorted(SYNERGY_DAILY_SNAPSHOT_DIR.glob(f"{season}_*.json"))
        by_type = {}
        if snapshots:
            payload = json.loads(snapshots[-1].read_text(encoding="utf-8"))
            if payload.get("season") == season:
                by_type = payload["play_types"]
        combined = []
        for play_type in SYNERGY_PLAY_TYPES:
            rows = by_type.get(play_type)
            if not rows:
                rows = self._get_nba_endpoint(
                    "synergyplaytypes",
                    {"LeagueID": "00", "PerMode": "Totals", "PlayType": play_type, "PlayerOrTeam": "T",
                     "SeasonType": "Regular Season", "SeasonYear": season, "TypeGrouping": "Defensive"},
                    timeout=OPTIONAL_NBA_STATS_HTTP_TIMEOUT_S,
                )
            combined.extend({
                **row, "PLAY_TYPE": play_type, "PTS": row["PTS"] / row["GP"], "FREQ": row.get("POSS_PCT"),
                "PPP": row["PTS"] / row["POSS"] if row.get("POSS") else None,
                "FGM_PER_GAME": row["FGM"] / row["GP"] if row.get("FGM") is not None else None,
                "FGA_PER_GAME": row["FGA"] / row["GP"] if row.get("FGA") is not None else None,
            } for row in rows if row["GP"])
        return combined

    def _load_league_player_stats(self, season: str, measure_type: str, *, season_segment: str = "",
                                 opponent_team_id: int = 0, starter_bench: str = "", per_mode: str = "PerGame") -> List[Dict[str, Any]]:
        season = _format_season(season)
        common_params = {
            "College": "",
            "Conference": "",
            "Country": "",
            "DateFrom": "",
            "DateTo": "",
            "Division": "",
            "DraftPick": "",
            "DraftYear": "",
            "GameScope": "",
            "GameSegment": "",
            "Height": "",
            "LastNGames": 0,
            "LeagueID": "00",
            "Location": "",
            "Month": 0,
            "OpponentTeamID": opponent_team_id,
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
            "StarterBench": starter_bench,
            "TeamID": 0,
            "VsConference": "",
            "VsDivision": "",
            "Weight": "",
        }
        started_at = time.time()
        print(f"[offense] league {measure_type.lower()} stats request start season={season} segment={season_segment or 'Full Season'}", flush=True)
        rows = self._get_nba_endpoint("leaguedashplayerstats", {**common_params, "MeasureType": measure_type})
        print(f"[offense] league {measure_type.lower()} stats request complete season={season} segment={season_segment or 'Full Season'} rows={len(rows)} in {time.time() - started_at:.1f}s", flush=True)
        return rows

    def _load_player_shooting_splits(self, season: str, player_id: int, *, season_segment: str = "") -> Dict[str, List[Dict[str, Any]]]:
        season = _format_season(season)
        started_at = time.time()
        print(f"[offense] player shooting splits request start season={season} segment={season_segment or 'Full Season'} player_id={player_id}", flush=True)
        datasets = self._get_nba_datasets(
            "playerdashboardbyshootingsplits",
            {**self._common_dashboard_params(season), "PlayerID": player_id, "MeasureType": "Base", "SeasonSegment": season_segment},
            timeout=OPTIONAL_NBA_STATS_HTTP_TIMEOUT_S,
        )
        print(f"[offense] player shooting splits request complete season={season} player_id={player_id} in {time.time() - started_at:.1f}s", flush=True)
        return datasets

    def _load_player_shot_snapshot_rows(self, season: str, player_name: str, preferred_team: str = "", *, season_segment: str = "") -> List[Dict[str, Any]]:
        season = _format_season(season)
        snapshot_path = Path(PLAYERSTYLES_SHOT_SNAPSHOT_PATH)
        if not snapshot_path.exists():
            raise RuntimeError(f"playerstyles shot snapshot not found at {snapshot_path}")
        payload = json.loads(snapshot_path.read_text(encoding="utf-8"))
        snapshot_season = _format_season(str(payload.get("season") or ""))
        if snapshot_season and snapshot_season != season:
            raise RuntimeError(f"playerstyles shot snapshot season mismatch ({snapshot_season} != {season})")
        if season_segment and str(payload.get("season_segment") or "") != season_segment:
            return []
        offense_rows = payload.get("offense")
        if not isinstance(offense_rows, list):
            raise RuntimeError("playerstyles shot snapshot is missing offense data")
        preferred_identity = _canonical_team_identity(preferred_team)
        matched_rows = []
        for row in offense_rows:
            if _names_match_loose(str(row.get("PLAYER_NAME") or ""), player_name):
                matched_rows.append(row)
        if preferred_identity:
            for row in matched_rows:
                row_team = str(row.get("TEAM_ABBREVIATION") or row.get("TEAM") or row.get("TEAM_NAME") or "")
                if row_team and _canonical_team_identity(row_team) == preferred_identity:
                    zones = row.get("zones")
                    return list(zones) if isinstance(zones, list) else []
        for row in matched_rows:
            zones = row.get("zones")
            if isinstance(zones, list):
                return list(zones)
        return []

    def _load_team_defense_shot_snapshot_rows(self, season: str, team_name: str) -> Tuple[Optional[int], List[Dict[str, Any]], List[Dict[str, Any]]]:
        season = _format_season(season)
        snapshot_path = Path(PLAYERSTYLES_SHOT_SNAPSHOT_PATH)
        if not snapshot_path.exists():
            raise RuntimeError(f"playerstyles shot snapshot not found at {snapshot_path}")
        payload = json.loads(snapshot_path.read_text(encoding="utf-8"))
        snapshot_season = _format_season(str(payload.get("season") or ""))
        if snapshot_season and snapshot_season != season:
            raise RuntimeError(f"playerstyles shot snapshot season mismatch ({snapshot_season} != {season})")
        if str(payload.get("season_segment") or "") != DEFENSE_STRUCTURED_SEASON_SEGMENT:
            raise RuntimeError("playerstyles shot snapshot segment mismatch")
        defense_rows = payload.get("defense")
        if not isinstance(defense_rows, list):
            raise RuntimeError("playerstyles shot snapshot is missing defense data")
        target = _canonical_team_identity(team_name)
        matched_row = None
        for row in defense_rows:
            if _canonical_team_identity(str(row.get("TEAM_NAME") or row.get("TEAM") or row.get("TEAM_ABBREVIATION") or "")) == target:
                matched_row = row
                break
        zones = list(matched_row.get("zones")) if isinstance(matched_row, dict) and isinstance(matched_row.get("zones"), list) else []
        try:
            team_id = int(matched_row.get("TEAM_ID")) if isinstance(matched_row, dict) and matched_row.get("TEAM_ID") not in (None, "") else None
        except Exception:
            team_id = None
        return team_id, zones, defense_rows

    def _format_team_allowed_shot_profile_from_snapshot(
        self,
        team_name: str,
        team_id: Optional[int],
        team_rows: List[Dict[str, Any]],
        team_zone_rows: List[Dict[str, Any]],
    ) -> str:
        mappings = [
            ("rim_shot_defense", ("Restricted Area",)),
            ("in_the_paint_shot_defense", ("In The Paint (Non-RA)",)),
            ("midrange_shot_defense", ("Mid-Range",)),
            ("corner_3_shot_defense", ("Left Corner 3", "Right Corner 3")),
            ("above_break_3_shot_defense", ("Above the Break 3",)),
        ]
        if not team_zone_rows:
            return ""
        target_team_id = team_id
        if target_team_id is None:
            target = _canonical_team_identity(team_name)
        parts = []
        for label, groups in mappings:
            ranked_entries = []
            for team_row in team_rows:
                team_row_id = team_row.get("TEAM_ID")
                try:
                    team_row_id = int(team_row_id) if team_row_id not in (None, "") else None
                except Exception:
                    team_row_id = None
                team_zones = team_row.get("zones") if isinstance(team_row, dict) else None
                combined_fga = 0.0
                combined_fgm = 0.0
                found = False
                for group in groups:
                    zone_row = self._find_group_value_row(team_zones or [], group)
                    if not zone_row:
                        continue
                    zone_fga = _safe_float(zone_row.get("FGA"))
                    zone_fgm = _safe_float(zone_row.get("FGM"))
                    zone_fg_pct = _safe_float(zone_row.get("FG_PCT"))
                    if zone_fga is None:
                        continue
                    if zone_fgm is None:
                        if zone_fg_pct is None:
                            continue
                        zone_fgm = zone_fga * zone_fg_pct
                    combined_fga += zone_fga
                    combined_fgm += zone_fgm
                    found = True
                if not found or combined_fga <= 0:
                    continue
                combined_fg_pct = combined_fgm / combined_fga
                ranked_entries.append((team_row_id, combined_fga, combined_fg_pct, team_row))
            ranked_entries.sort(key=lambda item: (item[1], item[2], item[0] or 0))
            rank_value = None
            previous_key = None
            current_rank = 0
            for index, (entry_team_id, zone_fga, zone_fg_pct, source_row) in enumerate(ranked_entries, start=1):
                current_key = (zone_fga, zone_fg_pct)
                if previous_key is None or current_key != previous_key:
                    current_rank = index
                    previous_key = current_key
                matched = False
                if target_team_id is not None and entry_team_id == target_team_id:
                    matched = True
                elif target_team_id is None and _canonical_team_identity(str(source_row.get("TEAM_NAME") or source_row.get("TEAM") or source_row.get("TEAM_ABBREVIATION") or "")) == target:
                    matched = True
                if matched:
                    rank_value = current_rank
                    break
            part = label
            if rank_value is not None:
                part = f"{label}_rank[{_format_rank_value(rank_value)}]"
            parts.append(part)
        return " | ".join(parts)

    def _load_player_synergy_rows(self, season: str) -> Dict[str, List[Dict[str, Any]]]:
        season = _format_season(season)
        snapshot_path = Path(PLAYERSTYLES_SYNERGY_SNAPSHOT_PATH)
        payload = json.loads(snapshot_path.read_text(encoding="utf-8")) if snapshot_path.exists() else {}
        snapshot_season = str(payload.get("season") or "")
        if snapshot_season != season:
            rows_by_play_type: Dict[str, List[Dict[str, Any]]] = {}
            for row in self._get_player_synergy_rows(season):
                play_type = str(row.get("PLAY_TYPE") or row.get("PLAYTYPE") or "")
                if play_type:
                    rows_by_play_type.setdefault(play_type, []).append(row)
            return rows_by_play_type
        started_at = time.time()
        print(f"[offense] playerstyles synergy snapshot load start season={season} path={snapshot_path}", flush=True)
        offense_rows = payload.get("offense")
        if not isinstance(offense_rows, dict):
            raise RuntimeError("playerstyles synergy snapshot is missing offense data")
        rows_by_play_type = {
            str(play_type): list(rows) if isinstance(rows, list) else []
            for play_type, rows in offense_rows.items()
        }
        total_rows = sum(len(rows) for rows in rows_by_play_type.values())
        print(f"[offense] playerstyles synergy snapshot load complete season={season} play_types={len(rows_by_play_type)} rows={total_rows} in {time.time() - started_at:.1f}s", flush=True)
        return rows_by_play_type

    def player_scoring_profile(
        self,
        player_name: str,
        season: str,
        preferred_team: str = "",
        player_rows: Optional[List[Dict[str, Any]]] = None,
        shared_base_rows: Optional[List[Dict[str, Any]]] = None,
        shared_synergy_rows: Optional[Dict[str, List[Dict[str, Any]]]] = None,
        base_scope: str = "Full Season",
    ) -> str:
        season = _format_season(season)
        endpoint_errors: List[str] = []
        try:
            player_id = self._find_player_id(player_name, season, player_rows=player_rows)
            if not player_id:
                return f"{player_name}: NBA stats lookup could not resolve the player name."
            base_rows = shared_base_rows if isinstance(shared_base_rows, list) else self._load_league_player_stats(
                season, "Base", season_segment=base_scope if base_scope != "Full Season" else ""
            )
        except Exception as exc:
            return f"{player_name}: NBA stats lookup failed ({exc})."
        base_row = self._select_player_stat_row(base_rows, player_id, preferred_team=preferred_team)
        if not base_row and base_scope != "Full Season":
            try:
                base_row = self._select_player_stat_row(
                    self._load_league_player_stats(season, "Base"), player_id, preferred_team=preferred_team
                )
                if base_row:
                    base_scope = "Full Season"
            except Exception as exc:
                endpoint_errors.append(f"full_season_base_fallback={exc}")
        if not base_row:
            return f"{player_name}: No season stat row returned for {season}."
        parts = [
            f"{player_name} {season} stats",
            f"team={base_row.get('TEAM_ABBREVIATION', 'N/A')}",
        ]
        shot_scope = "unavailable"
        shot_rows: List[Dict[str, Any]] = []
        try:
            shot_rows = self._load_player_shot_snapshot_rows(
                season, player_name, preferred_team=preferred_team,
                season_segment=OFFENSE_STRUCTURED_SEASON_SEGMENT,
            )
            if shot_rows:
                shot_scope = OFFENSE_STRUCTURED_SEASON_SEGMENT or "Full Season"
        except Exception as exc:
            endpoint_errors.append(f"shot_snapshot={exc}")
        if not shot_rows:
            try:
                shooting_datasets = self._load_player_shooting_splits(season, player_id)
                shot_rows = self._first_dataset(shooting_datasets, "ShotAreaPlayerDashboard")
                if shot_rows:
                    shot_scope = "Full Season"
            except Exception as exc:
                endpoint_errors.append(f"full_season_shooting_splits={exc}")
        try:
            shot_profile = self._format_player_shot_profile(
                shot_rows,
                _safe_float(base_row.get("GP")) if shot_scope == base_scope else None,
            )
            if shot_profile:
                parts.append("shot_zone_profile[" + shot_profile + "]")
            else:
                shot_scope = "unavailable"
        except Exception as exc:
            shot_scope = "unavailable"
            endpoint_errors.append(f"shot_zone_profile={exc}")
        play_types = ""
        try:
            synergy_rows = shared_synergy_rows if isinstance(shared_synergy_rows, dict) else self._load_player_synergy_rows(season)
            ftm_per_game = _safe_float(base_row.get("FTM")) if base_scope == "Full Season" else None
            if base_scope != "Full Season":
                try:
                    full_base_row = self._select_player_stat_row(
                        self._load_league_player_stats(season, "Base"), player_id, preferred_team=preferred_team
                    )
                    if full_base_row:
                        ftm_per_game = _safe_float(full_base_row.get("FTM"))
                except Exception as exc:
                    endpoint_errors.append(f"full_season_free_throws={exc}")
            play_types = self._format_player_play_types(
                synergy_rows,
                player_name,
                preferred_team=preferred_team,
                free_throws_points_per_game=ftm_per_game,
            )
            if play_types:
                parts.append("play_types[" + play_types + "]")
        except Exception as exc:
            endpoint_errors.append(f"synergy={exc}")
        if endpoint_errors:
            parts.append("endpoint_notes[" + " | ".join(endpoint_errors) + "]")
        return " | ".join(parts)


    def _team_opponent_zones_last_games(
        self, team_name: str, season: str, team_id: int, games: int = 15,
    ) -> str:
        rows, game_count = self._recent_opponent_zone_totals(team_name, season, team_id, games)
        return self._format_opponent_zone_volume(rows, game_count)

    def _opponent_zone_rows(self, season, team_id, **window):
        from playerstyles import fetch_team_defense_shot_location_rows

        def fetch_zones(team):
            rows = fetch_team_defense_shot_location_rows(
                season, team_id=team, per_mode="Totals", retries=1,
                timeout=min(8, OPTIONAL_NBA_STATS_HTTP_TIMEOUT_S), **window,
            )
            if not rows:
                raise RuntimeError("Empty NBA shot-zone response")
            return rows

        # For common last-N windows, share the league response across teams.
        for team in ([0, team_id] if window.get("last_games") else [team_id, 0]):
            key = self._cache_key("opponent-zones", dict(window, season=season, team=team, day=date.today()))
            try:
                teams = self._get_cached_payload(self._endpoint_cache, key, lambda: fetch_zones(team))
            except Exception:
                logger.warning("Zone request failed for team %s, window %s", team, window)
                continue
            zones = next((item["zones"] for item in teams if item["TEAM_ID"] == team_id), [])
            if zones:
                return zones
        raise RuntimeError("NBA shot zones unavailable for this window. Retry shot zones.")

    def _completed_team_games(self, season, team_id):
        team_games = _nba_rows_with_fallback(
            self, "teamgamelog", {"TeamID": team_id, "Season": season, "SeasonType": "Regular Season"},
        )
        return [game for game in team_games if game.get("WL") in {"W", "L"}]

    def _recent_opponent_zone_totals(self, team_name, season, team_id, games):
        team_games = self._completed_team_games(season, team_id)
        game_count = min(games, len(team_games))
        if game_count == 0:
            raise RuntimeError(f"No team games found for {team_name} in {season}")
        rows = self._opponent_zone_rows(season, team_id, last_games=games)
        if not rows:
            raise RuntimeError(f"No last-{games} opponent shot-zone data for {team_name}")
        return rows, game_count

    def _format_opponent_zone_volume(self, rows, game_count):
        zones = {
            str(row.get("GROUP_VALUE") or "").strip(): _safe_float(row.get("FGA")) or 0.0
            for row in rows
        }
        groups = [
            ("rim", ("Restricted Area",)),
            ("paint_non_ra", ("In The Paint (Non-RA)",)),
            ("midrange", ("Mid-Range",)),
            ("corner_3", ("Left Corner 3", "Right Corner 3")),
            ("above_break_3", ("Above the Break 3",)),
        ]
        total_fga = sum(sum(zones.get(group, 0.0) for group in members) for _, members in groups)
        if total_fga <= 0:
            raise RuntimeError("No opponent shot attempts in the selected games")
        return " | ".join(
            f"{label}_shot_defense[FGA_per_game={fga / game_count:.1f}, volume_share={100 * fga / total_fga:.1f}%]"
            for label, members in groups
            for fga in [sum(zones.get(group, 0.0) for group in members)]
        )

    def _team_opponent_zones_by_player_presence(
        self, team_name: str, season: str, team_id: int, player_name: str, presence: str,
    ) -> str:
        rows, game_count = self._presence_opponent_zone_totals(team_name, season, team_id, player_name, presence)
        return self._format_opponent_zone_volume(rows, game_count)

    def _presence_opponent_zone_totals(self, team_name, season, team_id, player_name, presence):
        date_ranges = self._presence_game_ranges(team_name, season, team_id, player_name, presence)
        zones: Dict[str, List[float]] = {}
        for date_from, date_to, _ in date_ranges:
            rows = self._opponent_zone_rows(
                season, team_id, date_from=date_from.strftime("%m/%d/%Y"), date_to=date_to.strftime("%m/%d/%Y"),
            )
            if not rows:
                raise RuntimeError(f"No opponent shot-zone data for {team_name} from {date_from:%Y-%m-%d} to {date_to:%Y-%m-%d}")
            for row in rows:
                zone = str(row.get("GROUP_VALUE") or "").strip()
                if zone:
                    counts = zones.setdefault(zone, [0.0, 0.0])
                    counts[0] += _safe_float(row.get("FGA")) or 0.0
                    counts[1] += _safe_float(row.get("FGM")) or 0.0
        return [
            {"GROUP_VALUE": zone, "FGA": attempts, "FGM": made}
            for zone, (attempts, made) in zones.items()
        ], sum(count for _, _, count in date_ranges)

    def _player_games_for_team(self, season, team_id, player_id):
        from nba_api.stats.static.teams import find_team_name_by_id

        abbreviation = find_team_name_by_id(team_id)["abbreviation"]
        player_games = self._get_nba_endpoint(
            "playergamelog", {"PlayerID": player_id, "Season": season, "SeasonType": "Regular Season"},
        )
        played = set()
        for row in player_games:
            game_id = row.get("Game_ID") or row.get("GAME_ID")
            minutes = str(row.get("MIN") or "").split(":")
            if not game_id or not any((_safe_float(part) or 0) > 0 for part in minutes):
                continue
            # Both teams share a game ID. MATCHUP starts with the player's own team.
            row_team_id = str(row.get("TEAM_ID") or "").strip()
            own_team = str(row.get("MATCHUP") or "").strip().upper().partition(" ")[0]
            if row_team_id == str(team_id) or (row_team_id in {"", "0"} and own_team == abbreviation):
                played.add(str(game_id))
        return played

    def _presence_game_ranges(self, team_name, season, team_id, player_name, presence):
        player_id = self._find_player_id(player_name, season)
        if player_id is None:
            raise ValueError(f"Player not found for {season}: {player_name}")
        team_games = self._completed_team_games(season, team_id)
        played_ids = self._player_games_for_team(season, team_id, player_id)
        if not team_games:
            raise RuntimeError(f"No team games found for {team_name} in {season}")
        dated_games = sorted(
            ((datetime.strptime(str(row.get("GAME_DATE")), "%b %d, %Y"), row) for row in team_games),
            key=lambda item: item[0],
        )
        previous_date = None
        ranges = []
        for game_date, game in dated_games:
            game_id = str(game.get("Game_ID") or game.get("GAME_ID"))
            if (game_id in played_ids) == (presence == "with"):
                if not ranges or ranges[-1][1] != previous_date:
                    ranges.append([game_date, game_date, 1])
                else:
                    ranges[-1][1] = game_date
                    ranges[-1][2] += 1
            previous_date = game_date
        if not ranges:
            raise RuntimeError("No games match the player selection")
        return ranges

    def _synergy_player_game_positions(
        self, season: str, team_id: int, player_name: str, presence: str,
    ) -> set[int]:
        latest_files = sorted(SYNERGY_DAILY_SNAPSHOT_DIR.glob(f"{season}_*.json"))
        if not latest_files:
            raise WindowUnavailable(f"No saved Synergy snapshots for {season}")
        latest = json.loads(latest_files[-1].read_text(encoding="utf-8"))
        current_gp = int(latest.get("team_gp", {}).get(str(team_id), 0))
        player_id = self._find_player_id(player_name, season)
        if player_id is None:
            raise WindowUnavailable(f"Player not found for {season}: {player_name}")
        team_games = self._completed_team_games(season, team_id)
        played_ids = self._player_games_for_team(season, team_id, player_id)
        ordered_team_games = sorted(
            team_games,
            key=lambda row: datetime.strptime(str(row.get("GAME_DATE")), "%b %d, %Y"),
        )
        if len(ordered_team_games) < current_gp:
            raise WindowUnavailable("Team game log has fewer games than the Synergy GP count")
        positions = set()
        for gp in range(1, current_gp + 1):
            game_id = str(ordered_team_games[gp - 1].get("Game_ID") or ordered_team_games[gp - 1].get("GAME_ID"))
            if (game_id in played_ids) == (presence == "with"):
                positions.add(gp)
        return positions

    def team_defense_profile(self, team_name: str, season: str, lineup: List[str], stat_query: str = "", *, shot_zone_player: str = "", shot_zone_presence: str = "all", synergy_scope: str = "season", synergy_player: str = "", synergy_presence: str = "all") -> str:
        season = _format_season(season)
        synergy_games = _recent_games_count(synergy_scope)
        shot_zone_games = _recent_games_count(shot_zone_presence)
        if synergy_games is not None and synergy_presence != "all":
            raise ValueError("Choose either recent games or a full-season Synergy player filter")
        endpoint_errors: List[str] = []
        try:
            team_target = _normalize_name(_canonical_team_name(team_name))
            team_id = self._find_team_id(team_name, season)
            if synergy_games is not None or synergy_presence != "all":
                if team_id is None:
                    raise WindowUnavailable(f"Team ID not found for {team_name}")
                selected_positions = (
                    self._synergy_player_game_positions(season, team_id, synergy_player, synergy_presence)
                    if synergy_presence != "all" else None
                )
                defense_synergy_rows = last_n_defense_comparison_rows(
                    season, team_id, games=synergy_games,
                    selected_game_positions=selected_positions,
                )
            advanced_rows = self._get_nba_endpoint(
                "leaguedashteamstats",
                {
                    "Conference": "",
                    "DateFrom": "",
                    "DateTo": "",
                    "Division": "",
                    "GameScope": "",
                    "GameSegment": "",
                    "LastNGames": 0,
                    "LeagueID": "00",
                    "Location": "",
                    "MeasureType": "Advanced",
                    "Month": 0,
                    "OpponentTeamID": 0,
                    "Outcome": "",
                    "PORound": 0,
                    "PaceAdjust": "N",
                    "PerMode": "PerGame",
                    "Period": 0,
                    "PlayerExperience": "",
                    "PlayerPosition": "",
                    "PlusMinus": "N",
                    "Rank": "N",
                    "Season": season,
                    "SeasonSegment": DEFENSE_STRUCTURED_SEASON_SEGMENT,
                    "SeasonType": "Regular Season",
                    "ShotClockRange": "",
                    "StarterBench": "",
                    "TeamID": 0,
                    "TwoWay": 0,
                    "VsConference": "",
                    "VsDivision": "",
                },
            )
            advanced_row = next(
                (row for row in advanced_rows if _normalize_name(str(row.get("TEAM_NAME", ""))) == team_target),
                None,
            )
            four_factor_rows = self._get_nba_endpoint(
                "leaguedashteamstats",
                {
                    "Conference": "",
                    "DateFrom": "",
                    "DateTo": "",
                    "Division": "",
                    "GameScope": "",
                    "GameSegment": "",
                    "LastNGames": 0,
                    "LeagueID": "00",
                    "Location": "",
                    "MeasureType": "Four Factors",
                    "Month": 0,
                    "OpponentTeamID": 0,
                    "Outcome": "",
                    "PORound": 0,
                    "PaceAdjust": "N",
                    "PerMode": "PerGame",
                    "Period": 0,
                    "PlayerExperience": "",
                    "PlayerPosition": "",
                    "PlusMinus": "N",
                    "Rank": "N",
                    "Season": season,
                    "SeasonSegment": DEFENSE_STRUCTURED_SEASON_SEGMENT,
                    "SeasonType": "Regular Season",
                    "ShotClockRange": "",
                    "StarterBench": "",
                    "TeamID": 0,
                    "TwoWay": 0,
                    "VsConference": "",
                    "VsDivision": "",
                },
            )
            four_factor_row = next(
                (row for row in four_factor_rows if _normalize_name(str(row.get("TEAM_NAME", ""))) == team_target),
                None,
            )
            opponent_rows = self._opponent_per_game_rows(season)
            opponent_row = next(
                (
                    row
                    for row in opponent_rows
                    if _canonical_team_identity(str(row.get("TEAM_NAME") or row.get("TEAM") or row.get("TEAM_ABBREVIATION") or "")) == team_target
                ),
                None,
            )
            shooting_datasets = {}
            snapshot_team_id = None
            snapshot_team_rows: List[Dict[str, Any]] = []
            snapshot_zone_rows: List[Dict[str, Any]] = []
            try:
                snapshot_team_id, snapshot_zone_rows, snapshot_team_rows = self._load_team_defense_shot_snapshot_rows(season, team_name)
            except Exception as exc:
                endpoint_errors.append(f"defense_shot_snapshot={exc}")
                if team_id:
                    shooting_datasets = self._get_nba_datasets(
                        "teamdashboardbyshootingsplits",
                        {
                            **self._common_dashboard_params(season),
                            "LeagueID": "",
                            "MeasureType": "Defense",
                            "TeamID": team_id,
                            "SeasonSegment": DEFENSE_STRUCTURED_SEASON_SEGMENT,
                        },
                    )
        except WindowUnavailable:
            raise
        except Exception as exc:
            if synergy_games is not None or synergy_presence != "all":
                raise RuntimeError(f"Filtered defensive Synergy data unavailable: {exc}") from exc
            return f"{team_name}: NBA team stats lookup failed ({exc})."
        if synergy_scope == "season" and synergy_presence == "all":
            try:
                defense_synergy_rows = self._get_team_defense_synergy_rows(season)
            except Exception as exc:
                defense_synergy_rows = []
                endpoint_errors.append(f"defense_synergy={exc}")
        if not advanced_row and not four_factor_row:
            if synergy_games is not None or synergy_presence != "all":
                raise RuntimeError(f"No team defense stats returned for {team_name} in {season}")
            return f"{team_name}: No team defense stats returned for {season}."
        parts = [
            f"{team_name} {season} defense",
            "rank_semantics[defense ranks: 1=best, 30=worst; Synergy play types use opponent FG% except free throws]",
        ]
        if advanced_row:
            def_rating_rank_value = self._competition_rank_for_team_stat(advanced_rows, team_name, "DEF_RATING")
            parts.append(
                f"defense_rating_rank[{_format_rank_value(def_rating_rank_value)}]"
                if def_rating_rank_value is not None
                else "defense_rating_rank=N/A"
            )
        if four_factor_row:
            opponent_tov_rank = self._competition_rank_for_team_stat(
                four_factor_rows, team_name, "OPP_TOV_PCT", higher_is_better=True
            )
            if opponent_tov_rank is not None:
                parts.append(f"opponent_turnover_pct_rank[{_format_rank_value(opponent_tov_rank)}]")
        free_throws_allowed_rank = None
        if opponent_row:
            free_throw_rank_key = None
            for candidate_key in ["FTA", "OPP_FTA"]:
                if _safe_float(opponent_row.get(candidate_key)) is not None:
                    free_throw_rank_key = candidate_key
                    break
            if free_throw_rank_key:
                free_throws_allowed_rank = self._competition_rank_for_team_stat(opponent_rows, team_name, free_throw_rank_key)
        if shot_zone_games is not None:
            if team_id is None:
                raise RuntimeError(f"Cannot find team ID for last-{shot_zone_games} opponent shot zones: {team_name}")
            try:
                allowed_profile = self._team_opponent_zones_last_games(team_name, season, team_id, games=shot_zone_games)
            except Exception as exc:
                raise RuntimeError(f"Last-{shot_zone_games} opponent shot zones unavailable: {exc}") from exc
        elif shot_zone_player and shot_zone_presence in {"with", "without"}:
            if team_id is None:
                raise RuntimeError(f"Cannot find team ID for filtered opponent shot zones: {team_name}")
            try:
                allowed_profile = self._team_opponent_zones_by_player_presence(
                    team_name, season, team_id, shot_zone_player, shot_zone_presence,
                )
            except Exception as exc:
                raise RuntimeError(f"Filtered opponent shot zones unavailable: {exc}") from exc
        else:
            allowed_profile = self._format_team_allowed_shot_profile_from_snapshot(
                team_name, snapshot_team_id or team_id, snapshot_team_rows, snapshot_zone_rows,
            )
            if not allowed_profile:
                allowed_profile = self._format_team_allowed_shot_profile(
                    self._first_dataset(shooting_datasets, "ShotAreaTeamDashboard"),
                    season, DEFENSE_STRUCTURED_SEASON_SEGMENT, team_id,
                )
        if allowed_profile:
            parts.append("allowed_shot_profile[" + allowed_profile + "]")
        defense_play_types = self._format_team_play_types(
            defense_synergy_rows,
            team_name,
            free_throws_allowed_rank=free_throws_allowed_rank,
        )
        if defense_play_types:
            parts.append("allowed_play_types[" + defense_play_types + "]")
        if lineup:
            parts.append(f"lineup={', '.join(lineup)}")
        if stat_query:
            parts.append(f"planner_focus={stat_query}")
        if shot_zone_presence == "all" and synergy_scope == "season":
            endpoint_errors.append(f"structured_stats_segment={DEFENSE_STRUCTURED_SEASON_SEGMENT or 'Full Season'}")
        if synergy_scope == "season" and synergy_presence == "all":
            endpoint_errors.append("allowed_play_types=season-wide synergy")
        if endpoint_errors:
            parts.append("endpoint_notes[" + " | ".join(endpoint_errors) + "]")
        return " | ".join(parts)


def _defense_source_bucket(result: Dict[str, Any]) -> int:
    haystack = _combined_source_text(result)
    if _is_junk_result(result):
        return 9
    if any(token in haystack for token in ["depth chart", "roster and stats", "season preview", "rankings, predictions, odds", "overreactions", "fantasy basketball"]):
        return 8
    if _is_reference_result(result) and not any(marker in haystack for marker in DEFENSE_SCHEME_MARKERS):
        return 7
    if _has_explicit_defense_scheme_language(result) and _is_diagnostic_defense_source(result):
        return 0
    if _has_explicit_defense_scheme_language(result):
        return 1
    if _is_diagnostic_defense_source(result):
        return 2
    if _is_reference_result(result):
        return 5
    return 3


def _source_debug_label(result: Dict[str, Any]) -> str:
    bucket = _defense_source_bucket(result)
    return {
        0: "scheme + diagnostic",
        1: "scheme",
        2: "diagnostic",
        3: "general defense source",
        5: "reference",
        7: "weak reference",
        8: "low-value",
        9: "junk",
    }.get(bucket, f"bucket {bucket}")


def _source_debug_bucket(result: Dict[str, Any]) -> int:
    return _defense_source_bucket(result)


def _has_explicit_defense_scheme_language(result: Dict[str, Any]) -> bool:
    haystack = _combined_source_text(result)
    explicit_markers = [
        "drop",
        "switch",
        "at the level",
        "coverage",
        "pick-and-roll defense",
        "pick and roll defense",
        "low man",
        "tag",
        "nail help",
        "x-out",
        "rear contest",
        "film",
        "film room",
        "coach quote",
        "press conference",
    ]
    return any(marker in haystack for marker in explicit_markers)


def _source_url_key(url: str) -> str:
    url = str(url or "").strip()
    if not url:
        return ""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return url
    tracking_params = {
        "fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "igshid",
        "srsltid", "twclid", "yclid", "gbraid", "wbraid", "_hsenc", "_hsmi",
    }
    query = [
        (name, value)
        for name, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if not name.lower().startswith("utm_") and name.lower() not in tracking_params
    ]
    path = parts.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit(("https", parts.netloc.lower(), path, urllib.parse.urlencode(sorted(query)), ""))


def _dedupe_sources(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    deduped = []
    for item in items:
        url = _source_url_key(item.get("url") or "")
        key = url or f"{item.get('title')}|{item.get('snippet')}"
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def _is_diagnostic_defense_source(result: Dict[str, Any]) -> bool:
    haystack = _combined_source_text(result)
    markers = [
        "strengths",
        "weaknesses",
        "flaws",
        "concerns",
        "consistency",
        "versatility",
        "how opponents are exploiting",
        "how opponents attack",
        "fix",
        "issues",
        "defensive issues",
    ]
    return any(marker in haystack for marker in markers)


def _select_sources(items: List[Dict[str, Any]], *, bucket_fn: Callable[[Dict[str, Any]], int], max_results: int) -> List[Dict[str, Any]]:
    kept = [item for item in _dedupe_sources(items) if not _is_junk_result(item)]

    def sort_key(item: Dict[str, Any]) -> Tuple[int, int, int]:
        return (
            bucket_fn(item),
            0 if _looks_current_season(item) else 1,
            0 if _looks_recent_style_window(item) else 1,
        )

    return sorted(kept, key=sort_key)[:max_results]


def _prepare_sources(items: List[Dict[str, Any]], *, bucket_fn: Callable[[Dict[str, Any]], int]) -> List[Dict[str, Any]]:
    _ = bucket_fn
    return [item for item in _dedupe_sources(items) if not _is_junk_result(item)]


def _format_final_sources_block(title: str, sources: List[Dict[str, Any]]) -> str:
    lines = [title]
    if not sources:
        lines.append("- No article search results found.")
        return "\n".join(lines)
    for idx, source in enumerate(sources, start=1):
        lines.append(
            f"ARTICLE {idx}\n"
            f"title: {source.get('title', 'Untitled')}\n"
            f"date: {source.get('published_date') or 'unknown date'}\n"
            f"url: {source.get('url') or 'unknown URL'}"
        )
    return "\n".join(lines)


def _serialize_source_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    serialized: List[Dict[str, Any]] = []
    for item in items:
        serialized.append(
            {
                "source": item.get("source", ""),
                "title": item.get("title", ""),
                "url": item.get("url", ""),
                "published_date": item.get("published_date", ""),
                "snippet": item.get("snippet", ""),
                "bucket": _source_debug_bucket(item),
                "label": _source_debug_label(item),
                "filter_reason": item.get("filter_reason", ""),
                "filter_detail": item.get("filter_detail", ""),
                "extraction_method": item.get("extraction_method", ""),
                "duplicate_of_url": item.get("duplicate_of_url", ""),
                "text_similarity": item.get("text_similarity"),
                "extracted_text": (
                    item.get("deep_text", "")
                    if item.get("filter_reason") in {
                        "near-duplicate extracted article text",
                        "semantic duplicate extracted article text",
                    } else ""
                ),
                "luna_assessment": item.get("luna_assessment") if isinstance(item.get("luna_assessment"), dict) else None,
            }
        )
    return serialized


def _source_identity_key(item: Dict[str, Any]) -> Tuple[str, str]:
    url = _source_url_key(item.get("url") or "")
    return (url, "") if url else ("", str(item.get("title") or "").strip().lower())


def _mark_filtered_sources(
    original: List[Dict[str, Any]],
    kept: List[Dict[str, Any]],
    reason: str,
) -> List[Dict[str, Any]]:
    kept_keys = {_source_identity_key(item) for item in kept if isinstance(item, dict)}
    filtered: List[Dict[str, Any]] = []
    for item in original:
        if not isinstance(item, dict):
            continue
        if _source_identity_key(item) in kept_keys:
            continue
        marked = dict(item)
        marked["filter_reason"] = reason
        if _is_podcast_directory(item):
            marked["filter_reason"] = "podcast directory or listening page; no full article or transcript"
        filtered.append(marked)
    return filtered


def _format_query_plan(label: str, queries: List[str]) -> str:
    return f"{label}=" + " || ".join(queries)


def _slugify(value: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "-" for ch in value.strip())
    collapsed = "-".join(part for part in cleaned.split("-") if part)
    return collapsed or "analysis"


def _load_saved_runs() -> List[Dict[str, Any]]:
    RUNS_DIR.mkdir(exist_ok=True)
    if not RUNS_JSON_PATH.exists():
        return []
    try:
        content = json.loads(RUNS_JSON_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return content if isinstance(content, list) else []


def _write_saved_runs(runs: List[Dict[str, Any]]) -> None:
    RUNS_DIR.mkdir(exist_ok=True)
    temporary_path = RUNS_DIR / f".runs-{uuid.uuid4().hex}.tmp"
    temporary_path.write_text(json.dumps(runs, indent=2), encoding="utf-8")
    temporary_path.replace(RUNS_JSON_PATH)


def _write_search_run(record: Dict[str, Any]) -> None:
    SEARCH_RUNS_DIR.mkdir(parents=True, exist_ok=True)
    path = SEARCH_RUNS_DIR / f"{record['run_id']}.json"
    temporary_path = path.with_suffix(".tmp")
    temporary_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary_path.replace(path)


def _write_offense_practice_run(record: Dict[str, Any]) -> None:
    OFFENSE_PRACTICE_RUNS_DIR.mkdir(parents=True, exist_ok=True)
    path = OFFENSE_PRACTICE_RUNS_DIR / f"{record['run_id']}.json"
    temporary_path = path.with_suffix(".tmp")
    temporary_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary_path.replace(path)


def _load_saved_defense_research_entries() -> List[Dict[str, Any]]:
    RUNS_DIR.mkdir(exist_ok=True)
    if not DEFENSE_RESEARCH_CACHE_PATH.exists():
        return []
    try:
        content = json.loads(DEFENSE_RESEARCH_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return content if isinstance(content, list) else []


def _write_saved_defense_research_entries(entries: List[Dict[str, Any]]) -> None:
    RUNS_DIR.mkdir(exist_ok=True)
    DEFENSE_RESEARCH_CACHE_PATH.write_text(json.dumps(entries, indent=2), encoding="utf-8")


def _upsert_saved_defense_research_entry(
    *,
    team: str,
    season: str,
    lane: Optional[int],
    cache_payload: Optional[Dict[str, Any]],
    saved_at: Optional[str] = None,
) -> None:
    if not isinstance(cache_payload, dict):
        return
    final_sources = _coerce_source_list(cache_payload.get("final_sources"))
    passed_sources = _coerce_source_list(cache_payload.get("passed_sources")) if isinstance(cache_payload.get("passed_sources"), list) else None
    luna_report = str(cache_payload.get("luna_report") or "").strip()
    if not final_sources or not luna_report:
        return
    target_team = _canonical_team_name(team or str(cache_payload.get("team") or ""))
    target_season = _format_season(season or str(cache_payload.get("season") or ""))
    target_lane = lane if lane in (1, 2, 3) else 1
    if not target_team or not target_season:
        return
    entries = _load_saved_defense_research_entries()
    preserved: List[Dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        entry_team = _canonical_team_name(str(entry.get("team") or ""))
        entry_season = _format_season(str(entry.get("season") or ""))
        entry_lane = int(entry.get("lane") or 0)
        if entry_team == target_team and entry_season == target_season and entry_lane == target_lane:
            continue
        preserved.append(entry)
    preserved.append(
        {
            "team": target_team,
            "season": target_season,
            "lane": target_lane,
            "saved_at": str(saved_at or time.strftime("%Y-%m-%d %H:%M:%S")),
            "source_cutoff": str(cache_payload.get("source_cutoff") or ""),
            "research_date": str(cache_payload.get("research_date") or ""),
            "research_format": str(cache_payload.get("research_format") or ""),
            "final_sources": final_sources,
            "passed_sources": passed_sources,
            "luna_report": luna_report,
        }
    )
    preserved.sort(key=lambda item: str(item.get("saved_at") or ""), reverse=True)
    _write_saved_defense_research_entries(preserved)


def _parse_saved_run_datetime(value: Any) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y%m%d%H%M%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _coerce_source_list(value: Any) -> List[Dict[str, Any]]:
    if not isinstance(value, list):
        return []
    items: List[Dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        items.append(
            {
                "source": str(item.get("source", "") or ""),
                "title": str(item.get("title", "") or ""),
                "url": str(item.get("url", "") or ""),
                "published_date": str(item.get("published_date", "") or ""),
                "snippet": str(item.get("snippet", "") or ""),
                "luna_assessment": item.get("luna_assessment") if isinstance(item.get("luna_assessment"), dict) else None,
            }
        )
    return items


def _blank_lane_steps() -> Dict[str, Dict[str, str]]:
    return {
        "1": {"research": "", "answer": ""},
        "2": {"research": "", "answer": ""},
        "3": {"research": "", "answer": ""},
        "4": {"research": "", "answer": ""},
    }


def _coerce_lane_steps(value: Any) -> Dict[str, Dict[str, str]]:
    steps = _blank_lane_steps()
    if not isinstance(value, dict):
        return steps
    for step in ("1", "2", "3", "4"):
        raw_step = value.get(step)
        if not isinstance(raw_step, dict):
            continue
        steps[step] = {
            "research": str(raw_step.get("research", "") or ""),
            "answer": str(raw_step.get("answer", "") or ""),
        }
    return steps


def _coerce_lane_checkpoint(value: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(value, dict):
        return None
    workflow_version = int(value.get("workflow_version") or 1)
    last_completed_step = int(value.get("last_completed_step") or 0)
    if last_completed_step < 0:
        last_completed_step = 0
    last_completed_step = min(last_completed_step, 4)
    return {
        "workflow_version": workflow_version,
        "last_completed_step": last_completed_step,
        "steps": _coerce_lane_steps(value.get("steps")),
        "source_debug": value.get("source_debug") if isinstance(value.get("source_debug"), dict) else None,
        "defense_research_cache": value.get("defense_research_cache") if isinstance(value.get("defense_research_cache"), dict) else None,
        "updated_at": str(value.get("updated_at") or ""),
    }


def _offense_lineup_key(players: List[str]) -> Tuple[str, ...]:
    return tuple(sorted(
        re.sub(r"\s+", " ", _offensive_player_name_and_note(player)[0]).strip().casefold()
        for player in players
    ))


def _find_saved_offense_profiles(players: List[str], current_group_id: Optional[str]) -> Optional[Dict[str, str]]:
    target_key = _offense_lineup_key(players)
    if not target_key or not all(target_key):
        return None
    with SAVED_RUNS_LOCK:
        runs = _load_saved_runs()
    for run in sorted(runs, key=lambda item: str(item.get("saved_at") or ""), reverse=True):
        if run.get("group_id") == current_group_id:
            continue
        if _offense_lineup_key(run.get("offensive_players") or []) != target_key:
            continue
        for lane in sorted(run.get("lanes") or [], key=lambda item: str(item.get("saved_at") or ""), reverse=True):
            checkpoint = _coerce_lane_checkpoint(lane.get("checkpoint"))
            if not checkpoint or checkpoint["workflow_version"] != 4 or checkpoint["last_completed_step"] < 1:
                continue
            answer = checkpoint["steps"]["1"]["answer"].strip()
            if answer:
                return {"answer": answer, "saved_at": str(lane.get("saved_at") or run.get("saved_at") or "")}
    return None


def _find_saved_lane_entry(run_group_id: Optional[str], lane: Optional[int]) -> Optional[Dict[str, Any]]:
    if not run_group_id:
        return None
    lane_number = lane if lane in (1, 2, 3) else 1
    for run in _load_saved_runs():
        if str(run.get("group_id") or "") != str(run_group_id):
            continue
        for lane_entry in run.get("lanes", []):
            if not isinstance(lane_entry, dict):
                continue
            if int(lane_entry.get("lane") or 0) == lane_number:
                return lane_entry
    return None


def _is_rate_limit_error(exc: Exception) -> bool:
    message = str(exc or "").lower()
    return "429" in message or "too many requests" in message or "rate limit" in message


class ArticleRateLimitError(RuntimeError):
    def __init__(self, message: str, *, retry_after_s: float = 0.0):
        super().__init__(message)
        self.retry_after_s = retry_after_s


class AnalysisSourceError(RuntimeError):
    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category


class ArticleTransientError(RuntimeError):
    pass


def _is_retryable_model_error(exc: Exception) -> bool:
    source = exc.__cause__ if isinstance(exc, AnalysisSourceError) else exc
    if isinstance(source, urllib.error.HTTPError):
        return source.code not in {400, 401, 403, 404}
    return True


def _retry_until_deadline(
    operation: Callable[[], Any],
    *,
    deadline_s: int,
    label: str,
    rate_limit_reason: str,
    retryable: Callable[[Exception], bool],
    max_retries: int,
    cancel_check: Optional[Callable[[], bool]] = None,
    progress_log: Optional[Callable[[str], None]] = None,
) -> Any:
    started_at = time.monotonic()
    attempts = 0
    last_error: Optional[Exception] = None
    rate_limit_seen = False

    def failure_message(exc: Exception, elapsed: float) -> str:
        rate_limited = isinstance(exc, ArticleRateLimitError) or _is_rate_limit_error(exc)
        reason = rate_limit_reason if rate_limited else str(exc)
        if rate_limit_seen and not rate_limited:
            reason += "; rate limiting also occurred during retries"
        retries = max(0, attempts - 1)
        return f"{label} failed after {attempts} attempts ({retries} retries) and {elapsed:.1f}s: {reason}"

    while True:
        if cancel_check and cancel_check():
            raise RuntimeError("Article search cancelled.")
        elapsed = time.monotonic() - started_at
        if last_error is not None and elapsed >= deadline_s:
            raise RuntimeError(failure_message(last_error, elapsed)) from last_error
        attempts += 1
        try:
            return operation()
        except Exception as exc:
            if not retryable(exc):
                raise
            last_error = exc
            elapsed = time.monotonic() - started_at
            rate_limited = isinstance(exc, ArticleRateLimitError) or _is_rate_limit_error(exc)
            rate_limit_seen = rate_limit_seen or rate_limited
            if elapsed >= deadline_s or attempts > max_retries:
                raise RuntimeError(failure_message(exc, elapsed)) from exc
            delay = min(30.0, 2.0 ** min(attempts, 4) + random.uniform(0, 0.5))
            retry_after = getattr(exc, "retry_after_s", 0.0)
            if isinstance(exc, urllib.error.HTTPError):
                retry_after = exc.headers.get("Retry-After", "0") if exc.headers else "0"
            try:
                delay = max(delay, float(retry_after))
            except (TypeError, ValueError):
                pass
            delay = min(delay, deadline_s - elapsed)
            if progress_log:
                cause = rate_limit_reason if rate_limited else str(exc)
                progress_log(f"{label} retry {attempts} in {delay:.1f}s | reason={cause}")
            sleep_until = time.monotonic() + delay
            while time.monotonic() < sleep_until:
                if cancel_check and cancel_check():
                    raise RuntimeError("Article search cancelled.")
                time.sleep(max(0.0, min(0.25, sleep_until - time.monotonic())))


def _find_saved_defense_research(team: str, season: str, lane: Optional[int]) -> Optional[Dict[str, Any]]:
    target_team = _canonical_team_name(team)
    target_season = _format_season(season)
    target_lane = lane if lane in (1, 2, 3) else 1
    matches: List[Dict[str, Any]] = []
    for entry in _load_saved_defense_research_entries():
        if not isinstance(entry, dict):
            continue
        if entry.get("source_cutoff") != DEFENSE_SOURCE_CUTOFF.isoformat():
            continue
        if entry.get("research_date") != _defense_research_date().isoformat():
            continue
        if entry.get("research_format") != DEFENSE_RESEARCH_FORMAT:
            continue
        entry_team = _canonical_team_name(str(entry.get("team") or ""))
        entry_season = _format_season(str(entry.get("season") or ""))
        if entry_team != target_team or entry_season != target_season:
            continue
        if int(entry.get("lane") or 0) != target_lane:
            continue
        final_sources = _coerce_source_list(entry.get("final_sources"))
        passed_sources = _coerce_source_list(entry.get("passed_sources")) if isinstance(entry.get("passed_sources"), list) else None
        luna_report = str(entry.get("luna_report") or "").strip()
        if not final_sources or not luna_report:
            continue
        matches.append(
            {
                "saved_at": str(entry.get("saved_at") or ""),
                "team": entry_team,
                "season": entry_season,
                "lane": target_lane,
                "final_sources": final_sources,
                "passed_sources": passed_sources,
                "luna_report": luna_report,
            }
        )
    for run in _load_saved_runs():
        lanes = run.get("lanes")
        if not isinstance(lanes, list):
            continue
        for lane_entry in lanes:
            if not isinstance(lane_entry, dict):
                continue
            if int(lane_entry.get("lane") or 0) != target_lane:
                continue
            cached = lane_entry.get("defense_research_cache")
            if not isinstance(cached, dict):
                continue
            if cached.get("source_cutoff") != DEFENSE_SOURCE_CUTOFF.isoformat():
                continue
            if cached.get("research_date") != _defense_research_date().isoformat():
                continue
            if cached.get("research_format") != DEFENSE_RESEARCH_FORMAT:
                continue
            run_team = _canonical_team_name(str(run.get("defensive_team") or cached.get("team") or ""))
            run_season = _format_season(str(run.get("season") or cached.get("season") or ""))
            if run_team != target_team or run_season != target_season:
                continue
            final_sources = _coerce_source_list(cached.get("final_sources"))
            passed_sources = _coerce_source_list(cached.get("passed_sources")) if isinstance(cached.get("passed_sources"), list) else None
            luna_report = str(cached.get("luna_report") or "").strip()
            if not final_sources or not luna_report:
                continue
            matches.append(
                {
                    "saved_at": str(lane_entry.get("saved_at") or run.get("saved_at") or ""),
                    "team": run_team,
                    "season": run_season,
                    "lane": target_lane,
                    "final_sources": final_sources,
                    "passed_sources": passed_sources,
                    "luna_report": luna_report,
                }
            )
    if not matches:
        return None
    matches.sort(key=lambda item: item.get("saved_at", ""), reverse=True)
    return matches[0]


def _upsert_saved_group(
    *,
    run_group_id: str,
    lane: Optional[int],
    offensive_players: List[str],
    offensive_team: str,
    defensive_team: str,
    season: str,
    defensive_lineup: List[str],
    defensive_bench: List[str],
    shot_zone_player: str = "",
    shot_zone_presence: str = "all",
    synergy_scope: str = "season",
    synergy_player: str = "",
    synergy_presence: str = "all",
    coach_context: str,
    injuries: List[str],
    model: str,
    reasoning_effort: str,
    final_ranking: str,
    defense_research_cache: Optional[Dict[str, Any]] = None,
    lane_checkpoint: Optional[Dict[str, Any]] = None,
    lane_error: str = "",
) -> None:
    runs = _load_saved_runs()
    lane_number = lane if lane in (1, 2, 3) else 1
    existing_group = next((item for item in runs if item.get("group_id") == run_group_id), None)

    if not existing_group:
        existing_group = {
            "group_id": run_group_id,
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "offensive_players": offensive_players,
            "offensive_team": offensive_team,
            "defensive_team": defensive_team,
            "season": season,
            "defensive_lineup": defensive_lineup,
            "defensive_bench": defensive_bench,
            "shot_zone_player": shot_zone_player,
            "shot_zone_presence": shot_zone_presence,
            "synergy_scope": synergy_scope,
            "synergy_player": synergy_player,
            "synergy_presence": synergy_presence,
            "coach_context": coach_context,
            "injuries": injuries,
            "lanes": [],
        }
        runs.append(existing_group)

    existing_group["saved_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    existing_group["offensive_players"] = offensive_players
    existing_group["offensive_team"] = offensive_team
    existing_group["defensive_team"] = defensive_team
    existing_group["season"] = season
    existing_group["defensive_lineup"] = defensive_lineup
    existing_group["defensive_bench"] = defensive_bench
    existing_group["shot_zone_player"] = shot_zone_player
    existing_group["shot_zone_presence"] = shot_zone_presence
    existing_group["synergy_scope"] = synergy_scope
    existing_group["synergy_player"] = synergy_player
    existing_group["synergy_presence"] = synergy_presence
    existing_group["coach_context"] = coach_context
    existing_group["injuries"] = injuries
    lanes = [item for item in existing_group.get("lanes", []) if item.get("lane") != lane_number]
    lane_entry = {
        "lane": lane_number,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "model": model,
        "reasoning_effort": reasoning_effort,
        "final_ranking": final_ranking,
    }
    if defense_research_cache:
        lane_entry["defense_research_cache"] = defense_research_cache
    if lane_checkpoint:
        lane_entry["checkpoint"] = lane_checkpoint
    if lane_error.strip():
        lane_entry["error_message"] = lane_error.strip()
    lanes.append(lane_entry)
    existing_group["lanes"] = sorted(lanes, key=lambda item: item.get("lane", 99))
    _write_saved_runs(runs)
    _upsert_saved_defense_research_entry(
        team=defensive_team,
        season=season,
        lane=lane_number,
        cache_payload=defense_research_cache,
        saved_at=lane_entry.get("saved_at"),
    )


def _load_matchup_archives() -> List[Dict[str, Any]]:
    matches = []
    for path in MATCHUP_ARCHIVE_DIR.glob("*.json"):
        try:
            match = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(match, dict) and match.get("kind") == "matchup_tables":
                matches.append(match)
        except (OSError, ValueError):
            logger.warning("Could not read matchup archive %s", path.name)
    return matches


def rebuild_runs_index() -> None:
    RUNS_DIR.mkdir(exist_ok=True)
    runs = _load_saved_runs() + _load_matchup_archives()
    cards_html = ""

    for run in sorted(runs, key=lambda item: item.get("saved_at", ""), reverse=True):
        search_terms = []
        for value in run.get("offensive_players", []):
            search_terms.append(str(value or ""))
        for value in run.get("defensive_lineup", []):
            search_terms.append(str(value or ""))
        for value in run.get("defensive_bench", []):
            search_terms.append(str(value or ""))
        search_terms.append(str(run.get("offensive_team", "") or ""))
        search_terms.append(str(run.get("defensive_team", "") or ""))
        search_terms.append(str(run.get("coach_context", "") or ""))
        for value in run.get("injuries", []):
            search_terms.append(str(value or ""))
        search_blob = html.escape(" ".join(search_terms).lower())
        players = "".join(f"<li>{html.escape(player)}</li>" for player in run.get("offensive_players", []))
        lineup = "".join(f"<li>{html.escape(player)}</li>" for player in run.get("defensive_lineup", []))
        bench = "".join(f"<li>{html.escape(player)}</li>" for player in run.get("defensive_bench", []))
        coach = html.escape(run.get("coach_context", "").strip() or "Not provided")
        injuries = run.get("injuries", [])
        injuries_html = "".join(f"<li>{html.escape(item)}</li>" for item in injuries) if injuries else "<li>None</li>"
        offensive_players_text = ", ".join(run.get("offensive_players", [])) or "None"
        title = f"Offensive players {offensive_players_text} vs {run.get('defensive_team', 'Unknown Team')}"
        prefill_payload = {
            "offensive_team": run.get("offensive_team", ""),
            "offensive_players": run.get("offensive_players", []),
            "offensive_bench": run.get("offensive_bench", []),
            "defensive_team": run.get("defensive_team", ""),
            "defensive_lineup": run.get("defensive_lineup", []),
            "defensive_bench": run.get("defensive_bench", []),
            "shot_zone_player": run.get("shot_zone_player", ""),
            "shot_zone_presence": run.get("shot_zone_presence", "all"),
            "synergy_scope": run.get("synergy_scope", "season"),
            "synergy_player": run.get("synergy_player", ""),
            "synergy_presence": run.get("synergy_presence", "all"),
            "coach_context": run.get("coach_context", ""),
            "injuries": run.get("injuries", []),
            "season": run.get("season", ""),
        }
        is_matchup = run.get("kind") == "matchup_tables"
        if is_matchup:
            prefill_payload["matchup_archive_id"] = run["group_id"]
        prefill_json = html.escape(json.dumps(prefill_payload, ensure_ascii=False), quote=True)
        open_label = "Open saved tables" if is_matchup else "Use in analyzer"
        details_class = "run-body matchup-archive" if is_matchup else "run-body"
        entry_label = "Matchup tables" if is_matchup else "Analysis"

        lane_sections = ""
        banned_over_players = _banned_over_players(run.get("offensive_players", []))
        ban_banner = (
            f'<div class="over-ban-warning">BANNED FROM OVERS: {html.escape(", ".join(banned_over_players))}</div>'
            if banned_over_players else ""
        )
        for lane in sorted(run.get("lanes", []), key=lambda item: item.get("lane", 99)):
            lane_model = html.escape(str(lane.get("model", "")).strip() or "Unknown model")
            lane_reasoning = html.escape(str(lane.get("reasoning_effort", "")).strip() or "unknown")
            lane_checkpoint = _coerce_lane_checkpoint(lane.get("checkpoint"))
            lane_error = str(lane.get("error_message", "") or "").strip()
            lane_ranking = str(lane.get("final_ranking", "") or "").strip()
            if not lane_ranking and lane_checkpoint and lane_checkpoint.get("last_completed_step"):
                saved_step = int(lane_checkpoint.get("last_completed_step") or 0)
                if lane_checkpoint.get("workflow_version") == 4:
                    if saved_step >= 3:
                        lane_ranking = lane_checkpoint["steps"]["3"]["answer"]
                    else:
                        lane_ranking = f"Paused after Step {saved_step}. Resume available from Step {saved_step + 1}."
                else:
                    lane_ranking = f"Paused after Step {saved_step} in an earlier workflow. Resume starts the current three-step workflow."
                if lane_error:
                    lane_ranking += f"\nLast error: {lane_error}"
            lane_sections += f"""
            <section class="lane-card">
              <h3>Lane {lane.get("lane", "?")}</h3>
              <p class="lane-time">Saved {html.escape(lane.get("saved_at", ""))}</p>
              <p class="subtle">{lane_model} | {lane_reasoning} thinking</p>
              <pre>{html.escape(lane_ranking or "No ranking saved.")}</pre>
              {ban_banner if lane.get("final_ranking") else ""}
            </section>
            """

        cards_html += f"""
        <details class="run-card" data-search="{search_blob}" data-prefill="{prefill_json}">
          <summary>
            <p class="eyebrow">{entry_label} · Saved {html.escape(run.get("saved_at", ""))}</p>
            <h2>{html.escape(title)}</h2>
          </summary>
          <div class="{details_class}">
            <div class="run-toolbar">
              <button class="button-muted" type="button" onclick="loadRunIntoAnalyzer(this)">{open_label}</button>
              <button class="delete-button" type="button" onclick="deleteRun('{html.escape(run.get("group_id", ""))}')">Delete archive</button>
            </div>
            <div class="run-grid legacy-archive-details">
              <section>
                <h3>Offensive Players</h3>
                <ul>{players or "<li>None</li>"}</ul>
              </section>
              <section>
                <h3>Defensive Lineup</h3>
                <ul>{lineup or "<li>None</li>"}</ul>
              </section>
              <section>
                <h3>Bench Defensive Players</h3>
                <ul>{bench or "<li>None</li>"}</ul>
              </section>
              <section>
                <h3>Coach</h3>
                <p>{coach}</p>
              </section>
              <section>
                <h3>Injuries</h3>
                <ul>{injuries_html}</ul>
              </section>
            </div>
            <section class="preview legacy-archive-details">
              <h3>Lane Rankings</h3>
              <div class="lane-grid">{lane_sections or '<section class="lane-card"><pre>No lane results saved.</pre></section>'}</div>
            </section>
          </div>
        </details>
        """

    if not cards_html:
        cards_html = """
        <section class="empty-card">
          <h2>No saved runs yet</h2>
          <p class="sub">Run an analysis and the completed lanes will show up here automatically.</p>
        </section>
        """

    index_html = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>NBA Sequential Chat Archive</title>
    <style>
      :root {{
        color-scheme: light;
        --ink: #14213d;
        --soft: #5a6478;
        --paper: #f8f4ec;
        --card: rgba(255, 252, 246, 0.94);
        --line: rgba(20, 33, 61, 0.12);
        --accent: #c96d24;
      }}
      * {{ box-sizing: border-box; }}
      body {{
        margin: 0;
        min-height: 100vh;
        background: radial-gradient(circle at top left, rgba(201, 109, 36, 0.18), transparent 24%), linear-gradient(180deg, #f6efe2 0%, #efe6d7 100%);
        color: var(--ink);
        font: 500 16px/1.6 Arial, sans-serif;
      }}
      main {{ width: min(1120px, calc(100% - 32px)); margin: 0 auto; padding: 32px 0 56px; }}
      .hero {{ margin-bottom: 20px; }}
      .eyebrow {{ text-transform: uppercase; letter-spacing: 0.08em; color: var(--accent); font-size: 0.78rem; }}
      h1, h2, h3, p {{ margin: 0; }}
      .sub {{ color: var(--soft); max-width: 70ch; }}
      .archive {{ display: grid; gap: 18px; }}
      .matchup-archive .legacy-archive-details {{ display: none; }}
      .toolbar {{
        display: flex;
        align-items: center;
        gap: 12px;
        margin: 18px 0 22px;
        flex-wrap: wrap;
      }}
      .bulk-actions {{
        display: flex;
        align-items: center;
        gap: 10px;
        flex-wrap: wrap;
        width: 100%;
      }}
      .search {{
        flex: 1 1 320px;
        min-width: 220px;
        border: 1px solid var(--line);
        border-radius: 999px;
        padding: 12px 16px;
        background: rgba(255, 255, 255, 0.8);
        color: var(--ink);
        font: inherit;
      }}
      .search:focus {{
        outline: 2px solid rgba(201, 109, 36, 0.24);
        outline-offset: 2px;
      }}
      .date-input {{
        border: 1px solid var(--line);
        border-radius: 999px;
        padding: 11px 15px;
        background: rgba(255, 255, 255, 0.8);
        color: var(--ink);
        font: inherit;
      }}
      .search-status {{ color: var(--soft); font-size: 0.92rem; }}
      .run-card, .empty-card {{
        background: var(--card);
        border: 1px solid var(--line);
        border-radius: 24px;
        padding: 24px;
      }}
      .run-card summary {{ list-style: none; cursor: pointer; }}
      .run-card summary::-webkit-details-marker {{ display: none; }}
      .defensive-anchor-note {{ margin: 6px 0 0; color: #175bb5; font-size: 1.15rem; font-weight: 700; line-height: 1.35; }}
      .run-body {{ margin-top: 18px; padding-top: 18px; border-top: 1px solid var(--line); }}
      .run-toolbar {{ display: flex; justify-content: flex-end; gap: 10px; flex-wrap: wrap; margin-bottom: 16px; }}
      .run-grid, .lane-grid {{ display: grid; gap: 16px; }}
      .run-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
      .lane-grid {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }}
      .run-grid section, .lane-card {{
        background: rgba(255,255,255,0.55);
        border: 1px solid var(--line);
        border-radius: 18px;
        padding: 16px;
      }}
      .lane-time, .subtle {{ color: var(--soft); font-size: 0.9rem; }}
      ul {{ margin: 8px 0 0; padding-left: 18px; }}
      pre {{ white-space: pre-wrap; word-break: break-word; margin: 10px 0 0; }}
      .over-ban-warning {{ margin-top: 24px; padding: 18px; border: 3px solid #b91c1c; border-radius: 12px; background: #fff0f0; color: #b91c1c; font-size: clamp(1.5rem, 3vw, 2.25rem); font-weight: 900; line-height: 1.2; text-transform: uppercase; }}
      button {{
        border: 0;
        border-radius: 999px;
        padding: 12px 18px;
        background: var(--accent);
        color: white;
        font-weight: 700;
        cursor: pointer;
      }}
      .button-muted {{
        background: rgba(20, 33, 61, 0.82);
      }}
      .button-danger {{
        background: #ab3b2f;
      }}
      @media (max-width: 960px) {{
        .run-grid, .lane-grid {{ grid-template-columns: 1fr; }}
      }}
    </style>
  </head>
  <body>
    <main>
      <section class="hero">
        <p class="eyebrow">Private Archive</p>
        <h1>Saved NBA Sequential Chat Runs</h1>
        <p class="sub">Matchup tables save here automatically. Open an entry to restore its scoring profiles, defensive rankings, and saved chart selections.</p>
      </section>
      <section class="toolbar">
        <input id="archive-search" class="search" type="search" placeholder="Search player, lineup, team, injury..." autocomplete="off" />
        <p id="search-status" class="search-status"></p>
        <div class="bulk-actions">
          <input id="delete-before-date" class="date-input" type="date" />
          <button class="button-muted" type="button" onclick="deleteBeforeDate()">Delete Before Date</button>
          <button class="button-danger" type="button" onclick="deleteAllRuns()">Delete All Archives</button>
        </div>
      </section>
      <section class="archive">
        {cards_html}
      </section>
    </main>
    <script src="/chat-ui/defensive-anchors.js?v=1"></script>
    <script>
      for (const card of document.querySelectorAll('.run-card')) {{
        addDefensiveAnchorNote(card.querySelector('summary'), JSON.parse(card.dataset.prefill))
      }}

      function loadRunIntoAnalyzer(button) {{
        const card = button.closest('.run-card');
        if (!card) return;
        let payload;
        try {{
          payload = JSON.parse(card.dataset.prefill || '{{}}');
        }} catch (_) {{
          alert('Could not load this saved analysis.');
          return;
        }}
        if (window.parent !== window) {{
          window.parent.postMessage({{ type: 'nba-archive-prefill', payload }}, window.location.origin);
        }} else {{
          sessionStorage.setItem('nba-archive-prefill', JSON.stringify(payload));
          window.location.assign('/');
        }}
      }}

      function applyArchiveSearch() {{
        const input = document.getElementById('archive-search');
        const status = document.getElementById('search-status');
        const query = (input?.value || '').trim().toLowerCase();
        const cards = Array.from(document.querySelectorAll('.run-card'));
        let visibleCount = 0;
        for (const card of cards) {{
          const haystack = (card.dataset.search || '').toLowerCase();
          const matches = !query || haystack.includes(query);
          card.hidden = !matches;
          if (matches) visibleCount += 1;
        }}
        if (!status) return;
        if (!cards.length) {{
          status.textContent = '';
        }} else if (!query) {{
          status.textContent = `${{visibleCount}} archives`;
        }} else if (visibleCount === 1) {{
          status.textContent = `1 archive match`;
        }} else {{
          status.textContent = `${{visibleCount}} archive matches`;
        }}
      }}

      async function deleteRun(groupId) {{
        if (!confirm('Delete this saved analysis?')) return;
        const response = await fetch(`/archive/delete/${{encodeURIComponent(groupId)}}`, {{ method: 'POST' }});
        if (!response.ok) {{
          alert('Could not delete the saved analysis.');
          return;
        }}
        window.location.reload();
      }}

      async function deleteAllRuns() {{
        if (!confirm('Delete all saved archives?')) return;
        const response = await fetch('/archive/delete-all', {{ method: 'POST' }});
        if (!response.ok) {{
          alert('Could not delete all archives.');
          return;
        }}
        window.location.reload();
      }}

      async function deleteBeforeDate() {{
        const input = document.getElementById('delete-before-date');
        const beforeDate = (input?.value || '').trim();
        if (!beforeDate) {{
          alert('Choose a date first.');
          return;
        }}
        if (!confirm(`Delete all archives saved before ${{beforeDate}}?`)) return;
        const response = await fetch('/archive/delete-before', {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{ before_date: beforeDate }})
        }});
        if (!response.ok) {{
          alert('Could not delete archives before that date.');
          return;
        }}
        window.location.reload();
      }}

      document.getElementById('archive-search')?.addEventListener('input', applyArchiveSearch);
      applyArchiveSearch();
    </script>
  </body>
</html>
"""
    temporary = RUNS_INDEX_PATH.with_name(f".archive-{uuid.uuid4().hex}.tmp")
    temporary.write_text(index_html, encoding="utf-8")
    temporary.replace(RUNS_INDEX_PATH)


def save_analysis(
    *,
    run_group_id: Optional[str],
    run_lane: Optional[int],
    offensive_players: List[str],
    offensive_team: str,
    defensive_team: str,
    season: str,
    defensive_lineup: List[str],
    defensive_bench: List[str],
    shot_zone_player: str = "",
    shot_zone_presence: str = "all",
    synergy_scope: str = "season",
    synergy_player: str = "",
    synergy_presence: str = "all",
    coach_context: str,
    injuries: List[str],
    model: str,
    reasoning_effort: str,
    final_ranking: str,
    defense_research_cache: Optional[Dict[str, Any]] = None,
    lane_checkpoint: Optional[Dict[str, Any]] = None,
    lane_error: str = "",
) -> None:
    group_id = run_group_id or f"{time.strftime('%Y%m%d%H%M%S')}-{_slugify(defensive_team)}"
    with SAVED_RUNS_LOCK:
        _upsert_saved_group(
            run_group_id=group_id,
            lane=run_lane,
            offensive_players=offensive_players,
            offensive_team=offensive_team,
            defensive_team=defensive_team,
            season=season,
            defensive_lineup=defensive_lineup,
            defensive_bench=defensive_bench,
            shot_zone_player=shot_zone_player,
            shot_zone_presence=shot_zone_presence,
            synergy_scope=synergy_scope,
            synergy_player=synergy_player,
            synergy_presence=synergy_presence,
            coach_context=coach_context,
            injuries=injuries,
            model=model,
            reasoning_effort=reasoning_effort,
            final_ranking=final_ranking,
            defense_research_cache=defense_research_cache,
            lane_checkpoint=lane_checkpoint,
            lane_error=lane_error,
        )
        rebuild_runs_index()


def save_lane_checkpoint(
    *,
    run_group_id: Optional[str],
    run_lane: Optional[int],
    offensive_players: List[str],
    offensive_team: str,
    defensive_team: str,
    season: str,
    defensive_lineup: List[str],
    defensive_bench: List[str],
    shot_zone_player: str = "",
    shot_zone_presence: str = "all",
    synergy_scope: str = "season",
    synergy_player: str = "",
    synergy_presence: str = "all",
    coach_context: str,
    injuries: List[str],
    model: str,
    reasoning_effort: str,
    checkpoint: Dict[str, Any],
    defense_research_cache: Optional[Dict[str, Any]] = None,
    lane_error: str = "",
) -> None:
    if not run_group_id:
        return
    save_analysis(
        run_group_id=run_group_id,
        run_lane=run_lane,
        offensive_players=offensive_players,
        offensive_team=offensive_team,
        defensive_team=defensive_team,
        season=season,
        defensive_lineup=defensive_lineup,
        defensive_bench=defensive_bench,
        shot_zone_player=shot_zone_player,
        shot_zone_presence=shot_zone_presence,
        synergy_scope=synergy_scope,
        synergy_player=synergy_player,
        synergy_presence=synergy_presence,
        coach_context=coach_context,
        injuries=injuries,
        model=model,
        reasoning_effort=reasoning_effort,
        final_ranking="",
        defense_research_cache=defense_research_cache,
        lane_checkpoint=checkpoint,
        lane_error=lane_error,
    )


def _recent_games_count(scope: str) -> Optional[int]:
    match = re.fullmatch(r"last([1-9][0-9]*)", scope)
    if match:
        games = int(match.group(1))
        if 1 <= games <= 82:
            return games
    return None


def _validate_recent_scope(value: str, allowed: set[str]) -> str:
    if value not in allowed and _recent_games_count(value) is None:
        raise ValueError("Choose 1–82 recent games or a supported filter")
    return value


class AnalysisRequest(BaseModel):
    offensive_players: List[str] = Field(min_length=1, max_length=8)
    offensive_team: str = Field(default="")
    step_1_manual_answer: str = Field(default="", max_length=100_000)
    step_2_manual_answer: str = Field(default="", max_length=100_000)
    defensive_team: str = Field(min_length=2, max_length=80)
    defensive_lineup: List[str] = Field(default_factory=list, max_length=5)
    defensive_bench: List[str] = Field(default_factory=list, max_length=15)
    shot_zone_player: str = Field(default="", max_length=100)
    shot_zone_presence: str = "last10"
    synergy_scope: str = "last10"
    synergy_player: str = Field(default="", max_length=100)
    synergy_presence: Literal["all", "with", "without"] = "all"
    coach_context: str = Field(default="")
    injuries: List[str] = Field(default_factory=list)
    season: str = Field(default=CURRENT_SEASON)
    model: str = Field(default=DEFAULT_OPENAI_MODEL)
    reasoning_effort: str = Field(default="medium")
    reuse_saved_defense_research: bool = Field(default=False)
    reuse_saved_offense_profiles: bool = Field(default=False)
    run_group_id: Optional[str] = None
    run_lane: Optional[int] = None

    @model_validator(mode="after")
    def _validate_shot_zone_filter(self) -> AnalysisRequest:
        _validate_recent_scope(self.shot_zone_presence, {"all", "with", "without"})
        _validate_recent_scope(self.synergy_scope, {"season"})
        if self.shot_zone_presence in {"with", "without"} and not self.shot_zone_player.strip():
            raise ValueError("Choose a player for the shot-zone game filter")
        if self.synergy_presence != "all":
            if _recent_games_count(self.synergy_scope) is not None:
                raise ValueError("Choose either recent games or a full-season Synergy player filter")
            if not self.synergy_player.strip():
                raise ValueError("Choose a player for the Synergy game filter")
        return self

    @field_validator("model")
    @classmethod
    def _validate_model(cls, value: str) -> str:
        model = str(value).strip()
        if model not in ANALYSIS_MODELS:
            raise ValueError("Unsupported analysis model")
        return model

    @field_validator("offensive_players", "defensive_lineup", "defensive_bench", "injuries", mode="before")
    @classmethod
    def _coerce_list(cls, value: Any) -> List[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            return _split_lines(value)
        return []


class OverBlacklistAddRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class OffensePracticeRequest(BaseModel):
    offensive_players: List[str] = Field(min_length=1, max_length=23)
    offensive_team: str = Field(default="")
    season: str = Field(default=CURRENT_SEASON)

    @field_validator("offensive_players", mode="before")
    @classmethod
    def _coerce_players(cls, value: Any) -> List[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            return _split_lines(value)
        return []


class DefenseResearchRequest(BaseModel):
    defensive_team: str = Field(min_length=2, max_length=80)
    defensive_lineup: List[str] = Field(default_factory=list, max_length=5)
    defensive_bench: List[str] = Field(default_factory=list, max_length=15)
    shot_zone_player: str = Field(default="", max_length=100)
    shot_zone_presence: str = "last10"
    synergy_scope: str = "last10"
    synergy_player: str = Field(default="", max_length=100)
    synergy_presence: Literal["all", "with", "without"] = "all"
    coach_context: str = Field(default="")
    injuries: List[str] = Field(default_factory=list)
    season: str = Field(default=CURRENT_SEASON)
    run_group_id: str = Field(default="", max_length=128)
    run_lane: int = Field(default=1, ge=1, le=3)

    @model_validator(mode="after")
    def _validate_shot_zone_filter(self) -> DefenseResearchRequest:
        _validate_recent_scope(self.shot_zone_presence, {"all", "with", "without"})
        _validate_recent_scope(self.synergy_scope, {"season"})
        if self.shot_zone_presence in {"with", "without"} and not self.shot_zone_player.strip():
            raise ValueError("Choose a player for the shot-zone game filter")
        if self.synergy_presence != "all":
            if _recent_games_count(self.synergy_scope) is not None:
                raise ValueError("Choose either recent games or a full-season Synergy player filter")
            if not self.synergy_player.strip():
                raise ValueError("Choose a player for the Synergy game filter")
        return self

    @field_validator("defensive_lineup", "defensive_bench", "injuries", mode="before")
    @classmethod
    def _coerce_list(cls, value: Any) -> List[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            return _split_lines(value)
        return []


class ArchiveDeleteBeforeRequest(BaseModel):
    before_date: str = Field(min_length=10, max_length=10)

    @field_validator("before_date")
    @classmethod
    def _validate_before_date(cls, value: str) -> str:
        text = str(value or "").strip()
        datetime.strptime(text, "%Y-%m-%d")
        return text


class BrowserExtractionResult(BaseModel):
    id: str = Field(min_length=32, max_length=32)
    url: str = Field(min_length=8, max_length=4000)
    text: str = Field(default="", max_length=100_000)
    published_date: str = Field(default="", max_length=100)
    page_title: str = Field(default="", max_length=500)
    page_url: str = Field(default="", max_length=4000)
    error: str = Field(default="", max_length=500)


class ChatClient:
    def complete(self, messages: List[Dict[str, str]], *, reasoning_effort: str = "medium") -> str:
        raise NotImplementedError

    def complete_json(self, messages: List[Dict[str, str]], *, reasoning_effort: str = "medium") -> Dict[str, Any]:
        text = self.complete(messages, reasoning_effort=reasoning_effort)
        return json.loads(_strip_json_fences(text))


class RecordedResearchClient(ChatClient):
    def __init__(self, client: ChatClient, calls: List[Dict[str, Any]]):
        self.client = client
        self.calls = calls

    def _record(self, method: str, messages: List[Dict[str, str]], reasoning_effort: str) -> Any:
        call: Dict[str, Any] = {
            "method": method,
            "model": getattr(self.client, "model", "unknown"),
            "messages": [dict(message) for message in messages],
            "reasoning_effort": reasoning_effort,
            "status": "running",
        }
        self.calls.append(call)
        started_at = time.time()
        try:
            response = getattr(self.client, method)(messages, reasoning_effort=reasoning_effort)
            call.update(status="completed", response=response)
            return response
        except Exception as exc:
            call.update(status="failed", error=str(exc))
            raise
        finally:
            call["elapsed_s"] = round(time.time() - started_at, 2)

    def complete(self, messages: List[Dict[str, str]], *, reasoning_effort: str = "medium") -> str:
        return self._record("complete", messages, reasoning_effort)

    def complete_json(self, messages: List[Dict[str, str]], *, reasoning_effort: str = "medium") -> Dict[str, Any]:
        return self._record("complete_json", messages, reasoning_effort)


class ResumableAnalysisError(RuntimeError):
    def __init__(self, message: str, *, resume_from_step: int, rate_limited: bool, category: str = "Analysis", step: int = 1):
        super().__init__(message)
        self.resume_from_step = max(1, min(resume_from_step, 3))
        self.rate_limited = rate_limited
        self.resumable = True
        self.category = category
        self.step = step


def _openai_supports_reasoning_effort(model: str) -> bool:
    normalized = (model or "").strip().lower()
    return normalized.startswith(("gpt-5", "gpt-6"))


def _openai_response_text(data: Dict[str, Any]) -> str:
    if data.get("status") != "completed":
        raise RuntimeError(f"OpenAI response did not complete: {data.get('status')}")
    return "".join(
        str(content.get("text") or "")
        for item in data.get("output", [])
        if item.get("type") == "message"
        for content in item.get("content", [])
        if content.get("type") == "output_text"
    ).strip()


class OpenAIChatClient(ChatClient):
    def __init__(self, api_key: str, model: str, *, timeout_s: int = MODEL_API_TIMEOUT_S):
        self.api_key = api_key
        self.model = model or DEFAULT_OPENAI_MODEL
        self.timeout_s = timeout_s

    def complete(self, messages: List[Dict[str, str]], *, reasoning_effort: str = "medium") -> str:
        if not self.api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured.")
        if self.model.startswith("gpt-6-"):
            payload: Dict[str, Any] = {
                "model": self.model,
                "input": messages,
                "reasoning": {"effort": "low" if self.model == "gpt-6-astra" and reasoning_effort == "none" else reasoning_effort},
                "store": False,
            }
            data = _http_json(
                "https://api.openai.com/v1/responses",
                method="POST",
                headers={"Authorization": f"Bearer {self.api_key}"},
                payload=payload,
                timeout=self.timeout_s,
            )
            text = _openai_response_text(data)
            if not text:
                raise RuntimeError("OpenAI returned no final text.")
            return text
        payload: Dict[str, Any] = {"model": self.model, "messages": messages}
        if reasoning_effort and _openai_supports_reasoning_effort(self.model):
            payload["reasoning_effort"] = reasoning_effort
        data = _http_json(
            "https://api.openai.com/v1/chat/completions",
            method="POST",
            headers={"Authorization": f"Bearer {self.api_key}"},
            payload=payload,
            timeout=self.timeout_s,
        )
        return data["choices"][0]["message"]["content"].strip()

    def complete_json(self, messages: List[Dict[str, str]], *, reasoning_effort: str = "medium") -> Dict[str, Any]:
        if not self.api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured.")
        if self.model.startswith("gpt-6-"):
            payload: Dict[str, Any] = {
                "model": self.model,
                "input": messages,
                "reasoning": {"effort": "low" if self.model == "gpt-6-astra" and reasoning_effort == "none" else reasoning_effort},
                "text": {"format": {"type": "json_object"}},
                "store": False,
            }
            data = _http_json(
                "https://api.openai.com/v1/responses",
                method="POST",
                headers={"Authorization": f"Bearer {self.api_key}"},
                payload=payload,
                timeout=self.timeout_s,
            )
            return json.loads(_openai_response_text(data))
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "response_format": {"type": "json_object"},
        }
        if reasoning_effort and _openai_supports_reasoning_effort(self.model):
            payload["reasoning_effort"] = reasoning_effort
        data = _http_json(
            "https://api.openai.com/v1/chat/completions",
            method="POST",
            headers={"Authorization": f"Bearer {self.api_key}"},
            payload=payload,
            timeout=self.timeout_s,
        )
        return json.loads(data["choices"][0]["message"]["content"].strip())


class AnthropicChatClient(ChatClient):
    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model or DEFAULT_ANTHROPIC_MODEL

    def complete(self, messages: List[Dict[str, str]], *, reasoning_effort: str = "medium") -> str:
        if not self.api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not configured.")

        system_parts = [msg.get("content", "").strip() for msg in messages if msg.get("role") == "system" and msg.get("content")]
        api_messages = [
            {"role": msg["role"], "content": msg.get("content", "")}
            for msg in messages
            if msg.get("role") in {"user", "assistant"}
        ]
        payload: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": (
                64000 if self.model in {"claude-fable-5-1", "claude-opus-5-5"} and reasoning_effort in {"xhigh", "max"}
                else 16000 if self.model in {"claude-fable-5-1", "claude-opus-5-5"}
                else 4096
            ),
            "messages": api_messages,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        payload.update(_anthropic_reasoning_settings(self.model, reasoning_effort))
        last_content_debug = "content unavailable"
        for attempt in range(2):
            data = _http_json(
                "https://api.anthropic.com/v1/messages",
                method="POST",
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                },
                payload=payload,
                timeout=MODEL_API_TIMEOUT_S,
            )
            try:
                record_claude_usage(self.model, data.get("usage"))
            except Exception:
                logger.exception("[anthropic] could not save Claude usage")
            content = data.get("content", [])
            text = _extract_text_content(content)
            if text:
                if attempt:
                    logger.warning("[anthropic] recovered text output after retry | model=%s", self.model)
                return text
            last_content_debug = _describe_anthropic_content(content)
            logger.warning(
                "[anthropic] no final text block returned | model=%s | attempt=%s | stop_reason=%s | content=%s",
                self.model,
                attempt + 1,
                data.get("stop_reason"),
                last_content_debug,
            )
            if attempt == 0:
                continue
        raise RuntimeError(f"Anthropic returned no final text block. content={last_content_debug}")


class TrackedChatClient(ChatClient):
    def __init__(self, client: ChatClient):
        self.client = client

    def complete(self, messages: List[Dict[str, str]], *, reasoning_effort: str = "medium") -> str:
        try:
            return self.client.complete(messages, reasoning_effort=reasoning_effort)
        except Exception as exc:
            raise AnalysisSourceError("Model", str(exc)) from exc

    def complete_json(self, messages: List[Dict[str, str]], *, reasoning_effort: str = "medium") -> Dict[str, Any]:
        try:
            return self.client.complete_json(messages, reasoning_effort=reasoning_effort)
        except Exception as exc:
            raise AnalysisSourceError("Model", str(exc)) from exc


def build_chat_client(model: str) -> ChatClient:
    normalized = (model or "").strip()
    if normalized.startswith("claude-"):
        return TrackedChatClient(AnthropicChatClient(os.getenv("ANTHROPIC_API_KEY", ""), normalized))
    return TrackedChatClient(OpenAIChatClient(os.getenv("OPENAI_API_KEY", ""), normalized or DEFAULT_OPENAI_MODEL))


def build_helper_client() -> ChatClient:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is required for Luna article selection.")
    return TrackedChatClient(OpenAIChatClient(api_key, HELPER_MODEL, timeout_s=LUNA_CALL_TIMEOUT_S))


class BraveSearchClient:
    def __init__(self, api_key: str):
        self.api_key = api_key

    def search(self, query: str, *, count: int = 5) -> List[Dict[str, Any]]:
        if not self.api_key or date.today() < DEFENSE_SOURCE_CUTOFF:
            return []
        try:
            encoded_query = urllib.parse.quote(query, safe="")
            freshness = f"{DEFENSE_SOURCE_CUTOFF.isoformat()}to{_defense_research_date().isoformat()}"
            response = _http_json(
                f"https://api.search.brave.com/res/v1/web/search?q={encoded_query}&count={count}&freshness={urllib.parse.quote(freshness, safe='')}&extra_snippets=true&goggles={urllib.parse.quote(BRAVE_EXCLUSION_GOGGLE, safe='')}",
                method="GET",
                headers={"Accept": "application/json", "X-Subscription-Token": self.api_key},
                timeout=45,
            )
        except Exception as exc:
            raise AnalysisSourceError("Article research", f"Brave search failed: {exc}") from exc
        results = []
        for item in ((response.get("web") or {}).get("results") or []):
            extra_snippets = item.get("extra_snippets") or []
            if isinstance(extra_snippets, list):
                extra_text = " ".join(str(part).strip() for part in extra_snippets if str(part).strip())
            else:
                extra_text = str(extra_snippets or "").strip()
            combined_text = " ".join(
                part for part in [str(item.get("description") or "").strip(), extra_text] if part
            ).strip()
            results.append(
                {
                    "source": "brave",
                    "title": (item.get("title") or "").strip(),
                    "url": (item.get("url") or "").strip(),
                    "published_date": item.get("age", "") or "",
                    "snippet": _safe_snippet(combined_text or item.get("description", "")),
                    "raw_text": _safe_text_block(combined_text),
                }
            )
        return results


class ExaSearchClient:
    def __init__(self, api_key: str):
        self.api_key = api_key

    def search(
        self,
        query: str,
        *,
        count: int = 5,
    ) -> List[Dict[str, Any]]:
        if not self.api_key or date.today() < DEFENSE_SOURCE_CUTOFF:
            return []
        try:
            response = _http_json(
                "https://api.exa.ai/search",
                method="POST",
                headers={"x-api-key": self.api_key},
                payload={
                    "query": query,
                    "type": "auto",
                    "numResults": count,
                    "startPublishedDate": f"{DEFENSE_SOURCE_CUTOFF.isoformat()}T00:00:00Z",
                    "excludeDomains": EXA_EXCLUDED_DOMAINS,
                },
                timeout=45,
            )
        except Exception as exc:
            raise AnalysisSourceError("Article research", f"Exa search failed: {exc}") from exc
        results = []
        for item in response.get("results", []) or []:
            results.append(
                {
                    "source": "exa",
                    "title": (item.get("title") or "").strip(),
                    "url": (item.get("url") or "").strip(),
                    "published_date": str(item.get("publishedDate") or "")[:10],
                    "snippet": "",
                    "raw_text": "",
                }
            )
        return results


def _defense_scheme_queries(team: str, season: str, coach_context: str = "") -> List[str]:
    search_team = _team_search_name(team)
    coach_name = (coach_context or "").strip()
    return [
        f"{search_team} defense scheme film breakdown",
        f"{coach_name} {search_team} quotes defense coverage".strip() if coach_name else "defense coverage coach quotes",
    ]


def _defense_context_queries(team: str, lineup: List[str], injuries: List[str], season: str, coach_context: str = "") -> List[str]:
    search_team = _team_search_name(team)
    return [
        f"{search_team} defense strengths progress".strip(),
        f"{search_team} defense weaknesses concerns".strip(),
        f"{search_team} how opponents are exploiting the defense".strip(),
    ]


def _exa_defense_queries(team: str, coach_context: str) -> Tuple[List[str], List[str]]:
    search_team = _team_search_name(team)
    coach_name = coach_context.strip()
    possessive_team = f"{search_team}'" if search_team.lower().endswith("s") else f"{search_team}'s"
    return (
        [
            f"{search_team} defensive identity and scheme analysis",
            f"{search_team} defensive player roles, help responsibilities, and rotations",
            f"{search_team} defensive help rules and rotations",
            f"{search_team} defensive personnel capabilities and weaknesses",
        ],
        [
            f"strengths of the {possessive_team} defense and which players or tactics create them",
            f"Articles analyzing the weaknesses and vulnerabilities of the {possessive_team} defense",
            f"How opponents attack the {possessive_team} defense",
            f"Articles examining {coach_name}'s defensive philosophy and coaching decisions with the {search_team}",
        ],
    )


def _pool_defense_sources(
    scheme_queries: List[str],
    lineup_queries: List[str],
    exa_scheme_queries: List[str],
    exa_context_queries: List[str],
    brave: BraveSearchClient,
    exa: ExaSearchClient,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> List[Dict[str, Any]]:
    raw: List[Dict[str, Any]] = []
    for query in scheme_queries:
        if cancel_check and cancel_check():
            raise RuntimeError("Article search cancelled.")
        raw.extend(brave.search(query, count=10))
    for query, count in zip(exa_scheme_queries, EXA_SCHEME_RESULT_COUNTS):
        if cancel_check and cancel_check():
            raise RuntimeError("Article search cancelled.")
        raw.extend(exa.search(query, count=count))
    for query in lineup_queries:
        if cancel_check and cancel_check():
            raise RuntimeError("Article search cancelled.")
        raw.extend(brave.search(query, count=10))
    for query, count in zip(exa_context_queries, EXA_CONTEXT_RESULT_COUNTS):
        if cancel_check and cancel_check():
            raise RuntimeError("Article search cancelled.")
        raw.extend(exa.search(query, count=count))
    return raw


def _select_final_defense_articles(
    helper_client: ChatClient,
    selection_client: Optional[ChatClient],
    team: str,
    lineup: List[str],
    coach_context: str,
    season: str,
    articles: List[Dict[str, Any]],
    *,
    selection_lane: int = 1,
    scorecards_only: bool = False,
    cancel_check: Optional[Callable[[], bool]] = None,
    progress_log: Optional[Callable[[str], None]] = None,
) -> List[Dict[str, Any]]:
    candidates = _dedupe_sources(articles)
    if not candidates:
        return []

    def assess_one(index: int, article: Dict[str, Any]) -> Dict[str, Any]:
        if cancel_check and cancel_check():
            raise RuntimeError("Article search cancelled.")
        if progress_log:
            progress_log(f"step 2 research | Luna reading article {index}/{len(candidates)}")
        article_text = str(article.get("deep_text") or "").strip()
        if not article_text:
            raise RuntimeError("Luna article selection requires extracted full text for every candidate.")
        prompt = f"""Read the complete extracted article text and assess its value for understanding this opponent's defense.

Opponent: {team}
Season: {season}
Expected defensive lineup: {', '.join(lineup) if lineup else 'not provided'}
Coach: {coach_context.strip() or 'not provided'}

Identify concrete reporting or analysis about defensive scheme, coverages, personnel roles, strengths, weaknesses, adjustments, current form, and how opponents attack it. Do not infer claims that the article does not make. An article with little relevant defensive content is not useful.

Evaluate only defensive information about {team}. In articles covering several teams, ignore findings about other teams when deciding usefulness. Team mentions, standings, offense, roster news, isolated defensive rankings, and generic claims that a defense is good or bad do not qualify by themselves. Mark useful true only when the article provides substantive, specific information that helps explain how {team}'s defense operates. Assessments of defenders' strengths, weaknesses, and the defensive burden they place on teammates can also qualify even without a coverage breakdown. Explain exactly what that information is, or why the article lacks it.

You have only the extracted text, not any linked audio or video. Episode descriptions, podcast directories, chapter headings, timestamps, and promotional lists of topics are not full articles or transcripts: mark them useful false. A heading saying a topic will be discussed does not supply that discussion or its conclusions. A substantive written article or actual transcript must explain the defensive findings in the supplied text to qualify.

Return one detailed JSON scorecard with these fields:
- useful: boolean. True only for substantive, specific information about {team}'s defense.
- defense_focus: "primary", "substantial", "incidental", or "none", based on how much of the actual article analyzes that defense.
- coverage: short list drawn from scheme, coverages, player roles, help/rotations, strengths, weaknesses, adjustments, current form, and opponent counterplay. Include only topics the text actually supports.
- findings: 1-5 specific, paraphrased defensive observations supported by the article. Name relevant players, actions, coverages, or examples when the text does. Keep each finding to one or two sentences. Do not pad the list or invent a finding for an irrelevant article.
- distinctive_value: one sentence explaining the concrete angle or detail this article contributes. Do not claim it is unique compared with articles you have not seen.
- limitations: a short list of reasons to weigh this article cautiously, such as one-game evidence, outdated personnel, mixed-team coverage, or thin defensive detail. Use an empty list if none are evident.
- evidence: 1-2 sentences explaining why the article is useful or why it fails the usefulness test.
Do not include the article title or publication date. Base every field only on the supplied extracted text. This is a selection scorecard, not the final scout report.

ARTICLE TEXT:
{article_text}
"""
        def request_scorecard() -> Dict[str, Any]:
            assessment = helper_client.complete_json(
                [{"role": "system", "content": "Return only valid JSON."}, {"role": "user", "content": prompt}],
                reasoning_effort=HELPER_REASONING_EFFORT,
            )
            evidence = str(assessment.get("evidence") or "").strip()
            if not evidence:
                raise RuntimeError(f"Luna returned no source assessment for candidate {index}.")
            if not isinstance(assessment.get("useful"), bool):
                raise RuntimeError(f"Luna returned no valid usefulness decision for candidate {index}.")
            findings = assessment.get("findings")
            if assessment["useful"] and (
                not isinstance(findings, list) or not any(str(finding).strip() for finding in findings)
            ):
                raise RuntimeError(f"Luna returned no defensive findings for useful candidate {index}.")
            return assessment

        return _retry_until_deadline(
            request_scorecard,
            deadline_s=LUNA_RETRY_DEADLINE_S,
            label=f"Luna article {index}/{len(candidates)} {str(article.get('title') or 'Untitled')}",
            rate_limit_reason="too many Luna API calls (rate limited)",
            retryable=_is_retryable_model_error,
            max_retries=LUNA_MAX_RETRIES,
            cancel_check=cancel_check,
            progress_log=progress_log,
        )

    preassessed = all(article.get("luna_assessment") is not None or article.get("luna_error") for article in candidates)
    ordered_assessments: List[Optional[Dict[str, Any]]] = [None] * len(candidates)
    if preassessed:
        ordered_assessments = [article.get("luna_assessment") for article in candidates]
        if progress_log:
            progress_log("step 2 research | using shared Luna scorecards")
    else:
        with ThreadPoolExecutor(max_workers=len(candidates)) as executor:
            futures = {
                executor.submit(assess_one, index, article): index - 1
                for index, article in enumerate(candidates, start=1)
            }
            for future in as_completed(futures):
                index = futures[future]
                try:
                    ordered_assessments[index] = future.result()
                except Exception as exc:
                    if cancel_check and cancel_check():
                        raise RuntimeError("Article search cancelled.") from exc
                    article = candidates[index]
                    article["luna_error"] = str(exc)
                    if progress_log:
                        progress_log(f"step 2 research | Luna article {index + 1}/{len(candidates)} failed | reason={exc}")

    assessments: List[str] = []
    eligible_articles: Dict[str, Dict[str, Any]] = {}
    for index, (article, assessment) in enumerate(zip(candidates, ordered_assessments), start=1):
        if assessment is None:
            continue
        coverage = assessment.get("coverage")
        if not isinstance(coverage, list):
            coverage = []
        findings = assessment.get("findings")
        if not isinstance(findings, list):
            findings = []
        limitations = assessment.get("limitations")
        if not isinstance(limitations, list):
            limitations = []
        evidence = str(assessment.get("evidence") or "").strip()
        cleaned_findings = [str(finding).strip() for finding in findings if str(finding).strip()]
        defense_focus = str(assessment.get("defense_focus") or "").strip().lower()
        if defense_focus not in {"primary", "substantial", "incidental", "none"}:
            defense_focus = "unknown"
        article["luna_assessment"] = {
            "useful": assessment["useful"],
            "defense_focus": defense_focus,
            "coverage": [str(topic).strip() for topic in coverage if str(topic).strip()],
            "findings": cleaned_findings,
            "distinctive_value": str(assessment.get("distinctive_value") or "").strip(),
            "limitations": [str(limit).strip() for limit in limitations if str(limit).strip()],
            "evidence": evidence,
        }
        if not assessment["useful"]:
            continue
        source_id = f"r{index}"
        eligible_articles[source_id] = article
        selection_scorecard = {
            ("selection_value" if key == "distinctive_value" else key): value
            for key, value in article["luna_assessment"].items()
            if key not in {"evidence", "defense_focus"}
        }
        assessments.append(f"{source_id}: {json.dumps(selection_scorecard, ensure_ascii=False)}")

    failed_reviews = sum(assessment is None for assessment in ordered_assessments)
    if progress_log:
        progress_log(
            f"step 2 research | Luna full-article review complete | "
            f"useful={len(eligible_articles)} failed={failed_reviews}"
        )
    if cancel_check and cancel_check():
        raise RuntimeError("Article search cancelled.")
    if scorecards_only:
        if progress_log:
            progress_log("step 2 research | final-15 selection and report paused for search-only speed testing")
        return []
    if not eligible_articles:
        if failed_reviews:
            first_error = next(str(article.get("luna_error")) for article in candidates if article.get("luna_error"))
            raise RuntimeError(f"No articles could be selected after {failed_reviews} Luna review failures. {first_error}")
        return []
    if progress_log:
        progress_log(f"step 2 research | {FINAL_RESEARCH_MODEL} selecting final {FINAL_DEFENSE_ARTICLE_COUNT} from {len(eligible_articles)} Luna-approved articles")
    if selection_client is None:
        raise RuntimeError("A final article selection model is required for a full research run.")
    lane_selection_focus = {
        1: "When selecting articles, pay particular attention to supported details about the team's recurring coverages, help rules, rotations, and how opponents attack their structure. Factor in other useful defensive findings too.",
        2: "When selecting articles, pay particular attention to supported details about the defensive personnel and how they function, defender roles, strengths and weaknesses, matchup assignments, and the team’s defensive approach. Factor in other useful defensive findings too.",
    }.get(selection_lane, "")
    selection_prompt = f"""Choose the best set of up to {FINAL_DEFENSE_ARTICLE_COUNT} articles for a full view of the opponent's defense.

Opponent: {team}
Season: {season}
Expected defensive lineup: {', '.join(lineup) if lineup else 'not provided'}

Each scorecard below was made after reading that article's complete extracted text. Select exactly {FINAL_DEFENSE_ARTICLE_COUNT} when at least {FINAL_DEFENSE_ARTICLE_COUNT} are useful; otherwise select every useful article. Use the scorecards as previews of the full articles. Choose the articles whose complete texts, read together, are most likely to give the report a detailed and reliable understanding of the team's defensive scheme, architecture, coverages, strengths, and vulnerabilities. Use each card's coverage, findings, selection value, and limitations to judge the underlying article. Use only the scorecards below.

{lane_selection_focus}

Every selection must contribute specific defensive information about {team}. Do not select a weak or irrelevant article just to reach {FINAL_DEFENSE_ARTICLE_COUNT}. Return only IDs listed below.

{chr(10).join(assessments)}

Return JSON: {{"selected_ids": ["r1", "r2"]}}
"""
    decision = selection_client.complete_json(
        [{"role": "system", "content": "Return only valid JSON."}, {"role": "user", "content": selection_prompt}],
        reasoning_effort=FINAL_RESEARCH_REASONING_EFFORT,
    )
    selected_ids = decision.get("selected_ids")
    if not isinstance(selected_ids, list):
        raise RuntimeError(f"{FINAL_RESEARCH_MODEL} did not return a valid final article selection.")
    selected: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    for source_id in selected_ids:
        source_key = str(source_id)
        article = eligible_articles.get(source_key)
        if article is not None and source_key not in seen_ids:
            selected.append(article)
            seen_ids.add(source_key)
        if len(selected) == FINAL_DEFENSE_ARTICLE_COUNT:
            break
    return selected


def _write_combined_defense_report(
    report_client: ChatClient,
    team: str,
    season: str,
    lineup: List[str],
    injuries: List[str],
    selected: List[Dict[str, Any]],
    *,
    defensive_bench: Optional[List[str]] = None,
    coach_context: str = "",
    cancel_check: Optional[Callable[[], bool]] = None,
    progress_log: Optional[Callable[[str], None]] = None,
) -> str:
    if not selected:
        return "No usable defense articles were selected."
    article_blocks: List[str] = []
    for index, article in enumerate(selected, start=1):
        if cancel_check and cancel_check():
            raise RuntimeError("Article search cancelled.")
        article_text = str(article.get("deep_text") or "").strip()
        if not article_text:
            raise RuntimeError("The report model cannot write the defense report without every selected article's extracted text.")
        article_blocks.append(f"ARTICLE {index}:\n{article_text}")
    if progress_log:
        progress_log(f"step 2 research | {FINAL_RESEARCH_MODEL} writing one report from {len(selected)} selected articles")
    lineup_context = ""
    if defensive_bench:
        lineup_context += f"Available defensive bench players: {', '.join(defensive_bench)}\n"
    if injuries:
        lineup_context += f"Injuries: {', '.join(injuries)}\n"
        absent_players = "this player" if len(injuries) == 1 else "these players"
        lineup_context += f"Factor in the effect of {absent_players} being absent.\n"
    context_instruction = (
        "Treat the stated lineup, bench, and injuries as the current game context. "
        if injuries else
        "Treat the stated lineup and bench as the current game context. Use the user-provided availability context when describing the current defense. "
    )
    prompt = (
        f"Current NBA season: {season}\n"
        f"Defensive team: {team}\n"
        f"Coach context: {coach_context.strip() or 'Not provided'}\n"
        + context_instruction
        + "Label prior-season evidence as historical and do not assume it still describes current performance.\n\n"
        "Research evidence:\n"
        "ARTICLES:\n"
        + "\n\n".join(article_blocks)
        + f"\n\nwhat type of defense do the {team} employ?\n"
        + f"Defensive lineup: {', '.join(lineup) if lineup else 'not provided'}\n{lineup_context}"
        + "\n"
        + "Focus only on the most important scheme, coverage tendencies, personnel effects, and current functional context."
    )
    report = report_client.complete(
        [{"role": "user", "content": prompt}],
        reasoning_effort=FINAL_RESEARCH_REASONING_EFFORT,
    ).strip()
    if not report:
        raise RuntimeError(f"{FINAL_RESEARCH_MODEL} returned no combined defense report.")
    return report


def _http_fetch_looks_blocked(html_text: str) -> bool:
    """Return True if the raw HTML looks like a bot-block, CAPTCHA, or JS-only shell
    rather than real article content — used to decide whether to retry with Playwright."""
    if not html_text or len(html_text) < 800:
        return True
    lowered = html_text.lower()
    block_signals = [
        "access denied",
        "403 forbidden",
        "enable javascript",
        "you have been blocked",
        "checking your browser",
        "captcha",
        "ddos-guard",
        "cloudflare",
        "please enable cookies",
        "robot or human",
    ]
    if sum(signal in lowered for signal in block_signals) >= 1:
        return True
    # Very thin body text after stripping tags is another sign of a JS shell.
    stripped = re.sub(r"(?s)<[^>]+>", " ", re.sub(r"(?is)<script.*?>.*?</script>", " ", html_text))
    stripped = re.sub(r"\s+", " ", stripped).strip()
    if len(stripped) < 300:
        return True
    return False


def _open_article_page(url: str, timeout: int) -> Any:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": NBA_HEADERS["User-Agent"],
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip, deflate",
        },
        method="GET",
    )
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        if error.code != 403:
            raise
        error.close()
        retry = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9"},
            method="GET",
        )
        return urllib.request.urlopen(retry, timeout=timeout)


def _fetch_page_text(
    url: str, timeout: int = 20, *, use_browser: bool = False,
    publication_metadata: Optional[Dict[str, Any]] = None,
    allow_browser_fallback: bool = True,
) -> str:
    if not url.startswith("http"):
        return ""
    fetch_started_at = time.time()
    print(f"[fetch] start url={url} browser={use_browser}", flush=True)
    html_text = ""
    http_failed = False
    transient_error: Optional[Exception] = None
    final_url = url
    try:
        with _open_article_page(url, timeout) as response:
            final_url = str(getattr(response, "url", "") or url)
            print(
                f"[fetch] opened url={url} in {time.time() - fetch_started_at:.1f}s status={getattr(response, 'status', 'n/a')}",
                flush=True,
            )
            if final_url != url:
                print(f"[fetch] redirect {url} -> {final_url}", flush=True)
            raw_bytes = response.read()
            print(f"[fetch] read url={url} in {time.time() - fetch_started_at:.1f}s bytes={len(raw_bytes)}", flush=True)
            encoding = str(response.headers.get("Content-Encoding", "")).lower()
            if encoding == "gzip":
                raw_bytes = gzip.decompress(raw_bytes)
            elif encoding == "deflate":
                raw_bytes = zlib.decompress(raw_bytes)
            elif raw_bytes[:2] == b"\x1f\x8b":
                raw_bytes = gzip.decompress(raw_bytes)
            html_text = raw_bytes.decode("utf-8", errors="ignore")
            if publication_metadata is not None:
                page_date = _extract_html_publication_date(html_text)
                if page_date:
                    publication_metadata["published_date"] = page_date.isoformat()
            print(f"[fetch] decoded url={url} in {time.time() - fetch_started_at:.1f}s chars={len(html_text)}", flush=True)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            retry_after = exc.headers.get("Retry-After", "0") if exc.headers else "0"
            raise ArticleRateLimitError(
                f"too many download requests (HTTP 429) from {urllib.parse.urlsplit(url).netloc}",
                retry_after_s=float(retry_after) if str(retry_after).replace(".", "", 1).isdigit() else 0.0,
            ) from exc
        transient_error = exc if exc.code in {500, 502, 503, 504} else None
        http_failed = True
        print(f"[fetch] http failed url={url} in {time.time() - fetch_started_at:.1f}s status={exc.code}", flush=True)
    except (TimeoutError, socket.timeout, urllib.error.URLError) as exc:
        transient_error = exc
        http_failed = True
        print(f"[fetch] http failed url={url} in {time.time() - fetch_started_at:.1f}s error={exc}", flush=True)
    except Exception:
        http_failed = True
        print(f"[fetch] http failed url={url} in {time.time() - fetch_started_at:.1f}s", flush=True)

    original_parsed = urllib.parse.urlsplit(url)
    final_parsed = urllib.parse.urlsplit(final_url)
    redirected_to_meaningfully_different_url = (
        final_url
        and final_url != url
        and (
            original_parsed.netloc.lower() != final_parsed.netloc.lower()
            or original_parsed.path.rstrip("/") != final_parsed.path.rstrip("/")
        )
    )
    if redirected_to_meaningfully_different_url:
        return _fetch_page_text(
            final_url, timeout=timeout, use_browser=use_browser,
            publication_metadata=publication_metadata,
            allow_browser_fallback=allow_browser_fallback,
        )

    # If HTTP succeeded, try to extract article text normally first.
    extracted = ""
    all_extractors_failed = False
    if not http_failed and html_text:
        print(f"[fetch] extract start url={url} in {time.time() - fetch_started_at:.1f}s", flush=True)
        extracted = _extract_article_text(html_text, url, allow_meta_fallback=False)
        if extracted:
            print(f"[fetch] extract complete url={url} in {time.time() - fetch_started_at:.1f}s chars={len(extracted)}", flush=True)
            return extracted
        all_extractors_failed = True
        print(f"[fetch] extract empty url={url} in {time.time() - fetch_started_at:.1f}s", flush=True)

    # Auto-retry with Playwright if: (a) caller requested it, (b) HTTP failed
    # outright, or (c) the response looks like a bot-block / JS-only shell.
    # This means we never need a manual domain allowlist — any site that blocks
    # plain HTTP will automatically get a browser retry.
    should_try_browser = allow_browser_fallback and sync_playwright and (
        use_browser or http_failed or _http_fetch_looks_blocked(html_text) or all_extractors_failed
    )
    if should_try_browser:
        print(f"[fetch] browser fallback start url={url} in {time.time() - fetch_started_at:.1f}s", flush=True)
        rendered = _fetch_rendered_page_text(url, timeout=timeout)
        if rendered:
            print(f"[fetch] browser fallback complete url={url} in {time.time() - fetch_started_at:.1f}s chars={len(rendered)}", flush=True)
            return rendered

    if all_extractors_failed and not allow_browser_fallback:
        return ""

    if http_failed or not html_text:
        print(f"[fetch] returning empty url={url} in {time.time() - fetch_started_at:.1f}s", flush=True)
        if transient_error is not None:
            raise ArticleTransientError(f"temporary article download failure: {transient_error}") from transient_error
        return ""

    # Last-resort tag-strip on the original HTML.
    stripped = re.sub(r"(?is)<script.*?>.*?</script>", " ", html_text)
    stripped = re.sub(r"(?is)<style.*?>.*?</style>", " ", stripped)
    stripped = re.sub(r"(?is)<noscript.*?>.*?</noscript>", " ", stripped)
    stripped = re.sub(r"(?s)<[^>]+>", " ", stripped)
    stripped = _clean_article_text(stripped)
    if len(stripped) < 120 or not re.search(r"[.!?]\s", stripped):
        print(f"[fetch] stripped empty url={url} in {time.time() - fetch_started_at:.1f}s", flush=True)
        return ""
    print(f"[fetch] stripped complete url={url} in {time.time() - fetch_started_at:.1f}s chars={len(stripped)}", flush=True)
    return stripped


def extract_article_debug(url: str, timeout: int = 20, *, use_browser: bool = False) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "url": url,
        "use_browser": use_browser,
        "html_length": 0,
        "fetch_method": "",
        "fetch_error": "",
        "candidates": [],
        "winner": None,
        "fallback_text": "",
    }
    if not str(url or "").startswith("http"):
        result["fetch_error"] = "URL must start with http or https."
        return result
    html_text = _fetch_rendered_html(url, timeout=timeout) if use_browser else ""
    if use_browser:
        result["fetch_method"] = "browser"
    if not html_text:
        try:
            with _open_article_page(url, timeout) as response:
                raw_bytes = response.read()
                encoding = str(response.headers.get("Content-Encoding", "")).lower()
                if encoding == "gzip":
                    raw_bytes = gzip.decompress(raw_bytes)
                elif encoding == "deflate":
                    raw_bytes = zlib.decompress(raw_bytes)
                elif raw_bytes[:2] == b"\x1f\x8b":
                    raw_bytes = gzip.decompress(raw_bytes)
                html_text = raw_bytes.decode("utf-8", errors="ignore")
                result["fetch_method"] = "http"
        except Exception:
            result["fetch_error"] = traceback.format_exc(limit=1).strip()
            return result
    elif use_browser:
        result["fetch_method"] = "browser"
    result["html_length"] = len(html_text)
    candidates = _extract_article_candidates(html_text, url)
    result["candidates"] = candidates
    accepted = [candidate for candidate in candidates if candidate.get("accepted")]
    if accepted:
        winner = max(accepted, key=lambda item: float(item.get("score", float("-inf"))))
        result["winner"] = dict(winner)
        return result
    html_without_tags = re.sub(r"(?is)<script.*?>.*?</script>", " ", html_text)
    html_without_tags = re.sub(r"(?is)<style.*?>.*?</style>", " ", html_without_tags)
    html_without_tags = re.sub(r"(?is)<noscript.*?>.*?</noscript>", " ", html_without_tags)
    fallback_text = re.sub(r"(?s)<[^>]+>", " ", html_without_tags)
    fallback_text = _clean_article_text(fallback_text)
    result["fallback_text"] = fallback_text
    return result


def _source_flagged_corruption_detail(url: str, *, use_browser: bool = False) -> str:
    if not str(url or "").startswith("http"):
        return ""
    try:
        debug = extract_article_debug(url, use_browser=use_browser)
    except Exception:
        return ""
    for candidate in debug.get("candidates") or []:
        cleaned_text = str((candidate or {}).get("cleaned_text") or "")
        if cleaned_text and _is_reversed_corruption(cleaned_text):
            return _safe_snippet(cleaned_text, limit=500)
    return ""


def _deep_read_defense_sources_with_filtered(
    items: List[Dict[str, Any]],
    *,
    use_browser: bool = False,
    progress_log: Optional[Callable[[str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    def log_progress(message: str) -> None:
        if progress_log:
            progress_log(message)

    total_items = len(items)
    if not total_items:
        return [], []

    def enrich_one(idx: int, item: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
        if cancel_check and cancel_check():
            raise RuntimeError("Article search cancelled.")
        source_started_at = time.time()
        url = str(item.get("url") or "")
        title = str(item.get("title") or "Untitled")
        publication_metadata: Dict[str, Any] = {}
        fetch_error = ""
        browser_error = ""
        extraction_method = "server"
        log_progress(f"source enrich [{idx}/{total_items}] start | browser={use_browser} | title={title} | url={url or 'no url'}")
        server_errors: List[str] = []
        http_attempts = 0

        def fetch_http_article() -> str:
            nonlocal http_attempts
            http_attempts += 1
            return _fetch_page_text(
                url, timeout=ARTICLE_FETCH_TIMEOUT_S, use_browser=use_browser,
                publication_metadata=publication_metadata if item.get("date_needs_verification") else None,
                allow_browser_fallback=False,
            )

        try:
            fetched = _retry_until_deadline(
                fetch_http_article,
                deadline_s=ARTICLE_FETCH_RETRY_DEADLINE_S,
                label=f"source enrich [{idx}/{total_items}] HTTP download {title}",
                rate_limit_reason="too many article downloads (rate limited)",
                retryable=lambda exc: isinstance(exc, (ArticleRateLimitError, ArticleTransientError)),
                max_retries=ARTICLE_FETCH_MAX_RETRIES,
                cancel_check=cancel_check,
                progress_log=progress_log,
            )
        except Exception as exc:
            if cancel_check and cancel_check():
                raise RuntimeError("Article search cancelled.") from exc
            server_errors.append(str(exc))
            fetched = ""
        if not fetched and sync_playwright:
            def render_article() -> str:
                text = _fetch_rendered_page_text(url, timeout=ARTICLE_FETCH_TIMEOUT_S)
                if not text:
                    raise ArticleTransientError("browser returned no usable article text")
                return text

            queue_started = time.monotonic()
            acquired = False
            while time.monotonic() - queue_started < PLAYWRIGHT_FALLBACK_QUEUE_WAIT_S:
                if cancel_check and cancel_check():
                    raise RuntimeError("Article search cancelled.")
                if PLAYWRIGHT_FALLBACK_SLOTS.acquire(timeout=0.5):
                    acquired = True
                    break
            if acquired:
                queue_seconds = time.monotonic() - queue_started
                if queue_seconds >= 1.0:
                    log_progress(
                        f"source enrich [{idx}/{total_items}] Playwright started after "
                        f"{queue_seconds:.1f}s in queue | title={title}"
                    )
                try:
                    fetched = _retry_until_deadline(
                        render_article,
                        deadline_s=ARTICLE_FETCH_RETRY_DEADLINE_S,
                        label=f"source enrich [{idx}/{total_items}] Playwright download {title}",
                        rate_limit_reason="too many article downloads (rate limited)",
                        retryable=lambda exc: isinstance(exc, (ArticleRateLimitError, ArticleTransientError)),
                        max_retries=max(0, ARTICLE_FETCH_MAX_RETRIES - (http_attempts - 1)),
                        cancel_check=cancel_check,
                        progress_log=progress_log,
                    )
                except Exception as exc:
                    if cancel_check and cancel_check():
                        raise RuntimeError("Article search cancelled.") from exc
                    server_errors.append(str(exc))
                finally:
                    PLAYWRIGHT_FALLBACK_SLOTS.release()
            else:
                server_errors.append(
                    f"Playwright queue wait timed out after {PLAYWRIGHT_FALLBACK_QUEUE_WAIT_S}s"
                )
        if not fetched:
            fetch_error = (
                "article extraction failed due to too many downloads (rate limited)"
                if any("rate limit" in error.lower() for error in server_errors)
                else "article extraction failed after retries"
            )
            browser_error = "; ".join(server_errors)
        if not fetched:
            browser_text, browser_date, fallback_error, page_title, page_url = _request_browser_extraction(
                url, cancel_check, progress_log,
            )
            mismatch = _browser_extraction_mismatch(title, url, page_title, page_url)
            if mismatch:
                browser_text = ""
                fallback_error = mismatch
            if browser_text:
                fetched = browser_text
                extraction_method = "Chrome extension"
                parsed_browser_date = _try_parse_date_string(browser_date[:10]) or _try_parse_date_string(browser_date)
                if parsed_browser_date:
                    publication_metadata["published_date"] = parsed_browser_date.isoformat()
                log_progress(
                    f"source enrich [{idx}/{total_items}] Chrome fallback recovered "
                    f"{len(browser_text)} characters | title={title}"
                )
            else:
                browser_error = "; ".join(part for part in (browser_error, fallback_error) if part)
        if not fetched:
            filtered_item = dict(item)
            filtered_item["filter_reason"] = fetch_error or "full article extraction failed"
            filtered_item["filter_detail"] = browser_error
            log_progress(
                f"source enrich [{idx}/{total_items}] filtered | "
                f"reason={filtered_item['filter_reason']} | detail={browser_error} | title={title}"
            )
            return False, filtered_item
        cleaned_deep_text = _clean_article_text(fetched)
        if extraction_method == "server" and (
            len(cleaned_deep_text) > MAX_EXTRACTED_ARTICLE_CHARS
            or _looks_like_podcast_listing(cleaned_deep_text)
            or not _looks_like_article_body(cleaned_deep_text)
            or _is_reversed_corruption(cleaned_deep_text)
        ):
            browser_text, browser_date, fallback_error, page_title, page_url = _request_browser_extraction(
                url, cancel_check, progress_log,
            )
            mismatch = _browser_extraction_mismatch(title, url, page_title, page_url)
            if mismatch:
                browser_text = ""
                fallback_error = mismatch
            if browser_text:
                cleaned_deep_text = _clean_article_text(browser_text)
                extraction_method = "Chrome extension"
                parsed_browser_date = _try_parse_date_string(browser_date[:10]) or _try_parse_date_string(browser_date)
                if parsed_browser_date:
                    publication_metadata["published_date"] = parsed_browser_date.isoformat()
                log_progress(
                    f"source enrich [{idx}/{total_items}] Chrome fallback recovered "
                    f"{len(browser_text)} characters after unusable server text | title={title}"
                )
            else:
                browser_error = fallback_error
        if len(cleaned_deep_text) > MAX_EXTRACTED_ARTICLE_CHARS:
            filtered_item = dict(item)
            filtered_item["filter_reason"] = "extracted article text exceeds length limit"
            filtered_item["filter_detail"] = (
                f"Extracted {len(cleaned_deep_text):,} characters; limit is {MAX_EXTRACTED_ARTICLE_CHARS:,}. "
                f"{browser_error}"
            )
            log_progress(
                f"source enrich [{idx}/{total_items}] filtered | reason=extracted article exceeds "
                f"{MAX_EXTRACTED_ARTICLE_CHARS:,} characters | title={title}"
            )
            return False, filtered_item
        if _looks_like_podcast_listing(cleaned_deep_text):
            filtered_item = dict(item)
            filtered_item["filter_reason"] = "podcast episode listing; no full article or transcript"
            filtered_item["filter_detail"] = browser_error
            log_progress(f"source enrich [{idx}/{total_items}] filtered | reason=podcast episode listing | title={title}")
            return False, filtered_item
        if not _looks_like_article_body(cleaned_deep_text):
            filtered_item = dict(item)
            filtered_item["filter_reason"] = "no usable full article text extracted"
            filtered_item["filter_detail"] = browser_error
            log_progress(f"source enrich [{idx}/{total_items}] filtered | reason=no usable full article text | title={title}")
            return False, filtered_item
        if cleaned_deep_text and _is_reversed_corruption(cleaned_deep_text):
            filtered_item = dict(item)
            filtered_item["filter_reason"] = "reversed/garbled article text detected"
            filtered_item["filter_detail"] = (
                _safe_snippet(cleaned_deep_text, limit=500) + (f" | {browser_error}" if browser_error else "")
            )
            log_progress(
                f"source enrich [{idx}/{total_items}] filtered in {time.time() - source_started_at:.1f}s | "
                f"reason=reversed/garbled article text detected | title={title}"
            )
            return False, filtered_item
        enriched_item = dict(item)
        enriched_item["extraction_method"] = extraction_method
        if publication_metadata.get("published_date"):
            enriched_item["published_date"] = publication_metadata["published_date"]
        enriched_item["deep_text"] = cleaned_deep_text
        if enriched_item["deep_text"]:
            enriched_item["raw_text"] = enriched_item["deep_text"]
        log_progress(
            f"source enrich [{idx}/{total_items}] complete in {time.time() - source_started_at:.1f}s | "
            f"chars={len(enriched_item.get('deep_text') or '')} | title={title}"
        )
        return True, enriched_item

    ordered_results: List[Optional[Tuple[bool, Dict[str, Any]]]] = [None] * total_items
    with ThreadPoolExecutor(max_workers=total_items) as executor:
        futures = {executor.submit(enrich_one, idx, item): idx - 1 for idx, item in enumerate(items, start=1)}
        for future in as_completed(futures):
            index = futures[future]
            try:
                ordered_results[index] = future.result()
            except Exception as exc:
                if cancel_check and cancel_check():
                    raise RuntimeError("Article search cancelled.") from exc
                filtered_item = dict(items[index])
                filtered_item["filter_reason"] = "article extraction failed unexpectedly"
                filtered_item["filter_detail"] = str(exc)
                ordered_results[index] = (False, filtered_item)
                log_progress(f"source enrich [{index + 1}/{total_items}] filtered | reason={exc}")
    enriched: List[Dict[str, Any]] = []
    filtered_out: List[Dict[str, Any]] = []
    for result in ordered_results:
        if result is None:
            continue
        passed, article = result
        (enriched if passed else filtered_out).append(article)
    return enriched, filtered_out


def _collapse_near_duplicate_articles(
    articles: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Keep one complete extraction when syndicated articles have near-identical text."""
    def normalize(value: str) -> str:
        ascii_text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii")
        return re.sub(r"[^a-z0-9]+", " ", ascii_text.lower()).strip()

    kept: List[Dict[str, Any]] = []
    kept_titles: List[str] = []
    kept_texts: List[str] = []
    copies: List[Dict[str, Any]] = []
    for article in articles:
        title = normalize(article.get("title") or "")
        text = normalize(article.get("deep_text") or "")
        match_index: Optional[int] = None
        match_similarity = 0.0
        if text:
            for index, previous in enumerate(kept):
                previous_text = kept_texts[index]
                length_ratio = min(len(text), len(previous_text)) / max(len(text), len(previous_text), 1)
                if length_ratio < 0.85:
                    continue
                title_similarity = difflib.SequenceMatcher(None, title, kept_titles[index]).ratio()
                if title_similarity < 0.86:
                    continue
                similarity = (
                    1.0 if text == previous_text
                    else difflib.SequenceMatcher(None, text, previous_text).ratio()
                )
                if similarity >= 0.92 and similarity > match_similarity:
                    match_index = index
                    match_similarity = similarity
        if match_index is None:
            kept.append(article)
            kept_titles.append(title)
            kept_texts.append(text)
            continue

        previous = kept[match_index]
        if len(text) > len(kept_texts[match_index]) * 1.05:
            representative, duplicate = article, previous
            old_url = str(previous.get("url") or "")
            new_url = str(article.get("url") or "")
            kept[match_index] = article
            kept_titles[match_index] = title
            kept_texts[match_index] = text
            for prior_copy in copies:
                if prior_copy.get("duplicate_of_url") == old_url:
                    prior_copy["duplicate_of_url"] = new_url
                    prior_copy["filter_detail"] = (
                        f"{float(prior_copy.get('text_similarity') or 0):.1%} full-text similarity; "
                        f"retained source: {new_url}"
                    )
        else:
            representative, duplicate = previous, article
        marked = dict(duplicate)
        marked["filter_reason"] = "near-duplicate extracted article text"
        marked["duplicate_of_url"] = str(representative.get("url") or "")
        marked["text_similarity"] = round(match_similarity, 4)
        marked["filter_detail"] = (
            f"{match_similarity:.1%} full-text similarity; retained source: {marked['duplicate_of_url']}"
        )
        copies.append(marked)
    return kept, copies


def _semantic_dedupe_articles(
    articles: List[Dict[str, Any]],
    helper_client: ChatClient,
    *,
    cancel_check: Optional[Callable[[], bool]] = None,
    progress_log: Optional[Callable[[str], None]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Find paraphrased or excerpted copies before individual Luna scorecards.

    Embeddings only nominate pairs. Luna must confirm that the shorter article
    contributes no distinct defensive reporting before it can be suppressed.
    Any embedding or comparison failure leaves the articles in the pool.
    """
    if len(articles) < 2:
        return articles, []
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        return articles, []
    try:
        import numpy as np
    except ImportError:
        if progress_log:
            progress_log("step 2 research | semantic duplicate check skipped: NumPy unavailable")
        return articles, []

    def chunks(text: str) -> List[str]:
        words = re.findall(r"\S+", text)
        if not words:
            return []
        if len(words) <= 190:
            return [" ".join(words)]
        starts = list(range(0, len(words), 155))
        result = [" ".join(words[start:start + 190]) for start in starts]
        if len(result) > 1 and len(result[-1].split()) < 60:
            result[-1] = " ".join(words[-190:])
        return result

    article_chunks = [chunks(str(item.get("deep_text") or "")) for item in articles]
    all_chunks: List[str] = []
    spans: List[Tuple[int, int]] = []
    for group in article_chunks:
        start = len(all_chunks)
        all_chunks.extend(group)
        spans.append((start, len(all_chunks)))
    if not all_chunks:
        return articles, []

    try:
        vectors_by_index: List[Optional[List[float]]] = [None] * len(all_chunks)
        for start in range(0, len(all_chunks), 96):
            if cancel_check and cancel_check():
                raise RuntimeError("Article search cancelled.")
            batch = all_chunks[start:start + 96]
            response = _retry_until_deadline(
                lambda: _http_json(
                    "https://api.openai.com/v1/embeddings",
                    method="POST",
                    headers={"Authorization": f"Bearer {api_key}"},
                    payload={
                        "model": ARTICLE_DEDUPE_EMBEDDING_MODEL,
                        "input": batch,
                        "dimensions": 256,
                        "encoding_format": "float",
                    },
                    timeout=35,
                ),
                deadline_s=45,
                label="semantic duplicate embeddings",
                rate_limit_reason="too many embedding API calls (rate limited)",
                retryable=_is_retryable_model_error,
                max_retries=1,
                cancel_check=cancel_check,
                progress_log=progress_log,
            )
            for row in response.get("data", []):
                index = int(row["index"])
                if 0 <= index < len(batch):
                    vectors_by_index[start + index] = row["embedding"]
        if any(vector is None for vector in vectors_by_index):
            raise RuntimeError("embedding response omitted article passages")
        vectors = np.asarray(vectors_by_index, dtype=np.float32)
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        vectors /= np.maximum(norms, 1e-8)
    except Exception as exc:
        if cancel_check and cancel_check():
            raise RuntimeError("Article search cancelled.") from exc
        if progress_log:
            progress_log(f"step 2 research | semantic duplicate check skipped: {exc}")
        return articles, []

    lengths = [len(str(item.get("deep_text") or "")) for item in articles]
    article_dates = [
        _try_parse_date_string(str(item.get("published_date") or ""))
        for item in articles
    ]
    suspected: List[Tuple[float, int, int, float]] = []
    for short_index, _short_article in enumerate(articles):
        short_start, short_end = spans[short_index]
        if short_end == short_start:
            continue
        for long_index, _long_article in enumerate(articles):
            if short_index == long_index or lengths[short_index] > lengths[long_index]:
                continue
            if lengths[short_index] == lengths[long_index] and short_index > long_index:
                continue
            long_start, long_end = spans[long_index]
            if long_end == long_start:
                continue
            passage_scores = (
                vectors[short_start:short_end] @ vectors[long_start:long_end].T
            ).max(axis=1)
            coverage = float(passage_scores.mean())
            short_date = article_dates[short_index]
            long_date = article_dates[long_index]
            within_two_days_or_undated = (
                short_date is None or long_date is None
                or abs((short_date - long_date).days) <= 2
            )
            if coverage > 0.85 or (coverage > 0.82 and within_two_days_or_undated):
                suspected.append((coverage, short_index, long_index, coverage))
    if progress_log:
        progress_log(f"step 2 research | semantic duplicate candidates={len(suspected)}")
    if not suspected:
        return articles, []

    def confirm(pair: Tuple[float, int, int, float]) -> Optional[Tuple[int, int, str, float]]:
        _, short_index, long_index, coverage = pair
        shorter = articles[short_index]
        longer = articles[long_index]
        prompt = f"""Compare these two complete extracted articles about the same NBA team. Decide whether one can be removed without losing any distinct, useful defensive reporting.

Return redundant=true only if one article's specific defensive observations, player details, metrics, and adjustments are all present in the other. If each article adds distinct useful defensive information, or you are uncertain, return redundant=false and keep="both".

When redundant=true, choose keep="A" or keep="B" based on which article has the fuller, cleaner defensive reporting. Ignore ads, navigation, and unrelated boilerplate. When the reporting is equivalent, prefer the original publication when the supplied text or source attribution identifies it. Do not use title or date as evidence that the reporting is identical.

If the article you would discard contains any distinct useful defensive detail, return redundant=false, keep="both", and list those details in distinctive_defensive_details_in_discarded. Otherwise return an empty list for that field.

Return JSON: {{"redundant": false, "keep": "both", "distinctive_defensive_details_in_discarded": [], "reason": "brief explanation"}}

ARTICLE A
Title: {str(shorter.get('title') or '')}
URL: {str(shorter.get('url') or '')}
Text:
{str(shorter.get('deep_text') or '')}

ARTICLE B
Title: {str(longer.get('title') or '')}
URL: {str(longer.get('url') or '')}
Text:
{str(longer.get('deep_text') or '')}"""
        try:
            result = _retry_until_deadline(
                lambda: helper_client.complete_json(
                    [{"role": "system", "content": "Return only valid JSON. Be conservative about removing an article."},
                     {"role": "user", "content": prompt}],
                    reasoning_effort=HELPER_REASONING_EFFORT,
                ),
                deadline_s=LUNA_RETRY_DEADLINE_S,
                label=f"Luna duplicate comparison {short_index + 1}/{long_index + 1}",
                rate_limit_reason="too many Luna API calls (rate limited)",
                retryable=_is_retryable_model_error,
                max_retries=LUNA_MAX_RETRIES,
                cancel_check=cancel_check,
                progress_log=progress_log,
            )
            reason = str(result.get("reason") or "").strip()
            keep = str(result.get("keep") or "").strip().upper()
            distinctive = result.get("distinctive_defensive_details_in_discarded")
            if result.get("redundant") is not True or keep not in {"A", "B"} or distinctive != [] or not reason:
                return None
            return (
                (long_index, short_index, reason, coverage)
                if keep == "A" else (short_index, long_index, reason, coverage)
            )
        except Exception as exc:
            if cancel_check and cancel_check():
                raise RuntimeError("Article search cancelled.") from exc
            if progress_log:
                progress_log(f"step 2 research | Luna duplicate comparison failed; kept both articles | reason={exc}")
            return None

    confirmations: List[Tuple[int, int, str, float]] = []
    with ThreadPoolExecutor(max_workers=min(5, len(suspected))) as executor:
        futures = [executor.submit(confirm, pair) for pair in suspected]
        for future in as_completed(futures):
            decision = future.result()
            if decision is not None:
                confirmations.append(decision)

    confirmed: Dict[int, Tuple[int, str, float]] = {}
    protected_kept: set[int] = set()
    for drop_index, keep_index, reason, coverage in sorted(confirmations, key=lambda item: item[3], reverse=True):
        if drop_index in confirmed or drop_index in protected_kept or keep_index in confirmed:
            continue
        confirmed[drop_index] = (keep_index, reason, coverage)
        protected_kept.add(keep_index)

    kept: List[Dict[str, Any]] = []
    copies: List[Dict[str, Any]] = []
    for index, article in enumerate(articles):
        if index not in confirmed:
            kept.append(article)
            continue
        target_index, reason, coverage = confirmed[index]
        target = articles[target_index]
        marked = dict(article)
        marked["filter_reason"] = "semantic duplicate extracted article text"
        marked["duplicate_of_url"] = str(target.get("url") or "")
        marked["text_similarity"] = round(coverage, 4)
        marked["filter_detail"] = (
            f"Luna chose the retained article for its defensive reporting and extraction quality. "
            f"{reason} Passage similarity: {coverage:.1%}."
        ).strip()
        copies.append(marked)
    if progress_log:
        progress_log(f"step 2 research | semantic duplicate check complete | copies={len(copies)} kept={len(kept)}")
    return kept, copies


def _collapse_contained_article_excerpts(
    articles: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Remove a shorter extraction that is substantially copied from a longer one."""
    word_lists = [re.findall(r"[a-z0-9]+", str(item.get("deep_text") or "").lower()) for item in articles]
    shingles = [set(zip(words, words[1:], words[2:], words[3:], words[4:])) for words in word_lists]
    lengths = [len(words) for words in word_lists]
    copies_by_index: Dict[int, Tuple[int, float]] = {}
    for short_index, short_shingles in enumerate(shingles):
        if not short_shingles:
            continue
        best: Optional[Tuple[int, float]] = None
        for long_index, long_shingles in enumerate(shingles):
            if short_index == long_index or lengths[short_index] >= lengths[long_index]:
                continue
            overlap = len(short_shingles & long_shingles)
            containment = overlap / len(short_shingles)
            if overlap >= 100 and containment >= 0.93 and (
                best is None or lengths[long_index] > lengths[best[0]]
            ):
                best = (long_index, containment)
        if best is not None:
            copies_by_index[short_index] = best

    def retained_index(index: int) -> int:
        while index in copies_by_index:
            index = copies_by_index[index][0]
        return index

    kept: List[Dict[str, Any]] = []
    copies: List[Dict[str, Any]] = []
    for index, article in enumerate(articles):
        if index not in copies_by_index:
            kept.append(article)
            continue
        target_index, containment = copies_by_index[index]
        target = articles[retained_index(target_index)]
        marked = dict(article)
        marked["filter_reason"] = "near-duplicate extracted article text"
        marked["duplicate_of_url"] = str(target.get("url") or "")
        marked["text_similarity"] = round(containment, 4)
        marked["filter_detail"] = (
            f"{containment:.1%} of the shorter article's five-word sequences also appear "
            f"in the retained article: {marked['duplicate_of_url']}"
        )
        copies.append(marked)
    return kept, copies


def build_offense_research(
    stats_client: NBAStatsLiteClient,
    players: List[str],
    season: str,
    offensive_team: str = "",
    failure_log: Optional[Callable[[str], None]] = None,
) -> Tuple[str, List[Dict[str, Any]]]:
    blocks = []
    season = _format_season(season)
    shared_player_rows: Optional[List[Dict[str, Any]]] = None
    shared_base_rows: Optional[List[Dict[str, Any]]] = None
    shared_synergy_rows: Optional[Dict[str, List[Dict[str, Any]]]] = None
    base_scope = "Full Season"
    try:
        shared_player_rows = stats_client._load_players(season)
        print(f"[offense] shared player directory loaded once for season={season} rows={len(shared_player_rows)}", flush=True)
    except Exception as exc:
        print(f"[offense] shared player directory failed season={season} error={exc}", flush=True)
        if failure_log:
            failure_log(f"NBA player directory: {exc}")
    try:
        shared_base_rows = stats_client._load_league_player_stats(season, "Base")
    except Exception as exc:
        print(f"[offense] shared full-season base stats failed season={season} error={exc}", flush=True)
        if failure_log:
            failure_log(f"NBA base stats: {exc}")
    try:
        shared_synergy_rows = stats_client._load_player_synergy_rows(season)
        total_synergy_rows = sum(len(rows) for rows in shared_synergy_rows.values())
        print(f"[offense] shared synergy rows loaded once for season={season} play_types={len(shared_synergy_rows)} rows={total_synergy_rows}", flush=True)
    except Exception as exc:
        print(f"[offense] shared synergy rows failed season={season} error={exc}", flush=True)
        if failure_log:
            failure_log(f"NBA Synergy rows: {exc}")
    for player in players:
        player_name, player_note = _offensive_player_name_and_note(player)
        blocks.append(
            "\n".join(
                [
                    f"PLAYER: {player_name}",
                    *([f"PLAYER NOTE: {player_note}"] if player_note else []),
                    f"STAT SEASON: {season}",
                    "Analyst PLAN: Use the model's own trained basketball knowledge plus provided structured stats.",
                    "STRUCTURED STATS: " + stats_client.player_scoring_profile(
                        player_name,
                        season,
                        preferred_team=offensive_team,
                        player_rows=shared_player_rows,
                        shared_base_rows=shared_base_rows,
                        shared_synergy_rows=shared_synergy_rows,
                        base_scope=base_scope,
                    ),
                ]
            )
        )
    return "\n\n".join(blocks), []



_SHARED_DEFENSE_SEARCH_LOCK = threading.Lock()
_SHARED_DEFENSE_SEARCH: Dict[Tuple[Any, ...], Dict[str, Any]] = {}


def _shared_defense_search_stage(
    key: Optional[Tuple[Any, ...]],
    build: Callable[[], Dict[str, Any]],
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    if key is None:
        return build()
    with _SHARED_DEFENSE_SEARCH_LOCK:
        entry = _SHARED_DEFENSE_SEARCH.get(key)
        owner = entry is None
        if owner:
            entry = {"ready": threading.Event(), "created_at": time.time()}
            _SHARED_DEFENSE_SEARCH[key] = entry
            if len(_SHARED_DEFENSE_SEARCH) > 16:
                oldest = sorted(_SHARED_DEFENSE_SEARCH, key=lambda item: _SHARED_DEFENSE_SEARCH[item]["created_at"])
                for old_key in oldest:
                    if old_key != key and _SHARED_DEFENSE_SEARCH[old_key]["ready"].is_set():
                        del _SHARED_DEFENSE_SEARCH[old_key]
                        break
    if owner:
        try:
            entry["result"] = build()
        except Exception as exc:
            entry["error"] = str(exc)
            entry["ready"].set()
            with _SHARED_DEFENSE_SEARCH_LOCK:
                if _SHARED_DEFENSE_SEARCH.get(key) is entry:
                    del _SHARED_DEFENSE_SEARCH[key]
            raise
        finally:
            entry["ready"].set()
    else:
        while not entry["ready"].wait(0.5):
            if cancel_check and cancel_check():
                raise RuntimeError("Article search cancelled.")
        if entry.get("error"):
            raise RuntimeError(f"Shared article search failed: {entry['error']}")
    return copy.deepcopy(entry["result"])


def build_defense_research(
    stats_client: NBAStatsLiteClient,
    team: str,
    lineup: List[str],
    coach_context: str,
    injuries: List[str],
    season: str,
    brave: BraveSearchClient,
    exa: ExaSearchClient,
    *,
    defensive_bench: Optional[List[str]] = None,
    shot_zone_player: str = "",
    shot_zone_presence: str = "all",
    synergy_scope: str = "season",
    synergy_player: str = "",
    synergy_presence: str = "all",
    scorecards_only: bool = False,
    report_paused: bool = False,
    reuse_saved_research: bool = False,
    reuse_lane: Optional[int] = None,
    shared_group_id: Optional[str] = None,
    progress_log: Optional[Callable[[str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    audit_log: Optional[Dict[str, Any]] = None,
) -> Tuple[str, List[Dict[str, Any]], Dict[str, Any], Dict[str, Any]]:
    def log_progress(message: str) -> None:
        if cancel_check and cancel_check():
            raise RuntimeError("Article search cancelled.")
        if progress_log:
            progress_log(message)

    helper_client = build_helper_client()
    final_research_client = None if scorecards_only else build_chat_client(FINAL_RESEARCH_MODEL)
    if audit_log is not None:
        model_calls = audit_log.setdefault("model_calls", [])
        helper_client = RecordedResearchClient(helper_client, model_calls)
        if final_research_client is not None:
            final_research_client = RecordedResearchClient(final_research_client, model_calls)
    try:
        stats_line = stats_client.team_defense_profile(
            team,
            season,
            lineup,
            "Use provided metrics, article research, and the model's own basketball knowledge of individual defenders to infer defensive scheme tendencies, coverage behavior, and the most attackable/resistant areas of the defense, while accounting for any user-stated injuries or lineup changes.",
            shot_zone_player=shot_zone_player,
            shot_zone_presence=shot_zone_presence,
            synergy_scope=synergy_scope,
            synergy_player=synergy_player,
            synergy_presence=synergy_presence,
        )
    except Exception as exc:
        raise AnalysisSourceError("NBA data", f"Defensive stats failed: {exc}") from exc
    defensive_bench = defensive_bench or []
    if reuse_saved_research and not defensive_bench and shot_zone_presence == "all" and synergy_scope == "season" and synergy_presence == "all":
        cached_research = _find_saved_defense_research(team, season, reuse_lane)
        if cached_research:
            final_sources = _coerce_source_list(cached_research.get("final_sources"))
            passed_sources = cached_research.get("passed_sources")
            luna_report = str(cached_research.get("luna_report") or "").strip()
            block = "\n".join(
                [
                    f"DEFENSIVE TEAM: {team}",
                    f"SEASON TARGET: {season}",
                    f"LINEUP CONTEXT: {', '.join(lineup) if lineup else 'Not provided'}",
                    f"BENCH CONTEXT: {', '.join(defensive_bench) if defensive_bench else 'Not provided'}",
                    f"COACH CONTEXT: {coach_context.strip() or 'Not provided'}",
                    f"INJURY CONTEXT: {', '.join(injuries) if injuries else 'None reported'}",
                    _format_final_sources_block("SELECTED DEFENSE ARTICLES:", final_sources),
                ]
            )
            source_debug = {
                "reused_saved_research": True,
                "selection_model": FINAL_RESEARCH_MODEL,
                "report_model": FINAL_RESEARCH_MODEL,
                "selection_paused": False,
                "report_paused": False,
                "cache_saved_at": cached_research.get("saved_at", ""),
                "cache_lane": cached_research.get("lane", reuse_lane or 1),
                "structured_stats": stats_line,
                "queries": [],
                "pulled": [],
                "cleaned": [],
                "date_filtered": [],
                "deduplicated": [],
                "filtered_out": [],
                "passed": _serialize_source_items(passed_sources) if passed_sources is not None else None,
                "final": _serialize_source_items(final_sources),
                "report": luna_report,
            }
            cache_payload = {
                "team": _canonical_team_name(team),
                "season": _format_season(season),
                "source_cutoff": DEFENSE_SOURCE_CUTOFF.isoformat(),
                "research_date": _defense_research_date().isoformat(),
                "research_format": DEFENSE_RESEARCH_FORMAT,
                "final_sources": _serialize_source_items(final_sources),
                "passed_sources": _serialize_source_items(passed_sources) if passed_sources is not None else None,
                "luna_report": luna_report,
                "structured_stats": stats_line,
            }
            return block, final_sources, source_debug, cache_payload

    if not brave.api_key or not exa.api_key:
        raise RuntimeError("BRAVE_API_KEY and EXA_API_KEY are required for article search.")

    scheme_queries = _defense_scheme_queries(team, season, coach_context)
    lineup_queries = _defense_context_queries(team, lineup, injuries, season, coach_context)
    exa_scheme_queries, exa_context_queries = _exa_defense_queries(team, coach_context)
    query_debug = (
        [f"Brave: {query}" for query in scheme_queries]
        + [f"Exa (up to {count}): {query}" for query, count in zip(exa_scheme_queries, EXA_SCHEME_RESULT_COUNTS)]
        + [f"Brave: {query}" for query in lineup_queries]
        + [f"Exa (up to {count}): {query}" for query, count in zip(exa_context_queries, EXA_CONTEXT_RESULT_COUNTS)]
    )
    if audit_log is not None:
        audit_log["queries"] = query_debug
    def prepare_articles() -> Dict[str, Any]:
        log_progress("step 2 research | pooling sources start")
        raw = _pool_defense_sources(
            scheme_queries, lineup_queries, exa_scheme_queries, exa_context_queries,
            brave, exa, cancel_check,
        )
        cleaned = [item for item in raw if not _is_junk_result(item)]
        log_progress(f"step 2 research | pooling sources complete | raw={len(raw)} cleaned={len(cleaned)}")
        log_progress("step 2 research | date filtering start")
        dates_by_url: Dict[Tuple[str, str], date] = {}
        for item in cleaned:
            inferred = _infer_source_date(item, reference_date=date.today())
            if inferred:
                dates_by_url.setdefault(_source_identity_key(item), inferred)
        date_filtered: List[Dict[str, Any]] = []
        date_cutoff_filtered: List[Dict[str, Any]] = []
        for item in cleaned:
            inferred_date = dates_by_url.get(_source_identity_key(item))
            if inferred_date is not None and inferred_date < DEFENSE_SOURCE_CUTOFF:
                marked = dict(item)
                marked["filter_reason"] = "date outside search range"
                date_cutoff_filtered.append(marked)
                continue
            dated_item = dict(item)
            if inferred_date:
                dated_item["published_date"] = inferred_date.isoformat()
            else:
                dated_item["date_needs_verification"] = True
            date_filtered.append(dated_item)
        deduplicated: List[Dict[str, Any]] = []
        duplicate_filtered: List[Dict[str, Any]] = []
        seen_keys: set[Tuple[str, str]] = set()
        for item in date_filtered:
            key = _source_identity_key(item)
            if key in seen_keys:
                marked = dict(item)
                marked["filter_reason"] = "duplicate article URL already found"
                duplicate_filtered.append(marked)
                continue
            seen_keys.add(key)
            deduplicated.append(item)
        log_progress(f"step 2 research | date filtering complete | kept={len(deduplicated)}")
        low_value_filtered = _mark_filtered_sources(raw, cleaned, "low-value/junk source filtered out")
        log_progress("step 2 research | source enrichment start")
        extracted, extraction_filtered_out = _deep_read_defense_sources_with_filtered(
            deduplicated, use_browser=False, progress_log=progress_log, cancel_check=cancel_check,
        )
        log_progress(f"step 2 research | source enrichment complete | passed={len(extracted)} filtered={len(extraction_filtered_out)}")
        verified_articles: List[Dict[str, Any]] = []
        for item in extracted:
            article_date = (
                _try_parse_date_string(str(item.get("published_date") or ""))
                if item.get("date_needs_verification")
                else _infer_source_date(item, reference_date=date.today())
            )
            if article_date is None or article_date < DEFENSE_SOURCE_CUTOFF:
                marked = dict(item)
                marked["filter_reason"] = (
                    "publication date not found on article page" if article_date is None
                    else "date outside search range"
                )
                date_cutoff_filtered.append(marked)
                continue
            item.pop("date_needs_verification", None)
            item["published_date"] = article_date.isoformat()
            verified_articles.append(item)
        extracted = verified_articles
        verified_dates_by_key = {
            _source_identity_key(item): item["published_date"] for item in extracted
        }
        date_filtered = [
            {**item, "published_date": verified_dates_by_key[_source_identity_key(item)]}
            if item.get("date_needs_verification") and _source_identity_key(item) in verified_dates_by_key
            else item
            for item in date_filtered
            if not item.get("date_needs_verification") or _source_identity_key(item) in verified_dates_by_key
        ]
        candidates, content_duplicate_filtered_out = _collapse_near_duplicate_articles(extracted)
        log_progress(
            f"step 2 research | full-text deduplication complete | "
            f"unique={len(candidates)} copies={len(content_duplicate_filtered_out)}"
        )
        candidates, literal_copies = _collapse_contained_article_excerpts(candidates)
        content_duplicate_filtered_out.extend(literal_copies)
        log_progress(
            f"step 2 research | excerpt containment complete | "
            f"unique={len(candidates)} copies={len(literal_copies)}"
        )
        candidates, semantic_copies = _semantic_dedupe_articles(
            candidates, helper_client, cancel_check=cancel_check, progress_log=progress_log,
        )
        content_duplicate_filtered_out.extend(semantic_copies)
        log_progress(f"step 2 research | Luna full-article review start | candidates={len(candidates)}")
        _select_final_defense_articles(
            helper_client, None, team, lineup, coach_context, season, candidates,
            scorecards_only=True, cancel_check=cancel_check, progress_log=progress_log,
        )
        return {
            "raw": raw, "cleaned": cleaned, "date_filtered": date_filtered,
            "date_cutoff_filtered": date_cutoff_filtered, "deduplicated": deduplicated,
            "duplicate_filtered": duplicate_filtered, "low_value_filtered": low_value_filtered,
            "extraction_filtered_out": extraction_filtered_out,
            "content_duplicate_filtered_out": content_duplicate_filtered_out,
            "candidates": candidates,
        }

    shared_key = (
        shared_group_id, DEFENSE_RESEARCH_FORMAT, _canonical_team_name(team),
        _format_season(season), tuple(lineup), tuple(defensive_bench), coach_context.strip(), tuple(injuries),
    ) if shared_group_id else None
    stage = _shared_defense_search_stage(shared_key, prepare_articles, cancel_check)
    raw = stage["raw"]
    cleaned = stage["cleaned"]
    date_filtered = stage["date_filtered"]
    date_cutoff_filtered = stage["date_cutoff_filtered"]
    deduplicated = stage["deduplicated"]
    duplicate_filtered = stage["duplicate_filtered"]
    low_value_filtered = stage["low_value_filtered"]
    extraction_filtered_out = stage["extraction_filtered_out"]
    content_duplicate_filtered_out = stage["content_duplicate_filtered_out"]
    candidates = stage["candidates"]
    if audit_log is not None:
        audit_log["pulled"] = raw
        audit_log["candidate_articles"] = candidates
        audit_log["content_duplicate_articles"] = content_duplicate_filtered_out
        audit_log["candidate_ids"] = {f"r{index}": article.get("url", "") for index, article in enumerate(candidates, start=1)}
    def select_lane_1_articles() -> Dict[str, Any]:
        selected = _select_final_defense_articles(
            helper_client,
            final_research_client,
            team,
            lineup,
            coach_context,
            season,
            candidates,
            selection_lane=1,
            scorecards_only=scorecards_only,
            cancel_check=cancel_check,
            progress_log=progress_log,
        )
        return {"selected": selected, "candidates": candidates}

    selection_key = (*shared_key, "lane-1-final-selection") if shared_key and not scorecards_only else None
    selection_result = _shared_defense_search_stage(selection_key, select_lane_1_articles, cancel_check)
    selected_articles = selection_result["selected"]
    candidates = selection_result["candidates"]
    passed_articles = [item for item in candidates if (item.get("luna_assessment") or {}).get("useful") is True]
    if audit_log is not None:
        audit_log["candidate_articles"] = candidates
        audit_log["selected_articles"] = _serialize_source_items(selected_articles)
    if not scorecards_only:
        log_progress(f"step 2 research | {FINAL_RESEARCH_MODEL} final selection complete | selected={len(selected_articles)}")
    selection_filtered_out = _mark_filtered_sources(
        candidates,
        passed_articles if scorecards_only else selected_articles,
        f"not selected by Opus for final {FINAL_DEFENSE_ARTICLE_COUNT}",
    )
    for item in selection_filtered_out:
        if item.get("luna_error"):
            item["filter_reason"] = f"Luna review failed: {item['luna_error']}"
        elif (item.get("luna_assessment") or {}).get("useful") is False:
            item["filter_reason"] = f"Luna found insufficient defensive information about {team}"
    luna_report = ""
    if not scorecards_only and not report_paused:
        if final_research_client is None:
            raise RuntimeError("A report model is required for a full research run.")
        luna_report = _write_combined_defense_report(
            final_research_client,
            team,
            season,
            lineup,
            injuries,
            selected_articles,
            defensive_bench=defensive_bench,
            coach_context=coach_context,
            cancel_check=cancel_check,
            progress_log=progress_log,
        )
        log_progress(f"step 2 research | {FINAL_RESEARCH_MODEL} combined scout report complete | articles={len(selected_articles)}")
    elif report_paused:
        log_progress("step 2 research | combined scout report paused for search-only testing")
    block = "\n".join(
            [
                f"DEFENSIVE TEAM: {team}",
                f"SEASON TARGET: {season}",
                f"LINEUP CONTEXT: {', '.join(lineup) if lineup else 'Not provided'}",
                f"BENCH CONTEXT: {', '.join(defensive_bench) if defensive_bench else 'Not provided'}",
                f"COACH CONTEXT: {coach_context.strip() or 'Not provided'}",
                f"INJURY CONTEXT: {', '.join(injuries) if injuries else 'None reported'}",
                _format_final_sources_block(
                    "LUNA-APPROVED ARTICLES:" if scorecards_only else "SELECTED DEFENSE ARTICLES:",
                    passed_articles if scorecards_only else selected_articles,
                ),
            ]
        )
    source_debug = {
        "selection_model": "" if scorecards_only else FINAL_RESEARCH_MODEL,
        "report_model": "" if scorecards_only or report_paused else FINAL_RESEARCH_MODEL,
        "selection_paused": scorecards_only,
        "report_paused": report_paused,
        "structured_stats": stats_line,
        "queries": query_debug,
        "pulled": _serialize_source_items(raw),
        "cleaned": _serialize_source_items(cleaned),
        "date_filtered": _serialize_source_items(date_filtered),
        "deduplicated": _serialize_source_items(deduplicated),
        "extracted_unique": _serialize_source_items(candidates),
        "filtered_out": _serialize_source_items(
            low_value_filtered
            + date_cutoff_filtered
            + duplicate_filtered
            + extraction_filtered_out
            + content_duplicate_filtered_out
            + selection_filtered_out
        ),
        "passed": _serialize_source_items(passed_articles),
        "final": _serialize_source_items(selected_articles),
        "report": luna_report,
    }
    cache_payload = {
        "team": _canonical_team_name(team),
        "season": _format_season(season),
        "source_cutoff": DEFENSE_SOURCE_CUTOFF.isoformat(),
        "research_date": _defense_research_date().isoformat(),
        "research_format": DEFENSE_RESEARCH_FORMAT,
        "final_sources": _serialize_source_items(selected_articles),
        "passed_sources": _serialize_source_items(passed_articles),
        "luna_report": luna_report,
        "structured_stats": stats_line,
    }
    return block, _serialize_source_items(selected_articles), source_debug, cache_payload


def _build_step_1_prompt(
    request: Any,
    step_1_research: str,
    *,
    current_season: str = "",
    current_team: str = "",
) -> str:
    context_lines = []
    if current_season:
        context_lines.append(f"Current NBA season: {current_season}")
    if current_team:
        context_lines.append(f"Current team for every listed player: {current_team}")
    context = "\n".join(context_lines) + "\n\n" if context_lines else ""
    prompt = f"""{context}Player context:
{step_1_research}

Explore in depth the methodology behind how these players score:
{", ".join(request.offensive_players)}

"""
    has_notes = any(_offensive_player_name_and_note(player)[1] for player in request.offensive_players)
    prompt += "Use your basketball knowledge of each player's offensive archetype, tendencies, and shot-creation style. "
    if has_notes:
        prompt += "Account for the stated lineup and role changes. "
    prompt += "Treat the stated current team and listed players as authoritative, even if a player's past team differs. I have my own data and numbers to look at, so stick to descriptive and scout-like information if possible. Don't waste time drawing visuals or illustrations.\n"
    return prompt


def _strip_step_1_source_links(answer: str) -> str:
    """Clean citations, URLs, and embeds from a pasted Step 1 answer."""
    text = answer or ""
    text = re.sub(
        r"(?:[ \t]+\[[^\]\n]+\]\(https?://[^)\n]+\))+[ \t]*(?=\n|$)",
        "",
        text,
        flags=re.IGNORECASE | re.MULTILINE,
    )

    # Remove image markdown with balanced parentheses, including nested favicon links.
    image_start = re.compile(r"!?\[image\]\\?\(", re.IGNORECASE)
    while match := image_start.search(text):
        depth = 1
        end = match.end()
        while end < len(text) and depth:
            if text[end] == "(":
                depth += 1
            elif text[end] == ")":
                depth -= 1
            end += 1
        text = text[:match.start()] + text[end:]

    # Remove square-bracketed text, including nested citation/link labels.
    while re.search(r"\[[^\[\]]*\]", text):
        text = re.sub(r"\[[^\[\]]*\]", "", text)

    # Remove URLs and standalone citation badges while retaining the prose.
    text = re.sub(r"https?://\S+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"(?im)^\s*(?:[A-Z][A-Za-z0-9.&'’-]*(?:\s+[A-Z][A-Za-z0-9.&'’-]*)*)\+\d+\s*$", "", text)
    text = re.sub(r"\[\s*\]|\(\s*\)|[ \t]+([,.;:!?])", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _build_final_ranking_messages(
    request: AnalysisRequest,
    step_1_answer: str,
    defense_report: str,
) -> List[Dict[str, str]]:
    ranking_prompt = """Using the offensive player breakdown and defensive scout report, rank the offensive players by how favorable this defense is for the ways they normally score, compared with a typical NBA defense. Who has the strongest scoring-style matchup?
Consider the full reports when judging each player's matchup. Apply the user-provided defensive lineup, bench and injuries as current context.
Defensive lineup: {lineup}
Defensive bench: {bench}
Defensive injuries: {injuries}"""
    return [
        {
            "role": "user",
            "content": f"""Rank every player explicitly listed for {request.offensive_team}: {', '.join(request.offensive_players)}. Treat this lineup as authoritative regardless of past team affiliations.

Use the Step 1 {request.offensive_team} offensive player profiles and Step 2 {request.defensive_team} defense scout report below.

Offensive player breakdown:
{step_1_answer}

FINAL DEFENSE SCOUT REPORT:
{defense_report or 'No usable defense articles were selected.'}

{ranking_prompt.format(
    lineup=", ".join(request.defensive_lineup) or "Not provided",
    bench=", ".join(request.defensive_bench) or "Not provided",
    injuries=", ".join(request.injuries) or "None reported",
)}
""",
        },
    ]


def _build_checkpoint_payload(
    *,
    last_completed_step: int,
    step_1_research: str,
    step_1_answer: str,
    step_2_research: str,
    step_2_answer: str,
    step_3_answer: str,
    source_debug: Optional[Dict[str, Any]],
    defense_research_cache: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    return {
        "workflow_version": 4,
        "last_completed_step": max(0, min(last_completed_step, 3)),
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "steps": {
            "1": {"research": step_1_research, "answer": step_1_answer},
            "2": {"research": step_2_research, "answer": step_2_answer},
            "3": {"research": "", "answer": step_3_answer},
        },
        "source_debug": source_debug or None,
        "defense_research_cache": defense_research_cache or None,
    }


def _lane_log(request: AnalysisRequest, message: str) -> None:
    lane = request.run_lane if request.run_lane in (1, 2, 3) else "-"
    group = str(request.run_group_id or "")[:8] or "no-group"
    line = f"[group={group} lane={lane}] {message}"
    logger.info(line)
    print(line, flush=True)


def run_three_step_analysis(request: AnalysisRequest, emit: Optional[Callable[..., None]] = None, cancel_check: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
    _lane_log(request, f"analysis start | model={request.model} | reasoning={request.reasoning_effort}")
    openai_client = build_chat_client(request.model)
    manual_report = request.step_2_manual_answer.strip()
    started_at = time.time()

    messages: List[Dict[str, str]] = []
    step_1_research = ""
    step_1_answer = ""
    step_2_research = ""
    step_2_answer = ""
    step_3_answer = ""
    defense_sources: List[Dict[str, Any]] = []
    defense_source_debug: Dict[str, Any] = {}
    defense_research_cache: Optional[Dict[str, Any]] = None
    last_completed_step = 0
    current_step = 1

    lane_entry = _find_saved_lane_entry(request.run_group_id, request.run_lane)
    checkpoint = _coerce_lane_checkpoint(lane_entry.get("checkpoint")) if isinstance(lane_entry, dict) else None
    if checkpoint and checkpoint.get("workflow_version") != 4:
        checkpoint = None
        _lane_log(request, "saved progress uses an older checkpoint format; starting fresh")
    if checkpoint and int(checkpoint.get("last_completed_step") or 0) > 0:
        last_completed_step = min(int(checkpoint.get("last_completed_step") or 0), 3)
        _lane_log(request, f"resuming from saved checkpoint after step {last_completed_step}")
        steps = _coerce_lane_steps(checkpoint.get("steps"))
        step_1_research = steps["1"]["research"]
        step_1_answer = steps["1"]["answer"]
        step_2_research = steps["2"]["research"]
        step_2_answer = steps["2"]["answer"]
        step_3_answer = steps["3"]["answer"]
        defense_source_debug = checkpoint.get("source_debug") or {}
        defense_research_cache = checkpoint.get("defense_research_cache") if isinstance(checkpoint.get("defense_research_cache"), dict) else None
        defense_sources = _coerce_source_list((defense_source_debug or {}).get("final"))
        keep_manual_report = bool(manual_report and step_2_answer == manual_report and defense_source_debug.get("manual"))
        if last_completed_step >= 2 and not keep_manual_report and (
            manual_report or not defense_research_cache
            or defense_research_cache.get("source_cutoff") != DEFENSE_SOURCE_CUTOFF.isoformat()
            or defense_research_cache.get("research_date") != _defense_research_date().isoformat()
            or defense_research_cache.get("research_format") != DEFENSE_RESEARCH_FORMAT
            or not str(defense_research_cache.get("luna_report") or "").strip()
        ):
            last_completed_step = 1
            step_2_research = ""
            step_2_answer = ""
            step_3_answer = ""
            defense_source_debug = {}
            defense_research_cache = None
            defense_sources = []
            _lane_log(request, "saved defense research uses an older format; rebuilding Step 2")
        elif last_completed_step >= 2 and not keep_manual_report:
            step_2_answer = str(defense_research_cache.get("luna_report") or "").strip()
        if emit:
            emit(
                "status",
                {
                    "title": "Resuming",
                    "detail": (f"Found saved progress through Step {last_completed_step}. Restarting from Step {last_completed_step + 1}."
                               if last_completed_step < 3 else "Finalizing the saved Step 3 ranking."),
                },
            )
        if last_completed_step >= 1 and step_1_research and step_1_answer:
            messages.append({"role": "user", "content": _build_step_1_prompt(request, step_1_research, current_season=request.season, current_team=request.offensive_team.strip())})
            messages.append({"role": "assistant", "content": step_1_answer})
    try:
        if last_completed_step < 1:
            if cancel_check and cancel_check():
                raise RuntimeError("Analysis cancelled.")
            current_step = 1
            if emit:
                emit("step_start", {"step": 1, "label": "How They Score", "phase": "research"})
            step_started_at = time.time()
            _lane_log(request, "step 1 research start")
            step_1_research = "\n".join(
                f"PLAYER: {name}" + (f" | CONTEXT: {note}" if note else "")
                for name, note in (_offensive_player_name_and_note(player) for player in request.offensive_players)
            )
            _lane_log(request, f"step 1 research complete in {time.time() - step_started_at:.1f}s")
            if emit:
                emit("step_complete", {"step": 1, "label": "How They Score", "phase": "research"})
                emit("step_start", {"step": 1, "label": "How They Score", "phase": "answer"})
            step_started_at = time.time()
            _lane_log(request, "step 1 answer start")
            step_1_prompt = _build_step_1_prompt(request, step_1_research, current_season=request.season, current_team=request.offensive_team.strip())
            messages.append({"role": "user", "content": step_1_prompt})
            saved_profiles = (
                _find_saved_offense_profiles(request.offensive_players, request.run_group_id)
                if request.reuse_saved_offense_profiles and not request.step_1_manual_answer.strip() else None
            )
            if request.step_1_manual_answer.strip():
                step_1_answer = request.step_1_manual_answer.strip()
                _lane_log(request, "step 1 used pasted ChatGPT answer")
            elif saved_profiles:
                step_1_answer = saved_profiles["answer"]
                _lane_log(request, f"step 1 reused saved offensive profiles from {saved_profiles['saved_at']}")
            else:
                if request.reuse_saved_offense_profiles:
                    _lane_log(request, "step 1 no matching saved offensive profiles; generating new profiles")
                step_1_answer = openai_client.complete(messages, reasoning_effort=request.reasoning_effort)
                _lane_log(request, f"step 1 answer complete in {time.time() - step_started_at:.1f}s")
            if request.step_1_manual_answer.strip():
                step_1_answer = _strip_step_1_source_links(step_1_answer)
            messages.append({"role": "assistant", "content": step_1_answer})
            last_completed_step = 1
            checkpoint_payload = _build_checkpoint_payload(
                last_completed_step=last_completed_step,
                step_1_research=step_1_research,
                step_1_answer=step_1_answer,
                step_2_research=step_2_research,
                step_2_answer=step_2_answer,
                step_3_answer=step_3_answer,
                source_debug=defense_source_debug,
                defense_research_cache=defense_research_cache,
            )
            save_lane_checkpoint(
                run_group_id=request.run_group_id,
                run_lane=request.run_lane,
                offensive_players=request.offensive_players,
                offensive_team=request.offensive_team,
                defensive_team=request.defensive_team,
                season=request.season,
                defensive_lineup=request.defensive_lineup,
                defensive_bench=request.defensive_bench,
                shot_zone_player=request.shot_zone_player,
                shot_zone_presence=request.shot_zone_presence,
                synergy_scope=request.synergy_scope,
                synergy_player=request.synergy_player,
                synergy_presence=request.synergy_presence,
                coach_context=request.coach_context,
                injuries=request.injuries,
                model=request.model,
                reasoning_effort=request.reasoning_effort,
                checkpoint=checkpoint_payload,
                defense_research_cache=defense_research_cache,
            )
            if emit:
                emit("step_complete", {"step": 1, "label": "How They Score", "phase": "answer"})
                emit("step_result", {"step": 1, "research": step_1_research, "answer": step_1_answer, "reused": bool(saved_profiles)})

        if last_completed_step < 2:
            if cancel_check and cancel_check():
                raise RuntimeError("Analysis cancelled.")
            current_step = 2
            if emit:
                emit("step_start", {"step": 2, "label": "Defense Profile", "phase": "research"})
            step_started_at = time.time()
            if manual_report:
                step_2_answer = manual_report
                step_2_research = "Used the pasted ChatGPT defense report."
                defense_source_debug = {"manual": True}
                _lane_log(request, "step 2 used pasted ChatGPT defense report")
                if emit:
                    emit("step_complete", {"step": 2, "label": "Defense Profile", "phase": "research"})
                    emit("step_start", {"step": 2, "label": "Defense Profile", "phase": "answer"})
            else:
                _lane_log(request, "step 2 research start")
                step_2_research, defense_sources, defense_source_debug, defense_research_cache = build_defense_research(
                    NBAStatsLiteClient(),
                    request.defensive_team,
                    [_offensive_player_name_and_note(player)[0] for player in request.defensive_lineup],
                    request.coach_context,
                    [],
                    request.season,
                    BraveSearchClient(os.getenv("BRAVE_API_KEY", "")),
                    ExaSearchClient(os.getenv("EXA_API_KEY", "")),
                    defensive_bench=[_offensive_player_name_and_note(player)[0] for player in request.defensive_bench],
                    shot_zone_player=request.shot_zone_player,
                    shot_zone_presence=request.shot_zone_presence,
                    synergy_scope=request.synergy_scope,
                    synergy_player=request.synergy_player,
                    synergy_presence=request.synergy_presence,
                    scorecards_only=False,
                    report_paused=False,
                    reuse_saved_research=request.reuse_saved_defense_research,
                    reuse_lane=1,
                    shared_group_id=request.run_group_id,
                    progress_log=lambda message: _lane_log(request, message),
                    cancel_check=cancel_check,
                )
                if emit:
                    filtered_sources = defense_source_debug.get("filtered_out") or []
                    article_failures = [item for item in filtered_sources if "extraction failed" in str(item.get("filter_reason") or "").lower()]
                    model_failures = [item for item in filtered_sources if str(item.get("filter_reason") or "").startswith("Luna review failed")]
                    if article_failures:
                        emit("warning", {"category": "Article research", "step": 2, "message": f"{len(article_failures)} article downloads failed; the analysis continued with available sources."})
                    if model_failures:
                        emit("warning", {"category": "Model", "step": 2, "message": f"{len(model_failures)} article reviews failed; the analysis continued with available sources."})
                _lane_log(request, f"step 2 research complete in {time.time() - step_started_at:.1f}s | final_sources={len(defense_sources)}")
                if emit:
                    emit("step_complete", {"step": 2, "label": "Defense Profile", "phase": "research"})
                    emit("step_start", {"step": 2, "label": "Defense Profile", "phase": "answer"})
                step_2_answer = str((defense_source_debug or {}).get("report") or "").strip()
                if not step_2_answer:
                    raise RuntimeError(f"{FINAL_RESEARCH_MODEL} returned no Step 2 defense scout report.")
                _lane_log(request, f"step 2 answer complete | {FINAL_RESEARCH_MODEL} scout report")
            last_completed_step = 2
            checkpoint_payload = _build_checkpoint_payload(
                last_completed_step=last_completed_step,
                step_1_research=step_1_research,
                step_1_answer=step_1_answer,
                step_2_research=step_2_research,
                step_2_answer=step_2_answer,
                step_3_answer=step_3_answer,
                source_debug=defense_source_debug,
                defense_research_cache=defense_research_cache,
            )
            save_lane_checkpoint(
                run_group_id=request.run_group_id,
                run_lane=request.run_lane,
                offensive_players=request.offensive_players,
                offensive_team=request.offensive_team,
                defensive_team=request.defensive_team,
                season=request.season,
                defensive_lineup=request.defensive_lineup,
                defensive_bench=request.defensive_bench,
                shot_zone_player=request.shot_zone_player,
                shot_zone_presence=request.shot_zone_presence,
                synergy_scope=request.synergy_scope,
                synergy_player=request.synergy_player,
                synergy_presence=request.synergy_presence,
                coach_context=request.coach_context,
                injuries=request.injuries,
                model=request.model,
                reasoning_effort=request.reasoning_effort,
                checkpoint=checkpoint_payload,
                defense_research_cache=defense_research_cache,
            )
            if emit:
                emit("step_complete", {"step": 2, "label": "Defense Profile", "phase": "answer"})
                emit("step_result", {"step": 2, "research": step_2_research, "answer": step_2_answer, "source_debug": defense_source_debug})

        if last_completed_step < 3:
            if cancel_check and cancel_check():
                raise RuntimeError("Analysis cancelled.")
            current_step = 3
            if emit:
                emit("step_start", {"step": 3, "label": "Qualitative Ranking", "phase": "answer"})
            step_started_at = time.time()
            _lane_log(request, "step 3 answer start")
            defense_report = step_2_answer.strip()
            if not defense_report and isinstance(defense_research_cache, dict):
                if defense_research_cache.get("research_format") == DEFENSE_RESEARCH_FORMAT:
                    defense_report = str(defense_research_cache.get("luna_report") or "").strip()
            final_messages = _build_final_ranking_messages(
                request, step_1_answer, defense_report
            )
            step_3_answer = openai_client.complete(final_messages, reasoning_effort=request.reasoning_effort)
            if not step_3_answer.strip():
                raise RuntimeError("The ranking model returned no Step 3 qualitative ranking.")
            _lane_log(request, f"step 3 answer complete in {time.time() - step_started_at:.1f}s")
            last_completed_step = 3
            save_lane_checkpoint(
                run_group_id=request.run_group_id,
                run_lane=request.run_lane,
                offensive_players=request.offensive_players,
                offensive_team=request.offensive_team,
                defensive_team=request.defensive_team,
                season=request.season,
                defensive_lineup=request.defensive_lineup,
                defensive_bench=request.defensive_bench,
                shot_zone_player=request.shot_zone_player,
                shot_zone_presence=request.shot_zone_presence,
                synergy_scope=request.synergy_scope,
                synergy_player=request.synergy_player,
                synergy_presence=request.synergy_presence,
                coach_context=request.coach_context,
                injuries=request.injuries,
                model=request.model,
                reasoning_effort=request.reasoning_effort,
                checkpoint=_build_checkpoint_payload(
                    last_completed_step=last_completed_step,
                    step_1_research=step_1_research,
                    step_1_answer=step_1_answer,
                    step_2_research=step_2_research,
                    step_2_answer=step_2_answer,
                    step_3_answer=step_3_answer,
                    source_debug=defense_source_debug,
                    defense_research_cache=defense_research_cache,
                ),
                defense_research_cache=defense_research_cache,
            )
            if emit:
                emit("step_complete", {"step": 3, "label": "Qualitative Ranking", "phase": "answer"})
                emit("step_result", {"step": 3, "research": "", "answer": step_3_answer})

        if cancel_check and cancel_check():
            raise RuntimeError("Analysis cancelled.")
        final_payload = {
            "step_1_research": step_1_research,
            "step_1_answer": step_1_answer,
            "step_2_research": step_2_research,
            "step_2_answer": step_2_answer,
            "step_3_answer": step_3_answer,
            "banned_over_players": _banned_over_players(request.offensive_players),
            "model": request.model,
            "reasoning_effort": request.reasoning_effort,
            "elapsed_s": round(time.time() - started_at, 1),
            "defense_sources": defense_sources,
            "defense_source_debug": defense_source_debug,
            "defense_research_cache": defense_research_cache,
        }
        try:
            save_analysis(
                run_group_id=request.run_group_id,
                run_lane=request.run_lane,
                offensive_players=request.offensive_players,
                offensive_team=request.offensive_team,
                defensive_team=request.defensive_team,
                season=request.season,
                defensive_lineup=request.defensive_lineup,
                defensive_bench=request.defensive_bench,
                shot_zone_player=request.shot_zone_player,
                shot_zone_presence=request.shot_zone_presence,
                synergy_scope=request.synergy_scope,
                synergy_player=request.synergy_player,
                synergy_presence=request.synergy_presence,
                coach_context=request.coach_context,
                injuries=request.injuries,
                model=request.model,
                reasoning_effort=request.reasoning_effort,
                final_ranking=step_3_answer,
                defense_research_cache=defense_research_cache,
                lane_checkpoint=_build_checkpoint_payload(
                    last_completed_step=3,
                    step_1_research=step_1_research,
                    step_1_answer=step_1_answer,
                    step_2_research=step_2_research,
                    step_2_answer=step_2_answer,
                    step_3_answer=step_3_answer,
                    source_debug=defense_source_debug,
                    defense_research_cache=defense_research_cache,
                ),
                lane_error="",
            )
        except Exception:
            pass
        _lane_log(request, f"analysis complete in {time.time() - started_at:.1f}s")
        if emit:
            emit("complete", final_payload)
        return final_payload
    except Exception as exc:
        checkpoint_payload = _build_checkpoint_payload(
            last_completed_step=last_completed_step,
            step_1_research=step_1_research,
            step_1_answer=step_1_answer,
            step_2_research=step_2_research,
            step_2_answer=step_2_answer,
            step_3_answer=step_3_answer,
            source_debug=defense_source_debug,
            defense_research_cache=defense_research_cache,
        )
        try:
            save_lane_checkpoint(
                run_group_id=request.run_group_id,
                run_lane=request.run_lane,
                offensive_players=request.offensive_players,
                offensive_team=request.offensive_team,
                defensive_team=request.defensive_team,
                season=request.season,
                defensive_lineup=request.defensive_lineup,
                defensive_bench=request.defensive_bench,
                shot_zone_player=request.shot_zone_player,
                shot_zone_presence=request.shot_zone_presence,
                synergy_scope=request.synergy_scope,
                synergy_player=request.synergy_player,
                synergy_presence=request.synergy_presence,
                coach_context=request.coach_context,
                injuries=request.injuries,
                model=request.model,
                reasoning_effort=request.reasoning_effort,
                checkpoint=checkpoint_payload,
                defense_research_cache=defense_research_cache,
                lane_error=str(exc),
            )
        except Exception:
            pass
        _lane_log(request, f"analysis error after {time.time() - started_at:.1f}s | {exc}")
        inferred_category = getattr(exc, "category", None)
        if not inferred_category:
            message_lower = str(exc).lower()
            if any(name in message_lower for name in ("luna", "opus", "embedding", "model", "openai", "anthropic")):
                inferred_category = "Model"
            elif current_step == 2:
                inferred_category = "Article research"
            else:
                inferred_category = "Model"
        raise ResumableAnalysisError(
            str(exc),
            resume_from_step=min(last_completed_step + 1, 3),
            rate_limited=_is_rate_limit_error(exc),
            category=inferred_category,
            step=current_step,
        ) from exc


def run_offense_practice(
    request: OffensePracticeRequest,
    emit: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is required for Step 1 practice.")
    started_at = time.time()
    run_id = uuid.uuid4().hex
    model = "claude-opus-5-5"
    effort = HELPER_REASONING_EFFORT
    record: Dict[str, Any] = {
        "run_id": run_id,
        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "status": "running",
        "request": request.model_dump(),
        "model": model,
        "reasoning_effort": effort,
        "context_season": OFFENSE_PRACTICE_CONTEXT_SEASON,
        "stats_season": _format_season(request.season),
        "source_evidence": "",
        "evidence": "",
        "lanes": [],
    }
    _write_offense_practice_run(record)

    def progress(message: str) -> None:
        if emit:
            emit("progress", {"message": message})

    try:
        if cancel_check and cancel_check():
            raise RuntimeError("Step 1 practice cancelled.")
        progress("Loading structured scoring evidence...")
        source_evidence, _ = build_offense_research(
            NBAStatsLiteClient(), request.offensive_players, request.season, request.offensive_team
        )
        stats_season = _format_season(request.season)
        evidence = source_evidence.replace(f"STAT SEASON: {stats_season}\n", "")
        evidence = evidence.replace(f" {stats_season} stats |", " stats |")
        if request.offensive_team.strip():
            evidence = re.sub(r"\s*\|\s*team=[^|\n]+", "", evidence)
        record["source_evidence"] = source_evidence
        record["evidence"] = evidence
        if emit:
            emit("evidence", {"text": evidence, "stats_season": stats_season})
        if cancel_check and cancel_check():
            raise RuntimeError("Step 1 practice cancelled.")

        prompt = _build_step_1_prompt(
            request,
            evidence,
            current_season=OFFENSE_PRACTICE_CONTEXT_SEASON,
            current_team=request.offensive_team.strip(),
        )
        if emit:
            emit("lane_start", {"lane": 1})
        try:
            client = AnthropicChatClient(api_key, model)
            answer = client.complete([{"role": "user", "content": prompt}], reasoning_effort=effort)
            lane_result = (
                {"lane": 1, "prompt": prompt, "error": "Step 1 practice cancelled."}
                if cancel_check and cancel_check()
                else {"lane": 1, "prompt": prompt, "answer": answer}
            )
        except Exception as exc:
            lane_result = {"lane": 1, "prompt": prompt, "error": str(exc)}
        record["lanes"] = [lane_result]
        if emit:
            emit("lane_result", lane_result)
        record["elapsed_s"] = round(time.time() - started_at, 1)
        record["status"] = (
            "cancelled" if cancel_check and cancel_check()
            else "completed_with_errors" if any(item.get("error") for item in record["lanes"])
            else "completed"
        )
        result = {
            "run_id": run_id,
            "model": model,
            "reasoning_effort": effort,
            "context_season": OFFENSE_PRACTICE_CONTEXT_SEASON,
            "stats_season": stats_season,
            "evidence": evidence,
            "lanes": record["lanes"],
            "status": record["status"],
            "elapsed_s": record["elapsed_s"],
        }
        if emit:
            emit("complete", result)
        return result
    except Exception as exc:
        record["status"] = "cancelled" if cancel_check and cancel_check() else "failed"
        record["error"] = str(exc)
        raise
    finally:
        _write_offense_practice_run(record)


def run_defense_research_only(
    request: DefenseResearchRequest,
    emit: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    required_keys = {
        "OPENAI_API_KEY": os.getenv("OPENAI_API_KEY", ""),
        "BRAVE_API_KEY": os.getenv("BRAVE_API_KEY", ""),
        "EXA_API_KEY": os.getenv("EXA_API_KEY", ""),
    }
    if not SEARCH_ONLY_SCORECARDS_ONLY and FINAL_RESEARCH_MODEL.startswith("claude-"):
        required_keys["ANTHROPIC_API_KEY"] = os.getenv("ANTHROPIC_API_KEY", "")
    missing_keys = [name for name, value in required_keys.items() if not value.strip()]
    if missing_keys:
        raise RuntimeError(f"Article search test requires {', '.join(missing_keys)}.")

    started_at = time.time()
    run_id = uuid.uuid4().hex
    record: Dict[str, Any] = {
        "run_id": run_id,
        "run_group_id": request.run_group_id,
        "run_lane": request.run_lane,
        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "status": "running",
        "request": request.model_dump(),
        "source_cutoff": DEFENSE_SOURCE_CUTOFF.isoformat(),
        "research_date": _defense_research_date().isoformat(),
        "research_format": f"{DEFENSE_RESEARCH_FORMAT}-scorecards-only" if SEARCH_ONLY_SCORECARDS_ONLY else f"{DEFENSE_RESEARCH_FORMAT}-selection-only" if SEARCH_ONLY_REPORT_PAUSED else DEFENSE_RESEARCH_FORMAT,
        "model": HELPER_MODEL,
        "reasoning_effort": HELPER_REASONING_EFFORT,
        "selection_model": "" if SEARCH_ONLY_SCORECARDS_ONLY else FINAL_RESEARCH_MODEL,
        "selection_reasoning_effort": FINAL_RESEARCH_REASONING_EFFORT,
        "final_model": "" if SEARCH_ONLY_SCORECARDS_ONLY or SEARCH_ONLY_REPORT_PAUSED else FINAL_RESEARCH_MODEL,
        "final_reasoning_effort": FINAL_RESEARCH_REASONING_EFFORT,
        "selection_paused": SEARCH_ONLY_SCORECARDS_ONLY,
        "report_paused": SEARCH_ONLY_REPORT_PAUSED,
        "progress": [],
        "audit": {},
    }
    _write_search_run(record)

    def progress(message: str) -> None:
        record["progress"].append({"elapsed_s": round(time.time() - started_at, 1), "message": message})
        if emit:
            emit("progress", {"message": message})

    try:
        research, _, source_debug, _ = build_defense_research(
            NBAStatsLiteClient(),
            request.defensive_team,
            request.defensive_lineup,
            request.coach_context,
            request.injuries,
            request.season,
            BraveSearchClient(required_keys["BRAVE_API_KEY"]),
            ExaSearchClient(required_keys["EXA_API_KEY"]),
            defensive_bench=request.defensive_bench,
            shot_zone_player=request.shot_zone_player,
            shot_zone_presence=request.shot_zone_presence,
            synergy_scope=request.synergy_scope,
            synergy_player=request.synergy_player,
            synergy_presence=request.synergy_presence,
            scorecards_only=SEARCH_ONLY_SCORECARDS_ONLY,
            report_paused=SEARCH_ONLY_REPORT_PAUSED,
            shared_group_id=request.run_group_id,
            progress_log=progress,
            cancel_check=cancel_check,
            audit_log=record["audit"],
        )
        result = {
            "run_group_id": request.run_group_id,
            "run_lane": request.run_lane,
            "research": research,
            "report": str(source_debug.get("report") or ""),
            "source_debug": source_debug,
            "model": HELPER_MODEL,
            "reasoning_effort": HELPER_REASONING_EFFORT,
            "selection_model": "" if SEARCH_ONLY_SCORECARDS_ONLY else FINAL_RESEARCH_MODEL,
            "selection_reasoning_effort": FINAL_RESEARCH_REASONING_EFFORT,
            "final_model": "" if SEARCH_ONLY_SCORECARDS_ONLY or SEARCH_ONLY_REPORT_PAUSED else FINAL_RESEARCH_MODEL,
            "final_reasoning_effort": FINAL_RESEARCH_REASONING_EFFORT,
            "selection_paused": SEARCH_ONLY_SCORECARDS_ONLY,
            "report_paused": SEARCH_ONLY_REPORT_PAUSED,
            "elapsed_s": round(time.time() - started_at, 1),
            "saved_run_id": run_id,
        }
        record.update(status="completed", result=result)
    except Exception as exc:
        record.update(status="cancelled" if cancel_check and cancel_check() else "failed", error=str(exc))
        raise
    finally:
        record["finished_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        record["elapsed_s"] = round(time.time() - started_at, 1)
        _write_search_run(record)
    if emit:
        emit("complete", result)
    return result


app = FastAPI(title="NBA Chat App Clean")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if CHAT_UI_DIR.exists():
    app.mount("/chat-ui", StaticFiles(directory=CHAT_UI_DIR), name="chat-ui")


def _nba_matchup_starts(team_id, recent, synergy_presence, synergy_player, profiles):
    from nba_api.stats.static import players as nba_players
    client = NBAStatsLiteClient()
    log = client._get_nba_endpoint("teamgamelog", {
        "TeamID": team_id, "Season": CURRENT_SEASON, "SeasonType": "Regular Season", "LeagueID": "00",
    }, timeout=OPTIONAL_NBA_STATS_HTTP_TIMEOUT_S)
    dates = {str(row["Game_ID"]): datetime.strptime(row["GAME_DATE"], "%b %d, %Y").date().isoformat()
             for row in log if row["WL"] in ("W", "L")}
    games = sorted(dates, key=dates.get, reverse=True)
    if recent:
        games = games[:recent]
    if synergy_presence != "all":
        directory_matches = [row for row in nba_players.get_players()
                             if _normalize_name(row["full_name"]) == _normalize_name(synergy_player)]
        defender_id = (directory_matches[0]["id"] if len(directory_matches) == 1
                       else client._find_player_id(synergy_player, CURRENT_SEASON))
        if defender_id is None:
            raise HTTPException(400, f"Defensive player not found: {synergy_player}")
        played = client._player_games_for_team(CURRENT_SEASON, team_id, defender_id)
        games = [game for game in games if (game in played) == (synergy_presence == "with")]
    by_player = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        for game_id, box in zip(games, pool.map(client._traditional_box_score, games)):
            opponent, = (side for side in (box["awayTeam"], box["homeTeam"]) if side["teamId"] != team_id)
            team = opponent["teamTricode"]
            for row in opponent["players"]:
                if not row["position"].strip():
                    continue
                name = f"{row['firstName']} {row['familyName']}"
                player = by_player.setdefault((row["personId"], team), {
                    "name": name, "team": team, "games": [],
                    "types": profiles.get((_normalize_name(name), team), {}).get("types", {}),
                })
                player["games"].append({"date": dates[game_id], "points": row["statistics"]["points"]})
    return list(by_player.values()), len(games)


def _espn_matchup_starts(team_id, recent, presence, defender, profiles):
    from nba_api.stats.static import teams, players as nba_players
    from zoneinfo import ZoneInfo

    nba_abbr = teams.find_team_name_by_id(team_id)["abbreviation"]
    aliases = {"GSW": "GS", "NYK": "NY", "NOP": "NO", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
    reverse = {espn: nba for nba, espn in aliases.items()}
    espn_abbr = aliases.get(nba_abbr, nba_abbr)
    root = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"

    def cached(path):
        return NBAStatsLiteClient._get_cached_payload(
            NBAStatsLiteClient._endpoint_cache, ("espn-box-scores", path),
            lambda: _http_json(root + path, timeout=15),
        )

    year = int(CURRENT_SEASON[:4]) + 1
    schedule = cached(f"/teams/{espn_abbr.lower()}/schedule?season={year}&seasontype=2")
    if schedule["season"]["year"] != year or schedule["team"]["abbreviation"] != espn_abbr:
        raise ValueError("Unexpected team schedule")
    events = sorted((event for event in schedule["events"] if event["seasonType"]["type"] == 2
                     and event["competitions"][0]["status"]["type"]["completed"]),
                    key=lambda event: event["date"], reverse=True)[:recent]
    selected = 0
    by_player = {}
    known_defender = presence == "all" or any(_names_match_loose(p["full_name"], defender)
                                              for p in nba_players.get_players())
    def fetch_players(event):
        return cached("/summary?event=" + event["id"])["boxscore"]["players"]

    with ThreadPoolExecutor(max_workers=5) as pool:
        for event, sides in zip(events, pool.map(fetch_players, events)):
            defense, = [side for side in sides if side["team"]["id"] == schedule["team"]["id"]]
            opponent, = [side for side in sides if side["team"]["id"] != schedule["team"]["id"]]
            if presence != "all":
                matches = [a for a in defense["statistics"][0]["athletes"]
                           if _names_match_loose(a["athlete"]["displayName"], defender)]
                known_defender |= bool(matches)
                played = any(not a["didNotPlay"] and a["stats"] for a in matches)
                if played != (presence == "with"):
                    continue
            selected += 1
            day = datetime.fromisoformat(event["date"]).astimezone(ZoneInfo("America/New_York")).date().isoformat()
            abbr = opponent["team"]["abbreviation"]
            team = reverse.get(abbr, abbr)
            stats = opponent["statistics"][0]
            pts = stats["labels"].index("PTS")
            for a in stats["athletes"]:
                if not a["starter"] or a["didNotPlay"]:
                    continue
                name = a["athlete"]["displayName"]
                entry = by_player.setdefault((a["athlete"]["id"], team), {
                    "name": name, "team": team, "games": [],
                    "types": profiles.get((_normalize_name(name), team), {}).get("types", {}),
                })
                entry["games"].append({"date": day, "points": int(a["stats"][pts])})
    if not known_defender:
        raise HTTPException(400, f"Defensive player not found: {defender}")
    return list(by_player.values()), selected


class AnalysisDefenseRankingsRequest(BaseModel):
    defensive_team: str = Field(min_length=1, max_length=80)
    season: str = CURRENT_SEASON
    synergy_scope: str = "season"
    synergy_player: str = Field(default="", max_length=100)
    synergy_presence: Literal["all", "with", "without"] = "all"

    def recent_games(self) -> Optional[int]:
        _validate_recent_scope(self.synergy_scope, {"season"})
        recent = _recent_games_count(self.synergy_scope)
        if self.synergy_presence != "all" and (recent is not None or not self.synergy_player.strip()):
            raise ValueError("Choose a defensive player and a season window for a presence filter.")
        return recent


@app.post("/analysis/defensive-rating")
def analysis_defensive_rating(request: AnalysisDefenseRankingsRequest):
    from nba_api.stats.endpoints import LeagueDashTeamStats
    from nba_api.stats.static import teams

    nba_teams = {team["abbreviation"]: team for team in teams.get_teams()}
    identity = _canonical_team_identity(request.defensive_team)
    target = next((team for team in nba_teams.values()
                   if _canonical_team_identity(team["full_name"]) == identity), None)
    if target is None:
        raise HTTPException(400, "Choose an NBA defensive team.")
    season = _format_season(request.season)
    client = NBAStatsLiteClient()
    query = LeagueDashTeamStats(
        get_request=False, season=season, measure_type_detailed_defense="Advanced",
        per_mode_detailed="PerGame", team_id_nullable=0, two_way_nullable=0, po_round_nullable=0,
    )
    by_id = {team["id"]: abbr for abbr, team in nba_teams.items()}
    try:
        league = _nba_rows_with_fallback(client, query.endpoint, query.parameters)
        season_rows = {
            by_id[row["TEAM_ID"]]: row for row in league
            if row["TEAM_ID"] in by_id and row.get("GP", 0) > 0
        }
        rows = [
            {"TEAM_ABBREVIATION": abbr, "PLAY_TYPE": "def_rating", "DEF_RATING": _safe_float(row.get("DEF_RATING"))}
            for abbr, row in season_rows.items()
        ]
        return _defense_rankings_response(client, rows, nba_teams, target, season, False,
                                          season_rows.get(target["abbreviation"], {}).get("GP"))
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Unable to load defensive ratings for %s", season)
        raise HTTPException(503, "Overall defensive ratings are unavailable.") from exc


@app.post("/analysis/defensive-rankings")
def analysis_defensive_rankings(request: AnalysisDefenseRankingsRequest):
    from nba_api.stats.static import teams

    season = _format_season(request.season)
    identity = _canonical_team_identity(request.defensive_team)
    nba_teams = {team["abbreviation"]: team for team in teams.get_teams()}
    target = next((team for team in nba_teams.values()
                   if _canonical_team_identity(team["full_name"]) == identity), None)
    if target is None:
        raise HTTPException(400, "Choose an NBA defensive team.")
    client = NBAStatsLiteClient()
    try:
        recent = request.recent_games()
        filtered = recent is not None or request.synergy_presence != "all"
        if filtered:
            positions = (client._synergy_player_game_positions(
                season, target["id"], request.synergy_player, request.synergy_presence
            ) if request.synergy_presence != "all" else None)
            rows = last_n_defense_comparison_rows(
                season, target["id"], games=recent, selected_game_positions=positions,
            )
        else:
            rows = client._get_team_defense_synergy_rows(season)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except WindowUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:
        logger.exception("Unable to load defensive play-type rankings")
        raise HTTPException(503, "Defensive play-type rankings are unavailable.") from exc

    counts = {int(row["GP"]) for row in rows if str(row.get("TEAM_ID")) == str(target["id"]) and row.get("GP") is not None}
    game_count = counts.pop() if len(counts) == 1 else None
    response = _defense_rankings_response(client, rows, nba_teams, target, season, filtered, game_count,
                                          presence=request.synergy_presence)
    response["mechanism_metrics_version"] = 5
    _attach_free_throw_rankings(client, response, nba_teams, target, season)
    return response


def _attach_free_throw_rankings(client, response, nba_teams, target, season):
    response["season_fta_allowed"] = None
    try:
        opponents = client._opponent_per_game_rows(season)
        for stat in ("FTA", "OPP_FTA"):
            ranked = list(client._rank_synergy_defenses(opponents, stat))
            if len(ranked) == len(nba_teams):
                teams_by_id = {team["id"]: team for team in nba_teams.values()}
                league = [
                    {"rank": rank, "team": teams_by_id[row["TEAM_ID"]]["abbreviation"],
                     "name": teams_by_id[row["TEAM_ID"]]["full_name"], "value": row[stat]}
                    for rank, row in ranked
                ]
                for categories in response["rankings_by_metric"].values():
                    categories["fta_allowed"] = league
                response["season_fta_allowed"] = next(
                    ({"rank": rank, "per_game": row[stat], "team_count": len(ranked)}
                     for rank, row in ranked if row["TEAM_ID"] == target["id"]), None
                )
                break
        totals = client._opponent_dashboard_rows(season, "Totals")
        ratios = [{**row, "FTA_RATE": row["OPP_FTA"] / row["OPP_FGA"]}
                  for row in totals if row.get("OPP_FGA") and row.get("OPP_FTA") is not None]
        ranked = list(client._rank_synergy_defenses(ratios, "FTA_RATE"))
        if len(ranked) == len(nba_teams):
            teams_by_id = {team["id"]: team for team in nba_teams.values()}
            response["rankings_by_metric"]["fta_rate"] = {"fta_allowed": [
                {"rank": rank, "team": teams_by_id[row["TEAM_ID"]]["abbreviation"],
                 "name": teams_by_id[row["TEAM_ID"]]["full_name"], "value": row["FTA_RATE"]}
                for rank, row in ranked
            ]}
        per_100 = client._opponent_dashboard_rows(season, "Per100Possessions")
        ranked = list(client._rank_synergy_defenses(per_100, "OPP_FTA"))
        if len(ranked) == len(nba_teams):
            teams_by_id = {team["id"]: team for team in nba_teams.values()}
            response["rankings_by_metric"]["fta_per_100"] = {"fta_allowed": [
                {"rank": rank, "team": teams_by_id[row["TEAM_ID"]]["abbreviation"],
                 "name": teams_by_id[row["TEAM_ID"]]["full_name"], "value": row["OPP_FTA"]}
                for rank, row in ranked
            ]}
    except Exception:
        logger.exception("Unable to load opponent FTA rankings")



@app.post("/analysis/shot-zone-rankings")
def analysis_shot_zone_rankings(request: AnalysisDefenseRankingsRequest):
    from nba_api.stats.static import teams

    season = _format_season(request.season)
    nba_teams = {team["abbreviation"]: team for team in teams.get_teams()}
    target = next((team for team in nba_teams.values()
                   if _canonical_team_identity(team["full_name"]) == _canonical_team_identity(request.defensive_team)), None)
    if target is None:
        raise HTTPException(400, "Choose an NBA defensive team.")
    client = NBAStatsLiteClient()
    try:
        recent = request.recent_games()
        _, _, team_rows = client._load_team_defense_shot_snapshot_rows(season, target["full_name"])
        filtered_zones = None
        game_count = next((team.get("GP") for team in team_rows if team["TEAM_ID"] == target["id"]), None)
        if recent is not None:
            filtered_zones, game_count = client._recent_opponent_zone_totals(
                target["full_name"], season, target["id"], recent,
            )
        elif request.synergy_presence != "all":
            filtered_zones, game_count = client._presence_opponent_zone_totals(
                target["full_name"], season, target["id"], request.synergy_player, request.synergy_presence,
            )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        logger.exception("Unable to load shot-zone rankings")
        raise HTTPException(503, f"Shot-zone rankings are unavailable: {exc}") from exc
    abbreviations = {team["id"]: abbr for abbr, team in nba_teams.items()}
    rows = []
    for team in team_rows:
        abbr = abbreviations.get(team["TEAM_ID"])
        if not abbr:
            continue
        selected = team["TEAM_ID"] == target["id"] and filtered_zones is not None
        zones = filtered_zones if selected else team["zones"]
        for zone, (attempts, made) in client._player_shot_zone_totals(zones).items():
            if selected:
                fg_pct = round(made / attempts, 3) if attempts else None
                attempts /= game_count
                made /= game_count
            else:
                # The season snapshot supplies decimal per-game rates. Preserve decimal ties
                # when combining left and right corner values.
                attempts = round(attempts, 10)
                made = round(made, 10)
                members = [row for row in zones if row.get("GROUP_VALUE") in SHOT_VOLUME_ZONES[zone]]
                rates = [(_safe_float(row.get("FGA")), _safe_float(row.get("FG_PCT"))) for row in members]
                weighted_made = sum(fga * fg_pct for fga, fg_pct in rates if fga is not None and fg_pct is not None)
                fg_pct = round(weighted_made / attempts, 3) if attempts else None
            rows.append({
                "TEAM_ABBREVIATION": abbr, "PLAY_TYPE": zone, "FG_PCT": fg_pct,
                "FGA_PER_GAME": attempts, "PTS": round(made * (3 if zone in {"corner_3_shot_volume", "above_break_3_shot_volume"} else 2), 10),
            })
    response = _defense_rankings_response(client, rows, nba_teams, target, season, filtered_zones is not None, game_count,
                                          presence=request.synergy_presence)
    response["zone_rankings_version"] = 1
    return response


SHOT_MECHANISMS = {
    "Catch and Shoot": {"catch_shoot_three": "FG3"},
    "Pullups": {"pull_up_three": "FG3", "pull_up_two": "FG2"},
}


def _tracking_rows(client, season, shot_range, *, offense=False, **window):
    from nba_api.stats.endpoints.leaguedashoppptshot import LeagueDashOppPtShot
    from nba_api.stats.endpoints.leaguedashplayerptshot import LeagueDashPlayerPtShot

    endpoint = LeagueDashPlayerPtShot if offense else LeagueDashOppPtShot
    params = endpoint(get_request=False).parameters
    params.update(Season=season, GeneralRange=shot_range, PerMode="Totals")
    params.update(window)
    if not offense and window.get("LastNGames") and window.get("TeamID"):
        try:
            league = client._get_nba_endpoint(endpoint.endpoint, dict(params, TeamID=0), timeout=7)
            selected = [row for row in league if row["TEAM_ID"] == window["TeamID"]]
            if selected and 0 < selected[0]["GP"] <= window["LastNGames"]:
                return selected
        except (TimeoutError, urllib.error.URLError, ConnectionError):
            logger.warning("League %s tracking timed out, trying team query", shot_range)
    return _nba_rows_with_fallback(client, endpoint.endpoint, params)


def _nba_rows_with_fallback(client, endpoint, params):
    def fetch():
        try:
            return client._get_nba_endpoint(endpoint, params, timeout=min(8, OPTIONAL_NBA_STATS_HTTP_TIMEOUT_S))
        except (TimeoutError, urllib.error.URLError, ConnectionError):
            from playerstyles import fetch_stats_payload
            result = fetch_stats_payload(endpoint, dict(params, LeagueID="00"), retries=1,
                                         timeout=OPTIONAL_NBA_STATS_HTTP_TIMEOUT_S)["resultSets"][0]
            return [dict(zip(result["headers"], row)) for row in result["rowSet"]]

    # Cache successful fallback responses too, and share retries between lanes.
    key = client._cache_key("fallback:" + endpoint, dict(params, day=date.today()))
    return client._get_cached_payload(client._endpoint_cache, key, fetch)


def _recent_drive_comparisons(season, target_abbr):
    """Find recent season comparison rows and retain their original age."""
    fields = {"fg_pct": "FG_PCT", "fga_per_game": "FGA_PER_GAME", "fgm_per_game": "FGM_PER_GAME",
              "ppg": "PTS", "points_per_drive": "POINTS_PER_DRIVE"}
    now = datetime.now()
    result = {}
    for path in MATCHUP_ARCHIVE_DIR.glob("*.json"):
        try:
            if now.timestamp() - path.stat().st_mtime > 36 * 3600:
                continue
            archive = json.loads(path.read_text(encoding="utf-8"))
            saved = datetime.fromisoformat(archive["saved_at"])
            if archive["season"] != season or not 0 <= (now - saved).total_seconds() <= 36 * 3600:
                continue
            for views in archive["state"]["rankings"].values():
                shooting = views.get("shooting") or {}
                if not shooting.get("drive_allowed") or shooting.get("mechanism_metrics_version") != 5:
                    continue
                # Do not extend the lifetime of a cached baseline by copying it repeatedly.
                if shooting["drive_allowed"].get("reused_comparisons"):
                    continue
                metrics = shooting["rankings_by_metric"]
                rows = {}
                for metric, field in fields.items():
                    for item in metrics[metric]["drives"]:
                        abbr = item["team"]
                        selected_and_filtered = abbr == shooting["defense"] and shooting.get("filtered") is not False
                        if abbr != target_abbr and not selected_and_filtered and item["value"] is not None:
                            rows.setdefault(abbr, {})[field] = item["value"]
                for abbr, row in rows.items():
                    if len(row) == len(fields) and (abbr not in result or saved > result[abbr][1]):
                        result[abbr] = (dict(row, TEAM_ABBREVIATION=abbr, PLAY_TYPE="drives"), saved)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return result


class InsufficientDriveCoverage(RuntimeError):
    pass


def _drive_defense_rankings_rows(client, season, nba_teams, target, recent, ranges):
    comparisons = _recent_drive_comparisons(season, target["abbreviation"]) if len(nba_teams) == 30 else {}
    now = datetime.now()
    if recent:
        dates = sorted(
            (datetime.strptime(row["GAME_DATE"], "%b %d, %Y")
             for row in client._completed_team_games(season, target["id"])),
            reverse=True,
        )[:recent]
        if not dates:
            raise RuntimeError("No completed games for drive defense.")
        ranges = [(dates[-1], dates[0], len(dates))]
    requested = (sum(count for _, _, count in ranges) if ranges
                 else len(client._completed_team_games(season, target["id"])))
    if not requested:
        raise RuntimeError("No completed games for drive defense.")

    def summarize(team, windows):
        stats = ("GP", "DRIVES", "DRIVE_FGM", "DRIVE_FGA", "DRIVE_PTS", "DRIVE_FTA")
        totals = dict.fromkeys(stats, 0)
        for window, expected in windows:
            opponents = _drive_tracking_rows(
                client, season, player_or_team="Team", OpponentTeamID=team["id"], **window,
            )
            games = sum(row["GP"] for row in opponents)
            # Some games have a box score but no tracking. Use only tracked
            # games in the denominator, including across disjoint windows.
            if expected is not None and games > expected:
                raise RuntimeError(f"Unexpected extra drive tracking games for {team['full_name']}.")
            for stat in stats:
                totals[stat] += sum(row[stat] for row in opponents)
        if team["id"] == target["id"]:
            tracked = totals["GP"]
            if tracked > requested:
                raise RuntimeError("Drive tracking exceeds the selected game count.")
            if tracked * 10 < requested * 9:
                raise InsufficientDriveCoverage(
                    f"Drives excluded. Only {tracked} of {requested} games tracked. Minimum coverage is 90%."
                )
        if not totals["GP"]:
            raise RuntimeError(f"No drive tracking for {team['full_name']}.")
        return totals

    def get_team_drives(team):
        abbr = team["abbreviation"]
        cached = comparisons.get(abbr)
        if cached and cached[1].date() == now.date() and (now - cached[1]).total_seconds() <= 7200:
            return cached[0], None, cached[1]
        windows = [({}, None)]
        if team["id"] == target["id"] and ranges:
            windows = [
                ({"DateFrom": start.strftime("%m/%d/%Y"), "DateTo": end.strftime("%m/%d/%Y")}, count)
                for start, end, count in ranges
            ]
        try:
            stats = summarize(team, windows)
        except OSError as exc:
            if not cached:
                raise
            logger.warning("Live drive comparison for %s failed (%s). Using saved season stats.", abbr, exc)
            return cached[0], None, cached[1]
        games, attempts, made = stats["GP"], stats["DRIVE_FGA"], stats["DRIVE_FGM"]
        return {
            "TEAM_ABBREVIATION": team["abbreviation"], "PLAY_TYPE": "drives",
            "FG_PCT": made / attempts if attempts else None,
            "FGM_PER_GAME": made / games, "FGA_PER_GAME": attempts / games, "PTS": stats["DRIVE_PTS"] / games,
            "POINTS_PER_DRIVE": stats["DRIVE_PTS"] / stats["DRIVES"] if stats["DRIVES"] else None,
        }, stats, None

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(get_team_drives, nba_teams.values()))
    selected = next(stats for row, stats, _ in results if row["TEAM_ABBREVIATION"] == target["abbreviation"])
    comparison_dates = [saved for _, _, saved in results if saved is not None]
    return [row for row, _, _ in results], {
        "game_count": selected["GP"],
        "requested_game_count": requested,
        "reused_comparisons": len(comparison_dates),
        "oldest_saved_comparison_at": min(comparison_dates).isoformat(timespec="minutes") if comparison_dates else None,
        "drives_per_game": selected["DRIVES"] / selected["GP"],
        "points_per_game": selected["DRIVE_PTS"] / selected["GP"],
        "fta_per_game": selected["DRIVE_FTA"] / selected["GP"],
    }


@app.post("/analysis/drive-rankings")
def analysis_drive_rankings(request: AnalysisDefenseRankingsRequest):
    from nba_api.stats.static import teams
    nba_teams = {team["abbreviation"]: team for team in teams.get_teams()}
    target = next((t for t in nba_teams.values() if _canonical_team_identity(t["full_name"]) ==
                   _canonical_team_identity(request.defensive_team)), None)
    if not target:
        raise HTTPException(400, "Choose an NBA defensive team.")
    season = _format_season(request.season)
    client = NBAStatsLiteClient()
    try:
        recent = request.recent_games()
        ranges = client._presence_game_ranges(target["full_name"], season, target["id"],
                                              request.synergy_player, request.synergy_presence) if request.synergy_presence != "all" else []
        rows, info = _drive_defense_rankings_rows(client, season, nba_teams, target, recent, ranges)
        response = _defense_rankings_response(client, rows, nba_teams, target, season,
                                               bool(recent or ranges), info["game_count"],
                                               presence=request.synergy_presence)
        response["drive_allowed"] = info
        return response
    except InsufficientDriveCoverage as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        logger.exception("Drive tracking unavailable for %s", request.defensive_team)
        raise HTTPException(503, "Drive tracking unavailable. Retry drives.") from exc


@app.post("/analysis/shooting-rankings")
def analysis_shooting_rankings(request: AnalysisDefenseRankingsRequest, include_drives: bool = True):
    from nba_api.stats.static import teams

    season = _format_season(request.season)
    nba_teams = {team["abbreviation"]: team for team in teams.get_teams()}
    target = next((team for team in nba_teams.values() if _canonical_team_identity(team["full_name"])
                   == _canonical_team_identity(request.defensive_team)), None)
    if target is None:
        raise HTTPException(400, "Choose an NBA defensive team.")
    client = NBAStatsLiteClient()
    try:
        recent = request.recent_games()
        ranges = []
        if request.synergy_presence != "all":
            ranges = client._presence_game_ranges(target["full_name"], season, target["id"],
                                                  request.synergy_player, request.synergy_presence)

        def get_category(shot_range):
            league = _tracking_rows(client, season, shot_range)
            baseline = next(row for row in league if row["TEAM_ID"] == target["id"])
            samples = [baseline]
            if recent or ranges:
                windows = [({"LastNGames": recent}, None)] if recent else [
                    ({"DateFrom": start.strftime("%m/%d/%Y"), "DateTo": end.strftime("%m/%d/%Y")}, count)
                    for start, end, count in ranges
                ]
                samples = []
                for window, expected in windows:
                    data = _tracking_rows(client, season, shot_range, TeamID=target["id"], **window)
                    sample = next((row for row in data if row["TEAM_ID"] == target["id"]), None)
                    if not sample or (expected is not None and sample["GP"] != expected):
                        raise RuntimeError("Incomplete NBA tracking coverage for the selected games.")
                    samples.append(sample)
            result = []
            for row in league:
                selected = samples if row["TEAM_ID"] == target["id"] else [row]
                games = sum(part["GP"] for part in selected)
                for play, prefix in SHOT_MECHANISMS[shot_range].items():
                    made = sum(part[prefix + "M"] for part in selected)
                    attempts = sum(part[prefix + "A"] for part in selected)
                    result.append({"TEAM_ABBREVIATION": row["TEAM_ABBREVIATION"], "PLAY_TYPE": play,
                                   "FG_PCT": made / attempts if attempts else None,
                                   "FGA_PER_GAME": attempts / games, "FGM_PER_GAME": made / games,
                                   "PTS": made * (3 if prefix == "FG3" else 2) / games})
            return result, sum(part["GP"] for part in samples)

        with ThreadPoolExecutor(max_workers=2) as pool:
            categories = list(pool.map(get_category, SHOT_MECHANISMS))
        counts = {count for _, count in categories}
        if len(counts) != 1:
            raise RuntimeError("Shooting categories returned different game counts.")
        rows = [row for category, _ in categories for row in category]
        drive_allowed = None
        drive_warning = None
        if include_drives:
            try:
                drive_rows, drive_allowed = _drive_defense_rankings_rows(client, season, nba_teams, target, recent, ranges)
                rows.extend(drive_rows)
            except InsufficientDriveCoverage as exc:
                drive_warning = str(exc)
            except Exception:
                logger.exception("Unable to load drive defense rankings")
        response = _defense_rankings_response(client, rows, nba_teams, target, season,
                                              bool(recent or ranges), counts.pop(), presence=request.synergy_presence)
        response["mechanism_metrics_version"] = 5
        response["drive_allowed"] = drive_allowed
        if drive_warning:
            response["drive_warning"] = drive_warning
        _attach_free_throw_rankings(client, response, nba_teams, target, season)
        return response
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Unable to load shooting rankings")
        raise HTTPException(503, f"Shooting rankings unavailable: {exc}") from exc


def _defense_rankings_response(client, rows, nba_teams, target, season, filtered, game_count, *, presence="all"):
    buckets = {}
    for row in rows:
        buckets.setdefault(row["PLAY_TYPE"].lower(), []).append(row)
    rankings_by_metric = {}
    for metric, stat in {"fg_pct": "FG_PCT", "ppg": "PTS", "fga_per_game": "FGA_PER_GAME", "fgm_per_game": "FGM_PER_GAME", "ppp": "PPP", "efg_pct": "EFG_PCT", "possession_share": "FREQ", "points_per_drive": "POINTS_PER_DRIVE", "def_rating": "DEF_RATING"}.items():
        rankings = {}
        for play, entries in buckets.items():
            teams_ranked = []
            for rank, row in client._rank_synergy_defenses(entries, stat):
                abbr = row.get("TEAM") or row.get("TEAM_ABBREVIATION")
                if abbr in nba_teams:
                    teams_ranked.append({"rank": rank, "team": abbr, "name": nba_teams[abbr]["full_name"],
                                         "value": row[stat]})
            if len(teams_ranked) == len(nba_teams):
                rankings[play] = teams_ranked
        if rankings:
            rankings_by_metric[metric] = rankings
    if not rankings_by_metric:
        raise HTTPException(503, "No complete league rankings were available.")
    response = {"defense": target["abbreviation"], "defense_name": target["full_name"],
                "season": season, "filtered": filtered, "game_count": game_count, "rankings_by_metric": rankings_by_metric}
    if presence != "all":
        response["player_presence_scope"] = "defensive_team"
    return response


@app.post("/analysis/offensive-game-results")
def analysis_offensive_game_results(request: OffensePracticeRequest):
    from nba_api.stats.static import players

    client = NBAStatsLiteClient()
    season = _format_season(request.season)
    directory = {_normalize_name(player["full_name"]): player["id"] for player in players.get_players() }

    def game_results(name):
        try:
            player_id = directory.get(_normalize_name(name)) or client._find_player_id(name, season)
            if player_id is None:
                return {"player": name, "error": "Player could not be matched."}
            parameters = {"PlayerID": player_id, "Season": season, "SeasonType": "Regular Season", "LeagueID": "00"}
            try:
                rows = client._get_nba_endpoint("playergamelog", parameters, timeout=10)
            except (TimeoutError, urllib.error.URLError, ConnectionError):
                from playerstyles import fetch_stats_payload

                result = fetch_stats_payload("playergamelog", parameters, retries=1, timeout=10)["resultSets"][0]
                rows = [dict(zip(result["headers"], row)) for row in result["rowSet"]]
            games = []
            for row in rows:
                if str(row.get("MIN") or "").strip() in {"", "0", "0.0", "0:00"}:
                    continue
                games.append({"date": datetime.strptime(row["GAME_DATE"], "%b %d, %Y").date().isoformat(),
                              "opponent": row["MATCHUP"].split()[-1], "points": row["PTS"],
                              "minutes": row["MIN"]})
            return {"player": name, "player_id": player_id, "games": games}
        except Exception:
            logger.exception("Unable to load matchup game log for %s", name)
            return {"player": name, "error": "Game log unavailable."}

    names = [_offensive_player_name_and_note(player)[0] for player in request.offensive_players]
    with ThreadPoolExecutor(max_workers=5) as pool:
        starter_future = pool.submit(
            client._load_league_player_stats, season, "Base", starter_bench="Starters", per_mode="Totals",
        )
        logs = list(pool.map(game_results, names))
        try:
            starter_stats = {row["PLAYER_ID"]: row for row in starter_future.result() if row["GP"] > 0}
        except Exception:
            logger.exception("Unable to load starter scoring averages")
            starter_stats = {}
    for log in logs:
        starter = starter_stats.get(log.pop("player_id", None))
        log["starter_ppg"] = starter["PTS"] / starter["GP"] if starter else None
    return logs


def _drive_tracking_rows(client, season, *, player_or_team="Player", **window):
    from nba_api.stats.endpoints.leaguedashptstats import LeagueDashPtStats

    params = LeagueDashPtStats(get_request=False).parameters
    params.update(Season=season, PtMeasureType="Drives", PlayerOrTeam=player_or_team, PerMode="Totals")
    params.update(window)
    return _nba_rows_with_fallback(client, LeagueDashPtStats.endpoint, params)


@app.post("/analysis/scoring-profiles")
def analysis_scoring_profiles(request: OffensePracticeRequest):
    client = NBAStatsLiteClient()
    season = _format_season(request.season)
    try:
        rows = client._load_player_synergy_rows(season)
    except Exception:
        logger.exception("Player play-type frequencies unavailable")
        rows = {}
    tracking_usage = {}
    free_throw_point_shares = {}
    drives_by_player = {}
    scoring_by_name = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        shots = {key: pool.submit(_tracking_rows, client, season, key, offense=True) for key in SHOT_MECHANISMS}
        scoring = pool.submit(client._load_league_player_stats, season, "Base", per_mode="Totals")
        drives = pool.submit(_drive_tracking_rows, client, season)
        for shot_range, future in shots.items():
            try:
                for row in future.result():
                    usage = tracking_usage.setdefault(_normalize_name(row["PLAYER_NAME"]), {})
                    for play, prefix in SHOT_MECHANISMS[shot_range].items():
                        usage[play] = row[prefix + "A_FREQUENCY"]
            except Exception:
                logger.exception("Player shooting frequencies unavailable for %s", shot_range)
        try:
            scoring_by_name = {_normalize_name(row["PLAYER_NAME"]): row for row in scoring.result()}
            free_throw_point_shares = {
                name: row["FTM"] / row["PTS"] for name, row in scoring_by_name.items() if row["PTS"] > 0
            }
        except Exception:
            logger.exception("Player season scoring totals unavailable")
        try:
            drives_by_player = {row["PLAYER_ID"]: row["DRIVE_FGA"] for row in drives.result()}
        except Exception:
            logger.exception("Player drive tracking unavailable")
    profiles = []
    for player in request.offensive_players:
        name, _ = _offensive_player_name_and_note(player)
        usage = {}
        types = client._format_player_play_types(rows, name, preferred_team=request.offensive_team, usage_by_type=usage)
        zone_usage = {}
        try:
            shot_rows = client._load_player_shot_snapshot_rows(request.season, name, request.offensive_team)
            totals = client._player_shot_zone_totals(shot_rows)
            attempts = sum(fga for fga, _ in totals.values())
            if attempts:
                zone_usage = {zone: fga / attempts for zone, (fga, _) in totals.items()}
        except (OSError, ValueError, RuntimeError):
            logger.warning("Shot-zone snapshot unavailable for %s, %s", name, request.season)
        player_scoring = scoring_by_name.get(_normalize_name(name), {})
        drive_fga = drives_by_player.get(player_scoring.get("PLAYER_ID"))
        total_fga = player_scoring.get("FGA")
        drive_fga_share = drive_fga / total_fga if drive_fga is not None and total_fga else None
        profiles.append({"name": name, "types": types, "usage": usage, "shot_zone_usage": zone_usage,
                         "shooting_usage": tracking_usage.get(_normalize_name(name), {}),
                         "drive_fga_share": drive_fga_share,
                         "free_throw_point_share": free_throw_point_shares.get(_normalize_name(name))})
    return profiles


@app.get("/starter-matchups")
def starter_matchups(team_id: int, synergy_scope: str = "season", synergy_player: str = "",
                     synergy_presence: Literal["all", "with", "without"] = "all"):
    from nba_api.stats.static import teams

    if not teams.find_team_name_by_id(team_id):
        raise HTTPException(400, "Choose an NBA team.")
    recent = _recent_games_count(synergy_scope)
    if synergy_scope != "season" and recent is None:
        raise HTTPException(400, "Choose a season or a last-1 to last-82 game window.")
    if synergy_presence != "all" and (recent or not synergy_player.strip()):
        raise HTTPException(400, "Choose a defensive player and a season window for a presence filter.")
    try:
        snapshot = json.loads(Path(PLAYERSTYLES_SYNERGY_SNAPSHOT_PATH).read_text(encoding="utf-8"))
        if snapshot["season"] != CURRENT_SEASON:
            raise ValueError("Scoring snapshot is from another season")
        profiles = {}
        for code, entries in snapshot["offense"].items():
            for entry in entries:
                key = (_normalize_name(entry["PLAYER"]), entry["TEAM"])
                share = entry.get("POSS_PCT", entry.get("FREQ"))
                if share is not None and 0 <= share <= 1:
                    profile = profiles.setdefault(key, {"name": entry["PLAYER"], "team": entry["TEAM"], "types": {}})
                    profile["types"][code] = share

        try:
            players, game_count = _nba_matchup_starts(team_id, recent, synergy_presence, synergy_player, profiles)
        except HTTPException:
            raise
        except Exception:
            logger.warning("NBA game logs unavailable; using ESPN box scores for team %s", team_id)
            players, game_count = _espn_matchup_starts(team_id, recent, synergy_presence, synergy_player, profiles)
        return {"season": CURRENT_SEASON, "as_of": snapshot["generated_at"], "players": players,
                "game_count": game_count, "types": list(snapshot["offense"]), "profiles": sorted(profiles.values(), key=lambda p: (p["name"], p["team"]))}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Unable to load starter matchup data")
        raise HTTPException(503, "Starter stats are unavailable. Please try again.") from exc


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


class ClaudeBalanceRequest(BaseModel):
    balance_usd: str


@app.get("/claude-balance")
def claude_balance() -> Dict[str, Any]:
    return get_claude_balance()


@app.post("/claude-balance")
def update_claude_balance(request: ClaudeBalanceRequest) -> Dict[str, Any]:
    try:
        return set_claude_balance(request.balance_usd)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/service-balances")
def service_balances() -> Dict[str, Any]:
    return get_service_balances()


@app.post("/service-balances/{provider}")
def update_service_balance(provider: str, request: ClaudeBalanceRequest) -> Dict[str, Any]:
    try:
        return set_service_balance(provider, request.balance_usd)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/browser-extractor/status")
def browser_extractor_status() -> Dict[str, Any]:
    with BROWSER_EXTRACTOR_LOCK:
        connected = time.monotonic() - BROWSER_EXTRACTOR_LAST_SEEN <= 45
        pending = len(BROWSER_EXTRACTOR_JOBS)
    return {"connected": connected, "pending": pending}


@app.get("/browser-extractor/job")
def browser_extractor_job(
    x_browser_extractor_token: str = Header(default=""),
) -> Dict[str, Any]:
    global BROWSER_EXTRACTOR_LAST_SEEN
    if not secrets.compare_digest(x_browser_extractor_token, BROWSER_EXTRACTOR_TOKEN):
        raise HTTPException(status_code=403, detail="Browser extractor token is invalid.")
    with BROWSER_EXTRACTOR_LOCK:
        now = time.monotonic()
        BROWSER_EXTRACTOR_LAST_SEEN = now
        for job in BROWSER_EXTRACTOR_JOBS.values():
            if not job["claimed"]:
                job["claimed"] = now
                return {"job": {"id": job["id"], "url": job["url"]}}
    return {"job": None}


@app.post("/browser-extractor/result")
def browser_extractor_result(
    result: BrowserExtractionResult,
    x_browser_extractor_token: str = Header(default=""),
) -> Dict[str, bool]:
    global BROWSER_EXTRACTOR_LAST_SEEN
    if not secrets.compare_digest(x_browser_extractor_token, BROWSER_EXTRACTOR_TOKEN):
        raise HTTPException(status_code=403, detail="Browser extractor token is invalid.")
    with BROWSER_EXTRACTOR_LOCK:
        BROWSER_EXTRACTOR_LAST_SEEN = time.monotonic()
        job = BROWSER_EXTRACTOR_JOBS.get(result.id)
        if job is None or job["url"] != result.url:
            raise HTTPException(status_code=404, detail="Browser extraction job expired.")
        job["result"] = result.model_dump()
        job["event"].set()
    return {"accepted": True}


@app.get("/")
def index() -> FileResponse:
    index_file = CHAT_UI_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="Frontend not found.")
    return FileResponse(index_file)


@app.get("/app-icon.ico")
def app_icon() -> FileResponse:
    if not APP_ICON_PATH.exists():
        raise HTTPException(status_code=404, detail="App icon not found.")
    return FileResponse(APP_ICON_PATH)


class MatchupDefenseFilter(BaseModel):
    view: Literal["synergy", "zones", "shooting"]
    group: Literal["top", "bottom"]


class MatchupArchiveState(BaseModel):
    profiles: Optional[List[Dict[str, Any]]] = None
    rankings: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    games: Optional[List[Dict[str, Any]]] = None
    view: Literal["synergy", "zones", "shooting"] = "synergy"
    metric: Optional[Literal["fg_pct", "ppg", "fga_per_game", "fgm_per_game", "ppp"]] = None
    metrics: Dict[Literal["synergy", "zones", "shooting"], Literal["fg_pct", "ppg", "fga_per_game", "fgm_per_game", "ppp"]] = Field(default_factory=dict)
    bucket: Literal["ten", "quartile"] = "ten"
    filters: List[Tuple[str, MatchupDefenseFilter]] = Field(default_factory=list, max_length=20)


class MatchupArchiveRequest(AnalysisDefenseRankingsRequest, OffensePracticeRequest):
    offensive_bench: List[str] = Field(default_factory=list, max_length=23)
    defensive_lineup: List[str] = Field(default_factory=list)
    defensive_bench: List[str] = Field(default_factory=list)
    injuries: List[str] = Field(default_factory=list)
    coach_context: str = ""
    archive_id: uuid.UUID
    create: bool = False
    state: MatchupArchiveState


@app.post("/archive/matchup-tables")
def archive_save_matchup(request: MatchupArchiveRequest) -> Dict[str, str]:
    archive_id = str(request.archive_id)
    path = MATCHUP_ARCHIVE_DIR / f"{archive_id}.json"
    try:
        request.recent_games()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    with SAVED_RUNS_LOCK:
        if not path.is_file() and not request.create:
            raise HTTPException(404, "Saved matchup no longer exists.")
        if request.create and path.is_file():
            return {"group_id": archive_id}
        MATCHUP_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        record = request.model_dump(exclude={"archive_id", "create"})
        saved_at = (json.loads(path.read_text(encoding="utf-8"))["saved_at"] if path.is_file()
                    else datetime.now().isoformat(sep=" ", timespec="seconds"))
        record.update(kind="matchup_tables", group_id=archive_id, saved_at=saved_at)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
    return {"group_id": archive_id}


@app.get("/archive/matchup-tables/{archive_id}")
def archive_get_matchup(archive_id: uuid.UUID) -> Dict[str, Any]:
    path = MATCHUP_ARCHIVE_DIR / f"{archive_id}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise HTTPException(404, "Saved matchup could not be found.") from exc


@app.get("/archive")
def archive_page() -> FileResponse:
    rebuild_runs_index()
    if not RUNS_INDEX_PATH.exists():
        raise HTTPException(status_code=404, detail="Archive page not found.")
    return FileResponse(RUNS_INDEX_PATH)


@app.get("/archive/data")
def archive_data() -> Dict[str, Any]:
    runs = _load_saved_runs() + [{k: v for k, v in match.items() if k != "state"} for match in _load_matchup_archives()]
    return {"groups": runs, "runs": runs}


@app.get("/over-blacklist")
def get_over_blacklist() -> Dict[str, List[str]]:
    return {"players": _load_over_blacklist()}


@app.post("/over-blacklist")
def add_over_blacklist_player(request: OverBlacklistAddRequest) -> Dict[str, Any]:
    name = re.sub(r"\s+", " ", request.name).strip()
    if not _over_blacklist_key(name):
        raise HTTPException(status_code=400, detail="Enter a player name.")
    with OVER_BLACKLIST_LOCK:
        players = _load_over_blacklist()
        added = _over_blacklist_key(name) not in {_over_blacklist_key(player) for player in players}
        if added:
            players.append(name)
            _save_over_blacklist(players)
    return {"players": players, "added": added}


@app.delete("/over-blacklist/{name}")
def remove_over_blacklist_player(name: str) -> Dict[str, List[str]]:
    with OVER_BLACKLIST_LOCK:
        players = _load_over_blacklist()
        kept = [player for player in players if _over_blacklist_key(player) != _over_blacklist_key(name)]
        if len(kept) == len(players):
            raise HTTPException(status_code=404, detail="Player is not on the blacklist.")
        _save_over_blacklist(kept)
    return {"players": kept}


@app.post("/archive/delete/{group_id}")
def archive_delete(group_id: str) -> Dict[str, Any]:
    with SAVED_RUNS_LOCK:
        try:
            archive_id = str(uuid.UUID(group_id))
        except ValueError:
            archive_id = None
        path = MATCHUP_ARCHIVE_DIR / f"{archive_id}.json"
        if archive_id and path.is_file():
            path.unlink()
        else:
            runs = _load_saved_runs()
            kept = [item for item in runs if item.get("group_id") != group_id]
            if len(kept) != len(runs):
                _write_saved_runs(kept)
    rebuild_runs_index()
    return {"deleted": True, "group_id": group_id}


@app.post("/archive/delete-all")
def archive_delete_all() -> Dict[str, Any]:
    with SAVED_RUNS_LOCK:
        _write_saved_runs([])
        for path in MATCHUP_ARCHIVE_DIR.glob("*.json"):
            path.unlink()
    rebuild_runs_index()
    return {"deleted": True, "scope": "all"}


@app.post("/archive/delete-before")
def archive_delete_before(request: ArchiveDeleteBeforeRequest) -> Dict[str, Any]:
    cutoff_date = datetime.strptime(request.before_date, "%Y-%m-%d").date()
    with SAVED_RUNS_LOCK:
        kept_runs: List[Dict[str, Any]] = []
        deleted_count = 0
        for run in _load_saved_runs():
            saved_at = _parse_saved_run_datetime(run.get("saved_at"))
            if saved_at is not None and saved_at.date() < cutoff_date:
                deleted_count += 1
                continue
            kept_runs.append(run)
        if deleted_count:
            _write_saved_runs(kept_runs)
        for match in _load_matchup_archives():
            saved_at = _parse_saved_run_datetime(match.get("saved_at"))
            if saved_at is not None and saved_at.date() < cutoff_date:
                (MATCHUP_ARCHIVE_DIR / f"{uuid.UUID(match['group_id'])}.json").unlink(missing_ok=True)
                deleted_count += 1
    rebuild_runs_index()
    return {"deleted": True, "scope": "before_date", "before_date": request.before_date, "deleted_count": deleted_count}


@app.post("/analyze")
def analyze(request: AnalysisRequest) -> Dict[str, Any]:
    try:
        return run_three_step_analysis(request)
    except ResumableAnalysisError as exc:
        raise HTTPException(
            status_code=429 if exc.rate_limited else 500,
            detail={
                "message": str(exc),
                "resumable": True,
                "resume_from_step": exc.resume_from_step,
                "rate_limited": exc.rate_limited,
                "category": exc.category,
                "step": exc.step,
            },
        ) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/research/offense/practice/stream")
async def offense_practice_stream(request: OffensePracticeRequest) -> StreamingResponse:
    queue: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()
    loop = asyncio.get_running_loop()
    cancelled = threading.Event()

    def emit(event_type: str, payload: Dict[str, Any]) -> None:
        asyncio.run_coroutine_threadsafe(queue.put({"type": event_type, "payload": payload}), loop)

    async def event_stream():
        def worker():
            try:
                run_offense_practice(request, emit=emit, cancel_check=cancelled.is_set)
            except Exception as exc:
                emit("error", {"message": str(exc)})
            finally:
                asyncio.run_coroutine_threadsafe(queue.put(None), loop)

        task = asyncio.create_task(asyncio.to_thread(worker))
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield f"data: {json.dumps(item)}\n\n"
        finally:
            cancelled.set()
            await task

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.post("/research/defense/stream")
async def defense_research_stream(request: DefenseResearchRequest) -> StreamingResponse:
    queue: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()
    loop = asyncio.get_running_loop()
    cancelled = threading.Event()

    def emit(event_type: str, payload: Dict[str, Any]) -> None:
        asyncio.run_coroutine_threadsafe(queue.put({"type": event_type, "payload": payload}), loop)

    async def event_stream():
        def worker():
            try:
                run_defense_research_only(request, emit=emit, cancel_check=cancelled.is_set)
            except Exception as exc:
                emit("error", {"message": str(exc)})
            finally:
                asyncio.run_coroutine_threadsafe(queue.put(None), loop)

        task = asyncio.create_task(asyncio.to_thread(worker))
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield f"data: {json.dumps(item)}\n\n"
        finally:
            cancelled.set()
            await task

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.post("/analyze/stream")
async def analyze_stream(request: AnalysisRequest) -> StreamingResponse:
    queue: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()
    loop = asyncio.get_running_loop()
    cancelled = threading.Event()

    def emit(event_type: str, payload: Dict[str, Any]) -> None:
        asyncio.run_coroutine_threadsafe(queue.put({"type": event_type, "payload": payload}), loop)

    async def event_stream():
        def worker():
            try:
                run_three_step_analysis(request, emit=emit, cancel_check=cancelled.is_set)
            except ResumableAnalysisError as exc:
                asyncio.run_coroutine_threadsafe(
                    queue.put(
                        {
                            "type": "error",
                            "payload": {
                                "message": str(exc),
                                "resumable": True,
                                "resume_from_step": exc.resume_from_step,
                                "rate_limited": exc.rate_limited,
                                "category": exc.category,
                                "step": exc.step,
                            },
                        }
                    ),
                    loop,
                )
            except Exception as exc:
                asyncio.run_coroutine_threadsafe(queue.put({"type": "error", "payload": {"message": str(exc)}}), loop)
            finally:
                asyncio.run_coroutine_threadsafe(queue.put(None), loop)

        task = asyncio.create_task(asyncio.to_thread(worker))
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield f"data: {json.dumps(item)}\n\n"
        finally:
            cancelled.set()
            await task

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.post("/shutdown")
def shutdown(shutdown_source: Optional[str] = Header(default=None, alias="X-NBA-Shutdown")) -> Dict[str, bool]:
    if shutdown_source != "local-launcher":
        raise HTTPException(status_code=403, detail="Shutdown is only available to the app launcher.")

    def _stop() -> None:
        os._exit(0)

    threading.Timer(0.5, _stop).start()
    return {"ok": True}
