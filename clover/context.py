"""Unified rule & progressive-disclosure skill loader for Clover chat and swarm workers.

Discovers:
1. Global rules (~/.gemini/config/GEMINI.md) + ancestor AGENTS.md / GEMINI.md from cwd to git root.
2. Skills declared in ~/.gemini/config/skills.json (external skill libraries), Clover's own
   skills/ folder, and repo-local .agents/skills/ — injecting ONLY YAML name + description + path
   so agents read full SKILL.md files on demand.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import yaml

CLOVER_ROOT = Path(__file__).resolve().parent.parent


def _clean_path(p: str | Path, path_aliases: dict[str, str] | None = None) -> str:
    """Resolve path and optionally rewrite symlink mount prefixes via `path_aliases`."""
    s = str(Path(p).resolve())
    for raw_prefix, canonical_prefix in (path_aliases or {}).items():
        if s.startswith(raw_prefix) and Path(canonical_prefix.rstrip("/")).exists():
            return canonical_prefix + s[len(raw_prefix):]
    return s

DEFAULT_CONTEXT_CFG: dict[str, Any] = {
    "global_rules": [
        str(Path.home() / ".gemini" / "config" / "GEMINI.md"),
        str(CLOVER_ROOT / "memory" / "CLOVER_MEMORY.md"),
    ],
    "skills_manifests": [str(Path.home() / ".gemini" / "config" / "skills.json")],
    "skill_dirs": [
        str(CLOVER_ROOT / "skills"),
        str(Path.home() / ".gemini" / "config" / "skills"),
    ],
    "max_rule_bytes": 24_000,
}


def _parse_frontmatter(skill_md: Path) -> tuple[str, str]:
    """Extract (name, description) from SKILL.md YAML frontmatter."""
    text = skill_md.read_text(errors="replace")
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            try:
                meta = yaml.safe_load(text[4:end]) or {}
                if isinstance(meta, dict):
                    name = str(meta.get("name") or skill_md.parent.name).strip()
                    desc = " ".join(str(meta.get("description") or "").split())
                    return name, desc
            except Exception:
                pass
    return skill_md.parent.name, ""


def _matches_any(name: str, patterns: list[str]) -> bool:
    for pat in patterns:
        if pat == name or re.fullmatch(pat, name):
            return True
    return False


def discover_ancestor_rules(cwd: str | Path) -> list[Path]:
    """Walk from cwd up to git root (if inside a repo) collecting AGENTS.md and GEMINI.md."""
    cur = Path(cwd).resolve()
    chain: list[Path] = []
    while True:
        chain.append(cur)
        if (cur / ".git").exists() or cur.parent == cur:
            break
        cur = cur.parent
    # Root-first so subdirectory rules override/refine repo-root rules
    found: list[Path] = []
    for d in reversed(chain):
        for fname in ("GEMINI.md", "AGENTS.md"):
            cand = d / fname
            if cand.is_file():
                found.append(cand.resolve())
        rules_dir = d / ".agents" / "rules"
        if rules_dir.is_dir():
            found.extend(sorted(p.resolve() for p in rules_dir.glob("*.md") if p.is_file()))
    return found


def _scan_one_skill_dir(
    entry_dir: Path,
    include_only: list[str] | None = None,
    exclude: list[str] | None = None,
) -> list[dict[str, str]]:
    if not entry_dir.is_dir():
        return []
    items: list[dict[str, str]] = []
    for child in sorted(entry_dir.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if include_only and not _matches_any(child.name, include_only):
            continue
        if exclude and _matches_any(child.name, exclude):
            continue
        skill_md = child / "SKILL.md"
        if skill_md.is_file():
            name, desc = _parse_frontmatter(skill_md)
            items.append(
                {
                    "name": name,
                    "description": desc,
                    "path": _clean_path(skill_md),
                }
            )
    return items


def _load_skills_manifest(manifest_path: Path, visited: set[Path] | None = None) -> list[dict[str, str]]:
    seen = visited if visited is not None else set()
    resolved = manifest_path.expanduser().resolve()
    if not resolved.is_file() or resolved in seen:
        return []
    seen.add(resolved)
    data = json.loads(resolved.read_text())
    skills: list[dict[str, str]] = []

    for inh in data.get("inherits") or []:
        inh_items = _load_skills_manifest(Path(inh["path"]), seen)
        inc = inh.get("include_only")
        exc = inh.get("exclude")
        for item in inh_items:
            folder_name = Path(item["path"]).parent.name
            if inc and not _matches_any(folder_name, inc):
                continue
            if exc and _matches_any(folder_name, exc):
                continue
            skills.append(item)

    base_dir = resolved.parent
    for entry in data.get("entries") or []:
        raw_p = str(entry["path"])
        if raw_p.startswith("~/") or raw_p.startswith("/"):
            p = Path(raw_p).expanduser()
        else:
            p = base_dir / raw_p
        skills.extend(
            _scan_one_skill_dir(
                p,
                include_only=entry.get("include_only"),
                exclude=entry.get("exclude"),
            )
        )
    return skills


def discover_context(
    cwd: str | Path,
    context_cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return deduplicated rule files and progressive-disclosure skill entries for `cwd`."""
    cfg = {**DEFAULT_CONTEXT_CFG, **(context_cfg or {})}

    rule_paths: list[Path] = []
    seen_rules: set[Path] = set()
    for raw in cfg.get("global_rules") or []:
        p = Path(raw).expanduser()
        if p.is_file() and p.resolve() not in seen_rules:
            seen_rules.add(p.resolve())
            rule_paths.append(p.resolve())
    for p in discover_ancestor_rules(cwd):
        if p not in seen_rules:
            seen_rules.add(p)
            rule_paths.append(p)

    # Precedence (highest wins on duplicate skill name): repo .agents -> clover skills -> manifests
    candidate_skills: list[dict[str, str]] = []
    cwd_p = Path(cwd).resolve()
    for anc in [cwd_p, *cwd_p.parents]:
        repo_skills = anc / ".agents" / "skills"
        if repo_skills.is_dir():
            candidate_skills.extend(_scan_one_skill_dir(repo_skills))
        repo_manifest = anc / ".agents" / "skills.json"
        if repo_manifest.is_file():
            candidate_skills.extend(_load_skills_manifest(repo_manifest))
        if (anc / ".git").exists():
            break

    for sdir in cfg.get("skill_dirs") or []:
        candidate_skills.extend(_scan_one_skill_dir(Path(sdir).expanduser()))
    for man in cfg.get("skills_manifests") or []:
        candidate_skills.extend(_load_skills_manifest(Path(man)))

    dedup_skills: list[dict[str, str]] = []
    seen_names: set[str] = set()
    seen_paths: set[str] = set()
    for s in candidate_skills:
        if s["name"] in seen_names or s["path"] in seen_paths:
            continue
        seen_names.add(s["name"])
        seen_paths.add(s["path"])
        dedup_skills.append(s)

    return {
        "rules": [Path(_clean_path(p)) for p in rule_paths],
        "skills": dedup_skills,
        "max_rule_bytes": int(cfg["max_rule_bytes"]),
    }


