"""Business integration with sub2api's public management/user API.

The verified upstream contract has administrator user management and personal
API-key management, but no SSO/impersonation or admin-create-key-for-user API.
Consequently:

* NeuOps admins connect once with an upstream admin login; access/refresh
  tokens are encrypted in ``sub2api_service_credentials``.
* Each eligible NeuOps user is lazily mapped to a *dedicated* upstream user.
  That account gets a random strong password, encrypted in
  ``sub2api_user_links`` and used only by the backend to obtain a user token
  for personal key operations.
* Existing upstream accounts are never adopted by email/name and their
  passwords are never changed. A collision is recorded as ``conflict`` and the
  administrator must explicitly create a dedicated account or bind an existing
  account with its current password.
"""

from __future__ import annotations

import secrets
import math
import threading
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from neuops.config import env_text
from neuops.features.llm.client import (
    Sub2APIClient,
    Sub2APIConfig,
    Sub2APIConfigError,
    Sub2APIError,
)
from neuops.infra.database import Database
from neuops.features.llm.store import (
    Sub2APIStore,
    Sub2APIStoreError,
    admin_api_url,
    normalize_service_root_url,
    public_model_api_url,
)
from neuops.features.llm.usage import (
    PAGE_SIZE, USAGE_ZONE, usage_dates, usage_page, usage_page_dates,
    usage_totals, validate_usage_user_id, weekly_quota,
)

_USER_LOCKS: dict[str, threading.Lock] = {}
_USER_LOCKS_GUARD = threading.Lock()
_SERVICE_LOCK = threading.Lock()
_USER_TOKEN_CACHE: dict[str, tuple[str, float]] = {}
_USER_TOKEN_GUARD = threading.Lock()
DEFAULT_INITIAL_BALANCE = 999_999_999


def _initial_balance() -> float:
    """Finite initial credit for newly provisioned dedicated accounts only."""
    raw = env_text("NEUOPS_SUB2API_INITIAL_BALANCE", str(DEFAULT_INITIAL_BALANCE))
    message = "NEUOPS_SUB2API_INITIAL_BALANCE 必须是 0 到 999999999999 之间的有限数值"
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(message) from exc
    # Stay within sub2api's decimal(20,8) storage; JSON has no infinity value.
    if not value.is_finite() or value < 0 or value > Decimal("999999999999"):
        raise ValueError(message)
    return float(value)


class Sub2APINotConnected(Sub2APIError):
    def __init__(self, message: str = "管理员尚未连接 sub2api"):
        super().__init__(message, status_code=503)


class Sub2APIMappingConflict(Sub2APIError):
    def __init__(self, local_user_id: str, upstream_user_id: int | None,
                 detail: str):
        super().__init__(
            "该 NeuOps 用户对应的上游邮箱已存在，需管理员显式处理映射",
            status_code=409,
            upstream_message=detail,
        )
        self.local_user_id = local_user_id
        self.upstream_user_id = upstream_user_id


def _user_lock(local_user_id: str) -> threading.Lock:
    with _USER_LOCKS_GUARD:
        return _USER_LOCKS.setdefault(local_user_id, threading.Lock())


def _public_upstream_user(user: dict[str, Any]) -> dict[str, Any]:
    fields = (
        "id", "email", "username", "role", "status", "balance",
        "frozen_balance", "concurrency", "rpm_limit", "allowed_groups",
        "created_at", "updated_at", "last_active_at",
    )
    return {key: user.get(key) for key in fields if key in user}


def _public_group(group: dict[str, Any]) -> dict[str, Any]:
    fields = (
        "id", "name", "description", "platform", "status",
        "rate_multiplier", "is_exclusive",
    )
    return {key: group.get(key) for key in fields if key in group}


