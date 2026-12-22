"""Parallel multi-pool ticket scheduler and quant workflow state transitions."""

from __future__ import annotations

import asyncio
import datetime
import json
import subprocess
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

import yaml

from clover.context import CLOVER_ROOT
from clover.curator import apply_curate_output
from clover.ledger import DEFAULT_LEDGER_PATH, append_record, read_ledger
from clover.runners import (
    AgentRunner,
    diff_locked_hashes,
    execute_backtest,
    snapshot_locked_hashes,
)
from clover.store import Store

CT = ZoneInfo("America/Chicago")

DEFAULT_CONFIG: dict[str, Any] = {
    "agents": {
        "gemini-deep": {"provider": "gemini", "model": "gemini-4-neon-high"},
        "gemini-fast": {"provider": "gemini", "model": "gemini-3.8-flash-high"},
        "claude-fast": {"provider": "claude", "model": "sonnet", "max_turns": 25},
        "claude-deep": {"provider": "claude", "model": "opus", "max_turns": 35},
        "codex-audit": {"provider": "codex", "max_turns": 30},
        "mock": {"provider": "mock"},
    },
    "pools": {
        "scout": {"concurrency": 10, "agent": "gemini-fast"},
        "build": {"concurrency": 6, "agents": ["claude-deep", "gemini-deep"], "agent": "claude-deep"},
        "audit": {"concurrency": 6, "agent": "codex-audit"},
        "py-backtest": {"concurrency": 4},
        "r-backtest": {"concurrency": 2},
        "summarize": {"concurrency": 6, "agent": "gemini-fast"},
        "curate": {"concurrency": 1, "agent": "claude-deep"},
    },
    "curator": {
        "auto_curate": True,
        "min_open_learnings": 3,
    },
}


DEFAULT_LOCAL_CONFIG_PATH = Path.home() / ".config" / "clover" / "clover.yaml"


def load_clover_config(config_path: str | Path | None = None) -> dict[str, Any]:
    """Load Clover config, auto-merging ~/.config/clover/clover.yaml when present."""
    cfg: dict[str, Any] = json.loads(json.dumps(DEFAULT_CONFIG))
    candidates = [DEFAULT_LOCAL_CONFIG_PATH]
    if config_path:
        candidates.append(Path(config_path))
    for cand in candidates:
        if cand.is_file():
            user_cfg = yaml.safe_load(cand.read_text()) or {}
            agents = {**cfg["agents"], **(user_cfg.get("agents") or {})}
            pools = {**cfg["pools"], **(user_cfg.get("pools") or {})}
            cfg = {**cfg, **user_cfg, "agents": agents, "pools": pools}
    if cfg.get("protected_paths"):
        for ag in cfg["agents"].values():
            if isinstance(ag, dict) and "protected_paths" not in ag:
                ag["protected_paths"] = list(cfg["protected_paths"])
    return cfg


def load_project_spec(spec_path: str | Path) -> dict[str, Any]:
    p = Path(spec_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"project_spec.yaml not found: {p}")
    spec = yaml.safe_load(p.read_text()) or {}
    spec["_spec_path"] = str(p)
    return spec


