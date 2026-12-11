"""Reimbursement HTTP API: validation, ownership and private attachments.

There is no approval/payment workflow; records are ``draft`` or ``submitted``.
Ordinary users are always scoped to their own records.  Administrators may read
and export the whole set but still may not edit/delete another user's records.
Attachments are only served through this authenticated module.
"""

from __future__ import annotations

import logging

from flask import Blueprint, current_app, request, send_file

from neuops.features.auth.api import get_current_user, login_required
from neuops.features.reimbursements import export, files as reimbursement_files
from neuops.features.reimbursements.files import UploadError
from neuops.features.reimbursements.models import (
    ATTACHMENT_KINDS,
    STATUSES,
    AttachmentLimitError,
    ReimbursementFilter,
    ValidationError,
    validate_date,
)
from neuops.config import content_dir
from neuops.features.reimbursements.service import (
    add_attachment,
    count_attachments,
    create_reimbursement,
    delete_attachment,
    delete_reimbursement,
    format_cents,
    get_attachment,
    get_reimbursement,
    list_for_export,
    list_reimbursements,
    summarize_by,
    update_reimbursement,
)

reimbursement_bp = Blueprint("reimbursements", __name__)
logger = logging.getLogger("master.reimbursements")

_API = "/api/reimbursements"


def _limits_json() -> dict:
    return {
        "max_file_bytes": reimbursement_files.max_file_bytes(),
        "max_attachments": reimbursement_files.max_attachments(),
    }


def _current_user() -> dict:
    return get_current_user() or {}


def _is_admin(user: dict) -> bool:
    return user.get("role") == "admin"


def _error(message: str, status: int = 400):
    return {"error": message}, status


def _attachment_json(record_id: str, attachment: dict) -> dict:
    item = {
        key: attachment.get(key)
        for key in (
            "id", "kind", "original_name", "content_type",
            "size_bytes", "created_at", "previewable",
        )
    }
    base = f"{_API}/{record_id}/attachments/{attachment['id']}/file"
    item["file_url"] = base
    item["download_url"] = f"{base}?download=1"
    return item


def _record_json(record: dict, user: dict) -> dict:
    result = dict(record)
    is_owner = result.get("user_id") == user.get("id")
    result["is_owner"] = is_owner
    result["can_edit"] = is_owner
    result["amount"] = format_cents(result.get("amount_cents", 0))
    result["attachments"] = [
        _attachment_json(result["id"], item)
        for item in result.get("attachments", [])
    ]
    result["attachment_count"] = len(result["attachments"])
    return result


def _filters(user: dict) -> ReimbursementFilter:
    admin = _is_admin(user)
    if admin:
        requested_user = (request.args.get("user_id") or "").strip()
        user_id = requested_user or None
    else:
        user_id = user.get("id")
    date_from = validate_date(request.args.get("date_from") or "")
    date_to = validate_date(request.args.get("date_to") or "")
    if date_from and date_to and date_from > date_to:
        raise ValidationError("开始日期不能晚于结束日期")
    status = (request.args.get("status") or "").strip()
    if status and status not in STATUSES:
        raise ValidationError("状态只能是 draft 或 submitted")
    category = (request.args.get("category") or "").strip()
    q = (request.args.get("q") or "").strip()
    if len(category) > 64 or len(q) > 200:
        raise ValidationError("筛选条件过长")
    return ReimbursementFilter(
        user_id=user_id,
        date_from=date_from,
        date_to=date_to,
        category=category,
        q=q,
        status=status,
    )


def _readable(record: dict, user: dict) -> bool:
    return record.get("user_id") == user.get("id") or _is_admin(user)


def _load_readable(record_id: str):
    record = get_reimbursement(record_id)
    if record is None:
        return None, _error("报账记录不存在", 404)
    if not _readable(record, _current_user()):
        return None, _error("报账记录不存在", 404)
    return record, None


