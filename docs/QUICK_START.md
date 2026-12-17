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
| `Ctrl+b` then `d` | Detach (keeps Clover running in the background) |
| `Ctrl+b` then `z` | Zoom/unzoom active pane full-screen (great for copying long links/text) |
| `Ctrl+b` then `←` / `→` | Switch cursor between left chat and right sidebar |
| `tmux attach -t clover` | Reconnect to your running workspace later |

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

## 5. Quick Troubleshooting

* **Nothing happened when I typed a message**: Check that the left pane shows an agent prompt (not a bare bash prompt). If you're in bash, run `clover workspace --spec ...`.
* **Wrong model opened in `tmux`**: Detach (`Ctrl+b d`) and re-run `clover workspace --provider <gemini|claude|codex> --spec ...`—Clover automatically swaps the left pane to the requested provider.
* **Variant paused in `needs_human`**: Run `clover attention --project <id>` to read the auditor's reason; approve PIT assumptions with `clover approve-pit <run_id> --note "..."` and resume with `clover work`.
