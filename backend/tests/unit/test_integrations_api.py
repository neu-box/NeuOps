"""sub2api API boundary, permission, revocation and secret-leak tests."""

from __future__ import annotations

import json

import pytest

from neuops.infra.migrations import migrate_database
from neuops.infra.database import (
    Database,
    MIGRATIONS_PACKAGE,
    REQUIRED_COLUMNS,
    REQUIRED_INDEXES,
)

PASSWORD = "pass1234"


class FakeService:
    def __init__(self):
        self.calls = []

    def personal_account(self, user):
        self.calls.append(("account", user["id"]))
        return {
            "account": {"id": 9, "email": "mapped@example.invalid",
                        "status": "active", "balance": 1.5},
            "mapping": {"local_user_id": user["id"], "upstream_user_id": 9,
                        "state": "active"},
            "groups": [{"id": 2, "name": "team"}],
        }

    def personal_keys(self, user):
        self.calls.append(("keys", user["id"]))
        return {"keys": [], "total": 0, "mapping": {"state": "active"}}

    def personal_usage_summary(self, user):
        self.calls.append(("summary", user["id"]))
        return {"periods": []}

    def personal_weekly_quota(self, user):
        self.calls.append(("weekly", user["id"]))
        return {"windows": []}

    def admin_weekly_quota(self):
        self.calls.append(("admin_weekly",))
        return {"windows": []}

    def personal_usage(self, user, *, days, page):
        self.calls.append(("usage", user["id"], days, page))
        return {"items": [], "total": 0, "page": page, "page_size": 20}

    def personal_create_key(self, user, payload):
        self.calls.append(("create", user["id"]))
        return {"key": {"id": 7, "name": payload["name"],
                        "key": "sk-user-owned-secret"}}

    def personal_delete_key(self, user, key_id):
        self.calls.append(("delete", user["id"]))
        return {"message": "deleted"}

    def connection_status(self):
        return {"connected": True, "admin_email": "admin@example.invalid",
                "base_url": "http://219.216.64.157:59070/api/v1"}

    def connect_admin(self, email, password):
        assert password
        self.calls.append(("connect", email))
        return self.connection_status()

    def disconnect_admin(self):
        self.calls.append(("disconnect",))
        return None

    def admin_list_users(self, **kwargs):
        return {"items": [{"id": 9, "email": "mapped@example.invalid",
                           "mapping": {"state": "active"}}], "total": 1}

    def admin_usage_summary(self, user_id):
        self.calls.append(("admin_summary", user_id))
        return {"periods": []}

    def admin_usage(self, user_id, *, days, page):
        self.calls.append(("admin_usage", user_id, days, page))
        return {"items": [], "total": 0, "page": page, "page_size": 20}

    def admin_update_user(self, user_id, payload):
        self.calls.append(("update", user_id, payload))
        return {"id": user_id, "status": payload.get("status")}

    def admin_list_groups(self):
        return [{"id": 2, "name": "team"}]

    def admin_list_links(self):
        return [{"local_user_id": "x", "state": "active"}]

    def admin_resolve_conflict(self, local_user_id):
        return {"local_user_id": local_user_id, "state": "active"}

    def admin_bind_existing(self, **kwargs):
        return {"local_user_id": kwargs["local_user_id"], "state": "active"}

    def admin_delete_link(self, local_user_id):
        return None


@pytest.fixture()
def env(tmp_path, monkeypatch):
    database = tmp_path / "master.db"
    nodes = tmp_path / "nodes.json"
    nodes.write_text(json.dumps({"nodes_pool": []}), encoding="utf-8")
    migrate_database(database, MIGRATIONS_PACKAGE, REQUIRED_COLUMNS,
                     REQUIRED_INDEXES)
    monkeypatch.setenv("NEU_BOX_DB_PATH", str(database))
    monkeypatch.setenv("NEU_BOX_NODES_CONFIG", str(nodes))
    monkeypatch.setenv("NEUOPS_WEB_DIST", str(tmp_path / "dist"))

    db = Database(str(database))
    Database._instance = db
    alice = db.create_user("alice", PASSWORD, role="user")
    db.create_user("admin", PASSWORD, role="admin")

    fake = FakeService()

    import neuops.features.llm.api as integrations

    monkeypatch.setattr(integrations, "get_sub2api_service", lambda: fake)

    from neuops.app import create_app

    app = create_app()
    yield {
        "client": app.test_client(), "db": db, "alice": db.get_user(alice),
        "fake": fake,
    }


def _login(client, username):
    resp = client.post("/api/auth/login",
                       json={"username": username, "password": PASSWORD})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()["user"]


