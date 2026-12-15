# Clover

Standalone, high-parallelism multi-agent quant research & backtesting harness inspired by [`gfx-labs/jobshop`](https://github.com/gfx-labs/jobshop) and free of IDE lock-in.

> **Documentation:**
> - [How Clover Works](docs/HOW_CLOVER_WORKS.md) — architecture flow, model-by-task routing (Gemini + Claude + Codex) with research sources, memory/skill sync, and plain-English glossary (ACP, MCP, PIT, `(k, N)` plateaus).
> - [Quick-Start Guide](docs/QUICK_START.md) — short, human-readable cheat sheet for launching `clover workspace` and everyday CLI commands.
> - [Full User Guide](USER_GUIDE.md) — detailed walkthrough and configuration tuning.

## Architecture Highlights

1. **Ticket DAG on Local `ext4` SQLite (`~/.local/share/clover/clover.db`)**:
   - Every scout fan-out and hypothesis sweep is persisted in SQLite WAL (`tickets`, `edges`, `history`) with atomic pool claiming and expired-lease recovery—surviving `Ctrl-C`, crashes, or server restarts.
2. **Per-Variant Workspace Isolation (Zero Git Worktrees)**:
   - Each hypothesis runs inside `<research_dir>/variants/<variant_id>/`, allowing 10–50 builders and auditors to run concurrently with zero file collisions while `<research_dir>/engine/` (`locked_files`) is protected by controller SHA-256 verification before and after every step.
3. **Decoupled Multi-Model Concurrency Pools & Zero-Token Backtests**:
   - **LLM pools** (`scout`, `build`, `audit`, `summarize`, `curate`) scale to high concurrency across `agy` (Gemini), `claude`, `codex`, or custom CLI adapters—mixing disjoint model families across `build` and `audit` so reviewers don't share builder blind spots.
   - **OS backtest pools** (`py-backtest` locally under `nice -n 19 ionice -c3`; optional `r-backtest` over throttled SSH with configurable data-refresh blackout deferral) execute pure OS processes in detached process groups (`setsid`), burning zero LLM tokens while running.
4. **Closed-Loop PIT Gate & Append-Only `(k, N)` Ledger**:
   - Fresh-context `audit` enforces Tier-1 static look-ahead checks + Tier-2 empirical snapshot/arrival-time probes.
   - `"block"` / `"fix_cleanup"` automatically reopens `build` behind `audit` (up to `max_fix_rounds`, default `2`).
   - `"unverified_pit"` halts the variant in `needs_human` (`clover attention`) until you inspect and approve (`clover approve-pit`).
   - Completed runs append under `flock` to `~/.local/share/clover/experiment_ledger.jsonl` (configurable via `ledger_path` or `CLOVER_LEDGER_PATH`) with automatic family/project trial counts `(k, N)` and neighbor plateau checks.

---

## Quick Start

```bash
git clone https://github.com/amyelee/clover.git
cd clover
uv venv .venv && source .venv/bin/activate
uv pip install -e .
```

Machine-specific paths, protected directories, and optional mount checks live outside git in `~/.config/clover/clover.yaml` (auto-merged if present).

### 0. Launch Interactive Workspace (`clover workspace`)
Opens a 2-pane `tmux` workspace with your interactive Lead Researcher chat on the left (defaulting to Gemini via `agy`; supports `--provider claude` or `--provider codex`) and a live-refreshing agent/pool/leaderboard sidebar (`clover watch`) on the right:
```bash
# Inspect all discovered rules & skills first:
clover skills

# Launch 2-pane workspace (chat + live agent sidebar):
clover workspace --spec examples/equity_timing_spec.yaml

# Resume your ongoing planning conversation anytime:
clover workspace --spec examples/equity_timing_spec.yaml --continue
```

### 1. Fan Out Parallel Literature & Data-Catalog Scouts
```bash
clover --config examples/clover.yaml scout \
  --spec examples/equity_timing_spec.yaml \
  --angle "Intraday upside vs downside semi-variance & signed jump variation before decision clock" \
  --angle "Option skew / put-call term structure predictors" \
  --angle "Overnight vs intraday return split conditioned on volatility regime" \
  --angle "Macro & credit regime conditioning variables (PIT verified)" \
  --out ~/research/spy_timing_1d/campaigns/wave1_candidates.yaml
```

### 2. Launch a Multi-Agent Hypothesis Sweep
```bash
# Enqueue and run isolated variants across build -> audit -> backtest -> summarize:
clover --config examples/clover.yaml sweep examples/sample_sweep.yaml
```

### 3. Monitor, Handle Escalations & Inspect the Leaderboard
```bash
clover status --project spy_timing_1d
clover attention --project spy_timing_1d
clover approve-pit <run_id> --note "Verified t-1 close public before decision clock"
clover work --project spy_timing_1d
clover leaderboard --project spy_timing_1d --sort sharpe
clover recall "release lag"
clover curate --project spy_timing_1d
clover doctor
```
