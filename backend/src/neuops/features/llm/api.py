"""Admin/personal sub2api management API.

Administrator routes require NeuOps admin. Personal routes require login plus
the per-user ``sub2api_enabled`` grant; every request (including lazy account
provisioning) is checked server-side. Browser never receives upstream service
tokens or generated upstream passwords.
"""

from __future__ import annotations

import logging

from flask import Blueprint, Response, jsonify, request

from neuops.features.auth.api import get_current_user
from neuops.features.auth.permissions import (
    require_admin,
    require_sub2api_access,
)
from neuops.features.llm.client import Sub2APIConfigError, Sub2APIError
from neuops.features.llm.service import (
    Sub2APIMappingConflict,
    Sub2APINotConnected,
    Sub2APIService,
    get_sub2api_service,
)
from neuops.features.llm.store import Sub2APIStoreError
from neuops.features.llm.codex import (
    CODEX_SETUP_FILENAME,
    config_summary,
    normalize_codex_base_url,
    render_codex_config,
    render_codex_preview,
    render_codex_setup_script,
)

integrations_bp = Blueprint("integrations", __name__)
logger = logging.getLogger("master.integrations")


def _json_body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _service() -> Sub2APIService:
    return get_sub2api_service()


def _respond_error(exc: Exception):
    if isinstance(exc, Sub2APIMappingConflict):
        return {
            "error": str(exc),
            "code": "mapping_conflict",
            "local_user_id": exc.local_user_id,
            "upstream_user_id": exc.upstream_user_id,
        }, 409
    if isinstance(exc, Sub2APINotConnected):
        return {"error": str(exc), "code": "sub2api_not_connected"}, 503
    if isinstance(exc, Sub2APIConfigError):
        return {"error": str(exc)}, 500
    if isinstance(exc, PermissionError):
        return {"error": str(exc)}, 403
    if isinstance(exc, LookupError):
        return {"error": str(exc)}, 404
    if isinstance(exc, (ValueError, TypeError)):
        return {"error": str(exc)}, 400
    if isinstance(exc, Sub2APIStoreError):
        logger.warning("sub2api 凭据存储错误: %s", exc)
        return {"error": "sub2api 凭据存储不可用"}, 500
    if isinstance(exc, Sub2APIError):
        status = exc.status_code if exc.status_code in {
            401, 403, 404, 409, 429,
        } else 502
        return {"error": str(exc)}, status
    logger.exception("sub2api 集成未处理异常")
    return {"error": "服务器内部错误"}, 500


# ── Personal model-service page ───────────────────────────────

@integrations_bp.get("/sub2api/service")
@require_sub2api_access
def personal_service():
    """Only the configured client-facing model URL; no admin URL/token."""
    try:
        setting = _service().service_settings()
        return {
            "service": {
                "name": "sub2api",
                "public_base_url": setting["public_base_url"],
                "updated_at": setting.get("updated_at"),
            },
        }, 200
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.get("/sub2api/account")
@require_sub2api_access
def personal_account():
    try:
        return _service().personal_account(get_current_user()), 200
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.get("/sub2api/keys")
@require_sub2api_access
def personal_keys():
    try:
        return _service().personal_keys(get_current_user()), 200
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.get("/sub2api/usage/summary")
@require_sub2api_access
def personal_usage_summary():
    if request.args:
        return {"error": "用量概览不接受查询参数"}, 400
    try:
        data = _service().personal_usage_summary(get_current_user())
        return data, 200, {"Cache-Control": "no-store"}
    except Exception as exc:
        return _respond_error(exc)


def _quota_response(fetch):
    if request.args:
        return {"error": "周额度不接受查询参数"}, 400
    try:
        return fetch(), 200, {"Cache-Control": "no-store"}
    except (Sub2APIError, Sub2APIStoreError, PermissionError):
        # Do not expose administrator API errors or propagate its 401 to NeuOps.
        return {"error": "Codex 周额度暂不可用"}, 503
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.get("/sub2api/weekly-quota")
@require_sub2api_access
def personal_weekly_quota():
    return _quota_response(lambda: _service().personal_weekly_quota(get_current_user()))


