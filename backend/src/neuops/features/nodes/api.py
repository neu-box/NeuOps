"""Node pool HTTP API: ``nodes.json`` management and live status."""

from __future__ import annotations

import flask

from neuops.features.auth.api import login_required
from neuops.features.auth.permissions import require_admin
from neuops.features.nodes import config_store
from neuops.features.nodes.pool import Nodes_Pool

nodes_bp = flask.Blueprint("nodes", __name__)


@nodes_bp.route("/config", methods=["GET"])
@login_required
def get_config_nodes():
    """Return the ``nodes_pool`` array from ``nodes.json``."""
    config = config_store.read()
    return {"nodes": config.get("nodes_pool", [])}, 200


@nodes_bp.route("/config/add", methods=["POST"])
@require_admin
def add_config_node():
    data = flask.request.get_json() or {}
    name = (data.get("name", "") or "").strip()
    host = (data.get("host", "") or "").strip()
    port = data.get("port")

    errors = []
    if not name:
        errors.append("节点名称不能为空")
    if not host:
        errors.append("host 不能为空")
    if not isinstance(port, int) or port < 1 or port > 65535:
        errors.append("端口必须在 1-65535 之间")
    if errors:
        return {"error": "; ".join(errors)}, 400

    try:
        config_store.add_node(name, host, port)
    except FileExistsError as exc:
        return {"error": str(exc)}, 409

    Nodes_Pool.get_nodes_pool().sync_from_config()
    return {"message": f"节点 '{name}' 已添加"}, 201


@nodes_bp.route("/config/remove", methods=["POST"])
@require_admin
def remove_config_node():
    data = flask.request.get_json() or {}
    name = (data.get("name", "") or "").strip()
    if not name:
        return {"error": "节点名称不能为空"}, 400

    try:
        config_store.remove_node(name)
    except KeyError as exc:
        return {"error": str(exc).strip("'\"")}, 404

    Nodes_Pool.get_nodes_pool().sync_from_config()
    return {"message": f"节点 '{name}' 已删除"}, 200


@nodes_bp.route("/get_all_nodes", methods=["POST"])
@login_required
def get_all_nodes():
    """Return cached node status, or a live concurrent query with refresh."""
    data = flask.request.get_json(silent=True) or {}
    want_refresh = (
        bool(data.get("refresh"))
        or flask.request.args.get("refresh") == "1"
    )
    pool = Nodes_Pool.get_nodes_pool()
    if want_refresh:
        pool.query_all_nodes_status()
    return {"nodes": pool.get_all_nodes()}, 200


@nodes_bp.route("/<node_id>/status", methods=["GET"])
@login_required
def query_node_status(node_id: str):
    try:
        result = Nodes_Pool.get_nodes_pool().query_node_status(node_id)
        return result, 200
    except ValueError as exc:
        return {"error": str(exc)}, 404


@nodes_bp.route("/<node_id>/sandboxes", methods=["GET"])
@login_required
def list_node_sandboxes(node_id: str):
    try:
        resp = Nodes_Pool.get_nodes_pool().forward_get_to_node(
            node_id, "/sandbox/list")
        return resp.json(), resp.status_code
    except ValueError as exc:
        return {"error": str(exc)}, 404


@nodes_bp.route("/<node_id>/runtime", methods=["GET", "PATCH"])
@nodes_bp.post("/<node_id>/runtime/reset")
@require_admin
def runtime_config(node_id: str):
    pool = Nodes_Pool.get_nodes_pool()
    node = pool.get_node_by_id(node_id)
    if node is None:
        return {"error": "节点不存在"}, 404
    method = flask.request.method
    body = None if method == "GET" else flask.request.get_json()
    if method != "GET" and not isinstance(body, dict):
        return {"error": "需要 JSON 对象"}, 400
    return pool.runtime_request(node, method, body)
