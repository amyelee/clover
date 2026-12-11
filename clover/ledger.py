"""Append-only experiment ledger with multiple-testing (k, N) and plateau checks.

Compatible with existing /flashdata/alee/agent/antigravity_experiment_ledger.jsonl rows,
extended with fcntl.flock so concurrent summarizers never interleave lines.
"""

from __future__ import annotations

import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

DEFAULT_LEDGER_PATH = os.environ.get(
    "CLOVER_LEDGER_PATH",
    "/flashdata/alee/agent/clover_experiment_ledger.jsonl",
)
CT = ZoneInfo("America/Chicago")

ALLOWED_FIELDS = {
    "id",
    "timestamp",
    "agent_harness",
    "project_id",
    "feature_family",
    "variant_id",
    "variant_desc",
    "trial_status",
    "family_trial_k",
    "project_trial_N",
    "auditor_verdict",
    "engine_mode",
    "cache_or_input_id",
    "artifact_path",
    "git_sha",
    "metrics",
    "primary_metrics",
    "plateau_note",
    "decision",
    "note",
    "supersedes",
}

REQUIRED_INPUT_FIELDS = [
    "timestamp",
    "project_id",
    "feature_family",
    "variant_id",
    "variant_desc",
    "trial_status",
    "auditor_verdict",
    "engine_mode",
    "artifact_path",
    "metrics",
    "decision",
]

ENUMS = {
    "agent_harness": {"clover", "antigravity", "hermes"},
    "trial_status": {"baseline", "valid_trial", "invalidated_bug"},
    "auditor_verdict": {"pass", "fix_cleanup", "unverified_pit_approved"},
    "engine_mode": {"existing_locked", "standalone_locked"},
    "decision": {"baseline", "candidate_keep", "keep", "drop", "undecided", "needs_review"},
}


def parse_ts(ts_str: str) -> datetime.datetime:
    dt = datetime.datetime.fromisoformat(str(ts_str))
    return dt if dt.tzinfo else dt.replace(tzinfo=CT)


def read_ledger(ledger_path: str = DEFAULT_LEDGER_PATH) -> list[dict[str, Any]]:
    p = Path(ledger_path)
    if not p.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line_no, raw in enumerate(p.read_text().splitlines(), 1):
        if not raw.strip():
            continue
        rec = json.loads(raw)
        if not isinstance(rec, dict):
            raise ValueError(f"{ledger_path}:{line_no}: expected JSON object")
        rows.append(rec)
    return rows


def compute_id(rec: dict[str, Any]) -> str:
    skip = {"id", "family_trial_k", "project_trial_N", "plateau_note"}
    body = {k: rec.get(k) for k in sorted(ALLOWED_FIELDS - skip)}
    return hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]


def active_rows(rows: list[dict[str, Any]], project_id: str) -> list[dict[str, Any]]:
    superseded = {r["supersedes"] for r in rows if r.get("supersedes")}
    live = [
        r for r in rows if r.get("project_id") == project_id and r.get("id") not in superseded
    ]
    live.sort(key=lambda r: parse_ts(r["timestamp"]))
    seen_artifacts: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for r in live:
        art = r.get("artifact_path")
        if r.get("trial_status") == "valid_trial" and art:
            if art in seen_artifacts:
                continue
            seen_artifacts.add(art)
        deduped.append(r)
    return deduped


def _pick_compare_keys(
    variant_metrics: dict[str, Any],
    base_metrics: dict[str, Any],
    explicit: list[str] | None,
) -> list[str]:
    if explicit:
        return [
            k
            for k in explicit
            if isinstance(variant_metrics.get(k), (int, float))
            and isinstance(base_metrics.get(k), (int, float))
        ]
    for pair in (["osr2", "alpha_ann"], ["osr2", "alpha"], ["sharpe"]):
        if all(
            isinstance(variant_metrics.get(k), (int, float))
            and isinstance(base_metrics.get(k), (int, float))
            for k in pair
        ):
            return pair
    return []


