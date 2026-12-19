"""Agent CLI adapters (claude, gemini/agy, codex, command, mock), boundary guards, and backtest executors."""

from __future__ import annotations

import asyncio
import datetime
import glob
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from clover.context import render_system_bundle
from clover.schemas import SCHEMAS_BY_STEP, validate_against_schema

CT = ZoneInfo("America/Chicago")


def _augmented_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """Ensure ~/.nvm node binaries (claude, codex) and ~/.local/bin (uv) are on PATH."""
    env = dict(os.environ)
    nvm_bins = sorted(glob.glob(str(Path.home() / ".nvm/versions/node/*/bin")), reverse=True)
    prepend = nvm_bins + [str(Path.home() / ".local/bin")]
    env["PATH"] = ":".join(prepend + [env.get("PATH", "")])
    if extra_env:
        env.update(extra_env)
    return env


def snapshot_locked_hashes(locked_paths: list[str]) -> dict[str, str]:
    """Compute SHA-256 hashes for all locked engine/target files or directories."""
    hashes: dict[str, str] = {}
    for raw in locked_paths:
        p = Path(raw)
        if p.is_file():
            hashes[str(p.resolve())] = hashlib.sha256(p.read_bytes()).hexdigest()
        elif p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file() and "__pycache__" not in child.parts:
                    hashes[str(child.resolve())] = hashlib.sha256(child.read_bytes()).hexdigest()
        else:
            hashes[str(p)] = "<MISSING>"
    return hashes


def diff_locked_hashes(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Return human-readable violations if any locked file was modified, added, or removed."""
    violations: list[str] = []
    for path, old_hash in before.items():
        new_hash = after.get(path)
        if new_hash != old_hash:
            violations.append(f"locked file modified or removed: {path}")
    for path in after:
        if path not in before:
            violations.append(f"unexpected file created inside locked directory: {path}")
    return violations


async def _exec_subprocess(
    argv: list[str],
    *,
    cwd: str,
    stdin_text: str = "",
    timeout_sec: int = 900,
    log_path: Path | None = None,
    extra_env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    """Run an OS subprocess in its own process group (setsid) with timeout cleanup."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
        env=_augmented_env(extra_env),
        start_new_session=True,
    )
    try:
        out_b, err_b = await asyncio.wait_for(
            proc.communicate(stdin_text.encode("utf-8") if stdin_text else None),
            timeout=timeout_sec,
        )
    except asyncio.TimeoutError:
        try:
            os.killpg(proc.pid, 15)
        except ProcessLookupError:
            pass
        await proc.wait()
        raise TimeoutError(f"subprocess timed out after {timeout_sec}s: {' '.join(argv[:3])}")

    stdout_str = out_b.decode("utf-8", errors="replace")
    stderr_str = err_b.decode("utf-8", errors="replace")
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(
            f"$ {' '.join(argv)}\n--- STDOUT ---\n{stdout_str}\n--- STDERR ---\n{stderr_str}\n"
        )
    return proc.returncode or 0, stdout_str, stderr_str


