---
name: simulate-next-gw
description: >-
  Runs the full FPL Monte Carlo batch simulation and squad optimization pipeline
  for the next upcoming gameweek. Use when the user asks to run simulations for
  the next gameweek, update predictions, or refresh projections and optimal squads.
---

# Simulate Next Gameweek

Automates running `batch_simulate_all.py` for the next upcoming FPL gameweek by
detecting the latest completed round and eye-test window from the live FPL API.

## Steps

1. Run a quick dry-run from the repository root to verify the detected gameweeks:
   ```bash
   python3 .agents/skills/simulate-next-gw/scripts/run_next_gw.py --dry-run
   ```
2. Run the full batch simulation and squad optimization pipeline (takes ~10–12 minutes; set `NotificationTimeoutSeconds: 600` if backgrounded):
   ```bash
   python3 .agents/skills/simulate-next-gw/scripts/run_next_gw.py
   ```
3. Verify outputs were generated and report the summary printed by the script:
   - `predictions/gw{N}.json` (immutable gameweek archive)
   - `.fpl_cache/simulations_10k_fixtures_{1..5}.json` and `frontend/.fpl_cache/`
   - `.fpl_cache/optimal_squad_gw_{1,3,5}.json`, `saved_squads.json`, and `SAVED_SQUADS.md`
