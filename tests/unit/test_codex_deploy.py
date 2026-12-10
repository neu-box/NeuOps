"""Codex config template + node deployment boundary tests.

Deliberately separate from the sub2api service/API fixtures: this suite uses a
minimal fake pool/service and executes the generated deploy script only inside
``tmp_path`` (never the real HOME).
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from neuops.database.migrations import migrate_database
from neuops.master.services.codex_deploy import (
    CODEX_CONFIG_ENV,
    CODEX_DEPLOY_SCRIPT,
    CODEX_PREVIEW_KEY,
    CodexConfigError,
    codex_model_catalog_url,
    normalize_codex_base_url,
    render_codex_config,
    render_codex_preview,
)
from neuops.master.services.db import (
    Database,
    MIGRATIONS_PACKAGE,
    REQUIRED_COLUMNS,
    REQUIRED_INDEXES,
)
from neuops.master.services.nodes_pool import Nodes, Nodes_Pool

PASSWORD = "pass1234"
NODE_ONLINE = "node-online"
NODE_OFFLINE = "node-offline"
SECRET = 'sk-test-secret-"quoted"\\slash'


# ── template and URL derivation ─────────────────────────────

def test_url_derivation_is_consistent_and_normalized():
    assert normalize_codex_base_url("http://219.216.64.157:59070/v1/") == \
        "http://219.216.64.157:59070/v1"
    assert codex_model_catalog_url("https://llm.example.test/v1/") == \
        "https://llm.example.test/v1/models"

    parsed = tomllib.loads(render_codex_config(
        SECRET, "https://llm.example.test/v1/"))
    assert parsed["model_provider"] == "openai"
    assert parsed["model"] == "gpt-6.1-sol"
    assert parsed["review_model"] == "gpt-6.1-sol"
    assert parsed["web_search"] == "live"
    assert parsed["openai_base_url"] == "https://llm.example.test/v1"
    provider = parsed["model_providers"]["openai"]
    assert provider["name"] == "openai"
    assert provider["base_url"] == parsed["openai_base_url"]
    assert provider["model_catalog_url"] == \
        "https://llm.example.test/v1/models"
    assert provider["wire_api"] == "responses"
    assert provider["supports_websockets"] is True
    assert provider["requires_openai_auth"] is False
    assert provider["experimental_bearer_token"] == SECRET
    assert provider["http_headers"] == {
        "x-openai-actor-authorization": "local-image-extension"}
    assert parsed["sandbox_workspace_write"]["network_access"] is True
    assert parsed["features"] == {
        "api_key_model_discovery": True,
        "image_generation": True,
        "goals": True,
    }


def test_base_url_has_no_implicit_default():
    with pytest.raises(CodexConfigError, match="必须填写完整"):
        normalize_codex_base_url("")
    with pytest.raises(CodexConfigError, match="必须填写完整"):
        normalize_codex_base_url(None)


@pytest.mark.parametrize("url", [
    "ftp://host/v1",
    "http://user:pass@host/v1",
    "http://host/v1?token=x",
    "http://host/v1#fragment",
    "not-a-url",
    "http://host/v1\nINJECTED=true",
])
def test_base_url_rejects_unsafe_shapes(url):
    with pytest.raises(CodexConfigError):
        normalize_codex_base_url(url)


def test_toml_string_escaping_roundtrips_and_key_never_in_preview():
    tricky = 'sk-"slash\\tab\tquote"'
    parsed = tomllib.loads(render_codex_config(tricky, "http://node:59070/v1"))
    assert parsed["model_providers"]["openai"]["experimental_bearer_token"] == \
        tricky

    preview = render_codex_preview("http://node:59070/v1")
    assert SECRET not in preview
    assert tricky not in preview
    assert CODEX_PREVIEW_KEY in preview


# ── deploy script simulation in /tmp ────────────────────────

def _run_deploy(home: Path, config: str, *, codex_home: Path | None = None,
                extra_env: dict | None = None, codex_available: bool = True):
    # Isolate executable discovery from the developer machine. Finding Codex
    # must suffice; the deploy script must never start it.
    tools = home.parent / "deploy-test-bin"
    tools.mkdir(exist_ok=True)
    python = tools / "python3"
    if not python.exists():
        python.symlink_to(sys.executable)
    codex = tools / "codex"
    if codex_available:
        codex.write_text("#!/bin/sh\nexit 88\n", encoding="utf-8")
        codex.chmod(0o700)
    elif codex.exists():
        codex.unlink()
    env = {
        "PATH": str(tools),
        "HOME": str(home),
        CODEX_CONFIG_ENV: config,
    }
    if codex_home is not None:
        env["CODEX_HOME"] = str(codex_home)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [shutil.which("bash") or "/bin/bash"], input=CODEX_DEPLOY_SCRIPT, text=True,
        capture_output=True, env=env, cwd=str(home), timeout=20,
    )


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_deploy_without_codex_does_not_touch_config_or_create_backup(tmp_path):
    home = tmp_path / "home"
    codex_dir = home / ".codex"
    codex_dir.mkdir(parents=True)
    target = codex_dir / "config.toml"
    target.write_text('model = "keep-original"\n', encoding="utf-8")
    before = target.stat()

    result = _run_deploy(home, render_codex_config(
        SECRET, "http://node:59070/v1"), codex_available=False)

    assert result.returncode == 127
    assert "找不到 codex" in result.stderr
    assert target.read_text(encoding="utf-8") == 'model = "keep-original"\n'
    assert target.stat().st_mtime_ns == before.st_mtime_ns
    assert list(codex_dir.iterdir()) == [target]
    assert SECRET not in result.stdout + result.stderr


def test_deploy_without_codex_does_not_create_config_directory(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    result = _run_deploy(home, render_codex_config(
        SECRET, "http://node:59070/v1"), codex_available=False)
    assert result.returncode == 127
    assert not (home / ".codex").exists()


def test_deploy_script_backs_up_then_atomically_replaces_and_hides_secret(tmp_path):
    home = tmp_path / "home"
    codex = home / ".codex"
    codex.mkdir(parents=True)
    config_path = codex / "config.toml"
    old = "model = \"old-model\"\n"
    config_path.write_text(old, encoding="utf-8")
    os.chmod(config_path, 0o644)

    new_config = render_codex_config(SECRET, "http://node:59070/v1")
    proc = _run_deploy(home, new_config)
    assert proc.returncode == 0, proc.stderr

    backups = list(codex.glob("config.toml.bak-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == old
    assert _mode(backups[0]) == 0o600
    assert config_path.read_text(encoding="utf-8") == new_config
    assert _mode(config_path) == 0o600
    assert not list(codex.glob(".config.toml.*.tmp"))

    output = proc.stdout + proc.stderr
    assert SECRET not in output
    assert "old-model" not in output
    assert "experimental_bearer_token" not in output
    assert "已备份原配置" in output


def test_deploy_script_uses_codex_home_and_creates_missing_file(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    custom = tmp_path / "custom-codex-home"
    config = render_codex_config("sk-custom-home", "http://node:59070/v1")
    proc = _run_deploy(home, config, codex_home=custom)
    assert proc.returncode == 0, proc.stderr
    target = custom / "config.toml"
    assert target.read_text(encoding="utf-8") == config
    assert _mode(target) == 0o600
    assert not list(custom.glob("config.toml.bak-*"))


def test_deploy_script_backup_failure_keeps_original(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root bypasses directory permission failure")
    home = tmp_path / "home"
    codex = home / ".codex"
    codex.mkdir(parents=True)
    config_path = codex / "config.toml"
    old = "model = \"keep-me\"\n"
    config_path.write_text(old, encoding="utf-8")
    os.chmod(config_path, 0o600)
    os.chmod(codex, 0o500)
    try:
        proc = _run_deploy(
            home, render_codex_config("sk-must-not-replace", "http://n:1/v1"))
    finally:
        os.chmod(codex, 0o700)

    assert proc.returncode != 0
    assert config_path.read_text(encoding="utf-8") == old
    assert not list(codex.glob("config.toml.bak-*"))
    assert "sk-must-not-replace" not in proc.stdout + proc.stderr


def test_deploy_script_distinguishes_post_replace_durability_failure(tmp_path):
    home = tmp_path / "home"
    codex = home / ".codex"
    codex.mkdir(parents=True)
    config_path = codex / "config.toml"
    old = "model = \"before-fsync-failure\"\n"
    config_path.write_text(old, encoding="utf-8")
    new_config = render_codex_config("sk-fsync-failure", "http://node:9000/v1")

    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text(
        "import os, stat\n"
        "_real_fsync = os.fsync\n"
        "def _fsync(fd):\n"
        "    if stat.S_ISDIR(os.fstat(fd).st_mode):\n"
        "        raise OSError(5, 'injected directory fsync failure')\n"
        "    return _real_fsync(fd)\n"
        "os.fsync = _fsync\n",
        encoding="utf-8",
    )
    proc = _run_deploy(home, new_config,
                       extra_env={"PYTHONPATH": str(site)})
    assert proc.returncode == 2
    output = proc.stdout + proc.stderr
    assert "已替换" in output
    assert "持久化确认失败" in output
    assert "备份可恢复" in output
    assert "原配置保持不变" not in output
    assert "sk-fsync-failure" not in output
    assert config_path.read_text(encoding="utf-8") == new_config
    backups = list(codex.glob("config.toml.bak-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == old


def test_deploy_script_refuses_symlink_config_and_symlink_dir(tmp_path):
    home = tmp_path / "home"
    codex = home / ".codex"
    codex.mkdir(parents=True)
    outside = tmp_path / "outside.toml"
    outside.write_text("untouched\n", encoding="utf-8")
    (codex / "config.toml").symlink_to(outside)

    proc = _run_deploy(
        home, render_codex_config("sk-symlink", "http://node:59070/v1"))
    assert proc.returncode != 0
    assert "符号链接" in proc.stderr
    assert outside.read_text(encoding="utf-8") == "untouched\n"

    (codex / "config.toml").unlink()
    real_dir = tmp_path / "real-dir"
    real_dir.mkdir()
    codex.rmdir()
    codex.symlink_to(real_dir)
    proc = _run_deploy(
        home, render_codex_config("sk-dir-symlink", "http://node:59070/v1"))
    assert proc.returncode != 0
    assert not (real_dir / "config.toml").exists()


# ── HTTP endpoint boundary ──────────────────────────────────

class _Response:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class _FakeService:
    def __init__(self):
        self.calls = []

    def personal_key_for_deploy(self, user, key_id):
        self.calls.append((user["id"], key_id))
        if key_id == 8:
            # Simulates upstream ownership enforcement.
            raise PermissionError("密钥不属于当前用户，已拒绝部署")
        if key_id == 9:
            raise LookupError("密钥不存在或不属于当前用户")
        return {"id": key_id, "user_id": 900 + key_id, "status": "active",
                "key": SECRET}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    database = tmp_path / "master.db"
    nodes_file = tmp_path / "nodes.json"
    nodes_file.write_text(json.dumps({"nodes_pool": [
        {"name": "gpu-online", "host": "10.0.0.1", "port": 59075},
        {"name": "gpu-offline", "host": "10.0.0.2", "port": 59075},
    ]}), encoding="utf-8")
    migrate_database(database, MIGRATIONS_PACKAGE, REQUIRED_COLUMNS,
                     REQUIRED_INDEXES)
    monkeypatch.setenv("NEU_BOX_DB_PATH", str(database))
    monkeypatch.setenv("NEU_BOX_NODES_CONFIG", str(nodes_file))
    monkeypatch.setenv("NEUOPS_WEB_DIST", str(tmp_path / "dist"))
    monkeypatch.setenv("SECRET_KEY", "codex-deploy-test-secret")

    db = Database(str(database))
    Database._instance = db
    alice = db.create_user("alice", PASSWORD, email="alice@example.invalid",
                            sub2api_enabled=True)
    bob = db.create_user("bob", PASSWORD, email="bob@example.invalid",
                         sub2api_enabled=True)
    blocked = db.create_user("blocked", PASSWORD, sub2api_enabled=False)

    pool = Nodes_Pool()
    online = Nodes(NODE_ONLINE, "gpu-online", "10.0.0.1", 59075)
    online.status = "online"
    offline = Nodes(NODE_OFFLINE, "gpu-offline", "10.0.0.2", 59075)
    offline.status = "offline"
    pool.nodes = {NODE_ONLINE: online, NODE_OFFLINE: offline}
    submitted = []

    def query_status(node_id):
        if node_id == NODE_ONLINE:
            return {"status": "online"}
        return {"error": "无法连接"}

    def forward(node_id, endpoint, req, timeout=30, method="POST"):
        submitted.append({"node_id": node_id, "endpoint": endpoint,
                          "req": req})
        return _Response(202, {"task_id": "task-codex-1",
                                "target": {"type": "host"}})

    pool.query_node_status = query_status
    pool.forward_get_to_node = lambda *args, **kwargs: _Response(200, {
        "version": "0.5.0", "api_version": 2, "schema_version": 8, "status": "ok",
    })
    pool.forward_to_node = forward
    Nodes_Pool._instance = pool

    fake = _FakeService()
    import neuops.master.api.integrations as integrations
    monkeypatch.setattr(
        integrations, "get_sub2api_service", lambda: fake)

    from neuops.master.factory import create_app
    app = create_app()
    yield {
        "client": app.test_client(), "db": db, "fake": fake,
        "submitted": submitted,
        "alice": db.get_user(alice), "bob": db.get_user(bob),
        "blocked": db.get_user(blocked),
    }
    Nodes_Pool._instance = None


def _login(client, username):
    resp = client.post("/api/auth/login",
                       json={"username": username, "password": PASSWORD})
    assert resp.status_code == 200, resp.get_json()


def _credential(client, node_name, username):
    resp = client.put(f"/api/auth/credentials/{node_name}",
                      json={"username": username, "password": "node-pw"})
    assert resp.status_code == 200, resp.get_json()


def _deploy(client, **overrides):
    body = {"node_id": NODE_ONLINE, "key_id": 7,
            "base_url": "http://219.216.64.157:59070/v1"}
    body.update(overrides)
    return client.post("/api/integrations/sub2api/deploy-codex", json=body)


def test_deploy_requires_explicit_node_and_no_access_is_denied(env):
    client, fake, submitted = env["client"], env["fake"], env["submitted"]
    _login(client, "alice")
    _credential(client, "gpu-online", "alice")

    missing = _deploy(client, node_id="")
    assert missing.status_code == 400
    assert "手动选择" in missing.get_json()["error"]
    assert fake.calls == [] and submitted == []

    no_url = _deploy(client, base_url="")
    assert no_url.status_code == 400
    assert "必须填写完整" in no_url.get_json()["error"]
    assert fake.calls == [] and submitted == []

    _login(client, "blocked")
    denied = _deploy(client)
    assert denied.status_code == 403
    assert fake.calls == [] and submitted == []


def test_deploy_rejects_offline_missing_credential_and_root(env):
    client, submitted = env["client"], env["submitted"]
    _login(client, "alice")

    offline = _deploy(client, node_id=NODE_OFFLINE)
    assert offline.status_code == 409
    assert submitted == []

    no_cred = _deploy(client)
    assert no_cred.status_code == 400
    assert "节点凭据" in no_cred.get_json()["error"]
    assert submitted == []

    _credential(client, "gpu-online", "root")
    root = _deploy(client)
    assert root.status_code == 403
    assert submitted == []


def test_deploy_rejects_cross_user_key_and_unknown_client_fields(env):
    client, submitted = env["client"], env["submitted"]
    _login(client, "alice")
    _credential(client, "gpu-online", "alice")

    cross = _deploy(client, key_id=8)
    assert cross.status_code == 403
    assert submitted == []

    unknown = client.post("/api/integrations/sub2api/deploy-codex", json={
        "node_id": NODE_ONLINE, "key_id": 7,
        "script": "echo injected", "user_id": "root",
        "target": {"type": "host", "env": {"X": "Y"}},
    })
    assert unknown.status_code == 400
    assert submitted == []


def test_deploy_timeout_reports_unknown_without_retry(env):
    client, fake, submitted = env["client"], env["fake"], env["submitted"]
    _login(client, "alice")
    _credential(client, "gpu-online", "alice")
    calls = {"forward": 0}

    def timeout_forward(node_id, endpoint, req, timeout=30, method="POST"):
        calls["forward"] += 1
        raise ValueError("无法连接节点（超时）")

    import neuops.master.services.nodes_pool as nodes_pool_module
    pool = nodes_pool_module.Nodes_Pool._instance
    pool.forward_to_node = timeout_forward
    resp = _deploy(client)
    assert resp.status_code == 502
    payload = resp.get_json()
    assert payload["status"] == "unknown"
    assert payload["retryable"] is False
    assert "结果不确定" in payload["error"]
    assert "检查该节点队列/任务日志" in payload["error"]
    assert calls["forward"] == 1
    assert submitted == []
    assert SECRET not in resp.get_data(as_text=True)


@pytest.mark.parametrize("version", ["0.4.1", "0.4.0", None, "invalid"])
def test_deploy_rejects_unsupported_worker_before_fetching_key(env, version):
    client = env["client"]
    _login(client, "alice")
    _credential(client, "gpu-online", "alice")
    Nodes_Pool._instance.forward_get_to_node = lambda *a, **kw: _Response(
        200, {"version": version, "api_version": 2, "schema_version": 8})

    response = _deploy(client)

    assert response.status_code == 409
    assert response.get_json()["code"] == "worker_upgrade_required"
    assert "0.5.0" in response.get_json()["error"]
    assert env["fake"].calls == []
    assert env["submitted"] == []


@pytest.mark.parametrize("version", ["0.5.0", "0.10.0"])
def test_deploy_accepts_supported_worker_versions(env, version):
    client = env["client"]
    _login(client, "alice")
    _credential(client, "gpu-online", "alice")
    Nodes_Pool._instance.forward_get_to_node = lambda *a, **kw: _Response(
        200, {"version": version, "api_version": 2, "schema_version": 8})
    assert _deploy(client).status_code == 202
    assert len(env["submitted"]) == 1


def test_deploy_rejects_early_050_without_script_migration(env):
    client = env["client"]
    _login(client, "alice")
    _credential(client, "gpu-online", "alice")
    Nodes_Pool._instance.forward_get_to_node = lambda *a, **kw: _Response(
        200, {"version": "0.5.0", "api_version": 2, "schema_version": 7})
    response = _deploy(client)
    assert response.status_code == 409
    assert "b484781" in response.get_json()["error"]
    assert env["fake"].calls == []
    assert env["submitted"] == []


@pytest.mark.parametrize("worker_error,expected", [
    ("系统用户 alice 不存在", "节点上不存在用户 alice"),
    ("target 包含不支持的字段: env", "不支持 Host 环境变量"),
    (SECRET, "HTTP 400"),
])
def test_deploy_returns_only_safe_worker_validation_details(env, worker_error, expected):
    client = env["client"]
    _login(client, "alice")
    _credential(client, "gpu-online", "alice")
    Nodes_Pool._instance.forward_to_node = lambda *a, **kw: _Response(
        400, {"error": worker_error})

    response = _deploy(client)

    assert response.status_code == 400
    assert expected in response.get_json()["error"]
    assert SECRET not in response.get_data(as_text=True)


def test_deploy_transports_config_only_in_target_env_and_returns_log_link(env):
    client, db, submitted = env["client"], env["db"], env["submitted"]
    _login(client, "alice")
    _credential(client, "gpu-online", "alice")

    resp = _deploy(client)
    assert resp.status_code == 202, resp.get_json()
    body = resp.get_json()
    assert body["status"] == "submitted"
    assert body["task_id"] == "task-codex-1"
    assert body["worker_user"] == "alice"
    assert body["log_url"] == f"/tasks/{NODE_ONLINE}/task-codex-1/log"
    assert SECRET not in resp.get_data(as_text=True)

    assert len(submitted) == 1
    item = submitted[0]
    req = item["req"]
    assert item["endpoint"] == "/tasks"
    assert req["user_id"] == "alice"
    assert req["device_num"] == 0
    assert "command" not in req and "command_argv" not in req
    assert req["script"] == CODEX_DEPLOY_SCRIPT
    assert "experimental_bearer_token" not in req["script"]
    assert SECRET not in req["script"]
    target_env = req["target"]["env"]
    assert list(target_env) == [CODEX_CONFIG_ENV]
    transported = tomllib.loads(target_env[CODEX_CONFIG_ENV])
    assert transported["model_providers"]["openai"][
        "experimental_bearer_token"] == SECRET
    public_parts = {k: v for k, v in req.items() if k != "target"}
    assert SECRET not in json.dumps(public_parts, ensure_ascii=False)

    submissions = db.list_submissions("alice")
    assert submissions[0]["task_id"] == "task-codex-1"
    assert submissions[0]["command"] == "部署 Codex 配置（配置内容已隐藏）"
    assert SECRET not in submissions[0]["command"]
    assert "experimental_bearer_token" not in submissions[0]["command"]


def test_codex_config_preview_is_masked_and_secret_download_requires_own_key(env):
    client, fake = env["client"], env["fake"]
    _login(client, "alice")

    no_url = client.get(
        "/api/integrations/sub2api/codex-config",
        query_string={"key_id": 7, "base_url": ""})
    assert no_url.status_code == 400
    assert "必须填写完整" in no_url.get_json()["error"]

    preview = client.get(
        "/api/integrations/sub2api/codex-config",
        query_string={"key_id": 7, "base_url": "http://node:59070/v1"})
    assert preview.status_code == 200
    assert preview.get_json()["masked"] is True
    assert CODEX_PREVIEW_KEY in preview.get_json()["config"]
    assert SECRET not in preview.get_data(as_text=True)
    assert preview.headers["Cache-Control"] == "no-store"

    full = client.get(
        "/api/integrations/sub2api/codex-config",
        query_string={"key_id": 7, "base_url": "http://node:59070/v1",
                      "include_secret": "1"})
    assert full.status_code == 200
    assert full.get_json()["masked"] is False
    downloaded = tomllib.loads(full.get_json()["config"])
    assert downloaded["model_providers"]["openai"][
        "experimental_bearer_token"] == SECRET
    assert (env["alice"]["id"], 7) in fake.calls

    cross = client.get(
        "/api/integrations/sub2api/codex-config",
        query_string={"key_id": 9, "base_url": "http://node:59070/v1",
                      "include_secret": "1"})
    assert cross.status_code == 404
    assert SECRET not in cross.get_data(as_text=True)
