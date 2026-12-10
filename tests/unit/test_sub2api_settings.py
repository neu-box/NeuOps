"""Single sub2api service URL setting: admin persistence and cache isolation."""

from __future__ import annotations

import json
import time

import pytest

from neuops.database.migrations import migrate_database
from neuops.master.clients.sub2api import Sub2APIConfig
from neuops.master.services.db import (
    Database,
    MIGRATIONS_PACKAGE,
    REQUIRED_COLUMNS,
    REQUIRED_INDEXES,
)
from neuops.master.services import sub2api as sub2api_module
from neuops.master.services.sub2api import (
    Sub2APINotConnected,
    Sub2APIService,
)
from neuops.master.services.sub2api_store import (
    DEFAULT_SERVICE_ROOT_URL,
    Sub2APIStore,
    admin_api_url,
    normalize_service_root_url,
    public_model_api_url,
)

PASSWORD = "pass1234"
NEW_ROOT = "http://new-sub2api.example:60000"


class _FakeClient:
    def __init__(self):
        self.config = Sub2APIConfig(
            base_url=admin_api_url(DEFAULT_SERVICE_ROOT_URL), timeout=2)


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
    monkeypatch.setenv("SECRET_KEY", "sub2api-settings-test-secret")

    db = Database(str(database))
    Database._instance = db
    admin_id = db.create_user("admin", PASSWORD, role="admin")
    user_id = db.create_user("alice", PASSWORD, sub2api_enabled=True)

    store = Sub2APIStore(db)
    service = Sub2APIService(client=_FakeClient(), store=store, database=db)

    import neuops.master.api.integrations as integrations
    monkeypatch.setattr(integrations, "get_sub2api_service", lambda: service)

    from neuops.master.factory import create_app
    yield {
        "app": create_app(), "db": db, "store": store, "service": service,
        "admin": db.get_user(admin_id), "alice": db.get_user(user_id),
    }


def _login(client, username):
    resp = client.post("/api/auth/login",
                       json={"username": username, "password": PASSWORD})
    assert resp.status_code == 200, resp.get_json()


def test_default_and_url_derivation():
    assert DEFAULT_SERVICE_ROOT_URL == "http://219.216.64.157:59070"
    assert normalize_service_root_url("http://host:1/api/v1/") == \
        "http://host:1"
    assert normalize_service_root_url("https://host/sub/v1") == \
        "https://host/sub"
    assert admin_api_url("http://host:1/") == "http://host:1/api/v1"
    assert public_model_api_url("http://host:1/") == "http://host:1/v1"


def test_only_admin_can_read_or_save_service_url(env):
    app = env["app"]
    anon = app.test_client()
    assert anon.get("/api/integrations/sub2api/admin/service").status_code == 401
    assert anon.put("/api/integrations/sub2api/admin/service",
                    json={"base_url": NEW_ROOT}).status_code == 401

    user = app.test_client()
    _login(user, "alice")
    assert user.get("/api/integrations/sub2api/admin/service").status_code == 403
    assert user.put("/api/integrations/sub2api/admin/service",
                    json={"base_url": NEW_ROOT}).status_code == 403

    admin = app.test_client()
    _login(admin, "admin")
    current = admin.get("/api/integrations/sub2api/admin/service")
    assert current.status_code == 200
    body = current.get_json()["service"]
    assert body["base_url"] == DEFAULT_SERVICE_ROOT_URL
    assert body["admin_base_url"] == \
        "http://219.216.64.157:59070/api/v1"
    assert body["public_base_url"] == \
        "http://219.216.64.157:59070/v1"


def test_saved_url_persists_and_public_default_follows_setting(env):
    app = env["app"]
    admin = app.test_client()
    _login(admin, "admin")
    resp = admin.put("/api/integrations/sub2api/admin/service", json={
        "base_url": NEW_ROOT + "/api/v1/",
    })
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["service"]["base_url"] == NEW_ROOT
    assert resp.get_json()["service"]["changed"] is True

    # New app/process view over the same database: URL persisted.
    from neuops.master.factory import create_app
    restarted = create_app().test_client()
    _login(restarted, "admin")
    body = restarted.get(
        "/api/integrations/sub2api/admin/service").get_json()["service"]
    assert body["base_url"] == NEW_ROOT
    assert body["admin_base_url"] == NEW_ROOT + "/api/v1"

    # Personal users only receive the configured public model URL.
    personal = app.test_client()
    _login(personal, "alice")
    service = personal.get("/api/integrations/sub2api/service")
    assert service.status_code == 200
    public = service.get_json()["service"]
    assert public["public_base_url"] == NEW_ROOT + "/v1"
    assert "admin_base_url" not in str(public)
    assert "base_url" not in public


