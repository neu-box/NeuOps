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

from neuops.infra.migrations import migrate_database
from neuops.features.llm.codex import (
    CODEX_API_KEY_ENV,
    CODEX_CONFIG_ENV,
    CODEX_DEPLOY_SCRIPT,
    CODEX_PREVIEW_KEY,
    CODEX_SETUP_FILENAME,
    CodexConfigError,
    codex_model_catalog_url,
    normalize_codex_base_url,
    render_codex_config,
    render_codex_preview,
    render_codex_setup_script,
)
from neuops.infra.database import (
    Database,
    MIGRATIONS_PACKAGE,
    REQUIRED_COLUMNS,
    REQUIRED_INDEXES,
)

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
    assert parsed["model_provider"] == "OpenAI"
    assert parsed["model"] == "gpt-6.1-sol"
    assert parsed["review_model"] == "gpt-6.1-sol"
    assert parsed["web_search"] == "live"
    assert parsed["openai_base_url"] == "https://llm.example.test/v1"
    provider = parsed["model_providers"]["OpenAI"]
    assert provider["name"] == "OpenAI"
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
    assert parsed["model_providers"]["OpenAI"]["experimental_bearer_token"] == \
        tricky

    preview = render_codex_preview("http://node:59070/v1")
    assert SECRET not in preview
    assert tricky not in preview
    assert CODEX_PREVIEW_KEY in preview


# ── deploy script simulation in /tmp ────────────────────────