def _usage_paging() -> dict[str, int]:
    if set(request.args) - {"days", "page"}:
        raise ValueError("仅支持 days 和 page 参数")
    try:
        days = int(request.args.get("days", "7"))
        page = int(request.args.get("page", "1"))
    except ValueError as exc:
        raise ValueError("查询天数和页码必须是整数") from exc
    return {"days": days, "page": page}


@integrations_bp.get("/sub2api/usage")
@require_sub2api_access
def personal_usage():
    try:
        data = _service().personal_usage(get_current_user(), **_usage_paging())
        return data, 200, {"Cache-Control": "no-store"}
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.post("/sub2api/keys")
@require_sub2api_access
def personal_create_key():
    try:
        return _service().personal_create_key(
            get_current_user(), _json_body()), 201
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.delete("/sub2api/keys/<int:key_id>")
@require_sub2api_access
def personal_delete_key(key_id: int):
    try:
        return _service().personal_delete_key(
            get_current_user(), key_id), 200
    except Exception as exc:
        return _respond_error(exc)


# ── Codex config preview / downloadable setup script ─────────

def _key_for_deploy(user: dict, key_id: int) -> dict:
    """Only the user's own upstream key, fetched with the user's own token."""
    return _service().personal_key_for_deploy(user, key_id)


def _codex_key_and_url() -> tuple[dict, str]:
    key_id = int(request.args.get("key_id") or 0)
    if key_id <= 0:
        raise ValueError("key_id 必须是正整数")
    base_url = normalize_codex_base_url(request.args.get("base_url"))
    return _key_for_deploy(get_current_user(), key_id), base_url


@integrations_bp.get("/sub2api/codex-config")
@require_sub2api_access
def codex_config():
    """Render the canonical config; preview is masked unless explicitly asked.

    ``include_secret=1`` is used only by the copy/download buttons.  The
    browser preview must stay masked even though the user owns the key.
    """
    try:
        key_id = int(request.args.get("key_id") or 0)
        if key_id <= 0:
            raise ValueError("key_id 必须是正整数")
        base_url = normalize_codex_base_url(request.args.get("base_url"))
        include_secret = request.args.get("include_secret") == "1"
        if include_secret:
            key = _key_for_deploy(get_current_user(), key_id)
            config = render_codex_config(str(key.get("key") or ""), base_url)
        else:
            config = render_codex_preview(base_url)
        response = jsonify({
            "config": config,
            "masked": not include_secret,
            **config_summary(base_url),
        })
        response.headers["Cache-Control"] = "no-store"
        return response, 200
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.get("/sub2api/codex-setup.sh")
@require_sub2api_access
def codex_setup_script():
    """Download a standalone script with the current key and admin URL.

    The key is resolved with the current user's own upstream token.  The
    response is an attachment and is never logged; it is only generated when
    the user explicitly downloads it.
    """
    try:
        key, base_url = _codex_key_and_url()
        script = render_codex_setup_script(
            str(key.get("key") or ""), base_url)
        response = Response(
            script,
            mimetype="text/x-shellscript",
        )
        response.headers["Content-Disposition"] = (
            f'attachment; filename="{CODEX_SETUP_FILENAME}"')
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response, 200
    except Exception as exc:
        return _respond_error(exc)


# ── Administrator model-service management ────────────────────

