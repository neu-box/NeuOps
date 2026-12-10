"""Persistence for the sub2api integration only.

This module owns the two integration tables and never reads upstream databases.
All service tokens and generated upstream passwords are stored encrypted with
the existing SECRET_KEY-derived Fernet helper.
"""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from neuops.config import env_text
from neuops.master.services.crypto import decrypt_secret, encrypt_secret
from neuops.master.services.db import Database

SERVICE_ID = "default"
DEFAULT_SERVICE_ROOT_URL = "http://219.216.64.157:59070"


class Sub2APIURLValidationError(ValueError):
    """Safe-to-display service root URL error."""


def normalize_service_root_url(raw: str | None) -> str:
    """Validate one sub2api root URL and derive both API prefixes from it.

    Accepted forms include the bare root and accidental ``/api/v1`` or ``/v1``
    suffixes; both are stripped so the UI only has one editable field.
    """
    value = str(raw or "").strip()
    if not value:
        raise Sub2APIURLValidationError("服务地址不能为空")
    if len(value) > 2048 or any(ch in value for ch in "\r\n\t\x00"):
        raise Sub2APIURLValidationError("服务地址格式不正确")
    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise Sub2APIURLValidationError("服务地址格式不正确") from exc
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise Sub2APIURLValidationError(
            "服务地址必须以 http:// 或 https:// 开头并包含主机名")
    if parts.username or parts.password:
        raise Sub2APIURLValidationError("服务地址不能包含用户名或密码")
    if parts.query or parts.fragment:
        raise Sub2APIURLValidationError("服务地址不能包含查询参数或片段")
    path = parts.path.rstrip("/")
    for suffix in ("/api/v1", "/v1"):
        if path.endswith(suffix):
            path = path[:-len(suffix)].rstrip("/")
            break
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def admin_api_url(root_url: str) -> str:
    root = normalize_service_root_url(root_url)
    return f"{root}/api/v1"


def public_model_api_url(root_url: str) -> str:
    root = normalize_service_root_url(root_url)
    return f"{root}/v1"


class Sub2APIStoreError(RuntimeError):
    """Integration persistence/decryption failed safely."""


