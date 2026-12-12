"""Uploaded-script task boundary and task metadata tests.

The fake Worker deliberately reflects secret markers in every field it can
(script/command_argv/env/result.stdout/message).  Every NeuOps response path
must remove them, while ordinary command fields keep their historical shape.
"""

from __future__ import annotations

import io
import json

import pytest

from neuops.features.auth.repository import CredentialsRepository
from neuops.features.nodes.pool import Nodes, Nodes_Pool, stable_node_id
from neuops.features.tasks.repository import TaskSubmissionRepository
from neuops.features.tasks.service import sanitize_task
from neuops.features.tasks.scripts import (
    SCRIPT_LAUNCHER,
    SCRIPT_SUBMITTED_MESSAGE,
)
from neuops.infra.database import (
    Database,
    MIGRATIONS_PACKAGE,
    REQUIRED_COLUMNS,
    REQUIRED_INDEXES,
)
from neuops.infra.migrations import migrate_database

NODE_NAME = "gpu-01"
NODE_ID = stable_node_id(NODE_NAME)
PASSWORD = "pass1234"
SECRET = "MARKER-SCRIPT-SECRET-9f13"


class _Response:
    def __init__(self, status_code, payload, text=""):
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self._payload = payload
        self.text = text
        self.headers = {"Content-Type": "text/plain"}

    def json(self):
        return self._payload


class FakeWorker:
    def __init__(self):
        self.submitted: list[dict] = []
        self.deleted: list[list[str]] = []
        self.health = {"version": "0.5.0", "schema_version": 8}
        self.queue = [
            {
                "task_id": "t-cmd",
                "user_id": "shared",
                "command": "echo visible-command",
                "status": "completed",
                "position": 0,
                "cpu": 1,
                "target": {
                    "type": "docker_existing",
                    "container": "training-01",
                    "image": "pytorch/pytorch:latest",
                    "env": {"TOKEN": SECRET},
                },
                "result": {"returncode": 0, "stdout": SECRET},
            },
            {
                "task_id": "t-script",
                "user_id": "shared",
                "mode": "script",
                "script": f"echo {SECRET}",
                "command_argv": ["bash", "-c", f"echo {SECRET}"],
                "command": f"echo {SECRET}",
                "status": "completed",
                "position": 1,
                "target": {
                    "type": "host",
                    "env": {"NEUOPS_TASK_SCRIPT": f"echo {SECRET}"},
                },
                "result": {
                    "returncode": 0,
                    "stdout": SECRET,
                    "stderr": SECRET,
                    "log": SECRET,
                    "script": SECRET,
                    "command": SECRET,
                },
            },
            {
                "task_id": "t-cli",
                "user_id": "shared",
                "mode": "script",
                "script": f"echo cli {SECRET}",
                "command_argv": ["bash", "-c", f"echo cli {SECRET}"],
                "status": "queued",
                "position": 2,
                "target": {"type": "host", "env": {"X": SECRET}},
            },
            {
                "task_id": "t-hist",
                "user_id": "shared",
                "mode": "script",
                "script": f"echo historical {SECRET}",
                "command": f"echo historical {SECRET}",
                "status": "completed",
                "position": 3,
                "result": {"returncode": 0, "stdout": SECRET},
            },
        ]

    def request(self, method: str, url: str, **kwargs):
        path = url.split("://", 1)[1].split("/", 1)[1]
        if method == "GET" and path == "healthz":
            return _Response(200, self.health)
        if method == "GET" and path == "tasks":
            return _Response(200, {"queue": self.queue})
        if method == "GET" and path == "sandbox/list":
            return _Response(200, {"sandboxes": []})
        if method == "POST" and path == "tasks":
            body = kwargs.get("json") or {}
            self.submitted.append(body)
            if body.get("command") == "trigger-error":
                return _Response(400, {"error": "Worker validation failed"})
            self.queue.append({
                "task_id": "t-new",
                "user_id": body.get("user_id"),
                "mode": "script" if "script" in body else "command",
                "script": body.get("script", ""),
                "command": body.get("command", ""),
                "status": "queued",
                "position": 9,
                "target": body.get("target"),
                "result": {
                    "stdout": SECRET,
                    "stderr": SECRET,
                    "log": SECRET,
                },
            })
            return _Response(202, {
                "task_id": "t-new",
                "position": 9,
                "queue_position": 9,
                "priority": body.get("priority", 0),
                "timeout": body.get("timeout"),
                "message": f"queued with {SECRET}",
                "script": body.get("script"),
                "target": body.get("target"),
            })
        if method == "DELETE" and path == "tasks":
            body = kwargs.get("json") or {}
            ids = body.get("task_ids", [])
            self.deleted.append(ids)
            before = len(self.queue)
            self.queue = [t for t in self.queue if t["task_id"] not in ids]
            return _Response(200, {"deleted": before - len(self.queue)})
        if path.startswith("tasks/") and path.endswith("/log"):
            task_id = path[len("tasks/"):-len("/log")]
            return _Response(200, None, f"log for {task_id} {SECRET}")
        if path.startswith("tasks/"):
            task_id = path[len("tasks/"):]
            for task in self.queue:
                if task["task_id"] == task_id:
                    return _Response(200, task)
            return _Response(404, {"error": "任务不存在"})
        return _Response(404, {"error": f"未知路径 {path}"})