class AgentRunner:
    """Dispatches structured step prompts to claude, codex, custom CLI, or a test mock."""

    def __init__(
        self,
        agents_cfg: dict[str, dict[str, Any]],
        prompts_dir: Path,
        context_cfg: dict[str, Any] | None = None,
        mock_handler: Callable[[str, str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self.agents_cfg = agents_cfg
        self.prompts_dir = prompts_dir
        self.context_cfg = context_cfg
        self.mock_handler = mock_handler

    async def run_step(
        self,
        *,
        step_kind: str,
        agent_name: str,
        prompt: str,
        cwd: str,
        add_dirs: list[str] | None = None,
        write_allowed: bool = False,
        allow_bash_in_readonly: bool = True,
        log_path: Path | None = None,
        timeout_sec: int = 900,
        step_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        schema = SCHEMAS_BY_STEP[step_kind]
        cfg = self.agents_cfg.get(agent_name)
        if not cfg:
            raise ValueError(f"unknown agent profile {agent_name!r} in clover config")

        provider = cfg.get("provider", agent_name)
        role_file = self.prompts_dir / f"{step_kind}.md"
        raw_role = role_file.read_text() if role_file.is_file() else ""
        rendered_system = render_system_bundle(
            role_markdown=raw_role,
            cwd=cwd,
            context_cfg=self.context_cfg,
        )

        if provider == "mock":
            if self.mock_handler is None:
                raise RuntimeError("mock provider selected without a mock_handler")
            result = self.mock_handler(step_kind, prompt, {**(step_context or {}), "_system_prompt": rendered_system})
        elif provider == "claude":
            with tempfile.TemporaryDirectory(prefix="clover_sys_") as tmp_sys:
                sys_path = Path(tmp_sys) / f"{step_kind}_system.md"
                sys_path.write_text(rendered_system)
                result = await self._run_claude(
                    cfg=cfg,
                    role_file=sys_path,
                    prompt=prompt,
                    schema=schema,
                    cwd=cwd,
                    add_dirs=add_dirs or [],
                    write_allowed=write_allowed,
                    allow_bash_in_readonly=allow_bash_in_readonly,
                    log_path=log_path,
                    timeout_sec=timeout_sec,
                )
        elif provider in ("gemini", "agy"):
            result = await self._run_agy(
                cfg=cfg,
                role_text=rendered_system,
                prompt=prompt,
                schema=schema,
                cwd=cwd,
                add_dirs=add_dirs or [],
                write_allowed=write_allowed,
                allow_bash_in_readonly=allow_bash_in_readonly,
                log_path=log_path,
                timeout_sec=timeout_sec,
            )
        elif provider == "codex":
            result = await self._run_codex(
                cfg=cfg,
                role_text=rendered_system,
                prompt=prompt,
                schema=schema,
                cwd=cwd,
                write_allowed=write_allowed,
                log_path=log_path,
                timeout_sec=timeout_sec,
            )
        elif provider == "command":
            with tempfile.TemporaryDirectory(prefix="clover_sys_") as tmp_sys:
                sys_path = Path(tmp_sys) / f"{step_kind}_system.md"
                sys_path.write_text(rendered_system)
                result = await self._run_custom_command(
                    cfg=cfg,
                    role_file=sys_path,
                    prompt=prompt,
                    schema=schema,
                    cwd=cwd,
                    write_allowed=write_allowed,
                    log_path=log_path,
                    timeout_sec=timeout_sec,
                )
        else:
            raise ValueError(f"unsupported provider {provider!r}")

        # Controller-enforced schema & quant audit invariants
        errs = validate_against_schema(result, schema)
        if step_kind == "audit" and not errs:
            if result["verdict"] == "pass" and result["blocking"]:
                errs.append("audit returned verdict='pass' while blocking findings are non-empty")
            if (
                (step_context or {}).get("data_changed", True)
                and result["verdict"] == "pass"
                and not result["pit_measurements"]
            ):
                errs.append(
                    "audit returned verdict='pass' on data_changed=True without pit_measurements"
                )
        if errs:
            raise ValueError(f"{step_kind} output failed controller validation: {'; '.join(errs)}")
        return result

    async def _run_claude(
        self,
        *,
        cfg: dict[str, Any],
        role_file: Path,
        prompt: str,
        schema: dict[str, Any],
        cwd: str,
        add_dirs: list[str],
        write_allowed: bool,
        allow_bash_in_readonly: bool,
        log_path: Path | None,
        timeout_sec: int,
    ) -> dict[str, Any]:
        argv = [
            cfg.get("bin", "claude"),
            "-p",
            "Read the task specification on stdin and return valid structured JSON.",
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(schema),
            "--max-turns",
            str(cfg.get("max_turns", 30)),
            "--no-session-persistence",
            "--permission-prompts",
            "none",
        ]
        if role_file.is_file():
            argv.extend(["--append-system-prompt-file", str(role_file)])
        if cfg.get("model"):
            argv.extend(["--model", str(cfg["model"])])
        if cfg.get("effort"):
            argv.extend(["--effort", str(cfg["effort"])])
        for d in add_dirs:
            argv.extend(["--add-dir", d])

        if write_allowed:
            argv.extend(["--permission-mode", "acceptEdits"])
        else:
            tools = "Read,Grep,Glob,Bash" if allow_bash_in_readonly else "Read,Grep,Glob"
            argv.extend(
                [
                    "--tools",
                    tools,
                    "--disallowedTools",
                    "Write,Edit,MultiEdit,NotebookEdit",
                ]
            )

        rc, stdout_str, stderr_str = await _exec_subprocess(
            argv,
            cwd=cwd,
            stdin_text=prompt,
            timeout_sec=timeout_sec,
            log_path=log_path,
        )
        if rc != 0:
            raise RuntimeError(f"claude exited with code {rc}: {stderr_str[:400] or stdout_str[:400]}")
        envelope = json.loads(stdout_str)
        structured = envelope.get("structured_output")
        if not isinstance(structured, dict):
            raise RuntimeError(f"claude returned no structured_output: {stdout_str[:400]}")
        return structured

    async def _run_codex(
        self,
        *,
        cfg: dict[str, Any],
        role_text: str,
        prompt: str,
        schema: dict[str, Any],
        cwd: str,
        write_allowed: bool,
        log_path: Path | None,
        timeout_sec: int,
    ) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix="clover_codex_") as tmp:
            schema_path = Path(tmp) / "schema.json"
            out_path = Path(tmp) / "last_msg.json"
            schema_path.write_text(json.dumps(schema))

            sandbox = str(cfg.get("sandbox") or ("workspace-write" if write_allowed else "read-only"))
            argv = [
                cfg.get("bin", "codex"),
                "exec",
                "-C",
                cwd,
                "--skip-git-repo-check",
                "-c",
                'approval_policy="never"',
                "-s",
                sandbox,
                "--output-schema",
                str(schema_path),
                "-o",
                str(out_path),
            ]
            if cfg.get("model"):
                argv.extend(["-m", str(cfg["model"])])
            argv.append("-")

            combined_prompt = f"{role_text}\n\n---\n\n{prompt}" if role_text else prompt
            rc, stdout_str, stderr_str = await _exec_subprocess(
                argv,
                cwd=cwd,
                stdin_text=combined_prompt,
                timeout_sec=timeout_sec,
                log_path=log_path,
            )
            if rc != 0 or not out_path.is_file():
                raise RuntimeError(
                    f"codex exited with code {rc}: {stderr_str[:400] or stdout_str[:400]}"
                )
            return json.loads(out_path.read_text())

    async def _run_agy(
        self,
        *,
        cfg: dict[str, Any],
        role_text: str,
        prompt: str,
        schema: dict[str, Any],
        cwd: str,
        add_dirs: list[str],
        write_allowed: bool,
        allow_bash_in_readonly: bool,
        log_path: Path | None,
        timeout_sec: int,
    ) -> dict[str, Any]:
        """Antigravity CLI (`agy`) adapter for Gemini models in headless print mode."""
        extra_protected = [str(p) for p in (cfg.get("protected_paths") or [])]
        base_denies = [
            *(f"write_file({p})" for p in extra_protected),
            "command(sudo)",
            "command(crontab)",
            "command(git push)",
            "command(git reset --hard)",
            "command(rm -rf)",
        ]
        if write_allowed:
            settings_obj: dict[str, Any] = {
                "agentMode": "accept-edits",
                "toolPermission": "always-proceed",
                "allowNonWorkspaceAccess": True,
                "permissions": {
                    "allow": [f"write_file({cwd})"],
                    "deny": base_denies,
                },
            }
        else:
            ro_denies = [*base_denies, "write_file(/)"]
            if not allow_bash_in_readonly:
                ro_denies.append("command(*)")
            settings_obj = {
                "agentMode": "plan",
                "toolPermission": "always-proceed",
                "allowNonWorkspaceAccess": True,
                "permissions": {"deny": ro_denies},
            }

        with tempfile.TemporaryDirectory(prefix="clover_agy_") as tmp:
            schema_path = Path(tmp) / "schema.json"
            schema_path.write_text(json.dumps(schema))

            combined_prompt = f"{role_text}\n\n---\n\n{prompt}" if role_text else prompt
            argv = [
                cfg.get("bin", "agy"),
                "-p",
                combined_prompt,
                "--output-format",
                "json",
                "--json-schema",
                str(schema_path),
                "--settings",
                json.dumps(settings_obj),
            ]
            if cfg.get("model"):
                argv.extend(["--model", str(cfg["model"])])
            if cfg.get("effort"):
                argv.extend(["--effort", str(cfg["effort"])])
            for d in add_dirs:
                argv.extend(["--add-dir", d])

            rc, stdout_str, stderr_str = await _exec_subprocess(
                argv,
                cwd=cwd,
                timeout_sec=timeout_sec,
                log_path=log_path,
            )
            if rc != 0:
                msg = (stderr_str or stdout_str)[:400]
                if "sign in" in msg.lower() or "login" in msg.lower():
                    raise RuntimeError(
                        f"agy is not signed in on this host — run 'agy login' once in your terminal ({msg})"
                    )
                raise RuntimeError(f"agy exited with code {rc}: {msg}")

            envelope = json.loads(stdout_str)
            structured = envelope.get("structured_output") if isinstance(envelope, dict) else None
            if isinstance(structured, dict):
                return structured
            if isinstance(envelope, dict) and not validate_against_schema(envelope, schema):
                return envelope
            raise RuntimeError(f"agy returned no structured_output: {stdout_str[:400]}")

    async def _run_custom_command(
        self,
        *,
        cfg: dict[str, Any],
        role_file: Path,
        prompt: str,
        schema: dict[str, Any],
        cwd: str,
        write_allowed: bool,
        log_path: Path | None,
        timeout_sec: int,
    ) -> dict[str, Any]:
        """Generic adapter for Gemini CLI or custom API wrapper scripts."""
        with tempfile.TemporaryDirectory(prefix="clover_cmd_") as tmp:
            schema_path = Path(tmp) / "schema.json"
            out_path = Path(tmp) / "output.json"
            schema_path.write_text(json.dumps(schema))
            argv = [str(x) for x in cfg["command"]]
            rc, stdout_str, stderr_str = await _exec_subprocess(
                argv,
                cwd=cwd,
                stdin_text=prompt,
                timeout_sec=timeout_sec,
                log_path=log_path,
                extra_env={
                    "CLOVER_SCHEMA_FILE": str(schema_path),
                    "CLOVER_OUTPUT_FILE": str(out_path),
                    "CLOVER_ROLE_FILE": str(role_file),
                    "CLOVER_WRITE_ALLOWED": "1" if write_allowed else "0",
                },
            )
            if rc != 0:
                raise RuntimeError(f"custom command exited {rc}: {stderr_str[:400]}")
            raw = out_path.read_text() if out_path.is_file() else stdout_str
            return json.loads(raw)


def check_blackout_window(
    now_local: datetime.datetime | None = None,
    *,
    start_hour: int = 0,
    end_hour: int = 8,
    end_minute: int = 33,
    tz_name: str = "America/Chicago",
) -> int | None:
    """If inside a configured data-refresh blackout window, return wakeup epoch ms."""
    tz = ZoneInfo(tz_name)
    cur = now_local or datetime.datetime.now(tz)
    cur_mins = cur.hour * 60 + cur.minute
    start_mins = start_hour * 60
    end_mins = end_hour * 60 + end_minute
    if start_mins <= cur_mins < end_mins:
        wake = cur.replace(hour=end_hour, minute=end_minute, second=0, microsecond=0)
        return int(wake.timestamp() * 1000)
    return None


async def execute_backtest(
    *,
    entrypoint_command: str,
    variant_dir: Path,
    launch_policy: dict[str, Any],
) -> dict[str, Any]:
    """Execute an audited backtest step as a pure OS process (zero LLM tokens)."""
    mode = launch_policy.get("mode", "orchestrator_auto_under_30m")
    nice_prefix = launch_policy.get("nice_prefix", "nice -n 19 ionice -c3").strip()
    max_minutes = int(launch_policy.get("max_minutes", 30))
    log_path = variant_dir / "backtest.log"

    if mode == "manual_cmd":
        script_path = variant_dir / "run_backtest_manual.sh"
        script_path.write_text(f"#!/usr/bin/env bash\nset -euo pipefail\ncd {variant_dir}\n{nice_prefix} {entrypoint_command}\n")
        script_path.chmod(0o755)
        return {
            "status": "needs_human",
            "reason": f"launch_policy=manual_cmd: review and run {script_path}",
            "script_path": str(script_path),
        }

    if mode == "remote_ssh_throttled":
        bw = launch_policy.get("blackout_window")
        if isinstance(bw, dict):
            wake_ms = check_blackout_window(
                start_hour=int(bw.get("start_hour", 0)),
                end_hour=int(bw.get("end_hour", 8)),
                end_minute=int(bw.get("end_minute", 33)),
                tz_name=str(bw.get("tz", "America/Chicago")),
            )
            if wake_ms is not None:
                return {
                    "status": "defer",
                    "defer_until_ms": wake_ms,
                    "reason": str(bw.get("reason", "configured data-refresh blackout window")),
                }
        ssh_key = str(Path(launch_policy.get("ssh_key", "~/.ssh/id_ed25519")).expanduser())
        remote_host = launch_policy.get("remote_host")
        if not remote_host:
            return {"status": "needs_human", "reason": "remote_ssh_throttled requires launch_policy.remote_host"}
        proc_pat = str(launch_policy.get("process_pattern", "rmarkdown::render"))
        probe_argv = [
            "ssh",
            "-i",
            ssh_key,
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            "BatchMode=yes",
            remote_host,
            f"pgrep -fc '{proc_pat}' || true",
        ]
        rc, out_s, err_s = await _exec_subprocess(probe_argv, cwd=str(variant_dir), timeout_sec=15)
        if rc != 0:
            return {
                "status": "needs_human",
                "reason": f"remote ssh check failed ({err_s.strip()[:200]})",
            }
        active_renders = int((out_s.strip().splitlines() or ["0"])[-1] or 0)
        if active_renders >= int(launch_policy.get("max_remote_jobs", 3)) - 1:
            return {
                "status": "defer",
                "defer_until_ms": int((datetime.datetime.now().timestamp() + 300) * 1000),
                "reason": f"remote host already has {active_renders} active job(s); leaving headroom",
            }
        remote_cmd = f"cd {variant_dir} && {nice_prefix} {entrypoint_command}"
        exec_argv = [
            "ssh",
            "-i",
            ssh_key,
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            "BatchMode=yes",
            remote_host,
            remote_cmd,
        ]
        rc, _, stderr_s = await _exec_subprocess(
            exec_argv,
            cwd=str(variant_dir),
            timeout_sec=max_minutes * 60,
            log_path=log_path,
        )
    else:
        # Local execution under nice + ionice
        shell_cmd = f"{nice_prefix} {entrypoint_command}" if nice_prefix else entrypoint_command
        rc, _, stderr_s = await _exec_subprocess(
            ["bash", "-lc", shell_cmd],
            cwd=str(variant_dir),
            timeout_sec=max_minutes * 60,
            log_path=log_path,
        )

    if rc != 0:
        return {
            "status": "failed",
            "returncode": rc,
            "log_path": str(log_path),
            "error": stderr_s[-500:],
        }
    return {"status": "done", "returncode": 0, "log_path": str(log_path)}
