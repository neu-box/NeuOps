"""SQL access for reimbursements and attachment metadata."""

from __future__ import annotations

import sqlite3
import time
import uuid
from typing import Any

from neuops.features.reimbursements.models import (
    ATTACHMENT_LABELS,
    ReimbursementFilter,
    ValidationError,
    required_attachment_kinds,
    require_submittable,
)
from neuops.infra.database import Database


def _like_pattern(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _where(filters: ReimbursementFilter) -> tuple[str, list]:
    clauses: list[str] = []
    params: list = []
    if filters.user_id:
        clauses.append("r.user_id = ?")
        params.append(filters.user_id)
    if filters.date_from:
        clauses.append("r.expense_date >= ?")
        params.append(filters.date_from)
    if filters.date_to:
        clauses.append("r.expense_date <= ?")
        params.append(filters.date_to)
    if filters.category:
        clauses.append("r.category = ?")
        params.append(filters.category)
    if filters.q:
        pattern = _like_pattern(filters.q)
        clauses.append(
            "(r.name LIKE ? ESCAPE '\\' OR r.title LIKE ? ESCAPE '\\' "
            "OR r.student_id LIKE ? ESCAPE '\\' OR r.project_group LIKE ? ESCAPE '\\')")
        params.extend([pattern, pattern, pattern, pattern])
    if filters.status:
        clauses.append("r.status = ?")
        params.append(filters.status)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def _row_dict(row: sqlite3.Row | dict) -> dict:
    return dict(row)


class ReimbursementsRepository:
    def __init__(self, database: Database | None = None):
        self.db = database or Database.get_instance()

    def _attachments_for(self, conn, record_ids: list[str]) -> dict[str, list[dict]]:
        if not record_ids:
            return {}
        placeholders = ",".join("?" for _ in record_ids)
        rows = conn.execute(
            "SELECT * FROM reimbursement_attachments "
            f"WHERE reimbursement_id IN ({placeholders}) "
            "ORDER BY kind, created_at, id",
            record_ids,
        ).fetchall()
        grouped: dict[str, list[dict]] = {
            record_id: [] for record_id in record_ids}
        for row in rows:
            grouped.setdefault(row["reimbursement_id"], []).append(
                _row_dict(row))
        return grouped

    def summary(self, filters: ReimbursementFilter) -> dict[str, Any]:
        where, params = _where(filters)
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS count, "
                "COALESCE(SUM(r.amount_cents), 0) AS total, "
                "COALESCE(SUM(CASE WHEN r.status='draft' "
                "  THEN r.amount_cents ELSE 0 END), 0) AS draft_total, "
                "COALESCE(SUM(CASE WHEN r.status='submitted' "
                "  THEN r.amount_cents ELSE 0 END), 0) AS submitted_total "
                f"FROM reimbursements r{where}",
                params,
            ).fetchone()
        return dict(row) if row else {
            "count": 0, "total": 0, "draft_total": 0, "submitted_total": 0}

    def list_page(
        self, filters: ReimbursementFilter, page: int, page_size: int,
    ) -> tuple[list[dict], dict[str, list[dict]], int]:
        where, params = _where(filters)
        with self.db.connection() as conn:
            total = int(conn.execute(
                f"SELECT COUNT(*) FROM reimbursements r{where}", params,
            ).fetchone()[0])
            rows = conn.execute(
                "SELECT r.* FROM reimbursements r"
                f"{where} "
                "ORDER BY CASE WHEN r.expense_date = '' THEN '9999-12-31' "
                "  ELSE r.expense_date END DESC, r.created_at DESC, r.id "
                "LIMIT ? OFFSET ?",
                [*params, page_size, (page - 1) * page_size],
            ).fetchall()
            records = [_row_dict(row) for row in rows]
            attachments = self._attachments_for(
                conn, [row["id"] for row in rows])
        return records, attachments, total

    def summarize_groups(
        self, filters: ReimbursementFilter, group_by: str,
    ) -> list[dict]:
        key_sql = (
            "CASE WHEN r.expense_date = '' THEN '' "
            "ELSE substr(r.expense_date, 1, 7) END"
            if group_by == "month" else "r.category"
        )
        where, params = _where(filters)
        with self.db.connection() as conn:
            rows = conn.execute(
                f"SELECT {key_sql} AS key, COUNT(*) AS count, "
                "COALESCE(SUM(r.amount_cents), 0) AS total, "
                "COALESCE(SUM(CASE WHEN r.status='draft' "
                "  THEN r.amount_cents ELSE 0 END), 0) AS draft_total, "
                "COALESCE(SUM(CASE WHEN r.status='submitted' "
                "  THEN r.amount_cents ELSE 0 END), 0) AS submitted_total "
                f"FROM reimbursements r{where} "
                f"GROUP BY {key_sql} ORDER BY key",
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def list_for_export(self, filters: ReimbursementFilter) -> tuple[list[dict], dict[str, list[dict]]]:
        where, params = _where(filters)
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT r.* FROM reimbursements r"
                f"{where} "
                "ORDER BY CASE WHEN r.expense_date = '' THEN '9999-12-31' "
                "  ELSE r.expense_date END DESC, r.created_at DESC, r.id",
                params,
            ).fetchall()
            records = [_row_dict(row) for row in rows]
            attachments = self._attachments_for(
                conn, [row["id"] for row in rows])
        return records, attachments

    def get(self, record_id: str) -> tuple[dict | None, list[dict]]:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM reimbursements WHERE id=?", (record_id,),
            ).fetchone()
            if row is None:
                return None, []
            attachments = self._attachments_for(conn, [record_id])
        return _row_dict(row), attachments.get(record_id, [])

    def create(self, record_id: str, user: dict, record: dict, now: float) -> None:
        with self.db.connection() as conn:
            conn.execute(
                "INSERT INTO reimbursements "
                "(id, user_id, owner_username, name, title, amount_cents, "
                " expense_date, category, invoice_number, note, status, "
                " created_at, updated_at, submitted_at, student_id, project_group) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record_id, user["id"], user.get("username", ""),
                    record["name"], record["title"], record["amount_cents"],
                    record["expense_date"], record["category"],
                    record["invoice_number"], record["note"], record["status"],
                    now, now,
                    now if record["status"] == "submitted" else None,
                    record["student_id"],
                    record["project_group"],
                ),
            )
            conn.commit()

    def update(
        self, record_id: str, record: dict, now: float,
        submitted_at: float | None,
    ) -> None:
        with self.db.connection() as conn:
            # Serialize submit vs. attachment deletion so required files cannot
            # disappear between validation and committing the submitted state.
            conn.execute("BEGIN IMMEDIATE")
            if record["status"] == "submitted":
                attachments = self._attachments_for(conn, [record_id])
                require_submittable(record, attachments.get(record_id, []))
            conn.execute(
                "UPDATE reimbursements SET name=?, title=?, amount_cents=?, "
                "expense_date=?, category=?, invoice_number=?, note=?, "
                "status=?, updated_at=?, submitted_at=?, student_id=?, project_group=? WHERE id=?",
                (
                    record["name"], record["title"], record["amount_cents"],
                    record["expense_date"], record["category"],
                    record["invoice_number"], record["note"], record["status"],
                    now, submitted_at, record["student_id"], record["project_group"], record_id,
                ),
            )
            conn.commit()

    def delete(self, record_id: str) -> list[str]:
        with self.db.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                rows = conn.execute(
                    "SELECT stored_name FROM reimbursement_attachments "
                    "WHERE reimbursement_id=?", (record_id,),
                ).fetchall()
                conn.execute(
                    "DELETE FROM reimbursements WHERE id=?", (record_id,))
                conn.commit()
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
        return [str(row["stored_name"]) for row in rows]

    def count_attachments(self, record_id: str) -> int:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM reimbursement_attachments "
                "WHERE reimbursement_id=?", (record_id,),
            ).fetchone()
        return int(row[0])

    def add_attachment(
        self, record_id: str, kind: str, metadata: dict, limit: int,
    ) -> dict:
        attachment_id = uuid.uuid4().hex[:16]
        now = time.time()
        with self.db.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                count = int(conn.execute(
                    "SELECT COUNT(*) FROM reimbursement_attachments "
                    "WHERE reimbursement_id=?", (record_id,),
                ).fetchone()[0])
                if count >= limit:
                    from neuops.features.reimbursements.models import (
                        AttachmentLimitError,
                    )
                    raise AttachmentLimitError(
                        f"每条记录最多 {limit} 个附件")
                conn.execute(
                    "INSERT INTO reimbursement_attachments "
                    "(id, reimbursement_id, kind, stored_name, original_name, "
                    " content_type, size_bytes, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        attachment_id, record_id, kind,
                        metadata["stored_name"], metadata["original_name"],
                        metadata["content_type"], metadata["size_bytes"], now,
                    ),
                )
                conn.execute(
                    "UPDATE reimbursements SET updated_at=? WHERE id=?",
                    (now, record_id),
                )
                conn.commit()
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
        return self.get_attachment(record_id, attachment_id) or {}

    def get_attachment(self, record_id: str, attachment_id: str) -> dict | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM reimbursement_attachments "
                "WHERE id=? AND reimbursement_id=?",
                (attachment_id, record_id),
            ).fetchone()
        return _row_dict(row) if row else None

    def delete_attachment(self, record_id: str, attachment_id: str) -> dict | None:
        with self.db.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM reimbursement_attachments "
                "WHERE id=? AND reimbursement_id=?",
                (attachment_id, record_id),
            ).fetchone()
            if row is None:
                return None
            record = conn.execute(
                "SELECT status, category FROM reimbursements WHERE id=?", (record_id,),
            ).fetchone()
            if (record and record["status"] == "submitted"
                    and row["kind"] in required_attachment_kinds(dict(record))):
                count = conn.execute(
                    "SELECT COUNT(*) FROM reimbursement_attachments "
                    "WHERE reimbursement_id=? AND kind=?", (record_id, row["kind"]),
                ).fetchone()[0]
                if count <= 1:
                    label = ATTACHMENT_LABELS[row["kind"]]
                    raise ValidationError(f"已提交记录至少需保留一份{label}，请先上传替换文件")
            conn.execute(
                "DELETE FROM reimbursement_attachments WHERE id=?",
                (attachment_id,),
            )
            conn.execute(
                "UPDATE reimbursements SET updated_at=? WHERE id=?",
                (time.time(), record_id),
            )
            conn.commit()
        return _row_dict(row)