@pytest.fixture()
def env(tmp_path, monkeypatch):
    database = tmp_path / "master.db"
    nodes = tmp_path / "nodes.json"
    nodes.write_text(json.dumps({
        "nodes_pool": [{"name": NODE_NAME, "host": "127.0.0.1", "port": 50000}],
    }), encoding="utf-8")
    migrate_database(database, MIGRATIONS_PACKAGE,
                     REQUIRED_COLUMNS, REQUIRED_INDEXES)
    monkeypatch.setenv("NEU_BOX_DB_PATH", str(database))
    monkeypatch.setenv("NEU_BOX_NODES_CONFIG", str(nodes))
    monkeypatch.setenv("NEUOPS_WEB_DIST", str(tmp_path / "dist"))
    monkeypatch.setenv("SECRET_KEY", "task-script-test-secret")
    monkeypatch.setenv("NEU_BOX_LOGS_SHARED", "0")

    db = Database(str(database))
    Database._instance = db
    alice = db.create_user("alice", PASSWORD)
    bob = db.create_user("bob", PASSWORD)
    db.create_user("admin", PASSWORD, role="admin")
    credentials = CredentialsRepository(db)
    credentials.save(alice, NODE_NAME, "shared", "pw")

    submissions = TaskSubmissionRepository(db)
    submissions.record(
        "t-script", NODE_ID, "alice", command="deploy.sh",
        submission_kind="script", script_name="deploy.sh",
        owner_user_id=alice,
    )
    submissions.record(
        "t-hist", NODE_ID, "alice", command="legacy command",
        submission_kind="command", owner_user_id=alice,
    )

    worker = FakeWorker()
    pool = Nodes_Pool()
    node = Nodes(NODE_ID, NODE_NAME, "127.0.0.1", 50000)
    node.status = "online"
    pool.nodes = {NODE_ID: node}
    pool._request = worker.request
    Nodes_Pool._instance = pool

    from neuops.app import create_app
    app = create_app()
    yield {
        "client": app.test_client(), "worker": worker, "db": db,
        "alice": db.get_user(alice), "bob": db.get_user(bob),
        "credentials": credentials,
    }
    Nodes_Pool._instance = None


def _login(client, username):
    response = client.post("/api/auth/login", json={
        "username": username, "password": PASSWORD})
    assert response.status_code == 200, response.get_json()


def _upload(client, script: bytes = None, *, filename="deploy.sh",
            node_id=NODE_ID, params=None):
    body = {
        "node_id": node_id or "",
        "params": json.dumps(params or {"cpu": 1, "timeout": 30}),
        "file": (
            io.BytesIO(script if script is not None else
                       f"#!/bin/bash\necho {SECRET}\n".encode("utf-8")),
            filename,
        ),
    }
    return client.post("/api/tasks", data=body,
                       content_type="multipart/form-data")


def _submission_api_text(response) -> str:
    return response.get_data(as_text=True)