def _load_writable(record_id: str):
    record, error = _load_readable(record_id)
    if error is not None:
        return None, error
    if record.get("user_id") != _current_user().get("id"):
        return None, _error("只能修改/删除本人报账记录", 403)
    return record, None


@reimbursement_bp.route("", methods=["GET"])
@reimbursement_bp.route("/", methods=["GET"])
@login_required
def list_records():
    try:
        filters = _filters(_current_user())
        page = request.args.get("page", 1, type=int) or 1
        page_size = request.args.get("page_size", 20, type=int) or 20
        result = list_reimbursements(filters, page=page, page_size=page_size)
    except ValidationError as exc:
        return _error(str(exc))
    user = _current_user()
    return {
        "reimbursements": [_record_json(item, user) for item in result.items],
        "total": result.total,
        "page": result.page,
        "page_size": result.page_size,
        "summary": result.summary,
        "is_admin": _is_admin(user),
        "limits": _limits_json(),
    }, 200


@reimbursement_bp.route("/summary", methods=["GET"])
@login_required
def summary():
    try:
        filters = _filters(_current_user())
        data = summarize_by(
            filters, (request.args.get("group_by") or "month").strip())
    except ValidationError as exc:
        return _error(str(exc))
    return data, 200


@reimbursement_bp.get("/examples/<name>")
@login_required
def travel_example(name: str):
    # Only these two editable examples are exposed, never arbitrary content.
    examples = {
        "travel-approval.doc": ("因公出差审批表_示例.doc", "application/msword"),
        "travel-approval.png": ("因公初查审批表_示例2.png", "image/png"),
    }
    if name not in examples:
        return _error("示例不存在", 404)
    filename, mimetype = examples[name]
    path = content_dir() / filename
    if not path.is_file():
        return _error("示例文件不存在", 404)
    response = send_file(path, mimetype=mimetype, as_attachment=name.endswith(".doc"),
                         download_name=filename, max_age=0)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "private, no-store"
    return response


@reimbursement_bp.route("/export.zip", methods=["GET"])
@login_required
def export_zip():
    try:
        filters = _filters(_current_user())
        records = list_for_export(filters)
        return export.zip_response(records)
    except ValidationError as exc:
        return _error(str(exc))
    except export.ZipSourceMissing as exc:
        return _error(str(exc), 409)
    except Exception:
        logger.exception("报账 ZIP 导出失败")
        return _error("导出压缩包失败", 500)


@reimbursement_bp.route("/export.csv", methods=["GET"])
@login_required
def export_csv():
    try:
        filters = _filters(_current_user())
        records = list_for_export(filters)
    except ValidationError as exc:
        return _error(str(exc))
    return export.csv_response(records)


@reimbursement_bp.route("", methods=["POST"])
@reimbursement_bp.route("/", methods=["POST"])
@login_required
def create_record():
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return _error("请求体必须是 JSON 对象")
    try:
        record = create_reimbursement(_current_user(), data)
    except ValidationError as exc:
        return _error(str(exc))
    return {
        "reimbursement": _record_json(record, _current_user()),
        "limits": _limits_json(),
        "message": "报账记录已保存",
    }, 201


@reimbursement_bp.route("/<record_id>", methods=["GET"])
@login_required
def get_record(record_id: str):
    record, error = _load_readable(record_id)
    if error is not None:
        return error
    return {
        "reimbursement": _record_json(record, _current_user()),
        "limits": _limits_json(),
    }, 200


@reimbursement_bp.route("/<record_id>", methods=["PUT"])
@login_required
def update_record(record_id: str):
    record, error = _load_writable(record_id)
    if error is not None:
        return error
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return _error("请求体必须是 JSON 对象")
    try:
        updated = update_reimbursement(record_id, data)
    except ValidationError as exc:
        return _error(str(exc))
    if updated is None:
        return _error("报账记录不存在", 404)
    return {
        "reimbursement": _record_json(updated, _current_user()),
        "limits": _limits_json(),
        "message": "报账记录已更新",
    }, 200


