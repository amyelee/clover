"""SQLite ticket/DAG store modeled on gfx-labs/jobshop's data-model.md.

Important: Keep the SQLite DB file on local ext4 (default ~/.local/share/clover/clover.db),
not on NFS (/flashdata, /htaa, /hi), so WAL locking is fast and corruption-free.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = os.environ.get(
    "CLOVER_DB_PATH",
    str(Path.home() / ".local" / "share" / "clover" / "clover.db"),
)

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 10000;

CREATE TABLE IF NOT EXISTS tickets (
    id          TEXT PRIMARY KEY,
    project     TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('campaign', 'run', 'step', 'learn')),
    title       TEXT NOT NULL DEFAULT '',
    body        TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'in_progress', 'waiting', 'needs_human', 'closed')),
    resolution  TEXT NOT NULL DEFAULT '',
    priority    INTEGER NOT NULL DEFAULT 2,
    pool        TEXT NOT NULL DEFAULT '',
    holder      TEXT NOT NULL DEFAULT '',
    lease_until INTEGER NOT NULL DEFAULT 0,
    fence       INTEGER NOT NULL DEFAULT 0,
    parent_id   TEXT REFERENCES tickets(id) ON DELETE CASCADE,
    defer_until INTEGER NOT NULL DEFAULT 0,
    fields      TEXT NOT NULL DEFAULT '{}',
    output      TEXT NOT NULL DEFAULT '{}',
    revision    INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL,
    closed_at   INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS tickets_queue  ON tickets(pool, status, priority, created_at);
CREATE INDEX IF NOT EXISTS tickets_parent ON tickets(parent_id);
CREATE INDEX IF NOT EXISTS tickets_kind   ON tickets(project, kind, status);

CREATE TABLE IF NOT EXISTS edges (
    from_id    TEXT NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    to_id      TEXT NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL CHECK (kind IN ('blocks', 'tracks')),
    created_at INTEGER NOT NULL,
    PRIMARY KEY (from_id, to_id, kind)
);

CREATE INDEX IF NOT EXISTS edges_to ON edges(to_id, kind);

CREATE TABLE IF NOT EXISTS history (
    seq       INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id TEXT NOT NULL,
    at        INTEGER NOT NULL,
    actor     TEXT NOT NULL,
    op        TEXT NOT NULL,
    detail    TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS history_ticket ON history(ticket_id, seq);

CREATE VIRTUAL TABLE IF NOT EXISTS recall_fts USING fts5(
    ticket_id UNINDEXED,
    project,
    kind,
    title,
    content
);
"""


def now_ms() -> int:
    return int(time.time() * 1000)


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _decode_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["fields"] = json.loads(d["fields"] or "{}")
    d["output"] = json.loads(d["output"] or "{}")
    return d