def test_upload_public_payload_has_launcher_not_body_and_response_is_fixed(env):
    client, worker, db = env["client"], env["worker"], env["db"]
    _login(client, "alice")

    response = _upload(client)
    assert response.status_code == 202, response.get_json()
    body = response.get_json()
    assert body["message"] == SCRIPT_SUBMITTED_MESSAGE
    assert body["script_name"] == "deploy.sh"
    assert body["submission_kind"] == "script"
    assert SECRET not in json.dumps(body, ensure_ascii=False)

    req = worker.submitted[-1]
    assert req["script"] == SCRIPT_LAUNCHER
    assert SECRET not in req["script"]
    assert req["target"]["type"] == "host"
    assert req["target"]["env"]["NEUOPS_TASK_SCRIPT"].count(SECRET) == 1
    public = {key: value for key, value in req.items() if key != "target"}
    assert SECRET not in json.dumps(public, ensure_ascii=False)

    row = db.list_submissions("alice")[0]
    serialized = json.dumps(row, ensure_ascii=False, default=str)
    assert SECRET not in serialized
    assert row["submission_kind"] == "script"
    assert row["script_name"] == "deploy.sh"
    assert row["command"] == "deploy.sh"
    assert row["owner_user_id"] == env["alice"]["id"]


def test_all_task_read_paths_hide_script_body_and_keep_command_fields(env):
    client = env["client"]
    _login(client, "alice")

    main = client.get(f"/api/tasks?node_id={NODE_ID}")
    assert main.status_code == 200
    main_text = main.get_data(as_text=True)
    assert SECRET not in main_text
    by_id = {t["task_id"]: t for t in main.get_json()["queue"]}
    assert by_id["t-script"]["command"] == "deploy.sh"
    assert by_id["t-cli"]["command"] == "脚本任务"
    assert by_id["t-cli"]["script_name"] == "脚本任务"
    assert by_id["t-hist"]["command"] == "脚本任务"
    assert "command_argv" not in by_id["t-script"]
    assert "script" not in by_id["t-script"]
    assert by_id["t-script"]["target"] == {"type": "host"}
    # Ordinary command remains visible; safe target fields survive, env does not.
    assert by_id["t-cmd"]["command"] == "echo visible-command"
    assert by_id["t-cmd"]["target"]["container"] == "training-01"
    assert "env" not in by_id["t-cmd"]["target"]
    assert by_id["t-cmd"]["submission_kind"] == "command"
    # Public task metadata never carries stdout/stderr/log; the log endpoint is
    # permission-checked separately.
    assert "stdout" not in by_id["t-cmd"].get("result", {})

    single = client.get(f"/api/tasks/mine?node_id={NODE_ID}")
    assert SECRET not in single.get_data(as_text=True)
    assert {t["task_id"] for t in single.get_json()["queue"]} == {
        "t-cmd", "t-script", "t-hist", "t-cli"}

    aggregate = client.get("/api/tasks/mine")
    assert SECRET not in aggregate.get_data(as_text=True)
    tasks = aggregate.get_json()["groups"][0]["tasks"]
    assert {t["task_id"] for t in tasks} == {
        "t-cmd", "t-script", "t-hist", "t-cli"}

    for task_id, expected in (
        ("t-script", "deploy.sh"),
        ("t-cli", "脚本任务"),
        ("t-hist", "脚本任务"),
    ):
        detail = client.get(f"/api/tasks/{task_id}?node_id={NODE_ID}")
        assert detail.status_code == 200
        assert SECRET not in detail.get_data(as_text=True)
        item = detail.get_json()
        assert item["command"] == expected
        assert "script" not in item
        if "result" in item:
            assert set(item["result"]) <= {
                "returncode", "timed_out", "duration_seconds",
                "elapsed_seconds", "exit_code", "signal",
                "started_at", "finished_at",
            }

    command_detail = client.get(f"/api/tasks/t-cmd?node_id={NODE_ID}")
    command_item = command_detail.get_json()
    assert command_item["command"] == "echo visible-command"
    assert command_item["target"]["container"] == "training-01"
    assert "stdout" not in command_item.get("result", {})


def test_script_ownership_not_shared_by_same_os_username(env, monkeypatch):
    client, worker, credentials = (
        env["client"], env["worker"], env["credentials"])
    # Bob deliberately uses the same node OS username as Alice.
    credentials.save(env["bob"]["id"], NODE_NAME, "shared", "pw")

    _login(client, "bob")
    mine = client.get(f"/api/tasks/mine?node_id={NODE_ID}").get_json()
    assert "t-script" not in {t["task_id"] for t in mine["queue"]}
    assert "t-hist" not in {t["task_id"] for t in mine["queue"]}
    # Ordinary command visibility still follows the historical label rules.
    assert "t-cmd" in {t["task_id"] for t in mine["queue"]}

    aggregate = client.get("/api/tasks/mine").get_json()
    aggregated = {t["task_id"] for g in aggregate["groups"] for t in g["tasks"]}
    assert "t-script" not in aggregated

    # Shared log mode must not widen locally-owned script logs.
    import neuops.features.tasks.api as tasks_api
    monkeypatch.setattr(tasks_api, "_LOGS_SHARED", True)
    assert client.get(
        f"/api/tasks/t-script/log?node_id={NODE_ID}&raw=1").status_code == 403

    deleted = client.delete("/api/tasks", json={
        "node_id": NODE_ID, "task_ids": ["t-script"]})
    assert deleted.status_code == 403
    assert worker.deleted == []

    _login(client, "alice")
    assert client.get(
        f"/api/tasks/t-script/log?node_id={NODE_ID}&raw=1").status_code == 200
    removed = client.delete("/api/tasks", json={
        "node_id": NODE_ID, "task_ids": ["t-script"]})
    assert removed.status_code == 200
    assert worker.deleted == [["t-script"]]