def _run_deploy(home: Path, config: str, *, codex_home: Path | None = None,
                extra_env: dict | None = None, codex_available: bool = True,
                codex_script: str | None = None):
    # Isolate executable discovery from the developer machine. Finding Codex
    # must suffice; only stopping an existing daemon is allowed.
    tools = home.parent / "deploy-test-bin"
    tools.mkdir(exist_ok=True)
    python = tools / "python3"
    if not python.exists():
        python.symlink_to(sys.executable)
    codex = tools / "codex"
    if codex_available:
        codex.write_text(codex_script or "#!/bin/sh\nexit 88\n", encoding="utf-8")
        codex.chmod(0o700)
    elif codex.exists():
        codex.unlink()
    env = {
        "PATH": str(tools),
        "HOME": str(home),
        CODEX_CONFIG_ENV: config,
        CODEX_API_KEY_ENV: tomllib.loads(config)["model_providers"]["OpenAI"][
            "experimental_bearer_token"],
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
    auth_path = codex / "auth.json"
    old_auth = json.dumps({
        "auth_mode": "chatgpt",
        "OPENAI_API_KEY": "sk-original-key",
        "tokens": {"access_token": "original-oauth-token"},
        "custom_setting": {"enabled": True},
    }) + "\n"
    auth_path.write_text(old_auth, encoding="utf-8")
    auth_path.chmod(0o644)

    new_config = render_codex_config(SECRET, "http://node:59070/v1")
    proc = _run_deploy(home, new_config)
    assert proc.returncode == 0, proc.stderr

    backups = list(codex.glob("config.toml.bak-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == old
    assert _mode(backups[0]) == 0o600
    assert config_path.read_text(encoding="utf-8") == new_config
    assert _mode(config_path) == 0o600
    auth = json.loads(auth_path.read_text(encoding="utf-8"))
    assert auth["auth_mode"] == "apikey"
    assert auth["OPENAI_API_KEY"] == SECRET
    assert auth["tokens"] == {"access_token": "original-oauth-token"}
    assert auth["custom_setting"] == {"enabled": True}
    assert _mode(auth_path) == 0o600
    auth_backups = list(codex.glob("auth.json.bak-*"))
    assert len(auth_backups) == 1
    assert auth_backups[0].read_text(encoding="utf-8") == old_auth
    assert _mode(auth_backups[0]) == 0o600
    assert auth_backups[0].name.removeprefix("auth.json.bak-") == \
        backups[0].name.removeprefix("config.toml.bak-")
    assert not list(codex.glob(".config.toml.*.tmp"))
    assert not list(codex.glob(".auth.json.*.tmp"))

    output = proc.stdout + proc.stderr
    assert SECRET not in output
    assert "old-model" not in output
    assert "sk-original-key" not in output
    assert "original-oauth-token" not in output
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
    auth_path = custom / "auth.json"
    assert json.loads(auth_path.read_text(encoding="utf-8")) == {
        "auth_mode": "apikey", "OPENAI_API_KEY": "sk-custom-home"}
    assert _mode(auth_path) == 0o600
    assert not list(custom.glob("auth.json.bak-*"))
    assert not (home / ".codex").exists()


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


@pytest.mark.parametrize("old_auth", [
    b'{"OPENAI_API_KEY": "sk-do-not-print", broken', b"[]", b"null", b"\xff",
])
def test_invalid_auth_aborts_before_backups_or_replacing_config(tmp_path, old_auth):
    home = tmp_path / "home"
    codex = home / ".codex"
    codex.mkdir(parents=True)
    target = codex / "config.toml"
    target.write_text('model = "keep"\n', encoding="utf-8")
    auth_path = codex / "auth.json"
    auth_path.write_bytes(old_auth)
    before = target.stat().st_mtime_ns

    proc = _run_deploy(home, render_codex_config(SECRET, "http://node:59070/v1"))

    assert proc.returncode == 1
    assert "auth.json" in proc.stderr
    assert target.read_text(encoding="utf-8") == 'model = "keep"\n'
    assert target.stat().st_mtime_ns == before
    assert auth_path.read_bytes() == old_auth
    assert sorted(path.name for path in codex.iterdir()) == ["auth.json", "config.toml"]
    assert SECRET not in proc.stdout + proc.stderr
    assert "sk-do-not-print" not in proc.stdout + proc.stderr
    assert "Traceback" not in proc.stderr


@pytest.mark.parametrize("kind", ["symlink", "dangling-symlink", "directory"])
def test_unsafe_auth_path_does_not_replace_config(tmp_path, kind):
    home = tmp_path / "home"
    codex = home / ".codex"
    codex.mkdir(parents=True)
    config_path = codex / "config.toml"
    config_path.write_text('model = "keep"\n', encoding="utf-8")
    outside = tmp_path / "outside.json"
    auth_path = codex / "auth.json"
    if kind == "directory":
        auth_path.mkdir()
    else:
        if kind == "symlink":
            outside.write_text('{}\n', encoding="utf-8")
        auth_path.symlink_to(outside)

    proc = _run_deploy(home, render_codex_config(SECRET, "http://node:59070/v1"))

    assert proc.returncode == 1
    assert "auth.json" in proc.stderr
    assert config_path.read_text(encoding="utf-8") == 'model = "keep"\n'
    assert not list(codex.glob("*.bak-*"))
    if kind == "symlink":
        assert outside.read_text(encoding="utf-8") == '{}\n'
    else:
        assert not outside.exists()


@pytest.mark.parametrize("phase", ["backup", "stage", "replace"])
@pytest.mark.parametrize("config_exists", [True, False])
def test_auth_write_failure_restores_both_files(tmp_path, phase, config_exists):
    home = tmp_path / "home"
    codex = home / ".codex"
    codex.mkdir(parents=True)
    config_path = codex / "config.toml"
    old_config = 'model = "before-auth-failure"\n'
    if config_exists:
        config_path.write_text(old_config, encoding="utf-8")
    auth_path = codex / "auth.json"
    old_auth = '{"OPENAI_API_KEY":"sk-old-auth","auth_mode":"apikey"}\n'
    auth_path.write_text(old_auth, encoding="utf-8")
    before = config_path.stat().st_mtime_ns if config_exists else None
    site = tmp_path / "site"
    site.mkdir()
    injection = {
        "backup": (
            "_open = os.open\n"
            "def patched(path, *args, **kwargs):\n"
            "    if os.path.basename(path).startswith('auth.json.bak-'):\n"
            "        raise OSError(5, 'injected backup failure')\n"
            "    return _open(path, *args, **kwargs)\n"
            "os.open = patched\n"
        ),
        "stage": (
            "_mkstemp = tempfile.mkstemp\n"
            "def patched(*args, **kwargs):\n"
            "    if kwargs.get('prefix') == '.auth.json.':\n"
            "        raise OSError(5, 'injected staging failure')\n"
            "    return _mkstemp(*args, **kwargs)\n"
            "tempfile.mkstemp = patched\n"
        ),
        "replace": (
            "_replace = os.replace\n"
            "def patched(src, dst):\n"
            "    if os.path.basename(dst) == 'auth.json':\n"
            "        raise OSError(5, 'injected replacement failure')\n"
            "    return _replace(src, dst)\n"
            "os.replace = patched\n"
        ),
    }
    (site / "sitecustomize.py").write_text(
        "import os, tempfile\n" + injection[phase], encoding="utf-8")

    proc = _run_deploy(home, render_codex_config(SECRET, "http://node:59070/v1"),
                       extra_env={"PYTHONPATH": str(site)})

    assert proc.returncode == 1
    if config_exists:
        assert config_path.read_text(encoding="utf-8") == old_config
        if phase != "replace":
            assert config_path.stat().st_mtime_ns == before
    else:
        assert not config_path.exists()
    assert auth_path.read_text(encoding="utf-8") == old_auth
    assert not list(codex.glob(".*.tmp"))
    assert SECRET not in proc.stdout + proc.stderr
    assert "sk-old-auth" not in proc.stdout + proc.stderr
    assert "Traceback" not in proc.stderr


# ── downloadable setup script + HTTP boundary ───────────────

def _run_script(home: Path, script: str, *, extra_env: dict | None = None):
    tools = home.parent / "deploy-test-bin"
    tools.mkdir(exist_ok=True)
    python = tools / "python3"
    if not python.exists():
        python.symlink_to(sys.executable)
    codex = tools / "codex"
    codex.write_text("#!/bin/sh\nexit 88\n", encoding="utf-8")
    codex.chmod(0o700)
    env = {"PATH": str(tools), "HOME": str(home)}
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [shutil.which("bash") or "/bin/bash"], input=script, text=True,
        capture_output=True, env=env, cwd=str(home), timeout=20,
    )


def test_setup_script_is_executable_and_embeds_quoted_config():
    script = render_codex_setup_script(SECRET, "https://llm.example.test/v1/")
    assert script.startswith("#!/usr/bin/env bash\nset +x\n")
    assert f"export {CODEX_CONFIG_ENV}=" in script
    assert f"export {CODEX_API_KEY_ENV}=" in script
    assert CODEX_DEPLOY_SCRIPT.splitlines()[0] in script
    # The quoted assignment is one shell token; no raw multi-line heredoc.
    assert "experimental_bearer_token" in script


def test_downloaded_setup_script_writes_config_and_backup_in_tmp(tmp_path):
    home = tmp_path / "home"
    codex = home / ".codex"
    codex.mkdir(parents=True)
    target = codex / "config.toml"
    old = 'model = "old-model"\n'
    target.write_text(old, encoding="utf-8")
    os.chmod(target, 0o644)

    script = render_codex_setup_script(SECRET, "http://node:59070/v1")
    proc = _run_script(home, script)
    assert proc.returncode == 0, proc.stderr

    parsed = tomllib.loads(target.read_text(encoding="utf-8"))
    assert parsed["model_providers"]["OpenAI"][
        "experimental_bearer_token"] == SECRET
    assert parsed["openai_base_url"] == "http://node:59070/v1"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    auth_path = codex / "auth.json"
    assert json.loads(auth_path.read_text(encoding="utf-8")) == {
        "auth_mode": "apikey", "OPENAI_API_KEY": SECRET}
    assert _mode(auth_path) == 0o600
    backups = list(codex.glob("config.toml.bak-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == old
    assert stat.S_IMODE(backups[0].stat().st_mode) == 0o600
    output = proc.stdout + proc.stderr
    assert SECRET not in output
    assert "已备份原配置" in output


def test_setup_script_special_characters_cannot_inject_shell(tmp_path):
    marker = tmp_path / "injected"
    key = f'sk-";touch${{IFS}}{marker};$(id);`id`;\\slash'
    url = f"http://node.example/v1/$(touch${{IFS}}{marker})"
    script = render_codex_setup_script(key, url)

    home = tmp_path / "home"
    home.mkdir()
    proc = _run_script(home, script)
    assert proc.returncode == 0, proc.stderr
    assert not marker.exists()

    parsed = tomllib.loads(
        (home / ".codex" / "config.toml").read_text(encoding="utf-8"))
    assert parsed["model_providers"]["OpenAI"][
        "experimental_bearer_token"] == key
    assert parsed["openai_base_url"] == url
    auth = json.loads((home / ".codex" / "auth.json").read_text(encoding="utf-8"))
    assert auth == {"auth_mode": "apikey", "OPENAI_API_KEY": key}
    assert key not in proc.stdout + proc.stderr
    assert SECRET not in proc.stdout + proc.stderr


class _FakeService:
    def __init__(self):
        self.calls = []
        self.key = SECRET

    def personal_key_for_deploy(self, user, key_id):
        self.calls.append((user["id"], key_id))
        if key_id == 8:
            raise PermissionError("密钥不属于当前用户，已拒绝部署")
        if key_id == 9:
            raise LookupError("密钥不存在或不属于当前用户")
        return {"id": key_id, "user_id": 900 + key_id, "status": "active",
                "key": self.key}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    database = tmp_path / "master.db"
    nodes_file = tmp_path / "nodes.json"
    nodes_file.write_text(json.dumps({"nodes_pool": []}), encoding="utf-8")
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

    fake = _FakeService()
    import neuops.features.llm.api as integrations
    monkeypatch.setattr(
        integrations, "get_sub2api_service", lambda: fake)

    from neuops.app import create_app
    app = create_app()
    yield {
        "client": app.test_client(), "db": db, "fake": fake,
        "alice": db.get_user(alice), "bob": db.get_user(bob),
        "blocked": db.get_user(blocked),
    }


def _login(client, username):
    resp = client.post("/api/auth/login",
                       json={"username": username, "password": PASSWORD})
    assert resp.status_code == 200, resp.get_json()


def _setup_script(client, **overrides):
    query = {"key_id": 7, "base_url": "http://219.216.64.157:59070/v1"}
    query.update(overrides)
    return client.get("/api/integrations/sub2api/codex-setup.sh",
                      query_string=query)


def test_setup_script_download_requires_access_and_own_key(env):
    client, fake = env["client"], env["fake"]
    assert _setup_script(client).status_code == 401

    _login(client, "blocked")
    denied = _setup_script(client)
    assert denied.status_code == 403
    assert fake.calls == []

    _login(client, "alice")
    cross = _setup_script(client, key_id=8)
    assert cross.status_code == 403
    missing = _setup_script(client, key_id=9)
    assert missing.status_code == 404
    bad = _setup_script(client, key_id=0)
    assert bad.status_code == 400
    bad_url = _setup_script(client, base_url="")
    assert bad_url.status_code == 400
    assert SECRET not in denied.get_data(as_text=True)
    assert SECRET not in cross.get_data(as_text=True)
    assert SECRET not in missing.get_data(as_text=True)


def test_setup_script_download_returns_attachment_with_secret_only_when_asked(env, tmp_path):
    client, fake = env["client"], env["fake"]
    _login(client, "alice")
    response = _setup_script(client)
    assert response.status_code == 200
    assert response.mimetype == "text/x-shellscript"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Content-Disposition"] == (
        f'attachment; filename="{CODEX_SETUP_FILENAME}"')
    body = response.get_data(as_text=True)
    assert CODEX_PREVIEW_KEY not in body
    assert "experimental_bearer_token" in body
    assert f"export {CODEX_CONFIG_ENV}=" in body
    assert (env["alice"]["id"], 7) in fake.calls

    # Execute the downloaded shell-quoted assignment; the quoted/escaped key
    # is not expected to remain a literal substring after correct escaping.
    home = tmp_path / "home"
    home.mkdir()
    proc = _run_script(home, body)
    assert proc.returncode == 0, proc.stderr
    parsed = tomllib.loads(
        (home / ".codex" / "config.toml").read_text(encoding="utf-8"))
    assert parsed["model_providers"]["OpenAI"][
        "experimental_bearer_token"] == SECRET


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
    assert downloaded["model_providers"]["OpenAI"][
        "experimental_bearer_token"] == SECRET
    assert (env["alice"]["id"], 7) in fake.calls

    cross = client.get(
        "/api/integrations/sub2api/codex-config",
        query_string={"key_id": 9, "base_url": "http://node:59070/v1",
                      "include_secret": "1"})
    assert cross.status_code == 404
    assert SECRET not in cross.get_data(as_text=True)


def test_daemon_stop_is_best_effort_and_does_not_receive_config_secret(tmp_path):
    home = tmp_path / 'home'
    home.mkdir()
    config = render_codex_config(SECRET, 'http://node:59070/v1')
    proc = _run_deploy(home, config)
    assert proc.returncode == 0
    assert '未能自动停止' in proc.stderr
    assert SECRET not in proc.stdout + proc.stderr
    daemon = '''#!/bin/sh
[ "$*" = 'app-server daemon stop' ] || exit 88
[ -z "${NEUOPS_CODEX_CONFIG_TOML+present}" ] || exit 89
[ -z "${NEUOPS_CODEX_API_KEY+present}" ] || exit 91
[ -f "$HOME/.codex/config.toml" ] || exit 90
[ -f "$HOME/.codex/auth.json" ] || exit 92
exit 0
'''
    proc = _run_deploy(home, config, codex_script=daemon)
    assert proc.returncode == 0
    assert 'daemon 已停止' in proc.stdout
    assert not proc.stderr
