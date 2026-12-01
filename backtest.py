"""
Reproducible Backtest & Replay Harness for the FPL Monte Carlo Simulator.

Replays historical gameweek snapshots from git history (without future data leakage)
and scores predictions against actual FPL outcomes and underlying expected points (xPts),
benchmarked against FPL's own `ep_next`.
"""

import argparse
import collections
import json
import math
import os
import subprocess
import time
import urllib.request
from concurrent.futures import ProcessPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from fpl_api import FPLApiClient
from simulator import FPLMonteCarloSimulator

BACKTEST_ROOT = os.path.join(".fpl_cache", "backtest")
SNAPSHOTS_DIR = os.path.join(BACKTEST_ROOT, "snapshots")
LIVE_DIR = os.path.join(BACKTEST_ROOT, "live")

GW_COMMITS: Dict[int, str] = {
    6: "fbdb37b",
    7: "40baaed",
    8: "0e1a730",
    9: "64793be",
    10: "96e6910",
    11: "c411c91",
    12: "e3c761b",
}

GOAL_PTS = {"GKP": 6, "DEF": 6, "MID": 5, "FWD": 4}
CS_PTS = {"GKP": 4, "DEF": 4, "MID": 1, "FWD": 0}


def _git_show_bytes(commit: str, repo_path: str) -> bytes:
    return subprocess.check_output(["git", "show", f"{commit}:{repo_path}"])


def ensure_snapshot(gw: int) -> str:
    """Lazily extract a leakage-free historical GW snapshot from git into .fpl_cache/backtest/."""
    snap_dir = os.path.join(SNAPSHOTS_DIR, f"gw{gw}")
    marker = os.path.join(snap_dir, ".ready")
    if os.path.exists(marker):
        return snap_dir

    if gw not in GW_COMMITS:
        raise ValueError(f"No git snapshot commit configured for GW{gw}")
    commit = GW_COMMITS[gw]
    os.makedirs(snap_dir, exist_ok=True)

    core_files = [
        "bootstrap_static.json",
        "future_fixtures.json",
        "player_histories.json",
        "player_past_histories.json",
    ]
    for fname in core_files:
        data = _git_show_bytes(commit, f".fpl_cache/{fname}")
        with open(os.path.join(snap_dir, fname), "wb") as f:
            f.write(data)

    # Archived predictions for comparison
    try:
        arch = _git_show_bytes(commit, ".fpl_cache/simulations_10k_fixtures_1.json")
        with open(os.path.join(snap_dir, "archived_sim1.json"), "wb") as f:
            f.write(arch)
    except subprocess.CalledProcessError:
        pass

    # Strictly include eye-test files from earlier gameweeks (k < gw) to prevent leakage
    tree_out = subprocess.check_output(
        ["git", "ls-tree", "--name-only", f"{commit}:.fpl_cache"], text=True
    )
    for fname in tree_out.splitlines():
        if fname.startswith("eye_test_gw") and fname.endswith(".json"):
            try:
                gw_num = int(fname.split("_")[2].replace("gw", ""))
            except (IndexError, ValueError):
                continue
            if gw_num < gw:
                data = _git_show_bytes(commit, f".fpl_cache/{fname}")
                with open(os.path.join(snap_dir, fname), "wb") as f:
                    f.write(data)

    with open(marker, "w", encoding="utf-8") as f:
        f.write(commit)
    return snap_dir