def test_upload_rejections_never_submit(env, monkeypatch):
    client, worker, credentials = (
        env["client"], env["worker"], env["credentials"])
    _login(client, "alice")
    before = len(worker.submitted)

    assert _upload(client, node_id="missing-node").status_code == 404
    assert _upload(client, script=b"echo \x00bad").status_code == 400
    assert _upload(client, script=b"\xff\xfeinvalid").status_code == 400
    assert _upload(client, script=b"").status_code == 400
    assert _upload(client, script=b"a" * (32 * 1024 + 1)).status_code == 413
    assert _upload(client, filename="setup.exe").status_code == 400
    assert len(worker.submitted) == before

    original = credentials.get(env["alice"]["id"], NODE_NAME)
    credentials.save(env["alice"]["id"], NODE_NAME, "root", "pw")
    assert _upload(client).status_code == 403
    credentials.save(env["alice"]["id"], NODE_NAME, original["username"], None)
    assert len(worker.submitted) == before

    worker.health = {"version": "0.4.1", "schema_version": 7}
    old = _upload(client)
    assert old.status_code == 409
    assert old.get_json()["code"] == "worker_upgrade_required"
    assert len(worker.submitted) == before


def test_command_mode_preserves_worker_response_fields_and_error(env):
    client, worker = env["client"], env["worker"]
    _login(client, "alice")

    ok = client.post("/api/tasks", json={
        "node_id": NODE_ID, "command": "echo hello", "priority": 1,
        "timeout": 30, "cpu": 1,
    })
    assert ok.status_code == 202
    body = ok.get_json()
    assert body["task_id"] == "t-new"
    assert body["queue_position"] == 9
    assert body["priority"] == 1
    assert body["timeout"] == 30
    # Worker message is intentionally preserved for ordinary commands.
    assert body["message"] == f"queued with {SECRET}"

    failed = client.post("/api/tasks", json={
        "node_id": NODE_ID, "command": "trigger-error",
    })
    assert failed.status_code == 400
    assert failed.get_json()["error"] == "Worker validation failed"
    assert len(worker.submitted) == 2


def test_repository_lookups_are_node_scoped_and_list_local_history(env):
    db = env["db"]
    repo = TaskSubmissionRepository(db)
    assert repo.get_by_task(NODE_ID, "t-script")["script_name"] == "deploy.sh"
    assert repo.get_by_task("other-node", "t-script") is None
    rows = repo.list_for_user("alice")
    assert {row["task_id"] for row in rows} >= {"t-script", "t-hist"}
    assert all(SECRET not in json.dumps(row, default=str) for row in rows)


def test_script_metadata_survives_pool_rebuild_and_keeps_owner_guard(env):
    client, worker, db = env["client"], env["worker"], env["db"]
    _login(client, "alice")
    uploaded = _upload(client)
    assert uploaded.status_code == 202
    task_id = uploaded.get_json()["task_id"]

    old_pool = Nodes_Pool._instance
    old_node = old_pool.get_node_by_id(NODE_ID)
    old_node_id = old_node.node_id
    assert old_node_id

    # Rebuild the pool exactly as a process restart would from nodes.json.
    rebuilt = Nodes_Pool()
    rebuilt.sync_from_config()
    rebuilt._request = worker.request
    Nodes_Pool._instance = rebuilt
    try:
        new_node = next(
            node for node in rebuilt.nodes.values() if node.name == NODE_NAME)
        assert new_node.node_id == old_node_id

        metadata = TaskSubmissionRepository(db).script_metadata_for_node(
            new_node.node_id, [task_id])
        assert metadata[task_id]["owner_user_id"] == env["alice"]["id"]
        assert metadata[task_id]["script_name"] == "deploy.sh"

        # Bob shares the same node OS username but must not inherit ownership.
        _login(client, "bob")
        assert client.get(
            f"/api/tasks/{task_id}/log?node_id={new_node.node_id}&raw=1"
        ).status_code == 403
        assert client.delete("/api/tasks", json={
            "node_id": new_node.node_id, "task_ids": [task_id],
        }).status_code == 403

        _login(client, "alice")
        assert client.get(
            f"/api/tasks/{task_id}/log?node_id={new_node.node_id}&raw=1"
        ).status_code == 200
    finally:
        Nodes_Pool._instance = old_pool