def test_sub2api_defaults_denied_without_creating_upstream(env):
    client, fake = env["client"], env["fake"]
    user = _login(client, "alice")
    assert user["sub2api_enabled"] is False

    for method, path in (
        ("get", "/api/integrations/sub2api/account"),
        ("get", "/api/integrations/sub2api/usage"),
        ("get", "/api/integrations/sub2api/usage/summary"),
        ("get", "/api/integrations/sub2api/keys"),
        ("post", "/api/integrations/sub2api/keys"),
    ):
        resp = getattr(client, method)(path, json={} if method == "post" else None)
        assert resp.status_code == 403
        assert "准入" in resp.get_json()["error"]
    assert fake.calls == []


def test_sub2api_personal_routes_require_login(env):
    assert env["client"].get(
        "/api/integrations/sub2api/account").status_code == 401
    assert env["client"].get(
        "/api/integrations/sub2api/keys").status_code == 401


def test_weekly_quota_permission_and_no_client_group_override(env):
    client, db, fake = env["client"], env["db"], env["fake"]
    personal = "/api/integrations/sub2api/weekly-quota"
    admin = "/api/integrations/sub2api/admin/weekly-quota"
    assert client.get(personal).status_code == 401
    assert client.get(admin).status_code == 401
    uid = _login(client, "alice")["id"]
    assert client.get(personal).status_code == 403
    db.set_user_sub2api_enabled(uid, True)
    assert client.get(personal + "?group_id=4").status_code == 400
    assert client.get(admin).status_code == 403
    assert not fake.calls
    response = client.get(personal)
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    db.set_user_sub2api_enabled(uid, False)
    assert client.get(personal).status_code == 403
    _login(client, "admin")
    assert client.get(admin).status_code == 200
    assert fake.calls == [("weekly", uid), ("admin_weekly",)]


def test_personal_usage_is_scoped_to_current_session(env):
    client, db, fake = env["client"], env["db"], env["fake"]
    path = "/api/integrations/sub2api/usage"
    assert client.get(path).status_code == 401
    assert client.get(path + "/summary").status_code == 401
    uid = _login(client, "alice")["id"]
    db.set_user_sub2api_enabled(uid, True)
    for query in ("?user_id=2", "?page=xx", "?days=week", "?account_id=9"):
        assert client.get(path + query).status_code == 400
    assert client.get(path + "/summary?user_id=2").status_code == 400
    assert not fake.calls
    for suffix in ("/summary", "?days=30&page=2"):
        response = client.get(path + suffix)
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
    assert fake.calls == [("summary", uid), ("usage", uid, 30, 2)]
    db.set_user_sub2api_enabled(uid, False)
    assert client.get(path + "/summary").status_code == 403
    assert client.get(path).status_code == 403
    assert len(fake.calls) == 2


def test_admin_can_grant_and_revoke_access_without_deleting_mapping(env):
    client, db, fake = env["client"], env["db"], env["fake"]
    alice = env["alice"]
    _login(client, "admin")

    resp = client.put(f"/api/admin/users/{alice['id']}",
                      json={"sub2api_enabled": True})
    assert resp.status_code == 200
    assert db.get_user(alice["id"])["sub2api_enabled"] == 1

    _login(client, "alice")
    account = client.get("/api/integrations/sub2api/account")
    assert account.status_code == 200
    assert account.get_json()["account"]["id"] == 9
    keys = client.get("/api/integrations/sub2api/keys")
    assert keys.status_code == 200
    created = client.post("/api/integrations/sub2api/keys",
                          json={"name": "laptop"})
    assert created.status_code == 201
    assert created.get_json()["key"]["key"] == "sk-user-owned-secret"
    revoked = client.delete("/api/integrations/sub2api/keys/7")
    assert revoked.status_code == 200
    assert ("account", alice["id"]) in fake.calls

    # 撤销准入后立即阻断；映射数据由服务层保留（单独测试覆盖）。
    _login(client, "admin")
    assert client.put(f"/api/admin/users/{alice['id']}",
                      json={"sub2api_enabled": False}).status_code == 200
    _login(client, "alice")
    assert client.get(
        "/api/integrations/sub2api/account").status_code == 403


def test_admin_routes_require_admin_even_with_access_flag(env):
    client, db = env["client"], env["db"]
    alice = env["alice"]
    _login(client, "admin")
    client.put(f"/api/admin/users/{alice['id']}",
               json={"sub2api_enabled": True})
    _login(client, "alice")

    for path in (
        "/api/integrations/sub2api/admin/connection",
        "/api/integrations/sub2api/admin/users",
        "/api/integrations/sub2api/admin/users/9/usage",
        "/api/integrations/sub2api/admin/users/9/usage/summary",
        "/api/integrations/sub2api/admin/groups",
        "/api/integrations/sub2api/admin/links",
    ):
        assert client.get(path).status_code == 403
    assert client.post("/api/integrations/sub2api/admin/connect",
                       json={"email": "x", "password": "y"}
                       ).status_code == 403


