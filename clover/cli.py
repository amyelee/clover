"""Command-line interface for Clover (`clover`)."""

from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from clover.board import (
    discover_projects,
    find_latest_agy_conversation,
    format_board,
    is_placeholder_id,
    list_tmux_windows,
    match_project_windows,
    resolve_project,
    window_has_live_chat,
)
from clover.context import (
    CLOVER_ROOT,
    _clean_path,
    discover_context,
    refresh_rendered_prompts,
    render_system_bundle,
    write_operator_prompt,
)
from clover.curator import lint_skills_and_loop
from clover.doctor import run_doctor
from clover.ledger import DEFAULT_LEDGER_PATH, read_ledger
from clover.orchestrator import (
    Orchestrator,
    format_leaderboard,
    load_clover_config,
    load_project_spec,
)
from clover.runners import _augmented_env
from clover.store import DEFAULT_DB_PATH, Store, now_ms

CT = ZoneInfo("America/Chicago")


def format_watch_frame(
    *,
    store: Store,
    cfg: dict[str, Any],
    cwd: Path,
    project: str | None = None,
    ledger_path: str = DEFAULT_LEDGER_PATH,
    last_sync_at: str | None = None,
) -> str:
    """Render a compact live sidebar snapshot for `clover watch`."""
    now_str = datetime.datetime.now(CT).strftime("%H:%M:%S CT")
    ctx = discover_context(cwd, cfg.get("context"))
    mem_path = Path(
        (cfg.get("curator") or {}).get("memory_file") or (CLOVER_ROOT / "memory" / "CLOVER_MEMORY.md")
    )
    mem_chars = len(mem_path.read_text(errors="replace")) if mem_path.is_file() else 0
    sync_tag = f"synced {last_sync_at}" if last_sync_at else "ON"

    proj_label = project or "all-projects"
    runs = store.list_tickets(project=project, kind="run")
    steps = store.list_tickets(project=project, kind="step")
    learns = store.list_tickets(project=project, kind="learn")
    open_learns = sum(1 for n in learns if n["status"] == "open")

    lines = [
        f"=== CLOVER LIVE | {proj_label} | {now_str} ===",
        f"Skills: {len(ctx['skills'])} | Rules: {len(ctx['rules'])} | Mem: {mem_chars}/4000c | Auto-sync: {sync_tag}",
        (
            f"Runs: {sum(r['status'] in ('open','in_progress') for r in runs)} active | "
            f"{sum(r['status']=='closed' for r in runs)} done | "
            f"{sum(r['status']=='needs_human' for r in runs)} human ({len(runs)} total)"
        ),
        "",
        "[POOLS & ACTIVE AGENTS]",
        f"{'Pool':<13} {'Run/Cap':>8} {'Queue':>6} {'Done':>6}",
        "-" * 36,
    ]

    by_pool: dict[str, dict[str, int]] = {}
    active_steps: list[dict[str, Any]] = []
    for s in steps:
        p = by_pool.setdefault(s["pool"], {"open": 0, "in_progress": 0, "needs_human": 0, "closed": 0})
        p[s["status"]] = p.get(s["status"], 0) + 1
        if s["status"] == "in_progress":
            active_steps.append(s)

    pools_cfg = cfg.get("pools") or {}
    all_pools = list(pools_cfg.keys()) + [p for p in sorted(by_pool) if p not in pools_cfg]
    for pname in all_pools:
        cap = int((pools_cfg.get(pname) or {}).get("concurrency", 1))
        cnt = by_pool.get(pname, {})
        run_cap = f"{cnt.get('in_progress', 0)}/{cap}"
        lines.append(f"{pname:<13} {run_cap:>8} {cnt.get('open', 0):>6} {cnt.get('closed', 0):>6}")

    if active_steps:
        cur_ms = now_ms()
        for s in active_steps[:8]:
            elapsed = max(0, int((cur_ms - int(s.get("updated_at") or cur_ms)) / 1000))
            vid = s["fields"].get("variant_id") or s["title"][:24]
            ag = s["fields"].get("build_agent") if s["pool"] == "build" else (pools_cfg.get(s["pool"]) or {}).get("agent")
            ag_tag = f" [{ag}]" if ag else ""
            lines.append(f"  > {s['pool']}{ag_tag}: {vid} ({elapsed}s)")
    else:
        lines.append("  (no active workers right now)")

    lines.append("")
    lines.append("[NEEDS ATTENTION]")
    human_runs = [r for r in runs if r["status"] == "needs_human"]
    if human_runs:
        for r in human_runs[:5]:
            reason = str(r["fields"].get("escalation_reason", "-"))[:46]
            lines.append(f"  ! [{r['id']}] {r['fields'].get('variant_id', r['title'][:16])}: {reason}")
    else:
        lines.append("  None")

    lines.append("")
    lines.append("[TOP LEADERBOARD (Sharpe)]")
    rows = [
        r for r in read_ledger(ledger_path)
        if (not project or r.get("project_id") == project) and r.get("trial_status") != "invalidated_bug"
    ]
    superseded = {r["supersedes"] for r in rows if r.get("supersedes")}
    live_rows = [r for r in rows if r.get("id") not in superseded]
    live_rows.sort(key=lambda r: float((r.get("metrics") or {}).get("sharpe", float("-inf"))), reverse=True)
    if live_rows:
        lines.append(f"  {'Variant':<18} {'Sharpe':>6} {'OSR2':>7} {'CorPrd':>6}")
        for r in live_rows[:5]:
            m = r.get("metrics") or {}
            sh = f"{m['sharpe']:.2f}" if isinstance(m.get("sharpe"), (int, float)) else "-"
            r2 = f"{m['osr2']:.4f}" if isinstance(m.get("osr2"), (int, float)) else "-"
            cp = f"{m['cor_incumbent_capgarch']:.2f}" if isinstance(m.get("cor_incumbent_capgarch"), (int, float)) else "-"
            lines.append(f"  {str(r.get('variant_id'))[:18]:<18} {sh:>6} {r2:>7} {cp:>6}")
    else:
        lines.append("  No completed trials yet.")

    lines.append("")
    lines.append(f"[RECENT LEARNINGS ({open_learns} open / {len(learns)} total)]")
    min_open = int((cfg.get("curator") or {}).get("min_open_learnings", 3))
    if open_learns >= min_open:
        proj_arg = f" --project {project}" if project else ""
        lines.append(f"  * Ready to curate: run `clover curate{proj_arg}`")
    if learns:
        for n in learns[-3:]:
            lines.append(f"  - {n['body'][:52]}")
    else:
        lines.append("  None yet.")

    return "\n".join(lines)


