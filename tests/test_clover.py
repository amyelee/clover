"""End-to-end verification tests for Clover (zero external writes, mock LLM + real OS subprocesses)."""

from __future__ import annotations

import ast
import asyncio
import datetime
import json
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
from clover.curator import apply_curate_output
from clover.orchestrator import Orchestrator, format_leaderboard
from clover.runners import check_prd3_blackout
from clover.store import Store

CT = ZoneInfo("America/Chicago")
REPO_ROOT = Path(__file__).resolve().parent.parent


class TestCloverHarness(unittest.TestCase):
    def test_01_syntax_all_python_files(self) -> None:
        py_files = list((REPO_ROOT / "clover").glob("*.py")) + [Path(__file__)]
        self.assertGreaterEqual(len(py_files), 6)
        for f in py_files:
            ast.parse(f.read_text(), filename=str(f))

    def test_02_prd3_blackout_window(self) -> None:
        t_night = datetime.datetime(2026, 12, 10, 3, 15, tzinfo=CT)
        wake_ms = check_prd3_blackout(t_night)
        self.assertIsNotNone(wake_ms)
        t_day = datetime.datetime(2026, 12, 10, 9, 0, tzinfo=CT)
        self.assertIsNone(check_prd3_blackout(t_day))

    def test_03_parallel_scout_and_12_variant_sweep(self) -> None:
        with tempfile.TemporaryDirectory(prefix="clover_test_") as tmp:
            root = Path(tmp)
            db_path = root / "local_state" / "clover.db"
            ledger_path = root / "ledger.jsonl"
            research_dir = root / "research" / "elan_nextgen_1d"
            engine_dir = research_dir / "engine"
            engine_dir.mkdir(parents=True)
            locked_engine = engine_dir / "walk_forward.py"
            locked_engine.write_text("# Frozen Phase-0 walk-forward engine\nHORIZON = 1\n")

            spec_path = research_dir / "project_spec.yaml"
            spec_path.write_text(
                yaml.safe_dump(
                    {
                        "project_id": "elan_nextgen_1d",
                        "title": "Test 1d Model",
                        "research_dir": str(research_dir),
                        "target": {"name": "fexerp", "horizon_days": 1},
                        "decision_clock": {"time_ct": "14:40"},
                        "engine": {
                            "mode": "standalone_locked",
                            "host": "141htaaprd5.matcap.net",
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
                                "source_and_path": "/public/onepipeline/02_intermediate",
                                "pit_and_lag_rule": "bars < 14:40 CT",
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
                                "skill_name": "htus-pit-rules",
                                "description": "Use when reading htus_eod or htusfiles 14:40 CT snapshots.",
                                "body_markdown": "# HTUS 14:40 CT PIT Rules\n\nLag `htus_eod.csv` by 1d for 14:40 CT CTC.",
                                "source_learning_ids": open_ids,
                            }
                        ],
                        "memory_bullets": ["htus_eod.csv holds 15:45 CT rewrites; always lag 1d for 14:40 CT CTC."],
                        "applied_learning_ids": open_ids,
                        "skipped_learning_ids": [],
                        "summary": "Distilled htus_eod lag rule into skill and memory.",
                    }

                vid = ctx["variant_id"]
                vdir = Path(ctx["variant_dir"])

                if step_kind == "build":
                    if vid == "rogue_tamper":
                        # Attempt illegal write to locked Phase-0 engine!
                        locked_engine.write_text("# TAMPERED!\n")
                    bt_script = vdir / "run_bt.py"
                    sharpe = 0.85 if vid == "baseline_v2" else (1.12 if "good" in vid else 0.72)
                    osr2 = 0.0015 if vid == "baseline_v2" else (0.0028 if "good" in vid else 0.0009)
                    alpha = 2.1 if vid == "baseline_v2" else (3.6 if "good" in vid else 1.4)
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
                        "lags_and_transforms": "strict < 14:40 CT",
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
                                    "issue": "htus_eod unlagged at 14:40 CT",
                                    "fix": "lag by 1 trading day",
                                }
                            ],
                            "cleanup": [],
                            "pit_measurements": [],
                            "summary": "Unlagged htus_eod column.",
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
                                "source": "htusfiles/*1440.csv",
                                "decision_clock": "14:40 CT",
                                "measured_evidence": "2026-12-01..05 match pre-14:40 snapshot",
                            }
                        ],
                        "summary": "Clean PIT and purge.",
                    }

                if step_kind == "summarize":
                    metrics = json.loads((vdir / "metrics.json").read_text())
                    is_base = vid == "baseline_v2"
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
                        "variant_id": "baseline_v2",
                        "feature_family": "baseline",
                        "title": "ELAN v2 Anchor",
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

            # Verify 'needs_fix' automatically reopened build & passed on audit round 2!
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

            # Verify leaderboard, FTS5 recall, and automatic skill/memory curation!
            board = format_leaderboard("elan_nextgen_1d", ledger_path=str(ledger_path))
            self.assertIn("plateau: 4 of 5 beat baseline", board)
            self.assertIn("isolated spike (1 of 2 beat baseline)", board)

            hits = store.recall("htus_eod", project="elan_nextgen_1d")
            self.assertGreaterEqual(len(hits), 1)

            curated_skill = root / "curated_skills" / "htus-pit-rules" / "SKILL.md"
            self.assertTrue(curated_skill.is_file())
            self.assertIn("name: htus-pit-rules", curated_skill.read_text())
            self.assertTrue((root / "CLOVER_MEMORY.md").is_file())
            self.assertTrue((db_path.parent / "curator_ledger.jsonl").is_file())
            store.close()

    def test_04_context_skills_and_chat_launcher(self) -> None:
        # Verify real prd5 GEMINI.md + ~/.gemini/config/skills.json + clover/skills discovery
        ctx = discover_context("/flashdata/alee/git3/onepipeline")
        skill_names = {s["name"] for s in ctx["skills"]}
        self.assertIn("clover-quant-workflow", skill_names)
        self.assertIn("onepipeline-debugging", skill_names)
        self.assertIn("timing-model-feature-sourcing", skill_names)
        rule_names = {p.name for p in ctx["rules"]}
        self.assertIn("GEMINI.md", rule_names)
        self.assertIn("AGENTS.md", rule_names)

        bundle = render_system_bundle(role_markdown="# Test Role", cwd="/flashdata/alee/git3/onepipeline")
        self.assertIn("## Active Rules & Guidelines", bundle)
        self.assertIn("## Available Skills (Progressive Disclosure)", bundle)
        self.assertIn("clover-quant-workflow", bundle)

        claude_argv = build_chat_launch(
            provider="claude",
            cwd=Path("/flashdata/alee/alee/clover"),
            rendered_prompt_path=Path("/tmp/op.md"),
            model="opus",
            session_name="clover:elan_nextgen_1d",
            continue_last=True,
            add_dirs=["/flashdata/alee"],
        )
        self.assertIn("--system-prompt-snapshot", claude_argv)
        self.assertIn("off", claude_argv)
        self.assertIn("--continue", claude_argv)

        codex_argv = build_chat_launch(
            provider="codex",
            cwd=Path("/flashdata/alee/alee/clover"),
            rendered_prompt_path=Path("/tmp/op.md"),
            model="o3",
        )
        self.assertIn('experimental_instructions_file="/tmp/op.md"', codex_argv)

    def test_05_live_prompt_refresh_and_watch_sidebar(self) -> None:
        with tempfile.TemporaryDirectory(prefix="clover_live_") as tmp:
            root = Path(tmp)
            db_path = root / "state" / "clover.db"
            rendered_dir = db_path.parent / "rendered"
            skills_dir = root / "skills"
            mem_file = root / "CLOVER_MEMORY.md"
            spec_file = root / "spec.yaml"
            spec_file.write_text(yaml.safe_dump({"project_id": "elan_nextgen_1d", "research_dir": str(root)}))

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
            self.assertEqual(proj, "elan_nextgen_1d")
            self.assertNotIn("vrp-pit-skill", prompt_file.read_text())

            # Curating a new skill + memory bullet automatically refreshes operator_elan_nextgen_1d.md
            lid = store.create_ticket(
                project="elan_nextgen_1d",
                kind="learn",
                title="IAP unrevised",
                body="Use IAP instead of VIX for 14:40 CT.",
            )
            cur_res = apply_curate_output(
                curate_out={
                    "skill_updates": [
                        {
                            "skill_name": "vrp-pit-skill",
                            "description": "Pre-14:40 CT VRP rules.",
                            "body_markdown": "# VRP Rules\nUse IAP.",
                            "source_learning_ids": [lid],
                        }
                    ],
                    "memory_bullets": ["IAP is the unrevised 15:00 VIX bar."],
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
            self.assertIn("IAP is the unrevised 15:00 VIX bar.", refreshed_text)

            # Direct creation of a new SKILL.md on disk is also picked up by refresh_rendered_prompts
            direct_skill = skills_dir / "direct-edit-skill" / "SKILL.md"
            direct_skill.parent.mkdir(parents=True, exist_ok=True)
            direct_skill.write_text("---\nname: direct-edit-skill\ndescription: Added directly.\n---\n\nBody.\n")
            updated_files = refresh_rendered_prompts(store=store, rendered_dir=rendered_dir, context_cfg=ctx_cfg)
            self.assertEqual(updated_files, [prompt_file])
            self.assertIn("direct-edit-skill", prompt_file.read_text())
            # Idempotent second call touches nothing
            self.assertEqual(refresh_rendered_prompts(store=store, rendered_dir=rendered_dir, context_cfg=ctx_cfg), [])

            # Verify watch frame rendering and workspace --dry-run
            frame = format_watch_frame(
                store=store,
                cfg={"pools": {"scout": {"concurrency": 12}}, "context": ctx_cfg, "curator": {"memory_file": str(mem_file)}},
                cwd=root,
                project="elan_nextgen_1d",
                ledger_path=str(root / "empty_ledger.jsonl"),
                last_sync_at="20:30:00",
            )
            self.assertIn("CLOVER LIVE | elan_nextgen_1d", frame)
            self.assertIn("Auto-sync: synced 20:30:00", frame)
            store.close()

            rc = clover_main(["--db", str(db_path), "workspace", "--spec", str(spec_file), "--dry-run"])
            self.assertEqual(rc, 0)

    def test_06_gemini_agy_adapter_and_multi_model_routing(self) -> None:
        gemini_argv = build_chat_launch(
            provider="gemini",
            cwd=Path("/flashdata/alee/alee/clover"),
            rendered_prompt_path=Path("/tmp/op.md"),
            model="gemini-pro",
            continue_last=True,
            add_dirs=["/flashdata/alee"],
        )
        self.assertEqual(gemini_argv[0], "agy")
        self.assertIn("--model", gemini_argv)
        self.assertIn("--continue", gemini_argv)
        self.assertIn("/flashdata/alee/alee/clover", gemini_argv)

        with tempfile.TemporaryDirectory(prefix="clover_agy_test_") as tmp:
            root = Path(tmp)
            fake_agy = root / "fake_agy"
            fake_agy.write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                "args = sys.argv[1:]\n"
                "assert '-p' in args and '--output-format' in args and '--json-schema' in args\n"
                "settings = json.loads(args[args.index('--settings') + 1])\n"
                "assert 'write_file(/htaa)' in settings['permissions']['deny']\n"
                "print(json.dumps({'structured_output': {\n"
                "  'angle': 'VRP', 'existing_overlap': 'none',\n"
                "  'candidates': [{\n"
                "    'variant_id': 'gem_cand_1', 'feature_family': 'vrp',\n"
                "    'title': 'Gemini VRP', 'definition_and_formula': 'IAP^2 - RV',\n"
                "    'source_and_path': '/hi/taa_files/htus.csv', 'pit_and_lag_rule': '14:40 CT',\n"
                "    'role': 'regime', 'priority': 'high', 'data_changed': True\n"
                "  }]\n"
                "}}))\n"
            )
            fake_agy.chmod(0o755)

            spec_file = root / "spec.yaml"
            spec_file.write_text(
                yaml.safe_dump(
                    {
                        "project_id": "elan_nextgen_1d",
                        "research_dir": str(root / "res"),
                        "target": {"name": "fexerp", "horizon_days": 1},
                        "decision_clock": {"time_ct": "14:40"},
                    }
                )
            )
            store = Store(str(root / "clover.db"))
            cfg = {
                "agents": {
                    "gemini-scout": {"provider": "gemini", "bin": str(fake_agy), "effort": "medium"},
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
            # 1. Run real subprocess test through _run_agy
            camp = orch.enqueue_scout_fanout(spec_path=str(spec_file), angles=["VRP"])
            asyncio.run(orch.run_until_idle())
            scouts = store.list_tickets(kind="step")
            self.assertEqual(scouts[0]["output"]["candidates"][0]["variant_id"], "gem_cand_1")

            # 2. Verify round-robin + explicit per-variant agent override on sweep enqueue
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


if __name__ == "__main__":
    unittest.main()
