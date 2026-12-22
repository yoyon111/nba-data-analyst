from __future__ import annotations

import argparse
import json
from pathlib import Path

import nba_chat_app_clean as app


def _split_csv(value: str) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the defense search/research pipeline only, without the full four-step analysis."
    )
    parser.add_argument("--team", required=True, help="Defensive team name, e.g. 'Minnesota Timberwolves'")
    parser.add_argument("--season", default=app.CURRENT_SEASON, help="Season target, e.g. '2025-26'")
    parser.add_argument("--lineup", default="", help="Comma-separated lineup players")
    parser.add_argument("--coach", default="", help="Coach context")
    parser.add_argument("--injuries", default="", help="Comma-separated injuries / absences")
    parser.add_argument(
        "--model",
        default=app.HELPER_MODEL,
        help="Chat model for the lightweight run. Defaults to the helper model.",
    )
    parser.add_argument(
        "--reasoning",
        default=app.HELPER_REASONING_EFFORT,
        help="Reasoning effort for the lightweight run. Defaults to helper reasoning.",
    )
    parser.add_argument(
        "--json-out",
        default="",
        help="Optional path to write the source debug payload as JSON.",
    )
    args = parser.parse_args()

    lineup = _split_csv(args.lineup)
    injuries = _split_csv(args.injuries)

    app.HELPER_MODEL = args.model
    app.HELPER_REASONING_EFFORT = args.reasoning
    stats_client = app.NBAStatsLiteClient()
    brave_client = app.BraveSearchClient(app.os.getenv("BRAVE_API_KEY", ""))
    exa_client = app.ExaSearchClient(app.os.getenv("EXA_API_KEY", ""))

    research_block, _, source_debug, _ = app.build_defense_research(
        stats_client,
        args.team,
        lineup,
        args.coach,
        injuries,
        args.season,
        brave_client,
        exa_client,
    )

    print(research_block)

    if args.json_out:
        out_path = Path(args.json_out)
        out_path.write_text(json.dumps(source_debug, indent=2), encoding="utf-8")
        print(f"\n[debug] wrote source funnel to {out_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