def build_chat_launch(
    *,
    provider: str,
    cwd: Path,
    rendered_prompt_path: Path,
    model: str | None = None,
    session_name: str | None = None,
    resume: str | None = None,
    continue_last: bool = False,
    add_dirs: list[str] | None = None,
    mode: str | None = None,
) -> list[str]:
    """Construct the interactive CLI argv for `clover chat` (`claude`, `gemini`/`agy`, or `codex`)."""
    if provider == "claude":
        argv = [
            "claude",
            "--append-system-prompt-file",
            str(rendered_prompt_path),
            "--system-prompt-snapshot",
            "off",
        ]
        if model:
            argv.extend(["--model", model])
        if session_name:
            argv.extend(["--name", session_name])
        for d in add_dirs or []:
            argv.extend(["--add-dir", d])
        if continue_last:
            argv.append("--continue")
        elif resume is not None:
            if resume == "":
                argv.append("--resume")
            else:
                argv.extend(["--resume", resume])
        return argv

    if provider in ("gemini", "agy"):
        argv = ["agy", "--model", model or "gemini-4-neon-high"]
        if mode and mode != "default":
            argv.extend(["--mode", mode])
        seen_dirs: set[str] = set()
        for d in [str(cwd), *(add_dirs or [])]:
            if d not in seen_dirs:
                seen_dirs.add(d)
                argv.extend(["--add-dir", d])
        if continue_last:
            argv.append("--continue")
        elif resume:
            argv.extend(["--conversation", resume])
        return argv

    if provider == "codex":
        if continue_last or resume is not None:
            argv = ["codex", "resume"]
            if continue_last or resume == "":
                argv.append("--last")
            else:
                argv.append(resume)
        else:
            argv = ["codex", "-C", str(cwd)]
        argv.extend(["-c", f'model_instructions_file="{rendered_prompt_path}"'])
        if model:
            argv.extend(["-m", model])
        if mode == "auto":
            argv.extend(["-a", "never"])
        return argv

    raise ValueError(
        f"unsupported interactive chat provider {provider!r} (use 'gemini', 'claude', or 'codex')"
    )


