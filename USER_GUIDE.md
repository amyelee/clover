# Clover User Guide

A practical, copy-paste guide for running **Clover** on `141htaaprd5.matcap.net` (`/flashdata/alee/alee/clover`).

---

## 1. How Clover Works (30-Second Overview)

Clover splits your workflow into two parts so you get **interactive planning** *and* **massive parallel execution** without locking into an IDE:

1. **`clover chat` (Your Interactive Lead Researcher)**
   - Works just like an interactive coding/research chat in your terminal.
   - Automatically loads your global rules (`~/.gemini/config/GEMINI.md`), repo `AGENTS.md`, auto-curated `CLOVER_MEMORY.md`, and all your `~/.hermes/skills/` + `clover/skills/` on demand.
   - Use it to brainstorm plans, inspect code/data, evolve skills, and ask it to kick off or summarize large sweeps for you.
2. **`clover scout` / `clover sweep` / `clover work` (Your Multi-Agent Swarm)**
   - Unleashes dozens of headless agents in parallel across isolated folders (`/flashdata/alee/research/<project>/variants/<variant_id>/`—no git worktrees, no file collisions).
   - Every variant automatically goes through:
     `build` *(writes code + smoke check)* $\rightarrow$ `audit` *(fresh session on an independent model checking look-ahead & `14:40 CT` PIT snapshots, auto-looping up to 2 fix rounds)* $\rightarrow$ `backtest` *(throttled OS run under `nice -n 19 ionice -c3`, zero LLM tokens)* $\rightarrow$ `summarize` *(updates the ranked `(k, N)` plateau leaderboard)*.

---

## 2. One-Time Setup on `141htaaprd5.matcap.net`

SSH into `141htaaprd5.matcap.net` and install Clover into its own local `uv` virtual environment:

```bash
ssh alee@141htaaprd5.matcap.net
cd /flashdata/alee/alee/clover

uv venv .venv
source .venv/bin/activate
uv pip install -e .
```

**Optional (recommended):** Symlink `clover` into `~/.local/bin` so you can run `clover` from *any* repo or folder without activating `.venv` first:

```bash
ln -sf /flashdata/alee/alee/clover/.venv/bin/clover ~/.local/bin/clover
```

Run the 2-second health check to confirm SQLite, `claude`, `codex`, `uv`, your `prd3` SSH key, and NFS mounts (`/flashdata`, `/public`, `/htaa`, `/hi`) are all healthy:

```bash
clover doctor
```

---

## 3. Launching Interactive Chat + Live Agent Sidebar (`clover workspace`)

The easiest way to work in Clover on `141htaaprd5.matcap.net` is `clover workspace`—one command opens a 2-pane `tmux` workspace with **`clover chat` on the left** and a **live-refreshing agent/pool/leaderboard sidebar (`clover watch`) on the right** (which also auto-syncs any new skills or memory updates into your live chat every 2 seconds):

```bash
# One-time Gemini CLI sign-in on 141htaaprd5 (if `clover doctor` shows NOT SIGNED IN):
agy login --no-browser

cd /flashdata/alee/alee/clover
# Defaults to Gemini (`--provider gemini`); pass `--provider claude` or `--provider codex` anytime:
clover workspace --spec /flashdata/alee/alee/clover/examples/elan_nextgen_1d_spec.yaml
```

*(If you already have a `tmux` window open, running `clover workspace --spec ...` inside it splits the right-hand sidebar automatically and starts `clover chat` in your left pane.)*

### Start chat-only (`clover chat`) if you prefer a single pane
```bash
# 1. Open (or reattach to) a tmux session named "clover":
tmux new -A -s clover

# 2. Launch interactive Lead Researcher chat attached to your project spec:
cd /flashdata/alee/alee/clover
clover chat --spec /flashdata/alee/alee/clover/examples/elan_nextgen_1d_spec.yaml
```