def render_system_bundle(
    *,
    role_markdown: str,
    cwd: str | Path,
    context_cfg: dict[str, Any] | None = None,
    extra_sections: list[str] | None = None,
) -> str:
    """Assemble role instructions + active rule files + progressive-disclosure skill index."""
    ctx = discover_context(cwd, context_cfg)
    max_bytes = ctx["max_rule_bytes"]
    parts: list[str] = [role_markdown.strip()]

    if ctx["rules"]:
        rule_blocks = ["## Active Rules & Guidelines"]
        for rp in ctx["rules"]:
            raw = rp.read_text(errors="replace")
            if len(raw.encode("utf-8")) > max_bytes:
                raw = raw.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore") + "\n...[truncated]"
            rule_blocks.append(f"### Rule File: `{rp}`\n{raw.strip()}")
        parts.append("\n\n".join(rule_blocks))

    if ctx["skills"]:
        skill_lines = [
            "## Available Skills (Progressive Disclosure)",
            "Only names and descriptions are shown below to save context. Whenever a skill is relevant "
            "to your current task, read its full `SKILL.md` (and any referenced files in its folder) first:",
            "",
        ]
        for s in ctx["skills"]:
            skill_lines.append(f"- **{s['name']}** (`{s['path']}`): {s['description']}")
        parts.append("\n".join(skill_lines))

    for sec in extra_sections or []:
        if sec.strip():
            parts.append(sec.strip())

    return "\n\n---\n\n".join(parts) + "\n"