def ensure_live_data(gws: List[int]) -> Tuple[Dict[int, Dict[int, Any]], List[Dict[str, Any]]]:
    """Lazily fetch and cache actual GW live stats and full fixture results."""
    os.makedirs(LIVE_DIR, exist_ok=True)
    fixtures_path = os.path.join(BACKTEST_ROOT, "fixtures_all.json")
    if not os.path.exists(fixtures_path):
        req = urllib.request.Request(
            "https://fantasy.premierleague.com/api/fixtures/",
            headers={"User-Agent": "Mozilla/5.0 (FPL-MonteCarlo/1.0)"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            with open(fixtures_path, "wb") as f:
                f.write(resp.read())
    with open(fixtures_path, "r", encoding="utf-8") as f:
        fixtures_all = json.load(f)

    live_by_gw: Dict[int, Dict[int, Any]] = {}
    for gw in gws:
        live_path = os.path.join(LIVE_DIR, f"gw{gw}.json")
        if not os.path.exists(live_path):
            req = urllib.request.Request(
                f"https://fantasy.premierleague.com/api/event/{gw}/live/",
                headers={"User-Agent": "Mozilla/5.0 (FPL-MonteCarlo/1.0)"},
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                with open(live_path, "wb") as f:
                    f.write(resp.read())
        with open(live_path, "r", encoding="utf-8") as f:
            raw_live = json.load(f)
        live_by_gw[gw] = {e["id"]: e for e in raw_live["elements"]}

    return live_by_gw, fixtures_all


def _simulate_gw_worker(args: Tuple[int, str, int, bool, int]) -> Tuple[int, List[Dict[str, Any]]]:
    gw, snap_dir, n_sims, use_eye_test, seed = args
    client = FPLApiClient(cache_dir=snap_dir, offline=True)
    sim = FPLMonteCarloSimulator(random_seed=seed + gw)

    boot = client.get_bootstrap()
    pos_map = client.get_positions_map()
    teams_map = client.get_teams_map()

    if hasattr(sim, "simulate_gameweek_from_client"):
        players = sim.simulate_gameweek_from_client(
            client=client, n_simulations=n_sims, use_eye_test=use_eye_test
        )
        return gw, players

    players = []
    for raw in boot["elements"]:
        pid = raw["id"]
        tid = raw["team"]
        pos = pos_map.get(raw["element_type"], "MID")
        pdata = {"raw": raw, "minutes": raw.get("minutes", 0)}
        prof = client.build_player_profile(pdata, use_eye_test=use_eye_test)
        upcoming = client.get_upcoming_fixtures(tid, count=1)
        fix = upcoming[0] if upcoming else {}
        summary = sim.run(prof, n_simulations=n_sims)
        dist = {int(k): round(float(v), 4) for k, v in summary.distribution.items()}
        cs_prob = round(prof.team_clean_sheet_prob * 100, 1) if pos != "FWD" else 0.0
        defcon_prob = round(summary.defcon_rate * 100, 1)
        players.append({
            "id": pid,
            "name": raw["web_name"],
            "team": teams_map.get(tid, "Team"),
            "team_id": tid,
            "position": pos,
            "price": round(float(raw.get("now_cost") or 0) / 10.0, 1),
            "minutes": raw.get("minutes", 0),
            "status": raw.get("status", "a"),
            "selected_by_percent": float(raw.get("selected_by_percent") or 0.0),
            "npxg90": prof.npxG90,
            "xa90": prof.xA90,
            "def_contrib90": prof.defensive_contrib_per_90,
            "saves90": prof.saves_per_90,
            "start_prob": round(prof.start_prob * 100, 0),
            "xp": round(summary.mean_points, 2),
            "floor": round(summary.p10, 1),
            "median": round(summary.median_points, 1),
            "ceiling": round(summary.p90, 1),
            "haul_prob": round(summary.haul_rate * 100, 1),
            "defcon_prob": defcon_prob,
            "cs_prob": cs_prob,
            "fixtures": [{
                "event": fix.get("event"),
                "opponent": fix.get("display", "Upcoming"),
                "opponent_name": fix.get("opponent_name", "Opponent"),
                "is_home": fix.get("is_home", True),
                "fdr": fix.get("fdr", 3),
                "match_xp": round(summary.mean_points, 2),
                "cs_prob": cs_prob,
                "defcon_prob": defcon_prob,
            }],
            "distribution": dist,
            "eye_test_attack_mult": prof.eye_test_attack_mult,
            "eye_test_defense_mult": prof.eye_test_defense_mult,
        })
    return gw, players


def _spearman(x: np.ndarray, y: np.ndarray) -> float:
    def _rank(arr: np.ndarray) -> np.ndarray:
        order = np.argsort(arr, kind="mergesort")
        rk = np.empty(len(arr), dtype=float)
        rk[order] = np.arange(len(arr), dtype=float)
        for v in np.unique(arr):
            mask = arr == v
            if np.sum(mask) > 1:
                rk[mask] = np.mean(rk[mask])
        return rk

    if len(x) < 2 or np.std(x) == 0 or np.std(y) == 0:
        return 0.0
    return float(np.corrcoef(_rank(x), _rank(y))[0, 1])


def _calc_metrics(rows: List[Dict[str, Any]], pred_key: str, act_key: str = "pts") -> Dict[str, float]:
    p = np.array([r[pred_key] for r in rows], dtype=float)
    y = np.array([r[act_key] for r in rows], dtype=float)
    return {
        "n": len(rows),
        "mae": float(np.mean(np.abs(p - y))),
        "rmse": float(np.sqrt(np.mean((p - y) ** 2))),
        "bias": float(np.mean(p - y)),
        "spearman": _spearman(p, y),
        "mean_pred": float(np.mean(p)),
        "mean_act": float(np.mean(y)),
    }


def build_evaluation_rows(
    gws: List[int],
    sims_by_gw: Dict[int, List[Dict[str, Any]]],
    live_by_gw: Dict[int, Dict[int, Any]],
    fixtures_all: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for gw in gws:
        snap_dir = ensure_snapshot(gw)
        with open(os.path.join(snap_dir, "bootstrap_static.json"), "r", encoding="utf-8") as f:
            boot = {p["id"]: p for p in json.load(f)["elements"]}
        sims = {p["id"]: p for p in sims_by_gw[gw]}
        live = live_by_gw[gw]

        fx_map: Dict[int, Tuple[Dict[str, Any], bool]] = {}
        for fix in fixtures_all:
            if fix.get("event") == gw:
                fx_map[fix["team_h"]] = (fix, True)
                fx_map[fix["team_a"]] = (fix, False)

        for pid, s in sims.items():
            if pid not in live:
                continue
            a = live[pid]["stats"]
            b = boot.get(pid, {})
            pos = s["position"]
            fix, is_home = fx_map.get(s["team_id"], (None, None))
            opp_goals = None
            if fix is not None:
                opp_goals = fix["team_a_score"] if is_home else fix["team_h_score"]

            dist = {int(k): v for k, v in s.get("distribution", {}).items()}
            cdf_below = sum(v for k, v in dist.items() if k < a["total_points"])
            cdf_at = dist.get(a["total_points"], 0.0)

            xg = float(a["expected_goals"])
            xa = float(a["expected_assists"])
            xgc = float(a["expected_goals_conceded"])
            under = (
                a["total_points"]
                - a["goals_scored"] * GOAL_PTS[pos]
                - a["assists"] * 3
                + xg * GOAL_PTS[pos]
                + xa * 3
            )
            if a["minutes"] >= 60:
                under += (math.exp(-xgc) - a["clean_sheets"]) * CS_PTS[pos]

            defcon_pts = sum(
                st["points"]
                for ex in live[pid].get("explain", [])
                for st in ex.get("stats", [])
                if st.get("identifier") == "defensive_contribution"
            )

            rows.append({
                "gw": gw,
                "id": pid,
                "name": s["name"],
                "team": s["team"],
                "team_id": s["team_id"],
                "pos": pos,
                "price": s["price"],
                "status": s.get("status"),
                "chance": b.get("chance_of_playing_next_round"),
                "xp": s["xp"],
                "ep_fpl": float(b.get("ep_next") or 0.0),
                "start_prob": s["start_prob"] / 100.0,
                "cs_prob": s["cs_prob"] / 100.0,
                "defcon_prob": s["defcon_prob"] / 100.0,
                "npxg90": s["npxg90"],
                "xa90": s["xa90"],
                "def90": s["def_contrib90"],
                "saves90": s["saves90"],
                "eye_att": s.get("eye_test_attack_mult") or 1.0,
                "floor": s["floor"],
                "ceiling": s["ceiling"],
                "haul_prob": s["haul_prob"] / 100.0,
                "pts": a["total_points"],
                "mins": a["minutes"],
                "starts": a["starts"],
                "goals": a["goals_scored"],
                "assists": a["assists"],
                "cs": a["clean_sheets"],
                "gc": a["goals_conceded"],
                "bonus": a["bonus"],
                "saves": a["saves"],
                "xg": xg,
                "xa": xa,
                "xgc": xgc,
                "under": under,
                "defcon": 1 if defcon_pts > 0 else 0,
                "yc": a["yellow_cards"],
                "opp_goals": opp_goals,
                "home": is_home,
                "pit": cdf_below + 0.5 * cdf_at,
                "fdr": s["fixtures"][0]["fdr"] if s.get("fixtures") else None,
            })
    return rows


def summarize_and_print(rows: List[Dict[str, Any]], gws: List[int]) -> Dict[str, Any]:
    relevant = [r for r in rows if r["xp"] >= 2.0 or r["mins"] > 0]
    played = [r for r in rows if r["mins"] > 0]
    m_rel = _calc_metrics(relevant, "xp", "pts")
    m_rel_u = _calc_metrics(relevant, "xp", "under")
    m_fpl = _calc_metrics(relevant, "ep_fpl", "pts")
    m_fpl_u = _calc_metrics(relevant, "ep_fpl", "under")
    m_play = _calc_metrics(played, "xp", "pts")
    m_play_u = _calc_metrics(played, "xp", "under")

    print("=" * 78)
    print(f"FPL MONTE CARLO BACKTEST REPORT (GW{min(gws)}-GW{max(gws)}, n={len(rows)} rows, relevant={len(relevant)}, played={len(played)})")
    print("=" * 78)
    print(f"Relevant vs Actual : Sim MAE={m_rel['mae']:.3f} RMSE={m_rel['rmse']:.3f} Bias={m_rel['bias']:+.3f} Rho={m_rel['spearman']:.3f}"
          f" | FPL MAE={m_fpl['mae']:.3f} Bias={m_fpl['bias']:+.3f} Rho={m_fpl['spearman']:.3f}")
    print(f"Relevant vs xPts   : Sim MAE={m_rel_u['mae']:.3f} RMSE={m_rel_u['rmse']:.3f} Bias={m_rel_u['bias']:+.3f} Rho={m_rel_u['spearman']:.3f}"
          f" | FPL MAE={m_fpl_u['mae']:.3f} Rho={m_fpl_u['spearman']:.3f}")
    print(f"Played (fixed n)   : Sim MAE={m_play['mae']:.3f} Bias={m_play['bias']:+.3f} Rho={m_play['spearman']:.3f}"
          f" | vs xPts MAE={m_play_u['mae']:.3f} Bias={m_play_u['bias']:+.3f}")

    print("\n--- Per-Position (Relevant) ---")
    pos_summary = {}
    for pos in ["GKP", "DEF", "MID", "FWD"]:
        sub = [r for r in relevant if r["pos"] == pos]
        mp = _calc_metrics(sub, "xp", "pts")
        mu = _calc_metrics(sub, "xp", "under")
        pos_summary[pos] = mp
        print(f"  {pos}: n={mp['n']:3d} xP={mp['mean_pred']:.2f} Act={mp['mean_act']:.2f} xPts={mu['mean_act']:.2f} Bias={mp['bias']:+.2f} MAE={mp['mae']:.2f} Rho={mp['spearman']:.3f}")

    print("\n--- Calibration by xP Bucket (All Players) ---")
    buckets = [(-9, 0.5), (0.5, 1.5), (1.5, 2.5), (2.5, 3.5), (3.5, 4.5), (4.5, 5.5), (5.5, 7.0), (7.0, 99.0)]
    bucket_errs = []
    for lo, hi in buckets:
        sub = [r for r in rows if lo <= r["xp"] < hi]
        if not sub:
            continue
        mxp = float(np.mean([r["xp"] for r in sub]))
        mact = float(np.mean([r["pts"] for r in sub]))
        mund = float(np.mean([r["under"] for r in sub]))
        if lo >= 1.5 and len(sub) >= 20:
            bucket_errs.append(abs(mxp - mact) / max(0.1, mact))
        print(f"  [{lo:4.1f}, {hi:4.1f}): n={len(sub):4d} xP={mxp:.2f} Act={mact:.2f} xPts={mund:.2f} Diff={mxp-mact:+.2f}")

    # Start probability Brier
    sp = np.array([r["start_prob"] for r in rows])
    st = np.array([r["starts"] for r in rows])
    start_brier = float(np.mean((sp - st) ** 2))
    f75 = [r for r in rows if r["chance"] == 75]
    print(f"\n--- Minutes & Availability ---\n  Start Brier={start_brier:.4f}", end="")
    if f75:
        print(f" | 75%-flagged (n={len(f75)}): pred_start={np.mean([r['start_prob'] for r in f75]):.2f} actual_start={np.mean([r['starts'] for r in f75]):.2f} xP={np.mean([r['xp'] for r in f75]):.2f} Act={np.mean([r['pts'] for r in f75]):.2f}")
    else:
        print()

    # Clean sheets (team-level)
    team_groups: Dict[Tuple[int, int], List[Dict[str, Any]]] = collections.defaultdict(list)
    for r in rows:
        if r["pos"] in ("DEF", "GKP") and r["cs_prob"] > 0 and r["opp_goals"] is not None:
            team_groups[(r["gw"], r["team_id"])].append(r)
    cs_preds = np.array([float(np.median([x["cs_prob"] for x in rs])) for rs in team_groups.values()])
    cs_acts = np.array([1.0 if rs[0]["opp_goals"] == 0 else 0.0 for rs in team_groups.values()])
    cs_brier = float(np.mean((cs_preds - cs_acts) ** 2))
    print(f"--- Clean Sheets (Team-Level, n={len(cs_preds)}) ---\n  Mean Pred={cs_preds.mean():.3f} Actual={cs_acts.mean():.3f} Brier={cs_brier:.4f}")

    # DefCon conditional on 60+ mins
    print("--- DefCon (Played 60+ mins) ---")
    for pos in ["DEF", "MID"]:
        sub = [r for r in rows if r["pos"] == pos and r["mins"] >= 60]
        sub_st = [r for r in sub if r["start_prob"] >= 0.70]
        cond_pred = np.mean([min(1.0, r["defcon_prob"] / max(0.5, r["start_prob"])) for r in sub_st]) if sub_st else 0.0
        print(f"  {pos} (all 60+, n={len(sub)}): uncond_pred={np.mean([r['defcon_prob'] for r in sub]):.3f} actual={np.mean([r['defcon'] for r in sub]):.3f}"
              f" | likely starters (n={len(sub_st)}): cond_pred~{cond_pred:.3f} actual={np.mean([r['defcon'] for r in sub_st]):.3f}")

    # Distribution & top-10 picks
    below_p10 = float(np.mean([r["pts"] < r["floor"] for r in relevant]))
    above_p90 = float(np.mean([r["pts"] > r["ceiling"] for r in relevant]))
    top10_sim, top10_fpl = [], []
    for gw in gws:
        g_rows = [r for r in rows if r["gw"] == gw]
        top10_sim.extend(sorted(g_rows, key=lambda r: -r["xp"])[:10])
        top10_fpl.extend(sorted(g_rows, key=lambda r: -r["ep_fpl"])[:10])
    top10_sim_act = float(np.mean([r["pts"] for r in top10_sim]))
    top10_sim_xp = float(np.mean([r["xp"] for r in top10_sim]))
    top10_fpl_act = float(np.mean([r["pts"] for r in top10_fpl]))

    print(f"--- Distribution & Top-10 Picks ---")
    print(f"  < P10 rate={below_p10*100:.1f}% (target ~10%) | > P90 rate={above_p90*100:.1f}% (target ~10%)")
    print(f"  Top-10 xP picks: Sim xP={top10_sim_xp:.2f} -> Act={top10_sim_act:.2f} | FPL Top-10 Act={top10_fpl_act:.2f}")

    return {
        "rel_mae": m_rel["mae"],
        "rel_rmse": m_rel["rmse"],
        "rel_bias": m_rel["bias"],
        "rel_spearman": m_rel["spearman"],
        "rel_xpts_mae": m_rel_u["mae"],
        "play_mae": m_play["mae"],
        "play_bias": m_play["bias"],
        "play_spearman": m_play["spearman"],
        "play_xpts_mae": m_play_u["mae"],
        "fpl_rel_mae": m_fpl["mae"],
        "fpl_rel_spearman": m_fpl["spearman"],
        "start_brier": start_brier,
        "cs_brier": cs_brier,
        "below_p10": below_p10,
        "above_p90": above_p90,
        "top10_sim_act": top10_sim_act,
        "top10_sim_xp": top10_sim_xp,
        "top10_fpl_act": top10_fpl_act,
        "def_bias": pos_summary["DEF"]["bias"],
        "max_bucket_rel_err": max(bucket_errs) if bucket_errs else 0.0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay historical GWs against actual FPL outcomes.")
    parser.add_argument("--gws", type=str, default="7,8,9,10,11,12", help="Comma-separated GWs (default: 7,8,9,10,11,12)")
    parser.add_argument("--sims", type=int, default=2000, help="Monte Carlo iterations per player (default: 2000)")
    parser.add_argument("--seed", type=int, default=42, help="Base random seed (default: 42)")
    parser.add_argument("--archived", action="store_true", help="Score original archived predictions instead of replaying current code")
    parser.add_argument("--no-eye-test", action="store_true", help="Disable eye-test modifiers during replay")
    parser.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 4), help="Parallel worker processes")
    parser.add_argument("--save-metrics", type=str, default=None, help="Save summary metrics JSON to path")
    parser.add_argument("--compare", type=str, default=None, help="Compare against a saved metrics JSON")
    args = parser.parse_args()

    gws = [int(x.strip()) for x in args.gws.split(",") if x.strip()]
    t0 = time.time()
    live_by_gw, fixtures_all = ensure_live_data(gws)
    snap_dirs = {gw: ensure_snapshot(gw) for gw in gws}

    sims_by_gw: Dict[int, List[Dict[str, Any]]] = {}
    if args.archived:
        for gw in gws:
            arch_path = os.path.join(snap_dirs[gw], "archived_sim1.json")
            with open(arch_path, "r", encoding="utf-8") as f:
                sims_by_gw[gw] = json.load(f)["players"]
    else:
        tasks = [(gw, snap_dirs[gw], args.sims, not args.no_eye_test, args.seed) for gw in gws]
        with ProcessPoolExecutor(max_workers=min(args.workers, len(tasks))) as executor:
            for gw, players in executor.map(_simulate_gw_worker, tasks):
                sims_by_gw[gw] = players

    rows = build_evaluation_rows(gws, sims_by_gw, live_by_gw, fixtures_all)
    metrics = summarize_and_print(rows, gws)
    print(f"\nCompleted in {time.time() - t0:.1f}s")

    if args.compare and os.path.exists(args.compare):
        with open(args.compare, "r", encoding="utf-8") as f:
            prev = json.load(f)
        print("\n--- Comparison vs Baseline ---")
        for k in ["rel_mae", "rel_spearman", "rel_xpts_mae", "start_brier", "cs_brier", "def_bias", "above_p90", "top10_sim_act"]:
            if k in prev and k in metrics:
                print(f"  {k:16s}: {prev[k]:.4f} -> {metrics[k]:.4f} ({metrics[k]-prev[k]:+.4f})")

    if args.save_metrics:
        os.makedirs(os.path.dirname(args.save_metrics) or ".", exist_ok=True)
        with open(args.save_metrics, "w", encoding="utf-8") as f:
            json.dump(metrics, f, indent=2)
        print(f"Saved metrics to {args.save_metrics}")


if __name__ == "__main__":
    main()