@reimbursement_bp.route("/<record_id>", methods=["DELETE"])
@login_required
def remove_record(record_id: str):
    _record, error = _load_writable(record_id)
    if error is not None:
        return error
    stored_names = delete_reimbursement(record_id)
    for stored_name in stored_names:
        if not reimbursement_files.remove_stored(stored_name):
            logger.warning("报账附件清理失败: %s", stored_name)
    return {"message": "报账记录已删除"}, 200


@reimbursement_bp.route("/<record_id>/attachments", methods=["POST"])
@login_required
def upload_attachment(record_id: str):
    # Check the request envelope before touching request.form/files.  Flask
    # 3.0+ enforces the app-level MAX_CONTENT_LENGTH while parsing; the
    # Content-Length check gives an immediate JSON 413 for ordinary uploads.
    request_limit = current_app.config["MAX_CONTENT_LENGTH"]
    length = request.content_length
    if length is not None and length > request_limit:
        return _error("上传请求过大", 413)
    _record, error = _load_writable(record_id)
    if error is not None:
        return error
    kind = (request.form.get("kind") or "").strip()
    if kind not in ATTACHMENT_KINDS:
        return _error("附件类型只能是 invoice、payment、travel_approval 或 itinerary")
    limit = reimbursement_files.max_attachments()
    if count_attachments(record_id) >= limit:
        return _error(f"每条记录最多 {limit} 个附件")

    metadata = None
    try:
        metadata = reimbursement_files.store_upload(
            request.files.get("file"), allow_word=kind == "travel_approval")
        attachment = add_attachment(record_id, kind, metadata, limit)
    except UploadError as exc:
        return _error(str(exc), exc.status)
    except AttachmentLimitError as exc:
        if metadata:
            reimbursement_files.remove_stored(metadata["stored_name"])
        return _error(str(exc))
    except ValidationError as exc:
        if metadata:
            reimbursement_files.remove_stored(metadata["stored_name"])
        return _error(str(exc))
    except Exception:
        if metadata:
            reimbursement_files.remove_stored(metadata["stored_name"])
        logger.exception("报账附件保存失败: %s", record_id)
        return _error("附件保存失败，记录未修改", 500)

    return {
        "attachment": _attachment_json(record_id, attachment),
        "message": "附件已上传",
    }, 201


@reimbursement_bp.route(
    "/<record_id>/attachments/<attachment_id>/file", methods=["GET"])
@login_required
def attachment_file(record_id: str, attachment_id: str):
    _record, error = _load_readable(record_id)
    if error is not None:
        return error
    attachment = get_attachment(record_id, attachment_id)
    if attachment is None:
        return _error("附件不存在", 404)
    path = reimbursement_files.resolve_stored_path(
        attachment.get("stored_name") or "")
    if path is None or not path.is_file():
        return _error("附件文件不存在", 404)

    is_image = attachment["content_type"].startswith("image/")
    inline_requested = request.args.get("inline") == "1"
    as_attachment = (
        request.args.get("download") == "1"
        or attachment["content_type"] in (
            "application/msword",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        or (not is_image and not inline_requested)
    )
    response = send_file(
        path,
        mimetype=attachment["content_type"],
        as_attachment=as_attachment,
        download_name=attachment["original_name"],
        conditional=True,
        max_age=0,
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


@reimbursement_bp.route(
    "/<record_id>/attachments/<attachment_id>", methods=["DELETE"])
@login_required
def remove_attachment(record_id: str, attachment_id: str):
    _record, error = _load_writable(record_id)
    if error is not None:
        return error
    try:
        attachment = delete_attachment(record_id, attachment_id)
    except ValidationError as exc:
        return _error(str(exc))
    if attachment is None:
        return _error("附件不存在", 404)
    if not reimbursement_files.remove_stored(attachment["stored_name"]):
        logger.warning("报账附件文件清理失败: %s", attachment["stored_name"])
    return {"message": "附件已删除"}, 200
