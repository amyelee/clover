---
name: clover-quant-workflow
description: >-
  Use whenever initializing a quant research project_spec.yaml, designing Phase-0 locked walk-forward
  engines, fanning out Clover scouts, or running multi-variant hypothesis sweeps with PIT audit gates.
---

# Clover Quant Research Workflow

## 5-Stage Research Protocol

1. **Stage 0 — `project_spec.yaml` & Phase-0 Locked Engine**:
   - Start from `/flashdata/alee/alee/clover/examples/elan_nextgen_1d_spec.yaml`.
   - Define exact `target` (`horizon_days`), `decision_clock` (`time_ct` in `America/Chicago`), `benchmark.eras`, and `launch_policy`.
   - If `engine.mode == "standalone_locked"`, build and verify the deterministic walk-forward engine + baseline reproduction **once** under `<research_dir>/engine/`, verify scorecard parity against `htaaelan`, then add `<research_dir>/engine` (and frozen target/cache files) to `engine.locked_files`. Clover hashes every locked path before and after every worker step.

2. **Stage 1 — Parallel Discovery (`clover scout`)**:
   - Check prior trial counts first (`clover leaderboard --project <id>`).
   - Fan out orthogonal literature topics and internal data slices (`raw_data_catalog.csv`, `/public/onepipeline/`, `/public/onedatabase/onedatabase.db`) via `clover scout --spec <spec.yaml> --angle ... --out candidates.yaml`.
   - Curate `candidates.yaml` with Amy: group algebraically related features under one `feature_family` and include 2–3 parameter-grid neighbors per family so plateau stability is measured rather than cherry-picked.

3. **Stage 2 — Parallel Build + Cross-Model PIT Audit (`clover sweep`)**:
   - Each variant runs in `<research_dir>/variants/<variant_id>/` (zero git worktrees, zero shared-file collisions).
   - `build` writes feature/model code + syntax/stubbed smoke checks.
   - Fresh `audit` runs Tier-1 static look-ahead checks + Tier-2 empirical `prd5` snapshot probes (`*1440.csv`, `htus_*.RDS`, `raw.outsample`, `ingested_at`), reopening `build` automatically up to 2 fix rounds on `block`/`fix_cleanup` and pausing in `needs_human` on `unverified_pit`.

4. **Stage 3 — Throttled OS Backtest Pools (`py-backtest` / `r-backtest`)**:
   - Pure OS execution (`nice -n 19 ionice -c3` on `prd5`; $\le 2$ SSH slots + `00:00–08:33 CT` blackout guard on `prd3`), burning zero LLM tokens.

5. **Stage 4 — Scorecard, `(k, N)` Counts & Plateau Check (`clover leaderboard`)**:
   - `summarize` verifies `nonzero_feature_usage` and extracts era metrics; Clover's controller atomically appends to `clover_experiment_ledger.jsonl` with `(family_trial_k, project_trial_N)` and plateau vs. isolated-spike notes.
