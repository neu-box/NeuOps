from __future__ import annotations

import json
import logging

import pytest

from neuops import API_VERSION
from neuops.infra.migrations import migrate_database
from neuops.infra.database import (
    Database as MasterDatabase,
    MIGRATIONS_PACKAGE as MASTER_MIGRATIONS,
    REQUIRED_COLUMNS as MASTER_COLUMNS,
    REQUIRED_INDEXES as MASTER_INDEXES,
)


def test_master_app_health_and_frontend_boundary(tmp_path, monkeypatch):
    database = tmp_path / "master.db"
    nodes = tmp_path / "nodes.json"
    nodes.write_text(json.dumps({"nodes_pool": []}), encoding="utf-8")
    dist = tmp_path / "web-dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>NeuOps SPA</html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    migrate_database(
        database,
        MASTER_MIGRATIONS,
        MASTER_COLUMNS,
        MASTER_INDEXES,
    )
    monkeypatch.setenv("NEU_BOX_DB_PATH", str(database))
    monkeypatch.setenv("NEU_BOX_NODES_CONFIG", str(nodes))
    monkeypatch.setenv("NEU_BOX_UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("NEU_BOX_EXPERIMENT_LOG_DIR", str(tmp_path / "exp-logs"))
    monkeypatch.setenv("NEUOPS_WEB_DIST", str(dist))
    MasterDatabase._instance = None

    from neuops.app import create_app

    app = create_app()
    client = app.test_client()
    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json["role"] == "master"
    assert health.json["api_version"] == API_VERSION
    assert health.json["schema_version"] == 13
    assert client.get("/").status_code == 200
    assert b"NeuOps SPA" in client.get("/").data
    # SPA page paths no longer collide with API routes.
    assert b"NeuOps SPA" in client.get("/tasks").data
    assert b"NeuOps SPA" in client.get("/reimbursements").data
    assert b"NeuOps SPA" in client.get("/admin/users").data
    assert client.get("/api/experiments/").status_code == 404
    assert client.get("/static/uploads/2026/01/legacy.png").status_code == 404
    assert client.get("/assets/app.js").data == b"console.log(1)"
    # API routes are explicit and ignore Accept: text/html.
    api_tasks = client.get("/api/tasks?node_id=x", headers={"Accept": "text/html"})
    assert api_tasks.status_code == 401
    assert api_tasks.is_json
    assert client.get("/api/not-found").status_code == 404
    assert client.get("/api/not-found").is_json
    rules = {(rule.rule, frozenset(rule.methods)) for rule in app.url_map.iter_rules()}
    assert any(path == '/api/tasks' and 'POST' in methods for path, methods in rules)
    assert any(path == '/api/tasks' and 'GET' in methods for path, methods in rules)
    assert any(path == '/api/tasks' and 'DELETE' in methods for path, methods in rules)
    assert any(path == '/api/tasks/mine' and 'GET' in methods for path, methods in rules)
    assert any(path == '/api/reimbursements' and 'GET' in methods for path, methods in rules)
    assert any(path == '/api/reimbursements' and 'POST' in methods for path, methods in rules)
    assert any(path == '/api/reimbursements/<record_id>' and 'DELETE' in methods
               for path, methods in rules)
    assert not any(path.startswith('/api/experiments')
                   for path, _methods in rules)
    assert not any(path.startswith('/static/uploads')
                   for path, _methods in rules)
    assert any(path == '/api/admin/users' and 'GET' in methods for path, methods in rules)
    assert any(path == '/api/admin/users' and 'POST' in methods for path, methods in rules)
    assert any(path == '/api/integrations/sub2api/account'
               and 'GET' in methods for path, methods in rules)
    assert any(path == '/api/integrations/sub2api/admin/connect'
               and 'POST' in methods for path, methods in rules)
    assert not any(path.startswith('/api/integrations/sub2api/status')
                   for path, _methods in rules)
    # Harmless legacy aliases stay for old clients; page-conflicting aliases go.
    assert any(path == '/auth/login' and 'POST' in methods for path, methods in rules)
    assert any(path == '/nodes/config' and 'GET' in methods for path, methods in rules)
    assert client.get("/auth/register").status_code == 200
    assert client.get("/api/auth/register").status_code == 200
    assert not any(path == '/tasks' for path, _methods in rules)
    assert not any(path.startswith('/ops') for path, _methods in rules)
    assert not any(path.startswith('/command/') for path, _methods in rules)


def test_admin_init_preserves_existing_password_and_explicit_reset_updates_it(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "master.db"
    migrate_database(
        database_path,
        MASTER_MIGRATIONS,
        MASTER_COLUMNS,
        MASTER_INDEXES,
    )
    database = MasterDatabase(str(database_path))
    user_id = database.create_user("admin", "old-password", role="admin")
    monkeypatch.setattr(MasterDatabase, "_instance", database)
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASS", "new-password")

    from neuops.cli import _init_admin, _reset_admin_password

    _init_admin()
    assert database.verify_user("admin", "old-password")["id"] == user_id
    assert database.verify_user("admin", "new-password") is None
    assert len(database.list_users()) == 1

    assert _reset_admin_password("admin", "new-password") == "updated"
    assert database.verify_user("admin", "old-password") is None
    assert database.verify_user("admin", "new-password")["id"] == user_id


def test_node_apply_status_tracks_worker_api_version():
    from neuops.features.nodes.pool import Nodes

    node = Nodes("n1", "node1", "127.0.0.1", 59075)
    assert node.worker_api_version is None

    # 旧 worker（无字段）: 保持 None，不告警
    node.apply_status({"status": "online"})
    assert node.worker_api_version is None

    # 匹配: 记录，不告警
    node.apply_status({"status": "online", "api_version": API_VERSION})
    assert node.worker_api_version == API_VERSION

    # 低版本: 记录并告警
    node.apply_status({"status": "online", "api_version": 0})
    assert node.worker_api_version == 0
    assert node.worker_api_version != API_VERSION


def test_node_apply_status_warns_on_api_mismatch(caplog):
    from neuops.features.nodes.pool import Nodes

    node = Nodes("n1", "node1", "127.0.0.1", 59075)
    with caplog.at_level(logging.WARNING):
        node.apply_status({"status": "online", "api_version": 0})
    assert any("API 版本不匹配" in record.message for record in caplog.records)
