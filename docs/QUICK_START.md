# Clover Quick-Start Guide

Short, copy-paste guide for everyday use of Clover.

---

## 1. First-Time Check & Sign-In

```bash
cd clover
clover doctor
```

If `[auth] agy` shows `NOT SIGNED IN`, sign in interactively (supports Google Cloud / Enterprise SSO over SSH):
```bash
agy logout && agy
```
*(Choose **Use a Google Cloud project**, complete SSO in your local browser, paste the code back, then type `/exit`.)*

---

## 2. Do I Need a `project_spec.yaml`?

* **General coding, debugging, or brainstorming chat → No YAML needed.** Just point `--cwd` at any repo:
  ```bash
  clover workspace --session clover-debug --cwd ~/repos/<repo_name>
  ```
* **Quant research / backtest project (`clover scout`, `clover sweep`, `clover leaderboard`) → Yes, 1 small `project_spec.yaml` per project.**
  * Why: every headless worker and PIT auditor starts with a fresh context window (no chat memory). `project_spec.yaml` is the 1-page contract telling them your target, purge horizon, decision clock, `locked_files`, and `project_id` (which keeps each project's runs and leaderboard separate).
  * **You don't even have to write it by hand**—you can launch without `--spec` and ask Clover to draft it from your notes!

---

## 3. Starting a New Project (Copy-Paste Steps)

### Option A — Copy the template yourself
```bash
# 1. Create a folder for your new project and copy the commented template:
mkdir -p ~/research/<project>
cp templates/project_spec.yaml ~/research/<project>/project_spec.yaml

# 2. Edit ~/research/<project>/project_spec.yaml (fill in project_id, research_dir, target, decision_clock, benchmark)

# 3. Launch in its own named tmux workspace (keeps other projects untouched):
clover workspace --session clover-<project> --spec ~/research/<project>/project_spec.yaml
```

### Option B — Let Clover draft `project_spec.yaml` for you
```bash
# 1. Start a workspace in the new project folder (no --spec yet):
mkdir -p ~/research/<project>
clover workspace --session clover-<project> --cwd ~/research/<project>
```
2. In the left chat pane, tell Clover:
   > *"Read `templates/project_spec.yaml` and my handoff notes at `<path>`, and draft `~/research/<project>/project_spec.yaml` for me."*
3. Once approved, restart that session with `--spec` attached:
   ```bash
   tmux kill-session -t clover-<project>
   clover workspace --session clover-<project> --spec ~/research/<project>/project_spec.yaml --continue
   ```

*(You never need to create a new `clover.yaml`—your `~/.config/clover/clover.yaml` pool/model config is shared across all projects automatically.)*

---

## 4. Juggling Multiple Projects (`clover`, `clover board` & `clover open`)

When working on 2–5 research projects in parallel under `~/research/` (or `research_root` in `clover.yaml`):

```bash
# Open Clover's 0:home command-center tab (bash on left + live project board on right):
clover

# Jump straight to a project's existing tmux tab, or launch it in tab 1, 2, ... (NEVER creates duplicate tabs!):
clover open <project>

# Cleanly close a project's tmux tab when you're done with it (0:home stays open):
clover close <project>

# After 12h Enterprise SSO expiry: log in ONCE and auto-refresh all open project tabs:
clover reauth
```

Each project keeps a short `<research_dir>/STATUS.md` handoff summary (`Phase`, `Last Verified / Audit`, `Waiting on User`, `Next Step`) that Clover updates automatically after milestones so `clover board` always shows where every project stands.

---

## 5. Working Inside Your Workspace (`tmux` & Multiple Chats)

`clover workspace` opens **your Lead Researcher chat on the left** (defaults to Gemini 4 Neon; pass `--provider claude` or `--provider codex` anytime) and **the live agent sidebar (`clover watch`) on the right**.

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
| `tmux attach -t clover-<project>` | Reconnect to your running workspace later |
| `tmux set -g mouse on` | Enable mouse-wheel scrolling and click-to-focus/drag-to-resize panes |

### Scrolling, Multiple Chats & Resuming
* **Scroll in chat**: `PgUp`/`PgDn` (full page), `Shift+↑`/`Shift+↓` (half page), or press **`Esc` twice** on an empty prompt for `agy`'s full-screen transcript viewer (`q` or `Esc` to exit).
* **Branch a chat**: Type **`/fork`** inside `agy` to branch into a parallel conversation keeping prior context, or **`/new`** to start fresh.
* **Exit & resume the exact same chat**: Type `/exit`, then relaunch with `--continue` (or find older IDs via `agy conversations list` and pass `--resume <id>`):
  ```bash
  tmux kill-session -t clover-<project>
  clover workspace --session clover-<project> --spec ~/research/<project>/project_spec.yaml --continue
  ```

---

## 6. Everyday CLI Commands

### Running Scouts & Sweeps
| Command | What It Does |
| :--- | :--- |
| `clover scout --spec ~/research/<project>/project_spec.yaml --angle "..." --out <out.yaml>` | Fan out parallel read-only scouts and export candidate sweep YAML. |
| `clover sweep <sweep.yaml>` | Queue and run all variants through `build → audit → backtest → summarize`. |
| `clover sweep <sweep.yaml> --enqueue-only` | Queue variants into SQLite without blocking your terminal. |
| `nohup clover work --project <project> > work.log 2>&1 &` | Drain queued variants in the background. |

### Monitoring, PIT Approvals & Results
| Command | What It Does |
| :--- | :--- |
| `clover watch --spec ~/research/<project>/project_spec.yaml` | Live-refreshing sidebar (active models, pools, alerts, top 5 leaderboard). |
| `clover status --project <project>` | One-shot summary of runs and pool counts. |
| `clover attention --project <project>` | List variants paused on `unverified_pit` or failed audits. |
| `clover approve-pit <run_id> --note "..."` | Approve an `unverified_pit` assumption so the backtest can proceed. |
| `clover retry <step_id>` | Reopen a failed step after fixing an issue. |
| `clover leaderboard --project <project> --sort sharpe` | Ranked scorecard with `OSR2`, `Sharpe`, `Alpha`, `CorProd`, and `(k, N)` plateau status. |

### Skills, Memory & Health
| Command | What It Does |
| :--- | :--- |
| `clover skills` | Show all loaded rule files and progressive-disclosure skills. |
| `clover skills --lint` | Audit skill health (`last_verified`, size, broken links), memory budget, and audit-trap recurrence. |
| `clover recall "<keywords>"` | Full-text search across past PIT probes, audit traps, and notes. |
| `clover learn "<note>" --project <project>` | Manually log a durable fact or rule for workers and the curator. |
| `clover learnings --project <project>` | List all recorded learnings (`open` vs. `applied`). |
| `clover curate --project <project>` | Distill open learnings into `skills/` and `CLOVER_MEMORY.md` now. |
| `clover doctor` | Check SQLite, `agy`/`claude`/`codex` binaries & auth, and configured mounts. |

---

## 7. Quick Troubleshooting

* **Nothing happened when I typed a message**: Check that the left pane shows an agent prompt (not a bare bash prompt). If you're in bash, run `clover workspace --session clover-<project> --spec ~/research/<project>/project_spec.yaml`.
* **Right sidebar shows `0` active agents**: Normal during interactive planning/chat—the sidebar tracks Clover's SQLite swarm queue (`clover.db`), so pools light up once you kick off `clover scout` or `clover sweep`.
* **Wrong model opened in `tmux`**: Detach (`Ctrl+b d`) and re-run `clover workspace --session clover-<project> --provider <gemini|claude|codex> --spec ~/research/<project>/project_spec.yaml`—Clover automatically swaps the left pane to the requested provider.
* **Enterprise SSO expired (`Authentication expired`)**: Run `agy logout && agy` in a full-width shell (interactive `agy` shows the Enterprise Google Cloud / SSO menu, whereas `agy login --no-browser` defaults to personal OAuth). Already-running OS backtests, Claude, and Codex jobs keep running unaffected; any paused Gemini steps resume via `clover retry <step_id>` + `clover work`.
* **Variant paused in `needs_human`**: Run `clover attention --project <project>` to read the auditor's reason; approve PIT assumptions with `clover approve-pit <run_id> --note "..."` and resume with `clover work`.
