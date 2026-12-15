"""Automatic Hermes/Jobshop-style skill & memory curator with backups and SHA-256 ledger."""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from clover.context import CLOVER_ROOT, refresh_rendered_prompts
from clover.store import Store

CT = ZoneInfo("America/Chicago")
SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
MEMORY_CHAR_LIMIT = 4000


def _sha256_file(p: Path) -> str | None:
    if not p.is_file():
        return None
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _write_with_backup_and_audit(
    *,
    target_path: Path,
    new_content: str,
    action: str,
    learning_ids: list[str],
    backup_dir: Path,
    curator_ledger_path: Path,
) -> dict[str, Any]:
    """Backup prior file (if any), write atomically, and log before/after SHA-256."""
    before_sha = _sha256_file(target_path)
    ts_slug = datetime.datetime.now(CT).strftime("%Y%m%d_%H%M%S")

    if target_path.is_file():
        backup_dir.mkdir(parents=True, exist_ok=True)
        bak_path = backup_dir / f"{ts_slug}_{target_path.parent.name}_{target_path.name}.bak"
        bak_path.write_bytes(target_path.read_bytes())

    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_suffix(target_path.suffix + ".tmp")
    tmp_path.write_text(new_content)
    os.replace(tmp_path, target_path)
    after_sha = _sha256_file(target_path)

    entry = {
        "ts": datetime.datetime.now(CT).isoformat(),
        "action": action,
        "path": str(target_path),
        "before_sha256": before_sha,
        "after_sha256": after_sha,
        "learning_ids": learning_ids,
    }
    curator_ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with open(curator_ledger_path, "a") as f:
        f.write(json.dumps(entry) + "\n")
        f.flush()
    return entry


def format_skill_markdown(skill_name: str, description: str, body_markdown: str) -> str:
    """Render validated SKILL.md with strict YAML frontmatter."""
    if not SKILL_NAME_RE.match(skill_name):
        raise ValueError(f"invalid skill_name {skill_name!r} (must be lowercase hyphenated, <=63 chars)")
    clean_desc = " ".join(description.split()).strip()
    if not clean_desc or len(clean_desc) > 300:
        raise ValueError(f"invalid skill description length ({len(clean_desc)})")
    clean_body = body_markdown.strip()
    if not clean_body:
        raise ValueError("skill body_markdown cannot be empty")
    frontmatter = yaml.safe_dump(
        {"name": skill_name, "description": clean_desc},
        sort_keys=False,
    ).strip()
    return f"---\n{frontmatter}\n---\n\n{clean_body}\n"


def apply_curate_output(
    *,
    curate_out: dict[str, Any],
    store: Store,
    skills_root: Path | None = None,
    memory_file: Path | None = None,
    state_dir: Path | None = None,
    context_cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate and apply curated skill creations/patches and capped memory bullets."""
    s_root = (skills_root or (CLOVER_ROOT / "skills")).resolve()
    mem_path = (memory_file or (CLOVER_ROOT / "memory" / "CLOVER_MEMORY.md")).resolve()
    st_dir = state_dir or Path(store.db_path).resolve().parent if store.db_path != ":memory:" else (CLOVER_ROOT / ".state")
    backup_dir = Path(st_dir) / "curator_backups"
    curator_ledger = Path(st_dir) / "curator_ledger.jsonl"

    written_skills: list[str] = []
    for item in curate_out.get("skill_updates") or []:
        sname = str(item["skill_name"]).strip()
        rendered = format_skill_markdown(sname, item["description"], item["body_markdown"])
        target = s_root / sname / "SKILL.md"
        # Safety check: never escape skills_root (e.g., never touch ~/.hermes/skills/)
        if s_root not in target.resolve().parents:
            raise ValueError(f"refusing skill path outside {s_root}: {target}")
        action = "patch_skill" if target.is_file() else "create_skill"
        _write_with_backup_and_audit(
            target_path=target,
            new_content=rendered,
            action=action,
            learning_ids=item.get("source_learning_ids") or [],
            backup_dir=backup_dir,
            curator_ledger_path=curator_ledger,
        )
        written_skills.append(sname)

    memory_updated = False
    new_bullets = [b.strip().lstrip("- ").strip() for b in (curate_out.get("memory_bullets") or []) if b.strip()]
    if new_bullets:
        existing_lines: list[str] = []
        if mem_path.is_file():
            for line in mem_path.read_text().splitlines():
                if line.strip().startswith("- "):
                    existing_lines.append(line.strip()[2:].strip())
        seen = set(existing_lines)
        for b in new_bullets:
            if b not in seen:
                existing_lines.append(b)
                seen.add(b)
        header = "# Clover Shared Quant Memory (Auto-Curated, Capped at 4,000 chars)\n\n"
        # Keep newest bullets if approaching the 4,000-char cap (same discipline as Hermes MEMORY.md)
        while existing_lines:
            body = "\n".join(f"- {b}" for b in existing_lines) + "\n"
            if len(header) + len(body) <= MEMORY_CHAR_LIMIT:
                break
            existing_lines.pop(0)
        final_mem = header + ("\n".join(f"- {b}" for b in existing_lines) + "\n" if existing_lines else "")
        _write_with_backup_and_audit(
            target_path=mem_path,
            new_content=final_mem,
            action="update_memory",
            learning_ids=curate_out.get("applied_learning_ids") or [],
            backup_dir=backup_dir,
            curator_ledger_path=curator_ledger,
        )
        memory_updated = True

    for lid in curate_out.get("applied_learning_ids") or []:
        store.close_ticket(lid, resolution="applied", actor="curator")
    for lid in curate_out.get("skipped_learning_ids") or []:
        store.close_ticket(lid, resolution="skipped_noise", actor="curator")

    effective_ctx = dict(context_cfg or {})
    if skills_root is not None:
        effective_ctx["skill_dirs"] = [str(s_root)]
    if memory_file is not None:
        effective_ctx["global_rules"] = [
            str(Path.home() / ".gemini" / "config" / "GEMINI.md"),
            str(mem_path),
        ]
    refreshed = refresh_rendered_prompts(
        store=store,
        rendered_dir=Path(st_dir) / "rendered",
        context_cfg=effective_ctx,
    )

    return {
        "skills_written": written_skills,
        "memory_updated": memory_updated,
        "applied_count": len(curate_out.get("applied_learning_ids") or []),
        "skipped_count": len(curate_out.get("skipped_learning_ids") or []),
        "curator_ledger": str(curator_ledger),
        "prompts_refreshed": [str(p) for p in refreshed],
    }
