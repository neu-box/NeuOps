"""CSV and ZIP export for reimbursement records and attachments."""

from __future__ import annotations

import csv
import io
import logging
import os
import re
import tempfile
import zipfile
from datetime import date

from flask import Response, make_response

from neuops.features.reimbursements import files as reimbursement_files
from neuops.features.reimbursements.service import format_cents

logger = logging.getLogger("master.reimbursements.export")

_ZIP_CSV_NAME = "报账清单.csv"
_ZIP_KIND_FOLDERS = {"invoice": "发票", "payment": "支付凭证",
                     "travel_approval": "因公出差审批表", "itinerary": "行程单"}
_ZIP_CHUNK_BYTES = 64 * 1024
_ZIP_SPOOL_BYTES = 1024 * 1024
_CSV_HEADER = [
    "ID", "姓名", "学号", "项目组", "事项/标题", "金额(CNY)", "费用日期", "类别",
    "发票号", "备注", "状态", "提交人", "创建时间", "附件数",
]


class ZipSourceMissing(Exception):
    """An attachment listed in the database is missing on disk."""


def _csv_cell(value) -> str:
    text = "" if value is None else str(value)
    # Neutralize spreadsheet formula injection in user-controlled text while
    # keeping the original text readable in the cell.
    if text and text.lstrip()[:1] in ("=", "+", "-", "@", "\t", "\r", "\n"):
        return "'" + text
    return text


def csv_text(records: list[dict]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(_CSV_HEADER)
    for record in records:
        writer.writerow([
            _csv_cell(record["id"]),
            _csv_cell(record.get("name")),
            _csv_cell(record.get("student_id")),
            _csv_cell(record.get("project_group")),
            _csv_cell(record.get("title")),
            format_cents(record.get("amount_cents", 0)),
            _csv_cell(record.get("expense_date")),
            _csv_cell(record.get("category")),
            _csv_cell(record.get("invoice_number")),
            _csv_cell(record.get("note")),
            "草稿" if record.get("status") == "draft" else "已提交",
            _csv_cell(record.get("owner_username")),
            _csv_cell(record.get("created_at")),
            int(record.get("attachment_count", 0)),
        ])
    return "\ufeff" + buffer.getvalue()


def csv_response(records: list[dict]):
    response = make_response(csv_text(records))
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = (
        f"attachment; filename=reimbursements-{date.today().isoformat()}.csv")
    response.headers["Cache-Control"] = "no-store"
    return response


def _zip_attachment_name(attachment: dict) -> str:
    """Safe archive member name: basename only, Chinese kept, no paths.

    Windows rejects ``<>:"|?*`` in file names; replace them instead of
    dropping the whole attachment name.  Linux screenshots often contain a
    colon, which must not make the archive unextractable on Windows.
    """
    raw = (attachment.get("original_name") or "").replace("\\", "/")
    base = os.path.basename(raw)
    base = re.sub(r'[<>:"|?*\x00-\x1f\x7f]', "_", base)
    base = base.strip().strip(".").strip()
    stem = os.path.splitext(base)[0].strip().strip(".").strip() or "attachment"
    stem = stem[:120].rstrip(". ").strip() or "attachment"
    stored_ext = os.path.splitext(attachment.get("stored_name") or "")[1].lower()
    if stored_ext not in (".pdf", ".jpg", ".png", ".webp"):
        stored_ext = ""
    attachment_id = re.sub(r"[^A-Za-z0-9_-]", "", str(attachment.get("id") or ""))
    suffix = f"__{attachment_id}" if attachment_id else ""
    return f"{stem}{suffix}{stored_ext}"


def _zip_stream(spool):
    """Yield the built archive and always release the temporary spool."""
    try:
        while True:
            chunk = spool.read(_ZIP_CHUNK_BYTES)
            if not chunk:
                break
            yield chunk
    finally:
        try:
            spool.close()
        except OSError:
            pass


def zip_response(records: list[dict]):
    spool = tempfile.SpooledTemporaryFile(
        max_size=_ZIP_SPOOL_BYTES, mode="w+b")
    try:
        with zipfile.ZipFile(
                spool, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            archive.writestr(_ZIP_CSV_NAME, csv_text(records))
            used_names: set[str] = set()
            for record in records:
                record_id = str(record.get("id") or "")
                for attachment in record.get("attachments", []):
                    stored_name = attachment.get("stored_name") or ""
                    path = reimbursement_files.resolve_stored_path(stored_name)
                    if path is None or not path.is_file():
                        raise ZipSourceMissing(
                            "附件文件缺失或不可读："
                            f"{attachment.get('original_name') or '未命名附件'}"
                            f"（记录 {record_id}，附件 {attachment.get('id') or '?'}）")
                    kind = attachment.get("kind")
                    if kind not in _ZIP_KIND_FOLDERS:
                        kind = "invoice"
                    member = (
                        f"{record_id}/{_ZIP_KIND_FOLDERS[kind]}/"
                        f"{_zip_attachment_name(attachment)}")
                    if member in used_names:
                        # Attachment ids already make names unique; this is a
                        # defensive guard for malformed legacy metadata.
                        member = (
                            f"{record_id}/{_ZIP_KIND_FOLDERS[kind]}/"
                            f"{attachment.get('id') or 'duplicate'}-"
                            f"{_zip_attachment_name(attachment)}")
                    used_names.add(member)
                    try:
                        archive.write(path, arcname=member)
                    except OSError as exc:
                        raise ZipSourceMissing(
                            "附件文件缺失或不可读："
                            f"{attachment.get('original_name') or '未命名附件'}"
                            f"（记录 {record_id}，附件 {attachment.get('id') or '?'}）"
                        ) from exc
        size = spool.seek(0, os.SEEK_END)
        spool.seek(0)
    except ZipSourceMissing:
        spool.close()
        raise
    except Exception:
        spool.close()
        logger.exception("报账 ZIP 导出失败")
        raise

    response = Response(
        _zip_stream(spool),
        mimetype="application/zip",
    )
    # A generator's finally block never runs if the response is closed before
    # the first iteration (HEAD/aborted client).  Register cleanup explicitly
    # as well; close is idempotent and the stream still yields chunk by chunk.
    response.call_on_close(spool.close)
    response.headers["Content-Disposition"] = (
        f"attachment; filename=reimbursements-{date.today().isoformat()}.zip")
    response.headers["Content-Type"] = "application/zip"
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Length"] = str(size)
    return response
