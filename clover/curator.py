"""Automatic skill & memory curator with section patching, shrinkage guard, git versioning, and lint."""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from clover.context import CLOVER_ROOT, refresh_rendered_prompts
from clover.store import Store

CT = ZoneInfo("America/Chicago")
SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
REF_FILE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}\.md$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
REL_LINK_RE = re.compile(r"\]\(\./(references/[A-Za-z0-9_.-]+)\)")
TRAP_RE = re.compile(r"^\[Audit Trap:([^\]]+)\]")
MEMORY_CHAR_LIMIT = 4000


def _sha256_file(p: Path) -> str | None:
    if not p.is_file():
        return None
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _strip_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split leading YAML frontmatter from markdown body."""
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            try:
                meta = yaml.safe_load(text[4:end]) or {}
                body = text[end + 4:].lstrip("\n")
                return (meta if isinstance(meta, dict) else {}), body
            except Exception:
                pass
    return {}, text


def patch_markdown_section(
    existing_body: str,
    *,
    mode: str = "create_or_replace",
    section_heading: str | None = None,
    new_body: str = "",
) -> str:
    """Apply whole-body replacement, section append, or section replace without dropping sibling sections."""
    clean_new = new_body.strip()
    heading = (section_heading or "").strip()
    if heading and not heading.startswith("#"):
        heading = f"## {heading}"

    if mode == "create_or_replace":
        return clean_new
    if not existing_body.strip():
        if heading and not (clean_new.splitlines() and clean_new.splitlines()[0].strip().lower() == heading.lower()):
            return f"{heading}\n\n{clean_new}" if clean_new else heading
        return clean_new

    lines = existing_body.strip().splitlines()
    if not heading:
        return f"{existing_body.strip()}\n\n{clean_new}"

    h_match = HEADING_RE.match(heading)
    target_level = len(h_match.group(1)) if h_match else 2
    target_norm = heading.lower()

    # Track fenced code blocks (``` or ~~~) so `# comments` inside code aren't treated as headings
    start_idx: int | None = None
    end_idx = len(lines)
    fence_char: str | None = None
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            marker = stripped[:3]
            if fence_char is None:
                fence_char = marker
            elif fence_char == marker:
                fence_char = None
            continue
        if fence_char is not None:
            continue

        if start_idx is None:
            if stripped.lower() == target_norm:
                start_idx = idx
        else:
            m = HEADING_RE.match(stripped)
            if m and len(m.group(1)) <= target_level:
                end_idx = idx
                break

    # Avoid duplicating the heading if new_body already starts with it
    body_without_heading = clean_new
    if clean_new.splitlines() and clean_new.splitlines()[0].strip().lower() == target_norm:
        body_without_heading = "\n".join(clean_new.splitlines()[1:]).strip()

    if start_idx is None:
        return f"{existing_body.strip()}\n\n{heading}\n\n{body_without_heading}"

    before = lines[:start_idx]
    after = lines[end_idx:]
    if mode == "append_section":
        existing_sec = "\n".join(lines[start_idx:end_idx]).rstrip()
        merged_sec = f"{existing_sec}\n{body_without_heading}" if body_without_heading else existing_sec
    else:  # replace_section
        merged_sec = f"{heading}\n\n{body_without_heading}" if body_without_heading else heading

    chunks = []
    if before:
        chunks.append("\n".join(before).rstrip())
    chunks.append(merged_sec.strip())
    if after:
        chunks.append("\n".join(after).lstrip())
    return "\n\n".join(c for c in chunks if c)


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


def _maybe_git_commit(written_paths: list[Path], learning_ids: list[str]) -> str | None:
    """Create a local git commit scoped strictly to curated files (never Clover's own repo)."""
    if not written_paths:
        return None
    repo_top: Path | None = None
    for wp in written_paths:
        try:
            probe = subprocess.run(
                ["git", "-C", str(wp.parent), "rev-parse", "--show-toplevel"],
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError:
            return None
        if probe.returncode == 0:
            cand = Path(probe.stdout.strip()).resolve()
            if cand != CLOVER_ROOT.resolve():
                repo_top = cand
                break
    if repo_top is None:
        return None

    in_repo = [str(p.resolve()) for p in written_paths if repo_top in p.resolve().parents]
    if not in_repo:
        return None
    try:
        subprocess.run(["git", "-C", str(repo_top), "add", "--", *in_repo], capture_output=True, check=False)
        diff_chk = subprocess.run(
            ["git", "-C", str(repo_top), "diff", "--cached", "--quiet", "--", *in_repo],
            capture_output=True,
            check=False,
        )
        if diff_chk.returncode == 0:
            return None
        msg = f"Curate skills/memory ({len(learning_ids)} learning(s))"
        res = subprocess.run(
            ["git", "-C", str(repo_top), "commit", "-m", msg, "--", *in_repo],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            return None
        sha = subprocess.run(
            ["git", "-C", str(repo_top), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        return sha.stdout.strip() or None
    except OSError:
        return None


def format_skill_markdown(
    skill_name: str,
    description: str,
    body_markdown: str,
    *,
    last_verified: str | None = None,
) -> str:
    """Render validated SKILL.md with strict YAML frontmatter and last_verified date."""
    if not SKILL_NAME_RE.match(skill_name):
        raise ValueError(f"invalid skill_name {skill_name!r} (must be lowercase hyphenated, <=63 chars)")
    clean_desc = " ".join(description.split()).strip()
    if not clean_desc or len(clean_desc) > 300:
        raise ValueError(f"invalid skill description length ({len(clean_desc)})")
    clean_body = body_markdown.strip()
    if not clean_body:
        raise ValueError("skill body_markdown cannot be empty")
    verified_str = last_verified or datetime.datetime.now(CT).strftime("%Y-%m-%d")
    frontmatter = yaml.safe_dump(
        {"name": skill_name, "description": clean_desc, "last_verified": verified_str},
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
    max_shrink_ratio: float = 0.25,
    auto_git_commit: bool = True,
) -> dict[str, Any]:
    """Validate and apply curated skill creations/patches, shrinkage checks, memory promotions, and git commits."""
    s_root = (skills_root or (CLOVER_ROOT / "skills")).resolve()
    mem_path = (memory_file or (CLOVER_ROOT / "memory" / "CLOVER_MEMORY.md")).resolve()
    st_dir = (
        state_dir
        or (Path(store.db_path).resolve().parent if store.db_path != ":memory:" else (CLOVER_ROOT / ".state"))
    )
    backup_dir = Path(st_dir) / "curator_backups"
    pending_dir = Path(st_dir) / "pending_curations"
    curator_ledger = Path(st_dir) / "curator_ledger.jsonl"

    written_skills: list[str] = []
    written_paths: list[Path] = []
    staged_for_review: list[str] = []
    blocked_learning_ids: set[str] = set()

    for item in curate_out.get("skill_updates") or []:
        sname = str(item["skill_name"]).strip()
        if not SKILL_NAME_RE.match(sname):
            raise ValueError(f"invalid skill_name {sname!r} (must be lowercase hyphenated, <=63 chars)")
        mode = str(item.get("mode") or "create_or_replace").strip()
        section_heading = item.get("section_heading")
        ref_file = (item.get("reference_file") or "").strip()
        src_ids = list(item.get("source_learning_ids") or [])

        if ref_file:
            if not REF_FILE_RE.match(ref_file):
                raise ValueError(f"invalid reference_file {ref_file!r} (must match [a-z0-9][a-z0-9_-]*.md)")
            if not str(item.get("body_markdown") or "").strip():
                raise ValueError("reference body_markdown cannot be empty")
            target = s_root / sname / "references" / ref_file
            if s_root not in target.resolve().parents:
                raise ValueError(f"refusing reference path outside {s_root}: {target}")
            old_text = target.read_text(errors="replace") if target.is_file() else ""
            patched = patch_markdown_section(
                old_text, mode=mode, section_heading=section_heading, new_body=item["body_markdown"]
            )
            rendered = patched.rstrip() + "\n"
            # Ensure parent SKILL.md exists and points to the new reference file
            skill_md = s_root / sname / "SKILL.md"
            if not skill_md.is_file():
                stub = format_skill_markdown(
                    sname,
                    item["description"],
                    f"# {sname}\n\nSee [references/{ref_file}](./references/{ref_file}) for detailed notes.",
                )
                _write_with_backup_and_audit(
                    target_path=skill_md,
                    new_content=stub,
                    action="create_skill",
                    learning_ids=src_ids,
                    backup_dir=backup_dir,
                    curator_ledger_path=curator_ledger,
                )
                written_paths.append(skill_md)
        else:
            target = s_root / sname / "SKILL.md"
            if s_root not in target.resolve().parents:
                raise ValueError(f"refusing skill path outside {s_root}: {target}")
            old_text = target.read_text(errors="replace") if target.is_file() else ""
            _, old_body = _strip_frontmatter(old_text)
            merged_body = patch_markdown_section(
                old_body, mode=mode, section_heading=section_heading, new_body=item["body_markdown"]
            )
            rendered = format_skill_markdown(sname, item["description"], merged_body)

        # Shrinkage guard: never silently drop >25% of an existing non-trivial skill/reference
        if target.is_file() and len(old_text) >= 200 and len(rendered) < len(old_text) * (1.0 - max_shrink_ratio):
            pending_dir.mkdir(parents=True, exist_ok=True)
            ts_slug = datetime.datetime.now(CT).strftime("%Y%m%d_%H%M%S")
            staged_path = pending_dir / f"{ts_slug}_{sname}_{target.name}"
            staged_path.write_text(rendered)
            pct = round((1.0 - len(rendered) / len(old_text)) * 100, 1)
            rev_id = store.create_ticket(
                project="global",
                kind="run",
                title=f"Curator review: {sname}/{target.name}",
                body=f"Staged proposed update at {staged_path}",
                fields={"variant_id": f"curate:{sname}"},
                actor="curator",
            )
            store.mark_needs_human(
                rev_id,
                reason=f"shrinkage guard blocked {pct}% size drop on {target.name} (staged: {staged_path})",
                actor="curator",
            )
            staged_for_review.append(str(staged_path))
            blocked_learning_ids.update(src_ids)
            continue

        action = "patch_skill" if target.is_file() else "create_skill"
        _write_with_backup_and_audit(
            target_path=target,
            new_content=rendered,
            action=action,
            learning_ids=src_ids,
            backup_dir=backup_dir,
            curator_ledger_path=curator_ledger,
        )
        written_skills.append(f"{sname}/{ref_file}" if ref_file else sname)
        written_paths.append(target)

    memory_updated = False
    actually_promoted = 0
    new_bullets = [b.strip().removeprefix("- ").strip() for b in (curate_out.get("memory_bullets") or []) if b.strip()]
    # Never delete promoted bullets from memory if any destination skill update was blocked by shrinkage guard
    promoted_bullets = (
        set()
        if staged_for_review
        else {b.strip().removeprefix("- ").strip() for b in (curate_out.get("memory_promotions") or []) if b.strip()}
    )
    if new_bullets or promoted_bullets:
        existing_lines: list[str] = []
        if mem_path.is_file():
            for line in mem_path.read_text().splitlines():
                if line.strip().startswith("- "):
                    bullet = line.strip().removeprefix("- ").strip()
                    if bullet in promoted_bullets:
                        actually_promoted += 1
                    else:
                        existing_lines.append(bullet)
        added_any = False
        seen = set(existing_lines)
        for b in new_bullets:
            if b not in seen and b not in promoted_bullets:
                existing_lines.append(b)
                seen.add(b)
                added_any = True
        if added_any or actually_promoted > 0:
            header = "# Clover Shared Quant Memory (Auto-Curated, Capped at 4,000 chars)\n\n"
            while existing_lines:
                body = "\n".join(f"- {b}" for b in existing_lines) + "\n"
                if len(header) + len(body) <= MEMORY_CHAR_LIMIT:
                    break
                existing_lines.pop(0)
            final_mem = header + ("\n".join(f"- {b}" for b in existing_lines) + "\n" if existing_lines else "")
            mem_lids = [lid for lid in (curate_out.get("applied_learning_ids") or []) if lid not in blocked_learning_ids]
            _write_with_backup_and_audit(
                target_path=mem_path,
                new_content=final_mem,
                action="update_memory",
                learning_ids=mem_lids,
                backup_dir=backup_dir,
                curator_ledger_path=curator_ledger,
            )
            written_paths.append(mem_path)
            memory_updated = True

    applied_closed: list[str] = []
    for lid in curate_out.get("applied_learning_ids") or []:
        if lid not in blocked_learning_ids:
            store.close_ticket(lid, resolution="applied", actor="curator")
            applied_closed.append(lid)
    for lid in curate_out.get("skipped_learning_ids") or []:
        store.close_ticket(lid, resolution="skipped_noise", actor="curator")

    git_commit = _maybe_git_commit(written_paths, applied_closed) if auto_git_commit else None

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
        "staged_for_review": staged_for_review,
        "memory_updated": memory_updated,
        "memory_promoted_count": actually_promoted,
        "applied_count": len(applied_closed),
        "skipped_count": len(curate_out.get("skipped_learning_ids") or []),
        "git_commit": git_commit,
        "curator_ledger": str(curator_ledger),
        "prompts_refreshed": [str(p) for p in refreshed],
    }


def lint_skills_and_loop(
    *,
    store: Store,
    skills_root: Path,
    memory_file: Path,
    stale_days: int = 60,
    project: str | None = None,
) -> dict[str, Any]:
    """Audit skill health (frontmatter, staleness, broken links, size) and audit-trap recurrence."""
    warnings: list[str] = []
    skills_checked = 0
    today = datetime.datetime.now(CT).date()

    if skills_root.is_dir():
        for smd in sorted(skills_root.glob("*/SKILL.md")):
            skills_checked += 1
            text = smd.read_text(errors="replace")
            meta, body = _strip_frontmatter(text)
            sname = smd.parent.name
            if not meta.get("name") or not meta.get("description"):
                warnings.append(f"{sname}: missing name or description in YAML frontmatter")
            lv = meta.get("last_verified")
            if not lv:
                warnings.append(f"{sname}: missing last_verified date")
            else:
                try:
                    age = (today - datetime.date.fromisoformat(str(lv))).days
                    if age > stale_days:
                        warnings.append(f"{sname}: stale last_verified ({lv}, {age}d old)")
                except ValueError:
                    warnings.append(f"{sname}: invalid last_verified format ({lv!r})")
            if len(text) > 4000:
                warnings.append(f"{sname}: SKILL.md is {len(text)} chars (>4000); move details to references/*.md")
            for rel in REL_LINK_RE.findall(body):
                if not (smd.parent / rel).is_file():
                    warnings.append(f"{sname}: broken relative link ./{rel}")

    mem_chars = len(memory_file.read_text(errors="replace")) if memory_file.is_file() else 0
    if mem_chars >= int(MEMORY_CHAR_LIMIT * 0.8):
        warnings.append(
            f"CLOVER_MEMORY.md at {mem_chars}/{MEMORY_CHAR_LIMIT} chars (>=80%); promote related bullets to skills"
        )

    # Closed-loop audit-trap recurrence by category
    learns = store.list_tickets(project=project, kind="learn")
    trap_stats: dict[str, dict[str, int]] = {}
    for n in learns:
        m = TRAP_RE.match(n["body"])
        if not m:
            continue
        cat = m.group(1).strip()
        bucket = trap_stats.setdefault(cat, {"total": 0, "open": 0, "applied": 0})
        bucket["total"] += 1
        if n["status"] == "open":
            bucket["open"] += 1
        elif n.get("resolution") == "applied":
            bucket["applied"] += 1

    return {
        "skills_checked": skills_checked,
        "memory_chars": mem_chars,
        "memory_limit": MEMORY_CHAR_LIMIT,
        "warnings": warnings,
        "trap_recurrence": trap_stats,
        "open_learnings": sum(1 for n in learns if n["status"] == "open"),
    }