def compute_counts(rows: list[dict[str, Any]], project_id: str, family: str) -> dict[str, Any]:
    deduped = active_rows(rows, project_id)
    baselines = [
        r
        for r in deduped
        if r.get("trial_status") == "baseline" or r.get("decision") == "baseline"
    ]
    valid_proj = [
        r
        for r in deduped
        if r.get("trial_status") == "valid_trial" and r.get("decision") != "baseline"
    ]
    valid_fam = [r for r in valid_proj if r.get("feature_family") == family]

    beats = no_base = 0
    for v in valid_fam:
        vt = parse_ts(v["timestamp"])
        prior = [b for b in baselines if parse_ts(b["timestamp"]) <= vt]
        b = prior[-1] if prior else (baselines[0] if baselines else None)
        if not b:
            no_base += 1
            continue
        keys = _pick_compare_keys(
            v.get("metrics") or {}, b.get("metrics") or {}, v.get("primary_metrics")
        )
        if not keys:
            no_base += 1
        elif all(v["metrics"][k] > b["metrics"][k] for k in keys):
            beats += 1

    k, n = len(valid_fam), len(valid_proj)
    if k == 0:
        plateau = "no valid trials in family yet"
    elif beats == 1 and k > 1:
        plateau = f"isolated spike (1 of {k} beat baseline)"
    else:
        plateau = f"plateau: {beats} of {k} beat baseline"
    if no_base:
        plateau += f"; {no_base} without comparable baseline"
    return {"project_id": project_id, "family": family, "k": k, "N": n, "m": beats, "plateau": plateau}


def append_record(raw_rec: dict[str, Any], ledger_path: str = DEFAULT_LEDGER_PATH) -> dict[str, Any]:
    """Validate and atomically append a single experiment record under file lock."""
    Path(ledger_path).parent.mkdir(parents=True, exist_ok=True)
    lock_path = f"{ledger_path}.lock"

    with open(lock_path, "w") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        existing = read_ledger(ledger_path)
        seen_ids = {r.get("id") for r in existing if r.get("id")}

        rec = dict(raw_rec)
        rec.setdefault("agent_harness", "clover")
        errs = [f"unknown field: {k}" for k in rec if k not in ALLOWED_FIELDS]
        errs += [f"missing field: {k}" for k in REQUIRED_INPUT_FIELDS if rec.get(k) in (None, "")]
        for field, allowed in ENUMS.items():
            if field in rec and rec[field] not in allowed:
                errs.append(f"{field} must be one of {sorted(allowed)}, got {rec[field]!r}")
        if not isinstance(rec.get("metrics"), dict):
            errs.append("metrics must be a JSON object")
        try:
            rec["timestamp"] = parse_ts(str(rec.get("timestamp", ""))).isoformat()
        except Exception:
            errs.append("timestamp must be ISO-8601")
        if errs:
            raise ValueError("; ".join(errs))

        out = {k: rec.get(k) for k in ALLOWED_FIELDS if k in rec or k in ("note", "supersedes")}
        out["note"] = out.get("note") or ""
        out["supersedes"] = out.get("supersedes")
        out["id"] = compute_id(out)
        if out["id"] in seen_ids:
            # Idempotent return on retry of identical run
            for prev in existing:
                if prev.get("id") == out["id"]:
                    return prev
        if out["supersedes"] and out["supersedes"] not in seen_ids:
            raise ValueError(f"supersedes id {out['supersedes']!r} not found")

        cnt = compute_counts(existing + [out], out["project_id"], out["feature_family"])
        out["family_trial_k"] = cnt["k"]
        out["project_trial_N"] = cnt["N"]
        out["plateau_note"] = cnt["plateau"]

        with open(ledger_path, "a") as f:
            f.write(json.dumps(out) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return out
