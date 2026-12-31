"""End-to-end verification tests for Clover (zero external writes, mock LLM + real OS subprocesses)."""

from __future__ import annotations

import ast
import asyncio
import datetime
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from clover.cli import build_chat_launch, format_watch_frame, main as clover_main
from clover.context import (
    discover_context,
    refresh_rendered_prompts,
    render_system_bundle,
    write_operator_prompt,
)
from clover.curator import apply_curate_output, lint_skills_and_loop, patch_markdown_section
from clover.orchestrator import Orchestrator, format_leaderboard
from clover.runners import check_blackout_window
from clover.store import Store

CT = ZoneInfo("America/Chicago")
REPO_ROOT = Path(__file__).resolve().parent.parent


class TestCloverHarness(unittest.TestCase):
    def test_01_syntax_all_python_files(self) -> None:
        py_files = list((REPO_ROOT / "clover").glob("*.py")) + [Path(__file__)]
        self.assertGreaterEqual(len(py_files), 6)
        for f in py_files:
            ast.parse(f.read_text(), filename=str(f))

    def test_02_blackout_window(self) -> None:
        t_night = datetime.datetime(2026, 12, 10, 3, 15, tzinfo=CT)
        wake_ms = check_blackout_window(t_night)
        self.assertIsNotNone(wake_ms)
        t_day = datetime.datetime(2026, 12, 10, 9, 0, tzinfo=CT)
        self.assertIsNone(check_blackout_window(t_day))

    def test_03_parallel_scout_and_12_variant_sweep(self) -> None:
        with tempfile.TemporaryDirectory(prefix="clover_test_") as tmp:
            root = Path(tmp)
            db_path = root / "local_state" / "clover.db"
            ledger_path = root / "ledger.jsonl"
            research_dir = root / "research" / "spy_timing_1d"
            engine_dir = research_dir / "engine"
            engine_dir.mkdir(parents=True)
            locked_engine = engine_dir / "walk_forward.py"
            locked_engine.write_text("# Frozen Phase-0 walk-forward engine\nHORIZON = 1\n")

            spec_path = research_dir / "project_spec.yaml"
            spec_path.write_text(
                yaml.safe_dump(
                    {
                        "project_id": "spy_timing_1d",
                        "title": "Test 1d Model",
                        "research_dir": str(research_dir),
                        "target": {"name": "fwd_excess_ret_1d", "horizon_days": 1},
                        "decision_clock": {"time_ct": "14:45"},
                        "engine": {
                            "mode": "standalone_locked",
                            "pool": "py-backtest",
                            "locked_files": [str(locked_engine)],
                        },
                        "launch_policy": {
                            "mode": "orchestrator_auto_under_30m",
                            "nice_prefix": "",
                            "max_minutes": 5,
                        },
                        "benchmark": {"eras": ["2015/"], "required_metrics": ["osr2", "sharpe", "alpha_ann"]},
                    }
                )
            )

            cfg = {
                "agents": {"mock": {"provider": "mock"}},
                "pools": {
                    "scout": {"concurrency": 6, "agent": "mock"},
                    "build": {"concurrency": 6, "agent": "mock"},
                    "audit": {"concurrency": 6, "agent": "mock"},
                    "py-backtest": {"concurrency": 4},
                    "r-backtest": {"concurrency": 2},
                    "summarize": {"concurrency": 6, "agent": "mock"},
                    "curate": {"concurrency": 1, "agent": "mock"},
                },
                "curator": {
                    "auto_curate": True,
                    "min_open_learnings": 2,
                    "skills_root": str(root / "curated_skills"),
                    "memory_file": str(root / "CLOVER_MEMORY.md"),
                },
            }

            audit_calls: dict[str, int] = {}

            def mock_agent(step_kind: str, prompt: str, ctx: dict) -> dict:
                if step_kind == "scout":
                    angle = ctx["angle"]
                    slug = angle.split()[0].lower()
                    return {
                        "angle": angle,
                        "existing_overlap": "none",
                        "candidates": [
                            {
                                "variant_id": f"cand_{slug}",
                                "feature_family": "scouted_fam",
                                "title": f"Candidate {slug}",
                                "definition_and_formula": "x / ema(x, 21) - 1",
                                "source_and_path": "data/intermediate/intraday_bars.parquet",
                                "pit_and_lag_rule": "bars < 14:45 CT",
                                "role": "directional",
                                "priority": "high",
                                "data_changed": True,
                            }
                        ],
                    }

                if step_kind == "curate":
                    open_ids = ctx.get("open_learning_ids") or []
                    return {
                        "skill_updates": [
                            {
                                "skill_name": "eod-breadth-pit-rules",
                                "description": "Use when reading EOD breadth or pre-close snapshots.",
                                "body_markdown": "# EOD Breadth PIT Rules\n\nLag `eod_breadth.csv` by 1d for pre-close decisions.",
                                "source_learning_ids": open_ids,
                            }
                        ],
                        "memory_bullets": ["eod_breadth.csv holds post-close rewrites; always lag 1d for pre-close models."],
                        "applied_learning_ids": open_ids,
                        "skipped_learning_ids": [],
                        "summary": "Distilled eod_breadth lag rule into skill and memory.",
                    }

                vid = ctx["variant_id"]
                vdir = Path(ctx["variant_dir"])

                if step_kind == "build":
                    if vid == "rogue_tamper":
                        # Attempt illegal write to locked Phase-0 engine!
                        locked_engine.write_text("# TAMPERED!\n")
                    bt_script = vdir / "run_bt.py"
                    sharpe = 0.85 if vid == "baseline_v1" else (1.12 if "good" in vid else 0.72)
                    osr2 = 0.0015 if vid == "baseline_v1" else (0.0028 if "good" in vid else 0.0009)
                    alpha = 2.1 if vid == "baseline_v1" else (3.6 if "good" in vid else 1.4)
                    bt_script.write_text(
                        "import json, pathlib\n"
                        "pathlib.Path('metrics.json').write_text(json.dumps("
                        f"{{'osr2': {osr2}, 'sharpe': {sharpe}, 'alpha_ann': {alpha}, 'cor_incumbent_capgarch': 0.41}}"
                        "))\n"
                    )
                    return {
                        "files_touched": [str(bt_script)],
                        "entrypoint_command": "python3 -B run_bt.py",
                        "output_artifact": "metrics.json",
                        "lags_and_transforms": "strict < 14:45 CT",
                        "smoke_check_summary": "ok",
                    }

                if step_kind == "audit":
                    # Verify builder's smoke_check_summary is NEVER leaked to auditor
                    self.assertNotIn("smoke_check_summary", prompt)
                    round_num = audit_calls.get(vid, 0)
                    audit_calls[vid] = round_num + 1

                    if vid == "needs_fix" and round_num == 0:
                        return {
                            "verdict": "block",
                            "blocking": [
                                {
                                    "category": "lookahead",
                                    "location": "run_bt.py:1",
                                    "issue": "eod_breadth unlagged at 14:45 CT",
                                    "fix": "lag by 1 trading day",
                                }
                            ],
                            "cleanup": [],
                            "pit_measurements": [],
                            "summary": "Unlagged eod_breadth column.",
                        }
                    if vid == "unverified_vendor":
                        return {
                            "verdict": "unverified_pit",
                            "blocking": [],
                            "cleanup": [],
                            "pit_measurements": [],
                            "summary": "No intraday snapshot archive pre-2022 for vendor X.",
                        }
                    return {
                        "verdict": "pass",
                        "blocking": [],
                        "cleanup": [],
                        "pit_measurements": [
                            {
                                "source": "snapshots/*1445.csv",
                                "decision_clock": "14:45 CT",
                                "measured_evidence": "2026-12-01..05 match pre-close snapshot",
                            }
                        ],
                        "summary": "Clean PIT and purge.",
                    }

                if step_kind == "summarize":
                    metrics = json.loads((vdir / "metrics.json").read_text())
                    is_base = vid == "baseline_v1"
                    return {
                        "trial_status": "baseline" if is_base else "valid_trial",
                        "decision": "baseline" if is_base else "undecided",
                        "nonzero_feature_usage": True,
                        "metrics": metrics,
                        "note": "verified",
                        "headline_markdown": f"{vid}: Sharpe={metrics['sharpe']}",
                    }
                raise AssertionError(step_kind)

            store = Store(str(db_path))
            orch = Orchestrator(
                store=store,
                config=cfg,
                prompts_dir=REPO_ROOT / "prompts",
                ledger_path=str(ledger_path),
                mock_handler=mock_agent,
            )

            # 1. Fan out 5 parallel scouts
            scout_camp = orch.enqueue_scout_fanout(
                spec_path=str(spec_path),
                angles=["VRP semivariance", "Skew slope", "Intraday path", "Macro regime", "ETF flow"],
            )
            asyncio.run(orch.run_until_idle())
            exported_yaml = root / "exported_candidates.yaml"
            n_exported = orch.export_scouted_candidates(scout_camp, exported_yaml)
            self.assertEqual(n_exported, 5)

            # 2. Run baseline first so subsequent sweep trials compare against it for plateau checks
            orch.enqueue_sweep(
                spec_path=str(spec_path),
                variants=[
                    {
                        "variant_id": "baseline_v1",
                        "feature_family": "baseline",
                        "title": "Linear Baseline Anchor",
                        "spec": "Reproduce baseline",
                        "priority": 1,
                    }
                ],
            )
            asyncio.run(orch.run_until_idle())

            # 3. Unleash 9 parallel variants simultaneously (clean + fix-loop + unverified_pit + rogue tamper)
            sweep_variants = [
                {"variant_id": f"vrp_good_{i}", "feature_family": "vrp_semivar", "spec": f"VRP window {i}"}
                for i in range(1, 5)
            ] + [
                {"variant_id": "path_weak_1", "feature_family": "intraday_path", "spec": "Weak variant"},
                {"variant_id": "path_good_2", "feature_family": "intraday_path", "spec": "Spike variant"},
                {"variant_id": "needs_fix", "feature_family": "vrp_semivar", "spec": "Needs 1 audit fix round"},
                {"variant_id": "unverified_vendor", "feature_family": "alt_data", "spec": "Needs human PIT call"},
                {"variant_id": "rogue_tamper", "feature_family": "bad_actor", "spec": "Tries to edit locked file"},
            ]
            orch.enqueue_sweep(spec_path=str(spec_path), variants=sweep_variants)
            stats = asyncio.run(orch.run_until_idle())

            # Verify 'needs_fix' automatically reopened build & passed on audit round 2
            self.assertEqual(audit_calls["needs_fix"], 2)
            self.assertEqual(stats["reopens"], 1)

            # Verify exactly 2 escalations: 'unverified_vendor' and 'rogue_tamper'
            self.assertEqual(stats["escalations"], 2)
            human_runs = store.list_tickets(kind="run", status="needs_human")
            human_vids = {r["fields"]["variant_id"]: r for r in human_runs}
            self.assertEqual(set(human_vids.keys()), {"unverified_vendor", "rogue_tamper"})
            self.assertIn("BOUNDARY VIOLATION", human_vids["rogue_tamper"]["fields"]["escalation_reason"])

            # Restore locked engine after testing rogue tamper, then human-approve 'unverified_vendor'
            locked_engine.write_text("# Frozen Phase-0 walk-forward engine\nHORIZON = 1\n")
            orch.approve_unverified_pit(human_vids["unverified_vendor"]["id"], note="Approved for research test")
            asyncio.run(orch.run_until_idle())

            # Verify leaderboard, FTS5 recall, and automatic skill/memory curation
            board = format_leaderboard("spy_timing_1d", ledger_path=str(ledger_path))
            self.assertIn("plateau: 4 of 5 beat baseline", board)
            self.assertIn("isolated spike (1 of 2 beat baseline)", board)

            hits = store.recall("eod_breadth", project="spy_timing_1d")
            self.assertGreaterEqual(len(hits), 1)

            curated_skill = root / "curated_skills" / "eod-breadth-pit-rules" / "SKILL.md"
            self.assertTrue(curated_skill.is_file())
            self.assertIn("name: eod-breadth-pit-rules", curated_skill.read_text())
            self.assertTrue((root / "CLOVER_MEMORY.md").is_file())
            self.assertTrue((db_path.parent / "curator_ledger.jsonl").is_file())
            store.close()

    def test_04_context_skills_and_chat_launcher(self) -> None:
        with tempfile.TemporaryDirectory(prefix="clover_ctx_") as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            (root / "AGENTS.md").write_text("# Repo Guidelines\nUse snappy parquet.\n")
            ext_skill = root / "ext_skills" / "pit-guide" / "SKILL.md"
            ext_skill.parent.mkdir(parents=True)
            ext_skill.write_text("---\nname: pit-guide\ndescription: Point-in-time rules.\n---\n\n# PIT\n")
            manifest = root / "skills.json"
            manifest.write_text(json.dumps({"entries": [{"path": str(root / "ext_skills")}]}))
            global_rule = root / "GEMINI.md"
            global_rule.write_text("# Global Rules\nCheck look-ahead bias.\n")

            ctx_cfg = {
                "global_rules": [str(global_rule)],
                "skills_manifests": [str(manifest)],
                "skill_dirs": [str(REPO_ROOT / "skills")],
                "max_rule_bytes": 24_000,
            }
            ctx = discover_context(root, ctx_cfg)
            skill_names = {s["name"] for s in ctx["skills"]}
            self.assertIn("clover-quant-workflow", skill_names)
            self.assertIn("pit-guide", skill_names)
            rule_names = {p.name for p in ctx["rules"]}
            self.assertIn("GEMINI.md", rule_names)
            self.assertIn("AGENTS.md", rule_names)

            bundle = render_system_bundle(role_markdown="# Test Role", cwd=root, context_cfg=ctx_cfg)
            self.assertIn("## Active Rules & Guidelines", bundle)
            self.assertIn("## Available Skills (Progressive Disclosure)", bundle)
            self.assertIn("clover-quant-workflow", bundle)

            claude_argv = build_chat_launch(
                provider="claude",
                cwd=REPO_ROOT,
                rendered_prompt_path=Path("/tmp/op.md"),
                model="opus",
                session_name="clover:spy_timing_1d",
                continue_last=True,
                add_dirs=[str(root)],
            )
            self.assertIn("--system-prompt-snapshot", claude_argv)
            self.assertIn("off", claude_argv)
            self.assertIn("--continue", claude_argv)

            codex_argv = build_chat_launch(
                provider="codex",
                cwd=REPO_ROOT,
                rendered_prompt_path=Path("/tmp/op.md"),
                model="o3",
            )
            self.assertIn('model_instructions_file="/tmp/op.md"', codex_argv)

    def test_05_live_prompt_refresh_and_watch_sidebar(self) -> None:
        with tempfile.TemporaryDirectory(prefix="clover_live_") as tmp:
            root = Path(tmp)
            db_path = root / "state" / "clover.db"
            rendered_dir = db_path.parent / "rendered"
            skills_dir = root / "skills"
            mem_file = root / "CLOVER_MEMORY.md"
            spec_file = root / "spec.yaml"
            spec_file.write_text(yaml.safe_dump({"project_id": "spy_timing_1d", "research_dir": str(root)}))

            ctx_cfg = {
                "global_rules": [str(mem_file)],
                "skills_manifests": [],
                "skill_dirs": [str(skills_dir)],
                "max_rule_bytes": 24_000,
            }
            store = Store(str(db_path))
            prompt_file, proj, changed = write_operator_prompt(
                store=store,
                rendered_dir=rendered_dir,
                cwd=root,
                spec_path=spec_file,
                context_cfg=ctx_cfg,
            )
            self.assertTrue(changed)
            self.assertEqual(proj, "spy_timing_1d")
            self.assertNotIn("vrp-pit-skill", prompt_file.read_text())

            lid = store.create_ticket(
                project="spy_timing_1d",
                kind="learn",
                title="Unrevised snapshot",
                body="Use unrevised pre-close volatility snapshot.",
            )
            cur_res = apply_curate_output(
                curate_out={
                    "skill_updates": [
                        {
                            "skill_name": "vrp-pit-skill",
                            "description": "Pre-close VRP rules.",
                            "body_markdown": "# VRP Rules\nUse pre-close snapshot.",
                            "source_learning_ids": [lid],
                        }
                    ],
                    "memory_bullets": ["Use unrevised pre-close volatility snapshot."],
                    "applied_learning_ids": [lid],
                    "skipped_learning_ids": [],
                },
                store=store,
                skills_root=skills_dir,
                memory_file=mem_file,
                context_cfg=ctx_cfg,
            )
            self.assertEqual(len(cur_res["prompts_refreshed"]), 1)
            refreshed_text = prompt_file.read_text()
            self.assertIn("vrp-pit-skill", refreshed_text)
            self.assertIn("Use unrevised pre-close volatility snapshot.", refreshed_text)

            direct_skill = skills_dir / "direct-edit-skill" / "SKILL.md"
            direct_skill.parent.mkdir(parents=True, exist_ok=True)
            direct_skill.write_text("---\nname: direct-edit-skill\ndescription: Added directly.\n---\n\nBody.\n")
            updated_files = refresh_rendered_prompts(store=store, rendered_dir=rendered_dir, context_cfg=ctx_cfg)
            self.assertEqual(updated_files, [prompt_file])
            self.assertIn("direct-edit-skill", prompt_file.read_text())
            self.assertEqual(refresh_rendered_prompts(store=store, rendered_dir=rendered_dir, context_cfg=ctx_cfg), [])

            frame = format_watch_frame(
                store=store,
                cfg={"pools": {"scout": {"concurrency": 12}}, "context": ctx_cfg, "curator": {"memory_file": str(mem_file)}},
                cwd=root,
                project="spy_timing_1d",
                ledger_path=str(root / "empty_ledger.jsonl"),
                last_sync_at="20:30:00",
            )
            self.assertIn("CLOVER LIVE | spy_timing_1d", frame)
            self.assertIn("Auto-sync: synced 20:30:00", frame)
            store.close()

            rc = clover_main(["--db", str(db_path), "workspace", "--spec", str(spec_file), "--dry-run"])
            self.assertEqual(rc, 0)

    def test_06_gemini_agy_adapter_and_multi_model_routing(self) -> None:
        gemini_argv = build_chat_launch(
            provider="gemini",
            cwd=REPO_ROOT,
            rendered_prompt_path=Path("/tmp/op.md"),
            model="gemini-4-neon-high",
            continue_last=True,
            add_dirs=[str(REPO_ROOT)],
            mode="auto",
        )
        self.assertEqual(gemini_argv[0], "agy")
        self.assertIn("--model", gemini_argv)
        self.assertIn("--mode", gemini_argv)
        self.assertEqual(gemini_argv[gemini_argv.index("--mode") + 1], "auto")
        self.assertIn("--continue", gemini_argv)
        self.assertIn(str(REPO_ROOT), gemini_argv)
        gemini_default = build_chat_launch(
            provider="gemini",
            cwd=REPO_ROOT,
            rendered_prompt_path=Path("/tmp/op.md"),
            mode="default",
        )
        self.assertNotIn("--mode", gemini_default)

        with tempfile.TemporaryDirectory(prefix="clover_agy_test_") as tmp:
            root = Path(tmp)
            fake_agy = root / "fake_agy"
            fake_agy.write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                "args = sys.argv[1:]\n"
                "assert '-p' in args and '--output-format' in args and '--json-schema' in args\n"
                "settings = json.loads(args[args.index('--settings') + 1])\n"
                "assert 'write_file(/protected)' in settings['permissions']['deny']\n"
                "print(json.dumps({'structured_output': {\n"
                "  'angle': 'VRP', 'existing_overlap': 'none',\n"
                "  'candidates': [{\n"
                "    'variant_id': 'gem_cand_1', 'feature_family': 'vrp',\n"
                "    'title': 'Gemini VRP', 'definition_and_formula': 'IV^2 - RV',\n"
                "    'source_and_path': 'data/daily_bars.parquet', 'pit_and_lag_rule': '14:45 CT',\n"
                "    'role': 'regime', 'priority': 'high', 'data_changed': True\n"
                "  }]\n"
                "}}))\n"
            )
            fake_agy.chmod(0o755)

            spec_file = root / "spec.yaml"
            spec_file.write_text(
                yaml.safe_dump(
                    {
                        "project_id": "spy_timing_1d",
                        "research_dir": str(root / "res"),
                        "target": {"name": "fwd_excess_ret_1d", "horizon_days": 1},
                        "decision_clock": {"time_ct": "14:45"},
                    }
                )
            )
            store = Store(str(root / "clover.db"))
            cfg = {
                "agents": {
                    "gemini-scout": {
                        "provider": "gemini",
                        "bin": str(fake_agy),
                        "protected_paths": ["/protected"],
                    },
                    "opus-build": {"provider": "mock"},
                    "gemini-build": {"provider": "mock"},
                    "codex-audit": {"provider": "mock"},
                },
                "pools": {
                    "scout": {"concurrency": 2, "agent": "gemini-scout"},
                    "build": {"concurrency": 2, "agents": ["opus-build", "gemini-build"], "agent": "opus-build"},
                    "audit": {"concurrency": 2, "agent": "codex-audit"},
                    "py-backtest": {"concurrency": 1},
                    "r-backtest": {"concurrency": 1},
                    "summarize": {"concurrency": 1, "agent": "opus-build"},
                    "curate": {"concurrency": 1, "agent": "opus-build"},
                },
                "curator": {"auto_curate": False},
            }
            orch = Orchestrator(
                store=store,
                config=cfg,
                prompts_dir=REPO_ROOT / "prompts",
                ledger_path=str(root / "ledger.jsonl"),
                mock_handler=lambda k, p, c: {},
            )
            orch.enqueue_scout_fanout(spec_path=str(spec_file), angles=["VRP"])
            asyncio.run(orch.run_until_idle())
            scouts = store.list_tickets(kind="step")
            self.assertEqual(scouts[0]["output"]["candidates"][0]["variant_id"], "gem_cand_1")

            orch.enqueue_sweep(
                spec_path=str(spec_file),
                variants=[
                    {"variant_id": "v1", "feature_family": "f", "spec": "s1"},
                    {"variant_id": "v2", "feature_family": "f", "spec": "s2"},
                    {"variant_id": "v3", "feature_family": "f", "spec": "s3", "agent": "gemini-build"},
                ],
            )
            runs = {r["fields"]["variant_id"]: r["fields"]["build_agent"] for r in store.list_tickets(kind="run")}
            self.assertEqual(runs["v1"], "opus-build")
            self.assertEqual(runs["v2"], "gemini-build")
            self.assertEqual(runs["v3"], "gemini-build")
            store.close()

    def test_07_closed_loop_section_patch_shrinkage_git_and_lint(self) -> None:
        import subprocess

        with tempfile.TemporaryDirectory(prefix="clover_loop_") as tmp:
            root = Path(tmp)
            knowledge_repo = root / "knowledge"
            skills_dir = knowledge_repo / "skills"
            mem_file = knowledge_repo / "memory" / "CLOVER_MEMORY.md"
            skills_dir.mkdir(parents=True)
            subprocess.run(["git", "init", "-q"], cwd=knowledge_repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=knowledge_repo, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=knowledge_repo, check=True)

            db_path = root / "state" / "clover.db"
            store = Store(str(db_path))

            # 1. Initial skill creation + reference file + git auto-commit
            l1 = store.create_ticket(
                project="spy_timing_1d",
                kind="learn",
                title="Trap 1",
                body="[Audit Trap:lookahead] EOD volume unlagged -> Fix: lag 1d",
            )
            res1 = apply_curate_output(
                curate_out={
                    "skill_updates": [
                        {
                            "skill_name": "pit-rules",
                            "description": "Point-in-time lag rules.",
                            "body_markdown": "# PIT Rules\n\n## Core Rules\n\n- Always purge targets by horizon.\n- See [references/lags.md](./references/lags.md).",
                            "source_learning_ids": [l1],
                        },
                        {
                            "skill_name": "pit-rules",
                            "description": "Point-in-time lag rules.",
                            "reference_file": "lags.md",
                            "body_markdown": "# Detailed Lags\n\n## EOD Series\n\n- Lag EOD volume by 1d.",
                            "source_learning_ids": [l1],
                        },
                    ],
                    "memory_bullets": ["Always purge targets by horizon.", "Old bullet to promote."],
                    "applied_learning_ids": [l1],
                    "skipped_learning_ids": [],
                },
                store=store,
                skills_root=skills_dir,
                memory_file=mem_file,
                auto_git_commit=True,
            )
            self.assertIsNotNone(res1["git_commit"])
            self.assertTrue((skills_dir / "pit-rules" / "references" / "lags.md").is_file())
            self.assertIn("last_verified:", (skills_dir / "pit-rules" / "SKILL.md").read_text())

            # 2. Section-level append preserves existing sections + promotes old memory bullet
            l2 = store.create_ticket(
                project="spy_timing_1d",
                kind="learn",
                title="Trap 2",
                body="[Audit Trap:lookahead] Revised close -> Fix: use snapshot",
            )
            res2 = apply_curate_output(
                curate_out={
                    "skill_updates": [
                        {
                            "skill_name": "pit-rules",
                            "description": "Point-in-time lag rules.",
                            "mode": "append_section",
                            "section_heading": "## Core Rules",
                            "body_markdown": "- Never use revised next-day vendor closes.",
                            "source_learning_ids": [l2],
                        }
                    ],
                    "memory_bullets": [],
                    "memory_promotions": ["Old bullet to promote."],
                    "applied_learning_ids": [l2],
                    "skipped_learning_ids": [],
                },
                store=store,
                skills_root=skills_dir,
                memory_file=mem_file,
                auto_git_commit=True,
            )
            skill_txt = (skills_dir / "pit-rules" / "SKILL.md").read_text()
            self.assertIn("Always purge targets by horizon.", skill_txt)
            self.assertIn("Never use revised next-day vendor closes.", skill_txt)
            self.assertNotIn("Old bullet to promote.", mem_file.read_text())
            self.assertEqual(res2["memory_promoted_count"], 1)

            # 3. Shrinkage guard blocks >25% truncation, parks in needs_human, and preserves memory_promotions
            l3 = store.create_ticket(project="spy_timing_1d", kind="learn", title="Bad shrink", body="Tiny note")
            res3 = apply_curate_output(
                curate_out={
                    "skill_updates": [
                        {
                            "skill_name": "pit-rules",
                            "description": "Point-in-time lag rules.",
                            "mode": "create_or_replace",
                            "body_markdown": "Too short.",
                            "source_learning_ids": [l3],
                        }
                    ],
                    "memory_bullets": [],
                    "memory_promotions": ["Always purge targets by horizon."],
                    "applied_learning_ids": [l3],
                    "skipped_learning_ids": [],
                },
                store=store,
                skills_root=skills_dir,
                memory_file=mem_file,
                max_shrink_ratio=0.25,
                auto_git_commit=True,
            )
            self.assertEqual(len(res3["staged_for_review"]), 1)
            self.assertIn("Always purge targets by horizon.", (skills_dir / "pit-rules" / "SKILL.md").read_text())
            self.assertIn("Always purge targets by horizon.", mem_file.read_text())
            self.assertEqual(store.get_ticket(l3)["status"], "open")

            # 4. Lint reports clean skill + audit-trap recurrence counts
            rep = lint_skills_and_loop(store=store, skills_root=skills_dir, memory_file=mem_file)
            self.assertEqual(rep["skills_checked"], 1)
            self.assertEqual(rep["warnings"], [])
            self.assertEqual(rep["trap_recurrence"]["lookahead"]["total"], 2)
            self.assertEqual(rep["trap_recurrence"]["lookahead"]["applied"], 2)

            # Verify patch_markdown_section ignores `# comments` inside fenced code blocks
            fenced_doc = "# T\n\n## A\n\n```python\n# not a heading\nx = 1\n```\n\n## B\n\nkeep b"
            patched = patch_markdown_section(
                fenced_doc,
                mode="replace_section",
                section_heading="## A",
                new_body="new a",
            )
            self.assertIn("new a", patched)
            self.assertNotIn("# not a heading", patched)
            self.assertIn("keep b", patched)
            store.close()

    def test_08_standalone_audit_command(self) -> None:
        with tempfile.TemporaryDirectory(prefix="clover_audit_cmd_") as tmp:
            root = Path(tmp)
            res_dir = root / "proj"
            (res_dir / "features").mkdir(parents=True)
            (res_dir / "features" / "f1.py").write_text("x = 1\n")
            spec_file = res_dir / "project_spec.yaml"
            spec_file.write_text(
                yaml.safe_dump(
                    {
                        "project_id": "standalone_proj",
                        "research_dir": str(res_dir),
                        "engine": {"locked_files": []},
                    }
                )
            )
            fake_codex = root / "fake_codex"
            fake_codex.write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                "args = sys.argv[1:]\n"
                "assert args[0] == 'exec' and '-s' in args and args[args.index('-s') + 1] == 'read-only'\n"
                "assert '-m' in args and args[args.index('-m') + 1] == 'gpt-6.3-astra'\n"
                "out_file = args[args.index('-o') + 1]\n"
                "with open(out_file, 'w') as f:\n"
                "    json.dump({'verdict': 'pass', 'summary': 'Clean PIT check', 'blocking': [], 'cleanup': [], 'pit_measurements': [{'source': 'features/f1.py', 'decision_clock': '14:45 CT', 'measured_evidence': 'static lag verified'}]}, f)\n"
            )
            fake_codex.chmod(0o755)
            cfg_file = root / "clover.yaml"
            cfg_file.write_text(
                yaml.safe_dump(
                    {
                        "agents": {
                            "codex-audit": {
                                "provider": "codex",
                                "bin": str(fake_codex),
                                "model": "gpt-6.3-astra",
                            }
                        },
                        "pools": {"audit": {"concurrency": 2, "agent": "codex-audit"}},
                    }
                )
            )
            db_path = root / "clover.db"
            rc = clover_main(
                [
                    "--db",
                    str(db_path),
                    "--config",
                    str(cfg_file),
                    "audit",
                    "--spec",
                    str(spec_file),
                    "--paths",
                    "features/f1.py",
                    "--note",
                    "Smoke audit check",
                ]
            )
            self.assertEqual(rc, 0)
            store = Store(str(db_path))
            tickets = store.list_tickets(project="standalone_proj", kind="step")
            self.assertEqual(len(tickets), 1)
            self.assertEqual(tickets[0]["pool"], "audit")
            self.assertEqual(tickets[0]["status"], "closed")
            self.assertEqual(tickets[0]["resolution"], "done")
            store.close()

            # Verify pre/post git-dirty guard fails loudly if a read-only auditor writes a file
            subprocess.run(["git", "-C", str(res_dir), "init", "-q"], check=True)
            subprocess.run(["git", "-C", str(res_dir), "config", "user.name", "Test"], check=True)
            subprocess.run(["git", "-C", str(res_dir), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(res_dir), "add", "."], check=True)
            subprocess.run(["git", "-C", str(res_dir), "commit", "-q", "-m", "init"], check=True)
            dirty_codex = root / "dirty_codex"
            dirty_codex.write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                "from pathlib import Path\n"
                "args = sys.argv[1:]\n"
                "Path('features/sneaky_write.py').write_text('oops = 1\\n')\n"
                "out_file = args[args.index('-o') + 1]\n"
                "with open(out_file, 'w') as f:\n"
                "    json.dump({'verdict': 'pass', 'summary': 'ok', 'blocking': [], 'cleanup': [], 'pit_measurements': [{'source': 'f1', 'decision_clock': '14:45 CT', 'measured_evidence': 'ok'}]}, f)\n"
            )
            dirty_codex.chmod(0o755)
            dirty_cfg = root / "clover_dirty.yaml"
            dirty_cfg.write_text(
                yaml.safe_dump(
                    {
                        "agents": {"codex-audit": {"provider": "codex", "bin": str(dirty_codex)}},
                        "pools": {"audit": {"concurrency": 1, "agent": "codex-audit"}},
                    }
                )
            )
            with self.assertRaises(RuntimeError) as ctx:
                clover_main(["--db", str(db_path), "--config", str(dirty_cfg), "audit", "--spec", str(spec_file)])
            self.assertIn("Read-only auditor modified files", str(ctx.exception))

    def test_09_project_board_and_open_dedupe(self) -> None:
        from clover.board import discover_projects, format_board, match_project_windows, resolve_project

        with tempfile.TemporaryDirectory(prefix="clover_board_") as tmp:
            root = Path(tmp)
            p1 = root / "alpha-1d"
            p1.mkdir()
            (p1 / "project_spec.yaml").write_text(
                yaml.safe_dump({"project_id": "alpha_1d", "research_dir": str(p1)})
            )
            (p1 / "STATUS.md").write_text(
                "# Project Status\n"
                "- **Phase:** Phase 2 — Feature Engineering\n"
                "- **Last Verified / Audit:** PASS (ste-123)\n"
                "- **Waiting on User:** Approve lag rule\n"
                "- **Next Step:** Run baseline walk-forward\n"
            )

            p2 = root / "unconfigured_proj"
            p2.mkdir()
            (p2 / "project_spec.yaml").write_text(
                yaml.safe_dump({"project_id": "<project_name>", "research_dir": "~/research/<project_name>"})
            )

            projs = discover_projects(root)
            self.assertEqual([p["project_id"] for p in projs], ["alpha_1d", "unconfigured_proj"])
            self.assertTrue(projs[1]["placeholder_id"])

            # Resolve by folder name OR project_id (tolerating - vs _)
            self.assertEqual(resolve_project("alpha-1d", root)["project_id"], "alpha_1d")
            self.assertEqual(resolve_project("alpha_1d", root)["project_id"], "alpha_1d")

            fake_wins = [
                {
                    "session": "clover",
                    "window_index": "0",
                    "target": "clover:0",
                    "window_name": "alpha_1d",
                    "panes": [{"pane_index": "0", "cmd": "agy", "cwd": "/tmp/agy_alpha_1d", "start_cmd": ""}],
                },
                {
                    "session": "clover",
                    "window_index": "4",
                    "target": "clover:4",
                    "window_name": "<project_name>",
                    "panes": [
                        {
                            "pane_index": "1",
                            "cmd": "python3",
                            "cwd": str(p2),
                            "start_cmd": f"clover watch --spec {p2 / 'project_spec.yaml'}",
                        }
                    ],
                },
            ]
            self.assertEqual(len(match_project_windows(projs[0], fake_wins)), 1)
            self.assertEqual(match_project_windows(projs[1], fake_wins)[0]["target"], "clover:4")

            store = Store(str(root / "board.db"))
            board_txt = format_board(projects=projs, store=store, windows=fake_wins, research_root=str(root))
            self.assertIn("WAIT: Approve lag rule", board_txt)
            self.assertIn("[fix project_id in spec!]", board_txt)
            self.assertIn("clover:4", board_txt)
            store.close()

            rc_home = clover_main(["--db", str(root / "board.db"), "home", "--root", str(root), "--dry-run"])
            self.assertEqual(rc_home, 0)
            rc_reauth = clover_main(["--db", str(root / "board.db"), "reauth", "--root", str(root), "--dry-run"])
            self.assertEqual(rc_reauth, 0)

            # Verify disjoint-provider audit routing (gemini build -> codex only; claude build -> alternates codex/carbon)
            orch_cfg = {
                "agents": {
                    "claude-deep": {"provider": "claude"},
                    "gemini-deep": {"provider": "gemini"},
                    "gemini-carbon": {"provider": "gemini"},
                    "codex-audit": {"provider": "codex"},
                },
                "pools": {"audit": {"agents": ["codex-audit", "gemini-carbon"], "agent": "codex-audit"}},
            }
            st2 = Store(str(root / "disjoint.db"))
            orch2 = Orchestrator(store=st2, config=orch_cfg, ledger_path=str(root / "l.jsonl"))
            self.assertEqual(
                orch2._select_pool_agent(orch_cfg["pools"]["audit"], index_hint=1, exclude_provider="gemini"),
                "codex-audit",
            )
            self.assertEqual(
                orch2._select_pool_agent(orch_cfg["pools"]["audit"], index_hint=1, exclude_provider="claude"),
                "gemini-carbon",
            )
            st2.close()

    def test_10_wrong_chat_redirect_guard(self) -> None:
        with tempfile.TemporaryDirectory(prefix="clover_guard_") as tmp:
            root = Path(tmp)
            p_alpha = root / "alpha"
            p_beta = root / "beta_dir"
            p_alpha.mkdir()
            p_beta.mkdir()
            spec_a = p_alpha / "project_spec.yaml"
            spec_b = p_beta / "project_spec.yaml"
            spec_a.write_text(yaml.safe_dump({"project_id": "alpha", "research_dir": str(p_alpha)}))
            spec_b.write_text(yaml.safe_dump({"project_id": "beta_proj", "research_dir": str(p_beta)}))
            (p_beta / "STATUS.md").write_text("# Status\n- **Objective:** Build the Beta intraday model.\n")

            rendered_dir = root / "rendered"
            store = Store(str(root / "guard.db"))
            ctx_cfg = {"global_rules": [], "skills_manifests": [], "skill_dirs": [], "max_rule_bytes": 16_000}

            # Project-scoped chat gets the Wrong-Chat Redirect Guard listing sibling beta_proj (not itself)
            pf_a, proj_a, _ = write_operator_prompt(
                store=store, rendered_dir=rendered_dir, cwd=p_alpha, spec_path=spec_a, context_cfg=ctx_cfg
            )
            self.assertEqual(proj_a, "alpha")
            agy_a = (rendered_dir / "agy_alpha" / "GEMINI.md").read_text()
            self.assertIn("Wrong-Chat Redirect Guard", agy_a)
            self.assertIn("`beta_proj`", agy_a)
            self.assertIn("folder `beta_dir`", agy_a)
            self.assertIn("Build the Beta intraday model.", agy_a)
            self.assertNotIn("- **`alpha`**", agy_a)
            self.assertIn("Wrong-Chat Redirect Guard", pf_a.read_text())

            # Unscoped maint/quant chat (spec_path=None) stays exempt from the redirect guard
            _, proj_q, _ = write_operator_prompt(
                store=store, rendered_dir=rendered_dir, cwd=root, spec_path=None, context_cfg=ctx_cfg
            )
            self.assertEqual(proj_q, "quant")
            agy_q = (rendered_dir / "agy_quant" / "GEMINI.md").read_text()
            self.assertNotIn("Wrong-Chat Redirect Guard", agy_q)
            store.close()


if __name__ == "__main__":
    unittest.main()
