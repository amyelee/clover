"""JSON schemas and lightweight stdlib validation for step outputs."""

from __future__ import annotations

from typing import Any

CANDIDATE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "angle": {"type": "string"},
        "existing_overlap": {"type": "string"},
        "candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "variant_id": {"type": "string"},
                    "feature_family": {"type": "string"},
                    "title": {"type": "string"},
                    "definition_and_formula": {"type": "string"},
                    "source_and_path": {"type": "string"},
                    "pit_and_lag_rule": {"type": "string"},
                    "role": {"type": "string"},
                    "priority": {"type": "string", "enum": ["high", "medium", "low"]},
                    "data_changed": {"type": "boolean"},
                },
                "required": [
                    "variant_id",
                    "feature_family",
                    "title",
                    "definition_and_formula",
                    "source_and_path",
                    "pit_and_lag_rule",
                    "role",
                    "priority",
                    "data_changed",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": ["angle", "existing_overlap", "candidates"],
    "additionalProperties": False,
}

BUILD_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "files_touched": {"type": "array", "items": {"type": "string"}},
        "entrypoint_command": {"type": "string"},
        "output_artifact": {"type": "string"},
        "lags_and_transforms": {"type": "string"},
        "smoke_check_summary": {"type": "string"},
    },
    "required": [
        "files_touched",
        "entrypoint_command",
        "output_artifact",
        "lags_and_transforms",
        "smoke_check_summary",
    ],
    "additionalProperties": False,
}

AUDIT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {
            "type": "string",
            "enum": ["pass", "fix_cleanup", "block", "unverified_pit"],
        },
        "blocking": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "category": {"type": "string"},
                    "location": {"type": "string"},
                    "issue": {"type": "string"},
                    "fix": {"type": "string"},
                },
                "required": ["category", "location", "issue", "fix"],
                "additionalProperties": False,
            },
        },
        "cleanup": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "category": {"type": "string"},
                    "location": {"type": "string"},
                    "issue": {"type": "string"},
                    "fix": {"type": "string"},
                },
                "required": ["category", "location", "issue", "fix"],
                "additionalProperties": False,
            },
        },
        "pit_measurements": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "source": {"type": "string"},
                    "decision_clock": {"type": "string"},
                    "measured_evidence": {"type": "string"},
                },
                "required": ["source", "decision_clock", "measured_evidence"],
                "additionalProperties": False,
            },
        },
        "summary": {"type": "string"},
    },
    "required": ["verdict", "blocking", "cleanup", "pit_measurements", "summary"],
    "additionalProperties": False,
}

SUMMARIZE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "trial_status": {
            "type": "string",
            "enum": ["baseline", "valid_trial", "invalidated_bug"],
        },
        "decision": {
            "type": "string",
            "enum": ["baseline", "candidate_keep", "keep", "drop", "undecided", "needs_review"],
        },
        "nonzero_feature_usage": {"type": "boolean"},
        "metrics": {"type": "object"},
        "note": {"type": "string"},
        "headline_markdown": {"type": "string"},
    },
    "required": [
        "trial_status",
        "decision",
        "nonzero_feature_usage",
        "metrics",
        "note",
        "headline_markdown",
    ],
    "additionalProperties": False,
}

CURATE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "skill_updates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "skill_name": {"type": "string"},
                    "description": {"type": "string"},
                    "body_markdown": {"type": "string"},
                    "source_learning_ids": {"type": "array", "items": {"type": "string"}},
                    "mode": {
                        "type": "string",
                        "enum": ["create_or_replace", "append_section", "replace_section"],
                    },
                    "section_heading": {"type": "string"},
                    "reference_file": {"type": "string"},
                },
                "required": ["skill_name", "description", "body_markdown", "source_learning_ids"],
                "additionalProperties": False,
            },
        },
        "memory_bullets": {"type": "array", "items": {"type": "string"}},
        "memory_promotions": {"type": "array", "items": {"type": "string"}},
        "applied_learning_ids": {"type": "array", "items": {"type": "string"}},
        "skipped_learning_ids": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
    "required": [
        "skill_updates",
        "memory_bullets",
        "applied_learning_ids",
        "skipped_learning_ids",
        "summary",
    ],
    "additionalProperties": False,
}

SCHEMAS_BY_STEP: dict[str, dict[str, Any]] = {
    "scout": CANDIDATE_SCHEMA,
    "build": BUILD_SCHEMA,
    "audit": AUDIT_SCHEMA,
    "summarize": SUMMARIZE_SCHEMA,
    "curate": CURATE_SCHEMA,
}


def validate_against_schema(payload: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Validate JSON-parsed data against the subset of JSON Schema used by Clover."""
    errors: list[str] = []
    expected_type = schema.get("type")

    if expected_type == "object":
        if not isinstance(payload, dict):
            return [f"{path}: expected object, got {type(payload).__name__}"]
        for req in schema.get("required", []):
            if req not in payload or payload[req] is None:
                errors.append(f"{path}.{req}: missing required field")
        props = schema.get("properties", {})
        for key, val in payload.items():
            if key in props and val is not None:
                errors.extend(validate_against_schema(val, props[key], f"{path}.{key}"))
    elif expected_type == "array":
        if not isinstance(payload, list):
            return [f"{path}: expected array, got {type(payload).__name__}"]
        item_schema = schema.get("items")
        if item_schema:
            for idx, item in enumerate(payload):
                errors.extend(validate_against_schema(item, item_schema, f"{path}[{idx}]"))
    elif expected_type == "string":
        if not isinstance(payload, str):
            return [f"{path}: expected string, got {type(payload).__name__}"]
        if "enum" in schema and payload not in schema["enum"]:
            errors.append(f"{path}: {payload!r} not in {schema['enum']}")
    elif expected_type == "boolean":
        if not isinstance(payload, bool):
            return [f"{path}: expected boolean, got {type(payload).__name__}"]

    return errors
