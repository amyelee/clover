# Clover 🍀

**A standalone, multi-model AI orchestration harness and `tmux` control plane for rigorous quantitative research and backtesting.**

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](#quick-start)
[![Core](https://img.shields.io/badge/core-stdlib%20%2B%20SQLite%20WAL%20%2B%20PyYAML-green.svg)](#architecture)
[![Providers](https://img.shields.io/badge/models-Gemini%20%C2%B7%20Claude%20%C2%B7%20Codex-purple.svg)](docs/HOW_CLOVER_WORKS.md)
[![Tests](https://img.shields.io/badge/tests-9%20end--to--end%20passing-brightgreen.svg)](#testing)

Clover orchestrates **Gemini**, **Claude**, and **Codex** across parallel quant research projects—enforcing **cross-vendor point-in-time (PIT) auditing**, **immutable `(k, N)` multiple-testing ledgers**, **zero-token OS backtest pools**, and **closed-loop self-curating skills**—all with a minimalist pure-Python core and zero IDE lock-in.

> **Documentation:**
> - [**How Clover Works**](docs/HOW_CLOVER_WORKS.md) — system architecture, cross-vendor model routing (with academic citations), closed-loop skill curation, and plain-English glossary.
> - [**Quick-Start Guide**](docs/QUICK_START.md) — copy-paste setup for new projects, multi-project `tmux` workflows, and everyday CLI commands.
> - [**Project Spec Template**](templates/project_spec.yaml) — commented contract for targets, decision clocks, locked engine files, and benchmark metrics.
> - [**Full User Guide**](USER_GUIDE.md) — deeper configuration reference and tuning notes.

---

## Why Clover Exists

Standard AI coding assistants break down on serious quantitative research in four predictable ways:

| Quant Research Failure Mode | How Clover Solves It |
| :--- | :--- |
| **Self-review blind spots & look-ahead bias** | **Cross-vendor PIT audit gate:** a builder (Gemini / Claude) can never certify its own code. Every variant and interactive change is audited in a fresh, read-only session by a disjoint model family (Codex) with SHA-256 locked-file checks and pre/post `git status` tamper guards. |
| **Silent p-hacking & cherry-picking** | **Append-only `(k, N)` experiment ledger:** every completed backtest appends under `flock` to an immutable JSONL ledger tracking family trial count (`k`), project trial count (`N`), incumbent correlation, and parameter-plateau consistency. |
| **Burning LLM tokens while backtests run** | **Decoupled OS backtest pools:** Python and R backtests execute as pure detached OS processes (`nice -n 19 ionice -c3`, `setsid`) with configurable vendor data-refresh blackout windows—burning zero LLM tokens during compute. |
| **Terminal chaos across parallel projects** | **Multi-project `tmux` control plane:** a permanent `0:home` dashboard (`clover board`), tab-safe `clover open <project>` (never creates duplicate tabs or loses conversation IDs), `STATUS.md` handoff contracts, and 3-pane project workspaces. |

---

## Multi-Project `tmux` Control Plane

Running `clover` launches **`0:home`**—a live command center with a `bash` shell on the left and a real-time cross-project board + cheat-sheet on the right:

```text
┌─ HOME | bash (~/research) ───────────────┬─ CLOVER PROJECT BOARD (live every 2s) ──────────────────┐
│                                          │ Project           Tab       State   Audits  Next Step   │
│ $ clover open spy_timing_1d              │ ─────────────────────────────────────────────────────── │
│ $ clover close vol_surface_study         │ spy_timing_1d     clover:1  OPEN    6ok/0b  Phase 3..   │
│ $ clover reauth                          │ overnight_split   clover:2  OPEN    4ok/1b  WAIT: lag.. │
│ $ █                                      │ intraday_5min     clover:3  RUNNING 8ok/0b  Stage-2..   │
│                                          │ vol_surface_study -         closed  2ok/0b  Phase 1..   │
│                                          │ ─────────────────────────────────────────────────────── │
│                                          │ [QUICK COMMANDS] clover open | close | reauth | curate  │
└──────────────────────────────────────────┴─────────────────────────────────────────────────────────┘
[clover]  0:home*   1:spy_timing_1d   2:overnight_split   3:intraday_5min
```

Each project tab (`clover open <project>`) opens a labeled **3-pane workspace**:
- **Left pane:** Lead Researcher chat (`CLOVER | <project> (gemini)`), strictly scoped to that project's `project_spec.yaml` and `STATUS.md`.
- **Top-right pane (68 cols):** Live `clover watch` sidebar showing active model pools, PIT alerts, top leaderboard rows, and open learnings.
- **Bottom-right pane:** Project-scoped `bash` shell (`SHELL | <project>`) starting in `<research_dir>` with `CLOVER_PROJECT` pre-exported so `clover status`, `clover attention`, and `clover leaderboard` work with zero extra flags.

---

## Architecture

```mermaid
flowchart LR
    U["Researcher\n(0:home + 3-Pane Project Tabs)"] --> Chat["Lead Chat\n(Gemini 4 Neon)"]
    Chat -->|"clover scout / sweep / audit"| DB[("SQLite WAL Queue\nclover.db")]
    DB --> P1["scout pool\nGemini Flash\n(read-only fan-out)"]
    DB --> P2["build pool\nClaude Opus / Gemini\n(isolated variants/)"]
    P2 --> P3["audit pool\nCodex (GPT-6.3 Astra)\n(fresh read-only PIT gate)"]
    P3 -->|"FAIL: auto fix-loop (<=2x)"| P2
    P3 -->|"UNVERIFIED_PIT"| H["Human Escalation\nclover attention"]
    P3 -->|"PASS + SHA-256 & git-clean"| P4["py-backtest / r-backtest\nPure OS (nice -n 19)\n0 LLM tokens"]
    P4 --> P5["summarize & curate\nJSONL (k, N) Ledger\nSkills & Memory Auto-Git"]
```

### Core Engineering Highlights

1. **Crash-Safe SQLite WAL Ticket DAG (`clover/store.py`, `clover/orchestrator.py`)**
   - Persists campaigns, runs, steps, dependencies, and FTS5-indexed learnings in local `ext4` SQLite WAL with atomic pool claiming and expired-lease recovery—surviving `Ctrl-C`, SSH drops, or server restarts.
2. **Adversarial Cross-Vendor Audit Gate (`clover audit` & `audit` pool)**
   - Enforces strict JSON-schema structured output (`verdict`, `blocking`, `cleanup`, `pit_measurements`)—the controller rejects any `pass` on `data_changed=True` that lacks measured PIT evidence.
   - Protects locked engine files with pre/post **SHA-256 hashing** and protects `<research_dir>` with pre/post **`git status --porcelain` read-only guards**.
   - Supports both automated sweep loops (`build → audit → backtest → summarize`) and 1-command standalone audits (`clover audit --spec ... --paths ...`) for interactive work.
3. **Per-Variant Workspace Isolation (Zero Git Worktrees)**
   - Every candidate runs inside `<research_dir>/variants/<variant_id>/`, allowing 10–50 builders and auditors to execute concurrently with zero file collisions or merge conflicts.
4. **Closed-Loop Self-Curating Skills & Memory (`clover/curator.py`, `clover/context.py`)**
   - Every audit automatically logs verified PIT findings and traps as searchable `learn` tickets (`clover recall "<query>"`).
   - `clover curate` distills open learnings into modular `SKILL.md` / `references/*.md` files via fence-aware section patching, enforces a **25% shrinkage guard** (staging oversized deletions for human review), stamps `last_verified` dates, caps `CLOVER_MEMORY.md` at 4,000 chars, and auto-commits changes to a local Git knowledge repo.
   - `clover skills --lint` audits staleness, broken links, memory budget, and audit-trap recurrence rates across experiments.
5. **Minimalist, Zero-Framework Python Core**
   - Built with Python 3.10+ stdlib (`asyncio`, `sqlite3`, `subprocess`, `fcntl`, `hashlib`) + `PyYAML`—easy to inspect, debug, and extend without heavyweight agent frameworks.

---

## Quick Start

### 1. Install
```bash
git clone https://github.com/amyelee/clover.git
cd clover
uv venv .venv && source .venv/bin/activate
uv pip install -e .
clover doctor
```

*(Optional machine-specific settings—like `research_root`, `ledger_path`, `extra_add_dirs`, `protected_paths`, and custom `agents`/`pools`—live outside git in `~/.config/clover/clover.yaml` and are auto-merged at startup.)*

### 2. Create a Project Spec & Launch Clover
```bash
# Copy the commented project contract template into your project folder:
mkdir -p ~/research/my_strategy
cp templates/project_spec.yaml ~/research/my_strategy/project_spec.yaml
# Edit project_id, research_dir, target, decision_clock, and benchmark

# Open Clover's 0:home command center (bash + live multi-project board):
clover

# Jump to a project tab (or launch it cleanly—never duplicates):
clover open my_strategy
```

### 3. Run Scouts, Audits, Sweeps & Leaderboards
```bash
# Parallel read-only scouting across literature & data catalogs:
clover scout --spec ~/research/my_strategy/project_spec.yaml \
  --angle "Intraday signed jump & semi-variance predictors" \
  --angle "Option skew term-structure conditioning" \
  --out ~/research/my_strategy/campaigns/wave1.yaml

# Standalone cross-vendor PIT & look-ahead audit on interactive code (`--panel` runs Codex + Gemini Carbon in parallel):
clover audit --panel --spec ~/research/my_strategy/project_spec.yaml --paths engine/ features/

# Multi-variant sweep (build -> audit -> backtest -> summarize):
clover sweep examples/sample_sweep.yaml

# Monitor progress, approve PIT escalations, inspect leaderboard, curate learnings:
clover status
clover attention
clover approve-pit <run_id> --note "Verified t-1 close available before decision clock"
clover leaderboard --project my_strategy --sort sharpe
clover curate --project my_strategy
clover skills --lint
```

---

## Repository Map

| Path | Responsibility |
| :--- | :--- |
| `clover/cli.py` | CLI entrypoints (`home`, `board`, `open`, `close`, `reauth`, `workspace`, `chat`, `watch`, `audit`, `scout`, `sweep`, `work`, `leaderboard`, `curate`, `skills`, `doctor`) |
| `clover/orchestrator.py` | Async multi-pool scheduler, DAG transitions, SHA-256 & git-dirty tamper guards, standalone audit & sweep execution |
| `clover/board.py` | Cross-project discovery, `STATUS.md` handoff parser, tmux window matcher, and project-pinned `agy` conversation resume |
| `clover/runners.py` | CLI adapters (`agy`/Gemini, `claude`, `codex`), strict read-only tool policies, and detached zero-token OS backtest executors |
| `clover/store.py` | SQLite WAL ticket DAG, atomic pool claiming, lease recovery, and FTS5 full-text recall |
| `clover/schemas.py` | Strict JSON schemas & controller-side validation (blocks unmeasured PIT `pass` verdicts) |
| `clover/curator.py` | Fence-aware `SKILL.md` section patching, 25% shrinkage guard, `CLOVER_MEMORY.md` budgeting, local Git auto-commits, and skill linter |
| `clover/context.py` | Dynamic rule discovery, progressive-disclosure skill indexing, and live prompt refresh |
| `clover/ledger.py` | `flock`-guarded append-only JSONL experiment ledger with `(k, N)` trial counts and plateau checks |
| `prompts/` | Role prompts for `operator`, `scout`, `build`, `audit`, `summarize`, and `curate` |
| `templates/` | Copy-ready `project_spec.yaml` and `STATUS.md` templates |
| `tests/test_clover.py` | End-to-end test suite (mock LLM + real SQLite, Git, schema, tamper-guard, and board subprocess tests) |

---

## Testing

All tests run locally with zero external API calls or production side effects:

```bash
python -m unittest discover -s tests -v
```