class Orchestrator:
    """Drives parallel scout fan-outs and build->audit->backtest->summarize sweeps."""

    def __init__(
        self,
        *,
        store: Store,
        config: dict[str, Any] | None = None,
        prompts_dir: Path | None = None,
        ledger_path: str = DEFAULT_LEDGER_PATH,
        mock_handler: Callable[[str, str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self.store = store
        self.config = config or load_clover_config()
        self.prompts_dir = prompts_dir or (Path(__file__).resolve().parent.parent / "prompts")
        self.ledger_path = ledger_path
        self.skills_root = Path(self.config.get("curator", {}).get("skills_root") or (CLOVER_ROOT / "skills"))
        self.memory_file = Path(
            self.config.get("curator", {}).get("memory_file")
            or (CLOVER_ROOT / "memory" / "CLOVER_MEMORY.md")
        )
        self.runner = AgentRunner(
            agents_cfg=self.config["agents"],
            prompts_dir=self.prompts_dir,
            context_cfg=self.config.get("context"),
            mock_handler=mock_handler,
        )

    def enqueue_scout_fanout(
        self,
        *,
        spec_path: str,
        angles: list[str],
        campaign_title: str = "Scout Fan-Out",
    ) -> str:
        """Create N parallel read-only scout tickets under one campaign."""
        spec = load_project_spec(spec_path)
        project_id = spec["project_id"]
        campaign_id = self.store.create_ticket(
            project=project_id,
            kind="campaign",
            title=campaign_title,
            fields={"mode": "scout", "spec_path": spec["_spec_path"], "total_angles": len(angles)},
        )
        for idx, angle in enumerate(angles, 1):
            self.store.create_ticket(
                project=project_id,
                kind="step",
                pool="scout",
                parent_id=campaign_id,
                title=f"Scout [{idx}/{len(angles)}]: {angle[:60]}",
                body=angle,
                fields={
                    "step_kind": "scout",
                    "spec_path": spec["_spec_path"],
                    "angle": angle,
                },
            )
        return campaign_id

    def export_scouted_candidates(self, campaign_id: str, out_yaml: str | Path) -> int:
        """Aggregate completed scout step outputs into a sweep-ready YAML manifest."""
        steps = self.store.list_tickets(parent_id=campaign_id, kind="step")
        variants: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for s in steps:
            if s["status"] != "closed" or s["resolution"] != "done":
                continue
            for cand in s["output"].get("candidates", []):
                vid = cand["variant_id"]
                if vid in seen_ids:
                    continue
                seen_ids.add(vid)
                variants.append(
                    {
                        "variant_id": vid,
                        "feature_family": cand["feature_family"],
                        "title": cand["title"],
                        "data_changed": cand.get("data_changed", True),
                        "priority": 1 if cand.get("priority") == "high" else 2,
                        "spec": (
                            f"{cand['title']}\n"
                            f"- Formula: {cand['definition_and_formula']}\n"
                            f"- Source: {cand['source_and_path']}\n"
                            f"- PIT/Lag rule: {cand['pit_and_lag_rule']}\n"
                            f"- Role: {cand['role']}"
                        ),
                    }
                )
        out_p = Path(out_yaml)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        camp = self.store.get_ticket(campaign_id)
        payload = {
            "campaign_title": f"Sweep from {campaign_id}",
            "project_spec": (camp or {}).get("fields", {}).get("spec_path", ""),
            "variants": variants,
        }
        out_p.write_text(yaml.safe_dump(payload, sort_keys=False))
        return len(variants)

    def enqueue_sweep(
        self,
        *,
        spec_path: str,
        variants: list[dict[str, Any]],
        campaign_title: str = "Hypothesis Sweep",
        max_fix_rounds: int = 2,
    ) -> str:
        """Enqueue M independent variant runs (build -> audit -> backtest -> summarize)."""
        spec = load_project_spec(spec_path)
        project_id = spec["project_id"]
        research_dir = Path(spec["research_dir"]).resolve()
        research_dir.mkdir(parents=True, exist_ok=True)

        engine_pool = spec.get("engine", {}).get("pool", "py-backtest")
        bt_pool = "r-backtest" if engine_pool == "r-backtest" else "py-backtest"

        campaign_id = self.store.create_ticket(
            project=project_id,
            kind="campaign",
            title=campaign_title,
            fields={
                "mode": "sweep",
                "spec_path": spec["_spec_path"],
                "total_variants": len(variants),
            },
        )

        # Prevent two concurrent active runs on the same variant_id in one project
        active_vids = {
            r["fields"].get("variant_id")
            for r in self.store.list_tickets(project=project_id, kind="run")
            if r["status"] in ("open", "in_progress", "waiting")
        }

        for idx, v in enumerate(variants):
            vid = str(v["variant_id"])
            if vid in active_vids:
                continue
            active_vids.add(vid)
            family = str(v["feature_family"])
            title = str(v.get("title", vid))
            task_spec = str(v["spec"])
            priority = int(v.get("priority", 2))
            data_changed = bool(v.get("data_changed", True))
            trial_status = str(v.get("trial_status", "valid_trial"))
            build_agent = self._select_pool_agent(
                self.config["pools"]["build"],
                index_hint=idx,
                override=v.get("agent"),
            )

            variant_dir = research_dir / "variants" / vid
            variant_dir.mkdir(parents=True, exist_ok=True)

            common_fields = {
                "spec_path": spec["_spec_path"],
                "variant_id": vid,
                "feature_family": family,
                "variant_title": title,
                "variant_dir": str(variant_dir),
                "task_spec": task_spec,
                "data_changed": data_changed,
                "max_fix_rounds": max_fix_rounds,
                "trial_status_hint": trial_status,
                "build_agent": build_agent,
            }

            run_id = self.store.create_ticket(
                project=project_id,
                kind="run",
                parent_id=campaign_id,
                title=f"{vid}: {title}",
                priority=priority,
                fields=common_fields,
            )
            build_id = self.store.create_ticket(
                project=project_id,
                kind="step",
                pool="build",
                parent_id=run_id,
                priority=priority,
                title=f"Build {vid}",
                body=task_spec,
                fields={**common_fields, "step_kind": "build", "fix_round": 0},
            )
            audit_id = self.store.create_ticket(
                project=project_id,
                kind="step",
                pool="audit",
                parent_id=run_id,
                priority=priority,
                title=f"Audit {vid}",
                body=task_spec,
                fields={
                    **common_fields,
                    "step_kind": "audit",
                    "build_step_id": build_id,
                    "fix_round": 0,
                },
            )
            bt_id = self.store.create_ticket(
                project=project_id,
                kind="step",
                pool=bt_pool,
                parent_id=run_id,
                priority=priority,
                title=f"Backtest {vid}",
                fields={
                    **common_fields,
                    "step_kind": "backtest",
                    "build_step_id": build_id,
                    "audit_step_id": audit_id,
                },
            )
            sum_id = self.store.create_ticket(
                project=project_id,
                kind="step",
                pool="summarize",
                parent_id=run_id,
                priority=priority,
                title=f"Summarize {vid}",
                fields={
                    **common_fields,
                    "step_kind": "summarize",
                    "build_step_id": build_id,
                    "audit_step_id": audit_id,
                    "backtest_step_id": bt_id,
                },
            )
            self.store.add_edge(audit_id, build_id, "blocks")
            self.store.add_edge(bt_id, audit_id, "blocks")
            self.store.add_edge(sum_id, bt_id, "blocks")
            self.store.update_fields_and_output(
                run_id,
                fields={
                    "step_ids": {
                        "build": build_id,
                        "audit": audit_id,
                        "backtest": bt_id,
                        "summarize": sum_id,
                    }
                },
            )
        return campaign_id

    def approve_unverified_pit(self, run_or_step_id: str, note: str = "") -> None:
        """Human override when an unverified_pit assumption is explicitly accepted by the operator."""
        t = self.store.get_ticket(run_or_step_id)
        if not t:
            raise ValueError(f"ticket not found: {run_or_step_id}")
        if t["kind"] == "run":
            audit_id = t["fields"]["step_ids"]["audit"]
            run_id = t["id"]
        else:
            audit_id = t["id"]
            run_id = t["parent_id"]

        audit_t = self.store.get_ticket(audit_id)
        out = dict((audit_t or {}).get("output") or {})
        out["verdict"] = "unverified_pit_approved"
        out["approval_note"] = note
        self.store.close_ticket(audit_id, resolution="done", output=out, actor="human")
        self.store.reopen_ticket(run_id, fields_patch={"escalation_reason": ""}, actor="human")

    async def run_until_idle(
        self,
        *,
        project: str | None = None,
        daemon: bool = False,
        poll_interval: float = 0.5,
    ) -> dict[str, int]:
        """Spawn bounded async worker pools and process all ready tickets concurrently."""
        self.store.recover_expired_leases()
        stats = {"completed_steps": 0, "escalations": 0, "reopens": 0}
        active_workers = 0
        stop_event = asyncio.Event()

        async def pool_worker(pool_name: str, slot_idx: int) -> None:
            nonlocal active_workers
            worker_id = f"{pool_name}-{slot_idx}"
            while not stop_event.is_set():
                ticket = self.store.claim_next(pool=pool_name, worker_id=worker_id, project=project)
                if ticket is None:
                    if not daemon and active_workers == 0 and not self._has_claimable_work(project):
                        stop_event.set()
                        return
                    await asyncio.sleep(poll_interval)
                    continue

                active_workers += 1
                try:
                    outcome = await self._execute_claimed_step(ticket, pool_name)
                    if outcome == "done":
                        stats["completed_steps"] += 1
                    elif outcome == "reopened":
                        stats["reopens"] += 1
                    elif outcome == "needs_human":
                        stats["escalations"] += 1
                finally:
                    active_workers -= 1

        tasks: list[asyncio.Task[None]] = []
        for pool_name, pcfg in self.config["pools"].items():
            conc = max(1, int(pcfg.get("concurrency", 1)))
            for i in range(conc):
                tasks.append(asyncio.create_task(pool_worker(pool_name, i + 1)))

        await asyncio.gather(*tasks)
        self._close_finished_campaigns(project)
        cur_cfg = self.config.get("curator") or {}
        if cur_cfg.get("auto_curate", True):
            open_learns = self.store.list_tickets(project=project, kind="learn", status="open")
            if len(open_learns) >= int(cur_cfg.get("min_open_learnings", 3)):
                cur_res = await self.run_curate_pass(project=project)
                stats["skills_curated"] = len(cur_res.get("skills_written") or [])
        return stats

    def _has_claimable_work(self, project: str | None) -> bool:
        for pool_name in self.config["pools"]:
            # Peek without claiming via SQL
            ts = int(datetime.datetime.now().timestamp() * 1000)
            proj_sql = "AND t.project = ?" if project else ""
            params: list[Any] = [pool_name, ts]
            if project:
                params.append(project)
            row = self.store.conn.execute(
                f"""
                SELECT 1
                FROM tickets t
                WHERE t.pool = ?
                  AND t.status = 'open'
                  AND t.defer_until <= ?
                  {proj_sql}
                  AND NOT EXISTS (
                      SELECT 1 FROM edges e JOIN tickets b ON b.id = e.to_id
                      WHERE e.from_id = t.id AND e.kind = 'blocks'
                        AND NOT (b.status = 'closed' AND b.resolution = 'done')
                  )
                LIMIT 1
                """,
                params,
            ).fetchone()
            if row is not None:
                return True
        return False

    def _close_finished_campaigns(self, project: str | None) -> None:
        for camp in self.store.list_tickets(project=project, kind="campaign", status="open"):
            children = self.store.list_tickets(parent_id=camp["id"])
            if children and all(c["status"] == "closed" for c in children):
                self.store.close_ticket(camp["id"], resolution="done")

    def _select_pool_agent(
        self,
        pool_cfg: dict[str, Any],
        *,
        index_hint: int = 0,
        override: str | None = None,
        exclude_provider: str | None = None,
    ) -> str:
        """Pick per-variant override, disjoint-provider round-robin from `agents`, or fallback to `agent`."""
        if override:
            return str(override)
        agents_list = pool_cfg.get("agents")
        if isinstance(agents_list, list) and agents_list:
            candidates = [str(a) for a in agents_list]
            if exclude_provider:
                agents_cfg = self.config.get("agents") or {}
                disjoint = [a for a in candidates if (agents_cfg.get(a) or {}).get("provider") != exclude_provider]
                if disjoint:
                    candidates = disjoint
            return candidates[index_hint % len(candidates)]
        return str(pool_cfg["agent"])

    async def _execute_claimed_step(self, ticket: dict[str, Any], pool_name: str) -> str:
        fields = ticket["fields"]
        step_kind = fields["step_kind"]
        spec = load_project_spec(fields["spec_path"])
        locked_files = [str(x) for x in (spec.get("engine", {}).get("locked_files") or [])]
        before_hashes = snapshot_locked_hashes(locked_files)
        pool_cfg = self.config["pools"][pool_name]

        try:
            if step_kind == "scout":
                res = await self._run_scout(ticket, spec, pool_cfg)
                self.store.close_ticket(ticket["id"], resolution="done", output=res)
                return "done"

            variant_dir = Path(fields["variant_dir"])
            logs_dir = variant_dir / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)

            if step_kind == "build":
                fix_r = int(fields.get("fix_round", 0))
                shared_digest = self._shared_project_digest(spec["project_id"])
                prompt = (
                    f"Project spec path: {spec['_spec_path']}\n"
                    f"Isolated variant workspace (write ONLY inside this directory): {variant_dir}\n"
                    f"Variant ID: {fields['variant_id']} (family: {fields['feature_family']})\n"
                    f"{shared_digest}\n"
                    f"Task specification:\n{ticket['body']}\n"
                )
                chosen_builder = self._select_pool_agent(
                    pool_cfg,
                    override=fields.get("build_agent"),
                )
                out = await self.runner.run_step(
                    step_kind="build",
                    agent_name=chosen_builder,
                    prompt=prompt,
                    cwd=str(variant_dir),
                    add_dirs=[str(Path(spec["research_dir"]).resolve())],
                    write_allowed=True,
                    log_path=logs_dir / f"build_r{fix_r}.log",
                    step_context=fields,
                )
                self._enforce_locked_hashes(before_hashes, locked_files)
                self.store.close_ticket(ticket["id"], resolution="done", output=out)
                return "done"

            if step_kind == "audit":
                build_t = self.store.get_ticket(fields["build_step_id"])
                build_out = (build_t or {}).get("output") or {}
                fix_r = int(fields.get("fix_round", 0))
                data_changed = bool(fields.get("data_changed", True))
                tier_line = (
                    "Run BOTH Tier-1 static review AND Tier-2 empirical PIT/snapshot probes."
                    if data_changed
                    else "Run Tier-1 static code, purge/look-ahead, and boundary review."
                )
                # Independent fresh session: pass ONLY spec + files_touched, never builder excuses
                audit_prompt = (
                    f"Audit this variant independently (strictly read-only).\n"
                    f"- Project spec: {spec['_spec_path']}\n"
                    f"- Variant workspace: {variant_dir}\n"
                    f"- Original task spec:\n{fields['task_spec']}\n\n"
                    f"- Files touched by builder: {json.dumps(build_out.get('files_touched', []))}\n"
                    f"- Entrypoint command: {build_out.get('entrypoint_command', '')}\n"
                    f"- Audit tier: {tier_line}\n"
                )
                build_agent = fields.get("build_agent") or (build_t or {}).get("fields", {}).get("build_agent")
                build_provider = (self.config.get("agents", {}).get(str(build_agent or "")) or {}).get("provider")
                chosen_auditor = self._select_pool_agent(
                    pool_cfg,
                    index_hint=int(fields.get("variant_index", 0)),
                    override=fields.get("audit_agent"),
                    exclude_provider=build_provider,
                )
                before_git = self._git_porcelain(Path(spec["research_dir"]).resolve())
                audit_out = await self.runner.run_step(
                    step_kind="audit",
                    agent_name=chosen_auditor,
                    prompt=audit_prompt,
                    cwd=str(variant_dir),
                    add_dirs=[str(Path(spec["research_dir"]).resolve())],
                    write_allowed=False,
                    allow_bash_in_readonly=data_changed,
                    log_path=logs_dir / f"audit_r{fix_r}.log",
                    step_context=fields,
                )
                self._enforce_locked_hashes(before_hashes, locked_files)
                self._enforce_readonly_git(Path(spec["research_dir"]).resolve(), before_git)
                self._record_audit_learnings(spec["project_id"], fields["variant_id"], audit_out)
                verdict = audit_out["verdict"]

                if verdict == "pass" or (
                    verdict == "fix_cleanup"
                    and not audit_out["blocking"]
                    and not audit_out["cleanup"]
                ):
                    self.store.close_ticket(ticket["id"], resolution="done", output=audit_out)
                    return "done"

                if verdict == "unverified_pit":
                    self.store.mark_needs_human(
                        ticket["id"],
                        reason=f"unverified_pit: {audit_out['summary']}",
                        output=audit_out,
                    )
                    return "needs_human"

                max_fix = int(fields.get("max_fix_rounds", 2))
                if fix_r < max_fix:
                    next_round = fix_r + 1
                    findings = json.dumps(
                        {"blocking": audit_out["blocking"], "cleanup": audit_out["cleanup"]},
                        indent=2,
                    )
                    new_build_body = (
                        f"{fields['task_spec']}\n\n"
                        f"=== INDEPENDENT AUDITOR FINDINGS (FIX ROUND {next_round}) ===\n"
                        f"Fix every blocking and in-scope cleanup finding below and re-run smoke checks:\n"
                        f"{findings}"
                    )
                    self.store.reopen_ticket(
                        fields["build_step_id"],
                        body=new_build_body,
                        fields_patch={"fix_round": next_round},
                    )
                    self.store.reopen_ticket(
                        ticket["id"],
                        fields_patch={"fix_round": next_round},
                    )
                    self.store.update_fields_and_output(ticket["id"], output=audit_out)
                    return "reopened"

                self.store.mark_needs_human(
                    ticket["id"],
                    reason=f"audit {verdict} persisted after {max_fix} fix round(s): {audit_out['summary']}",
                    output=audit_out,
                )
                return "needs_human"

            if step_kind == "backtest":
                build_t = self.store.get_ticket(fields["build_step_id"])
                build_out = (build_t or {}).get("output") or {}
                bt_res = await execute_backtest(
                    entrypoint_command=build_out["entrypoint_command"],
                    variant_dir=variant_dir,
                    launch_policy=spec.get("launch_policy") or {},
                )
                self._enforce_locked_hashes(before_hashes, locked_files)
                if bt_res["status"] == "defer":
                    self.store.defer_ticket(
                        ticket["id"], bt_res["defer_until_ms"], bt_res["reason"]
                    )
                    return "deferred"
                if bt_res["status"] == "needs_human":
                    self.store.mark_needs_human(ticket["id"], reason=bt_res["reason"], output=bt_res)
                    return "needs_human"
                if bt_res["status"] != "done":
                    self.store.mark_needs_human(
                        ticket["id"],
                        reason=f"backtest failed (rc={bt_res.get('returncode')}): {bt_res.get('error', '')[:200]}",
                        output=bt_res,
                    )
                    return "needs_human"
                self.store.close_ticket(ticket["id"], resolution="done", output=bt_res)
                return "done"

            if step_kind == "summarize":
                build_t = self.store.get_ticket(fields["build_step_id"])
                audit_t = self.store.get_ticket(fields["audit_step_id"])
                build_out = (build_t or {}).get("output") or {}
                audit_out = (audit_t or {}).get("output") or {}
                artifact_path = str(
                    (variant_dir / build_out["output_artifact"]).resolve()
                    if not Path(build_out["output_artifact"]).is_absolute()
                    else Path(build_out["output_artifact"])
                )
                sum_prompt = (
                    f"Extract standardized scorecard metrics for completed backtest.\n"
                    f"- Project spec: {spec['_spec_path']}\n"
                    f"- Variant ID: {fields['variant_id']} (family: {fields['feature_family']})\n"
                    f"- Trial status hint: {fields.get('trial_status_hint', 'valid_trial')}\n"
                    f"- Output artifact path: {artifact_path}\n"
                    f"- Variant directory: {variant_dir}\n"
                )
                sum_out = await self.runner.run_step(
                    step_kind="summarize",
                    agent_name=self._select_pool_agent(pool_cfg),
                    prompt=sum_prompt,
                    cwd=str(variant_dir),
                    add_dirs=[str(Path(spec["research_dir"]).resolve())],
                    write_allowed=False,
                    log_path=logs_dir / "summarize.log",
                    step_context=fields,
                )
                self._enforce_locked_hashes(before_hashes, locked_files)

                # Controller appends to ledger atomically (agents never write ledger directly)
                aud_verdict = audit_out.get("verdict", "pass")
                if aud_verdict not in ("pass", "fix_cleanup", "unverified_pit_approved"):
                    aud_verdict = "pass"
                ledger_row = append_record(
                    {
                        "timestamp": datetime.datetime.now(CT).isoformat(),
                        "agent_harness": "clover",
                        "project_id": spec["project_id"],
                        "feature_family": fields["feature_family"],
                        "variant_id": fields["variant_id"],
                        "variant_desc": fields["variant_title"],
                        "trial_status": sum_out["trial_status"],
                        "auditor_verdict": aud_verdict,
                        "engine_mode": spec.get("engine", {}).get("mode", "standalone_locked"),
                        "cache_or_input_id": spec.get("engine", {}).get("cache_or_snapshot_id", ""),
                        "artifact_path": artifact_path,
                        "metrics": sum_out["metrics"],
                        "decision": sum_out["decision"],
                        "note": sum_out["note"],
                    },
                    ledger_path=self.ledger_path,
                )
                final_out = {**sum_out, "ledger_row": ledger_row}
                self.store.close_ticket(ticket["id"], resolution="done", output=final_out)
                if ticket.get("parent_id"):
                    self.store.close_ticket(ticket["parent_id"], resolution="done", output=final_out)
                return "done"

            raise ValueError(f"unknown step_kind {step_kind!r}")

        except Exception as exc:
            self.store.mark_needs_human(
                ticket["id"], reason=f"{step_kind} exception: {exc}"
            )
            return "needs_human"

    def _shared_project_digest(self, project_id: str) -> str:
        """Build a compact cross-agent digest of recent verified PIT facts & active sibling variants."""
        learns = self.store.list_tickets(project=project_id, kind="learn")[-12:]
        runs = self.store.list_tickets(project=project_id, kind="run")[-15:]
        parts: list[str] = []
        if runs:
            sibs = [f"{r['fields'].get('variant_id')} ({r['status']})" for r in runs]
            parts.append("Sibling variants in project: " + ", ".join(sibs))
        if learns:
            parts.append(
                "Recent shared project learnings / PIT probes:\n"
                + "\n".join(f"  - {n['body']}" for n in learns)
            )
        return ("\n" + "\n".join(parts) + "\n") if parts else ""

    def _record_audit_learnings(
        self, project_id: str, variant_id: str, audit_out: dict[str, Any]
    ) -> None:
        """Auto-capture empirical PIT measurements and blocking audit traps for cross-agent reuse."""
        existing_bodies = {
            n["body"] for n in self.store.list_tickets(project=project_id, kind="learn")
        }
        for pm in audit_out.get("pit_measurements") or []:
            note = f"[PIT Verified] {pm['source']} @ {pm['decision_clock']}: {pm['measured_evidence']}"
            if note not in existing_bodies:
                existing_bodies.add(note)
                self.store.create_ticket(
                    project=project_id,
                    kind="learn",
                    title=note[:100],
                    body=note,
                    fields={"source": "auto_pit", "variant_id": variant_id},
                    actor="auditor",
                )
        for blk in audit_out.get("blocking") or []:
            note = f"[Audit Trap:{blk['category']}] {blk['issue']} -> Fix: {blk['fix']}"
            if note not in existing_bodies:
                existing_bodies.add(note)
                self.store.create_ticket(
                    project=project_id,
                    kind="learn",
                    title=note[:100],
                    body=note,
                    fields={"source": "auto_audit", "variant_id": variant_id},
                    actor="auditor",
                )

    @staticmethod
    def _git_porcelain(repo_dir: Path) -> str | None:
        """Return git status --porcelain (ignoring logs/) if repo_dir is inside a git repo."""
        res = subprocess.run(
            ["git", "-C", str(repo_dir), "status", "--porcelain"],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            return None
        lines = [
            ln for ln in res.stdout.splitlines()
            if "/logs/" not in ln and not ln[3:].startswith("logs/")
        ]
        return "\n".join(lines)

    @classmethod
    def _enforce_readonly_git(cls, repo_dir: Path, before: str | None) -> None:
        """Fail loudly if a read-only auditor created, modified, or deleted repo files."""
        if before is None:
            return
        after = cls._git_porcelain(repo_dir)
        if after != before:
            raise RuntimeError(
                f"Read-only auditor modified files under {repo_dir}!\n"
                f"Before:\n{before or '(clean)'}\nAfter:\n{after or '(clean)'}"
            )

    async def run_curate_pass(self, *, project: str | None = None) -> dict[str, Any]:
        """Distill open learnings into Clover SKILL.md files and capped CLOVER_MEMORY.md."""
        open_learns = self.store.list_tickets(project=project, kind="learn", status="open")
        if not open_learns:
            return {"skills_written": [], "memory_updated": False, "applied_count": 0, "skipped_count": 0}

        existing_skills_text = []
        if self.skills_root.is_dir():
            for smd in sorted(self.skills_root.glob("*/SKILL.md")):
                refs_dir = smd.parent / "references"
                ref_names = sorted(p.name for p in refs_dir.glob("*.md")) if refs_dir.is_dir() else []
                ref_note = f"\n*(references/: {', '.join(ref_names)})*" if ref_names else ""
                existing_skills_text.append(f"### `{smd.parent.name}`{ref_note}\n{smd.read_text()}")
        cur_mem_raw = self.memory_file.read_text() if self.memory_file.is_file() else ""
        cur_mem_display = cur_mem_raw if cur_mem_raw else "(empty)"

        learn_lines = [f"- ID `{n['id']}` ({n['project']}): {n['body']}" for n in open_learns[:50]]
        prompt = (
            "Curate the open learnings below into modular Clover skills (`SKILL.md` / `references/*.md`) "
            "and/or compact memory bullets.\n\n"
            "## Open Learnings\n"
            + "\n".join(learn_lines)
            + f"\n\n## Current CLOVER_MEMORY.md ({len(cur_mem_raw)}/4000 chars)\n"
            + cur_mem_display
            + "\n\n## Existing Clover Skills (full text, modifiable via section patches)\n"
            + ("\n\n".join(existing_skills_text) if existing_skills_text else "(none)")
        )
        pool_cfg = self.config["pools"].get("curate", {"agent": "claude-deep"})
        curate_out = await self.runner.run_step(
            step_kind="curate",
            agent_name=self._select_pool_agent(pool_cfg),
            prompt=prompt,
            cwd=str(CLOVER_ROOT),
            write_allowed=False,
            allow_bash_in_readonly=False,
            step_context={"open_learning_ids": [n["id"] for n in open_learns[:50]]},
        )
        cur_cfg = self.config.get("curator") or {}
        return apply_curate_output(
            curate_out=curate_out,
            store=self.store,
            skills_root=self.skills_root,
            memory_file=self.memory_file,
            context_cfg=self.config.get("context"),
            max_shrink_ratio=float(cur_cfg.get("max_shrink_ratio", 0.25)),
            auto_git_commit=bool(cur_cfg.get("auto_git_commit", True)),
        )

    async def run_standalone_audit(
        self,
        *,
        spec_path: str | Path,
        paths: list[str] | None = None,
        note: str = "",
        agent_override: str | None = None,
        data_changed: bool = True,
    ) -> dict[str, Any]:
        """Run an independent read-only cross-model audit on interactive/ad-hoc project files."""
        spec = load_project_spec(spec_path)
        project_id = spec["project_id"]
        research_dir = Path(str(spec["research_dir"])).expanduser().resolve()
        logs_dir = research_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)

        target_paths = list(paths or [])
        if not target_paths:
            for default_sub in ("engine", "features", "scripts"):
                if (research_dir / default_sub).exists():
                    target_paths.append(default_sub)
        if not target_paths:
            target_paths = ["."]

        locked_files = [str(p) for p in spec.get("engine", {}).get("locked_files", [])]
        before_hashes = snapshot_locked_hashes(locked_files)
        before_git = self._git_porcelain(research_dir)

        tier_line = (
            "Run BOTH Tier-1 static review AND Tier-2 empirical PIT/snapshot probes."
            if data_changed
            else "Run Tier-1 static code, purge/look-ahead, and boundary review."
        )
        audit_prompt = (
            "Audit the following project files independently (strictly read-only).\n"
            f"- Project spec: {spec['_spec_path']}\n"
            f"- Research workspace: {research_dir}\n"
            f"- Target paths to audit: {json.dumps(target_paths)}\n"
            f"- Scope note: {note or '(general PIT, look-ahead, and correctness audit)'}\n"
            f"- Audit tier: {tier_line}\n"
        )

        pool_cfg = self.config["pools"].get("audit", {"agent": "codex-audit"})
        chosen_auditor = self._select_pool_agent(pool_cfg, override=agent_override)
        label = ", ".join(target_paths[:3]) + (" ..." if len(target_paths) > 3 else "")
        ticket_id = self.store.create_ticket(
            project=project_id,
            kind="step",
            pool="audit",
            title=f"Standalone audit: {label}",
            body=note or f"Audit paths: {target_paths}",
            fields={"target_paths": target_paths, "data_changed": data_changed, "audit_agent": chosen_auditor},
        )
        self.store.claim_next(pool="audit", worker_id="standalone_audit", project=project_id)
        log_path = logs_dir / f"standalone_audit_{ticket_id}.log"

        try:
            audit_out = await self.runner.run_step(
                step_kind="audit",
                agent_name=chosen_auditor,
                prompt=audit_prompt,
                cwd=str(research_dir),
                add_dirs=[str(research_dir)],
                write_allowed=False,
                allow_bash_in_readonly=data_changed,
                log_path=log_path,
                step_context={"variant_id": f"standalone_{ticket_id}", "target_paths": target_paths, "data_changed": data_changed},
            )
            self._enforce_locked_hashes(before_hashes, locked_files)
            self._enforce_readonly_git(research_dir, before_git)
            self._record_audit_learnings(project_id, f"standalone_{ticket_id}", audit_out)
        except Exception as exc:
            self.store.close_ticket(ticket_id, resolution="failed", output={"error": str(exc)})
            raise

        verdict = audit_out["verdict"]
        if verdict == "pass" or (verdict == "fix_cleanup" and not audit_out["blocking"] and not audit_out["cleanup"]):
            self.store.close_ticket(ticket_id, resolution="done", output=audit_out)
        elif verdict == "unverified_pit":
            self.store.mark_needs_human(ticket_id, reason=f"unverified_pit: {audit_out['summary']}", output=audit_out)
        else:
            self.store.close_ticket(ticket_id, resolution="failed", output=audit_out)

        return {
            "ticket_id": ticket_id,
            "project_id": project_id,
            "agent": chosen_auditor,
            "log_path": str(log_path),
            **audit_out,
        }

    def _enforce_locked_hashes(
        self, before_hashes: dict[str, str], locked_files: list[str]
    ) -> None:
        if not locked_files:
            return
        after_hashes = snapshot_locked_hashes(locked_files)
        violations = diff_locked_hashes(before_hashes, after_hashes)
        if violations:
            raise RuntimeError("BOUNDARY VIOLATION: " + "; ".join(violations))

    async def _run_scout(
        self, ticket: dict[str, Any], spec: dict[str, Any], pool_cfg: dict[str, Any]
    ) -> dict[str, Any]:
        research_dir = Path(spec["research_dir"]).resolve()
        research_dir.mkdir(parents=True, exist_ok=True)
        logs_dir = research_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        shared_digest = self._shared_project_digest(spec["project_id"])
        catalog_line = (
            f"Raw data catalog: {spec['data_catalog_path']}\n"
            if spec.get("data_catalog_path")
            else ""
        )
        prompt = (
            f"Project spec: {spec['_spec_path']}\n"
            f"Target: {spec.get('target', {}).get('name')} "
            f"(horizon={spec.get('target', {}).get('horizon_days')}d, "
            f"decision_clock={spec.get('decision_clock', {}).get('time_ct', '')})\n"
            f"{catalog_line}"
            f"{shared_digest}\n"
            f"Scouting angle:\n{ticket['body']}\n"
        )
        return await self.runner.run_step(
            step_kind="scout",
            agent_name=self._select_pool_agent(pool_cfg),
            prompt=prompt,
            cwd=str(research_dir),
            write_allowed=False,
            log_path=logs_dir / f"{ticket['id']}.log",
            step_context=ticket["fields"],
        )


def format_leaderboard(project_id: str, ledger_path: str = DEFAULT_LEDGER_PATH, sort_key: str = "sharpe") -> str:
    """Render a compact ranked scorecard table across all active trials for project_id."""
    rows = [r for r in read_ledger(ledger_path) if r.get("project_id") == project_id]
    superseded = {r["supersedes"] for r in rows if r.get("supersedes")}
    live = [r for r in rows if r.get("id") not in superseded and r.get("trial_status") != "invalidated_bug"]
    if not live:
        return f"No ledger entries found for project '{project_id}' in {ledger_path}."

    live.sort(
        key=lambda r: float((r.get("metrics") or {}).get(sort_key, float("-inf"))),
        reverse=True,
    )
    lines = [
        f"Project: {project_id} ({len(live)} active runs, sorted by {sort_key})",
        f"{'Variant':<24} {'Family':<16} {'Status':<11} {'OSR2':>8} {'Sharpe':>7} {'Alpha':>7} {'CorProd':>8}  {'Multiple-Testing / Plateau'}",
        "-" * 116,
    ]
    for r in live:
        m = r.get("metrics") or {}
        osr2 = f"{m['osr2']:.4f}" if isinstance(m.get("osr2"), (int, float)) else "-"
        sharpe = f"{m['sharpe']:.2f}" if isinstance(m.get("sharpe"), (int, float)) else "-"
        alpha = f"{m['alpha_ann']:.2f}%" if isinstance(m.get("alpha_ann"), (int, float)) else "-"
        cor_p = (
            f"{m['cor_incumbent_capgarch']:.2f}"
            if isinstance(m.get("cor_incumbent_capgarch"), (int, float))
            else "-"
        )
        k_n = f"(k={r.get('family_trial_k', 0)}, N={r.get('project_trial_N', 0)}) {r.get('plateau_note', '')}"
        lines.append(
            f"{str(r.get('variant_id'))[:24]:<24} "
            f"{str(r.get('feature_family'))[:16]:<16} "
            f"{str(r.get('decision'))[:11]:<11} "
            f"{osr2:>8} {sharpe:>7} {alpha:>7} {cor_p:>8}  {k_n}"
        )
    return "\n".join(lines)