def test_known_owner_blocks_shared_log_when_worker_detail_missing(
    env, monkeypatch,
):
    """Historical kind=command + owner id: failed detail fetch must not forward.

    The Worker log endpoint stays readable for the owner, but another WebUI
    user sharing the same node OS username must be denied even with shared
    logs enabled and even though the local metadata says ``command``.
    """
    client, worker, credentials = (
        env["client"], env["worker"], env["credentials"])
    credentials.save(env["bob"]["id"], NODE_NAME, "shared", "pw")

    original_request = worker.request

    def detail_missing(method, url, **kwargs):
        path = url.split("://", 1)[1].split("/", 1)[1]
        if method == "GET" and path == "tasks/t-hist":
            return _Response(404, {"error": "任务不存在"})
        return original_request(method, url, **kwargs)

    pool = Nodes_Pool._instance
    monkeypatch.setattr(pool, "_request", detail_missing)
    import neuops.features.tasks.api as tasks_api

    _login(client, "bob")
    assert client.get(
        f"/api/tasks/t-hist/log?node_id={NODE_ID}&raw=1").status_code == 403
    monkeypatch.setattr(tasks_api, "_LOGS_SHARED", True)
    assert client.get(
        f"/api/tasks/t-hist/log?node_id={NODE_ID}&raw=1").status_code == 403
    assert client.delete("/api/tasks", json={
        "node_id": NODE_ID, "task_ids": ["t-hist"],
    }).status_code == 403

    # The real owner can still read the log even though detail fetch fails.
    _login(client, "alice")
    assert client.get(
        f"/api/tasks/t-hist/log?node_id={NODE_ID}&raw=1").status_code == 200


def test_script_task_whitelist_keeps_idle_watchdog_metadata():
    watchdog = {
        'phase': 'warning',
        'observed_idle_seconds': 1504.2,
        'remaining_seconds': 295.8,
        'timeout_seconds': 1800,
        'reason': 'idle_warning',
    }
    cleaned = sanitize_task({
        'task_id': 't-script-running',
        'user_id': 'alice',
        'status': 'running',
        'mode': 'script',
        'script': 'echo SECRET',
        'command': 'SECRET',
        'idle_watchdog': watchdog,
        'target': {'type': 'host', 'env': {'TOKEN': 'SECRET'}},
    })
    assert cleaned['idle_watchdog'] == watchdog
    assert cleaned['command'] == '脚本任务'
    assert 'script' not in cleaned
    assert 'env' not in (cleaned.get('target') or {})

    # Older Workers do not send the field; sanitization must not invent it.
    legacy = sanitize_task({
        'task_id': 't-legacy', 'user_id': 'alice', 'status': 'running',
        'mode': 'script', 'script': 'echo SECRET',
    })
    assert 'idle_watchdog' not in legacy


def test_watchdog_metadata_cannot_reintroduce_nested_task_secrets():
    raw = {
        'task_id': 'private', 'status': 'running', 'mode': 'script',
        'script': 'SECRET',
        'idle_watchdog': {
            'phase': 'warning', 'remaining_seconds': None, 'observed_idle_seconds': 1500,
            'reason': {'env': {'KEY': 'SECRET'}}, 'timeout_seconds': {'script': 'SECRET'},
            'extra': {'command': 'SECRET'}, 'stdout': 'SECRET',
            'expires_at': float('inf'), 'warning_seconds': 10 ** 400,
        },
    }
    cleaned = sanitize_task(raw)
    assert cleaned['idle_watchdog'] == {
        'phase': 'warning', 'remaining_seconds': None, 'observed_idle_seconds': 1500,
    }
    assert 'SECRET' not in str(cleaned)
    raw['mode'] = 'command'
    raw.pop('script')
    assert 'SECRET' not in str(sanitize_task(raw))
