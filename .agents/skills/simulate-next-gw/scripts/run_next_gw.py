#!/usr/bin/env python3
"""
Auto-detects the latest completed gameweek and next upcoming gameweek from the
live FPL API, then runs batch_simulate_all.py and prints a summary.
"""

import argparse
import json
import os
import subprocess
import sys
import urllib.request
from typing import Dict, List, Optional, Tuple


BOOTSTRAP_URL = "https://fantasy.premierleague.com/api/bootstrap-static/"
FIXTURES_EVENT_URL = "https://fantasy.premierleague.com/api/fixtures/?event={event_id}"
HEADERS = {"User-Agent": "Mozilla/5.0 (FPL-MonteCarlo/1.0)"}


def fetch_json(url: str) -> object:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def all_fixtures_finished(event_id: int) -> bool:
    fixtures = fetch_json(FIXTURES_EVENT_URL.format(event_id=event_id))
    return bool(fixtures) and all(f.get("finished") for f in fixtures)


def detect_gameweeks() -> Tuple[int, int, List[int]]:
    """Return (next_gw, max_round, eye_test_window)."""
    bootstrap: Dict = fetch_json(BOOTSTRAP_URL)  # type: ignore[assignment]
    events = bootstrap.get("events", [])

    next_event = next((e for e in events if e.get("is_next")), None)
    current_event = next((e for e in events if e.get("is_current")), None)
    finished_events = [e["id"] for e in events if e.get("finished")]

    max_round: Optional[int] = max(finished_events) if finished_events else None

    # Bootstrap sometimes lags on `finished` even after all fixtures finish.
    if current_event and (max_round is None or current_event["id"] > max_round):
        if all_fixtures_finished(current_event["id"]):
            max_round = current_event["id"]

    if max_round is None:
        max_round = max((current_event["id"] - 1) if current_event else 1, 1)

    if next_event:
        next_gw = next_event["id"]
    else:
        next_gw = max_round + 1

    gw_window = [g for g in (max_round - 2, max_round - 1, max_round) if g >= 1]
    return next_gw, max_round, gw_window


def print_summary(next_gw: int) -> None:
    pred_path = os.path.join("predictions", f"gw{next_gw}.json")
    if os.path.exists(pred_path):
        with open(pred_path, encoding="utf-8") as f:
            gw_data = json.load(f)
        players = sorted(gw_data["players"], key=lambda p: p["xp"], reverse=True)
        print(f"\n=== GW{gw_data['gameweek']} Top 10 Projected Players ({gw_data['simulations']:,} sims) ===")
        for i, p in enumerate(players[:10], 1):
            fix = p["fixtures"][0]["opponent"] if p.get("fixtures") else "?"
            print(
                f"{i:2d}. {p['name']} ({p['position']}, {p['team']}, £{p['price']}m) "
                f"vs {fix}: xP={p['xp']:.2f}, Floor={p['floor']}, Ceil={p['ceiling']}, Haul={p['haul_prob']}%"
            )

    opt_path = os.path.join(".fpl_cache", "optimal_squad_gw_1.json")
    if os.path.exists(opt_path):
        with open(opt_path, encoding="utf-8") as f:
            opt = json.load(f)
        cap = opt.get("captain", {}).get("name", "N/A")
        print(
            f"\n=== Optimal GW{next_gw} Squad ===\n"
            f"Formation: {opt.get('formation')} | Cost: £{opt.get('total_cost')}m | Captain: {cap}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run FPL Monte Carlo batch simulations for the next gameweek.")
    parser.add_argument("--dry-run", action="store_true", help="Detect gameweeks and print command without running.")
    parser.add_argument("--sims", type=int, default=10000, help="Simulations per player (default: 10000).")
    parser.add_argument("--fixtures", type=str, default="1,2,3,4,5", help="Fixture horizons (default: 1,2,3,4,5).")
    parser.add_argument("--skip-optimizer", action="store_true", help="Pass --skip-optimizer to batch_simulate_all.py.")
    args = parser.parse_args()

    next_gw, max_round, gw_window = detect_gameweeks()
    gw_arg = ",".join(str(g) for g in gw_window)

    cmd = [
        sys.executable,
        "batch_simulate_all.py",
        "--gw", gw_arg,
        "--max-round", str(max_round),
        "--sims", str(args.sims),
        "--fixtures", args.fixtures,
    ]
    if args.skip_optimizer:
        cmd.append("--skip-optimizer")

    print(f"[*] Detected next gameweek: GW{next_gw} | Latest completed round: GW{max_round} | Eye-test window: {gw_arg}")
    print(f"[*] Command: {' '.join(cmd)}")

    if args.dry_run:
        return 0

    result = subprocess.run(cmd)
    if result.returncode == 0:
        print_summary(next_gw)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