def _ensure_home_window(
    *,
    session: str,
    res_root: str,
    board_watch_cmd: str,
    env: dict[str, str],
) -> str:
    """Ensure tmux `session` has a `0:home` command-center tab (bash + live `clover board --watch`)."""
    Path(res_root).mkdir(parents=True, exist_ok=True)
    has_sess = subprocess.run(
        ["tmux", "has-session", "-t", session],
        capture_output=True,
        env=env,
    ).returncode == 0

    if not has_sess:
        subprocess.run(
            ["tmux", "new-session", "-d", "-s", session, "-n", "home", "-c", res_root],
            check=True,
            env=env,
        )
        subprocess.run(["tmux", "set-option", "-t", session, "history-limit", "50000"], check=False, env=env)
        subprocess.run(["tmux", "set-option", "-t", session, "mouse", "on"], check=False, env=env)
        subprocess.run(["tmux", "set-option", "-t", session, "renumber-windows", "on"], check=False, env=env)
        win_target = f"{session}:0"
    else:
        subprocess.run(["tmux", "set-option", "-t", session, "renumber-windows", "on"], check=False, env=env)
        existing = subprocess.run(
            ["tmux", "list-windows", "-t", session, "-F", "#{window_index}\t#{window_name}"],
            capture_output=True,
            text=True,
            env=env,
        ).stdout.splitlines()
        for line in existing:
            parts = line.split("\t", 1)
            if len(parts) == 2 and parts[1].strip() == "home":
                return f"{session}:{parts[0].strip()}"

        first_idx = existing[0].split("\t", 1)[0].strip() if existing else "0"
        subprocess.run(
            ["tmux", "new-window", "-d", "-b", "-t", f"{session}:{first_idx}", "-n", "home", "-c", res_root],
            check=True,
            env=env,
        )
        subprocess.run(["tmux", "move-window", "-r", "-s", session, "-t", session], check=False, env=env)
        win_target = f"{session}:0"

    subprocess.run(["tmux", "set-window-option", "-t", win_target, "automatic-rename", "off"], check=False, env=env)
    subprocess.run(["tmux", "set-window-option", "-t", win_target, "allow-rename", "off"], check=False, env=env)
    subprocess.run(["tmux", "set-window-option", "-t", win_target, "pane-border-status", "top"], check=False, env=env)
    subprocess.run(["tmux", "set-window-option", "-t", win_target, "pane-border-format", " #[bold]#{pane_title}#[default] "], check=False, env=env)
    subprocess.run(["tmux", "select-pane", "-t", f"{win_target}.0", "-T", f"HOME | bash ({res_root})"], check=False, env=env)
    subprocess.run(
        ["tmux", "split-window", "-t", win_target, "-h", "-l", "55%", "-d", "-c", res_root, board_watch_cmd],
        check=True,
        env=env,
    )
    subprocess.run(["tmux", "select-pane", "-t", f"{win_target}.1", "-T", "CLOVER PROJECT BOARD (live every 2s)"], check=False, env=env)
    subprocess.run(["tmux", "select-pane", "-t", f"{win_target}.0"], check=False, env=env)
    return win_target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="clover",
        description="Clover: Interactive Lead Operator + multi-agent quant research & backtest harness",
    )
    parser.add_argument("--db", default=DEFAULT_DB_PATH, help="Local ext4 SQLite DB path")
    parser.add_argument("--config", default=None, help="Path to clover.yaml")
    parser.add_argument("--ledger", default=DEFAULT_LEDGER_PATH, help="Experiment JSONL ledger path")
    sub = parser.add_subparsers(dest="cmd", required=False)

    p_home = sub.add_parser("home", help="Open Clover's 0:home command-center tab (bash + live project board)")
    p_home.add_argument("--session", default="clover", help="tmux session name (default: clover)")
    p_home.add_argument("--root", default=None, help="Parent research directory")
    p_home.add_argument("--dry-run", action="store_true", help="Print resolved home command without running tmux")

    p_chat = sub.add_parser("chat", help="Start interactive Lead Researcher/Operator chat with rules & skills")
    p_chat.add_argument("--provider", choices=["gemini", "claude", "codex", "agy"], default="gemini")
    p_chat.add_argument("--model", default=None, help="Optional model alias (e.g. opus, sonnet, o3)")
    p_chat.add_argument("--mode", choices=["auto", "accept-edits", "plan", "default"], default=None, help="Execution/approval mode for agy/gemini (default: chat_mode from clover.yaml or 'auto')")
    p_chat.add_argument("--spec", default=None, help="Optional project_spec.yaml to attach")
    p_chat.add_argument("--cwd", default=None, help="Working directory for the session (default: current dir)")
    p_chat.add_argument("--continue", dest="continue_last", action="store_true", help="Continue latest session")
    p_chat.add_argument("--resume", nargs="?", const="", default=None, help="Resume session (picker or ID)")
    p_chat.add_argument("--dry-run", action="store_true", help="Render prompt and print launch argv without exec")

    p_ws = sub.add_parser("workspace", help="Launch 2-pane tmux workspace (clover chat + live agent sidebar)")
    p_ws.add_argument("--provider", choices=["gemini", "claude", "codex", "agy"], default="gemini")
    p_ws.add_argument("--model", default=None, help="Optional model alias (e.g. opus, sonnet, o3)")
    p_ws.add_argument("--mode", choices=["auto", "accept-edits", "plan", "default"], default=None, help="Execution/approval mode for agy/gemini (default: chat_mode from clover.yaml or 'auto')")
    p_ws.add_argument("--spec", default=None, help="Optional project_spec.yaml to attach")
    p_ws.add_argument("--cwd", default=None, help="Working directory for the session (default: current dir)")
    p_ws.add_argument("--continue", dest="continue_last", action="store_true", help="Continue latest session")
    p_ws.add_argument("--resume", nargs="?", const="", default=None, help="Resume session (picker or ID)")
    p_ws.add_argument("--session", default="clover", help="tmux session name (default: clover)")
    p_ws.add_argument("--dry-run", action="store_true", help="Print tmux/chat commands without launching")

    p_watch = sub.add_parser("watch", help="Live-refreshing agent/pool/leaderboard sidebar + auto-sync")
    p_watch.add_argument("--project", default=None, help="Filter by project_id")
    p_watch.add_argument("--spec", default=None, help="Optional project_spec.yaml to infer project_id")
    p_watch.add_argument("--cwd", default=None, help="Directory to count active rules/skills from")
    p_watch.add_argument("--interval", type=float, default=2.0, help="Refresh interval in seconds (default: 2.0)")
    p_watch.add_argument("--once", action="store_true", help="Print a single snapshot frame and exit")

    p_skills = sub.add_parser("skills", help="List active rule files and progressive-disclosure skills")
    p_skills.add_argument("--cwd", default=None, help="Directory to resolve ancestor rules/skills from")
    p_skills.add_argument("--lint", action="store_true", help="Audit skill health, memory budget, and audit-trap recurrence")
    p_skills.add_argument("--stale-days", type=int, default=60, help="Flag last_verified older than N days (default: 60)")
    p_skills.add_argument("--project", default=None, help="Optional project_id filter for --lint trap stats")

    p_learn = sub.add_parser("learn", help="Record a durable project learning/pitfall note")
    p_learn.add_argument("note", help="Concise learning or PIT finding")
    p_learn.add_argument("--project", default="global", help="project_id (default: global)")

    p_learnings = sub.add_parser("learnings", help="List recorded project learnings")
    p_learnings.add_argument("--project", default=None, help="Filter by project_id")

    p_recall = sub.add_parser("recall", help="Full-text search across runs, PIT probes, and learnings (FTS5)")
    p_recall.add_argument("query", help="Keywords to search (e.g. 'release lag' or 'snapshot')")
    p_recall.add_argument("--project", default=None, help="Optional project_id filter")

    p_curate = sub.add_parser("curate", help="Distill open learnings into Clover skills and CLOVER_MEMORY.md")
    p_curate.add_argument("--project", default=None, help="Optional project_id filter")

    p_audit = sub.add_parser("audit", help="Run independent read-only cross-model PIT/code audit on files or folders")
    p_audit.add_argument("--spec", required=True, help="Path to project_spec.yaml")
    p_audit.add_argument("--paths", nargs="+", default=None, help="Files or folders to audit (default: engine/ features/ scripts/)")
    p_audit.add_argument("--note", default="", help="Brief summary of what changed or what to focus on")
    p_audit.add_argument("--agent", default=None, help="Override audit agent name from clover.yaml (default: audit pool agent)")
    p_audit.add_argument("--panel", action="store_true", help="Run all configured audit-pool agents in parallel (e.g. Codex + Gemini Carbon)")
    p_audit.add_argument("--static-only", action="store_true", help="Run Tier-1 static review only (no shell/PIT probes)")

    p_doc = sub.add_parser("doctor", help="Check SQLite WAL, CLIs, auth status, and configured mounts")
    p_doc.add_argument("--cwd", default=None, help="Directory to check context rules/skills from")

    p_scout = sub.add_parser("scout", help="Fan out read-only literature & data scouts in parallel")
    p_scout.add_argument("--spec", required=True, help="Path to project_spec.yaml")
    p_scout.add_argument("--angle", action="append", default=[], help="Scouting topic/angle (repeatable)")
    p_scout.add_argument("--angles-file", help="YAML file listing scouting angles")
    p_scout.add_argument("--out", help="Export discovered candidates to sweep YAML")
    p_scout.add_argument("--enqueue-only", action="store_true", help="Enqueue without running workers now")

    p_sweep = sub.add_parser("sweep", help="Enqueue (and optionally run) a batch hypothesis sweep")
    p_sweep.add_argument("manifest", help="Path to campaign sweep YAML")
    p_sweep.add_argument("--spec", help="Override project_spec.yaml path")
    p_sweep.add_argument("--max-fix-rounds", type=int, default=2)
    p_sweep.add_argument("--enqueue-only", action="store_true", help="Enqueue tickets without starting workers")

    p_run = sub.add_parser("work", help="Start parallel worker pools to drain queued campaigns/sweeps")
    p_run.add_argument("--project", help="Filter to a single project_id")
    p_run.add_argument("--daemon", action="store_true", help="Keep polling continuously after queue drains")

    p_status = sub.add_parser("status", help="Show live queue, active pools, and run counts")
    p_status.add_argument("--project", default=os.environ.get("CLOVER_PROJECT"), help="Filter by project_id (defaults to $CLOVER_PROJECT)")

    p_attn = sub.add_parser("attention", help="List runs waiting on human decision (unverified_pit / failed)")
    p_attn.add_argument("--project", default=os.environ.get("CLOVER_PROJECT"), help="Filter by project_id (defaults to $CLOVER_PROJECT)")

    p_app = sub.add_parser("approve-pit", help="Approve an unverified_pit audit and resume backtest")
    p_app.add_argument("ticket_id", help="Run ID or Audit Step ID")
    p_app.add_argument("--note", default="", help="Reason/note for accepting PIT assumption")

    p_retry = sub.add_parser("retry", help="Reopen a failed or needs_human step")
    p_retry.add_argument("step_id", help="Step ticket ID to reopen")

    p_board = sub.add_parser("leaderboard", help="Show ranked experiment scorecard with (k, N) plateau stats")
    p_board.add_argument("--project", default=os.environ.get("CLOVER_PROJECT"), help="project_id (defaults to $CLOVER_PROJECT)")
    p_board.add_argument("--sort", default="sharpe", help="Metric key to sort by (default: sharpe)")

    p_pboard = sub.add_parser("board", help="Cross-project overview of tmux tabs, audit state, and STATUS.md")
    p_pboard.add_argument("--root", default=None, help="Parent research directory (default: research_root in clover.yaml or ~/research)")
    p_pboard.add_argument("--watch", action="store_true", help="Refresh board continuously every 2s")

    p_open = sub.add_parser("open", help="Jump to an existing project tmux tab or launch it cleanly (never duplicates)")
    p_open.add_argument("project", help="Project ID or folder name under research_root")
    p_open.add_argument("--provider", choices=["gemini", "claude", "codex", "agy"], default="gemini")
    p_open.add_argument("--model", default=None, help="Optional model alias")
    p_open.add_argument("--mode", choices=["auto", "accept-edits", "plan", "default"], default=None)
    p_open.add_argument("--fresh", action="store_true", help="Start a fresh chat instead of resuming (--continue)")
    p_open.add_argument("--session", default="clover", help="tmux session name (default: clover)")
    p_open.add_argument("--root", default=None, help="Parent research directory")
    p_open.add_argument("--dry-run", action="store_true", help="Print resolved action without running tmux")

    p_close = sub.add_parser("close", help="Close open tmux tab(s) for a project")
    p_close.add_argument("project", help="Project ID or folder name under research_root")
    p_close.add_argument("--root", default=None, help="Parent research directory")

    p_reauth = sub.add_parser("reauth", help="Log in to agy once and auto-refresh all open project tabs in-place")
    p_reauth.add_argument("--refresh-only", action="store_true", help="Skip agy logout/login and just refresh all open project tabs")
    p_reauth.add_argument("--provider", choices=["gemini", "claude", "codex", "agy"], default="gemini")
    p_reauth.add_argument("--model", default=None, help="Optional model alias")
    p_reauth.add_argument("--mode", choices=["auto", "accept-edits", "plan", "default"], default=None)
    p_reauth.add_argument("--root", default=None, help="Parent research directory")
    p_reauth.add_argument("--dry-run", action="store_true", help="Print tabs that would be refreshed without running")

    args = parser.parse_args(argv)
    if args.cmd is None:
        args.cmd = "home"
        args.session = "clover"
        args.root = None
        args.dry_run = False
    cfg = load_clover_config(args.config)
    ledger_path = args.ledger
    if ledger_path == DEFAULT_LEDGER_PATH and cfg.get("ledger_path"):
        ledger_path = str(cfg["ledger_path"])
    args.ledger = ledger_path

    if args.cmd == "doctor":
        target_cwd = str(Path(args.cwd or os.getcwd()).resolve())
        for line in run_doctor(args.db, target_cwd, cfg.get("context"), cfg.get("doctor")):
            print(line)
        return 0

    if args.cmd == "skills":
        target_cwd = Path(args.cwd or os.getcwd()).resolve()
        ctx = discover_context(target_cwd, cfg.get("context"))
        print(f"Active Rules ({len(ctx['rules'])}) for {target_cwd}:")
        for r in ctx["rules"]:
            print(f"  - {r}")
        print(f"\nAvailable Progressive-Disclosure Skills ({len(ctx['skills'])}):")
        for s in ctx["skills"]:
            print(f"  - {s['name']}: {s['description']}\n      ({s['path']})")
        if args.lint:
            cur_cfg = cfg.get("curator") or {}
            s_root = Path(cur_cfg.get("skills_root") or (CLOVER_ROOT / "skills")).expanduser()
            m_file = Path(cur_cfg.get("memory_file") or (CLOVER_ROOT / "memory" / "CLOVER_MEMORY.md")).expanduser()
            l_store = Store(args.db)
            try:
                rep = lint_skills_and_loop(
                    store=l_store,
                    skills_root=s_root,
                    memory_file=m_file,
                    stale_days=args.stale_days,
                    project=args.project,
                )
            finally:
                l_store.close()
            print(
                f"\n=== Skill & Learning Loop Lint ===\n"
                f"Skills checked: {rep['skills_checked']} | "
                f"Memory: {rep['memory_chars']}/{rep['memory_limit']} chars | "
                f"Open learnings: {rep['open_learnings']}"
            )
            if rep["warnings"]:
                print("Warnings:")
                for w in rep["warnings"]:
                    print(f"  ! {w}")
            else:
                print("Warnings: none")
            if rep["trap_recurrence"]:
                print("Audit-Trap Recurrence:")
                for cat, st in sorted(rep["trap_recurrence"].items()):
                    print(f"  - {cat}: {st['total']} total ({st['open']} open, {st['applied']} curated)")
        return 0

    store = Store(args.db)
    orch = Orchestrator(store=store, config=cfg, ledger_path=args.ledger)

    rendered_dir = Path(args.db).resolve().parent / "rendered"

    try:
        if args.cmd == "learn":
            tid = store.create_ticket(
                project=args.project,
                kind="learn",
                title=args.note[:100],
                body=args.note,
                actor="operator",
            )
            refresh_rendered_prompts(store=store, rendered_dir=rendered_dir, context_cfg=cfg.get("context"))
            print(f"Recorded learning [{tid}] ({args.project}): {args.note}")
            return 0

        if args.cmd == "learnings":
            notes = store.list_tickets(project=args.project, kind="learn")
            if not notes:
                print("No learnings recorded yet.")
                return 0
            for n in notes:
                print(f"[{n['id']}] ({n['project']}, {n['status']}) {n['body']}")
            return 0

        if args.cmd == "recall":
            hits = store.recall(args.query, project=args.project)
            if not hits:
                print(f"No matches for {args.query!r}.")
                return 0
            for h in hits:
                print(f"[{h['ticket_id']}] ({h['project']}/{h['kind']}) {h['title']}\n  {h['snippet']}")
            return 0

        if args.cmd == "curate":
            res = asyncio.run(orch.run_curate_pass(project=args.project))
            print(f"Curator pass complete: {json.dumps(res, indent=2)}")
            return 0

        if args.cmd == "audit":
            if args.panel:
                pool_cfg = cfg.get("pools", {}).get("audit", {"agent": "codex-audit"})
                panel_agents = list(pool_cfg.get("agents") or [pool_cfg.get("agent", "codex-audit")])
                async def _run_panel() -> list[dict[str, Any]]:
                    return await asyncio.gather(
                        *(
                            orch.run_standalone_audit(
                                spec_path=args.spec,
                                paths=args.paths,
                                note=args.note,
                                agent_override=str(ag),
                                data_changed=not args.static_only,
                            )
                            for ag in panel_agents
                        )
                    )
                results = asyncio.run(_run_panel())
            else:
                results = [
                    asyncio.run(
                        orch.run_standalone_audit(
                            spec_path=args.spec,
                            paths=args.paths,
                            note=args.note,
                            agent_override=args.agent,
                            data_changed=not args.static_only,
                        )
                    )
                ]

            exit_code = 0
            for res in results:
                verdict = res["verdict"]
                print(f"Audit [{verdict.upper()}] | ticket={res['ticket_id']} | agent={res['agent']}")
                print(f"Summary: {res['summary']}")
                if res.get("blocking"):
                    print("Blocking findings:")
                    for item in res["blocking"]:
                        print(f"  - {item}")
                if res.get("cleanup"):
                    print("Cleanup findings:")
                    for item in res["cleanup"]:
                        print(f"  - {item}")
                print(f"Log: {res['log_path']}")
                passed = verdict == "pass" or (verdict == "fix_cleanup" and not res.get("blocking") and not res.get("cleanup"))
                if not passed:
                    exit_code = 1 if verdict != "unverified_pit" else max(exit_code, 2)
            return exit_code

        if args.cmd == "chat":
            path_aliases = cfg.get("path_aliases") or {}
            spec_obj = load_project_spec(args.spec) if args.spec else {}
            spec_research_dir = None
            if spec_obj.get("research_dir"):
                cand_dir = Path(str(spec_obj["research_dir"])).expanduser()
                if cand_dir.is_dir():
                    spec_research_dir = Path(_clean_path(str(cand_dir), path_aliases))
            if spec_research_dir is None and args.spec and Path(args.spec).is_file():
                spec_research_dir = Path(_clean_path(str(Path(args.spec).parent), path_aliases))
            if args.cwd:
                target_cwd = Path(_clean_path(args.cwd, path_aliases))
            elif spec_research_dir is not None:
                target_cwd = spec_research_dir
            else:
                target_cwd = Path(_clean_path(os.getcwd(), path_aliases))

            prompt_file, proj_name, _ = write_operator_prompt(
                store=store,
                rendered_dir=rendered_dir,
                cwd=target_cwd,
                spec_path=args.spec,
                context_cfg=cfg.get("context"),
            )

            add_dirs = [
                _clean_path(str(CLOVER_ROOT), path_aliases),
                *(_clean_path(str(d), path_aliases) for d in (cfg.get("extra_add_dirs") or [])),
            ]
            if spec_research_dir is not None:
                add_dirs.append(str(spec_research_dir))
            chat_mode = args.mode if args.mode is not None else cfg.get("chat_mode", "auto")
            effective_resume = args.resume
            effective_continue = args.continue_last
            if effective_continue and not effective_resume and args.provider in ("gemini", "agy"):
                matched_cid = find_latest_agy_conversation(
                    project_id=proj_name,
                    research_dir=target_cwd,
                )
                if matched_cid:
                    effective_resume = matched_cid
                    effective_continue = False
            launch_argv = build_chat_launch(
                provider=args.provider,
                cwd=target_cwd,
                rendered_prompt_path=prompt_file,
                model=args.model,
                session_name=f"clover:{proj_name}",
                resume=effective_resume,
                continue_last=effective_continue,
                add_dirs=add_dirs,
                mode=chat_mode,
            )
            store.close()

            env = _augmented_env()
            venv_bin = str(Path(sys.executable).resolve().parent)
            env["PATH"] = f"{venv_bin}:{env['PATH']}"

            launch_cwd = (
                rendered_dir / f"agy_{proj_name}"
                if args.provider in ("gemini", "agy")
                else target_cwd
            )
            if args.dry_run:
                print(f"Rendered system prompt: {prompt_file} ({len(prompt_file.read_text())} chars)")
                print(f"Launch cwd: {launch_cwd}")
                print(f"Launch argv: {' '.join(launch_argv)}")
                return 0

            os.chdir(launch_cwd)
            os.execvpe(launch_argv[0], launch_argv, env)

        if args.cmd == "watch":
            target_cwd = Path(args.cwd or os.getcwd()).resolve()
            proj_filter = args.project
            if not proj_filter and args.spec:
                proj_filter = load_project_spec(args.spec).get("project_id")
            last_sync_at: str | None = None
            try:
                while True:
                    updated = refresh_rendered_prompts(
                        store=store,
                        rendered_dir=rendered_dir,
                        context_cfg=cfg.get("context"),
                    )
                    if updated:
                        last_sync_at = datetime.datetime.now(CT).strftime("%H:%M:%S")
                    frame = format_watch_frame(
                        store=store,
                        cfg=cfg,
                        cwd=target_cwd,
                        project=proj_filter,
                        ledger_path=args.ledger,
                        last_sync_at=last_sync_at,
                    )
                    if args.once:
                        print(frame)
                        return 0
                    sys.stdout.write("\033[H\033[2J" + frame + "\n")
                    sys.stdout.flush()
                    time.sleep(max(0.5, float(args.interval)))
            except KeyboardInterrupt:
                return 0

        if args.cmd == "board":
            path_aliases = cfg.get("path_aliases") or {}
            res_root = _clean_path(
                Path(args.root or cfg.get("research_root") or "~/research").expanduser(),
                path_aliases,
            )
            env = _augmented_env()
            try:
                while True:
                    projs = discover_projects(res_root, path_aliases)
                    wins = list_tmux_windows(env=env)
                    frame = format_board(projects=projs, store=store, windows=wins, research_root=res_root)
                    if not args.watch:
                        print(frame)
                        return 0
                    sys.stdout.write("\033[H\033[2J" + frame + "\n")
                    sys.stdout.flush()
                    time.sleep(2.0)
            except KeyboardInterrupt:
                return 0

        if args.cmd == "close":
            path_aliases = cfg.get("path_aliases") or {}
            res_root = _clean_path(
                Path(args.root or cfg.get("research_root") or "~/research").expanduser(),
                path_aliases,
            )
            env = _augmented_env()
            proj = resolve_project(args.project, res_root, path_aliases)
            wins = match_project_windows(proj, list_tmux_windows(env=env))
            store.close()
            if not wins:
                print(f"No open tmux tabs found for {proj['project_id']}.")
                return 0
            for w in wins:
                if w["window_name"].strip() == "home":
                    continue
                subprocess.run(["tmux", "kill-window", "-t", w["target"]], check=False, env=env)
                print(f"Closed tmux tab {w['target']} ({proj['project_id']}).")
            return 0

        if args.cmd == "reauth":
            path_aliases = cfg.get("path_aliases") or {}
            res_root = _clean_path(
                Path(args.root or cfg.get("research_root") or "~/research").expanduser(),
                path_aliases,
            )
            env = _augmented_env()
            venv_bin = str(Path(sys.executable).resolve().parent)
            env["PATH"] = f"{venv_bin}:{env['PATH']}"
            store.close()

            if not args.refresh_only and not args.dry_run and args.provider in ("gemini", "agy"):
                print("Step 1/2: Signing in to agy (complete SSO, then type /exit to refresh all open tabs)...")
                subprocess.run(["agy", "logout"], check=False, env=env)
                rc_login = subprocess.run(["agy"], check=False, env=env).returncode
                if rc_login != 0:
                    print(f"agy exited with code {rc_login}; skipping tab refresh.")
                    return rc_login

            raw_exe = sys.executable
            for raw_prefix, canonical_prefix in path_aliases.items():
                if raw_exe.startswith(raw_prefix) and Path(canonical_prefix.rstrip("/")).exists():
                    raw_exe = canonical_prefix + raw_exe[len(raw_prefix):]
                    break
            py_bin = shlex.quote(raw_exe)
            global_flags = [f"--db {shlex.quote(_clean_path(args.db, path_aliases))}"]
            if args.config:
                global_flags.append(f"--config {shlex.quote(_clean_path(args.config, path_aliases))}")
            if args.ledger:
                global_flags.append(f"--ledger {shlex.quote(_clean_path(args.ledger, path_aliases))}")
            base_cmd = f"{py_bin} -m clover.cli {' '.join(global_flags)}"

            projs = discover_projects(res_root, path_aliases)
            windows = list_tmux_windows(env=env)
            refreshed: list[str] = []

            for w in windows:
                if w["window_name"].strip() == "home" and len(w.get("panes", [])) >= 2 and not args.dry_run:
                    board_watch_cmd = f"{base_cmd} board --root {shlex.quote(res_root)} --watch"
                    subprocess.run(
                        ["tmux", "respawn-pane", "-k", "-t", f"{w['target']}.1", "-c", res_root, board_watch_cmd],
                        check=False,
                        env=env,
                    )
                    subprocess.run(["tmux", "select-pane", "-t", f"{w['target']}.1", "-T", "CLOVER PROJECT BOARD (live every 2s)"], check=False, env=env)

            for proj in projs:
                wins = match_project_windows(proj, windows)
                if not wins:
                    continue
                win_label = proj["project_id"]
                target_cwd = proj["research_dir"]
                resolved_spec = proj["spec_path"]
                pane_title = f"CLOVER | {win_label} ({args.provider})"

                chat_parts = [
                    base_cmd,
                    "chat",
                    f"--provider {shlex.quote(args.provider)}",
                    f"--cwd {shlex.quote(target_cwd)}",
                    f"--spec {shlex.quote(resolved_spec)}",
                    "--continue",
                ]
                if args.model:
                    chat_parts.append(f"--model {shlex.quote(args.model)}")
                if args.mode:
                    chat_parts.append(f"--mode {shlex.quote(args.mode)}")
                chat_cmd = " ".join(chat_parts)

                for w in wins:
                    t = w["target"]
                    if args.dry_run:
                        print(f"Would refresh {t} ({win_label}) -> {chat_cmd}")
                        refreshed.append(f"{t} ({win_label})")
                        continue
                    subprocess.run(
                        ["tmux", "respawn-pane", "-k", "-t", f"{t}.0", "-c", target_cwd, chat_cmd],
                        check=False,
                        env=env,
                    )
                    subprocess.run(["tmux", "select-pane", "-t", f"{t}.0", "-T", pane_title], check=False, env=env)
                    if len(w.get("panes", [])) == 2:
                        subprocess.run(
                            ["tmux", "split-window", "-t", f"{t}.1", "-v", "-l", "36%", "-d", "-c", target_cwd, "-e", f"CLOVER_PROJECT={win_label}"],
                            check=False,
                            env=env,
                        )
                        subprocess.run(["tmux", "select-pane", "-t", f"{t}.2", "-T", f"SHELL | {win_label} ({target_cwd})"], check=False, env=env)
                    subprocess.run(["tmux", "resize-pane", "-t", f"{t}.1", "-x", "68"], check=False, env=env)
                    refreshed.append(f"{t} ({win_label})")

            if not refreshed:
                print("No open project tabs found to refresh.")
            else:
                print(f"Refreshed {len(refreshed)} open tab(s): {', '.join(refreshed)}")
            return 0

        if args.cmd == "home":
            path_aliases = cfg.get("path_aliases") or {}
            res_root = _clean_path(
                Path(args.root or cfg.get("research_root") or "~/research").expanduser(),
                path_aliases,
            )
            env = _augmented_env()
            venv_bin = str(Path(sys.executable).resolve().parent)
            env["PATH"] = f"{venv_bin}:{env['PATH']}"

            raw_exe = sys.executable
            for raw_prefix, canonical_prefix in path_aliases.items():
                if raw_exe.startswith(raw_prefix) and Path(canonical_prefix.rstrip("/")).exists():
                    raw_exe = canonical_prefix + raw_exe[len(raw_prefix):]
                    break
            py_bin = shlex.quote(raw_exe)
            global_flags = [f"--db {shlex.quote(_clean_path(args.db, path_aliases))}"]
            if args.config:
                global_flags.append(f"--config {shlex.quote(_clean_path(args.config, path_aliases))}")
            if args.ledger:
                global_flags.append(f"--ledger {shlex.quote(_clean_path(args.ledger, path_aliases))}")
            board_watch_cmd = f"{py_bin} -m clover.cli {' '.join(global_flags)} board --root {shlex.quote(res_root)} --watch"
            store.close()

            if args.dry_run:
                print(f"Session: {args.session} (0:home)")
                print(f"Left pane (bash):   cd {res_root}")
                print(f"Right pane (board): {board_watch_cmd}")
                return 0

            home_target = _ensure_home_window(
                session=args.session,
                res_root=res_root,
                board_watch_cmd=board_watch_cmd,
                env=env,
            )
            subprocess.run(["tmux", "select-window", "-t", home_target], check=False, env=env)
            if os.environ.get("TMUX"):
                subprocess.run(["tmux", "switch-client", "-t", home_target], check=False, env=env)
                return 0
            os.execvpe("tmux", ["tmux", "attach-session", "-t", args.session], env)

        if args.cmd == "open":
            path_aliases = cfg.get("path_aliases") or {}
            res_root = _clean_path(
                Path(args.root or cfg.get("research_root") or "~/research").expanduser(),
                path_aliases,
            )
            env = _augmented_env()
            venv_bin = str(Path(sys.executable).resolve().parent)
            env["PATH"] = f"{venv_bin}:{env['PATH']}"

            proj = resolve_project(args.project, res_root, path_aliases)
            if proj["placeholder_id"]:
                print(
                    f"Warning: {proj['spec_path']} still has placeholder project_id={proj['raw_project_id']!r}; "
                    f"using folder name {proj['project_id']!r}."
                )
            wins = match_project_windows(proj, list_tmux_windows(env=env))
            store.close()

            live_wins = [w for w in wins if window_has_live_chat(w)]
            stale_wins = [w for w in wins if not window_has_live_chat(w)]
            if stale_wins and not args.dry_run:
                for sw in stale_wins:
                    subprocess.run(["tmux", "kill-window", "-t", sw["target"]], check=False, env=env)

            if live_wins:
                target = live_wins[0]["target"]
                sess = live_wins[0]["session"]
                if len(live_wins) > 1:
                    dups = ", ".join(w["target"] for w in live_wins)
                    print(f"Note: multiple tabs open for {proj['project_id']} ({dups}); jumping to {target}.")
                if args.dry_run:
                    print(f"Action: switch to existing tmux window {target} ({proj['project_id']})")
                    return 0
                if len(live_wins[0].get("panes", [])) == 2:
                    win_label = proj["project_id"]
                    target_cwd = proj["research_dir"]
                    subprocess.run(
                        ["tmux", "split-window", "-t", f"{target}.1", "-v", "-l", "36%", "-d", "-c", target_cwd, "-e", f"CLOVER_PROJECT={win_label}"],
                        check=False,
                        env=env,
                    )
                    subprocess.run(["tmux", "select-pane", "-t", f"{target}.2", "-T", f"SHELL | {win_label} ({target_cwd})"], check=False, env=env)
                subprocess.run(["tmux", "resize-pane", "-t", f"{target}.1", "-x", "68"], check=False, env=env)
                subprocess.run(["tmux", "select-window", "-t", target], check=False, env=env)
                if os.environ.get("TMUX"):
                    subprocess.run(["tmux", "switch-client", "-t", target], check=False, env=env)
                    return 0
                os.execvpe("tmux", ["tmux", "attach-session", "-t", sess], env)

            raw_exe = sys.executable
            for raw_prefix, canonical_prefix in path_aliases.items():
                if raw_exe.startswith(raw_prefix) and Path(canonical_prefix.rstrip("/")).exists():
                    raw_exe = canonical_prefix + raw_exe[len(raw_prefix):]
                    break
            py_bin = shlex.quote(raw_exe)
            global_flags = [f"--db {shlex.quote(_clean_path(args.db, path_aliases))}"]
            if args.config:
                global_flags.append(f"--config {shlex.quote(_clean_path(args.config, path_aliases))}")
            if args.ledger:
                global_flags.append(f"--ledger {shlex.quote(_clean_path(args.ledger, path_aliases))}")
            base_cmd = f"{py_bin} -m clover.cli {' '.join(global_flags)}"

            win_label = proj["project_id"]
            target_cwd = proj["research_dir"]
            resolved_spec = proj["spec_path"]
            pane_title = f"CLOVER | {win_label} ({args.provider})"

            chat_parts = [
                base_cmd,
                "chat",
                f"--provider {shlex.quote(args.provider)}",
                f"--cwd {shlex.quote(target_cwd)}",
                f"--spec {shlex.quote(resolved_spec)}",
            ]
            if args.model:
                chat_parts.append(f"--model {shlex.quote(args.model)}")
            if args.mode:
                chat_parts.append(f"--mode {shlex.quote(args.mode)}")
            if not args.fresh:
                chat_parts.append("--continue")
            chat_cmd = " ".join(chat_parts)
            watch_cmd = (
                f"{base_cmd} watch --cwd {shlex.quote(target_cwd)} "
                f"--project {shlex.quote(win_label)} --spec {shlex.quote(resolved_spec)}"
            )

            if args.dry_run:
                print(f"Action: create new window '{win_label}' in session '{args.session}'")
                print(f"Left pane (chat):         {chat_cmd}")
                print(f"Top-right pane (watch):   {watch_cmd}")
                print(f"Bottom-right pane (bash): cd {target_cwd} (CLOVER_PROJECT={win_label})")
                return 0

            board_watch_cmd = f"{base_cmd} board --root {shlex.quote(res_root)} --watch"
            _ensure_home_window(
                session=args.session,
                res_root=res_root,
                board_watch_cmd=board_watch_cmd,
                env=env,
            )
            win_target = subprocess.run(
                ["tmux", "new-window", "-P", "-F", "#{session_name}:#{window_index}", "-t", args.session, "-n", win_label, "-c", target_cwd, chat_cmd],
                capture_output=True,
                text=True,
                check=True,
                env=env,
            ).stdout.strip()

            subprocess.run(["tmux", "set-window-option", "-t", win_target, "automatic-rename", "off"], check=False, env=env)
            subprocess.run(["tmux", "set-window-option", "-t", win_target, "allow-rename", "off"], check=False, env=env)
            subprocess.run(["tmux", "set-window-option", "-t", win_target, "pane-border-status", "top"], check=False, env=env)
            subprocess.run(["tmux", "set-window-option", "-t", win_target, "pane-border-format", " #[bold]#{pane_title}#[default] "], check=False, env=env)
            subprocess.run(["tmux", "select-pane", "-t", f"{win_target}.0", "-T", pane_title], check=False, env=env)
            subprocess.run(
                ["tmux", "split-window", "-t", f"{win_target}.0", "-h", "-l", "68", "-d", "-c", target_cwd, watch_cmd],
                check=True,
                env=env,
            )
            subprocess.run(["tmux", "select-pane", "-t", f"{win_target}.1", "-T", f"WATCH | {win_label}"], check=False, env=env)
            subprocess.run(
                ["tmux", "split-window", "-t", f"{win_target}.1", "-v", "-l", "36%", "-d", "-c", target_cwd, "-e", f"CLOVER_PROJECT={win_label}"],
                check=True,
                env=env,
            )
            subprocess.run(["tmux", "select-pane", "-t", f"{win_target}.2", "-T", f"SHELL | {win_label} ({target_cwd})"], check=False, env=env)
            subprocess.run(["tmux", "select-pane", "-t", f"{win_target}.0"], check=False, env=env)
            subprocess.run(["tmux", "select-window", "-t", win_target], check=False, env=env)

            if os.environ.get("TMUX"):
                subprocess.run(["tmux", "switch-client", "-t", win_target], check=False, env=env)
                return 0
            os.execvpe("tmux", ["tmux", "attach-session", "-t", args.session], env)

        if args.cmd == "workspace":
            path_aliases = cfg.get("path_aliases") or {}
            resolved_spec = _clean_path(args.spec, path_aliases) if args.spec else None
            spec_obj = load_project_spec(resolved_spec) if resolved_spec else {}
            raw_pid = spec_obj.get("project_id") if resolved_spec else None
            if resolved_spec and is_placeholder_id(raw_pid):
                proj_name = Path(resolved_spec).parent.name
                print(
                    f"Warning: {resolved_spec} still has placeholder project_id={raw_pid!r}; "
                    f"using folder name {proj_name!r}."
                )
            else:
                proj_name = raw_pid or ("quant" if resolved_spec else None)
            raw_cwd = args.cwd
            if not raw_cwd and spec_obj.get("research_dir"):
                cand_dir = Path(str(spec_obj["research_dir"])).expanduser()
                if cand_dir.is_dir():
                    raw_cwd = str(cand_dir)
            target_cwd = Path(_clean_path(raw_cwd or os.getcwd(), path_aliases))

            raw_exe = sys.executable
            for raw_prefix, canonical_prefix in path_aliases.items():
                if raw_exe.startswith(raw_prefix) and Path(canonical_prefix.rstrip("/")).exists():
                    raw_exe = canonical_prefix + raw_exe[len(raw_prefix):]
                    break
            py_bin = shlex.quote(raw_exe)
            global_flags = [f"--db {shlex.quote(_clean_path(args.db, path_aliases))}"]
            if args.config:
                global_flags.append(f"--config {shlex.quote(_clean_path(args.config, path_aliases))}")
            if args.ledger:
                global_flags.append(f"--ledger {shlex.quote(_clean_path(args.ledger, path_aliases))}")
            base_cmd = f"{py_bin} -m clover.cli {' '.join(global_flags)}"

            chat_parts = [base_cmd, "chat", f"--provider {shlex.quote(args.provider)}", f"--cwd {shlex.quote(str(target_cwd))}"]
            if args.model:
                chat_parts.append(f"--model {shlex.quote(args.model)}")
            if args.mode:
                chat_parts.append(f"--mode {shlex.quote(args.mode)}")
            if resolved_spec:
                chat_parts.append(f"--spec {shlex.quote(resolved_spec)}")
            if args.continue_last:
                chat_parts.append("--continue")
            elif args.resume is not None:
                chat_parts.append("--resume" if args.resume == "" else f"--resume {shlex.quote(args.resume)}")
            chat_cmd = " ".join(chat_parts)

            watch_parts = [base_cmd, "watch", f"--cwd {shlex.quote(str(target_cwd))}"]
            if proj_name:
                watch_parts.append(f"--project {shlex.quote(proj_name)}")
            if resolved_spec:
                watch_parts.append(f"--spec {shlex.quote(resolved_spec)}")
            watch_cmd = " ".join(watch_parts)

            store.close()

            if args.dry_run:
                print(f"Session: {args.session}")
                print(f"Left pane (chat):  {chat_cmd}")
                print(f"Right pane (watch): {watch_cmd}")
                return 0

            env = _augmented_env()
            venv_bin = str(Path(sys.executable).resolve().parent)
            env["PATH"] = f"{venv_bin}:{env['PATH']}"
            win_label = proj_name or target_cwd.name
            pane_title = f"CLOVER | {win_label} ({args.provider})"

            if os.environ.get("TMUX"):
                subprocess.run(["tmux", "rename-window", win_label], check=False, env=env)
                subprocess.run(["tmux", "set-window-option", "automatic-rename", "off"], check=False, env=env)
                subprocess.run(["tmux", "set-window-option", "allow-rename", "off"], check=False, env=env)
                subprocess.run(["tmux", "set-window-option", "pane-border-status", "top"], check=False, env=env)
                subprocess.run(["tmux", "set-window-option", "pane-border-format", " #[bold]#{pane_title}#[default] "], check=False, env=env)
                subprocess.run(["tmux", "select-pane", "-T", pane_title], check=False, env=env)
                panes = subprocess.run(
                    ["tmux", "list-panes", "-F", "#{pane_id}"],
                    capture_output=True,
                    text=True,
                    env=env,
                ).stdout.strip().splitlines()
                if len(panes) <= 1:
                    subprocess.run(
                        ["tmux", "split-window", "-h", "-l", "68", "-d", "-c", str(target_cwd), watch_cmd],
                        check=False,
                        env=env,
                    )
                    subprocess.run(["tmux", "select-pane", "-t", ".1", "-T", f"WATCH | {win_label}"], check=False, env=env)
                    subprocess.run(
                        ["tmux", "split-window", "-t", ".1", "-v", "-l", "36%", "-d", "-c", str(target_cwd), "-e", f"CLOVER_PROJECT={win_label}"],
                        check=False,
                        env=env,
                    )
                    subprocess.run(["tmux", "select-pane", "-t", ".2", "-T", f"SHELL | {win_label} ({target_cwd})"], check=False, env=env)
                    subprocess.run(["tmux", "select-pane", "-t", ".0"], check=False, env=env)
                os.chdir(target_cwd)
                os.execvpe(
                    sys.executable,
                    [sys.executable, "-m", "clover.cli", *shlex.split(" ".join(global_flags)), *shlex.split(" ".join(chat_parts[1:]))],
                    env,
                )

            has_sess = subprocess.run(
                ["tmux", "has-session", "-t", args.session],
                capture_output=True,
                env=env,
            ).returncode == 0
            if not has_sess:
                subprocess.run(
                    ["tmux", "new-session", "-d", "-s", args.session, "-n", win_label, "-c", str(target_cwd), chat_cmd],
                    check=True,
                    env=env,
                )
                subprocess.run(["tmux", "set-option", "-t", args.session, "history-limit", "50000"], check=False, env=env)
                subprocess.run(["tmux", "set-option", "-t", args.session, "mouse", "on"], check=False, env=env)
                subprocess.run(["tmux", "set-window-option", "-t", f"{args.session}:0", "automatic-rename", "off"], check=False, env=env)
                subprocess.run(["tmux", "set-window-option", "-t", f"{args.session}:0", "allow-rename", "off"], check=False, env=env)
                subprocess.run(["tmux", "set-window-option", "-t", f"{args.session}:0", "pane-border-status", "top"], check=False, env=env)
                subprocess.run(["tmux", "set-window-option", "-t", f"{args.session}:0", "pane-border-format", " #[bold]#{pane_title}#[default] "], check=False, env=env)
                subprocess.run(["tmux", "select-pane", "-t", f"{args.session}:0.0", "-T", pane_title], check=False, env=env)
                subprocess.run(
                    ["tmux", "split-window", "-t", f"{args.session}:0.0", "-h", "-l", "68", "-d", "-c", str(target_cwd), watch_cmd],
                    check=True,
                    env=env,
                )
                subprocess.run(["tmux", "select-pane", "-t", f"{args.session}:0.1", "-T", f"WATCH | {win_label}"], check=False, env=env)
                subprocess.run(
                    ["tmux", "split-window", "-t", f"{args.session}:0.1", "-v", "-l", "36%", "-d", "-c", str(target_cwd), "-e", f"CLOVER_PROJECT={win_label}"],
                    check=True,
                    env=env,
                )
                subprocess.run(["tmux", "select-pane", "-t", f"{args.session}:0.2", "-T", f"SHELL | {win_label} ({target_cwd})"], check=False, env=env)
                subprocess.run(["tmux", "select-pane", "-t", f"{args.session}:0.0"], check=False, env=env)
            else:
                # If the existing left pane was launched with a different provider, swap it cleanly
                p0_start = subprocess.run(
                    ["tmux", "list-panes", "-t", f"{args.session}:0", "-F", "#{pane_index} #{pane_start_command}"],
                    capture_output=True,
                    text=True,
                    env=env,
                ).stdout.splitlines()
                if p0_start and f"--provider {args.provider}" not in p0_start[0]:
                    subprocess.run(
                        ["tmux", "respawn-pane", "-k", "-t", f"{args.session}:0.0", "-c", str(target_cwd), chat_cmd],
                        check=False,
                        env=env,
                    )
                    subprocess.run(["tmux", "select-pane", "-t", f"{args.session}:0.0"], check=False, env=env)
            os.execvpe("tmux", ["tmux", "attach-session", "-t", args.session], env)

        if args.cmd == "scout":
            angles = list(args.angle)
            if args.angles_file:
                loaded = yaml.safe_load(Path(args.angles_file).read_text())
                angles.extend(loaded if isinstance(loaded, list) else loaded.get("angles", []))
            if not angles:
                sys.exit("error: provide at least one --angle or --angles-file")
            camp_id = orch.enqueue_scout_fanout(spec_path=args.spec, angles=angles)
            print(f"Enqueued {len(angles)} scout(s) in campaign {camp_id}")
            if not args.enqueue_only:
                stats = asyncio.run(orch.run_until_idle())
                print(f"Worker summary: {json.dumps(stats)}")
                if args.out:
                    n = orch.export_scouted_candidates(camp_id, args.out)
                    print(f"Exported {n} candidate variant(s) to {args.out}")
            return 0

        if args.cmd == "sweep":
            manifest = yaml.safe_load(Path(args.manifest).read_text()) or {}
            spec_path = args.spec or manifest.get("project_spec")
            if not spec_path:
                sys.exit("error: project_spec must be set in manifest or via --spec")
            variants = manifest.get("variants") or []
            if not variants:
                sys.exit("error: manifest contains no variants")
            camp_id = orch.enqueue_sweep(
                spec_path=spec_path,
                variants=variants,
                campaign_title=manifest.get("campaign_title", Path(args.manifest).stem),
                max_fix_rounds=args.max_fix_rounds,
            )
            print(f"Enqueued {len(variants)} variant run(s) ({len(variants) * 4} steps) in {camp_id}")
            if not args.enqueue_only:
                stats = asyncio.run(orch.run_until_idle())
                print(f"Sweep finished: {json.dumps(stats)}")
            return 0

        if args.cmd == "work":
            stats = asyncio.run(orch.run_until_idle(project=args.project, daemon=args.daemon))
            print(f"Work loop exited: {json.dumps(stats)}")
            return 0

        if args.cmd == "status":
            steps = store.list_tickets(project=args.project, kind="step")
            runs = store.list_tickets(project=args.project, kind="run")
            by_pool: dict[str, dict[str, int]] = {}
            for s in steps:
                p = by_pool.setdefault(s["pool"], {"open": 0, "in_progress": 0, "needs_human": 0, "closed": 0})
                p[s["status"]] = p.get(s["status"], 0) + 1
            print(
                f"Runs: {len(runs)} total | "
                f"done={sum(r['status']=='closed' for r in runs)} "
                f"needs_human={sum(r['status']=='needs_human' for r in runs)} "
                f"active={sum(r['status'] in ('open','in_progress') for r in runs)}"
            )
            print(f"{'Pool':<15} {'Open':>6} {'Running':>8} {'Human':>7} {'Done':>7}")
            print("-" * 47)
            for pool, counts in sorted(by_pool.items()):
                print(
                    f"{pool:<15} {counts.get('open',0):>6} {counts.get('in_progress',0):>8} "
                    f"{counts.get('needs_human',0):>7} {counts.get('closed',0):>7}"
                )
            return 0

        if args.cmd == "attention":
            items = store.list_tickets(project=args.project, status="needs_human")
            if not items:
                print("Nothing waiting on human attention.")
                return 0
            for t in items:
                if t["kind"] in ("run", "step"):
                    print(f"[{t['id']}] {t['title']}\n  reason: {t['fields'].get('escalation_reason', '-')}")
            return 0

        if args.cmd == "approve-pit":
            orch.approve_unverified_pit(args.ticket_id, note=args.note)
            refresh_rendered_prompts(store=store, rendered_dir=rendered_dir, context_cfg=cfg.get("context"))
            print(f"Approved PIT assumption on {args.ticket_id}; run `clover work` to continue.")
            return 0

        if args.cmd == "retry":
            t = store.get_ticket(args.step_id)
            if not t:
                sys.exit(f"step not found: {args.step_id}")
            store.reopen_ticket(args.step_id, actor="human")
            if t.get("parent_id"):
                store.reopen_ticket(t["parent_id"], fields_patch={"escalation_reason": ""}, actor="human")
            print(f"Reopened {args.step_id}; run `clover work` to continue.")
            return 0

        if args.cmd == "leaderboard":
            if not args.project:
                sys.exit("clover leaderboard: pass --project <project_id> (or run inside a project shell with $CLOVER_PROJECT)")
            print(format_leaderboard(args.project, ledger_path=args.ledger, sort_key=args.sort))
            return 0

        return 1
    finally:
        try:
            store.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
