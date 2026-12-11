"""Reimbursement business rules.

Money is stored as integer cents and converted to a two-decimal string only at
the API boundary.  Records are drafts or submitted; there is deliberately no
approval/payment workflow.  SQL lives in :mod:`repository`, file handling in
:mod:`files`, and CSV/ZIP assembly in :mod:`export`.
"""

from __future__ import annotations

import time
import uuid

from neuops.features.reimbursements.models import (
    ATTACHMENT_KINDS,
    STATUSES,
    AttachmentLimitError,
    ReimbursementFilter,
    ReimbursementPage,
    ValidationError,
    clean_text,
    format_cents,
    parse_amount_cents,
    require_submittable,
    validate_date,
    validate_status,
)
from neuops.features.reimbursements.repository import ReimbursementsRepository

__all__ = [
    "ATTACHMENT_KINDS",
    "STATUSES",
    "AttachmentLimitError",
    "ReimbursementFilter",
    "ValidationError",
    "add_attachment",
    "count_attachments",
    "create_reimbursement",
    "delete_attachment",
    "delete_reimbursement",
    "format_cents",
    "get_attachment",
    "get_reimbursement",
    "list_for_export",
    "list_reimbursements",
    "summarize_by",
    "update_reimbursement",
    "validate_date",
]

_TEXT_FIELDS = ("name", "student_id", "project_group", "title", "category", "invoice_number", "note")


def _repository() -> ReimbursementsRepository:
    return ReimbursementsRepository()


def _format_attachment(row: dict) -> dict:
    item = dict(row)
    item["previewable"] = str(item.get("content_type", "")).startswith("image/")
    return item


def _format_record(
    row: dict, attachments: list[dict] | None = None,
) -> dict:
    record = dict(row)
    cents = int(record.pop("amount_cents", 0) or 0)
    record["amount"] = format_cents(cents)
    record["amount_cents"] = cents
    record["status"] = record.get("status") or "draft"
    items = [_format_attachment(item) for item in (attachments or [])]
    record["attachment_count"] = len(items)
    record["attachments"] = items
    return record


def _format_summary(raw: dict) -> dict:
    return {
        "count": int(raw.get("count", 0)),
        "total": format_cents(raw.get("total", 0)),
        "draft_total": format_cents(raw.get("draft_total", 0)),
        "submitted_total": format_cents(raw.get("submitted_total", 0)),
    }


def _normalize(data: dict, base: dict | None = None) -> dict:
    result = dict(base or {
        "name": "",
        "student_id": "",
        "project_group": "",
        "title": "",
        "amount_cents": 0,
        "expense_date": "",
        "category": "",
        "invoice_number": "",
        "note": "",
        "status": "draft",
    })
    for key in _TEXT_FIELDS:
        if base is None or key in data:
            result[key] = clean_text(data, key)
    if base is None or "amount" in data:
        result["amount_cents"] = parse_amount_cents(data.get("amount")) or 0
    if base is None or "expense_date" in data:
        result["expense_date"] = validate_date(data.get("expense_date") or "")
    if base is None:
        result["status"] = validate_status(data.get("status", "draft"))
    elif "status" in data:
        result["status"] = validate_status(data.get("status"))
    return result


def list_reimbursements(
    filters: ReimbursementFilter,
    page: int = 1,
    page_size: int = 20,
) -> ReimbursementPage:
    page = max(1, int(page or 1))
    page_size = min(100, max(1, int(page_size or 20)))
    repo = _repository()
    records, attachments, total = repo.list_page(filters, page, page_size)
    return ReimbursementPage(
        items=[
            _format_record(row, attachments.get(row["id"], []))
            for row in records
        ],
        total=total,
        page=page,
        page_size=page_size,
        summary=_format_summary(repo.summary(filters)),
    )


def summarize_by(
    filters: ReimbursementFilter,
    group_by: str = "month",
) -> dict:
    if group_by not in ("month", "category"):
        raise ValidationError("group_by 只能是 month 或 category")
    repo = _repository()
    groups = repo.summarize_groups(filters, group_by)
    return {
        **_format_summary(repo.summary(filters)),
        "group_by": group_by,
        "groups": [
            {
                "key": row["key"] or "",
                "count": int(row["count"]),
                "total": format_cents(row["total"]),
                "draft_total": format_cents(row["draft_total"]),
                "submitted_total": format_cents(row["submitted_total"]),
            }
            for row in groups
        ],
    }


def list_for_export(filters: ReimbursementFilter) -> list[dict]:
    records, attachments = _repository().list_for_export(filters)
    return [
        _format_record(row, attachments.get(row["id"], []))
        for row in records
    ]


def get_reimbursement(record_id: str) -> dict | None:
    row, attachments = _repository().get(record_id)
    if row is None:
        return None
    return _format_record(row, attachments)


def create_reimbursement(user: dict, data: dict) -> dict:
    record = _normalize(data)
    if record["status"] == "submitted":
        require_submittable(record)
    record_id = uuid.uuid4().hex[:16]
    _repository().create(record_id, user, record, time.time())
    return get_reimbursement(record_id)


def update_reimbursement(record_id: str, data: dict) -> dict | None:
    existing = get_reimbursement(record_id)
    if existing is None:
        return None
    base = {key: existing.get(key, "") for key in _TEXT_FIELDS}
    base.update({
        "amount_cents": existing["amount_cents"],
        "expense_date": existing["expense_date"],
        "status": existing["status"],
    })
    record = _normalize(data, base)
    now = time.time()
    submitted_at = existing.get("submitted_at")
    if record["status"] == "submitted" and existing["status"] != "submitted":
        submitted_at = now
    if record["status"] != "submitted":
        submitted_at = None
    _repository().update(record_id, record, now, submitted_at)
    return get_reimbursement(record_id)


def delete_reimbursement(record_id: str) -> list[str]:
    return _repository().delete(record_id)


def count_attachments(record_id: str) -> int:
    return _repository().count_attachments(record_id)


def add_attachment(
    record_id: str,
    kind: str,
    metadata: dict,
    limit: int,
) -> dict:
    if kind not in ATTACHMENT_KINDS:
        raise ValidationError("附件类型只能是 invoice、payment、travel_approval 或 itinerary")
    row = _repository().add_attachment(record_id, kind, metadata, limit)
    return _format_attachment(row) if row else {}


def get_attachment(record_id: str, attachment_id: str) -> dict | None:
    row = _repository().get_attachment(record_id, attachment_id)
    return _format_attachment(row) if row else None


def delete_attachment(record_id: str, attachment_id: str) -> dict | None:
    row = _repository().delete_attachment(record_id, attachment_id)
    return _format_attachment(row) if row else None
