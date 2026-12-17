# Clover Quick-Start Guide

Short command reference for running Clover.

---

## 1. First-Time Check & Sign-In

```bash
cd clover
clover doctor
```

If `[auth] agy` shows `NOT SIGNED IN`, run `clover workspace` (below) or `agy login --no-browser` to sign in (supports Google Cloud / Enterprise SSO over SSH).

---

## 2. Launch Your Workspace (Chat + Live Sidebar)

```bash
clover workspace --spec examples/equity_timing_spec.yaml
```

* **Left pane**: Interactive Lead Researcher chat (defaults to **Gemini 4 Neon (High)**).
* **Right pane**: Live sidebar (`clover watch`) showing active agents/models, PIT alerts, leaderboard, and auto-sync status.

Switch interactive chat provider anytime:
```bash
clover workspace --provider claude --spec examples/equity_timing_spec.yaml   # Claude Opus
clover workspace --provider codex  --spec examples/equity_timing_spec.yaml   # Codex
clover workspace --continue        --spec examples/equity_timing_spec.yaml   # Resume last chat
```
*(Inside Gemini `agy` chat, type `/model` anytime to switch models.)*

### Useful `tmux` Shortcuts
| Keys | Action |
| :--- | :--- |
| `Ctrl+b` then `z` | **Hide / show the right sidebar** (zooms the active pane full-screen; press again to restore split) |
| `Ctrl+b` then `←` / `→` | Switch cursor between left chat and right sidebar |
| `Ctrl+b` then hold `Ctrl+←` / `Ctrl+→` | Resize the left/right panel width |
| `Ctrl+b` then `c` | Open a new `tmux` tab (great for a second independent chat) |
| `Ctrl+b` then `0` / `1` / `2` (or `n` / `p`) | Switch between `tmux` tabs |
| `Ctrl+b` then `[` (press `q` to exit) | Scroll up/down inside any pane (or use `PgUp`/`PgDn` directly in `agy`) |
| `Ctrl+b` then `d` | Detach safely (everything keeps running in the background) |
| `Ctrl+b` then `x` then `y` | Close the currently active pane |
| `tmux attach -t clover` | Reconnect to your running workspace later |
| `tmux set -g mouse on` | Enable mouse-wheel scrolling and click-to-focus/drag-to-resize panes |

---

## 3. What You Can Say in Chat

You don't need to run sweep commands by hand—just talk naturally in the left pane:
* *"Read `~/research/spy_timing_1d/plans/model_plan.md` and let's finalize Phase 0."*
* *"Scout 4 feature angles across our data catalog for pre-close volatility and option skew."*
* *"Launch a sweep with 8 variants (half Opus, half Neon) in the background and summarize the leaderboard when done."*

---

## 4. Helpful CLI Commands

### Running Scouts & Sweeps
| Command | What It Does |
| :--- | :--- |
| `clover --config examples/clover.yaml scout --spec <spec.yaml> --angle "..." --out <out.yaml>` | Fan out parallel read-only scouts and export candidate sweep YAML. |
| `clover --config examples/clover.yaml sweep <sweep.yaml>` | Queue and run all variants through `build → audit → backtest → summarize`. |
| `clover --config examples/clover.yaml sweep <sweep.yaml> --enqueue-only` | Queue variants into SQLite without blocking your terminal. |
| `nohup clover --config examples/clover.yaml work --project <id> > work.log 2>&1 &` | Drain queued variants in the background. |

### Monitoring, PIT Approvals & Results
| Command | What It Does |
| :--- | :--- |
| `clover watch --spec <spec.yaml>` | Live-refreshing sidebar (active models, pools, alerts, top 5 leaderboard). |
| `clover status --project <id>` | One-shot summary of runs and pool counts. |
| `clover attention --project <id>` | List variants paused on `unverified_pit` or failed audits. |
| `clover approve-pit <run_id> --note "..."` | Approve an `unverified_pit` assumption so the backtest can proceed. |
| `clover retry <step_id>` | Reopen a failed step after fixing an issue. |
| `clover leaderboard --project <id> --sort sharpe` | Ranked scorecard with `OSR2`, `Sharpe`, `Alpha`, `CorProd`, and `(k, N)` plateau status. |