class Store:
    """Durable SQLite ticket graph with atomic pool claiming and lease recovery."""

    def __init__(self, db_path: str = DEFAULT_DB_PATH) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_SQL)

    def close(self) -> None:
        self.conn.close()

    def create_ticket(
        self,
        *,
        project: str,
        kind: str,
        title: str,
        body: str = "",
        pool: str = "",
        priority: int = 2,
        parent_id: str | None = None,
        status: str = "open",
        fields: dict[str, Any] | None = None,
        ticket_id: str | None = None,
        actor: str = "controller",
    ) -> str:
        tid = ticket_id or new_id(kind[:3])
        ts = now_ms()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute(
                """
                INSERT INTO tickets (
                    id, project, kind, title, body, status, priority, pool,
                    parent_id, fields, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tid,
                    project,
                    kind,
                    title,
                    body,
                    status,
                    priority,
                    pool,
                    parent_id,
                    json.dumps(fields or {}),
                    ts,
                    ts,
                ),
            )
            self.conn.execute(
                "INSERT INTO history (ticket_id, at, actor, op, detail) VALUES (?, ?, ?, ?, ?)",
                (tid, ts, actor, "create", json.dumps({"kind": kind, "pool": pool})),
            )
            self._upsert_fts(tid, project, kind, title, body, fields or {}, {})
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        return tid

    def add_edge(self, dependent_id: str, blocker_id: str, kind: str = "blocks") -> None:
        """Record that dependent_id blocks on blocker_id closing with resolution='done'."""
        ts = now_ms()
        self.conn.execute(
            "INSERT OR IGNORE INTO edges (from_id, to_id, kind, created_at) VALUES (?, ?, ?, ?)",
            (dependent_id, blocker_id, kind, ts),
        )

    def get_ticket(self, ticket_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        return _decode_row(row)

    def list_tickets(
        self,
        *,
        project: str | None = None,
        kind: str | None = None,
        status: str | None = None,
        parent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses, params = [], []
        if project:
            clauses.append("project = ?")
            params.append(project)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if parent_id:
            clauses.append("parent_id = ?")
            params.append(parent_id)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self.conn.execute(
            f"SELECT * FROM tickets {where} ORDER BY created_at ASC", params
        ).fetchall()
        return [_decode_row(r) for r in rows if r is not None]

    def claim_next(
        self,
        *,
        pool: str,
        worker_id: str,
        lease_ms: int = 1_800_000,
        project: str | None = None,
    ) -> dict[str, Any] | None:
        """Atomically claim the highest-priority unblocked step in `pool`."""
        ts = now_ms()
        proj_sql = "AND t.project = ?" if project else ""
        params: list[Any] = [pool, ts]
        if project:
            params.append(project)

        self.conn.execute("BEGIN IMMEDIATE")
        try:
            cand = self.conn.execute(
                f"""
                SELECT t.id
                FROM tickets t
                WHERE t.pool = ?
                  AND t.status = 'open'
                  AND t.defer_until <= ?
                  {proj_sql}
                  AND NOT EXISTS (
                      SELECT 1
                      FROM edges e
                      JOIN tickets b ON b.id = e.to_id
                      WHERE e.from_id = t.id
                        AND e.kind = 'blocks'
                        AND NOT (b.status = 'closed' AND b.resolution = 'done')
                  )
                ORDER BY t.priority ASC, t.created_at ASC
                LIMIT 1
                """,
                params,
            ).fetchone()
            if cand is None:
                self.conn.execute("COMMIT")
                return None

            tid = cand["id"]
            self.conn.execute(
                """
                UPDATE tickets
                SET status = 'in_progress',
                    holder = ?,
                    lease_until = ?,
                    fence = fence + 1,
                    revision = revision + 1,
                    updated_at = ?
                WHERE id = ?
                """,
                (worker_id, ts + lease_ms, ts, tid),
            )
            self.conn.execute(
                "INSERT INTO history (ticket_id, at, actor, op, detail) VALUES (?, ?, ?, ?, ?)",
                (tid, ts, worker_id, "claim", json.dumps({"pool": pool})),
            )
            row = self.conn.execute("SELECT * FROM tickets WHERE id = ?", (tid,)).fetchone()
            self.conn.execute("COMMIT")
            return _decode_row(row)
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def defer_ticket(self, ticket_id: str, defer_until_ms: int, reason: str, actor: str = "controller") -> None:
        """Release a claimed ticket back to 'open' until defer_until_ms (e.g., prd3 throttle/blackout)."""
        ts = now_ms()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute(
                """
                UPDATE tickets
                SET status = 'open',
                    holder = '',
                    lease_until = 0,
                    defer_until = ?,
                    revision = revision + 1,
                    updated_at = ?
                WHERE id = ?
                """,
                (defer_until_ms, ts, ticket_id),
            )
            self.conn.execute(
                "INSERT INTO history (ticket_id, at, actor, op, detail) VALUES (?, ?, ?, ?, ?)",
                (ticket_id, ts, actor, "defer", json.dumps({"until_ms": defer_until_ms, "reason": reason})),
            )
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def update_fields_and_output(
        self,
        ticket_id: str,
        *,
        fields: dict[str, Any] | None = None,
        output: dict[str, Any] | None = None,
    ) -> None:
        cur = self.get_ticket(ticket_id)
        if not cur:
            return
        merged_fields = {**cur["fields"], **(fields or {})}
        merged_output = output if output is not None else cur["output"]
        self.conn.execute(
            """
            UPDATE tickets
            SET fields = ?, output = ?, revision = revision + 1, updated_at = ?
            WHERE id = ?
            """,
            (json.dumps(merged_fields), json.dumps(merged_output), now_ms(), ticket_id),
        )
        self._upsert_fts(
            ticket_id, cur["project"], cur["kind"], cur["title"], cur["body"], merged_fields, merged_output
        )

    def close_ticket(
        self,
        ticket_id: str,
        *,
        resolution: str,
        output: dict[str, Any] | None = None,
        fields_patch: dict[str, Any] | None = None,
        actor: str = "controller",
    ) -> None:
        ts = now_ms()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            cur = _decode_row(
                self.conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
            )
            if cur is None:
                self.conn.execute("COMMIT")
                return
            merged_fields = {**cur["fields"], **(fields_patch or {})}
            merged_output = output if output is not None else cur["output"]
            self.conn.execute(
                """
                UPDATE tickets
                SET status = 'closed',
                    resolution = ?,
                    holder = '',
                    lease_until = 0,
                    fields = ?,
                    output = ?,
                    revision = revision + 1,
                    updated_at = ?,
                    closed_at = ?
                WHERE id = ?
                """,
                (
                    resolution,
                    json.dumps(merged_fields),
                    json.dumps(merged_output),
                    ts,
                    ts,
                    ticket_id,
                ),
            )
            self.conn.execute(
                "INSERT INTO history (ticket_id, at, actor, op, detail) VALUES (?, ?, ?, ?, ?)",
                (ticket_id, ts, actor, "close", json.dumps({"resolution": resolution})),
            )
            self._upsert_fts(
                ticket_id, cur["project"], cur["kind"], cur["title"], cur["body"], merged_fields, merged_output
            )
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def reopen_ticket(
        self,
        ticket_id: str,
        *,
        body: str | None = None,
        fields_patch: dict[str, Any] | None = None,
        actor: str = "controller",
    ) -> None:
        """Reopen a closed/failed/needs_human ticket (e.g., build reopened behind failed audit)."""
        ts = now_ms()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            cur = _decode_row(
                self.conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
            )
            if cur is None:
                self.conn.execute("COMMIT")
                return
            merged_fields = {**cur["fields"], **(fields_patch or {})}
            new_body = body if body is not None else cur["body"]
            self.conn.execute(
                """
                UPDATE tickets
                SET status = 'open',
                    resolution = '',
                    holder = '',
                    lease_until = 0,
                    defer_until = 0,
                    body = ?,
                    fields = ?,
                    revision = revision + 1,
                    updated_at = ?,
                    closed_at = 0
                WHERE id = ?
                """,
                (new_body, json.dumps(merged_fields), ts, ticket_id),
            )
            self.conn.execute(
                "INSERT INTO history (ticket_id, at, actor, op, detail) VALUES (?, ?, ?, ?, ?)",
                (ticket_id, ts, actor, "reopen", "{}"),
            )
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def mark_needs_human(
        self,
        ticket_id: str,
        *,
        reason: str,
        output: dict[str, Any] | None = None,
        actor: str = "controller",
    ) -> None:
        """Park a step and its parent run in needs_human for human escalation."""
        ts = now_ms()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            cur = _decode_row(
                self.conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
            )
            if cur is None:
                self.conn.execute("COMMIT")
                return
            merged_fields = {**cur["fields"], "escalation_reason": reason}
            merged_output = output if output is not None else cur["output"]
            self.conn.execute(
                """
                UPDATE tickets
                SET status = 'needs_human',
                    holder = '',
                    lease_until = 0,
                    fields = ?,
                    output = ?,
                    revision = revision + 1,
                    updated_at = ?
                WHERE id = ?
                """,
                (json.dumps(merged_fields), json.dumps(merged_output), ts, ticket_id),
            )
            if cur.get("parent_id"):
                parent = _decode_row(
                    self.conn.execute("SELECT * FROM tickets WHERE id = ?", (cur["parent_id"],)).fetchone()
                )
                if parent:
                    p_fields = {**parent["fields"], "escalation_reason": reason, "blocked_step": ticket_id}
                    self.conn.execute(
                        "UPDATE tickets SET status = 'needs_human', fields = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(p_fields), ts, cur["parent_id"]),
                    )
            self.conn.execute(
                "INSERT INTO history (ticket_id, at, actor, op, detail) VALUES (?, ?, ?, ?, ?)",
                (ticket_id, ts, actor, "needs_human", json.dumps({"reason": reason})),
            )
            self._upsert_fts(
                ticket_id, cur["project"], cur["kind"], cur["title"], cur["body"], merged_fields, merged_output
            )
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def _upsert_fts(
        self,
        ticket_id: str,
        project: str,
        kind: str,
        title: str,
        body: str,
        fields: dict[str, Any],
        output: dict[str, Any],
    ) -> None:
        """Index ticket text and structured findings in SQLite FTS5 for `clover recall`."""
        searchable_parts = [body]
        if fields.get("escalation_reason"):
            searchable_parts.append(str(fields["escalation_reason"]))
        if output:
            searchable_parts.append(json.dumps(output))
        content = "\n".join(p for p in searchable_parts if p)
        self.conn.execute("DELETE FROM recall_fts WHERE ticket_id = ?", (ticket_id,))
        self.conn.execute(
            "INSERT INTO recall_fts (ticket_id, project, kind, title, content) VALUES (?, ?, ?, ?, ?)",
            (ticket_id, project, kind, title, content),
        )

    def recall(
        self,
        query: str,
        *,
        project: str | None = None,
        limit: int = 12,
    ) -> list[dict[str, Any]]:
        """Full-text search across learnings, audit PIT probes, build notes, and runs."""
        tokens = [t for t in query.replace('"', " ").split() if t.strip()]
        if not tokens:
            return []
        fts_expr = " OR ".join(f'"{t}"' for t in tokens)
        sql = """
            SELECT ticket_id, project, kind, title,
                   snippet(recall_fts, 4, '[', ']', ' ... ', 24) AS snippet
            FROM recall_fts
            WHERE recall_fts MATCH ?
        """
        params: list[Any] = [fts_expr]
        if project:
            sql += " AND project = ?"
            params.append(project)
        sql += " ORDER BY rank LIMIT ?"
        params.append(limit)
        rows = self.conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def recover_expired_leases(self) -> int:
        """Release expired in_progress claims back to 'open' after crashes or restarts."""
        ts = now_ms()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            rows = self.conn.execute(
                "SELECT id, holder FROM tickets WHERE status = 'in_progress' AND lease_until > 0 AND lease_until <= ?",
                (ts,),
            ).fetchall()
            for r in rows:
                self.conn.execute(
                    """
                    UPDATE tickets
                    SET status = 'open', holder = '', lease_until = 0, revision = revision + 1, updated_at = ?
                    WHERE id = ?
                    """,
                    (ts, r["id"]),
                )
                self.conn.execute(
                    "INSERT INTO history (ticket_id, at, actor, op, detail) VALUES (?, ?, ?, ?, ?)",
                    (r["id"], ts, "controller", "lease_expired", json.dumps({"old_holder": r["holder"]})),
                )
            self.conn.execute("COMMIT")
            return len(rows)
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