class Sub2APIStore:
    def __init__(self, database: Database | None = None):
        self.db = database or Database.get_instance()

    # ── service admin session ─────────────────────────────────

    def get_service(self) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM sub2api_service_credentials WHERE id=?",
                (SERVICE_ID,),
            ).fetchone()
            return dict(row) if row else None

    def save_service(
        self, *, base_url: str, admin_user_id: int | None,
        admin_email: str, access_token: str, refresh_token: str,
        token_expires_at: float | None,
    ) -> None:
        access_enc = encrypt_secret(access_token)
        refresh_enc = encrypt_secret(refresh_token) if refresh_token else None
        if not access_enc:
            raise Sub2APIStoreError("无法加密 sub2api 服务凭据")
        now = time.time()
        with self.db.connection() as conn:
            conn.execute(
                "INSERT INTO sub2api_service_credentials "
                "(id, base_url, admin_user_id, admin_email, "
                " access_token_enc, refresh_token_enc, token_expires_at, "
                " created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET "
                "base_url=excluded.base_url, "
                "admin_user_id=excluded.admin_user_id, "
                "admin_email=excluded.admin_email, "
                "access_token_enc=excluded.access_token_enc, "
                "refresh_token_enc=excluded.refresh_token_enc, "
                "token_expires_at=excluded.token_expires_at, "
                "updated_at=excluded.updated_at",
                (
                    SERVICE_ID, base_url, admin_user_id, admin_email,
                    access_enc, refresh_enc, token_expires_at, now, now,
                ),
            )
            conn.commit()

    def read_service_tokens(self) -> dict[str, Any] | None:
        row = self.get_service()
        if not row:
            return None
        access = decrypt_secret(row["access_token_enc"])
        refresh = (
            decrypt_secret(row["refresh_token_enc"])
            if row.get("refresh_token_enc") else None
        )
        if not access:
            raise Sub2APIStoreError(
                "sub2api 服务凭据无法解密，请管理员重新连接"
            )
        return {
            **row,
            "access_token": access,
            "refresh_token": refresh,
        }

    def clear_service(self) -> None:
        with self.db.connection() as conn:
            conn.execute(
                "DELETE FROM sub2api_service_credentials WHERE id=?",
                (SERVICE_ID,),
            )
            conn.commit()

    # ── single service settings ───────────────────────────────

    def get_service_setting(self) -> dict[str, Any]:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM sub2api_service_settings WHERE id=?",
                (SERVICE_ID,),
            ).fetchone()
        if not row:
            return {
                "id": SERVICE_ID,
                "base_url": DEFAULT_SERVICE_ROOT_URL,
                "updated_at": None,
                "source": "default",
            }
        data = dict(row)
        # Environment remains a bootstrap override until an admin saves the
        # address in the UI; after that the persisted setting is authoritative.
        if not float(data.get("updated_at") or 0):
            env_admin = env_text("NEUOPS_SUB2API_ADMIN_BASE_URL", "").strip()
            if env_admin:
                try:
                    data["base_url"] = normalize_service_root_url(env_admin)
                    data["source"] = "environment"
                except Sub2APIURLValidationError:
                    pass
        try:
            data["base_url"] = normalize_service_root_url(data["base_url"])
        except Sub2APIURLValidationError:
            data["base_url"] = DEFAULT_SERVICE_ROOT_URL
        data.setdefault("source", "database")
        return data

    def save_service_setting(
        self, base_url: str, *, clear_service_tokens: bool = False,
    ) -> dict[str, Any]:
        """Persist the root URL; optionally clear old-address admin tokens.

        Both writes share one transaction so a concurrent reader cannot observe
        the new address together with tokens issued for the old address.
        """
        root = normalize_service_root_url(base_url)
        now = time.time()
        with self.db.connection() as conn:
            conn.execute(
                "INSERT INTO sub2api_service_settings "
                "(id, base_url, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET "
                "base_url=excluded.base_url, updated_at=excluded.updated_at",
                (SERVICE_ID, root, now),
            )
            if clear_service_tokens:
                conn.execute(
                    "DELETE FROM sub2api_service_credentials WHERE id=?",
                    (SERVICE_ID,),
                )
            conn.commit()
        return self.get_service_setting()

    # ── local user -> upstream user ────────────────────────────

    def get_link(self, local_user_id: str) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM sub2api_user_links WHERE local_user_id=?",
                (local_user_id,),
            ).fetchone()
            return dict(row) if row else None

    def list_links(self) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM sub2api_user_links "
                "ORDER BY updated_at DESC"
            ).fetchall()
            return [dict(row) for row in rows]

    def save_link(
        self, *, local_user_id: str, upstream_user_id: int | None,
        upstream_email: str, upstream_username: str = "",
        password: str | None = None, state: str = "active",
        conflict_detail: str = "",
    ) -> None:
        if state not in {"active", "conflict", "pending"}:
            raise ValueError("非法 sub2api 映射状态")
        password_enc = encrypt_secret(password) if password else None
        if state == "active" and not password_enc:
            raise Sub2APIStoreError(
                "无法加密专属上游账户密码，请检查 SECRET_KEY"
            )
        now = time.time()
        with self.db.connection() as conn:
            conn.execute(
                "INSERT INTO sub2api_user_links "
                "(local_user_id, upstream_user_id, upstream_email, "
                " upstream_username, password_enc, state, conflict_detail, "
                " created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(local_user_id) DO UPDATE SET "
                "upstream_user_id=excluded.upstream_user_id, "
                "upstream_email=excluded.upstream_email, "
                "upstream_username=excluded.upstream_username, "
                "password_enc=excluded.password_enc, "
                "state=excluded.state, "
                "conflict_detail=excluded.conflict_detail, "
                "updated_at=excluded.updated_at",
                (
                    local_user_id, upstream_user_id, upstream_email,
                    upstream_username, password_enc, state,
                    conflict_detail[:500], now, now,
                ),
            )
            conn.commit()

    def read_link_password(self, local_user_id: str) -> str | None:
        link = self.get_link(local_user_id)
        if not link or not link.get("password_enc"):
            return None
        password = decrypt_secret(link["password_enc"])
        if not password:
            raise Sub2APIStoreError(
                "专属上游账户密码无法解密，请管理员处理映射"
            )
        return password

    def delete_link(self, local_user_id: str) -> bool:
        with self.db.connection() as conn:
            cursor = conn.execute(
                "DELETE FROM sub2api_user_links WHERE local_user_id=?",
                (local_user_id,),
            )
            conn.commit()
            return cursor.rowcount > 0
