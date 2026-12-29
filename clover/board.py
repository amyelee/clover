"""Multi-project control plane: STATUS.md parser, cross-project board, and tab-safe switcher."""

from __future__ import annotations

import datetime
import json
import re
import sqlite3
import subprocess
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from clover.context import _clean_path
from clover.store import Store

CT = ZoneInfo("America/Chicago")

_BULLET_RE = re.compile(r"^\s*[-*]\s*\*\*([^*:]+?):?\*\*:?\s*(.+?)\s*$")


def is_placeholder_id(pid: str | None) -> bool:
    """Return True if project_id is unset or still contains a template placeholder like `<project_name>`."""
    if not pid:
        return True
    s = str(pid).strip()
    return not s or (s.startswith("<") and s.endswith(">"))


def parse_status_md(status_file: Path) -> dict[str, str]:
    """Extract structured summary fields from a project's `STATUS.md` handoff file."""
    if not status_file.is_file():
        return {}
    out: dict[str, str] = {}
    for raw in status_file.read_text(errors="replace").splitlines():
        m = _BULLET_RE.match(raw)
        if not m:
            continue
        key = m.group(1).strip().lower()
        val = m.group(2).strip()
        if "phase" in key:
            out["phase"] = val
        elif "wait" in key or "block" in key or "human" in key:
            out["waiting"] = val
        elif "next" in key:
            out["next"] = val
        elif "verif" in key or "audit" in key:
            out["verified"] = val
    return out


def _fallback_hint(proj_dir: Path) -> str:
    """When STATUS.md is not created yet, surface the most recently modified note/plan."""
    candidates: list[Path] = []
    for sub in ("results", "plans"):
        d = proj_dir / sub
        if d.is_dir():
            candidates.extend(d.glob("*.md"))
    if not candidates:
        return "(no STATUS.md yet)"
    newest = max(candidates, key=lambda p: p.stat().st_mtime)
    rel = f"{newest.parent.name}/{newest.name}"
    return f"latest: {rel}"


