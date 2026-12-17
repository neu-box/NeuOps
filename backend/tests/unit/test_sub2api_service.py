"""sub2api service: mapping, concurrency, conflicts, key isolation."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import pytest

from neuops.infra.migrations import migrate_database
from neuops.features.llm.client import (
    Sub2APIClient,
    Sub2APIConfig,
    Sub2APIError,
)
from neuops.infra.database import (
    Database,
    MIGRATIONS_PACKAGE,
    REQUIRED_COLUMNS,
    REQUIRED_INDEXES,
)
from neuops.features.llm.service import (
    DEFAULT_INITIAL_BALANCE,
    Sub2APIMappingConflict,
    Sub2APIService,
)
from neuops.features.llm.store import Sub2APIStore
from neuops.features.llm.usage import USAGE_ZONE, usage_dates, weekly_quota


class FakeClient:
    config = Sub2APIConfig(
        base_url="http://219.216.64.157:59070/api/v1", timeout=2)

    def __init__(self):
        self.created = []
        self.updated = []
        self.balance_updates = []
        self.calls = []
        self.next_id = 100
        self.conflict_emails = set()
        self.passwords = {}
        self.login_calls = []

    def admin_create_user(self, token, payload):
        assert token == "admin-token"
        self.created.append(dict(payload))
        email = payload["email"]
        if email in self.conflict_emails:
            raise Sub2APIError(
                "sub2api 返回 HTTP 409：already exists",
                status_code=409, upstream_message="already exists")
        self.next_id += 1
        uid = self.next_id
        self.passwords[email] = payload["password"]
        return {"id": uid, "email": email,
                "username": payload.get("username", ""), "status": "active"}

    def admin_list_users(self, token, *, page=1, page_size=20, search=""):
        if search:
            return {"items": [{"id": 55, "email": search}], "total": 1}
        return {"items": [], "total": 0}

    def admin_update_user(self, token, user_id, payload):
        self.updated.append((user_id, payload))
        return {"id": user_id, **payload}

    def admin_set_user_balance(self, token, user_id, balance):
        self.balance_updates.append((user_id, balance))
        return {"id": user_id, "balance": balance}

    def admin_list_groups(self, token):
        return {"items": [{"id": 2, "name": "team", "platform": "openai",
                           "status": "active"}]}

    def login(self, email, password):
        self.login_calls.append((email, password))
        upstream_id = 99 if email == "existing@example.invalid" else None
        if upstream_id:
            return {"access_token": "user-token", "expires_in": 3600,
                    "user": {"id": upstream_id, "email": email,
                             "username": "existing",
                             "role": "admin" if password == "admin-pass"
                             else "user"}}
        # Dedicated accounts are created by this fake above.
        matches = [
            item for item in self.created
            if item["email"] == email and item["password"] == password
        ]
        if not matches:
            raise Sub2APIError("login failed", status_code=401)
        created_index = self.created.index(matches[0])
        upstream_id = 100 + created_index + 1
        return {"access_token": "user-token", "expires_in": 3600,
                "user": {"id": upstream_id, "email": email,
                         "username": matches[0]["username"]}}

    def me(self, token):
        return {"id": 100, "email": "mapped@example.invalid",
                "status": "active", "balance": 3.5}

    def user_groups(self, token):
        return [{"id": 2, "name": "team", "platform": "openai"}]

    def user_keys(self, token, *, page=1, page_size=50):
        return {"items": [{"id": 7, "name": "laptop", "key": "sk-own"}],
                "total": 1}

    def user_create_key(self, token, payload):
        self.calls.append(("create_key", token, payload))
        return {"id": 8, "name": payload["name"], "key": "sk-created"}

    def user_delete_key(self, token, key_id):
        self.calls.append(("delete_key", token, key_id))
        return {"message": "deleted"}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret-for-sub2api")
    monkeypatch.delenv("NEUOPS_SUB2API_INITIAL_BALANCE", raising=False)
    database = tmp_path / "master.db"
    migrate_database(database, MIGRATIONS_PACKAGE, REQUIRED_COLUMNS,
                     REQUIRED_INDEXES)
    db = Database(str(database))
    Database._instance = db
    alice = db.create_user("alice", "pass1234", email="alice@example.invalid",
                            sub2api_enabled=True)
    bob = db.create_user("bob", "pass1234", email="bob@example.invalid",
                         sub2api_enabled=True)
    store = Sub2APIStore(db)
    store.save_service(
        base_url="http://219.216.64.157:59070/api/v1",
        admin_user_id=1,
        admin_email="admin@example.invalid",
        access_token="admin-token",
        refresh_token="refresh-token",
        token_expires_at=time.time() + 3600,
    )
    fake = FakeClient()
    service = Sub2APIService(client=fake, store=store, database=db)
    return {
        "db": db, "store": store, "fake": fake, "service": service,
        "alice": db.get_user(alice), "bob": db.get_user(bob),
    }


def test_lazy_provision_is_idempotent_under_concurrency(env):
    service, fake, alice = env["service"], env["fake"], env["alice"]

    with ThreadPoolExecutor(max_workers=8) as executor:
        links = list(executor.map(
            lambda _: service.ensure_user_link(alice), range(16)))

    assert len(fake.created) == 1
    assert len({link["upstream_user_id"] for link in links}) == 1
    assert fake.created[0]["email"] == "alice@example.invalid"
    assert fake.created[0]["balance"] == DEFAULT_INITIAL_BALANCE
    assert fake.passwords["alice@example.invalid"] == fake.created[0]["password"]
    # 专属账户随机密码不是 NeuOps 密码。
    assert fake.created[0]["password"] != "pass1234"

    stored = env["store"].get_link(alice["id"])
    assert stored["state"] == "active"
    assert "password_enc" in stored and stored["password_enc"]


@pytest.mark.parametrize("amount", ["0", "123.45"])
def test_initial_balance_is_configurable_and_only_applied_on_creation(env, monkeypatch, amount):
    monkeypatch.setenv("NEUOPS_SUB2API_INITIAL_BALANCE", amount)
    service, fake, alice = env["service"], env["fake"], env["alice"]
    link = service.ensure_user_link(alice)
    assert fake.created[0]["balance"] == float(amount)
    monkeypatch.setenv("NEUOPS_SUB2API_INITIAL_BALANCE", "999999999")
    assert service.ensure_user_link(alice)["upstream_user_id"] == link["upstream_user_id"]
    assert len(fake.created) == 1
    assert fake.updated == []


@pytest.mark.parametrize("amount", ["", "-1", "NaN", "Infinity", "1e1000", "1000000000000", "invalid"])
def test_invalid_initial_balance_fails_before_provisioning(env, monkeypatch, amount):
    monkeypatch.setenv("NEUOPS_SUB2API_INITIAL_BALANCE", amount)
    with pytest.raises(ValueError, match="INITIAL_BALANCE"):
        env["service"].ensure_user_link(env["alice"])
    assert env["fake"].created == []
    assert env["store"].get_link(env["alice"]["id"]) is None


def test_balance_update_uses_explicit_set_when_general_update_ignores_it(env):
    fake, service = env["fake"], env["service"]
    fake.admin_update_user = lambda token, uid, payload: {"id": uid, "balance": 0}
    assert service.admin_update_user(2, {"balance": 999999999})["balance"] == 999999999
    assert fake.balance_updates == [(2, 999999999)]
    fake.admin_set_user_balance = lambda token, uid, balance: {"id": uid, "balance": 0}
    with pytest.raises(Sub2APIError, match="未保存"):
        service.admin_update_user(2, {"balance": 999999999})


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "-1"])
def test_balance_update_rejects_invalid_values_before_upstream(env, amount):
    with pytest.raises(ValueError, match="非负有限"):
        env["service"].admin_update_user(2, {"balance": amount})
    assert env["fake"].updated == []
    assert env["fake"].balance_updates == []


def test_access_revocation_blocks_before_upstream_and_keeps_mapping(env):
    service, fake, alice, db = (
        env["service"], env["fake"], env["alice"], env["db"])
    service.ensure_user_link(alice)
    db.set_user_sub2api_enabled(alice["id"], False)
    alice = db.get_user(alice["id"])

    with pytest.raises(PermissionError, match="准入"):
        service.ensure_user_link(alice)
    assert len(fake.created) == 1
    assert env["store"].get_link(alice["id"])["state"] == "active"


def test_email_conflict_is_explicit_then_admin_can_provision_new(env):
    service, fake, alice = env["service"], env["fake"], env["alice"]
    fake.conflict_emails.add("alice@example.invalid")

    with pytest.raises(Sub2APIMappingConflict) as error:
        service.ensure_user_link(alice)
    assert error.value.upstream_user_id == 55
    link = env["store"].get_link(alice["id"])
    assert link["state"] == "conflict"
    assert link["password_enc"] is None

    resolved = service.admin_resolve_conflict(alice["id"])
    assert resolved["state"] == "active"
    assert resolved["upstream_email"].startswith("neuops+")


def test_admin_bind_existing_never_changes_password(env):
    service, fake = env["service"], env["fake"]
    alice = env["alice"]
    mapping = service.admin_bind_existing(
        local_user_id=alice["id"], upstream_user_id=99,
        email="existing@example.invalid", password="existing-pass",
    )
    assert mapping["state"] == "active"
    assert mapping["upstream_user_id"] == 99
    assert ("existing@example.invalid", "existing-pass") in fake.login_calls
    # 没有调用任何上游更新/改密接口。
    assert fake.updated == []


def test_admin_bind_refuses_upstream_admin_account(env):
    service = env["service"]
    with pytest.raises(PermissionError, match="管理员"):
        service.admin_bind_existing(
            local_user_id=env["alice"]["id"], upstream_user_id=99,
            email="existing@example.invalid", password="admin-pass",
        )


def test_personal_keys_use_own_dedicated_token_and_no_service_token(env):
    service, fake, alice = env["service"], env["fake"], env["alice"]
    account = service.personal_account(alice)
    assert account["account"]["id"] == 100
    assert account["groups"][0]["name"] == "team"

    keys = service.personal_keys(alice)
    assert keys["keys"][0]["id"] == 7
    created = service.personal_create_key(alice, {"name": "new", "group_id": 2})
    assert created["key"]["key"] == "sk-created"
    service.personal_delete_key(alice, 8)

    assert fake.login_calls
    assert all(token == "user-token" for _, token, _ in fake.calls
               if isinstance(_, str) and _ == "create_key")
    assert fake.created[0]["password"] not in str(account)
    assert "admin-token" not in str(keys)
    assert "admin-token" not in str(account)


def test_weekly_quota_filters_groups_and_never_forwards_account_info(env):
    service, fake, alice = env["service"], env["fake"], env["alice"]
    now = datetime.now(USAGE_ZONE).replace(microsecond=0)
    updated = (now - timedelta(minutes=3)).isoformat()
    reset = (now + timedelta(days=4)).isoformat()
    account = {
        "type": "oauth", "platform": "openai", "status": "active",
        "group_ids": [2, 4], "id": 31, "name": "private", "credentials": {"key": "secret"},
        "extra": {"codex_7d_used_percent": 71, "codex_7d_reset_at": reset,
                  "codex_usage_updated_at": updated, "codex_5h_used_percent": 95},
    }

    def accounts(token):
        assert token == "admin-token"
        return [account, {**account, "group_ids": [4]}, {**account, "status": "disabled"},
                {**account, "type": "apikey"}, {**account, "platform": "other"}]

    fake.admin_codex_accounts = accounts
    fake.admin_list_groups = lambda token: {"items": [
        {"id": 2, "platform": "openai"}, {"id": 4, "platform": "openai"}]}
    expected = {"group_ids": [2], "remaining_percent": 29, "reset_at": reset, "updated_at": updated}
    assert service.personal_weekly_quota(alice) == {"windows": [expected]}
    assert service.admin_weekly_quota() == {"windows": [
        {**expected, "group_ids": [2, 4]}, {**expected, "group_ids": [4]},
    ]}
    fake.user_groups = lambda token: []
    assert service.personal_weekly_quota(alice) == {"windows": []}


@pytest.mark.parametrize("fields, remaining", [
    ({"codex_7d_used_percent": 0}, 100),
    ({"codex_7d_used_percent": 105}, 0),
    ({"codex_7d_used_percent": 71.5}, 28.5),
    ({"codex_7d_used_percent": None}, None),
    ({"codex_7d_used_percent": float("nan")}, None),
    ({"codex_7d_reset_at": "invalid"}, None),
    ({"codex_7d_reset_at": "2026-12-13T21:34:09+08:00"}, None),
    ({"codex_7d_reset_at": "2026-12-17T07:50:00Z"}, None),
    ({"codex_7d_window_minutes": 300}, None),
    ({"codex_7d_reset_at": None, "codex_7d_reset_after_seconds": 411095}, 29),
])
def test_weekly_quota_windows(fields, remaining):
    now = datetime.fromisoformat("2026-12-17T15:50:00+08:00")
    extra = {"codex_7d_used_percent": 71, "codex_7d_reset_at": "2026-12-22T09:57:28+08:00",
             "codex_usage_updated_at": "2026-12-17T15:45:53+08:00", **fields}
    account = {"platform": "openai", "type": "oauth", "status": "active",
               "group_ids": [4], "extra": extra}
    window, = weekly_quota([account], {4}, now)
    assert window["remaining_percent"] == remaining
    assert window["reset_at"] == (None if remaining is None else "2026-12-22T09:57:28+08:00")


def test_usage_ranges_and_aggregate_whitelist(env):
    assert usage_dates(7, date(2027, 1, 1)) == {
        "start_date": "2026-12-26", "end_date": "2027-01-01",
        "timezone": "Asia/Shanghai",
    }
    calls = []

    def stats(token, *, dates, pool=False, admin_user_id=None):
        assert admin_user_id is None
        assert token == ("admin-token" if pool else "user-token")
        calls.append((pool, dates))
        return {"total_tokens": 400 if pool else 20, "total_actual_cost": 0,
                "total_requests": 5, "total_account_cost": 60,
                "endpoints": [{"token": "not-public"}]}

    env["fake"].usage_stats = stats
    periods = env["service"].personal_usage_summary(env["alice"])["periods"]
    assert [p["days"] for p in periods] == [1, 7]
    for p in periods:
        dates = {k: p[k] for k in ("start_date", "end_date", "timezone")}
        assert (False, dates) in calls and (True, dates) in calls
        assert date.fromisoformat(p["end_date"]) - date.fromisoformat(p["start_date"]) == timedelta(days=p["days"] - 1)
        assert p["personal"] == {"total_requests": 5, "total_tokens": 20, "total_actual_cost": 0}
        assert p["pool"] == {**p["personal"], "total_tokens": 400}


def test_personal_usage_works_without_admin_or_one_period(env):
    service, fake, alice = env["service"], env["fake"], env["alice"]
    service.ensure_user_link(alice)
    service.disconnect_admin()

    def stats(token, *, dates, pool=False, admin_user_id=None):
        assert admin_user_id is None
        assert not pool
        if dates["start_date"] == dates["end_date"]:
            raise Sub2APIError("unavailable")
        return {"total_tokens": 0, "total_cost": 13}

    fake.usage_stats = stats
    today, week = service.personal_usage_summary(alice)["periods"]
    assert today["personal"] is None
    assert week["personal"]["total_tokens"] == 0
    assert week["personal"]["total_actual_cost"] is None
    assert week["pool"] is None


def test_usage_history_is_personal_and_never_forwards_raw_records(env):
    service, fake, alice = env["service"], env["fake"], env["alice"]
    row = {"id": 17, "user_id": 101, "model": "test-model", "actual_cost": 0.01,
           "api_key": {"key": "secret"}, "ip_address": "secret", "prompt": "secret",
           "duration_ms": 1500, "input_tokens": 23, "output_tokens": 11,
           "cache_read_tokens": {"key": "secret"}}

    def history(token, *, dates, page, page_size):
        assert token == "user-token"
        assert dates == usage_dates(30)
        assert (page, page_size) == (2, 20)
        return {"items": [row], "total": 21, "internal": "secret"}

    fake.user_usage = history
    for days, page in [(0, 1), (2, 1), (7, 0), (7, 100_001)]:
        with pytest.raises(ValueError):
            service.personal_usage(alice, days=days, page=page)
    assert not fake.created
    data = service.personal_usage(alice, days=30, page=2)
    assert data["items"][0]["model"] == "test-model"
    assert data["items"][0]["actual_cost"] == 0.01
    assert data["total"] == 21
    assert "secret" not in str(data)
    row["user_id"] = 102
    with pytest.raises(Sub2APIError, match="暂不可用"):
        service.personal_usage(alice, days=30, page=2)


def test_admin_usage_is_read_only_scoped_and_sanitized(env):
    service, fake = env["service"], env["fake"]
    calls = []

    def stats(token, *, dates, pool=False, admin_user_id=None):
        assert token == "admin-token"
        assert admin_user_id == (None if pool else 47)
        calls.append((pool, dates))
        return {"total_requests": 100 if pool else 23, "endpoints": ["secret"]}

    row = {"id": 44, "user_id": 47, "api_key_id": 11,
           "api_key": {"name": "laptop", "key": "secret"},
           "user": {"email": "secret"}, "account": {"name": "secret"},
           "ip_address": "secret", "response": "secret", "prompt": "secret"}

    def history(token, user_id, *, dates, page, page_size):
        assert token == "admin-token" and user_id == 47
        assert dates == usage_dates(1)
        assert (page, page_size) == (3, 20)
        return {"items": [row], "total": 41, "extra": "secret"}

    fake.usage_stats, fake.admin_usage = stats, history
    for invalid in (0, -1, 2**63, None):
        with pytest.raises(ValueError):
            service.admin_usage_summary(invalid)
        with pytest.raises(ValueError):
            service.admin_usage(invalid, days=1, page=3)
    assert not calls
    periods = service.admin_usage_summary(47)["periods"]
    assert len(periods) == 2 and len(calls) == 4
    for period in periods:
        assert period["personal"]["total_requests"] == 23
        assert period["pool"]["total_requests"] == 100
    data = service.admin_usage(47, days=1, page=3)
    assert data["items"][0]["key_name"] == "laptop"
    assert "secret" not in str((periods, data))
    row["user_id"] = 48
    with pytest.raises(Sub2APIError, match="暂不可用"):
        service.admin_usage(47, days=1, page=3)
    assert not fake.login_calls and not fake.created


def test_admin_list_users_includes_mapping_but_not_password(env):
    service, fake, alice = env["service"], env["fake"], env["alice"]
    link = service.ensure_user_link(alice)
    fake.admin_list_users = lambda token, **kwargs: {
        "items": [{"id": link["upstream_user_id"],
                   "email": link["upstream_email"], "status": "active"}],
        "total": 1,
    }
    data = service.admin_list_users()
    assert data["items"][0]["mapping"]["local_user_id"] == alice["id"]
    assert "password_enc" not in str(data)
    assert fake.created[0]["password"] not in str(data)


def test_service_tokens_and_generated_passwords_are_encrypted_at_rest(env):
    service, fake, alice, db = (
        env["service"], env["fake"], env["alice"], env["db"])
    service.ensure_user_link(alice)
    with db.connection() as conn:
        link = conn.execute(
            "SELECT password_enc FROM sub2api_user_links "
            "WHERE local_user_id=?", (alice["id"],)
        ).fetchone()
        cred = conn.execute(
            "SELECT access_token_enc, refresh_token_enc "
            "FROM sub2api_service_credentials WHERE id='default'"
        ).fetchone()
    assert link["password_enc"]
    assert link["password_enc"] != fake.created[0]["password"]
    assert fake.created[0]["password"] not in link["password_enc"]
    assert cred["access_token_enc"] != "admin-token"
    assert "admin-token" not in cred["access_token_enc"]
    assert "refresh-token" not in str(cred["refresh_token_enc"])