### Useful `clover chat` variations
```bash
# Resume your most recent conversation (live-reloads any newly added skills/rules!):
clover chat --spec /flashdata/alee/alee/clover/examples/elan_nextgen_1d_spec.yaml --continue

# Pick from earlier conversations interactively:
clover chat --spec /flashdata/alee/alee/clover/examples/elan_nextgen_1d_spec.yaml --resume

# Start in a specific repository (e.g., onepipeline or htaaelan) so its AGENTS.md loads too:
clover chat --cwd /flashdata/alee/git3/onepipeline --spec /flashdata/alee/alee/clover/examples/elan_nextgen_1d_spec.yaml

# Use Codex interactively instead of Claude, or pick a specific model:
clover chat --provider codex --spec /flashdata/alee/alee/clover/examples/elan_nextgen_1d_spec.yaml
clover chat --model opus --spec /flashdata/alee/alee/clover/examples/elan_nextgen_1d_spec.yaml
```

> **Quick `tmux` cheatsheet:**
> - Detach (leave it running in background): press `Ctrl+b`, release, then press `d`
> - Reconnect later from anywhere: `tmux attach -t clover`

### What you can say inside `clover chat`
You don't have to memorize CLI flags—inside `clover chat`, you can just talk naturally:
- *"Read `new_1d_etf_model_plan.md` and let's finalize Phase 0 before writing any code."*
- *"Scout 6 angles across `raw_data_catalog.csv` and `/public/onepipeline` for pre-14:40 CT volatility and option-skew features."*
- *"Create a Wave 1 sweep YAML with 15 variants (including window neighbors for plateau checks) and launch it in the background."*
- *"Check `clover status`, `clover attention`, and show me the current `clover leaderboard`."*

---

## 4. Running Parallel Scouts & Sweeps Directly from the CLI

You (or your `clover chat` Operator) can also run swarms directly from any terminal on `141htaaprd5.matcap.net`.

### Step A — Fan out parallel literature & data-catalog scouts
Spawns up to 12 read-only `scout` agents at once and writes a ready-to-edit sweep YAML:

```bash
cd /flashdata/alee/alee/clover

clover --config examples/clover.yaml scout \
  --spec examples/elan_nextgen_1d_spec.yaml \
  --angle "Intraday upside vs downside semi-variance & VRP strictly before 14:40 CT" \
  --angle "SpiderRock & CBOE option skew / put-call term structure in /public/onepipeline" \
  --angle "Overnight vs pre-14:40 intraday return tug-of-war conditioned on VIX/VVIX" \
  --angle "Credit & macro regime conditioning series in raw_data_catalog.csv (PIT verified)" \
  --out /flashdata/alee/research/elan_nextgen_1d/campaigns/wave1_candidates.yaml
```

### Step B — Launch a multi-agent hypothesis sweep
Review/edit `wave1_candidates.yaml` (or write your own like `examples/sample_sweep.yaml`), then launch:

**Option 1 — Run in the foreground (watch until all variants finish):**
```bash
clover --config examples/clover.yaml sweep \
  /flashdata/alee/research/elan_nextgen_1d/campaigns/wave1_candidates.yaml
```

**Option 2 — Enqueue & run in the background (recommended for big 20–50 variant sweeps):**
```bash
# 1. Queue all variants into SQLite:
clover --config examples/clover.yaml sweep \
  /flashdata/alee/research/elan_nextgen_1d/campaigns/wave1_candidates.yaml \
  --enqueue-only

# 2. Start detached worker pools in the background:
mkdir -p /flashdata/alee/research/elan_nextgen_1d/logs
nohup clover --config examples/clover.yaml work --project elan_nextgen_1d \
  > /flashdata/alee/research/elan_nextgen_1d/logs/worker.log 2>&1 &
```

---

## 5. Monitoring, Handling PIT Escalations & Viewing Results

While a sweep is running (or after it finishes), use these four commands:

### 1. Live queue & pool progress
```bash
clover status --project elan_nextgen_1d
```
Shows how many runs are active/done/paused and how many agents are currently working in `scout`, `build`, `audit`, `py-backtest`, `r-backtest`, and `summarize`.

### 2. Check items waiting for your decision (`needs_human`)
```bash
clover attention --project elan_nextgen_1d
```
Variants stop here **before** running a backtest if:
- `audit` returned `unverified_pit` (e.g., no historical intraday snapshot exists to prove pre-14:40 CT arrival, so Clover asks you instead of guessing),
- A variant still had audit issues after 2 automatic fix rounds, or
- A step tried to touch a `locked_files` engine file.