def discover_projects(
    research_root: str | Path,
    path_aliases: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Scan `<research_root>/*/project_spec.yaml` and assemble per-project metadata."""
    root = Path(research_root).expanduser()
    if not root.is_dir():
        return []

    projects: list[dict[str, Any]] = []
    for spec_file in sorted(root.glob("*/project_spec.yaml")):
        folder = spec_file.parent
        try:
            raw = yaml.safe_load(spec_file.read_text()) or {}
        except Exception:
            raw = {}
        raw_id = str(raw.get("project_id") or "").strip()
        placeholder = is_placeholder_id(raw_id)
        effective_id = folder.name if placeholder else raw_id

        res_dir_raw = str(raw.get("research_dir") or "").strip()
        if res_dir_raw and not is_placeholder_id(res_dir_raw) and "<" not in res_dir_raw:
            cand_dir = Path(res_dir_raw).expanduser()
            proj_dir = cand_dir if cand_dir.is_dir() else folder
        else:
            proj_dir = folder

        clean_dir = _clean_path(proj_dir, path_aliases)
        clean_spec = _clean_path(spec_file, path_aliases)
        status_info = parse_status_md(proj_dir / "STATUS.md")

        projects.append(
            {
                "project_id": effective_id,
                "raw_project_id": raw_id,
                "placeholder_id": placeholder,
                "folder_name": folder.name,
                "title": str(raw.get("title") or ""),
                "spec_path": clean_spec,
                "resolved_spec": str(spec_file.resolve()),
                "research_dir": clean_dir,
                "resolved_dir": str(proj_dir.resolve()),
                "status": status_info,
                "fallback_hint": _fallback_hint(proj_dir),
            }
        )
    return projects


def resolve_project(
    query: str,
    research_root: str | Path,
    path_aliases: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Match a project by `project_id` or folder name (tolerating `-` vs `_` and case)."""
    projects = discover_projects(research_root, path_aliases)
    if not projects:
        raise ValueError(f"No projects with project_spec.yaml found under {research_root}")

    def _norm(s: str) -> str:
        return s.strip().lower().replace("-", "_")

    q = _norm(query)
    for p in projects:
        if _norm(p["project_id"]) == q or _norm(p["folder_name"]) == q:
            return p
    avail = ", ".join(sorted({p["project_id"] for p in projects}))
    raise ValueError(f"Unknown project {query!r}. Available projects: {avail}")


def list_tmux_windows(env: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Inspect active tmux windows and panes safely (returns [] if tmux is not running)."""
    fmt = "#{session_name}\t#{window_index}\t#{window_name}\t#{pane_index}\t#{pane_current_command}\t#{pane_current_path}\t#{pane_start_command}"
    res = subprocess.run(
        ["tmux", "list-panes", "-a", "-F", fmt],
        capture_output=True,
        text=True,
        env=env,
    )
    if res.returncode != 0:
        return []

    by_win: dict[tuple[str, str], dict[str, Any]] = {}
    for line in res.stdout.splitlines():
        parts = line.split("\t", 6)
        if len(parts) < 7:
            continue
        sess, win_idx, win_name, pane_idx, cmd, cwd, start_cmd = parts
        key = (sess, win_idx)
        entry = by_win.setdefault(
            key,
            {
                "session": sess,
                "window_index": win_idx,
                "target": f"{sess}:{win_idx}",
                "window_name": win_name,
                "panes": [],
            },
        )
        entry["panes"].append(
            {
                "pane_index": pane_idx,
                "cmd": cmd,
                "cwd": cwd,
                "start_cmd": start_cmd,
            }
        )
    return list(by_win.values())


def window_has_live_chat(win: dict[str, Any]) -> bool:
    """Return True if the tmux window still has an active chat CLI pane (not just `clover watch`)."""
    chat_cmds = {"agy", "claude", "codex", "node"}
    for p in win.get("panes", []):
        if p.get("cmd") in chat_cmds:
            return True
        sc = p.get("start_cmd") or ""
        if " chat " in sc and p.get("cmd") not in {"bash", "zsh", "sh"}:
            return True
    return False


def find_latest_agy_conversation(
    *,
    project_id: str | None,
    research_dir: str | Path,
    summaries_db: Path | None = None,
    pins_path: Path | None = None,
) -> str | None:
    """Find the newest interactive `agy` conversation ID for this project (survives project_id renames)."""
    res_path = Path(research_dir).expanduser()
    valid_pid = project_id if not is_placeholder_id(project_id) else None

    # Honor explicit per-project conversation pins first (immune to placeholder workspace URIs)
    pfile = pins_path or (Path.home() / ".local" / "share" / "clover" / "chat_pins.json")
    if pfile.is_file():
        try:
            pins = json.loads(pfile.read_text(encoding="utf-8"))
            if isinstance(pins, dict):
                for key in (valid_pid, res_path.name, str(res_path)):
                    if key and isinstance(pins.get(key), str) and pins[key].strip():
                        return pins[key].strip()
        except Exception:
            pass

    db = summaries_db or (Path.home() / ".gemini" / "antigravity-cli" / "conversation_summaries.db")
    if not db.is_file():
        return None

    clover_root = Path(__file__).resolve().parent.parent
    if res_path.resolve() == clover_root:
        target_uris: set[str] = set()
    else:
        target_uris = {f"file://{res_path}", f"file://{res_path.resolve()}"}

    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = conn.execute(
            """
            SELECT conversation_id, preview, workspace_uris
            FROM conversation_summaries
            WHERE nesting_depth = 0 AND agent_name = '' AND killed = 0
            ORDER BY last_modified_time DESC
            """
        ).fetchall()
        conn.close()
    except Exception:
        return None

    worker_prefixes = (
        "# Quant ",
        "# Independent Quant ",
        "Audit the following",
        "# Clover ",
        "# Literature ",
    )
    fallback_hit: str | None = None
    for cid, preview, raw_uris in rows:
        prev = (preview or "").lstrip()
        if any(prev.startswith(wp) for wp in worker_prefixes):
            continue
        try:
            uris = set(json.loads(raw_uris or "[]"))
        except Exception:
            uris = set()
        if valid_pid and any(u.endswith(f"/agy_{valid_pid}") for u in uris):
            return str(cid)
        if fallback_hit is None and (uris & target_uris):
            fallback_hit = str(cid)
    return fallback_hit


def match_project_windows(
    proj: dict[str, Any],
    windows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Find all open tmux windows belonging to `proj` without false positives on placeholders."""
    matched: list[dict[str, Any]] = []
    pid = proj["project_id"]
    folder = proj["folder_name"]
    spec_variants = {proj["spec_path"], proj["resolved_spec"]}

    for w in windows:
        # If pane 0 (the chat pane) explicitly runs `agy_<other_project>`, trust pane 0's identity
        p0 = next((p for p in w["panes"] if p["pane_index"] == "0"), w["panes"][0] if w["panes"] else None)
        if p0 and "/agy_" in p0["cwd"]:
            p0_proj = p0["cwd"].rsplit("/agy_", 1)[-1]
            if not is_placeholder_id(p0_proj):
                if not proj["placeholder_id"] and p0_proj == pid:
                    matched.append(w)
                continue

        hit = False
        for pane in w["panes"]:
            sc = pane["start_cmd"]
            if any(sp and sp in sc for sp in spec_variants):
                hit = True
                break
        if not hit and not proj["placeholder_id"]:
            clean_wname = w["window_name"].removeprefix("[tmux]").strip()
            if clean_wname in {pid, folder}:
                hit = True
        if hit:
            matched.append(w)
    return matched


def format_board(
    *,
    projects: list[dict[str, Any]],
    store: Store,
    windows: list[dict[str, Any]],
    research_root: str,
) -> str:
    """Render a concise single-screen multi-project status board."""
    now_str = datetime.datetime.now(CT).strftime("%Y-%m-%d %H:%M:%S CT")
    lines = [
        f"=== CLOVER PROJECT BOARD | {now_str} ===",
        f"Research root: {research_root} ({len(projects)} project(s))",
        "",
        f"{'Project':<18} {'Tab':<11} {'State':<13} {'Audits':<12} {'Phase / Next Step'}",
        "-" * 96,
    ]
    if not projects:
        lines.append("  No projects found. Copy templates/project_spec.yaml into <research_root>/<project>/project_spec.yaml.")
        return "\n".join(lines)

    for p in projects:
        pid = p["project_id"]
        db_pid = p["raw_project_id"] if not p["placeholder_id"] else pid
        wins = match_project_windows(p, windows)
        if not wins:
            tab_str = "-"
        elif len(wins) == 1:
            tab_str = wins[0]["target"]
        else:
            tab_str = "DUP:" + ",".join(f"#{w['window_index']}" for w in wins)

        tickets = store.list_tickets(project=db_pid)
        running_n = sum(1 for t in tickets if t["status"] == "running")
        human_n = sum(1 for t in tickets if t["status"] == "needs_human")
        audits = [t for t in tickets if t["pool"] == "audit" and t["status"] in ("closed", "needs_human")]
        pass_n = sum(1 for t in audits if t["resolution"] == "done")
        fail_n = sum(1 for t in audits if t["resolution"] == "failed")

        if human_n > 0:
            state_str = "NEEDS HUMAN!"
        elif running_n > 0:
            state_str = f"RUNNING ({running_n})"
        elif len(wins) > 1:
            state_str = "DUP TABS!"
        elif wins:
            state_str = "OPEN"
        else:
            state_str = "closed"

        audit_str = f"{pass_n}ok/{fail_n}blk" if audits else "none"

        st = p["status"]
        summary_parts: list[str] = []
        if p["placeholder_id"]:
            summary_parts.append("[fix project_id in spec!]")
        wait_val = (st.get("waiting") or "").strip()
        if wait_val and not wait_val.lower().startswith(("none", "n/a", "-")):
            summary_parts.append(f"WAIT: {wait_val}")
        elif st.get("next"):
            prefix = f"{st['phase']} -> " if st.get("phase") else ""
            summary_parts.append(f"{prefix}{st['next']}")
        elif st.get("phase"):
            summary_parts.append(st["phase"])
        else:
            summary_parts.append(p["fallback_hint"])

        summary = " | ".join(summary_parts)
        if len(summary) > 48:
            summary = summary[:45] + "..."
        lines.append(f"{pid:<18.18} {tab_str:<11.11} {state_str:<13.13} {audit_str:<12.12} {summary}")

    lines.extend(
        [
            "-" * 96,
            "[QUICK COMMANDS]",
            "  clover open <project>         Jump to tab or launch (--fresh for blank chat; never duplicates)",
            "  clover close <project>        Close a project tab cleanly (0:home stays open)",
            "  clover reauth                 SSO login once + refresh all open tabs (--refresh-only skips login)",
            "  clover curate                 Distill open learnings into skills & CLOVER_MEMORY.md",
            "  clover status | attention     Queue & PIT alerts (auto-scoped inside project shell pane)",
            "  clover leaderboard            Ranked scorecard (--sort <metric>)",
            "",
            "[TMUX SHORTCUTS]",
            "  Ctrl+b 0        Back to 0:home      | Ctrl+b <num>    Switch to tab #",
            "  Ctrl+b arrows   Move between panes  | Ctrl+b z        Zoom / hide sidebars",
            "  Ctrl+b d        Detach safely       | clover          Reattach to 0:home anytime",
        ]
    )
    return "\n".join(lines)
