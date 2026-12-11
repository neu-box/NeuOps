"""Task entry points: submit, query, logs and deletion.

Permission model (enforced server-side):
  - submit: ``user_id`` is always injected from the session, never trusted from
    the request body;
  - queue metadata is visible to everyone, but uploaded script bodies are never
    returned;
  - logs/deletion: administrators or the task owner.  Locally created script
    tasks use the NeuOps ``owner_user_id`` so two accounts sharing the same node
    OS username do not inherit each other's access.  The legacy shared-log
    switch does not override script ownership.
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor

from flask import Blueprint, request

from neuops.config import env_text
from neuops.features.auth.api import get_current_user, login_required
from neuops.features.auth.repository import CredentialsRepository
from neuops.features.nodes.compat import host_env_script_support
from neuops.features.nodes.pool import Nodes_Pool
from neuops.features.tasks.repository import TaskSubmissionRepository
from neuops.features.tasks.scripts import (
    ScriptValidationError,
    public_script_label,
    public_script_payload,
    validate_script_upload,
)
from neuops.features.tasks.service import (
    sanitize_queue,
    sanitize_task,
    script_submission_response,
)
from neuops.infra.database import Database

tasks_bp = Blueprint("tasks", __name__)
logger = logging.getLogger("master.tasks")

_LOGS_SHARED = env_text("NEU_BOX_LOGS_SHARED", "0") in ("1", "true", "yes")


def _db() -> Database:
    return Database.get_instance()


def _submissions() -> TaskSubmissionRepository:
    return TaskSubmissionRepository(_db())


def _credentials() -> CredentialsRepository:
    return CredentialsRepository(_db())


def _current_username() -> str:
    user = get_current_user()
    return user["username"] if user else ""


def _node_name(node_id: str) -> str | None:
    try:
        node = Nodes_Pool.get_nodes_pool().get_node_by_id(node_id)
    except Exception:
        return None
    return node.name if node else None


def _labels_for(user: dict | None, node_name: str | None) -> set[str]:
    labels: set[str] = set()
    if not user:
        return labels
    labels.add(user["username"])
    if node_name:
        cred = _credentials().get(user["id"], node_name)
        if cred and cred.get("username"):
            labels.add(cred["username"])
    return labels


def _my_labels(node_name: str | None) -> set[str]:
    return _labels_for(get_current_user(), node_name)


def _worker_user_id(node_id: str, user: dict | None = None) -> str:
    user = user or get_current_user()
    username = user["username"] if user else ""
    node_name = _node_name(node_id)
    if node_name and user:
        cred = _credentials().get(user["id"], node_name)
        if cred and cred.get("username"):
            return cred["username"]
    return username


def _is_admin(user: dict | None = None) -> bool:
    user = user or get_current_user()
    return bool(user and user.get("role") == "admin")


def _forward(
    node_id: str,
    path: str,
    params: dict | None = None,
    method: str = "GET",
    body: dict | None = None,
    timeout: int = 30,
):
    pool = Nodes_Pool.get_nodes_pool()
    if method.upper() == "GET":
        return pool.forward_get_to_node(
            node_id, path, params=params, timeout=timeout)
    return pool.forward_to_node(
        node_id, path, body or {}, method=method, timeout=timeout)


def _script_metadata(node_id: str, task_ids: list[str]) -> dict[str, dict]:
    try:
        return _submissions().script_metadata_for_node(node_id, task_ids)
    except Exception as exc:
        logger.warning("读取脚本任务元数据失败: %s", exc)
        return {}


def _metadata_owner(metadata: dict | None) -> str:
    if not isinstance(metadata, dict):
        return ""
    return str(metadata.get("owner_user_id") or "")


def _task_is_script(task: dict | None) -> bool:
    """Worker-side script markers; command_argv alone is not a marker."""
    if not isinstance(task, dict):
        return False
    return str(task.get("mode") or "").lower() == "script" \
        or bool(task.get("script"))


def _metadata_is_script(metadata: dict | None, task: dict | None) -> bool:
    if isinstance(metadata, dict) and metadata.get("submission_kind") == "script":
        return True
    return _task_is_script(task)


def _in_my_queue(
    task: dict,
    metadata: dict | None,
    labels: set[str],
    user: dict | None,
) -> bool:
    owner_id = _metadata_owner(metadata)
    if owner_id and _metadata_is_script(metadata, task):
        return bool(user and user.get("id") == owner_id)
    return task.get("user_id") in labels


def _queue_payload(
    node_id: str,
    *,
    user: dict | None = None,
    mine: bool = False,
    timeout: int = 10,
):
    """Fetch and sanitize one node queue.

    ``mine`` filters by the local script owner when known, otherwise by the
    historical WebUI/OS username labels.
    """
    resp = _forward(node_id, "/tasks", timeout=timeout)
    payload = resp.json()
    if isinstance(payload, dict) and "queue" in payload:
        queue = [
            task for task in payload["queue"]
            if isinstance(task, dict) and task.get("kind") != "acquire"
        ]
        task_ids = [str(task.get("task_id") or "") for task in queue]
        metadata = _script_metadata(node_id, task_ids)
        if mine and user:
            labels = _labels_for(user, _node_name(node_id))
            queue = [
                task for task in queue
                if _in_my_queue(
                    task,
                    metadata.get(str(task.get("task_id") or "")),
                    labels,
                    user,
                )
            ]
        payload["queue"] = sanitize_queue(queue, metadata)
    return resp, payload


def _sandbox_owners(node_id: str) -> dict[str, str]:
    try:
        resp = _forward(node_id, "/sandbox/list", timeout=10)
        data = resp.json() if resp.ok else {}
    except ValueError:
        return {}
    return {
        sandbox["name"]: (sandbox.get("owner") or "")
        for sandbox in data.get("sandboxes") or []
        if sandbox.get("name")
    }


def _task_detail(node_id: str, task_id: str) -> dict | None:
    try:
        resp = _forward(node_id, f"/tasks/{task_id}", timeout=10)
        if not resp.ok:
            return None
        payload = resp.json()
        if not isinstance(payload, dict) or payload.get("error"):
            return None
        return payload
    except (ValueError, TypeError):
        return None


def _task_owner(node_id: str, task_id: str) -> str | None:
    detail = _task_detail(node_id, task_id)
    return detail.get("user_id") if detail else None


# ═══════════════════════════════════════════════════════════════
# Submit
# ═══════════════════════════════════════════════════════════════

@tasks_bp.route("", methods=["POST"])
@login_required
def create_task():
    if request.files or request.mimetype == "multipart/form-data":
        return _create_script_task()
    return _create_command_task()


def _resource_fields(data: dict) -> dict:
    return {
        "cpu": data.get("cpu", 0),
        "memory": data.get("memory", 0),
        "mem_unit": data.get("mem_unit", "GB"),
        "device_num": data.get("device_num", 0),
        "device_ids": data.get("device_ids"),
        "est_time": data.get("est_time", 0),
        "priority": data.get("priority", 0),
    }


def _optional_timeout(data: dict) -> dict:
    if data.get("timeout") is None:
        return {}
    return {"timeout": data.get("timeout")}


def _create_command_task():
    data = request.get_json(silent=True) or {}
    if not data:
        return {"error": "请求体不能为空"}, 400

    node_id = (data.get("node_id") or "").strip()
    if not node_id:
        return {"error": "node_id 不能为空"}, 400

    command = (data.get("command") or "").strip()
    if not command:
        return {"error": "命令不能为空"}, 400

    user = get_current_user()
    if not user:
        return {"error": "登录状态异常，请重新登录"}, 401

    worker_user = _worker_user_id(node_id, user)
    if worker_user == "root":
        return {"error": "普通任务不允许以 root 身份提交"}, 403

    req = {
        "command": command,
        "user_id": worker_user,
        **_resource_fields(data),
        "target": data.get("target"),
        **_optional_timeout(data),
    }
    try:
        resp = _forward(node_id, "/tasks", method="POST", body=req)
        payload = resp.json()
    except ValueError as exc:
        return {"error": f"{exc}。请检查是否选择了正确的节点"}, 404

    if resp.ok and isinstance(payload, dict) and payload.get("task_id"):
        try:
            _submissions().record(
                payload["task_id"], node_id, user["username"],
                command=command[:2000],
                submission_kind="command",
                owner_user_id=user["id"],
            )
        except Exception as exc:
            logger.warning("登记任务提交失败 %s: %s", payload["task_id"], exc)

    # Keep the Worker response for ordinary commands (validation error,
    # priority, queue_position, timeout, etc.) exactly as before.
    return payload, resp.status_code


def _worker_support(node_id: str) -> dict:
    try:
        response = _forward(node_id, "/healthz", timeout=10)
        health = response.json() if response.ok else {}
    except (ValueError, TypeError):
        health = {}
    return host_env_script_support(health if isinstance(health, dict) else {})


def _script_error_response(resp, username: str):
    """Map only known Worker validation messages; never echo a body/env."""
    try:
        payload = resp.json()
    except ValueError:
        payload = None
    error = payload.get("error") if isinstance(payload, dict) else None
    reason = ""
    if error == f"系统用户 {username} 不存在":
        reason = f"：节点上不存在用户 {username}，请检查设置中的节点凭据用户名"
    elif error == "命令不能为空":
        reason = "：该 Worker 不支持脚本提交，请升级节点 Worker"
    elif error == "target 包含不支持的字段: env":
        reason = "：该 Worker 不支持 Host 环境变量，请升级节点 Worker"
    code = resp.status_code if resp.status_code in {400, 403, 409, 503} else 502
    return {
        "error": f"Worker 拒绝脚本任务（HTTP {resp.status_code}）{reason}",
    }, code


def _create_script_task():
    node_id = (request.form.get("node_id") or "").strip()
    if not node_id:
        return {"error": "必须手动选择一个节点（node_id 不能为空）"}, 400

    upload = request.files.get("file")
    if upload is None:
        return {"error": "缺少脚本文件（file 字段）"}, 400
    raw = upload.stream.read(32 * 1024 + 1)
    try:
        script_name, script_text = validate_script_upload(
            upload.filename, raw)
    except ScriptValidationError as exc:
        return {"error": str(exc)}, exc.status

    raw_params = request.form.get("params") or "{}"
    try:
        params = json.loads(raw_params)
    except (TypeError, ValueError):
        return {"error": "params 必须是 JSON 对象"}, 400
    if not isinstance(params, dict):
        return {"error": "params 必须是 JSON 对象"}, 400

    user = get_current_user()
    if not user:
        return {"error": "登录状态异常，请重新登录"}, 401

    pool = Nodes_Pool.get_nodes_pool()
    node = pool.get_node_by_id(node_id)
    if not node:
        return {"error": "所选节点不存在"}, 404

    cred = _credentials().get(user["id"], node.name)
    username = str((cred or {}).get("username") or "").strip()
    if not username:
        return {
            "error": (
                "该节点尚未保存你的节点凭据，请先在设置中配置节点 Linux 用户"
            ),
        }, 400
    if username == "root":
        return {"error": "不允许以 root 节点用户执行上传脚本"}, 403

    support = _worker_support(node_id)
    if not support["supported"]:
        return {
            "error": (
                f"所选节点 Worker 版本为 {support['worker_version']}，上传脚本需要 "
                f"{support['required_version']} 或更新版本且任务数据库版本至少为 "
                f"{support['required_schema_version']}。请升级该节点 Worker，"
                "或改用普通命令提交；未提交脚本任务。"
            ),
            "code": "worker_upgrade_required",
            "worker_version": support["worker_version"],
            "worker_schema_version": support["worker_schema_version"],
            "required_version": support["required_version"],
            "required_schema_version": support["required_schema_version"],
        }, 409

    req = {
        "user_id": username,
        **_resource_fields(params),
        **_optional_timeout(
            params if "timeout" in params else request.form.to_dict()),
        **public_script_payload(script_text),
    }
    try:
        resp = _forward(node_id, "/tasks", method="POST", body=req, timeout=30)
    except ValueError:
        logger.warning("脚本任务转发结果不确定 node=%s", node_id)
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
            "Worker 拒绝脚本任务 node=%s status=%s", node_id, resp.status_code)
        return _script_error_response(resp, username)
    task_id = task_id.strip()

    try:
        _submissions().record(
            task_id, node_id, user["username"],
            command=public_script_label(script_name),
            submission_kind="script",
            script_name=script_name,
            owner_user_id=user["id"],
        )
    except Exception as exc:
        logger.warning("登记脚本任务失败 %s: %s", task_id, exc)

    return script_submission_response(payload, script_name), resp.status_code


# ═══════════════════════════════════════════════════════════════
# Query
# ═══════════════════════════════════════════════════════════════

@tasks_bp.route("", methods=["GET"])
@login_required
def list_tasks():
    node_id = (request.args.get("node_id") or "").strip()
    if not node_id:
        return {"error": "node_id 参数必填"}, 400

    mine = request.args.get("mine") == "1"
    try:
        resp, payload = _queue_payload(
            node_id, user=get_current_user(), mine=mine)
    except ValueError as exc:
        return {"error": f"{exc}。请检查是否选择了正确的节点"}, 404
    return payload, resp.status_code


@tasks_bp.route("/mine", methods=["GET"])
@login_required
def list_my_tasks():
    user = get_current_user()
    node_id = (request.args.get("node_id") or "").strip()

    if node_id:
        try:
            resp, payload = _queue_payload(node_id, user=user, mine=True)
        except ValueError as exc:
            return {"error": f"{exc}。请检查是否选择了正确的节点"}, 404
        return payload, resp.status_code

    pool = Nodes_Pool.get_nodes_pool()
    nodes = pool.get_all_nodes()
    online = [node for node in nodes if node.get("status") == "online"]
    offline_nodes = [
        {"node_id": node["node_id"], "node_name": node["name"]}
        for node in nodes if node.get("status") != "online"
    ]

    def _fetch(node: dict) -> dict | None:
        try:
            resp, payload = _queue_payload(
                node["node_id"], user=user, mine=True)
            if not resp.ok:
                payload = {}
            queue = payload.get("queue", []) if isinstance(payload, dict) else []
            return {
                "node_id": node["node_id"],
                "node_name": node["name"],
                "node_status": "online",
                "tasks": queue,
            }
        except ValueError:
            return None

    groups: list[dict] = []
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(online)))) as ex:
        for result in ex.map(_fetch, online):
            if result is not None:
                groups.append(result)
    groups.sort(key=lambda group: group["node_name"])
    total = sum(len(group["tasks"]) for group in groups)
    return {
        "groups": groups,
        "offline_nodes": offline_nodes,
        "total": total,
    }, 200


@tasks_bp.route("/<task_id>", methods=["GET"])
@login_required
def get_task(task_id: str):
    node_id = (request.args.get("node_id") or "").strip()
    if not node_id:
        return {"error": "node_id 参数必填"}, 400
    try:
        resp = _forward(node_id, f"/tasks/{task_id}")
        payload = resp.json()
    except ValueError as exc:
        return {"error": f"{exc}。请检查是否选择了正确的节点"}, 404
    metadata = _script_metadata(node_id, [task_id]).get(task_id)
    return sanitize_task(payload, metadata), resp.status_code


@tasks_bp.route("/<task_id>/log", methods=["GET"])
@login_required
def get_task_log(task_id: str):
    node_id = (request.args.get("node_id") or "").strip()
    if not node_id:
        return {"error": "node_id 参数必填"}, 400

    user = get_current_user()
    metadata = _script_metadata(node_id, [task_id]).get(task_id)
    owner_id = _metadata_owner(metadata)
    if owner_id:
        # A known local WebUI owner is authoritative for logs, even if the
        # historical metadata says ``command`` or both users share the same
        # node OS username.
        if not _is_admin(user) and user.get("id") != owner_id:
            if not _LOGS_SHARED:
                return {"error": "只能查看自己任务的日志"}, 403
            if (metadata or {}).get("submission_kind") == "script":
                return {"error": "只能查看自己脚本任务的日志"}, 403
            detail = _task_detail(node_id, task_id)
            if detail is None or _task_is_script(detail):
                # Missing/unknown type or a Worker script: shared logs must not
                # forward content to another WebUI user.
                return {"error": "只能查看自己任务的日志"}, 403
    elif not _LOGS_SHARED:
        # No local ownership metadata: retain the historical OS-label flow.
        owner = _task_owner(node_id, task_id)
        if owner is not None and not _is_admin(user) \
                and owner not in _labels_for(user, _node_name(node_id)):
            return {"error": "只能查看自己任务的日志"}, 403

    params = {}
    for key in ("offset", "limit", "tail", "raw"):
        value = request.args.get(key)
        if value is not None:
            params[key] = value

    try:
        resp = _forward(
            node_id, f"/tasks/{task_id}/log", params=params or None)
        if request.args.get("raw"):
            return resp.text, resp.status_code, {
                "Content-Type": resp.headers.get("Content-Type", "text/plain"),
            }
        content_type = resp.headers.get("Content-Type", "")
        if "json" in content_type:
            return resp.json(), resp.status_code
        return resp.text, resp.status_code, {
            "Content-Type": content_type or "text/plain",
        }
    except ValueError as exc:
        return {"error": f"{exc}。请检查是否选择了正确的节点"}, 404


# ═══════════════════════════════════════════════════════════════
# Delete
# ═══════════════════════════════════════════════════════════════

@tasks_bp.route("", methods=["DELETE"])
@login_required
def delete_tasks():
    data = request.get_json(silent=True) or {}
    node_id = (data.get("node_id") or "").strip()
    if not node_id:
        return {"error": "node_id 不能为空"}, 400
    task_ids = data.get("task_ids") or []
    if not task_ids:
        return {"error": "task_ids 不能为空"}, 400

    sandbox_ids = {
        task_id for task_id in task_ids
        if task_id.startswith("sbx_") and task_id.endswith(".slice")
    }
    task_ids_only = [tid for tid in task_ids if tid not in sandbox_ids]
    user = get_current_user()

    denied: list[str] = []
    if not _is_admin(user):
        metadata = _script_metadata(node_id, task_ids_only)
        labels = _labels_for(user, _node_name(node_id))
        local_owners = {
            task_id: _metadata_owner(metadata.get(task_id))
            for task_id in task_ids_only
        }
        worker_owners = _task_owners(node_id, task_ids_only)
        sandbox_owners = _sandbox_owners(node_id) if sandbox_ids else {}
        allowed = []
        for task_id in task_ids_only:
            info = worker_owners.get(task_id) or {}
            owner_id = local_owners.get(task_id)
            if owner_id:
                # Known local WebUI owner: never fall back to metadata.kind or
                # the shared OS username for delete authorization.
                if owner_id == user.get("id"):
                    allowed.append(task_id)
                else:
                    denied.append(task_id)
            elif info.get("user_id") in labels:
                allowed.append(task_id)
            else:
                denied.append(task_id)
        allowed += [
            task_id for task_id in sandbox_ids
            if sandbox_owners.get(task_id) in labels
        ]
        denied += [
            task_id for task_id in sandbox_ids
            if sandbox_owners.get(task_id) not in labels
        ]
        if not allowed:
            return {
                "error": "只能删除自己的任务/沙盒（被拒: %s）"
                         % ", ".join(denied),
            }, 403
    else:
        allowed = list(task_ids)

    deleted = 0
    if task_ids_only:
        try:
            resp = _forward(
                node_id, "/tasks", method="DELETE",
                body={"task_ids": [
                    task_id for task_id in allowed
                    if task_id not in sandbox_ids
                ]},
            )
            payload = resp.json() if resp.ok else {}
        except ValueError as exc:
            return {"error": f"{exc}。请检查是否选择了正确的节点"}, 404
        if resp.ok and isinstance(payload, dict):
            deleted += payload.get("deleted", 0)

    for name in [task_id for task_id in allowed if task_id in sandbox_ids]:
        try:
            resp = _forward(
                node_id, "/sandbox/release", method="POST",
                body={"sandbox_name": name},
            )
        except ValueError:
            resp = None
        if resp is not None and resp.ok:
            deleted += 1
        else:
            denied.append(name)

    message = f"已删除 {deleted} 项"
    if denied:
        message += f"，{len(denied)} 项失败/被拒"
    payload = {"deleted": deleted, "message": message}
    if denied:
        payload["denied"] = denied
    return payload, 200


def _task_owners(node_id: str, task_ids: list[str]) -> dict[str, dict]:
    owners: dict[str, dict] = {}
    try:
        resp = _forward(node_id, "/tasks", timeout=10)
        payload = resp.json() if resp.ok else {}
        queue = payload.get("queue", []) if isinstance(payload, dict) else []
        wanted = set(task_ids)
        for task in queue:
            task_id = task.get("task_id")
            if task_id in wanted:
                owners[task_id] = {
                    "user_id": task.get("user_id"),
                    "is_script": _task_is_script(task),
                }
    except ValueError:
        pass

    for task_id in task_ids:
        if task_id not in owners:
            detail = _task_detail(node_id, task_id)
            owners[task_id] = {
                "user_id": detail.get("user_id") if detail else None,
                "is_script": _task_is_script(detail),
            }
    return owners