If you review an `unverified_pit` item and decide the assumption is acceptable:
```bash
clover approve-pit <run_id> --note "t-1 close is public before 14:40 CT; approved for research"
clover --config examples/clover.yaml work --project elan_nextgen_1d
```
Or to retry a transient step failure:
```bash
clover retry <step_id>
clover --config examples/clover.yaml work --project elan_nextgen_1d
```

### 3. View the ranked experiment leaderboard
```bash
clover leaderboard --project elan_nextgen_1d --sort sharpe
# Or sort by OOS R^2 or annualized alpha:
clover leaderboard --project elan_nextgen_1d --sort osr2
```
Displays every valid trial's `OSR2`, `Sharpe`, `Alpha`, `CorProd` (correlation with production `elan_v2`), and **multiple-testing / plateau status**:
- `(k=4, N=18) plateau: 3 of 4 beat baseline` $\rightarrow$ consistent signal across neighboring parameter choices.
- `(k=4, N=18) isolated spike (1 of 4 beat baseline)` $\rightarrow$ likely parameter noise / overfitting warning.

---

## 6. Skills, Memory & Cross-Agent Knowledge Commands

Clover automatically captures empirical PIT probes and audit traps during sweeps and curates them into skills and memory once $\ge 3$ learnings accumulate. You can also inspect or trigger them anytime:

| Command | What It Does |
| :--- | :--- |
| `clover skills` | Lists active rule files (`GEMINI.md`, `CLOVER_MEMORY.md`, repo `AGENTS.md`) and all progressive-disclosure skills (`~/.hermes/skills/*` + `clover/skills/*`). |
| `clover recall "htus_eod"` | Instant full-text search (SQLite FTS5) across all past runs, PIT measurements, audit traps, and notes. |
| `clover learn "IAP is unrevised 15:00 VIX bar" --project elan_nextgen_1d` | Manually log a durable project note for workers and the curator. |
| `clover learnings --project elan_nextgen_1d` | List recorded learnings (`open` vs. `closed`/`applied`). |
| `clover curate --project elan_nextgen_1d` | Run the skill & memory curator immediately (writes/patches `clover/skills/*/SKILL.md` and `memory/CLOVER_MEMORY.md`, with backups in `~/.local/share/clover/curator_backups/`). |

---

## 7. Tuning Concurrency & Models (`examples/clover.yaml`)

Edit `/flashdata/alee/alee/clover/examples/clover.yaml` to dial up or down how many agents run at once or swap models:

- **`pools.scout.concurrency`** (default `12`): Safe to set to `15–20` since scouts are read-only I/O.
- **`pools.build.concurrency` / `pools.audit.concurrency`** (default `8`): Controls simultaneous variant coders and cross-model reviewers (`claude` for `build`, `codex` for `audit` by default).
- **`pools.py-backtest.concurrency`** (default `4`): Keep modest (`2–6`) on `141htaaprd5` so CPU/RAM/disk stay polite alongside `nice -n 19 ionice -c3`.
- **`pools.r-backtest.concurrency`** (default `2`): Automatically leaves headroom on `141htaaprd3` (total R renders $\le 3$) and pauses during `00:00–08:33 CT` while `htus_morning.csv` updates.

---

## 8. Where Everything Lives on Disk

| Path | Purpose |
| :--- | :--- |
| `/flashdata/alee/alee/clover/` | Clover source code, `prompts/`, `skills/`, `memory/CLOVER_MEMORY.md`, `examples/` |
| `~/.local/share/clover/clover.db` | Local `ext4` SQLite WAL database (queue, DAG edges, FTS5 search index, leases) |
| `~/.local/share/clover/curator_ledger.jsonl` | Audit log (`before`/`after` SHA-256) + `curator_backups/` for every auto-curated skill edit |
| `/flashdata/alee/research/<project>/variants/<id>/` | Each variant's isolated code, `logs/`, and backtest output artifacts |
| `/flashdata/alee/agent/clover_experiment_ledger.jsonl` | Append-only experiment scorecard ledger across all projects |
