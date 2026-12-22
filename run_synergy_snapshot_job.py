"""Background entry point for the Windows daily Synergy snapshot task."""

from __future__ import annotations

import sys
import traceback
from contextlib import redirect_stdout
from datetime import datetime, timezone

from collect_synergy_snapshot import SNAPSHOT_DIR, collect


def main() -> int:
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    log_path = SNAPSHOT_DIR / "collector.log"
    with log_path.open("a", encoding="utf-8") as log:
        log.write(f"\n[{datetime.now(timezone.utc).isoformat(timespec='seconds')}] starting\n")
        try:
            with redirect_stdout(log):
                payload = collect()
            changes = payload["gp_change_since_previous"]
            log.write(
                f"daily synergy success; teams_updated={sum(value > 0 for value in changes.values())}; "
                f"multi_game_updates={[team for team, value in changes.items() if value > 1]}\n"
            )
            log.flush()
            from playerstyles import save_playerstyles_snapshots

            with redirect_stdout(log):
                save_playerstyles_snapshots(season=payload["season"], team_gp=payload["team_gp"])
            log.write("playerstyles synergy and shot snapshots success\n")
            return 0
        except Exception:
            traceback.print_exc(file=log)
            return 1


if __name__ == "__main__":
    sys.exit(main())
