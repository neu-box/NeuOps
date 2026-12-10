"""Admin/personal sub2api management API.

Administrator routes require NeuOps admin. Personal routes require login plus
the per-user ``sub2api_enabled`` grant; every request (including lazy account
provisioning) is checked server-side. Browser never receives upstream service
tokens or generated upstream passwords.
"""

from __future__ import annotations

import logging
import re

from flask import Blueprint, jsonify, request

from neuops.master.api.auth import get_current_user
from neuops.master.api.permissions import (
    require_admin,
    require_sub2api_access,
)
from neuops.master.clients.sub2api import Sub2APIConfigError, Sub2APIError
from neuops.master.services.sub2api import (
    Sub2APIMappingConflict,
    Sub2APINotConnected,
    Sub2APIService,
    get_sub2api_service,
)
from neuops.master.services.sub2api_store import Sub2APIStoreError
from neuops.master.services.codex_deploy import (
    CODEX_CONFIG_ENV,
    CodexConfigError,
    config_summary,
    normalize_codex_base_url,
    public_deploy_submission_label,
    render_codex_config,
    render_codex_preview,
)
from neuops.master.services.db import Database
from neuops.master.services.nodes_pool import Nodes_Pool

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


# ── Codex config preview / node deployment ───────────────────

def _key_for_deploy(user: dict, key_id: int) -> dict:
    """Only the user's own upstream key, fetched with the user's own token."""
    return _service().personal_key_for_deploy(user, key_id)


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


