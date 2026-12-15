---
name: clover-quant-workflow
description: Use whenever initializing a quant research project_spec.yaml, designing Phase-0 locked walk-forward engines, fanning out Clover scouts, or running multi-variant hypothesis sweeps with PIT audit gates.
---

# Clover Multi-Agent Quant Research Workflow

Follow this phased protocol when orchestrating quantitative research through Clover (`clover` CLI):

## Phase 0 — Spec & Locked Engine Baseline (Human-Approved Gate)
1. **Define `project_spec.yaml`**:
   - Start from `examples/equity_timing_spec.yaml`.
   - Lock down `target`, `horizon_days`, `decision_clock`, `benchmark.required_metrics`, and `launch_policy` before writing any feature code.
2. **Freeze the walk-forward engine**:
   - If `engine.mode == "standalone_locked"`, build and verify the deterministic walk-forward engine + baseline reproduction **once** under `<research_dir>/engine/`, verify scorecard parity against the incumbent baseline, then add `<research_dir>/engine` (and frozen target/cache files) to `engine.locked_files`. Clover hashes every locked path before and after every worker step.

## Phase 1 — Parallel Literature & Data Scouting (`clover scout`)
- Check what already exists before proposing anything new (`clover recall "<topic>"` + existing codebase maps).
- Fan out orthogonal literature topics and data slices via `clover scout --spec <spec.yaml> --angle ... --out candidates.yaml`.
- Curate `candidates.yaml` with the researcher: group algebraically related features under one `feature_family` and include 2–3 parameter-grid neighbors per family so plateau stability is measured rather than cherry-picked.

## Phase 2 — Parallel Build → Audit → Backtest → Summarize (`clover sweep` / `clover work`)
- **Isolated workspaces**: Each variant writes strictly inside `<research_dir>/variants/<variant_id>/` (zero git worktrees, zero file collisions).
- **Mandatory cross-model PIT gate**:
  - Fresh `audit` runs Tier-1 static look-ahead checks + Tier-2 empirical snapshot probes, reopening `build` automatically up to 2 fix rounds on `block`/`fix_cleanup` and pausing in `needs_human` on `unverified_pit`.
  - Never approve `unverified_pit` without explicit human sign-off (`clover approve-pit`).
- **Zero-token OS backtests**:
  - Pure OS execution (`nice -n 19 ionice -c3` locally, or throttled remote SSH slots + configurable blackout-window guard), burning zero LLM tokens.
- **Multiple-testing & plateau reporting**:
  - Always inspect `clover leaderboard --project <id>` and report `(k, N)` trial counts, plateau vs. isolated-spike status, and incumbent signal correlation alongside `OSR^2`, Sharpe, and rolling 2y alpha.
