"""Reimbursement value objects, validation and display formatting."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

STATUSES = ("draft", "submitted")
ATTACHMENT_KINDS = ("invoice", "payment", "travel_approval", "itinerary")
ATTACHMENT_LABELS = {
    "invoice": "发票", "payment": "支付凭证", "travel_approval": "因公出差审批表",
    "itinerary": "行程单",
}

_TEXT_FIELDS = {
    "name": ("姓名", 64),
    "student_id": ("学号", 64),
    "project_group": ("项目组", 64),
    "title": ("事项/标题", 200),
    "category": ("类别", 64),
    "invoice_number": ("发票号", 128),
    "note": ("备注", 2000),
}
_AMOUNT_RE = re.compile(r"^\d{1,12}(?:\.\d{1,2})?$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MAX_AMOUNT = Decimal("99999999999.99")


class ValidationError(ValueError):
    """Invalid reimbursement input (safe to return to the client)."""


class AttachmentLimitError(ValidationError):
    """The per-record attachment count limit was reached."""


@dataclass(frozen=True)
class ReimbursementFilter:
    user_id: str | None = None
    date_from: str = ""
    date_to: str = ""
    category: str = ""
    q: str = ""
    status: str = ""


@dataclass
class ReimbursementPage:
    items: list[dict] = field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20
    summary: dict = field(default_factory=dict)


def format_cents(cents: int) -> str:
    cents = int(cents or 0)
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100}.{cents % 100:02d}"


def parse_amount_cents(value) -> int | None:
    """Parse a positive-or-zero CNY amount with at most two decimals."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValidationError("金额格式不正确")
    text = str(value).strip()
    if not text:
        return None
    if not _AMOUNT_RE.fullmatch(text):
        raise ValidationError("金额必须是非负数，最多两位小数")
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValidationError("金额格式不正确") from exc
    if not amount.is_finite() or amount < 0 or amount > _MAX_AMOUNT:
        raise ValidationError("金额超出允许范围")
    return int((amount * 100).to_integral_value())


def validate_date(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValidationError("费用日期必须是 YYYY-MM-DD")
    text = value.strip()
    if not text:
        return ""
    if not _DATE_RE.fullmatch(text):
        raise ValidationError("费用日期必须是 YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise ValidationError("费用日期不合法") from exc
    if parsed.isoformat() != text:
        raise ValidationError("费用日期必须是 YYYY-MM-DD")
    return text


def validate_status(value) -> str:
    if not isinstance(value, str):
        raise ValidationError("状态只能是 draft 或 submitted")
    status = value.strip()
    if status not in STATUSES:
        raise ValidationError("状态只能是 draft 或 submitted")
    return status


def clean_text(data: dict, key: str) -> str:
    label, limit = _TEXT_FIELDS[key]
    value = data.get(key, "")
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValidationError(f"{label}必须是文本")
    value = value.strip()
    if len(value) > limit:
        raise ValidationError(f"{label}不能超过 {limit} 个字符")
    return value


def required_attachment_kinds(record: dict) -> tuple[str, ...]:
    kinds = ("invoice", "payment")
    extra = {"差旅": ("travel_approval",), "交通": ("itinerary",)}
    return kinds + extra.get(record.get("category"), ())


def require_submittable(record: dict, attachments=()) -> None:
    missing = []
    if not record["name"]:
        missing.append("姓名")
    if not record.get("student_id"):
        missing.append("学号")
    if not record.get("project_group"):
        missing.append("项目组")
    if not record["title"]:
        missing.append("事项/标题")
    if int(record["amount_cents"]) <= 0:
        missing.append("正金额")
    if not record["expense_date"]:
        missing.append("费用日期")
    if missing:
        raise ValidationError("提交前请填写：" + "、".join(missing))
    present = {item["kind"] for item in attachments}
    missing_files = [ATTACHMENT_LABELS[kind] for kind in required_attachment_kinds(record)
                     if kind not in present]
    if missing_files:
        raise ValidationError("提交前请上传：" + "、".join(missing_files) + "（各至少一份）")
