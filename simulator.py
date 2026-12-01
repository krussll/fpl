"""
Monte Carlo Simulation Engine for Fantasy Premier League (FPL).
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
import numpy as np
import matplotlib.pyplot as plt

from player import PlayerProfile, ScoringRules


@dataclass
class MatchResult:
    """Detailed outcome of a single simulated match."""
    minutes: int
    goals: int
    assists: int
    penalties_missed: int
    clean_sheet: bool
    goals_conceded: int
    yellow_card: bool
    red_card: bool
    bonus_points: int = 0
    saves: int = 0
    penalty_saves: int = 0
    defensive_actions: int = 0
    defensive_contribution_pts: int = 0
    total_points: int = 0


@dataclass
class SimulationSummary:
    """Aggregated statistics across thousands of simulated matches."""
    player_name: str
    position: str
    n_simulations: int
    points_array: np.ndarray
    player_price: float = 0.0
    points_per_million: float = 0.0
    
    mean_points: float = 0.0
    median_points: float = 0.0
    mode_points: int = 0
    std_dev: float = 0.0
    min_points: int = 0
    max_points: int = 0
    
    # Percentiles
    p10: float = 0.0  # Floor
    p25: float = 0.0
    p50: float = 0.0
    p75: float = 0.0
    p90: float = 0.0  # Ceiling
    p95: float = 0.0
    
    # Probabilities
    zero_points_rate: float = 0.0   # DNP or 0 mins
    blank_rate: float = 0.0         # <= 2 points
    return_rate: float = 0.0        # >= 5 points (at least one attacking return or DEF CS+extra)
    haul_rate: float = 0.0          # >= 10 points (double digit haul)
    mega_haul_rate: float = 0.0     # >= 15 points
    defcon_rate: float = 0.0        # % matches hitting DefCon +2 pts
    
    # Exact point distribution {score: probability}
    distribution: Dict[int, float] = field(default_factory=dict)
    eye_test_verdict: Optional[str] = None
    eye_test_rating: Optional[float] = None
    eye_test_note: Optional[str] = None

    def print_ascii_report(self) -> None:
        """Print a formatted console report with an ASCII histogram."""
        price_tag = f" | £{self.player_price:.1f}m" if self.player_price > 0 else ""
        eye_tag = f" [Eye-Test: {self.eye_test_verdict}]" if self.eye_test_verdict else ""
        header = f"=== Monte Carlo FPL Simulation Report: {self.player_name} ({self.position}{price_tag}){eye_tag} ==="
        print("=" * len(header))
        print(header)
        print("=" * len(header))
        if self.eye_test_verdict:
            rating_str = f" ({self.eye_test_rating}/10)" if self.eye_test_rating else ""
            print(f"Eye-Test Scouting     : {self.eye_test_verdict}{rating_str}")
            if self.eye_test_note:
                print(f"  ↳ Tactical Context  : {self.eye_test_note}")
            print("-" * len(header))
        print(f"Simulations Run       : {self.n_simulations:,}")
        print(f"Expected Points (Mean): {self.mean_points:.2f} pts")
        if self.player_price > 0:
            print(f"Price & Value         : £{self.player_price:.1f}m  ({self.points_per_million:.2f} xP / £m)")
        print(f"Median Points         : {self.median_points:.1f} pts")
        print(f"Most Likely Score     : {self.mode_points} pts")
        print(f"Volatility (Std Dev)  : ±{self.std_dev:.2f} pts")
        print(f"Range                 : {self.min_points} to {self.max_points} pts")
        print("-" * len(header))
        print("Percentile Projections:")
        print(f"  10th Percentile (Floor)   : {self.p10:.1f} pts")

        print(f"  50th Percentile (Median)  : {self.p50:.1f} pts")
        print(f"  90th Percentile (Ceiling) : {self.p90:.1f} pts")
        print(f"  95th Percentile (Max Run) : {self.p95:.1f} pts")
        print("-" * len(header))
        print("Key FPL Decision Probabilities:")
        print(f"  Blank Rate (<= 2 pts)     : {self.blank_rate * 100:.1f}%")
        print(f"  Return Rate (>= 5 pts)    : {self.return_rate * 100:.1f}%")
        if self.defcon_rate > 0.0:
            print(f"  DefCon Rate (+2 pts)      : {self.defcon_rate * 100:.1f}%  (Defensive contribution)")
        print(f"  Haul Rate (>= 10 pts)     : {self.haul_rate * 100:.1f}%  (Captaincy indicator)")
        print(f"  Mega-Haul (>= 15 pts)     : {self.mega_haul_rate * 100:.1f}%")
        print("-" * len(header))
        print("Point Distribution (ASCII Histogram):")
        
        # Display points up to max observed or 20
        max_score_to_show = min(22, max(self.distribution.keys(), default=10))
        min_score_to_show = min(0, min(self.distribution.keys(), default=0))
        
        for score in range(min_score_to_show, max_score_to_show + 1):
            prob = self.distribution.get(score, 0.0)
            bar_len = int(prob * 100 * 1.5)  # scale bar
            bar = "█" * bar_len
            pct_str = f"{prob * 100:5.1f}%"
            print(f"  {score:2d} pts | {pct_str} | {bar}")
        print("=" * len(header) + "\n")


@dataclass
class MultiFixtureSummary:
    """Aggregated statistics across multiple upcoming fixtures."""
    player_name: str
    position: str
    n_simulations: int
    fixtures_count: int
    fixture_profiles: List[PlayerProfile]
    fixture_summaries: List[SimulationSummary]
    total_points_array: np.ndarray
    price: float = 0.0
    points_per_million: float = 0.0

    mean_total_points: float = 0.0
    median_total_points: float = 0.0
    mode_total_points: int = 0
    std_dev: float = 0.0
    min_points: int = 0
    max_points: int = 0

    p10: float = 0.0
    p25: float = 0.0
    p50: float = 0.0
    p75: float = 0.0
    p90: float = 0.0
    p95: float = 0.0

    distribution: Dict[int, float] = field(default_factory=dict)

    def print_ascii_report(self) -> None:
        """Print a formatted console report with a multi-gameweek ASCII histogram."""
        price_tag = f" | £{self.price:.1f}m" if self.price > 0 else ""
        header = f"=== Multi-Fixture Monte Carlo Report: {self.player_name} ({self.position}{price_tag}) - {self.fixtures_count} Matches ==="
        print("\n" + "=" * len(header))
        print(header)
        print("=" * len(header))
        print(f"Simulations Run          : {self.n_simulations:,}")
        print(f"Total Expected Points    : {self.mean_total_points:.2f} pts  (Avg {self.mean_total_points / max(1, self.fixtures_count):.2f} pts/match)")
        if self.price > 0:
            print(f"Price & Value            : £{self.price:.1f}m  ({self.points_per_million:.2f} Total xP / £m)")
        print(f"Median Total Points      : {self.median_total_points:.1f} pts")
        print(f"Volatility (Std Dev)     : ±{self.std_dev:.2f} pts")
        print(f"Observed Range           : {self.min_points} to {self.max_points} pts")
        print("-" * len(header))

        print("Multi-Gameweek Percentile Projections:")
        print(f"  10th Percentile (Floor)      : {self.p10:.1f} pts")
        print(f"  25th Percentile              : {self.p25:.1f} pts")
        print(f"  50th Percentile (Median)     : {self.p50:.1f} pts")
        print(f"  75th Percentile              : {self.p75:.1f} pts")
        print(f"  90th Percentile (Ceiling)    : {self.p90:.1f} pts")
        print(f"  95th Percentile (Max Run)    : {self.p95:.1f} pts")
        print("-" * len(header))
        print("Fixture-by-Fixture Projections:")
        print(f"  {'Fix':<4} | {'Match / Opponent':<28} | {'xP (Mean)':<10} | {'Floor (P10)':<11} | {'Ceiling (P90)':<13} | {'Haul (≥10)'}")
        print("  " + "-" * 82)
        for idx, (prof, f_sum) in enumerate(zip(self.fixture_profiles, self.fixture_summaries), 1):
            print(f"  #{idx:<3} | {prof.opponent:<28} | {f_sum.mean_points:6.2f} pts | {f_sum.p10:7.1f} pts  | {f_sum.p90:9.1f} pts   | {f_sum.haul_rate*100:6.1f}%")
        print("-" * len(header))
        print("Total Points Distribution (ASCII Histogram):")
        
        # Display bins for multi-gameweek totals
        min_s = int(self.p10) - 2
        max_s = int(self.p90) + 4
        step = max(1, (max_s - min_s) // 25)
        
        for score in range(min_s, max_s + 1, step):
            if step == 1:
                prob = self.distribution.get(score, 0.0)
                label = f"{score:3d} pts"
            else:
                prob = sum(self.distribution.get(s, 0.0) for s in range(score, score + step))
                label = f"{score:2d}-{score+step-1:2d} pts"
            bar_len = int(prob * 100 * 2.2)
            bar = "█" * bar_len
            pct_str = f"{prob * 100:5.1f}%"
            print(f"  {label} | {pct_str} | {bar}")
        print("=" * len(header) + "\n")


class FPLMonteCarloSimulator:

    """
    Simulates thousands of potential gameweek outcomes for a player.
    """
    
    _BONUS_TABLE = {
        "pen_save": (0.85, 0.10, 0.05, 0.00),
        "2+_goals": (0.80, 0.17, 0.03, 0.00),
        "cs_goal_def": (0.55, 0.18, 0.18, 0.09),
        "cs_assist_def": (0.26, 0.42, 0.21, 0.11),
        "nocs_goal_def": (0.10, 0.17, 0.13, 0.60),
        "g_and_a": (0.50, 0.33, 0.08, 0.09),
        "1_goal_fwd": (0.34, 0.24, 0.09, 0.33),
        "1_goal_mid": (0.24, 0.18, 0.23, 0.35),
        "assist_mid": (0.04, 0.12, 0.14, 0.70),
        "assist_def": (0.00, 0.03, 0.06, 0.91),
        "assist_fwd": (0.00, 0.03, 0.02, 0.95),
        "cs_gkp_3+_saves": (0.24, 0.24, 0.15, 0.37),
        "cs_gkp_low_saves": (0.07, 0.10, 0.07, 0.76),
        "cs_def": (0.03, 0.08, 0.14, 0.75),
        "defcon_only": (0.00, 0.00, 0.01, 0.99),
    }

    @classmethod
    def _get_bonus_probs(
        cls,
        position: str,
        total_goals: int,
        assists: int,
        clean_sheet: bool,
        goals_conceded: int,
        saves: int,
        penalty_saves: int,
        defcon_pts: int,
    ) -> Optional[tuple]:
        """Select empirical [p3, p2, p1, p0] bonus distribution for match outcome."""
        if position in ("DEF", "GKP") and goals_conceded >= 2 and total_goals == 0 and assists == 0:
            return None
        if penalty_saves >= 1:
            return cls._BONUS_TABLE["pen_save"]
        if total_goals >= 2:
            return cls._BONUS_TABLE["2+_goals"]
        if position == "DEF" and clean_sheet and total_goals >= 1:
            return cls._BONUS_TABLE["cs_goal_def"]
        if position == "DEF" and clean_sheet and assists >= 1:
            return cls._BONUS_TABLE["cs_assist_def"]
        if position == "DEF" and not clean_sheet and total_goals >= 1:
            return cls._BONUS_TABLE["nocs_goal_def"]
        if total_goals == 1 and assists >= 1:
            return cls._BONUS_TABLE["g_and_a"]
        if total_goals == 1:
            return cls._BONUS_TABLE["1_goal_fwd" if position == "FWD" else "1_goal_mid"]
        if assists >= 1:
            if position == "DEF":
                return cls._BONUS_TABLE["assist_def"]
            if position == "FWD":
                return cls._BONUS_TABLE["assist_fwd"]
            return cls._BONUS_TABLE["assist_mid"]
        if clean_sheet and position == "GKP":
            return cls._BONUS_TABLE["cs_gkp_3+_saves" if saves >= 3 else "cs_gkp_low_saves"]
        if clean_sheet and position == "DEF":
            return cls._BONUS_TABLE["cs_def"]
        if defcon_pts >= 2 and position in ("DEF", "MID"):
            return cls._BONUS_TABLE["defcon_only"]
        return None

    @staticmethod
    def _sample_bonus(probs: Optional[tuple]) -> int:
        if probs is None:
            return 0
        p3, p2, p1, _ = probs
        u = np.random.rand()
        if u < p3:
            return 3
        if u < p3 + p2:
            return 2
        if u < p3 + p2 + p1:
            return 1
        return 0

    def __init__(self, random_seed: Optional[int] = None):
        self._seed = random_seed
        if random_seed is not None:
            np.random.seed(random_seed)

    def simulate_single_match(self, player: PlayerProfile) -> MatchResult:
        """
        Simulate a single 90-minute match instance for a player.
        """
        # 1. Simulate playing time (minutes)
        rand_role = np.random.rand()
        if rand_role < player.start_prob:
            # Tactical half-time substitution check:
            # Non-nailed players on rotation-heavy squads (start_mins_std >= 12.0)
            # face a realistic ~12% probability of being hooked at half-time (45 mins)
            if player.start_mins_std >= 12.0 and np.random.rand() < 0.12:
                mins = 45
            else:
                # Player starts: normal distribution clipped between 45 and 90
                mins = int(np.clip(
                    np.random.normal(player.expected_start_mins, player.start_mins_std),
                    45, 90
                ))
        else:
            # Did not start: check if brought on as a substitute
            # Conditional probability of sub given not starting
            sub_cond_prob = player.sub_on_prob / max(1.0 - player.start_prob, 0.001)
            if np.random.rand() < sub_cond_prob:
                mins = int(np.clip(np.random.normal(player.sub_mins_avg, 6), 5, 45))
            else:
                mins = 0

        if mins == 0:
            return MatchResult(
                minutes=0, goals=0, assists=0, penalties_missed=0,
                clean_sheet=False, goals_conceded=0, yellow_card=False,
                red_card=False, bonus_points=0, saves=0, penalty_saves=0, total_points=0
            )


        # 2. Appearance points
        points = ScoringRules.appearance_60_plus if mins >= 60 else ScoringRules.appearance_1_to_59

        # 3. Attacking events (Goals & Assists)
        # Scale rates by playing time fraction
        effective_npxG = player.effective_npxG_for_minutes(mins)
        effective_xA = player.effective_xA_for_minutes(mins)

        # Goals from open play / set pieces (Poisson)
        open_play_goals = np.random.poisson(lam=effective_npxG)
        
        # Penalty kick modeling
        pen_goals = 0
        pen_missed = 0
        if player.is_pen_taker:
            # Probability team gets a penalty while this player is on the pitch
            team_pen_awarded = np.random.rand() < (player.pen_team_rate * (mins / 90.0))
            if team_pen_awarded:
                converted = np.random.rand() < player.pen_conv_rate
                if converted:
                    pen_goals += 1
                else:
                    pen_missed += 1

        total_goals = open_play_goals + pen_goals
        assists = np.random.poisson(lam=effective_xA)

        # Add attacking points
        goal_pts_multiplier = ScoringRules.get_goal_points(player.position)
        points += (total_goals * goal_pts_multiplier)
        points += (assists * ScoringRules.assist)
        points += (pen_missed * ScoringRules.pen_miss)

        # 4. Defensive outcomes (Clean sheets and Goals Conceded)
        clean_sheet = False
        goals_conceded = 0

        # Sample full-match opponent goals consistent with team_clean_sheet_prob & team_xGC
        if np.random.rand() < player.team_clean_sheet_prob:
            full_match_gc = 0
        else:
            expected_when_conceding = max(1.35, player.team_xGC / max(0.01, 1.0 - player.team_clean_sheet_prob))
            lam_extra = max(0.40, min(2.50, expected_when_conceding - 1.0))
            full_match_gc = 1 + int(np.random.poisson(lam=lam_extra))

        if full_match_gc == 0:
            goals_conceded = 0
        elif mins >= 89:
            goals_conceded = full_match_gc
        else:
            # Only count goals conceded while player was actually on the pitch
            goals_conceded = int(np.random.binomial(full_match_gc, mins / 90.0))

        if mins >= 60 and goals_conceded == 0:
            clean_sheet = True
            points += ScoringRules.get_clean_sheet_points(player.position)

        # FPL deducts -1 per 2 goals conceded while on the pitch regardless of <60 vs >=60 minutes
        if player.position in ["DEF", "GKP"] and goals_conceded >= 2:
            points += (goals_conceded // 2) * ScoringRules.conceded_2_goals

        # 5. Goalkeeper Saves & Penalty Saves
        saves = 0
        penalty_saves = 0
        if player.position == "GKP":
            # Saves: +1 point per 3 saves made
            effective_saves = player.saves_per_90 * (mins / 90.0)
            saves = np.random.poisson(lam=max(0.4, effective_saves))
            points += (saves // 3) * ScoringRules.save_3_shots

            # Penalty save chance (~12% chance of pen against team, ~18% saved -> +5 pts)
            team_pen_conceded = np.random.rand() < (0.12 * (mins / 90.0))
            if team_pen_conceded and np.random.rand() < 0.18:
                penalty_saves += 1
                points += ScoringRules.pen_save

        # 6. Defensive Contribution (DefCon) Points
        # DEF: >= 10 clearances, blocks, interceptions, tackles (CBIT) -> +2 pts
        # MID / FWD: >= 12 CBIT + recoveries (CBIRT) -> +2 pts
        # Capped at 2 pts maximum per match
        def_actions = 0
        defcon_pts = 0
        if player.position in ["DEF", "MID", "FWD"] and player.defensive_contrib_per_90 > 0:
            effective_def_rate = player.defensive_contrib_per_90 * (mins / 90.0)
            if effective_def_rate > 0.05:
                # Empirical overdispersion differs by role: DEF var/mean ≈ 1.45, MID/FWD ≈ 1.25
                dispersion_factor = 1.45 if player.position == "DEF" else 1.25
                r_disp = max(0.5, effective_def_rate / (dispersion_factor - 1.0))
                gamma_sample = np.random.gamma(shape=r_disp, scale=(effective_def_rate / r_disp))
                def_actions = int(np.random.poisson(lam=gamma_sample))
            else:
                def_actions = 0

            threshold = (
                ScoringRules.def_threshold_cbit
                if player.position == "DEF"
                else ScoringRules.mid_fwd_threshold_cbirt
            )
            if def_actions >= threshold:
                defcon_pts = ScoringRules.defensive_contribution_pts
                points += defcon_pts

        # 7. Discipline (Yellow / Red cards)
        yellow_card = np.random.rand() < (player.yellow_card_prob * (mins / 90.0))
        red_card = False
        if yellow_card:
            points += ScoringRules.yellow_card
        else:
            # Direct red card is only evaluated if no yellow (simplified)
            red_card = np.random.rand() < (player.red_card_prob * (mins / 90.0))
            if red_card:
                points += ScoringRules.red_card

        # 8. Bonus Points System (BPS) Modeling (empirically calibrated [3, 2, 1, 0] probabilities)
        bonus_probs = self._get_bonus_probs(
            position=player.position,
            total_goals=total_goals,
            assists=assists,
            clean_sheet=clean_sheet,
            goals_conceded=goals_conceded,
            saves=saves,
            penalty_saves=penalty_saves,
            defcon_pts=defcon_pts,
        )
        bonus = self._sample_bonus(bonus_probs)

        points += bonus

        return MatchResult(
            minutes=mins,
            goals=total_goals,
            assists=assists,
            penalties_missed=pen_missed,
            clean_sheet=clean_sheet,
            goals_conceded=goals_conceded,
            yellow_card=yellow_card,
            red_card=red_card,
            bonus_points=bonus,
            saves=saves,
            penalty_saves=penalty_saves,
            defensive_actions=def_actions,
            defensive_contribution_pts=defcon_pts,
            total_points=points
        )


    def run(self, player: PlayerProfile, n_simulations: int = 10000) -> SimulationSummary:
        """
        Execute n_simulations iterations and return statistical summary.
        """
        points = np.zeros(n_simulations, dtype=int)
        defcon_hits = 0
        
        for i in range(n_simulations):
            res = self.simulate_single_match(player)
            points[i] = res.total_points
            if res.defensive_contribution_pts > 0:
                defcon_hits += 1

        # Calculate statistics
        mean_val = float(np.mean(points))
        median_val = float(np.median(points))
        vals, counts = np.unique(points, return_counts=True)
        mode_val = int(vals[np.argmax(counts)])
        std_val = float(np.std(points))
        
        # Build probability distribution dict
        dist = {int(val): float(count / n_simulations) for val, count in zip(vals, counts)}
        ppm = round(mean_val / player.price, 2) if player.price > 0 else 0.0
        defcon_rate = float(defcon_hits / n_simulations)
        
        summary = SimulationSummary(
            player_name=player.name,
            position=player.position,
            n_simulations=n_simulations,
            points_array=points,
            player_price=player.price,
            points_per_million=ppm,
            mean_points=mean_val,
            median_points=median_val,
            mode_points=mode_val,
            std_dev=std_val,
            min_points=int(np.min(points)),
            max_points=int(np.max(points)),
            p10=float(np.percentile(points, 10)),
            p25=float(np.percentile(points, 25)),
            p50=float(np.percentile(points, 50)),
            p75=float(np.percentile(points, 75)),
            p90=float(np.percentile(points, 90)),
            p95=float(np.percentile(points, 95)),
            zero_points_rate=float(np.mean(points == 0)),
            blank_rate=float(np.mean(points <= 2)),
            return_rate=float(np.mean(points >= 5)),
            haul_rate=float(np.mean(points >= 10)),
            mega_haul_rate=float(np.mean(points >= 15)),
            defcon_rate=defcon_rate,
            distribution=dist,
            eye_test_verdict=player.eye_test_verdict,
            eye_test_rating=player.eye_test_rating,
            eye_test_note=player.eye_test_note
        )
        return summary

    def plot_comparison(self, summaries: List[SimulationSummary], output_path: str = "simulation_plot.png") -> str:
        """
        Generate a comparative probability distribution chart for multiple players.
        """
        plt.style.use("seaborn-v0_8-whitegrid" if "seaborn-v0_8-whitegrid" in plt.style.available else "default")
        fig, axes = plt.subplots(len(summaries), 1, figsize=(10, 4 * len(summaries)), sharex=True)
        if len(summaries) == 1:
            axes = [axes]

        colors = ["#38003c", "#00ff85", "#e90052", "#04f5ff"]  # FPL brand palette

        for idx, (summary, ax) in enumerate(zip(summaries, axes)):
            color = colors[idx % len(colors)]
            scores = sorted(summary.distribution.keys())
            probs = [summary.distribution[s] * 100 for s in scores]

            # Color bars by category: Blanks (gray), Regular returns (primary), Hauls (gold/highlight)
            bar_colors = []
            for s in scores:
                if s <= 2:
                    bar_colors.append("#888888")       # Blank
                elif s >= 10:
                    bar_colors.append("#e90052")      # Haul
                else:
                    bar_colors.append(color)          # Solid return

            bars = ax.bar(scores, probs, color=bar_colors, edgecolor="black", alpha=0.85, width=0.8)

            # Draw vertical line for Expected Points (Mean)
            ax.axvline(summary.mean_points, color="#ff0055" if color == "#e90052" else "#d80032", 
                       linestyle="--", linewidth=2, label=f"Mean (xP): {summary.mean_points:.2f}")

            ax.set_title(
                f"{summary.player_name} ({summary.position}) | xP: {summary.mean_points:.2f} | "
                f"Floor (P10): {summary.p10:.0f} | Ceiling (P90): {summary.p90:.0f} | "
                f"Haul Prob (≥10): {summary.haul_rate*100:.1f}%",
                fontsize=11, fontweight="bold", pad=8
            )
            ax.set_ylabel("Probability (%)", fontsize=10)
            ax.set_ylim(0, max(probs) * 1.25)
            ax.legend(loc="upper right", frameon=True)
            ax.grid(axis="y", linestyle=":", alpha=0.6)

        axes[-1].set_xlabel("FPL Gameweek Points", fontsize=11, fontweight="bold")
        plt.xlim(-3, 25)
        plt.tight_layout()
        plt.savefig(output_path, dpi=200)
        plt.close()
        return output_path

    def plot_single_player(self, summary: SimulationSummary, output_path: str = "custom_player_plot.png") -> str:
        """
        Generate an in-depth 2-panel visual analysis for an individual player:
        Panel 1: Probability Distribution Histogram (PMF)
        Panel 2: Cumulative Exceedance Probability Curve P(Points >= X)
        """
        plt.style.use("seaborn-v0_8-whitegrid" if "seaborn-v0_8-whitegrid" in plt.style.available else "default")
        fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 8))

        # Panel 1: Probability Distribution (Bar Chart)
        scores = sorted(summary.distribution.keys())
        probs = [summary.distribution[s] * 100 for s in scores]

        bar_colors = []
        for s in scores:
            if s <= 2:
                bar_colors.append("#888888")       # Blank (Gray)
            elif s >= 10:
                bar_colors.append("#e90052")      # Double-Digit Haul (Pink/Red)
            else:
                bar_colors.append("#38003c")      # Solid Return (FPL Purple)

        ax1.bar(scores, probs, color=bar_colors, edgecolor="black", alpha=0.85, width=0.8)
        ax1.axvline(summary.mean_points, color="#ff0055", linestyle="--", linewidth=2,
                    label=f"Expected Points (Mean): {summary.mean_points:.2f}")
        ax1.axvline(summary.p10, color="#666666", linestyle=":", linewidth=1.5,
                    label=f"Floor (10th percentile): {summary.p10:.0f} pts")
        ax1.axvline(summary.p90, color="#00aa55", linestyle=":", linewidth=1.5,
                    label=f"Ceiling (90th percentile): {summary.p90:.0f} pts")

        ax1.set_title(
            f"{summary.player_name} ({summary.position}) - Points Probability Distribution ({summary.n_simulations:,} Sims)",
            fontsize=12, fontweight="bold", pad=10
        )
        ax1.set_ylabel("Probability of Exact Score (%)", fontsize=10)
        ax1.set_xlim(min(scores) - 1, max(max(scores) + 1, 20))
        ax1.set_ylim(0, max(probs) * 1.25)
        ax1.legend(loc="upper right", frameon=True)
        ax1.grid(axis="y", linestyle=":", alpha=0.6)

        # Panel 2: Cumulative Exceedance Curve P(Points >= X)
        x_pts = np.arange(min(scores), max(scores) + 1)
        exceedance = [np.mean(summary.points_array >= x) * 100 for x in x_pts]

        ax2.plot(x_pts, exceedance, marker="o", color="#38003c", linewidth=2.5, markersize=5)
        ax2.fill_between(x_pts, exceedance, color="#38003c", alpha=0.15)

        # Reference lines on exceedance
        ax2.axhline(50, color="#888888", linestyle="--", alpha=0.7, label="50% Probability")
        ax2.axvline(10, color="#e90052", linestyle="--", alpha=0.7,
                    label=f"Haul Prob (≥10 pts): {summary.haul_rate*100:.1f}%")

        ax2.set_title("Exceedance Curve: Probability of Scoring AT LEAST 'X' Points", fontsize=11, fontweight="bold", pad=8)
        ax2.set_xlabel("Points Threshold (X)", fontsize=11, fontweight="bold")
        ax2.set_ylabel("Chance of Scoring ≥ X (%)", fontsize=10)
        ax2.set_xlim(min(scores) - 1, max(max(scores) + 1, 20))
        ax2.set_ylim(0, 105)
        ax2.legend(loc="upper right", frameon=True)
        ax2.grid(True, linestyle=":", alpha=0.6)

        plt.tight_layout()
        plt.savefig(output_path, dpi=200)
        plt.close()
        return output_path

    def run_multi_fixtures(self, profiles: List[PlayerProfile], n_simulations: int = 10000) -> MultiFixtureSummary:
        """
        Simulate match sequences across multiple future fixtures.
        For each simulation iteration, generates sequential matches and sums total points.
        """
        k = len(profiles)
        fixture_points = np.zeros((k, n_simulations), dtype=int)
        fixture_summaries = []

        for f_idx, prof in enumerate(profiles):
            pts = np.zeros(n_simulations, dtype=int)
            for i in range(n_simulations):
                pts[i] = self.simulate_single_match(prof).total_points
            fixture_points[f_idx] = pts

            vals, counts = np.unique(pts, return_counts=True)
            dist = {int(v): float(c / n_simulations) for v, c in zip(vals, counts)}
            f_sum = SimulationSummary(
                player_name=prof.name,
                position=prof.position,
                n_simulations=n_simulations,
                points_array=pts,
                mean_points=float(np.mean(pts)),
                median_points=float(np.median(pts)),
                mode_points=int(vals[np.argmax(counts)]),
                std_dev=float(np.std(pts)),
                min_points=int(np.min(pts)),
                max_points=int(np.max(pts)),
                p10=float(np.percentile(pts, 10)),
                p25=float(np.percentile(pts, 25)),
                p50=float(np.percentile(pts, 50)),
                p75=float(np.percentile(pts, 75)),
                p90=float(np.percentile(pts, 90)),
                p95=float(np.percentile(pts, 95)),
                zero_points_rate=float(np.mean(pts == 0)),
                blank_rate=float(np.mean(pts <= 2)),
                return_rate=float(np.mean(pts >= 5)),
                haul_rate=float(np.mean(pts >= 10)),
                mega_haul_rate=float(np.mean(pts >= 15)),
                distribution=dist
            )
            fixture_summaries.append(f_sum)

        total_points = np.sum(fixture_points, axis=0)

        tot_vals, tot_counts = np.unique(total_points, return_counts=True)
        tot_dist = {int(v): float(c / n_simulations) for v, c in zip(tot_vals, tot_counts)}
        mean_tot = float(np.mean(total_points))
        price = profiles[0].price
        ppm = round(mean_tot / price, 2) if price > 0 else 0.0

        return MultiFixtureSummary(
            player_name=profiles[0].name,
            position=profiles[0].position,
            n_simulations=n_simulations,
            fixtures_count=k,
            fixture_profiles=profiles,
            fixture_summaries=fixture_summaries,
            total_points_array=total_points,
            price=price,
            points_per_million=ppm,
            mean_total_points=mean_tot,
            median_total_points=float(np.median(total_points)),
            mode_total_points=int(tot_vals[np.argmax(tot_counts)]),
            std_dev=float(np.std(total_points)),
            min_points=int(np.min(total_points)),
            max_points=int(np.max(total_points)),
            p10=float(np.percentile(total_points, 10)),
            p25=float(np.percentile(total_points, 25)),
            p50=float(np.percentile(total_points, 50)),
            p75=float(np.percentile(total_points, 75)),
            p90=float(np.percentile(total_points, 90)),
            p95=float(np.percentile(total_points, 95)),
            distribution=tot_dist
        )


    def plot_multi_fixture(self, summary: MultiFixtureSummary, output_path: str = "multi_fixture_simulation.png") -> str:
        """
        Generate a 2-panel chart for multi-fixture projection:
        Panel 1: Fixture-by-fixture expected points bar chart with P10-P90 error bars.
        Panel 2: Overall Total Points probability distribution across the multi-match run.
        """
        plt.style.use("seaborn-v0_8-whitegrid" if "seaborn-v0_8-whitegrid" in plt.style.available else "default")
        fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11, 9))

        # Panel 1: Fixture-by-fixture breakdown
        labels = [f"#{i+1}: {p.opponent}" for i, p in enumerate(summary.fixture_profiles)]
        means = [s.mean_points for s in summary.fixture_summaries]
        p10s = [s.p10 for s in summary.fixture_summaries]
        p90s = [s.p90 for s in summary.fixture_summaries]
        err_lower = [m - p for m, p in zip(means, p10s)]
        err_upper = [p - m for m, p in zip(means, p90s)]

        bars = ax1.bar(range(len(labels)), means, yerr=[err_lower, err_upper], capsize=5,
                       color="#38003c", edgecolor="black", alpha=0.85, width=0.6)

        for b, m in zip(bars, means):
            ax1.text(b.get_x() + b.get_width() / 2.0, m / 2.0, f"{m:.1f} pts",
                     ha="center", va="center", color="white", fontweight="bold", fontsize=10)

        ax1.set_xticks(range(len(labels)))
        ax1.set_xticklabels(labels, fontsize=10, rotation=10, ha="right")
        ax1.set_ylabel("Expected Points (xP)", fontsize=11, fontweight="bold")
        ax1.set_title(
            f"{summary.player_name} ({summary.position}) - Fixture-by-Fixture Projections ({summary.fixtures_count} Games)",
            fontsize=12, fontweight="bold", pad=10
        )
        ax1.grid(axis="y", linestyle=":", alpha=0.6)

        # Panel 2: Total Points distribution
        tot_scores = sorted(summary.distribution.keys())
        tot_probs = [summary.distribution[s] * 100 for s in tot_scores]

        ax2.bar(tot_scores, tot_probs, color="#04f5ff", edgecolor="#002244", alpha=0.85, width=0.85)
        ax2.axvline(summary.mean_total_points, color="#ff0055", linestyle="--", linewidth=2,
                    label=f"Total Mean: {summary.mean_total_points:.1f} pts")
        ax2.axvline(summary.p10, color="#666666", linestyle=":", linewidth=1.5,
                    label=f"Floor (P10): {summary.p10:.0f} pts")
        ax2.axvline(summary.p90, color="#00aa55", linestyle=":", linewidth=1.5,
                    label=f"Ceiling (P90): {summary.p90:.0f} pts")

        ax2.set_title(
            f"Overall Total Points Distribution over {summary.fixtures_count} Fixtures ({summary.n_simulations:,} Sims)",
            fontsize=12, fontweight="bold", pad=10
        )
        ax2.set_xlabel(f"Total Points Across {summary.fixtures_count} Fixtures", fontsize=11, fontweight="bold")
        ax2.set_ylabel("Probability (%)", fontsize=10)
        ax2.legend(loc="upper right", frameon=True)
        ax2.grid(axis="y", linestyle=":", alpha=0.6)

        plt.tight_layout()
        plt.savefig(output_path, dpi=200)
        plt.close()
        return output_path

    def simulate_gameweek_from_client(
        self,
        client: Any,
        n_simulations: int = 10000,
        use_eye_test: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Scoreline-first, match-correlated Monte Carlo simulation for an entire gameweek.

        For each upcoming fixture:
        1. Simulates match scorelines (home_goals, away_goals) via Gamma-Poisson (k=7.0).
        2. Allocates team goals and assists across on-pitch teammates.
        3. Derives correlated clean sheets and goals conceded from the shared scoreline.
        4. Computes simulated FPL BPS per player and awards 3/2/1 bonus by match rank.
        """
        import math

        rng = np.random.default_rng(self._seed)
        boot = client.get_bootstrap()
        pos_map = client.get_positions_map()
        teams_map = client.get_teams_map()
        ratings_data = client.get_team_ratings()
        p_mod = ratings_data.get("poisson_model", {})

        # Build profiles and group players by upcoming fixture key
        player_entries = []
        fixture_groups: Dict[tuple, List[int]] = {}
        team_next_fix: Dict[int, Dict[str, Any]] = {}

        for raw in boot["elements"]:
            tid = raw["team"]
            if tid not in team_next_fix:
                team_next_fix[tid] = client.get_upcoming_fixtures(tid, count=1)[0]
            fix = team_next_fix[tid]
            opp_id = fix["opponent_id"]
            is_home = fix["is_home"]
            pdata = {"raw": raw, "minutes": raw.get("minutes", 0)}
            prof = client.build_player_profile(pdata, use_eye_test=use_eye_test)

            # Canonical match key: (event, home_id, away_id)
            if opp_id and opp_id != 0:
                m_key = (fix.get("event"), tid, opp_id) if is_home else (fix.get("event"), opp_id, tid)
            else:
                m_key = (fix.get("event"), tid, 0)

            idx = len(player_entries)
            player_entries.append({
                "raw": raw,
                "prof": prof,
                "fix": fix,
                "pos": pos_map.get(raw["element_type"], "MID"),
                "team_id": tid,
                "is_home": is_home,
            })
            fixture_groups.setdefault(m_key, []).append(idx)

        results_by_idx: List[Optional[Dict[str, Any]]] = [None] * len(player_entries)

        for m_key, indices in fixture_groups.items():
            _, home_id, away_id = m_key
            home_idx = [i for i in indices if player_entries[i]["team_id"] == home_id]
            away_idx = [i for i in indices if player_entries[i]["team_id"] == away_id]

            # 1. Sample shared match scoreline (home_goals, away_goals) via NB (Gamma-Poisson k=7.0)
            def _team_lambda(att_tid: int, def_tid: int, home_team: bool) -> float:
                if p_mod.get("ready") and att_tid in p_mod.get("att", {}) and def_tid in p_mod.get("def", {}):
                    mu = p_mod["mu"]
                    ha = p_mod["home_adv"]
                    return max(0.35, math.exp(mu + (ha if home_team else 0.0) + p_mod["att"][att_tid] + p_mod["def"][def_tid]))
                # Fallback from player profile team_xGC
                sample_def = away_idx if home_team else home_idx
                if sample_def:
                    return max(0.35, player_entries[sample_def[0]]["prof"].team_xGC)
                return 1.35

            lam_h = _team_lambda(home_id, away_id, True)
            lam_a = _team_lambda(away_id, home_id, False) if away_id != 0 else 1.35
            nb_k = 7.0
            team_goals_h = rng.poisson(rng.gamma(nb_k, lam_h / nb_k, size=n_simulations))
            team_goals_a = rng.poisson(rng.gamma(nb_k, lam_a / nb_k, size=n_simulations))

            # 2. Simulate minutes, attacking events, defensive outcomes, cards, saves, DefCon per side
            match_indices = home_idx + away_idx
            M = len(match_indices)
            mins_mat = np.zeros((M, n_simulations), dtype=int)
            goals_mat = np.zeros((M, n_simulations), dtype=int)
            assists_mat = np.zeros((M, n_simulations), dtype=int)
            cs_mat = np.zeros((M, n_simulations), dtype=bool)
            gc_mat = np.zeros((M, n_simulations), dtype=int)
            saves_mat = np.zeros((M, n_simulations), dtype=int)
            pen_save_mat = np.zeros((M, n_simulations), dtype=int)
            pen_miss_mat = np.zeros((M, n_simulations), dtype=int)
            def_act_mat = np.zeros((M, n_simulations), dtype=int)
            defcon_pts_mat = np.zeros((M, n_simulations), dtype=int)
            yc_mat = np.zeros((M, n_simulations), dtype=bool)
            rc_mat = np.zeros((M, n_simulations), dtype=bool)

            for side_indices, offset, team_goals, opp_goals in [
                (home_idx, 0, team_goals_h, team_goals_a),
                (away_idx, len(home_idx), team_goals_a, team_goals_h),
            ]:
                S = len(side_indices)
                if S == 0:
                    continue
                side_mins = np.zeros((S, n_simulations), dtype=int)
                w_goal = np.zeros((S, n_simulations), dtype=float)
                w_asst = np.zeros((S, n_simulations), dtype=float)

                for j, p_idx in enumerate(side_indices):
                    prof = player_entries[p_idx]["prof"]
                    u_role = rng.random(n_simulations)
                    starts = u_role < prof.start_prob
                    m_arr = np.zeros(n_simulations, dtype=int)

                    if prof.start_prob > 0:
                        n_st = int(np.sum(starts))
                        if n_st > 0:
                            st_m = np.rint(rng.normal(prof.expected_start_mins, prof.start_mins_std, size=n_st)).astype(int)
                            st_m = np.clip(st_m, 45, 90)
                            if prof.start_mins_std >= 12.0:
                                hook = rng.random(n_st) < 0.12
                                st_m[hook] = 45
                            m_arr[starts] = st_m

                    sub_cond = prof.sub_on_prob / max(1.0 - prof.start_prob, 0.001)
                    if sub_cond > 0:
                        not_st = ~starts
                        sub_mask = not_st & (rng.random(n_simulations) < sub_cond)
                        n_sub = int(np.sum(sub_mask))
                        if n_sub > 0:
                            sub_m = np.rint(rng.normal(prof.sub_mins_avg, 6.0, size=n_sub)).astype(int)
                            m_arr[sub_mask] = np.clip(sub_m, 5, 45)

                    side_mins[j] = m_arr
                    mins_mat[offset + j] = m_arr
                    frac = m_arr / 90.0

                    pen_xg90 = (prof.pen_team_rate * prof.pen_conv_rate) if prof.is_pen_taker else 0.0
                    w_goal[j] = (prof.npxG90 + pen_xg90) * frac
                    w_asst[j] = prof.xA90 * frac

                    # Penalty misses (-2)
                    if prof.is_pen_taker and prof.pen_team_rate > 0:
                        p_miss = prof.pen_team_rate * (1.0 - prof.pen_conv_rate) * frac
                        pen_miss_mat[offset + j] = (rng.random(n_simulations) < p_miss).astype(int)

                    # Correlated clean sheet & goals conceded from opponent team_goals
                    full_mask = m_arr >= 89
                    part_mask = (m_arr > 0) & (m_arr < 89)
                    gc_arr = np.zeros(n_simulations, dtype=int)
                    gc_arr[full_mask] = opp_goals[full_mask]
                    if np.any(part_mask):
                        gc_arr[part_mask] = rng.binomial(opp_goals[part_mask], m_arr[part_mask] / 90.0)
                    gc_mat[offset + j] = gc_arr
                    cs_mat[offset + j] = (m_arr >= 60) & (gc_arr == 0)

                    # GKP saves & penalty saves
                    if prof.position == "GKP":
                        active = m_arr > 0
                        if np.any(active):
                            lam_sv = np.maximum(0.4, prof.saves_per_90 * frac[active])
                            saves_mat[offset + j, active] = rng.poisson(lam_sv)
                            ps_prob = 0.12 * 0.18 * frac[active]
                            pen_save_mat[offset + j, active] = (rng.random(int(np.sum(active))) < ps_prob).astype(int)

                    # DefCon (Negative Binomial with empirical position dispersion)
                    if prof.position in ("DEF", "MID", "FWD") and prof.defensive_contrib_per_90 > 0:
                        eff_def = prof.defensive_contrib_per_90 * frac
                        act_mask = eff_def > 0.05
                        if np.any(act_mask):
                            disp = 1.45 if prof.position == "DEF" else 1.25
                            r_d = np.maximum(0.5, eff_def[act_mask] / (disp - 1.0))
                            g_samp = rng.gamma(r_d, eff_def[act_mask] / r_d)
                            d_acts = rng.poisson(g_samp)
                            def_act_mat[offset + j, act_mask] = d_acts
                            thr = ScoringRules.def_threshold_cbit if prof.position == "DEF" else ScoringRules.mid_fwd_threshold_cbirt
                            defcon_pts_mat[offset + j, act_mask] = np.where(d_acts >= thr, ScoringRules.defensive_contribution_pts, 0)

                    # Cards
                    active = m_arr > 0
                    if np.any(active):
                        yc = np.zeros(n_simulations, dtype=bool)
                        yc[active] = rng.random(int(np.sum(active))) < (prof.yellow_card_prob * frac[active])
                        yc_mat[offset + j] = yc
                        no_yc = active & (~yc)
                        if np.any(no_yc):
                            rc_mat[offset + j, no_yc] = rng.random(int(np.sum(no_yc))) < (prof.red_card_prob * frac[no_yc])

                # Vectorized scoreline goal & assist allocation across team_goals
                max_g = int(np.max(team_goals)) if n_simulations > 0 else 0
                side_goals = np.zeros((S, n_simulations), dtype=int)
                side_assists = np.zeros((S, n_simulations), dtype=int)
                sum_wg = np.sum(w_goal, axis=0)

                for g_slot in range(1, max_g + 1):
                    active_g = (team_goals >= g_slot) & (sum_wg > 1e-9)
                    cols = np.where(active_g)[0]
                    if len(cols) == 0:
                        break
                    wg_sub = w_goal[:, cols]
                    cdf_g = np.cumsum(wg_sub, axis=0) / sum_wg[cols]
                    # 3% own-goal sink so player goals reflect ~97% of team goals
                    u_g = rng.random(len(cols))
                    non_og = u_g < 0.97
                    if not np.any(non_og):
                        continue
                    cols_p = cols[non_og]
                    u_scaled = u_g[non_og] / 0.97
                    scorer = np.argmax(cdf_g[:, non_og] >= u_scaled, axis=0)
                    np.add.at(side_goals, (scorer, cols_p), 1)

                    # Assist allocation (~89% of goals have an FPL assist, excluding the scorer)
                    has_a = rng.random(len(cols_p)) < 0.89
                    if np.any(has_a):
                        cols_a = cols_p[has_a]
                        sc_a = scorer[has_a]
                        wa_sub = w_asst[:, cols_a].copy()
                        wa_sub[sc_a, np.arange(len(cols_a))] = 0.0
                        sum_wa = np.sum(wa_sub, axis=0)
                        valid_a = sum_wa > 1e-9
                        if np.any(valid_a):
                            cols_av = cols_a[valid_a]
                            cdf_a = np.cumsum(wa_sub[:, valid_a], axis=0) / sum_wa[valid_a]
                            assister = np.argmax(cdf_a >= rng.random(len(cols_av)), axis=0)
                            np.add.at(side_assists, (assister, cols_av), 1)

                goals_mat[offset:offset + S] = side_goals
                assists_mat[offset:offset + S] = side_assists

            # 3. Compute Match-Level BPS and award 3/2/1 bonus points by match rank
            bps = np.full((M, n_simulations), -9999.0, dtype=float)
            for j, p_idx in enumerate(match_indices):
                pos = player_entries[p_idx]["pos"]
                m_arr = mins_mat[j]
                active = m_arr > 0
                if not np.any(active):
                    continue
                n_act = int(np.sum(active))
                m60 = (m_arr[active] >= 60).astype(float)
                g_a = goals_mat[j, active].astype(float)
                a_a = assists_mat[j, active].astype(float)
                cs_a = cs_mat[j, active].astype(float)
                gc_a = gc_mat[j, active].astype(float)
                sv_a = saves_mat[j, active].astype(float)
                dc_a = def_act_mat[j, active].astype(float)
                yc_a = yc_mat[j, active].astype(float)
                rc_a = rc_mat[j, active].astype(float)
                ps_a = pen_save_mat[j, active].astype(float)
                pm_a = pen_miss_mat[j, active].astype(float)

                if pos == "GKP":
                    b = 3.5 + 6.0 * m60 + 12.0 * cs_a - 4.0 * gc_a + 3.0 * sv_a + 10.0 * ps_a - 4.0 * yc_a + rng.normal(0.0, 2.5, n_act)
                elif pos == "DEF":
                    b = 3.7 + 7.5 * m60 + 14.0 * g_a + 12.0 * a_a + 12.0 * cs_a - 4.0 * gc_a + 0.5 * dc_a - 4.0 * yc_a - 12.0 * rc_a + rng.normal(0.0, 4.1, n_act)
                elif pos == "MID":
                    b = 3.1 + 5.8 * m60 + 21.0 * g_a + 11.5 * a_a + 0.6 * dc_a - 3.5 * yc_a - 10.0 * rc_a - 8.0 * pm_a + rng.normal(0.0, 4.2, n_act)
                else:  # FWD
                    b = 3.0 + 2.3 * m60 + 26.5 * g_a + 9.5 * a_a + 0.5 * dc_a - 4.0 * yc_a - 9.0 * rc_a - 9.5 * pm_a + rng.normal(0.0, 3.4, n_act)
                bps[j, active] = b

            bps_int = np.rint(bps).astype(int)
            bonus_mat = np.zeros((M, n_simulations), dtype=int)
            top1 = np.max(bps_int, axis=0)
            m1 = (bps_int == top1) & (top1 > -9000)
            n1 = np.sum(m1, axis=0)
            bonus_mat[m1] = 3

            bps2 = np.where(m1, -9999, bps_int)
            top2 = np.max(bps2, axis=0)
            m2 = (bps2 == top2) & (top2 > -9000)
            n2 = np.sum(m2, axis=0)
            bonus_mat[m2 & (n1 == 1)] = 2
            bonus_mat[m2 & (n1 == 2)] = 1

            bps3 = np.where(m2, -9999, bps2)
            top3 = np.max(bps3, axis=0)
            m3 = (bps3 == top3) & (top3 > -9000)
            bonus_mat[m3 & (n1 == 1) & (n2 == 1)] = 1

            # 4. Assemble total FPL points & summaries for every player in the fixture
            for j, p_idx in enumerate(match_indices):
                ent = player_entries[p_idx]
                raw = ent["raw"]
                prof = ent["prof"]
                fix = ent["fix"]
                pos = ent["pos"]
                m_arr = mins_mat[j]

                pts = np.zeros(n_simulations, dtype=int)
                pts += np.where(m_arr >= 60, ScoringRules.appearance_60_plus, np.where(m_arr > 0, ScoringRules.appearance_1_to_59, 0))
                pts += goals_mat[j] * ScoringRules.get_goal_points(pos)
                pts += assists_mat[j] * ScoringRules.assist
                pts += pen_miss_mat[j] * ScoringRules.pen_miss
                pts += cs_mat[j].astype(int) * ScoringRules.get_clean_sheet_points(pos)
                if pos in ("DEF", "GKP"):
                    pts += (gc_mat[j] // 2) * ScoringRules.conceded_2_goals
                if pos == "GKP":
                    pts += (saves_mat[j] // 3) * ScoringRules.save_3_shots
                    pts += pen_save_mat[j] * ScoringRules.pen_save
                pts += defcon_pts_mat[j]
                pts += yc_mat[j].astype(int) * ScoringRules.yellow_card
                pts += rc_mat[j].astype(int) * ScoringRules.red_card
                pts += bonus_mat[j]

                vals, counts = np.unique(pts, return_counts=True)
                dist = {int(v): round(float(c / n_simulations), 4) for v, c in zip(vals, counts)}
                mean_xp = float(np.mean(pts))
                price = round(float(raw.get("now_cost") or 0) / 10.0, 1)
                ppm = round(mean_xp / price, 2) if price > 0 else 0.0
                cs_prob = round(prof.team_clean_sheet_prob * 100, 1) if pos != "FWD" else 0.0
                defcon_prob = round(float(np.mean(defcon_pts_mat[j] > 0)) * 100, 1)

                results_by_idx[p_idx] = {
                    "id": raw["id"],
                    "name": raw["web_name"],
                    "full_name": f"{raw['first_name']} {raw['second_name']}",
                    "team": prof.team,
                    "team_id": ent["team_id"],
                    "position": pos,
                    "price": price,
                    "minutes": raw.get("minutes", 0),
                    "status": raw.get("status", "a"),
                    "form": float(raw.get("form") or 0.0),
                    "selected_by_percent": float(raw.get("selected_by_percent") or 0.0),
                    "npxg90": prof.npxG90,
                    "xa90": prof.xA90,
                    "def_contrib90": prof.defensive_contrib_per_90,
                    "saves90": prof.saves_per_90,
                    "start_prob": round(prof.start_prob * 100, 0),
                    "xp": round(mean_xp, 2),
                    "ppm": ppm,
                    "sigma": round(float(np.std(pts)), 2),
                    "floor": round(float(np.percentile(pts, 10)), 1),
                    "median": round(float(np.median(pts)), 1),
                    "ceiling": round(float(np.percentile(pts, 90)), 1),
                    "haul_prob": round(float(np.mean(pts >= 10)) * 100, 1),
                    "defcon_prob": defcon_prob,
                    "cs_prob": cs_prob,
                    "fixtures": [{
                        "event": fix.get("event"),
                        "opponent": fix.get("display", "Upcoming"),
                        "opponent_name": fix.get("opponent_name", "Opponent"),
                        "is_home": fix.get("is_home", True),
                        "fdr": fix.get("fdr", 3),
                        "match_xp": round(mean_xp, 2),
                        "cs_prob": cs_prob,
                        "defcon_prob": defcon_prob,
                    }],
                    "distribution": dist,
                    "simulations": n_simulations,
                    "eye_test_rating": prof.eye_test_rating,
                    "eye_test_verdict": prof.eye_test_verdict,
                    "eye_test_note": prof.eye_test_note,
                    "eye_test_attack_mult": prof.eye_test_attack_mult,
                    "eye_test_defense_mult": prof.eye_test_defense_mult,
                    "eye_test_trend": prof.eye_test_trend,
                    "eye_test_trend_delta": prof.eye_test_trend_delta,
                    "eye_test_ratings_history": prof.eye_test_ratings_history,
                    "eye_test_gameweeks": prof.eye_test_gameweeks,
                }

        return [r for r in results_by_idx if r is not None]