def test_address_change_clears_tokens_but_keeps_mapping(env):
    store, service, db = env["store"], env["service"], env["db"]
    alice = env["alice"]
    now = time.time()
    store.save_service(
        base_url=admin_api_url(DEFAULT_SERVICE_ROOT_URL),
        admin_user_id=1, admin_email="admin@example.invalid",
        access_token="old-admin-token", refresh_token="old-refresh",
        token_expires_at=now + 3600,
    )
    store.save_link(
        local_user_id=alice["id"], upstream_user_id=99,
        upstream_email="mapped@example.invalid", password="old-password",
        state="active",
    )
    with sub2api_module._USER_TOKEN_GUARD:
        sub2api_module._USER_TOKEN_CACHE["old-cache"] = ("token", now + 3600)

    result = service.update_service_url(NEW_ROOT)
    assert result["changed"] is True
    assert store.get_service() is None
    assert sub2api_module._USER_TOKEN_CACHE == {}
    link = store.get_link(alice["id"])
    assert link is not None
    assert link["upstream_user_id"] == 99
    assert link["state"] == "active"
    assert store.read_link_password(alice["id"]) == "old-password"
    assert service.ensure_user_link(db.get_user(alice["id"]))["state"] == \
        "active"


def test_saved_admin_token_from_another_address_is_refused(env):
    store, db = env["store"], env["db"]
    store.save_service(
        base_url=admin_api_url(DEFAULT_SERVICE_ROOT_URL),
        admin_user_id=1, admin_email="admin@example.invalid",
        access_token="token-for-old-address", refresh_token="old-refresh",
        token_expires_at=time.time() + 3600,
    )

    class _NewAddressClient:
        config = Sub2APIConfig(base_url=admin_api_url(NEW_ROOT), timeout=2)

        def __init__(self):
            self.calls = []

        def refresh(self, token):
            self.calls.append(("refresh", token))
            raise AssertionError("must not use token from another address")

    client = _NewAddressClient()
    service = Sub2APIService(client=client, store=store, database=db)
    status = service.connection_status()
    assert status["connected"] is False
    assert "重新连接" in status["error"]
    with pytest.raises(Sub2APINotConnected, match="地址已变更"):
        service.admin_token()
    assert client.calls == []
    # Non-destructive rejection: the saved row (possibly a concurrent new
    # token) is not deleted by the stale-read path.
    assert store.get_service() is not None


def test_dedicated_credential_identity_mismatch_is_not_reused(env):
    store, db = env["store"], env["db"]
    alice = env["alice"]
    store.save_link(
        local_user_id=alice["id"], upstream_user_id=99,
        upstream_email="mapped@example.invalid", password="saved-password",
        state="active",
    )
    with sub2api_module._USER_TOKEN_GUARD:
        sub2api_module._USER_TOKEN_CACHE.clear()

    class _WrongIdentityClient:
        config = Sub2APIConfig(
            base_url=admin_api_url(DEFAULT_SERVICE_ROOT_URL), timeout=2)

        def __init__(self):
            self.created = []

        def login(self, email, password):
            assert email == "mapped@example.invalid"
            assert password == "saved-password"
            return {
                "access_token": "new-token",
                "expires_in": 3600,
                "user": {"id": 99, "email": "other@example.invalid"},
            }

        def user_keys(self, token, **kwargs):
            raise AssertionError("must not use a mismatched identity")

    client = _WrongIdentityClient()
    service = Sub2APIService(client=client, store=store, database=db)
    with pytest.raises(Sub2APINotConnected, match="身份不匹配"):
        service.personal_keys(db.get_user(alice["id"]))
    assert client.created == []
    link = store.get_link(alice["id"])
    assert link["state"] == "active"
    assert link["upstream_user_id"] == 99
    assert store.read_link_password(alice["id"]) == "saved-password"


def test_service_setting_rejects_unknown_fields(env):
    admin = env["app"].test_client()
    _login(admin, "admin")
    resp = admin.put("/api/integrations/sub2api/admin/service", json={
        "base_url": NEW_ROOT, "admin_base_url": "http://evil/api/v1",
    })
    assert resp.status_code == 400
    assert env["store"].get_service_setting()["base_url"] == \
        DEFAULT_SERVICE_ROOT_URL