@integrations_bp.post("/sub2api/deploy-codex")
@require_sub2api_access
def deploy_codex():
    """Queue a fixed, backend-generated Codex deployment on one chosen node.

    Accepted input is deliberately tiny: ``node_id``, ``key_id`` and
    ``base_url``.  Script, environment, target path, Linux user and key value
    are generated/resolved server-side.  The complete config is sent only in
    the Worker task's ``target.env``; public task metadata and local submission
    history never contain it.
    """
    data = _json_body()
    allowed = {"node_id", "key_id", "base_url"}
    unknown = set(data) - allowed
    if unknown:
        return {
            "error": "不接受客户端自定义 script/env/user/path；"
                     f"未知字段: {', '.join(sorted(unknown))}",
        }, 400

    node_id = str(data.get("node_id") or "").strip()
    if not node_id:
        return {"error": "必须手动选择一个节点（node_id 不能为空）"}, 400

    try:
        key_id = int(data.get("key_id") or 0)
        if key_id <= 0:
            raise ValueError("key_id 必须是正整数")
        base_url = normalize_codex_base_url(data.get("base_url"))
    except (TypeError, ValueError, CodexConfigError) as exc:
        return {"error": str(exc)}, 400

    user = get_current_user()
    if not user:
        return {"error": "请先登录"}, 401
    db = Database.get_instance()
    pool = Nodes_Pool.get_nodes_pool()
    node = pool.get_node_by_id(node_id)
    if not node:
        return {"error": "所选节点不存在"}, 404

    # Live read-only /status check: a cached online flag could be stale by the
    # time the task reaches the node.
    try:
        status = pool.query_node_status(node_id)
    except Exception:
        logger.warning("部署前节点状态检查失败 node=%s", node_id)
        return {"error": "无法确认节点在线状态，请稍后重试"}, 502
    if not isinstance(status, dict) or status.get("error") or \
            node.status != "online":
        return {"error": "所选节点当前不在线，已拒绝部署"}, 409

    # API_VERSION=2 is shared by 0.4.x and 0.5.x, but 0.4.x supports neither
    # script inputs nor Host target.env. Never downgrade by embedding secrets
    # in the publicly visible command text.
    try:
        health_response = pool.forward_get_to_node(node_id, "/healthz", timeout=10)
        health = health_response.json() if health_response.ok else {}
    except (ValueError, TypeError):
        health = {}
    version = health.get("version") if isinstance(health, dict) else None
    # Early 0.5.0 development builds predate b484781. That commit introduced
    # script/argv forms together with migration 0008 (task command modes).
    schema_version = health.get("schema_version") if isinstance(health, dict) else None
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:[-+][\w.-]+)?", str(version or ""))
    if not match or tuple(map(int, match.groups())) < (0, 5, 0) or \
            not isinstance(schema_version, int) or schema_version < 8:
        shown_version = match.group(0) if match else "未知"
        return {
            "error": (
                f"所选节点 Worker 版本为 {shown_version}，自动部署需要包含脚本提交更新的 "
                "0.5.0 或更新版本（提交 b484781 及后续，任务数据库版本至少为 8）。"
                "请升级该节点 Worker，或下载配置后手动安装；"
                "未提交部署任务。"
            ),
            "code": "worker_upgrade_required",
            "worker_version": shown_version,
            "worker_schema_version": schema_version,
            "required_version": "0.5.0",
        }, 409

    cred = db.get_credential(user["id"], node.name)
    username = str((cred or {}).get("username") or "").strip()
    if not username:
        return {
            "error": "该节点尚未保存你的节点凭据，请先在设置中配置节点 Linux 用户",
        }, 400
    if username == "root":
        return {"error": "不允许以 root 节点用户部署 Codex 配置"}, 403

    try:
        key = _key_for_deploy(user, key_id)
        config = render_codex_config(str(key.get("key") or ""), base_url)
    except Exception as exc:
        return _respond_error(exc)

    script = _deploy_script()
    req = {
        "user_id": username,
        "script": script,
        "cpu": 0,
        "memory": 0,
        "mem_unit": "GB",
        "device_num": 0,
        "est_time": 0,
        "priority": 0,
        "target": {"type": "host", "env": {CODEX_CONFIG_ENV: config}},
    }
    try:
        resp = pool.forward_to_node(node_id, "/tasks", req, timeout=30)
    except ValueError:
        # A timeout can happen after Worker received the request.  Never claim
        # the task was not submitted and never retry automatically.
        logger.warning("部署任务转发结果不确定 node=%s", node_id)
        return {
            "status": "unknown",
            "retryable": False,
            "error": (
                "提交结果不确定：请求可能已被节点接收（例如超时），也可能未到达。"
                "请先检查该节点队列/任务日志，确认不存在后再手动决定是否重新提交；"
                "系统不会自动重试。"
            ),
        }, 502

    try:
        payload = resp.json()
    except ValueError:
        payload = None
    task_id = payload.get("task_id") if isinstance(payload, dict) else None
    if not resp.ok or not isinstance(task_id, str) or not task_id.strip():
        logger.warning(
            "Worker 拒绝部署任务 node=%s status=%s", node_id, resp.status_code)
        reason = ""
        # Only known validation messages are surfaced; arbitrary error bodies
        # might echo the request environment, including the secret config.
        error = payload.get("error") if isinstance(payload, dict) else None
        if error == f"系统用户 {username} 不存在":
            reason = f"：节点上不存在用户 {username}，请检查设置中的节点凭据用户名"
        elif error == "命令不能为空":
            reason = "：该 Worker 不支持脚本提交，请升级节点 Worker"
        elif error == "target 包含不支持的字段: env":
            reason = "：该 Worker 不支持 Host 环境变量，请升级节点 Worker"
        code = resp.status_code if resp.status_code in {400, 403, 409, 503} else 502
        return {"error": f"Worker 拒绝部署任务（HTTP {resp.status_code}）{reason}"}, code
    task_id = task_id.strip()

    try:
        db.record_submission(
            task_id, node_id, user["username"],
            command=public_deploy_submission_label())
    except Exception as exc:  # registration must not change queue outcome
        logger.warning("登记 Codex 部署任务失败 %s: %s", task_id, exc)

    logger.info(
        "Codex 部署任务已入队 node=%s user=%s task=%s",
        node.name, username, task_id)
    return {
        "status": "submitted",
        "message": "部署任务已提交；入队不等于成功，请打开执行日志确认结果。",
        "task_id": task_id,
        "node_id": node_id,
        "node_name": node.name,
        "node_address": f"{node.ip}:{node.port}",
        "worker_user": username,
        "base_url": base_url,
        "log_url": f"/tasks/{node_id}/{task_id}/log",
    }, 202


def _deploy_script() -> str:
    from neuops.master.services.codex_deploy import CODEX_DEPLOY_SCRIPT
    return CODEX_DEPLOY_SCRIPT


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