def write_operator_prompt(
    *,
    store: Any,
    rendered_dir: Path,
    cwd: str | Path,
    spec_path: str | Path | None = None,
    context_cfg: dict[str, Any] | None = None,
) -> tuple[Path, str, bool]:
    """Render operator_<project>.md atomically and save sidecar metadata for live refresh."""
    target_cwd = Path(cwd).resolve()
    op_role = (CLOVER_ROOT / "prompts" / "operator.md").read_text()
    extra: list[str] = []
    proj_name = "quant"
    resolved_spec: str | None = None

    if spec_path and Path(spec_path).is_file():
        sp = Path(spec_path).resolve()
        resolved_spec = str(sp)
        raw_spec = sp.read_text()
        parsed = yaml.safe_load(raw_spec) or {}
        proj_name = str(parsed.get("project_id") or proj_name)

        # Build an explicit wrong-chat redirect guard listing sibling projects under the same research root
        sibling_lines: list[str] = []
        research_parent = sp.parent.parent
        if research_parent.is_dir():
            for sib_spec in sorted(research_parent.glob("*/project_spec.yaml")):
                sib_dir = sib_spec.parent
                if sib_dir.resolve() == sp.parent.resolve():
                    continue
                try:
                    sib_parsed = yaml.safe_load(sib_spec.read_text()) or {}
                except Exception:
                    sib_parsed = {}
                sib_id = str(sib_parsed.get("project_id") or sib_dir.name).strip()
                if not sib_id or (sib_id.startswith("<") and sib_id.endswith(">")):
                    sib_id = sib_dir.name
                obj_hint = ""
                sib_status = sib_dir / "STATUS.md"
                if sib_status.is_file():
                    m_obj = re.search(r"^\s*[-*]\s*\*\*Objective:?\*\*:?\s*(.+)$", sib_status.read_text(errors="replace"), re.M | re.I)
                    if m_obj:
                        obj_hint = f" — {m_obj.group(1).strip()[:160]}"
                folder_tag = f" (folder `{sib_dir.name}`)" if sib_dir.name != sib_id else ""
                sibling_lines.append(f"- **`{sib_id}`**{folder_tag}{obj_hint}")

        guard_parts = [
            f"## Wrong-Chat Redirect Guard (Active Project: `{proj_name}`, folder `{sp.parent.name}`)",
            f"You are ONLY the **`{proj_name}`** chat. If the user asks a question or requests work primarily about another project:",
            "1. **STOP immediately** — do NOT read files from the other project and do NOT answer the question here.",
            f"2. Reply in 1–2 short sentences: tell the user they are in the **`{proj_name}`** chat, name the matching project chat below if it exists (or suggest the `maint` / general chat if none matches), and explicitly offer the option to answer here anyway if they meant to ask in **`{proj_name}`** (e.g., *\"If you did want to handle this here in `{proj_name}`, just say so and I'll go ahead.\"*).",
            "3. Only proceed across projects if the user explicitly confirms *after* your warning that they intentionally want a cross-project check inside this chat.",
        ]
        if sibling_lines:
            guard_parts.append("\n**Other existing project chats (redirect here instead of answering):**\n" + "\n".join(sibling_lines))
        extra.append("\n".join(guard_parts))

        extra.append(f"## Active Project Spec (`{_clean_path(sp)}`)\n```yaml\n{raw_spec.strip()}\n```")
        status_md = sp.parent / "STATUS.md"
        if status_md.is_file():
            extra.append(f"## Current Project Status (`{_clean_path(status_md)}`)\n{status_md.read_text().strip()}")
        proj_notes = store.list_tickets(project=proj_name, kind="learn")
        if proj_notes:
            lines = ["## Recorded Project Learnings"] + [f"- {n['body']}" for n in proj_notes[-20:]]
            extra.append("\n".join(lines))

    rendered = render_system_bundle(
        role_markdown=op_role,
        cwd=target_cwd,
        context_cfg=context_cfg,
        extra_sections=extra,
    )
    rendered_dir.mkdir(parents=True, exist_ok=True)
    prompt_file = rendered_dir / f"operator_{proj_name}.md"
    meta_file = rendered_dir / f"operator_{proj_name}.meta.json"

    meta = {"project": proj_name, "cwd": str(target_cwd), "spec_path": resolved_spec}
    meta_json = json.dumps(meta, indent=2) + "\n"
    if not meta_file.is_file() or meta_file.read_text(errors="replace") != meta_json:
        meta_tmp = meta_file.with_suffix(".json.tmp")
        meta_tmp.write_text(meta_json)
        os.replace(meta_tmp, meta_file)

    changed = not prompt_file.is_file() or prompt_file.read_text(errors="replace") != rendered
    if changed:
        tmp = prompt_file.with_suffix(".md.tmp")
        tmp.write_text(rendered)
        os.replace(tmp, prompt_file)

    # Also maintain a clean agy/Gemini session directory with Clover's operator role,
    # CLOVER_MEMORY.md, spec, and learnings (agy already loads ~/.gemini/config/GEMINI.md
    # and ~/.gemini/config/skills.json natively).
    agy_dir = rendered_dir / f"agy_{proj_name}"
    agy_dir.mkdir(parents=True, exist_ok=True)
    agy_sections = [op_role.strip()]
    mem_path = CLOVER_ROOT / "memory" / "CLOVER_MEMORY.md"
    for raw_rule in (context_cfg or {}).get("global_rules") or [str(mem_path)]:
        rp = Path(raw_rule).expanduser()
        if rp.name == "CLOVER_MEMORY.md" and rp.is_file():
            agy_sections.append(f"## Clover Shared Memory (`{_clean_path(rp)}`)\n{rp.read_text(errors='replace').strip()}")
            break
    agy_sections.extend(extra)
    agy_gemini_md = agy_dir / "GEMINI.md"
    agy_text = "\n\n---\n\n".join(s for s in agy_sections if s.strip()) + "\n"
    if not agy_gemini_md.is_file() or agy_gemini_md.read_text(errors="replace") != agy_text:
        agy_tmp = agy_gemini_md.with_suffix(".md.tmp")
        agy_tmp.write_text(agy_text)
        os.replace(agy_tmp, agy_gemini_md)

    return prompt_file, proj_name, changed


def refresh_rendered_prompts(
    *,
    store: Any,
    rendered_dir: Path,
    context_cfg: dict[str, Any] | None = None,
) -> list[Path]:
    """Re-render active operator_*.md files when skills, memory, rules, or learnings change."""
    if not rendered_dir.is_dir():
        return []
    updated: list[Path] = []
    for meta_file in sorted(rendered_dir.glob("operator_*.meta.json")):
        try:
            meta = json.loads(meta_file.read_text())
            cwd = meta.get("cwd")
            if not cwd or not Path(cwd).is_dir():
                continue
            prompt_file, _, changed = write_operator_prompt(
                store=store,
                rendered_dir=rendered_dir,
                cwd=cwd,
                spec_path=meta.get("spec_path"),
                context_cfg=context_cfg,
            )
            if changed:
                updated.append(prompt_file)
        except Exception:
            continue
    return updated
