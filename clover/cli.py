"""Command-line interface for Clover (`clover`)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

import yaml

from clover.context import CLOVER_ROOT, discover_context, render_system_bundle
from clover.doctor import run_doctor
from clover.ledger import DEFAULT_LEDGER_PATH
from clover.orchestrator import (
    Orchestrator,
    format_leaderboard,
    load_clover_config,
    load_project_spec,
)
from clover.runners import _augmented_env
from clover.store import DEFAULT_DB_PATH, Store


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
) -> list[str]:
    """Construct the interactive CLI argv for `clover chat` (`claude` or `codex`)."""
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

    if provider == "codex":
        if continue_last or resume is not None:
            argv = ["codex", "resume"]
            if continue_last or resume == "":
                argv.append("--last")
            else:
                argv.append(resume)
        else:
            argv = ["codex", "-C", str(cwd)]
        argv.extend(["-c", f'experimental_instructions_file="{rendered_prompt_path}"'])
        if model:
            argv.extend(["-m", model])
        return argv

    raise ValueError(f"unsupported interactive chat provider {provider!r} (use 'claude' or 'codex')")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="clover",
        description="Clover: Interactive Lead Operator + multi-agent quant research & backtest harness",
    )
    parser.add_argument("--db", default=DEFAULT_DB_PATH, help="Local ext4 SQLite DB path")
    parser.add_argument("--config", default=None, help="Path to clover.yaml")
    parser.add_argument("--ledger", default=DEFAULT_LEDGER_PATH, help="Experiment JSONL ledger path")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_chat = sub.add_parser("chat", help="Start interactive Lead Researcher/Operator chat with rules & skills")
    p_chat.add_argument("--provider", choices=["claude", "codex"], default="claude")
    p_chat.add_argument("--model", default=None, help="Optional model alias (e.g. opus, sonnet, o3)")
    p_chat.add_argument("--spec", default=None, help="Optional project_spec.yaml to attach")
    p_chat.add_argument("--cwd", default=None, help="Working directory for the session (default: current dir)")
    p_chat.add_argument("--continue", dest="continue_last", action="store_true", help="Continue latest session")
    p_chat.add_argument("--resume", nargs="?", const="", default=None, help="Resume session (picker or ID)")
    p_chat.add_argument("--dry-run", action="store_true", help="Render prompt and print launch argv without exec")

    p_skills = sub.add_parser("skills", help="List active rule files and progressive-disclosure skills")
    p_skills.add_argument("--cwd", default=None, help="Directory to resolve ancestor rules/skills from")

    p_learn = sub.add_parser("learn", help="Record a durable project learning/pitfall note")
    p_learn.add_argument("note", help="Concise learning or PIT finding")
    p_learn.add_argument("--project", default="global", help="project_id (default: global)")

    p_learnings = sub.add_parser("learnings", help="List recorded project learnings")
    p_learnings.add_argument("--project", default=None, help="Filter by project_id")

    p_recall = sub.add_parser("recall", help="Full-text search across runs, PIT probes, and learnings (FTS5)")
    p_recall.add_argument("query", help="Keywords to search (e.g. 'htus_eod' or 'cboe spot_1min')")
    p_recall.add_argument("--project", default=None, help="Optional project_id filter")

    p_curate = sub.add_parser("curate", help="Distill open learnings into Clover skills and CLOVER_MEMORY.md")
    p_curate.add_argument("--project", default=None, help="Optional project_id filter")

    p_doc = sub.add_parser("doctor", help="Check SQLite WAL, CLIs, prd3 SSH key, and NFS mounts")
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
    p_status.add_argument("--project", help="Filter by project_id")

    p_attn = sub.add_parser("attention", help="List runs waiting on human decision (unverified_pit / failed)")
    p_attn.add_argument("--project", help="Filter by project_id")

    p_app = sub.add_parser("approve-pit", help="Approve an unverified_pit audit and resume backtest")
    p_app.add_argument("ticket_id", help="Run ID or Audit Step ID")
    p_app.add_argument("--note", default="", help="Reason/note for accepting PIT assumption")

    p_retry = sub.add_parser("retry", help="Reopen a failed or needs_human step")
    p_retry.add_argument("step_id", help="Step ticket ID to reopen")

    p_board = sub.add_parser("leaderboard", help="Show ranked experiment scorecard with (k, N) plateau stats")
    p_board.add_argument("--project", required=True, help="project_id")
    p_board.add_argument("--sort", default="sharpe", help="Metric key to sort by (default: sharpe)")

    args = parser.parse_args(argv)
    cfg = load_clover_config(args.config)

    if args.cmd == "doctor":
        target_cwd = str(Path(args.cwd or os.getcwd()).resolve())
        for line in run_doctor(args.db, target_cwd, cfg.get("context")):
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
        return 0

    store = Store(args.db)
    orch = Orchestrator(store=store, config=cfg, ledger_path=args.ledger)

    try:
        if args.cmd == "learn":
            tid = store.create_ticket(
                project=args.project,
                kind="learn",
                title=args.note[:100],
                body=args.note,
                actor="operator",
            )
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

        if args.cmd == "chat":
            target_cwd = Path(args.cwd or os.getcwd()).resolve()
            op_role = (CLOVER_ROOT / "prompts" / "operator.md").read_text()
            extra: list[str] = []
            proj_name = "quant"
            if args.spec:
                spec = load_project_spec(args.spec)
                proj_name = spec.get("project_id", proj_name)
                extra.append(
                    f"## Active Project Spec (`{spec['_spec_path']}`)\n```yaml\n"
                    f"{Path(spec['_spec_path']).read_text().strip()}\n```"
                )
                proj_notes = store.list_tickets(project=proj_name, kind="learn")
                if proj_notes:
                    lines = ["## Recorded Project Learnings"] + [f"- {n['body']}" for n in proj_notes[-20:]]
                    extra.append("\n".join(lines))

            rendered = render_system_bundle(
                role_markdown=op_role,
                cwd=target_cwd,
                context_cfg=cfg.get("context"),
                extra_sections=extra,
            )
            rendered_dir = Path(args.db).resolve().parent / "rendered"
            rendered_dir.mkdir(parents=True, exist_ok=True)
            prompt_file = rendered_dir / f"operator_{proj_name}.md"
            prompt_file.write_text(rendered)

            add_dirs = [str(CLOVER_ROOT), "/flashdata/alee"]
            launch_argv = build_chat_launch(
                provider=args.provider,
                cwd=target_cwd,
                rendered_prompt_path=prompt_file,
                model=args.model,
                session_name=f"clover:{proj_name}",
                resume=args.resume,
                continue_last=args.continue_last,
                add_dirs=add_dirs,
            )
            store.close()

            env = _augmented_env()
            venv_bin = str(Path(sys.executable).resolve().parent)
            env["PATH"] = f"{venv_bin}:{env['PATH']}"

            if args.dry_run:
                print(f"Rendered system prompt: {prompt_file} ({len(rendered)} chars)")
                print(f"Launch cwd: {target_cwd}")
                print(f"Launch argv: {' '.join(launch_argv)}")
                return 0

            os.chdir(target_cwd)
            os.execvpe(launch_argv[0], launch_argv, env)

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
                if t["kind"] == "run":
                    print(f"[{t['id']}] {t['title']}\n  reason: {t['fields'].get('escalation_reason', '-')}")
            return 0

        if args.cmd == "approve-pit":
            orch.approve_unverified_pit(args.ticket_id, note=args.note)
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
