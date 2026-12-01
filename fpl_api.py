"""
Official Fantasy Premier League (FPL) API Client.
Fetches live Opta stats (xG90, xA90, minutes, fixture, penalties) directly from FPL.
"""

import os
import json
import math
import time
import collections
import urllib.request
from typing import Dict, List, Optional, Any

import numpy as np

from player import PlayerProfile, Position


class FPLApiClient:
    """Client for official FPL API endpoints with local caching."""
    
    BOOTSTRAP_URL = "https://fantasy.premierleague.com/api/bootstrap-static/"
    FIXTURES_URL = "https://fantasy.premierleague.com/api/fixtures/?future=1"

    def __init__(self, cache_dir: str = ".fpl_cache", cache_ttl_seconds: int = 3600, offline: bool = False):
        self.cache_dir = cache_dir
        self.cache_ttl = cache_ttl_seconds
        self.offline = offline
        os.makedirs(self.cache_dir, exist_ok=True)
        self._bootstrap_data: Optional[Dict[str, Any]] = None
        self._fixtures_data: Optional[List[Dict[str, Any]]] = None
        self._past_histories_data: Optional[Dict[str, Any]] = None
        self._recent_histories_data: Optional[Dict[str, Any]] = None
        self._team_ratings_data: Optional[Dict[str, Any]] = None
        self._minutes_models: Optional[Dict[str, Any]] = None
        self._eye_test_manager = None

    @property
    def eye_test_manager(self):
        """Lazy loader for EyeTestManager to prevent circular imports."""
        if self._eye_test_manager is None:
            try:
                from eye_test import EyeTestManager
                self._eye_test_manager = EyeTestManager(cache_dir=self.cache_dir, fpl_client=self)
            except Exception:
                self._eye_test_manager = None
        return self._eye_test_manager

    def _fetch_with_cache(self, url: str, cache_filename: str, force_refresh: bool = False) -> Any:
        cache_path = os.path.join(self.cache_dir, cache_filename)
        
        # Check cache validity
        if not force_refresh and os.path.exists(cache_path):
            file_age = time.time() - os.path.getmtime(cache_path)
            if self.offline or file_age < self.cache_ttl:
                try:
                    with open(cache_path, "r", encoding="utf-8") as f:
                        return json.load(f)
                except Exception:
                    pass  # Fall back to live fetch if cache read fails

        if self.offline:
            raise FileNotFoundError(f"Offline cache miss for {cache_path}")

        # Live HTTP fetch
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (FPL-MonteCarlo/1.0)"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        # Save to local cache
        try:
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump(data, f)
        except Exception:
            pass

        return data

    def get_bootstrap(self, force_refresh: bool = False) -> Dict[str, Any]:
        """Fetch bootstrap-static containing players, teams, and gameweeks."""
        if self._bootstrap_data is None or force_refresh:
            self._bootstrap_data = self._fetch_with_cache(self.BOOTSTRAP_URL, "bootstrap_static.json", force_refresh=force_refresh)
        return self._bootstrap_data

    def get_fixtures(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """Fetch upcoming fixture schedule."""
        if self._fixtures_data is None or force_refresh:
            self._fixtures_data = self._fetch_with_cache(self.FIXTURES_URL, "future_fixtures.json", force_refresh=force_refresh)
        return self._fixtures_data

    def get_teams_map(self) -> Dict[int, str]:
        """Returns mapping from team ID to team short name."""
        data = self.get_bootstrap()
        return {t["id"]: t["name"] for t in data["teams"]}

    def get_positions_map(self) -> Dict[int, Position]:
        """Returns mapping from element_type ID to FPL Position string."""
        return {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}

    def get_past_histories(self) -> Dict[str, Any]:
        """Loads cached multi-season player histories for Bayesian prior blending."""
        if self._past_histories_data is None:
            cache_path = os.path.join(self.cache_dir, "player_past_histories.json")
            if os.path.exists(cache_path):
                try:
                    with open(cache_path, "r", encoding="utf-8") as f:
                        self._past_histories_data = json.load(f)
                except Exception:
                    self._past_histories_data = {}
            else:
                self._past_histories_data = {}
        return self._past_histories_data

    def get_recent_histories(self) -> Dict[str, Any]:
        """Loads cached recent round-by-round player histories."""
        if self._recent_histories_data is None:
            cache_path = os.path.join(self.cache_dir, "player_histories.json")
            if os.path.exists(cache_path):
                try:
                    with open(cache_path, "r", encoding="utf-8") as f:
                        self._recent_histories_data = json.load(f)
                except Exception:
                    self._recent_histories_data = {}
            else:
                self._recent_histories_data = {}
        return self._recent_histories_data

    def _fit_logistic_regression(self, X: np.ndarray, y: np.ndarray, l2: float = 10.0, iters: int = 25) -> np.ndarray:
        """Fit L2-regularized logistic regression via damped Newton-Raphson (IRLS)."""
        w = np.zeros(X.shape[1], dtype=float)
        reg = np.diag(np.r_[0.0, np.full(X.shape[1] - 1, l2)])
        for _ in range(iters):
            z = np.clip(X @ w, -20.0, 20.0)
            p = 1.0 / (1.0 + np.exp(-z))
            grad = X.T @ (p - y) + reg @ w
            H = (X.T * (p * (1.0 - p) + 1e-6)) @ X + reg
            step = np.linalg.solve(H, grad)
            w -= step
            if np.max(np.abs(step)) < 1e-5:
                break
        return w

    @staticmethod
    def _extract_minutes_features(prev_rounds: List[Dict[str, Any]], position: str, team_churn: float) -> np.ndarray:
        n = len(prev_rounds)
        l1_s = float(prev_rounds[-1].get("starts", 0)) if n >= 1 else 0.0
        l1_m = float(prev_rounds[-1].get("minutes", 0)) / 90.0 if n >= 1 else 0.0
        l1_sub = 1.0 if (n >= 1 and prev_rounds[-1].get("starts", 0) == 0 and prev_rounds[-1].get("minutes", 0) > 0) else 0.0
        l3 = prev_rounds[-3:] if n >= 1 else []
        l5 = prev_rounds[-5:] if n >= 1 else []
        s3 = sum(x.get("starts", 0) for x in l3) / max(1, len(l3))
        s5 = sum(x.get("starts", 0) for x in l5) / max(1, len(l5))
        m3 = sum(x.get("minutes", 0) for x in l3) / (90.0 * max(1, len(l3)))
        sub3 = sum(1 for x in l3 if x.get("starts", 0) == 0 and x.get("minutes", 0) > 0) / max(1, len(l3))
        played_l5 = 1.0 if any(x.get("minutes", 0) > 0 for x in l5) else 0.0
        sea_m = sum(x.get("minutes", 0) for x in prev_rounds)
        sea_s_rate = sum(x.get("starts", 0) for x in prev_rounds) / max(1.0, float(n))
        return np.array([
            1.0, l1_s, l1_m, l1_sub, s3, s5, m3, sub3, played_l5,
            sea_s_rate, min(1.0, sea_m / 450.0), team_churn,
            1.0 if position == "GKP" else 0.0,
            1.0 if position == "DEF" else 0.0,
            1.0 if position == "FWD" else 0.0,
        ], dtype=float)

    def _get_minutes_models(self) -> Dict[str, Any]:
        """Fit expanding-window start & sub-on logistic models and team churn rates from player_histories."""
        if self._minutes_models is not None:
            return self._minutes_models

        histories = self.get_recent_histories()
        boot = self.get_bootstrap()
        pos_map = self.get_positions_map()
        p_info = {p["id"]: (pos_map.get(p["element_type"], "MID"), p["team"]) for p in boot["elements"]}

        t_cnt: Dict[int, List[int]] = collections.defaultdict(lambda: [0, 0])
        X_st, y_st, X_sub, y_sub = [], [], [], []

        for pid_s, gs in histories.items():
            pid = int(pid_s)
            if pid not in p_info or len(gs) < 2:
                continue
            pos, tid = p_info[pid]
            gs_sorted = sorted(gs, key=lambda x: x.get("round", 0))
            for i in range(1, len(gs_sorted)):
                if gs_sorted[i - 1].get("starts", 0) == 1:
                    t_cnt[tid][0] += 1
                    t_cnt[tid][1] += (1 - gs_sorted[i].get("starts", 0))

        team_churn = {
            tid: (ben + 0.16 * 40.0) / (tot + 40.0)
            for tid, (tot, ben) in t_cnt.items()
        }

        for pid_s, gs in histories.items():
            pid = int(pid_s)
            if pid not in p_info or len(gs) < 2:
                continue
            pos, tid = p_info[pid]
            churn = team_churn.get(tid, 0.16)
            gs_sorted = sorted(gs, key=lambda x: x.get("round", 0))
            for i in range(1, len(gs_sorted)):
                g = gs_sorted[i]
                prev = gs_sorted[:i]
                feat = self._extract_minutes_features(prev, pos, churn)
                X_st.append(feat)
                y_st.append(float(g.get("starts", 0)))
                if g.get("starts", 0) == 0 and any(x.get("minutes", 0) > 0 for x in prev[-5:]):
                    X_sub.append(feat)
                    y_sub.append(1.0 if g.get("minutes", 0) > 0 else 0.0)

        if len(X_st) >= 200 and len(X_sub) >= 50:
            w_start = self._fit_logistic_regression(np.array(X_st), np.array(y_st), l2=10.0)
            w_sub = self._fit_logistic_regression(np.array(X_sub), np.array(y_sub), l2=10.0)
            ready = True
        else:
            w_start = None
            w_sub = None
            ready = False

        self._minutes_models = {
            "ready": ready,
            "w_start": w_start,
            "w_sub": w_sub,
            "team_churn": team_churn,
        }
        return self._minutes_models

    def search_players(self, query: str, limit: int = 8) -> List[Dict[str, Any]]:
        """Search players by query across web_name, first_name, and second_name."""
        data = self.get_bootstrap()
        teams = self.get_teams_map()
        positions = self.get_positions_map()
        q = query.strip().lower()

        results = []
        for p in data["elements"]:
            full_name = f"{p['first_name']} {p['second_name']}".lower()
            web_name = p["web_name"].lower()

            if q in web_name or q in full_name:
                results.append({
                    "id": p["id"],
                    "web_name": p["web_name"],
                    "full_name": f"{p['first_name']} {p['second_name']}",
                    "team": teams.get(p["team"], "Unknown"),
                    "team_id": p["team"],
                    "position": positions.get(p["element_type"], "MID"),
                    "price": round(float(p.get("now_cost") or 0) / 10.0, 1),
                    "minutes": p["minutes"],
                    "goals": p["goals_scored"],
                    "assists": p["assists"],
                    "xG90": float(p.get("expected_goals_per_90") or 0.0),
                    "xA90": float(p.get("expected_assists_per_90") or 0.0),
                    "xGC90": float(p.get("expected_goals_conceded_per_90") or 1.2),
                    "penalties_order": p.get("penalties_order"),
                    "chance_playing": p.get("chance_of_playing_next_round"),
                    "raw": p
                })


        # Sort by minutes played descending so starters show first
        results.sort(key=lambda x: x["minutes"], reverse=True)
        return results[:limit]

    def get_player_by_id(self, player_id: int) -> Optional[Dict[str, Any]]:
        """Look up raw player element by FPL ID."""
        data = self.get_bootstrap()
        for p in data["elements"]:
            if p["id"] == player_id:
                return p
        return None

    def _fit_poisson_team_model(
        self,
        data: Dict[str, Any],
        teams: Dict[int, str],
        team_ids: List[int],
        defensive_priors: Dict[str, float],
        half_life: float = 6.0,
        l2: float = 3.0,
        xg_weight: float = 0.80,
    ) -> Dict[str, Any]:
        """Fit time-decayed Poisson team attack/defense + home-advantage model on match-level xG and goals."""
        histories = self.get_recent_histories()
        if not histories or not team_ids:
            return {"ready": False, "mu": math.log(1.35), "home_adv": 0.16, "att": {}, "def": {}}

        p_team = {p["id"]: p["team"] for p in data["elements"]}
        half: Dict[tuple, List[Any]] = {}
        for pid_s, gs in histories.items():
            pid = int(pid_s)
            tid = p_team.get(pid)
            if tid is None:
                continue
            for g in gs:
                fid = g.get("fixture_id")
                rd = g.get("round", 0)
                if not fid or not rd:
                    continue
                key = (rd, fid, tid)
                if key not in half:
                    wh = bool(g.get("was_home"))
                    th, ta = g.get("team_h_score"), g.get("team_a_score")
                    gf = th if wh else ta
                    ga = ta if wh else th
                    half[key] = [g.get("opponent_id"), wh, gf, ga, 0.0]
                half[key][4] += float(g.get("expected_goals") or 0.0)

        matches = []
        for (rd, fid, tid), (oid, wh, gf, ga, xgf) in half.items():
            if not wh or (rd, fid, oid) not in half:
                continue
            xga = half[(rd, fid, oid)][4]
            matches.append({"round": rd, "home": tid, "away": oid, "hg": gf, "ag": ga, "hxg": xgf, "axg": xga})

        if len(matches) < 20:
            return {"ready": False, "mu": math.log(1.35), "home_adv": 0.16, "att": {}, "def": {}}

        idx = {t: i for i, t in enumerate(team_ids)}
        T = len(team_ids)
        max_r = max(m["round"] for m in matches)
        theta = np.zeros(2 + 2 * T, dtype=float)
        theta[0] = math.log(1.35)
        theta[1] = 0.16

        prior_vals = []
        for tid in team_ids:
            t_name = teams.get(tid, "")
            p_xgc = defensive_priors.get(t_name, 1.45)
            if t_name not in defensive_priors:
                for k, v in defensive_priors.items():
                    if k.lower() in t_name.lower():
                        p_xgc = v
                        break
            prior_vals.append(math.log(max(0.5, p_xgc) / 1.40))
        p_def = np.array(prior_vals, dtype=float) - float(np.mean(prior_vals))
        theta[2 + T:] = p_def

        rows = []
        for m in matches:
            if m["home"] not in idx or m["away"] not in idx:
                continue
            w = 0.5 ** ((max_r - m["round"]) / half_life)
            yh = xg_weight * m["hxg"] + (1.0 - xg_weight) * (m["hg"] if m["hg"] is not None else m["hxg"])
            ya = xg_weight * m["axg"] + (1.0 - xg_weight) * (m["ag"] if m["ag"] is not None else m["axg"])
            rows.append((idx[m["home"]], idx[m["away"]], w, yh, ya))

        for _ in range(40):
            grad = np.zeros_like(theta)
            H = np.zeros((len(theta), len(theta)), dtype=float)
            mu, ha = theta[0], theta[1]
            att, dfn = theta[2:2 + T], theta[2 + T:]
            for hi, ai, w, yh, ya in rows:
                lh = math.exp(float(np.clip(mu + ha + att[hi] + dfn[ai], -3.0, 3.0)))
                la = math.exp(float(np.clip(mu + att[ai] + dfn[hi], -3.0, 3.0)))
                dh = w * (lh - yh)
                wh_w = w * lh
                for r in (0, 1, 2 + hi, 2 + T + ai):
                    grad[r] += dh
                    for c in (0, 1, 2 + hi, 2 + T + ai):
                        H[r, c] += wh_w
                da = w * (la - ya)
                wa_w = w * la
                for r in (0, 2 + ai, 2 + T + hi):
                    grad[r] += da
                    for c in (0, 2 + ai, 2 + T + hi):
                        H[r, c] += wa_w
            for j in range(T):
                grad[2 + j] += l2 * att[j]
                H[2 + j, 2 + j] += l2
                grad[2 + T + j] += l2 * (dfn[j] - p_def[j])
                H[2 + T + j, 2 + T + j] += l2
            H[0, 0] += 1e-4
            H[1, 1] += 1e-2
            step = np.linalg.solve(H, grad)
            theta -= step
            theta[2:2 + T] -= np.mean(theta[2:2 + T])
            theta[2 + T:] -= np.mean(theta[2 + T:])
            if np.max(np.abs(step)) < 1e-5:
                break

        return {
            "ready": True,
            "mu": round(float(theta[0]), 4),
            "home_adv": round(float(theta[1]), 4),
            "att": {tid: round(float(theta[2 + idx[tid]]), 4) for tid in team_ids},
            "def": {tid: round(float(theta[2 + T + idx[tid]]), 4) for tid in team_ids},
        }

    def get_team_ratings(self, force_recompute: bool = False) -> Dict[str, Any]:
        """
        Calculate relative attacking and defensive ratings for all 20 Premier League teams.
        Returns team stats, defense ratios vs league average, and attack ratios vs league average.
        Incorporates club-tier defensive baseline priors to regularize early-season volatility.
        """
        if self._team_ratings_data is not None and not force_recompute:
            return self._team_ratings_data
        data = self.get_bootstrap()
        teams = self.get_teams_map()

        # Historical / Club Tier defensive baseline priors (xGC/90) based on long-term squad caliber
        defensive_priors = {
            # Elite Defense (~1.05 - 1.15)
            "Arsenal": 1.05,
            "Man City": 1.10,
            "Liverpool": 1.15,
            # Upper Tier Defense (~1.25 - 1.35)
            "Spurs": 1.30,
            "Chelsea": 1.30,
            "Newcastle": 1.30,
            "Aston Villa": 1.35,
            "Man Utd": 1.35,
            # Mid Tier Defense (~1.40 - 1.50)
            "Brighton": 1.45,
            "Brentford": 1.45,
            "Bournemouth": 1.45,
            "Fulham": 1.45,
            "Crystal Palace": 1.45,
            "Nott'm Forest": 1.40,
            "West Ham": 1.45,
            "Everton": 1.45,
            "Leeds": 1.50,
            # Promoted / Lower Tier Defense (~1.65 - 1.80)
            "Ipswich Town": 1.75,
            "Ipswich": 1.75,
            "Coventry City": 1.75,
            "Coventry": 1.75,
            "Hull City": 1.75,
            "Hull": 1.75,
            "Sunderland": 1.75,
            "Leicester": 1.70,
            "Southampton": 1.75,
        }
        
        team_ids = sorted(teams.keys())
        poisson_model = self._fit_poisson_team_model(
            data=data,
            teams=teams,
            team_ids=team_ids,
            defensive_priors=defensive_priors,
        )

        team_ratings = {}
        for t_id, t_name in teams.items():
            gkps = [p for p in data["elements"] if p["team"] == t_id and p["element_type"] == 1 and p["minutes"] > 0]
            if gkps:
                main_gk = max(gkps, key=lambda x: x["minutes"])
                raw_xgc90 = float(main_gk["expected_goals_conceded_per_90"])
                gk_mins = main_gk["minutes"]
                actual_cs = int(main_gk.get("clean_sheets") or 0)
            else:
                raw_xgc90 = 1.45
                gk_mins = 0
                actual_cs = 0

            matches_played = max(1.0, gk_mins / 90.0)
            empirical_cs_rate = actual_cs / matches_played

            if poisson_model["ready"]:
                mu = poisson_model["mu"]
                ha = poisson_model["home_adv"]
                att_log = poisson_model["att"].get(t_id, 0.0)
                def_log = poisson_model["def"].get(t_id, 0.0)
                xgc90 = math.exp(mu + 0.5 * ha + def_log)
                xg90 = math.exp(mu + 0.5 * ha + att_log)
            else:
                prior_xgc = defensive_priors.get(t_name, 1.45)
                if t_name not in defensive_priors:
                    for k, v in defensive_priors.items():
                        if k.lower() in t_name.lower():
                            prior_xgc = v
                            break
                def_weight = min(1.0, max(0.0, gk_mins / 1080.0))
                xgc90 = (raw_xgc90 * def_weight) + (prior_xgc * (1.0 - def_weight))
                team_elements = [p for p in data["elements"] if p["team"] == t_id]
                total_xg = sum(float(p.get("expected_goals") or 0) for p in team_elements)
                total_mins = sum(p["minutes"] for p in team_elements)
                xg90 = (total_xg / max(1.0, total_mins / 11.0)) * 90 if total_mins > 0 else 1.35

            team_ratings[t_id] = {
                "name": t_name,
                "xGC90": round(xgc90, 2),
                "raw_xGC90": round(raw_xgc90, 2),
                "xG90": round(xg90, 2),
                "gc_factor": 1.0,
                "empirical_cs_rate": round(empirical_cs_rate, 2),
                "gk_mins": gk_mins,
            }

        avg_xgc = sum(r["xGC90"] for r in team_ratings.values()) / max(1, len(team_ratings))
        avg_xg = sum(r["xG90"] for r in team_ratings.values()) / max(1, len(team_ratings))

        for t_id, r in team_ratings.items():
            # Leaky defense has ratio > 1.0; tough defense has ratio < 1.0
            r["def_ratio"] = round(r["xGC90"] / avg_xgc, 2)
            r["att_ratio"] = round(r["xG90"] / avg_xg, 2)

        ratings_result = {
            "teams": team_ratings,
            "avg_xgc": round(avg_xgc, 2),
            "avg_xg": round(avg_xg, 2),
            "poisson_model": poisson_model,
        }

        try:
            cache_path = os.path.join(self.cache_dir, "team_ratings.json")
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump(ratings_result, f, indent=2)
            if os.path.normpath(self.cache_dir) == ".fpl_cache":
                fe_path = os.path.join("frontend", ".fpl_cache", "team_ratings.json")
                if os.path.exists(os.path.dirname(fe_path)):
                    with open(fe_path, "w", encoding="utf-8") as f:
                        json.dump(ratings_result, f, indent=2)
        except Exception:
            pass

        self._team_ratings_data = ratings_result
        return ratings_result

    def get_upcoming_fixtures(self, team_id: int, count: int = 1) -> List[Dict[str, Any]]:
        """Finds the next 'count' scheduled upcoming fixtures for a team."""
        fixtures = self.get_fixtures()
        teams = self.get_teams_map()
        team_fixtures = []

        for f in fixtures:
            if f["team_h"] == team_id:
                opp_id = f["team_a"]
                opp_name = teams.get(opp_id, "Opponent")
                team_fixtures.append({
                    "event": f.get("event"),
                    "opponent_id": opp_id,
                    "opponent_name": opp_name,
                    "is_home": True,
                    "fdr": f.get("team_h_difficulty", 3),
                    "display": f"{opp_name} (H)"
                })
            elif f["team_a"] == team_id:
                opp_id = f["team_h"]
                opp_name = teams.get(opp_id, "Opponent")
                team_fixtures.append({
                    "event": f.get("event"),
                    "opponent_id": opp_id,
                    "opponent_name": opp_name,
                    "is_home": False,
                    "fdr": f.get("team_a_difficulty", 3),
                    "display": f"{opp_name} (A)"
                })
            if len(team_fixtures) >= count:
                break

        if not team_fixtures:
            team_fixtures.append({
                "event": None,
                "opponent_id": 0,
                "opponent_name": "Average Opponent",
                "is_home": True,
                "fdr": 3,
                "display": "Average Opponent (H)"
            })
        return team_fixtures

    def get_next_fixture_details(self, team_id: int) -> Dict[str, Any]:
        """Finds next opponent, venue, and FDR rating for a given team."""
        return self.get_upcoming_fixtures(team_id, count=1)[0]


    def find_team_by_name(self, name_query: str) -> Optional[int]:
        """Look up team ID by partial or full name."""
        teams = self.get_teams_map()
        q = name_query.strip().lower()
        for t_id, t_name in teams.items():
            if q in t_name.lower():
                return t_id
        return None

    def build_player_profile(
        self,
        player_data: Dict[str, Any],
        opponent_team_name: Optional[str] = None,
        is_home_override: Optional[bool] = None,
        use_eye_test: bool = False
    ) -> PlayerProfile:
        """
        Converts live FPL API element into an opponent-scaled PlayerProfile ready for Monte Carlo.
        Scales attacking stats (npxG, xA) and clean sheet odds based on opponent defense and venue!
        """
        raw = player_data["raw"]
        team_id = raw["team"]
        position = self.get_positions_map().get(raw["element_type"], "MID")
        team_name = self.get_teams_map().get(team_id, "Team")
        
        # 1. Determine Opponent & Venue
        ratings_data = self.get_team_ratings()
        team_ratings = ratings_data["teams"]
        
        if opponent_team_name:
            opp_id = self.find_team_by_name(opponent_team_name) or 1
            teams_map = self.get_teams_map()
            opp_name = teams_map.get(opp_id, opponent_team_name)
            is_home = True if is_home_override is None else is_home_override
            venue_str = "H" if is_home else "A"
            fixture_display = f"{opp_name} ({venue_str})"
        else:
            fix = self.get_next_fixture_details(team_id)
            opp_id = fix["opponent_id"]
            opp_name = fix["opponent_name"]
            is_home = fix["is_home"] if is_home_override is None else is_home_override
            fixture_display = fix["display"]

        # 2. Opponent & Venue Adjustment Multipliers (from opponent-adjusted Poisson team model)
        opp_rating = team_ratings.get(opp_id, {"def_ratio": 1.0, "att_ratio": 1.0, "xGC90": 1.45, "xG90": 1.35})
        my_team_rating = team_ratings.get(team_id, {"def_ratio": 1.0, "att_ratio": 1.0, "xGC90": 1.45, "xG90": 1.35})
        p_mod = ratings_data.get("poisson_model", {})

        if p_mod.get("ready") and opp_id in p_mod.get("def", {}) and team_id in p_mod.get("def", {}):
            ha = p_mod["home_adv"]
            opp_def_ratio = max(0.55, min(1.55, math.exp(p_mod["def"][opp_id])))
            opp_att_ratio = max(0.55, min(1.55, math.exp(p_mod["att"].get(opp_id, 0.0))))
            venue_att_mult = math.exp(0.5 * ha) if is_home else math.exp(-0.5 * ha)
            # Player's own base npxG90/xA90 already embeds their club's attack, so scale only by opponent defense & venue
            attack_multiplier = opp_def_ratio * venue_att_mult
        else:
            opp_def_ratio = max(0.55, min(1.55, opp_rating.get("def_ratio", 1.0)))
            opp_att_ratio = max(0.55, min(1.55, opp_rating.get("att_ratio", 1.0)))
            venue_att_mult = 1.08 if is_home else 0.92
            attack_multiplier = opp_def_ratio * venue_att_mult

        # 3. Data-driven Minutes & Rotation Model (expanding-window logistic start/sub + dynamic team churn)
        total_minutes = raw["minutes"]
        starts_cnt = raw.get("starts", 0)
        status = raw.get("status", "a")
        chance_playing = raw.get("chance_of_playing_next_round")

        pos_start_mins = {"GKP": 90.0, "DEF": 85.0, "MID": 79.0, "FWD": 78.0}.get(position, 80.0)
        pos_mins_std = {"GKP": 2.0, "DEF": 9.0, "MID": 11.0, "FWD": 11.0}.get(position, 10.0)
        mins_per_start = (total_minutes / starts_cnt) if starts_cnt > 0 else pos_start_mins

        recent_rounds = sorted(self.get_recent_histories().get(str(raw.get("id")), []), key=lambda x: x.get("round", 0))
        min_models = self._get_minutes_models()
        team_churn = min_models["team_churn"].get(team_id, 0.16)

        if status in ["u", "i", "s"] or chance_playing == 0:
            start_prob = 0.0
            sub_on_prob = 0.0
            expected_start_mins = 0.0
            sub_mins_avg = 0.0
            start_mins_std = pos_mins_std
        else:
            if min_models["ready"] and recent_rounds:
                feat = self._extract_minutes_features(recent_rounds, position, team_churn)
                start_prob = float(1.0 / (1.0 + np.exp(-np.clip(feat @ min_models["w_start"], -20.0, 20.0))))
                sub_cond = float(1.0 / (1.0 + np.exp(-np.clip(feat @ min_models["w_sub"], -20.0, 20.0))))
                if not any(x.get("minutes", 0) > 0 for x in recent_rounds[-5:]) and total_minutes == 0:
                    sub_cond = min(sub_cond, 0.05)
                sub_on_prob = (1.0 - start_prob) * sub_cond
            else:
                # GW1 / missing history fallback
                if total_minutes >= 270:
                    start_prob, sub_cond = 0.90, 0.30
                elif total_minutes >= 180:
                    start_prob, sub_cond = 0.80, 0.35
                elif total_minutes >= 60:
                    start_prob, sub_cond = 0.50, 0.40
                elif total_minutes >= 15:
                    start_prob, sub_cond = 0.20, 0.45
                elif total_minutes > 0:
                    start_prob, sub_cond = 0.05, 0.25
                else:
                    start_prob, sub_cond = 0.02, 0.05
                sub_on_prob = (1.0 - start_prob) * sub_cond

            # Blend player's empirical minutes-per-start with positional baseline
            start_mins_weight = min(1.0, starts_cnt / 6.0)
            expected_start_mins = round(mins_per_start * start_mins_weight + pos_start_mins * (1.0 - start_mins_weight), 1)
            start_mins_std = pos_mins_std
            if position != "GKP" and team_churn >= 0.20 and expected_start_mins < 84.0:
                start_mins_std = max(start_mins_std, 13.0)

            recent_sub_mins = [r.get("minutes", 0) for r in recent_rounds[-6:] if r.get("starts", 0) == 0 and r.get("minutes", 0) > 0]
            if recent_sub_mins:
                sub_mins_avg = round(0.5 * (sum(recent_sub_mins) / len(recent_sub_mins)) + 0.5 * 18.5, 1)
            else:
                sub_mins_avg = 18.5

            # Doubt flags: returning regulars (total_minutes>=270) shouldn't be double-penalized for missing last week
            if chance_playing is not None and chance_playing < 100:
                base_for_flag = max(start_prob, 0.85 if total_minutes >= 270 else 0.0)
                if chance_playing <= 25:
                    start_factor, sub_factor = 0.10, 0.20
                elif chance_playing <= 50:
                    start_factor, sub_factor = 0.25, 0.30
                else:  # 75%
                    start_factor, sub_factor = 0.44, 0.22
                start_prob = base_for_flag * start_factor
                sub_on_prob = min(0.40, (1.0 - start_prob) * sub_factor)
                expected_start_mins = min(expected_start_mins, 78.0)

            start_prob = round(max(0.0, min(0.98, start_prob)), 3)
            sub_on_prob = round(max(0.0, min(0.95 - start_prob, sub_on_prob)), 3)

        # 4. Attacking Rates (Bayesian regression for low sample sizes + Prior blending + Opponent Defense & Venue scaling)
        raw_xg90 = float(raw.get("expected_goals_per_90") or 0.0)
        raw_xa90 = float(raw.get("expected_assists_per_90") or 0.0)

        # Baseline positional priors calibrated to league per-90 rates
        pos_default_xg = {"FWD": 0.30, "MID": 0.14, "DEF": 0.04, "GKP": 0.00}.get(position, 0.14)
        pos_default_xa = {"FWD": 0.06, "MID": 0.11, "DEF": 0.05, "GKP": 0.00}.get(position, 0.10)

        # Price-informed prior adjustment for new/unproven signings
        cost_m = float(raw.get("now_cost") or 50) / 10.0
        if position == "FWD" and cost_m > 8.0:
            pos_default_xg = min(0.55, pos_default_xg + (cost_m - 8.0) * 0.03)
        elif position == "MID" and cost_m > 7.0:
            pos_default_xg = min(0.28, pos_default_xg + (cost_m - 7.0) * 0.02)
            pos_default_xa = min(0.22, pos_default_xa + (cost_m - 7.0) * 0.015)

        # Point 3: Blend previous season history (prior-informed regression)
        p_id = raw.get("id")
        past_histories = self.get_past_histories()
        past_seasons = past_histories.get(str(p_id), []) if past_histories else []

        recent_seasons = past_seasons[-2:] if past_seasons else []
        past_mins = sum(s.get("minutes", 0) for s in recent_seasons)
        past_xg = sum(float(s.get("expected_goals") or 0.0) for s in recent_seasons)
        past_xa = sum(float(s.get("expected_assists") or 0.0) for s in recent_seasons)

        if past_mins >= 450:
            hist_xg90 = past_xg / (past_mins / 90.0)
            hist_xa90 = past_xa / (past_mins / 90.0)
            # Weight past history based on minutes up to 1,800 mins (20 full matches)
            hist_weight = min(1.0, max(0.0, past_mins / 1800.0))
            prior_xg90 = (hist_xg90 * hist_weight) + (pos_default_xg * (1.0 - hist_weight))
            prior_xa90 = (hist_xa90 * hist_weight) + (pos_default_xa * (1.0 - hist_weight))
        else:
            prior_xg90 = pos_default_xg
            prior_xa90 = pos_default_xa

        # Aerial Set-Piece Threat Prior Calibration for established Defenders (tightened to avoid inflating low-min outliers)
        if position == "DEF" and total_minutes >= 270:
            threat_rank = int(raw.get("threat_rank_type") or 999)
            if raw_xg90 >= 0.09 or threat_rank <= 20:
                def_aerial_prior = min(0.10, max(0.06, raw_xg90 * 0.65))
                prior_xg90 = max(prior_xg90, def_aerial_prior)

        # Point 1: Extended Bayesian shrinkage sample window (1,080 minutes / ~12 matches)
        att_sample_mins = 1080.0
        att_weight = min(1.0, max(0.0, total_minutes / att_sample_mins))
        
        regressed_xg90 = (raw_xg90 * att_weight) + (prior_xg90 * (1.0 - att_weight))
        regressed_xa90 = (raw_xa90 * att_weight) + (prior_xa90 * (1.0 - att_weight))

        # Position-specific FPL Fantasy Assist scaling (rebounds/penalties won/layoffs differ sharply by role)
        fpl_assist_mult = {"GKP": 1.00, "DEF": 1.05, "MID": 1.25, "FWD": 2.25}.get(position, 1.25)
        regressed_xa90 = regressed_xa90 * fpl_assist_mult

        pen_order = raw.get("penalties_order")
        is_pen_taker = (pen_order == 1)

        # Separate non-penalty xG from raw xG
        if is_pen_taker and regressed_xg90 > 0.15:
            base_npxg90 = max(0.05, regressed_xg90 - 0.10)
        else:
            base_npxg90 = regressed_xg90

        if position == "DEF":
            # Headers and long-range defender efforts convert slightly below raw Opta xG
            base_npxg90 *= 0.85

        # Position plausibility ceilings on base rates
        base_npxg_caps = {"FWD": 1.15, "MID": 0.65, "DEF": 0.16, "GKP": 0.02}
        base_xa_caps = {"FWD": 0.50, "MID": 0.65, "DEF": 0.22, "GKP": 0.05}
        base_npxg90 = min(base_npxg90, base_npxg_caps.get(position, 0.65))
        regressed_xa90 = min(regressed_xa90, base_xa_caps.get(position, 0.65))

        # Apply opponent defense and venue scaling!
        scaled_npxg90 = round(max(0.01, base_npxg90 * attack_multiplier), 2)
        scaled_xa90 = round(max(0.01, regressed_xa90 * attack_multiplier), 2)

        # Match-level plausibility ceilings (absolute outer bounds)
        match_npxg_caps = {"FWD": 1.30, "MID": 0.75, "DEF": 0.22, "GKP": 0.02}
        match_xa_caps = {"FWD": 0.60, "MID": 0.75, "DEF": 0.30, "GKP": 0.05}
        scaled_npxg90 = min(scaled_npxg90, match_npxg_caps.get(position, 0.75))
        scaled_xa90 = min(scaled_xa90, match_xa_caps.get(position, 0.75))

        # 5. Defensive Clean Sheet & Goals Conceded (Poisson expected goals conceded + Negative Binomial dispersion k=7)
        if p_mod.get("ready") and team_id in p_mod.get("def", {}) and opp_id in p_mod.get("att", {}):
            mu = p_mod["mu"]
            ha = p_mod["home_adv"]
            match_team_xgc = round(
                max(0.35, math.exp(mu + (0.0 if is_home else ha) + p_mod["att"][opp_id] + p_mod["def"][team_id])),
                2,
            )
        else:
            venue_def_mult = 0.90 if is_home else 1.10
            base_team_xgc = my_team_rating.get("xGC90", 1.35)
            match_team_xgc = round(max(0.35, base_team_xgc * opp_att_ratio * venue_def_mult), 2)

        nb_shape = 7.0
        clean_sheet_prob = round((1.0 + match_team_xgc / nb_shape) ** (-nb_shape), 2)
        clean_sheet_prob = max(0.06, min(0.52, clean_sheet_prob))

        # 6. Current FPL Price (£m)
        price_m = round(float(raw.get("now_cost") or 0) / 10.0, 1)

        # 7. Goalkeeper Saves per 90 (Bayesian shrinkage + dampened scaling vs elite attacks + ceiling clamp)
        if position == "GKP":
            raw_saves = float(raw.get("saves_per_90") or 2.85)
            gkp_baseline_saves = 2.85
            save_sample_mins = 1080.0
            save_weight = min(1.0, max(0.0, total_minutes / save_sample_mins))
            
            # Blend multi-season history if available
            if past_mins >= 450:
                past_saves = sum(s.get("saves", 0) for s in recent_seasons)
                hist_saves90 = past_saves / (past_mins / 90.0)
                hist_save_weight = min(1.0, max(0.0, past_mins / 1800.0))
                prior_saves = (hist_saves90 * hist_save_weight) + (gkp_baseline_saves * (1.0 - hist_save_weight))
            else:
                prior_saves = gkp_baseline_saves
                
            regressed_saves = (raw_saves * save_weight) + (prior_saves * (1.0 - save_weight))
            # Moderate scaling against elite attacks (conversion into goals rather than pure save inflation)
            effective_save_mult = 1.0 + 0.30 * (opp_att_ratio - 1.0)
            # Clamp save rate to realistic outer bound (<= 3.50 saves/90)
            saves_p90 = round(min(3.50, max(1.0, regressed_saves * effective_save_mult)), 2)
        else:
            saves_p90 = 0.0

        # 8. Defensive Contribution actions per 90 (CBIT / CBIRT)
        # Regress low-minute samples (< 450 mins) towards position/historical baseline
        raw_def_contrib = float(raw.get("defensive_contribution_per_90") or 0.0)
        if position != "GKP":
            pos_def_baseline = {"DEF": 7.9, "MID": 7.6, "FWD": 4.0}.get(position, 7.6)
            prior_def = pos_def_baseline
            if past_mins >= 450:
                past_def = sum(float(s.get("defensive_contribution") or 0.0) for s in recent_seasons)
                if past_def > 0:
                    hist_def90 = past_def / (past_mins / 90.0)
                    hist_def_w = min(1.0, past_mins / 1800.0)
                    prior_def = (hist_def90 * hist_def_w) + (pos_def_baseline * (1.0 - hist_def_w))
            def_sample_mins = 450.0
            def_weight = min(1.0, max(0.0, total_minutes / def_sample_mins))
            regressed_def_contrib = (raw_def_contrib * def_weight) + (prior_def * (1.0 - def_weight))
            scaled_def_contrib = round(regressed_def_contrib * (0.85 + 0.15 * opp_att_ratio), 2)
        else:
            scaled_def_contrib = 0.0

        # 9. Apply qualitative Eye-Test modifiers if requested (using 3-GW rolling form curve)
        eye_attack_mult = 1.0
        eye_def_mult = 1.0
        eye_rating = None
        eye_verdict = None
        eye_note = None
        eye_trend = None
        eye_trend_delta = 0.0
        eye_ratings_hist = []
        eye_gws = []

        if use_eye_test and self.eye_test_manager:
            rolling_form = self.eye_test_manager.get_player_rolling_form(
                player_id=raw.get("id"),
                player_name=raw.get("web_name"),
                horizon=3
            )
            if rolling_form:
                eye_attack_mult = rolling_form.effective_attack_mult
                eye_def_mult = rolling_form.effective_defense_mult
                eye_rating = rolling_form.weighted_rating
                eye_verdict = rolling_form.latest_verdict
                eye_note = rolling_form.rolling_tactical_summary
                eye_trend = rolling_form.trend
                eye_trend_delta = rolling_form.trend_delta
                eye_ratings_hist = rolling_form.ratings
                eye_gws = rolling_form.gameweeks

                # Apply gentle bounded modifiers
                scaled_npxg90 = round(scaled_npxg90 * eye_attack_mult, 2)
                scaled_xa90 = round(scaled_xa90 * eye_attack_mult, 2)
                if position in ["DEF", "GKP"]:
                    # Lower defense multiplier means stingier defense -> better clean sheet chance
                    clean_sheet_prob = min(0.48, max(0.05, round(clean_sheet_prob / eye_def_mult, 2)))

        # 9b. Player-specific discipline rates (Bayesian shrinkage from current + past seasons)
        pos_yc_base = {"GKP": 0.04, "DEF": 0.19, "MID": 0.21, "FWD": 0.17}.get(position, 0.19)
        pos_rc_base = {"GKP": 0.002, "DEF": 0.009, "MID": 0.009, "FWD": 0.011}.get(position, 0.009)
        if past_mins >= 450:
            past_yc = sum(s.get("yellow_cards", 0) for s in recent_seasons)
            past_rc = sum(s.get("red_cards", 0) for s in recent_seasons)
            hist_card_w = min(1.0, past_mins / 1800.0)
            prior_yc = (past_yc / (past_mins / 90.0)) * hist_card_w + pos_yc_base * (1.0 - hist_card_w)
            prior_rc = (past_rc / (past_mins / 90.0)) * hist_card_w + pos_rc_base * (1.0 - hist_card_w)
        else:
            prior_yc = pos_yc_base
            prior_rc = pos_rc_base

        yc_weight = min(1.0, total_minutes / 900.0)
        raw_yc90 = (float(raw.get("yellow_cards") or 0) / (total_minutes / 90.0)) if total_minutes >= 45 else prior_yc
        yellow_card_prob = round(min(0.45, max(0.01, raw_yc90 * yc_weight + prior_yc * (1.0 - yc_weight))), 3)

        rc_weight = min(1.0, total_minutes / 1800.0)
        raw_rc90 = (float(raw.get("red_cards") or 0) / (total_minutes / 90.0)) if total_minutes >= 90 else prior_rc
        red_card_prob = round(min(0.04, max(0.001, raw_rc90 * rc_weight + prior_rc * (1.0 - rc_weight))), 4)

        return PlayerProfile(
            name=f"{raw['first_name']} {raw['second_name']}",
            position=position,
            team=team_name,
            opponent=fixture_display,
            price=price_m,
            start_prob=start_prob,
            expected_start_mins=expected_start_mins,
            start_mins_std=start_mins_std,
            sub_on_prob=sub_on_prob,
            sub_mins_avg=sub_mins_avg,
            npxG90=scaled_npxg90,
            xA90=scaled_xa90,
            is_pen_taker=is_pen_taker,
            pen_team_rate=round(0.14 * attack_multiplier, 2) if is_pen_taker else 0.0,
            pen_conv_rate=0.82,
            team_clean_sheet_prob=clean_sheet_prob,
            team_xGC=match_team_xgc,
            saves_per_90=saves_p90,
            defensive_contrib_per_90=scaled_def_contrib,
            yellow_card_prob=yellow_card_prob,
            red_card_prob=red_card_prob,
            eye_test_attack_mult=eye_attack_mult,
            eye_test_defense_mult=eye_def_mult,
            eye_test_rating=eye_rating,
            eye_test_verdict=eye_verdict,
            eye_test_note=eye_note,
            eye_test_trend=eye_trend,
            eye_test_trend_delta=eye_trend_delta,
            eye_test_ratings_history=eye_ratings_hist,
            eye_test_gameweeks=eye_gws
        )

    def build_multi_fixture_profiles(
        self,
        player_data: Dict[str, Any],
        count: int = 1,
        use_eye_test: bool = False
    ) -> List[PlayerProfile]:
        """Builds a list of PlayerProfile objects for the next 'count' fixtures."""
        team_id = player_data["raw"]["team"]
        upcoming = self.get_upcoming_fixtures(team_id, count=count)
        profiles = []
        for fix in upcoming:
            prof = self.build_player_profile(
                player_data=player_data,
                opponent_team_name=fix["opponent_name"],
                is_home_override=fix["is_home"],
                use_eye_test=use_eye_test
            )
            gw_str = f"GW{fix['event']}: " if fix.get("event") else ""
            prof.opponent = f"{gw_str}{fix['display']} (FDR {fix['fdr']})"
            profiles.append(prof)
        return profiles


if __name__ == "__main__":
    import sys
    query = sys.argv[1] if len(sys.argv) > 1 else "Haaland"
    client = FPLApiClient()
    print(f"Searching for '{query}' in official FPL API...")
    results = client.search_players(query)
    
    if not results:
        print(f"No players found matching '{query}'.")
    else:
        for r in results:
            print(f"• {r['full_name']} ({r['web_name']}) | {r['position']} | {r['team']} | Mins: {r['minutes']} | xG90: {r['xG90']:.2f} | xA90: {r['xA90']:.2f} | Pen Taker: {'Yes' if r['penalties_order'] == 1 else 'No'}")
        
        # Build profile for the top match
        top_profile = client.build_player_profile(results[0])
        print(f"\nGenerated Simulation Profile for Top Result ({top_profile.name}):")
        print(f"  Position       : {top_profile.position}")
        print(f"  Team vs Opp    : {top_profile.team} vs {top_profile.opponent}")
        print(f"  Starting Prob  : {top_profile.start_prob * 100:.0f}%")
        print(f"  npxG90         : {top_profile.npxG90}")
        print(f"  xA90           : {top_profile.xA90}")
        print(f"  Penalty Taker  : {top_profile.is_pen_taker}")
        if top_profile.position != "FWD":
            print(f"  Clean Sheet %  : {top_profile.team_clean_sheet_prob * 100:.0f}%")