### Skills, Memory & Health
| Command | What It Does |
| :--- | :--- |
| `clover skills` | Show all loaded rule files and progressive-disclosure skills. |
| `clover skills --lint` | Audit skill health (`last_verified`, size, broken links), memory budget, and audit-trap recurrence. |
| `clover recall "<keywords>"` | Full-text search across past PIT probes, audit traps, and notes. |
| `clover learn "<note>" --project <id>` | Manually log a durable fact or rule for workers and the curator. |
| `clover learnings --project <id>` | List all recorded learnings (`open` vs. `applied`). |
| `clover curate --project <id>` | Distill open learnings into `clover/skills/` and `CLOVER_MEMORY.md` now. |
| `clover doctor` | Check SQLite, `agy`/`claude`/`codex` binaries & auth, and configured mounts. |

---

## 5. Starting a Different Project & Running Multiple Chats

### Start a new project
1. Copy `examples/equity_timing_spec.yaml` into a new folder (e.g., `~/research/<new_project>/project_spec.yaml`) and update `project_id`, `research_dir`, `target`, `decision_clock`, and `benchmark`.
2. Launch it in its own named `tmux` session so it runs side-by-side with your other projects:
   ```bash
   clover workspace --session clover-<new_project> --spec ~/research/<new_project>/project_spec.yaml
   ```
   *(All projects safely share `clover.db` and the experiment ledger—everything is isolated by `project_id`.)*

### Run multiple chats at once
* **Quick second tab in the same workspace**: Press **`Ctrl+b` then `c`**, run `clover chat --cwd <repo>` (or `--spec <spec.yaml>`), and switch tabs with **`Ctrl+b` then `0`/`1`/`2`**.
* **Branch an existing chat**: Type **`/fork`** inside `agy` to branch into a parallel thread keeping prior context, or **`/new`** to start fresh.
* **Exit & resume the exact same chat**: Type `/exit`, then restart with `--continue` (or find older IDs via `agy conversations list` and pass `--resume <id>`):
  ```bash
  tmux kill-session -t clover && clover workspace --spec <spec.yaml> --continue
  ```

### Scrolling inside chat
* **`PgUp` / `PgDn`** (full page) or **`Shift+↑` / `Shift+↓`** (half page) directly in `agy`.
* **Press `Esc` twice** on an empty prompt for `agy`'s full-screen transcript viewer (`q` or `Esc` to exit).
* **`Ctrl+b` then `[`** for `tmux` scrollback (`q` to return to typing).

---

## 6. Quick Troubleshooting

* **Nothing happened when I typed a message**: Check that the left pane shows an agent prompt (not a bare bash prompt). If you're in bash, run `clover workspace --spec ...`.
* **Right sidebar shows `0` active agents**: Normal during interactive planning/chat—the sidebar tracks Clover's SQLite swarm queue (`clover.db`), so pools light up once you kick off `clover scout` or `clover sweep`.
* **Wrong model opened in `tmux`**: Detach (`Ctrl+b d`) and re-run `clover workspace --provider <gemini|claude|codex> --spec ...`—Clover automatically swaps the left pane to the requested provider.
* **Enterprise SSO expired (`Authentication expired`)**: Run `agy logout && agy` in a full-width shell (interactive `agy` shows the Enterprise Google Cloud / SSO menu, whereas `agy login --no-browser` defaults to personal OAuth). Already-running OS backtests, Claude, and Codex jobs keep running unaffected; any paused Gemini steps resume via `clover retry <step_id>` + `clover work`.
* **Variant paused in `needs_human`**: Run `clover attention --project <id>` to read the auditor's reason; approve PIT assumptions with `clover approve-pit <run_id> --note "..."` and resume with `clover work`.
