# Clover

Standalone, high-parallelism multi-agent quant research & backtesting harness on `141htaaprd5.matcap.net` (`/flashdata/alee/alee/clover`), inspired by [`gfx-labs/jobshop`](https://github.com/gfx-labs/jobshop) and free of IDE lock-in.

> **Documentation:**
> - [How Clover Works](docs/HOW_CLOVER_WORKS.md) — architecture flow, model-by-task routing (Gemini + Claude + Codex) with research sources, memory/skill sync, and plain-English glossary (ACP, MCP, PIT, `(k, N)` plateaus).
> - [Quick-Start Guide](docs/QUICK_START.md) — short, human-readable cheat sheet for launching `clover workspace` and everyday CLI commands.
> - [Full User Guide](USER_GUIDE.md) — detailed walkthrough and configuration tuning.

## Architecture Highlights

1. **Ticket DAG on Local `ext4` SQLite (`~/.local/share/clover/clover.db`)**:
   - Every scout fan-out and hypothesis sweep is persisted in SQLite WAL (`tickets`, `edges`, `history`) with atomic pool claiming and expired-lease recovery—surviving `Ctrl-C`, crashes, or server restarts. (Kept off `/flashdata` NFS so WAL locks never hang.)
2. **Per-Variant Workspace Isolation (Zero Git Worktrees)**:
   - Each hypothesis runs inside `<research_dir>/variants/<variant_id>/`, allowing 10–50 builders and auditors to run concurrently with zero file collisions while `<research_dir>/engine/` (`locked_files`) is protected by controller SHA-256 verification before and after every step.
3. **Decoupled Concurrency Pools & Zero-Token Backtests**:
   - **LLM pools** (`scout`, `build`, `audit`, `summarize`) scale to high concurrency across `claude`, `codex`, or custom CLI adapters (mixing models between `build` and `audit` so reviewers don't share builder blind spots).
   - **OS backtest pools** (`py-backtest` on `prd5` under `nice -n 19 ionice -c3`; `r-backtest` on `prd3` throttled to $\le 2$ slots + automatic deferral during `00:00–08:33 CT` `htus_morning.csv` blackout) execute pure OS processes in detached process groups (`setsid`), burning zero LLM tokens while running.
4. **Closed-Loop PIT Gate & Append-Only `(k, N)` Ledger**:
   - Fresh-context `audit` enforces Tier-1 static look-ahead checks + Tier-2 empirical `prd5` snapshot probes (`raw_data_catalog_20261208` / `*1440.csv` snapshots).
   - `"block"` / `"fix_cleanup"` automatically reopens `build` behind `audit` (up to `max_fix_rounds`, default `2`).
   - `"unverified_pit"` halts the variant in `needs_human` (`clover attention`) until you inspect and approve (`clover approve-pit`).
   - Completed runs append under `flock` to `/flashdata/alee/agent/clover_experiment_ledger.jsonl` with automatic family/project trial counts `(k, N)` and neighbor plateau checks.

---

## Quick Start on `141htaaprd5.matcap.net`

```bash
cd /flashdata/alee/alee/clover
uv venv .venv && source .venv/bin/activate
uv pip install -e .
```

### 0. Interactive Planning & Skill Development (`clover chat`)
Start an interactive Lead Researcher session (`claude` or `codex`, best run inside `tmux`) pre-loaded with your global `~/.gemini/config/GEMINI.md`, repo `AGENTS.md`, and progressive-disclosure skills (`~/.hermes/skills/*` + `clover/skills/*`):
```bash
# Inspect all discovered rules & skills first:
clover skills

# Start interactive Lead Researcher chat attached to your 1-day ETF project:
clover chat --spec examples/elan_nextgen_1d_spec.yaml

# Resume your ongoing planning conversation anytime (live-reloads updated rules/skills):
clover chat --spec examples/elan_nextgen_1d_spec.yaml --continue

# Or use codex interactively instead of claude:
clover chat --provider codex --spec examples/elan_nextgen_1d_spec.yaml
```

### 1. Unleash Parallel Literature & Data-Catalog Scouts
```bash
clover --config examples/clover.yaml scout \
  --spec examples/elan_nextgen_1d_spec.yaml \
  --angle "Intraday upside vs downside semi-variance & signed jump variation pre-14:40 CT" \
  --angle "SpiderRock & CBOE option skew / put-call term structure in /public/onepipeline" \
  --angle "Overnight vs intraday return tug-of-war conditioned on VIX/VVIX regime" \
  --angle "Macro & credit regime conditioning variables in raw_data_catalog.csv (PIT clean)" \
  --out /flashdata/alee/research/elan_nextgen_1d/campaigns/wave1_candidates.yaml
```

### 2. Unleash a Multi-Agent Hypothesis Sweep
```bash
# Enqueue and run dozens of isolated variants across build -> audit -> backtest -> summarize:
clover --config examples/clover.yaml sweep examples/sample_sweep.yaml
```

### 3. Monitor, Handle Escalations & Inspect the Leaderboard
```bash
# Live pool & run progress:
clover status --project elan_nextgen_1d

# Variants paused on unverified_pit or exhausted fix rounds:
clover attention --project elan_nextgen_1d
clover approve-pit <run_id> --note "Verified t-1 close public before 14:40 CT"
clover work --project elan_nextgen_1d

# Ranked scorecard with OSR^2, Sharpe, Alpha, Prod Correlation & (k, N) plateau status:
clover leaderboard --project elan_nextgen_1d --sort sharpe

# Cross-agent full-text search (PIT probes, audit traps, build notes) & manual curation / health check:
clover recall "htus_eod"
clover curate --project elan_nextgen_1d
clover doctor
```
