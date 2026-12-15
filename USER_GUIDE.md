# Clover User Guide

A practical, copy-paste guide for running **Clover** on Linux workstations or research servers.

---

## 1. How Clover Works (30-Second Overview)

Clover splits your workflow into two parts so you get **interactive planning** *and* **massive parallel execution** without locking into an IDE:

1. **`clover workspace` / `clover chat` (Your Interactive Lead Researcher)**
   - Opens a 2-pane `tmux` workspace: interactive chat on the left (defaulting to Gemini via `agy`, or `--provider claude` / `codex`) and a live agent/leaderboard sidebar (`clover watch`) on the right.
   - Automatically loads global rules (`~/.gemini/config/GEMINI.md`), repo `AGENTS.md`, auto-curated `CLOVER_MEMORY.md`, and progressive-disclosure skills on demand.
2. **`clover scout` / `clover sweep` / `clover work` (Your Multi-Agent Swarm)**
   - Runs parallel headless agents across isolated folders (`<research_dir>/variants/<variant_id>/`—no git worktrees, no file collisions).
   - Every variant automatically goes through:
     `build` *(writes code + smoke check)* $\rightarrow$ `audit` *(fresh session on an independent model checking look-ahead & point-in-time snapshots, auto-looping up to 2 fix rounds)* $\rightarrow$ `backtest` *(throttled OS run under `nice -n 19 ionice -c3`, zero LLM tokens)* $\rightarrow$ `summarize` *(updates the ranked `(k, N)` plateau leaderboard)*.

---

## 2. One-Time Setup

```bash
cd clover
uv venv .venv
source .venv/bin/activate
uv pip install -e .
```

**Optional (recommended):** Symlink `clover` into `~/.local/bin` so you can run `clover` from any repo without activating `.venv`:
```bash
ln -sf "$(pwd)/.venv/bin/clover" ~/.local/bin/clover
```

**Optional local overrides (`~/.config/clover/clover.yaml`):** Place machine-specific settings (protected read-only paths, custom `ledger_path`, `extra_add_dirs`, or `doctor` mount/SSH checks) in `~/.config/clover/clover.yaml`—Clover merges it automatically while keeping your git checkout 100% portable.

Run the health check to verify SQLite, `agy`, `claude`, `codex`, `uv`, and any configured mounts:
```bash
clover doctor
```

---

## 3. Launching Interactive Chat + Live Agent Sidebar (`clover workspace`)

The easiest way to work in Clover is `clover workspace`—one command opens a 2-pane `tmux` workspace with **`clover chat` on the left** and **`clover watch` on the right** (which also auto-syncs any new skills or memory updates into your live chat every 2 seconds):

```bash
# One-time Gemini CLI sign-in (if `clover doctor` shows NOT SIGNED IN):
agy login --no-browser

# Launch Gemini chat + live sidebar (or pass --provider claude / --provider codex):
clover workspace --spec examples/equity_timing_spec.yaml
```

*(If you already have a `tmux` window open, running `clover workspace --spec ...` inside it splits the right-hand sidebar automatically and starts `clover chat` in your left pane.)*

### Useful variations
```bash
# Resume your most recent conversation:
clover workspace --spec examples/equity_timing_spec.yaml --continue

# Start in a specific repository so its AGENTS.md loads too:
clover workspace --cwd ~/repos/my-pipeline --spec examples/equity_timing_spec.yaml

# Switch providers or models:
clover workspace --provider claude --model opus --spec examples/equity_timing_spec.yaml
clover workspace --provider codex --spec examples/equity_timing_spec.yaml
```

> **Quick `tmux` cheatsheet:**
> - Detach (leave running in background): `Ctrl+b`, release, then `d`
> - Zoom/unzoom active pane full-screen: `Ctrl+b`, release, then `z`
> - Reconnect later: `tmux attach -t clover`

---

## 4. Running Parallel Scouts & Sweeps Directly from the CLI

### Step A — Fan out parallel literature & data-catalog scouts
```bash
clover --config examples/clover.yaml scout \
  --spec examples/equity_timing_spec.yaml \
  --angle "Intraday upside vs downside semi-variance & VRP strictly before decision clock" \
  --angle "Option skew / put-call term structure predictors" \
  --angle "Overnight vs pre-close intraday return split conditioned on volatility regime" \
  --angle "Credit & macro regime conditioning series (PIT verified)" \
  --out ~/research/spy_timing_1d/campaigns/wave1_candidates.yaml
```

### Step B — Launch a multi-agent hypothesis sweep
**Foreground:**
```bash
clover --config examples/clover.yaml sweep ~/research/spy_timing_1d/campaigns/wave1_candidates.yaml
```

**Background (recommended for 20–50 variant sweeps):**
```bash
clover --config examples/clover.yaml sweep \
  ~/research/spy_timing_1d/campaigns/wave1_candidates.yaml \
  --enqueue-only

mkdir -p ~/research/spy_timing_1d/logs
nohup clover --config examples/clover.yaml work --project spy_timing_1d \
  > ~/research/spy_timing_1d/logs/worker.log 2>&1 &
```

---

## 5. Monitoring, Handling PIT Escalations & Viewing Results

```bash
clover status --project spy_timing_1d
clover attention --project spy_timing_1d
clover approve-pit <run_id> --note "t-1 close is public before decision clock; approved for research"
clover retry <step_id>
clover leaderboard --project spy_timing_1d --sort sharpe
```

The leaderboard shows every valid trial's `OSR2`, `Sharpe`, `Alpha`, `CorProd`, and **multiple-testing / plateau status**:
- `(k=4, N=18) plateau: 3 of 4 beat baseline` $\rightarrow$ consistent signal across neighboring parameter choices.
- `(k=4, N=18) isolated spike (1 of 4 beat baseline)` $\rightarrow$ likely parameter noise / overfitting warning.

---

## 6. Skills, Memory & Cross-Agent Knowledge Commands

| Command | What It Does |
| :--- | :--- |
| `clover skills` | Lists active rule files (`GEMINI.md`, `CLOVER_MEMORY.md`, repo `AGENTS.md`) and all progressive-disclosure skills. |
| `clover recall "release lag"` | Full-text search (SQLite FTS5) across past runs, PIT probes, audit traps, and notes. |
| `clover learn "<note>" --project spy_timing_1d` | Manually log a durable project note for workers and the curator. |
| `clover learnings --project spy_timing_1d` | List recorded learnings (`open` vs. `applied`). |
| `clover curate --project spy_timing_1d` | Run the skill & memory curator immediately (backups saved in `~/.local/share/clover/curator_backups/`). |

---

## 7. Tuning Concurrency & Models (`examples/clover.yaml`)

- **`pools.scout.concurrency`** (default `12`): Read-only discovery fan-out (`gemini-fast`).
- **`pools.build.concurrency`** (default `8`): Parallel isolated builders alternating `claude-deep` (Opus) and `gemini-deep` (Neon), or set `agent:` per variant in sweep YAML.
- **`pools.audit.concurrency`** (default `8`): Cross-vendor PIT & look-ahead review (`codex-audit`).
- **`pools.py-backtest.concurrency`** (default `4`): Local OS execution under `nice -n 19 ionice -c3`.
- **`pools.r-backtest.concurrency`** (default `2`): Optional throttled remote SSH worker pool with configurable blackout-window deferral.