@integrations_bp.get("/sub2api/admin/service")
@require_admin
def admin_service():
    """Single editable service root; saving does not require upstream login."""
    try:
        return {"service": _service().service_settings()}, 200
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.put("/sub2api/admin/service")
@require_admin
def admin_save_service():
    data = _json_body()
    unknown = set(data) - {"base_url"}
    if unknown or not str(data.get("base_url") or "").strip():
        return {"error": "仅允许提供非空 base_url"}, 400
    try:
        result = _service().update_service_url(str(data["base_url"]))
        return {
            "service": result,
            "message": (
                "服务地址已更新，请重新连接；已有账户关联保留"
                if result.get("changed") else "服务地址未变化"
            ),
        }, 200
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.get("/sub2api/admin/connection")
@require_admin
def admin_connection():
    try:
        return {"connection": _service().connection_status()}, 200
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.post("/sub2api/admin/connect")
@require_admin
def admin_connect():
    data = _json_body()
    try:
        return {
            "connection": _service().connect_admin(
                str(data.get("email") or ""),
                str(data.get("password") or ""),
            ),
        }, 200
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.post("/sub2api/admin/disconnect")
@require_admin
def admin_disconnect():
    try:
        _service().disconnect_admin()
        return {"message": "已断开 sub2api 管理员连接"}, 200
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.get("/sub2api/admin/users")
@require_admin
def admin_users():
    try:
        return _service().admin_list_users(
            page=request.args.get("page", 1, type=int),
            page_size=request.args.get("page_size", 20, type=int),
            search=(request.args.get("search") or "").strip(),
        ), 200
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.get("/sub2api/admin/users/<int:user_id>/usage/summary")
@require_admin
def admin_usage_summary(user_id: int):
    if request.args:
        return {"error": "用量概览不接受查询参数"}, 400
    try:
        data = _service().admin_usage_summary(user_id)
        return data, 200, {"Cache-Control": "no-store"}
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.get("/sub2api/admin/users/<int:user_id>/usage")
@require_admin
def admin_usage(user_id: int):
    try:
        data = _service().admin_usage(user_id, **_usage_paging())
        return data, 200, {"Cache-Control": "no-store"}
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.put("/sub2api/admin/users/<int:user_id>")
@require_admin
def admin_update_user(user_id: int):
    data = _json_body()
    allowed_fields = {"status", "balance", "allowed_groups"}
    unknown = set(data) - allowed_fields
    if unknown or not data:
        return {"error": "仅允许更新 status/balance/allowed_groups"}, 400
    try:
        return {
            "user": _service().admin_update_user(user_id, data),
        }, 200
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.get("/sub2api/admin/groups")
@require_admin
def admin_groups():
    try:
        return {"groups": _service().admin_list_groups()}, 200
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.get("/sub2api/admin/weekly-quota")
@require_admin
def admin_weekly_quota():
    return _quota_response(lambda: _service().admin_weekly_quota())


@integrations_bp.get("/sub2api/admin/links")
@require_admin
def admin_links():
    try:
        return {"links": _service().admin_list_links()}, 200
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.post("/sub2api/admin/links/<local_user_id>/resolve")
@require_admin
def admin_resolve_link(local_user_id: str):
    try:
        return {
            "mapping": _service().admin_resolve_conflict(local_user_id),
        }, 200
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.post("/sub2api/admin/links/<local_user_id>/bind")
@require_admin
def admin_bind_link(local_user_id: str):
    data = _json_body()
    try:
        upstream_id = int(data.get("upstream_user_id") or 0)
        if upstream_id <= 0:
            raise ValueError("upstream_user_id 必须是正整数")
        return {
            "mapping": _service().admin_bind_existing(
                local_user_id=local_user_id,
                upstream_user_id=upstream_id,
                email=str(data.get("email") or ""),
                password=str(data.get("password") or ""),
            ),
        }, 200
    except Exception as exc:
        return _respond_error(exc)


@integrations_bp.delete("/sub2api/admin/links/<local_user_id>")
@require_admin
def admin_delete_link(local_user_id: str):
    try:
        _service().admin_delete_link(local_user_id)
        return {"message": "映射已解除，上游账户未删除"}, 200
    except Exception as exc:
        return _respond_error(exc)