def test_admin_usage_uses_path_user_without_personal_grant(env):
    client, fake = env["client"], env["fake"]
    path = "/api/integrations/sub2api/admin/users/52/usage"
    for suffix in ("", "/summary"):
        assert client.get(path + suffix).status_code == 401
    assert not _login(client, "admin")["sub2api_enabled"]
    for suffix in ("?user_id=3", "/summary?user_id=3", "?days=abc", "?page=bad"):
        assert client.get(path + suffix).status_code == 400
    assert not fake.calls
    for suffix in ("/summary", "?days=30&page=3"):
        response = client.get(path + suffix)
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
    assert fake.calls == [("admin_summary", 52), ("admin_usage", 52, 30, 3)]


def test_admin_connection_and_user_updates_are_sanitized(env):
    client, fake = env["client"], env["fake"]
    _login(client, "admin")

    resp = client.post("/api/integrations/sub2api/admin/connect", json={
        "email": "admin@example.invalid",
        "password": "admin-password-should-not-leak",
    })
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "admin-password-should-not-leak" not in body
    assert "access_token" not in body

    resp = client.put("/api/integrations/sub2api/admin/users/9",
                      json={"status": "disabled", "balance": 2.5,
                            "allowed_groups": [2]})
    assert resp.status_code == 200
    assert resp.get_json()["user"]["status"] == "disabled"
    assert ("update", 9, {"status": "disabled", "balance": 2.5,
                          "allowed_groups": [2]}) in fake.calls

    assert client.get(
        "/api/integrations/sub2api/admin/users?search=x").status_code == 200
    assert client.get(
        "/api/integrations/sub2api/admin/groups").status_code == 200


def test_admin_update_rejects_unknown_or_dangerous_fields(env):
    client = env["client"]
    _login(client, "admin")
    resp = client.put("/api/integrations/sub2api/admin/users/9", json={
        "password": "must-not-be-forwarded",
        "role": "admin",
    })
    assert resp.status_code == 400


def test_registration_cannot_self_grant_model_access(env):
    client = env["client"]
    resp = client.post("/api/auth/register", json={
        "username": "carol", "password": "pass1234",
        "email": "carol@example.invalid", "sub2api_enabled": True,
    })
    assert resp.status_code == 201
    assert resp.get_json()["user"]["sub2api_enabled"] is False
    assert not client.get("/api/auth/me").get_json()["user"][
        "sub2api_enabled"]


def test_admin_create_can_grant_model_access(env):
    client, db = env["client"], env["db"]
    _login(client, "admin")
    resp = client.post("/api/admin/users", json={
        "username": "dave", "password": "pass1234",
        "email": "dave@example.invalid", "sub2api_enabled": True,
    })
    assert resp.status_code == 201
    assert db.get_user_by_username("dave")["sub2api_enabled"] == 1
    users = client.get("/api/admin/users").get_json()["users"]
    assert next(u for u in users if u["username"] == "dave")[
        "sub2api_enabled"] == 1


def test_disabled_admin_session_is_rejected_and_cleared(env):
    """已禁用管理员的旧 session 不能访问新的管理面接口。"""
    client, db = env["client"], env["db"]
    _login(client, "admin")
    admin = db.get_user_by_username("admin")
    assert db.set_user_active(admin["id"], False) is True

    resp = client.get("/api/integrations/sub2api/admin/connection")
    assert resp.status_code == 401
    assert "禁用" in resp.get_json()["error"]
    assert client.get("/api/integrations/sub2api/admin/users").status_code == 401
    assert client.get("/api/auth/me").status_code == 401


def test_content_markdown_requires_login_and_reads_live_files(
    env, tmp_path, monkeypatch,
):
    content = tmp_path / "content"
    content.mkdir()
    monkeypatch.setenv("NEUOPS_CONTENT_DIR", str(content))
    guide = content / "llm-usage.md"
    overview = content / "overview.md"
    guide.write_text("# First version\n", encoding="utf-8")
    overview.write_text("# First overview\n", encoding="utf-8")

    client = env["client"]
    assert client.get("/api/guides/llm-usage").status_code == 401
    assert client.get("/api/content/overview").status_code == 401
    _login(client, "alice")

    response = client.get("/api/guides/llm-usage")
    assert response.status_code == 200
    assert response.mimetype == "text/markdown"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.get_data(as_text=True) == "# First version\n"

    response = client.get("/api/content/overview")
    assert response.status_code == 200
    assert response.mimetype == "text/markdown"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.get_data(as_text=True) == "# First overview\n"

    guide.write_text("# Updated without build\n", encoding="utf-8")
    overview.write_text("# Updated overview\n", encoding="utf-8")
    assert client.get("/api/guides/llm-usage").get_data(as_text=True) == \
        "# Updated without build\n"
    assert client.get("/api/content/overview").get_data(as_text=True) == \
        "# Updated overview\n"

    guide.unlink()
    overview.unlink()
    assert client.get("/api/guides/llm-usage").status_code == 404
    assert client.get("/api/content/overview").status_code == 404