def _public_key(key: dict[str, Any]) -> dict[str, Any]:
    fields = (
        "id", "name", "key", "group_id", "status", "quota", "quota_used",
        "expires_at", "created_at", "updated_at", "last_used_at",
        "rate_limit_5h", "rate_limit_1d", "rate_limit_7d",
        "usage_5h", "usage_1d", "usage_7d",
    )
    return {field: key.get(field) for field in fields if field in key}


class Sub2APIService:
    def __init__(
        self,
        client: Sub2APIClient | None = None,
        store: Sub2APIStore | None = None,
        database: Database | None = None,
    ):
        self.store = store or Sub2APIStore(database)
        self.database = database or Database.get_instance()
        if client is None:
            base = Sub2APIConfig.from_env()
            root = self.store.get_service_setting()["base_url"]
            client = Sub2APIClient(Sub2APIConfig(
                base_url=admin_api_url(root), timeout=base.timeout))
        self.client = client

    # ── single service URL setting ────────────────────────────

    def service_settings(self) -> dict[str, Any]:
        setting = self.store.get_service_setting()
        root = setting["base_url"]
        return {
            **setting,
            "admin_base_url": admin_api_url(root),
            "public_base_url": public_model_api_url(root),
        }

    def update_service_url(self, base_url: str) -> dict[str, Any]:
        """Persist one root URL and invalidate tokens bound to the old URL.

        Existing active mappings and encrypted dedicated-account passwords are
        retained.  Later personal requests log in again at the new address and
        verify the returned upstream id/email before reusing a mapping; a
        mismatch is rejected without creating/changing upstream accounts.
        """
        root = normalize_service_root_url(base_url)
        with _SERVICE_LOCK:
            old_admin = self.client.config.base_url.rstrip("/")
            new_admin = admin_api_url(root)
            changed = new_admin != old_admin
            # Settings + old admin token removal are one DB transaction.
            saved = self.store.save_service_setting(
                root, clear_service_tokens=changed)
            if changed:
                with _USER_TOKEN_GUARD:
                    _USER_TOKEN_CACHE.clear()
                self.client = Sub2APIClient(Sub2APIConfig(
                    base_url=new_admin, timeout=self.client.config.timeout))
            result = {
                **self.service_settings(),
                "changed": changed,
            }
            assert saved["base_url"] == result["base_url"]
            return result

    # ── service connection ────────────────────────────────────

    def connection_status(self) -> dict[str, Any]:
        try:
            row = self.store.get_service()
        except Sub2APIStoreError as exc:
            return {
                "connected": False, "base_url": self.client.config.safe_base_url,
                "admin_email": "", "error": str(exc),
            }
        if not row:
            return {
                "connected": False,
                "base_url": self.client.config.safe_base_url,
                "admin_email": "",
                "expires_at": None,
                "error": "",
            }
        current = self.client.config.base_url.rstrip("/")
        if str(row.get("base_url") or "").rstrip("/") != current:
            return {
                "connected": False,
                "base_url": self.client.config.safe_base_url,
                "admin_email": "",
                "expires_at": row.get("token_expires_at"),
                "error": "服务地址已变更，保存的旧连接凭据不可复用，请重新连接",
            }
        return {
            "connected": True,
            "base_url": row.get("base_url") or "",
            "admin_email": row.get("admin_email") or "",
            "admin_user_id": row.get("admin_user_id"),
            "expires_at": row.get("token_expires_at"),
            "updated_at": row.get("updated_at"),
            "error": "",
        }

    def connect_admin(self, email: str, password: str) -> dict[str, Any]:
        email = (email or "").strip().lower()
        if not email or not password:
            raise ValueError("sub2api 管理员邮箱和密码不能为空")
        data = self.client.login(email, password)
        user = data.get("user") or {}
        if user.get("role") != "admin":
            raise PermissionError("仅允许连接 sub2api 管理员账号")
        self._save_login(email, data, user)
        return self.connection_status()

    def disconnect_admin(self) -> None:
        self.store.clear_service()
        with _USER_TOKEN_GUARD:
            _USER_TOKEN_CACHE.clear()

    def _save_login(self, email: str, data: dict[str, Any],
                    user: dict[str, Any]) -> None:
        expires_in = int(data.get("expires_in") or 3600)
        self.store.save_service(
            base_url=self.client.config.base_url,
            admin_user_id=user.get("id"),
            admin_email=email,
            access_token=str(data.get("access_token") or ""),
            refresh_token=str(data.get("refresh_token") or ""),
            token_expires_at=time.time() + max(60, expires_in),
        )

    def _service_tokens(self) -> dict[str, Any]:
        row = self.store.get_service()
        if row:
            with _SERVICE_LOCK:
                row = self.store.get_service()
                tokens = self.store.read_service_tokens() if row else None
                if tokens and str(tokens.get("base_url") or "").rstrip("/") != \
                        self.client.config.base_url.rstrip("/"):
                    # Do not delete here: a concurrent save may already have
                    # written a fresh token for the new address.
                    raise Sub2APINotConnected(
                        "sub2api 服务地址已变更，请重新连接")
                if tokens and float(tokens.get("token_expires_at") or 0) > \
                        time.time() + 30:
                    return tokens
                if tokens and tokens.get("refresh_token"):
                    try:
                        refreshed = self.client.refresh(
                            tokens["refresh_token"])
                    except Sub2APIError as exc:
                        raise Sub2APINotConnected(
                            "sub2api 管理员连接已过期，请重新连接"
                        ) from exc
                    user = refreshed.get("user") or {}
                    self._save_login(
                        tokens.get("admin_email") or "", refreshed, {
                            **user,
                            "id": user.get("id") or tokens.get("admin_user_id"),
                        },
                    )
                    saved = self.store.read_service_tokens()
                    if saved:
                        return saved
                raise Sub2APINotConnected(
                    "sub2api 管理员连接已过期，请重新连接"
                )

        # Deployment convenience: an explicitly configured admin login can
        # bootstrap the encrypted session without hand-editing tokens.
        email = env_text("NEUOPS_SUB2API_ADMIN_EMAIL").strip().lower()
        password = env_text("NEUOPS_SUB2API_ADMIN_PASSWORD")
        if email and password:
            data = self.client.login(email, password)
            user = data.get("user") or {}
            if user.get("role") != "admin":
                raise PermissionError("配置的 sub2api 账号不是管理员")
            with _SERVICE_LOCK:
                self._save_login(email, data, user)
                saved = self.store.read_service_tokens()
            if saved:
                return saved
        raise Sub2APINotConnected()

    def admin_token(self) -> str:
        return str(self._service_tokens()["access_token"])

    # ── admin-facing user/group operations ────────────────────

    def admin_list_users(
        self, *, page: int = 1, page_size: int = 20, search: str = "",
    ) -> dict[str, Any]:
        token = self.admin_token()
        data = self.client.admin_list_users(
            token, page=max(1, page), page_size=min(100, max(1, page_size)),
            search=(search or "").strip(),
        )
        links = self.store.list_links()
        by_upstream = {
            link["upstream_user_id"]: link for link in links
            if link.get("upstream_user_id") is not None
        }
        items = []
        for upstream in data.get("items", []):
            item = _public_upstream_user(upstream)
            link = by_upstream.get(upstream.get("id"))
            item["mapping"] = self._safe_link(link) if link else None
            items.append(item)
        return {
            "items": items,
            "total": data.get("total", len(items)),
            "page": data.get("page", page),
            "page_size": data.get("page_size", page_size),
        }

    def admin_list_links(self) -> list[dict[str, Any]]:
        links = []
        for link in self.store.list_links():
            local = self.database.get_user(link["local_user_id"]) or {}
            links.append({
                **self._safe_link(link),
                "local_username": local.get("username") or "",
                "local_email": local.get("email") or "",
                "local_active": bool(local.get("is_active", 0)),
                "local_sub2api_enabled": bool(
                    local.get("sub2api_enabled", 0)),
            })
        return links

    def admin_usage_summary(self, user_id: int) -> dict:
        validate_usage_user_id(user_id)
        return self._usage_summary(self.admin_token(), admin_user_id=user_id)

    def admin_usage(self, user_id: int, *, days: int, page: int) -> dict:
        validate_usage_user_id(user_id)
        dates = usage_page_dates(days, page)
        token = self.admin_token()
        try:
            data = self.client.admin_usage(
                token, user_id, dates=dates, page=page, page_size=PAGE_SIZE)
            return usage_page(data, user_id, page)
        except Sub2APIError as exc:
            raise Sub2APIError("用户调用记录暂不可用，请稍后重试") from exc

    def admin_update_user(self, user_id: int,
                          payload: dict[str, Any]) -> dict[str, Any]:
        allowed: dict[str, Any] = {}
        if "status" in payload:
            status = str(payload["status"])
            if status not in {"active", "disabled"}:
                raise ValueError("status 只能是 active/disabled")
            allowed["status"] = status
        if "balance" in payload:
            balance = float(payload["balance"])
            if not math.isfinite(balance) or balance < 0:
                raise ValueError("balance 必须是非负有限数值")
            allowed["balance"] = balance
        if "allowed_groups" in payload:
            groups = payload["allowed_groups"] or []
            if not isinstance(groups, list) or any(
                    not isinstance(value, int) for value in groups):
                raise ValueError("allowed_groups 必须是整数数组")
            allowed["allowed_groups"] = groups
        if not allowed:
            raise ValueError("没有可更新的字段")
        data = self.client.admin_update_user(
            self.admin_token(), int(user_id), allowed)
        if "balance" in allowed and data.get("balance") != allowed["balance"]:
            # Some upstream releases ignore balance in the general user PUT.
            # Use the explicit set operation; never add credit again on retry.
            data = self.client.admin_set_user_balance(
                self.admin_token(), int(user_id), allowed["balance"])
            if data.get("balance") != allowed["balance"]:
                raise Sub2APIError("sub2api 未保存请求的账户余额，请检查上游余额设置")
        return _public_upstream_user(data)

    def admin_list_groups(self) -> list[dict[str, Any]]:
        data = self.client.admin_list_groups(self.admin_token())
        return [_public_group(item) for item in data.get("items", [])]

    def admin_weekly_quota(self) -> dict:
        return self._weekly_quota(self.admin_list_groups())

    def admin_delete_link(self, local_user_id: str) -> None:
        if not self.store.delete_link(local_user_id):
            raise LookupError("映射不存在")

    def admin_bind_existing(
        self, *, local_user_id: str, upstream_user_id: int,
        email: str, password: str,
    ) -> dict[str, Any]:
        """Explicitly bind an existing upstream account without modifying it."""
        local = self.database.get_user(local_user_id)
        if not local:
            raise LookupError("NeuOps 用户不存在")
        if not email or not password:
            raise ValueError("绑定现有账户需要上游邮箱和当前密码")
        data = self.client.login(email.strip().lower(), password)
        upstream = data.get("user") or {}
        if int(upstream.get("id") or 0) != int(upstream_user_id):
            raise ValueError("上游账号 ID 与登录结果不一致")
        if upstream.get("role") == "admin":
            raise PermissionError("不能把上游管理员账号绑定为普通用户映射")
        for other in self.store.list_links():
            if other.get("upstream_user_id") == int(upstream_user_id) and \
                    other.get("local_user_id") != local_user_id:
                raise ValueError("该上游账号已绑定其他 NeuOps 用户")
        self.store.save_link(
            local_user_id=local_user_id,
            upstream_user_id=int(upstream_user_id),
            upstream_email=str(upstream.get("email") or email).lower(),
            upstream_username=str(upstream.get("username") or ""),
            password=password,
            state="active",
        )
        return self._safe_link(self.store.get_link(local_user_id))

    def admin_resolve_conflict(self, local_user_id: str) -> dict[str, Any]:
        """Create a dedicated new upstream account for a conflict mapping."""
        local = self.database.get_user(local_user_id)
        if not local:
            raise LookupError("NeuOps 用户不存在")
        existing = self.store.get_link(local_user_id)
        if existing and existing.get("state") == "active":
            raise ValueError("该映射已开通，无需冲突处理")
        link = self.ensure_user_link(
            local, force_new=True, enforce_enabled=False)
        return self._safe_link(link)

    # ── lazy mapping ──────────────────────────────────────────

    def ensure_user_link(
        self, local_user: dict[str, Any], *, force_new: bool = False,
        enforce_enabled: bool = True,
    ) -> dict[str, Any]:
        if enforce_enabled and not local_user.get("sub2api_enabled"):
            raise PermissionError("该账号尚未获得模型服务准入")
        local_user_id = str(local_user.get("id") or "")
        if not local_user_id:
            raise ValueError("本地用户 ID 缺失")
        with _user_lock(local_user_id):
            link = self.store.get_link(local_user_id)
            if link and link.get("state") == "active" and not force_new:
                return link
            if link and link.get("state") == "conflict" and not force_new:
                raise Sub2APIMappingConflict(
                    local_user_id, link.get("upstream_user_id"),
                    link.get("conflict_detail") or "",
                )

            email = self._upstream_email(local_user, force_new=force_new)
            username = str(local_user.get("username") or "").strip()
            balance = _initial_balance()
            password = secrets.token_urlsafe(32)
            token = self.admin_token()
            try:
                upstream = self.client.admin_create_user(token, {
                    "email": email,
                    "password": password,
                    "username": username,
                    "role": "user",
                    "balance": balance,
                })
            except Sub2APIError as exc:
                if exc.status_code not in {400, 409}:
                    raise
                conflict_id, detail = self._find_conflict(
                    token, email, exc)
                self.store.save_link(
                    local_user_id=local_user_id,
                    upstream_user_id=conflict_id,
                    upstream_email=email,
                    upstream_username=username,
                    password=None,
                    state="conflict",
                    conflict_detail=detail,
                )
                raise Sub2APIMappingConflict(
                    local_user_id, conflict_id, detail) from exc

            upstream_id = upstream.get("id")
            if not upstream_id:
                raise Sub2APIError("sub2api 创建用户响应缺少 ID")
            self.store.save_link(
                local_user_id=local_user_id,
                upstream_user_id=int(upstream_id),
                upstream_email=str(upstream.get("email") or email),
                upstream_username=str(
                    upstream.get("username") or username),
                password=password,
                state="active",
            )
            return self.store.get_link(local_user_id) or {}

    def _upstream_email(self, local_user: dict[str, Any],
                        *, force_new: bool) -> str:
        if force_new or not local_user.get("email"):
            suffix = secrets.token_hex(6) if force_new else ""
            local_id = str(local_user.get("id") or "user")
            return f"neuops+{local_id}{suffix}@neuops.local"
        return str(local_user["email"]).strip().lower()

    def _find_conflict(
        self, token: str, email: str, exc: Sub2APIError,
    ) -> tuple[int | None, str]:
        try:
            found = self.client.admin_list_users(
                token, page=1, page_size=50, search=email)
            for item in found.get("items", []):
                if str(item.get("email") or "").lower() == email.lower():
                    return int(item["id"]), "上游已存在同邮箱账户"
        except Sub2APIError:
            pass
        return None, (exc.upstream_message or "上游账号创建冲突")[:300]

    def _safe_link(self, link: dict[str, Any] | None) -> dict[str, Any]:
        if not link:
            return {}
        return {
            key: link.get(key) for key in (
                "local_user_id", "upstream_user_id", "upstream_email",
                "upstream_username", "state", "conflict_detail",
                "created_at", "updated_at",
            )
        }

    # ── personal user operations ─────────────────────────────

    def personal_account(self, local_user: dict[str, Any]) -> dict[str, Any]:
        link = self.ensure_user_link(local_user)
        token = self._user_token(local_user, link)
        profile = self.client.me(token)
        groups = self.client.user_groups(token)
        return {
            "account": _public_upstream_user(profile),
            "mapping": self._safe_link(link),
            "groups": [_public_group(group) for group in groups],
        }

    def personal_keys(self, local_user: dict[str, Any]) -> dict[str, Any]:
        link = self.ensure_user_link(local_user)
        data = self.client.user_keys(
            self._user_token(local_user, link), page=1, page_size=100)
        return {
            "keys": [_public_key(item) for item in data.get("items", [])],
            "total": data.get("total", 0),
            "mapping": self._safe_link(link),
        }

    def personal_usage_summary(self, local_user: dict[str, Any]) -> dict:
        link = self.ensure_user_link(local_user)
        return self._usage_summary(self._user_token(local_user, link))

    def personal_weekly_quota(self, local_user: dict[str, Any]) -> dict:
        link = self.ensure_user_link(local_user)
        # Derive the scope from the user's own session, never from a client filter.
        groups = self.client.user_groups(self._user_token(local_user, link))
        return self._weekly_quota(groups)

    def _weekly_quota(self, groups: list[dict]) -> dict:
        ids = {g["id"] for g in groups if type(g.get("id")) is int
               and g.get("platform") == "openai" and g.get("status", "active") == "active"}
        if not ids:
            return {"windows": []}
        accounts = self.client.admin_codex_accounts(self.admin_token())
        return {"windows": weekly_quota(accounts, ids, datetime.now(USAGE_ZONE))}

    def _usage_summary(self, token: str, *, admin_user_id: int | None = None) -> dict:
        today = datetime.now(USAGE_ZONE).date()
        periods = []
        admin = token if admin_user_id is not None else None
        for days in (1, 7):
            dates = usage_dates(days, today)
            period = {"days": days, **dates, "personal": None, "pool": None}
            periods.append(period)
            try:
                data = self.client.usage_stats(token, dates=dates, admin_user_id=admin_user_id)
                period["personal"] = usage_totals(data)
            except Sub2APIError:
                continue

            # The denominator is always site-wide, even in the admin drawer.
            # Losing the admin connection must not hide personal statistics.
            if admin is None:
                try:
                    admin = self.admin_token()
                except (Sub2APIError, Sub2APIStoreError, PermissionError):
                    admin = ""
            if not admin:
                continue
            try:
                period["pool"] = usage_totals(
                    self.client.usage_stats(admin, dates=dates, pool=True))
            except Sub2APIError:
                pass
        return {"periods": periods}

    def personal_usage(self, local_user: dict[str, Any], *, days: int, page: int) -> dict:
        dates = usage_page_dates(days, page)
        link = self.ensure_user_link(local_user)
        token = self._user_token(local_user, link)
        try:
            data = self.client.user_usage(token, dates=dates, page=page, page_size=PAGE_SIZE)
            return usage_page(data, int(link["upstream_user_id"]), page)
        except Sub2APIError as exc:
            # An upstream 401 must not invalidate the user's NeuOps session.
            raise Sub2APIError("个人调用记录暂不可用，请稍后重试") from exc

    def personal_create_key(
        self, local_user: dict[str, Any], payload: dict[str, Any],
    ) -> dict[str, Any]:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("密钥名称不能为空")
        body: dict[str, Any] = {"name": name[:100]}
        group_id = payload.get("group_id")
        if group_id in ("", None):
            body["group_id"] = None
        else:
            body["group_id"] = int(group_id)
        link = self.ensure_user_link(local_user)
        key = self.client.user_create_key(
            self._user_token(local_user, link), body)
        return {"key": _public_key(key)}

    def personal_delete_key(
        self, local_user: dict[str, Any], key_id: int,
    ) -> dict[str, Any]:
        link = self.ensure_user_link(local_user)
        return self.client.user_delete_key(
            self._user_token(local_user, link), int(key_id))

    def personal_key_for_deploy(
        self, local_user: dict[str, Any], key_id: int,
    ) -> dict[str, Any]:
        """Resolve a key through the current user's own upstream token.

        The browser-supplied key value/id is never trusted.  Upstream GET
        ``/keys/:id`` already scopes by token subject; we additionally check
        the returned owner and status before the key can enter ``target.env``.
        """
        try:
            wanted = int(key_id)
        except (TypeError, ValueError) as exc:
            raise ValueError("key_id 必须是正整数") from exc
        if wanted <= 0:
            raise ValueError("key_id 必须是正整数")
        link = self.ensure_user_link(local_user)
        key = self.client.user_get_key(
            self._user_token(local_user, link), wanted)
        if int(key.get("id") or 0) != wanted:
            raise LookupError("密钥不存在或不属于当前用户")
        owner = key.get("user_id")
        if owner is not None and int(owner) != int(link["upstream_user_id"]):
            raise PermissionError("密钥不属于当前用户，已拒绝部署")
        status = str(key.get("status") or "").lower()
        if status and status != "active":
            raise PermissionError("所选密钥已停用，无法部署")
        expires_at = key.get("expires_at")
        if expires_at:
            try:
                from datetime import datetime, timezone
                text = str(expires_at).replace("Z", "+00:00")
                expires = datetime.fromisoformat(text)
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=timezone.utc)
                if expires <= datetime.now(timezone.utc):
                    raise PermissionError("所选密钥已过期，无法部署")
            except ValueError:
                pass
        quota = key.get("quota")
        used = key.get("quota_used")
        try:
            if quota is not None and used is not None and \
                    float(quota) > 0 and float(used) >= float(quota):
                raise PermissionError("所选密钥额度已用尽，无法部署")
        except (TypeError, ValueError):
            pass
        value = str(key.get("key") or "")
        if not value:
            raise Sub2APIError("所选密钥缺少可用 Key，无法部署")
        return key

    def _user_token(self, local_user: dict[str, Any],
                    link: dict[str, Any]) -> str:
        local_id = str(local_user.get("id") or "")
        cache_key = (
            f"{self.client.config.base_url.rstrip('/')}:{local_id}:"
            f"{link.get('upstream_user_id')}"
        )
        now = time.time()
        with _USER_TOKEN_GUARD:
            cached = _USER_TOKEN_CACHE.get(cache_key)
        if cached and cached[1] > now + 30:
            return cached[0]

        password = self.store.read_link_password(local_id)
        if not password:
            raise Sub2APINotConnected(
                "专属上游账户凭据不存在，请管理员处理映射"
            )
        try:
            data = self.client.login(link["upstream_email"], password)
        except Sub2APIError as exc:
            raise Sub2APINotConnected(
                "专属上游账户登录失败，请管理员重新绑定"
            ) from exc
        upstream = data.get("user") or {}
        expected_id = int(link["upstream_user_id"])
        expected_email = str(link.get("upstream_email") or "").strip().lower()
        actual_email = str(upstream.get("email") or "").strip().lower()
        if int(upstream.get("id") or 0) != expected_id or (
                expected_email and actual_email != expected_email):
            raise Sub2APINotConnected(
                "上游账户身份不匹配（服务地址可能指向不同实例），"
                "已拒绝复用原映射；请管理员显式重新绑定"
            )
        token = str(data["access_token"])
        expires = now + max(60, int(data.get("expires_in") or 3600))
        with _USER_TOKEN_GUARD:
            _USER_TOKEN_CACHE[cache_key] = (token, expires)
        return token


def get_sub2api_service() -> Sub2APIService:
    return Sub2APIService()
