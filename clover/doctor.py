"""Host, NFS mount, CLI binary, and SQLite health check (`clover doctor`)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from clover.context import discover_context
from clover.runners import _augmented_env
from clover.store import Store


def _probe_mount(path: str, timeout_sec: int = 5) -> str:
    try:
        res = subprocess.run(
            ["timeout", str(timeout_sec), "ls", "-d", path],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 124:
            return f"HUNG (timed out after {timeout_sec}s)"
        return "ok" if res.returncode == 0 else f"missing/err (rc={res.returncode})"
    except Exception as exc:
        return f"error ({exc})"


def run_doctor(
    db_path: str,
    cwd: str,
    context_cfg: dict[str, Any] | None = None,
    doctor_cfg: dict[str, Any] | None = None,
) -> list[str]:
    """Run non-writing health checks across SQLite, CLIs, optional mounts, and skills."""
    lines = ["=== Clover Doctor ==="]
    env = _augmented_env()
    dcfg = doctor_cfg or {}

    # 1. SQLite DB check (warn if located on configured network/NFS prefixes)
    resolved_db = str(Path(db_path).expanduser().resolve()) if db_path != ":memory:" else ":memory:"
    nfs_prefixes = tuple(dcfg.get("nfs_prefixes") or ())
    on_nfs = bool(nfs_prefixes) and resolved_db.startswith(nfs_prefixes)
    store = Store(db_path)
    mode = store.conn.execute("PRAGMA journal_mode").fetchone()[0]
    open_learns = len(store.list_tickets(kind="learn", status="open"))
    store.close()
    nfs_warn = " [WARNING: move DB off NFS to local ext4!]" if on_nfs else " (local disk ok)"
    lines.append(f"[db]      {db_path} | journal_mode={mode}{nfs_warn} | open_learnings={open_learns}")

    # 2. Agent & tooling CLIs (Gemini/agy + Claude + Codex)
    for bin_name in ("agy", "claude", "codex", "uv", "Rscript"):
        found = shutil.which(bin_name, path=env.get("PATH"))
        lines.append(f"[bin]     {bin_name:<8}: {found or 'NOT FOUND'}")

    agy_bin = shutil.which("agy", path=env.get("PATH"))
    if agy_bin:
        agy_auth = subprocess.run(
            [agy_bin, "login", "--status"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        auth_txt = "signed in" if agy_auth.returncode == 0 else "NOT SIGNED IN (run `agy login` once)"
        lines.append(f"[auth]    agy     : {auth_txt}")

    # 3. Optional remote-worker SSH key check (configured in local clover.yaml)
    if dcfg.get("ssh_key"):
        ssh_key = Path(str(dcfg["ssh_key"])).expanduser()
        lines.append(f"[ssh]     {dcfg['ssh_key']}: {'present' if ssh_key.is_file() else 'missing'}")

    # 4. Optional bounded timeout probes on configured mounts
    for mount in dcfg.get("mounts") or []:
        lines.append(f"[mount]   {mount:<22}: {_probe_mount(str(mount), timeout_sec=5)}")

    # 5. Active rules, skills & curator ledger
    ctx = discover_context(cwd, context_cfg)
    curator_ledger = Path(db_path).expanduser().resolve().parent / "curator_ledger.jsonl"
    cur_count = len(curator_ledger.read_text().splitlines()) if curator_ledger.is_file() else 0
    lines.append(
        f"[context] {len(ctx['rules'])} active rule file(s), "
        f"{len(ctx['skills'])} progressive-disclosure skill(s), "
        f"{cur_count} curator ledger edit(s)"
    )
    return lines
