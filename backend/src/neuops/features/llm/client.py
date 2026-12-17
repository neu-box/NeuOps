"""Independent client for the public sub2api management/user HTTP API.

Scope is intentionally narrow: NeuOps uses the public API to connect an
administrator session, map local users to dedicated upstream users, and manage
personal API keys.  NeuOps never accesses the sub2api database, modifies its
source/processes, or claims native sub2api UI SSO.  There is no upstream
impersonation API in the verified contract, so a dedicated upstream account is
created with a random strong password (encrypted by the integration service)
and never by changing an existing account's password.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import requests

from neuops.config import ConfigError, env_int, env_text

logger = logging.getLogger("master.sub2api")

DEFAULT_ADMIN_BASE_URL = "http://219.216.64.157:59070/api/v1"


class Sub2APIConfigError(ValueError):
    """sub2api client configuration is invalid."""


class Sub2APIError(RuntimeError):
    """Safe-to-display sub2api request failure."""

    def __init__(self, message: str, status_code: int = 0,
                 upstream_message: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.upstream_message = upstream_message


def _safe_url(raw: str) -> str:
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        return urlunsplit((parts.scheme, host, parts.path.rstrip("/"), "", ""))
    except ValueError:
        return ""


def _safe_upstream_message(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    raw = str(payload.get("message") or payload.get("error") or "")
    # Error bodies are untrusted. Keep them short and never echo headers or
    # token-looking values into application logs/responses.
    raw = " ".join(raw.split())[:240]
    for marker in ("bearer ", "authorization:", "access_token", "refresh_token"):
        if marker in raw.lower():
            return "上游返回鉴权/凭据错误"
    return raw


@dataclass(frozen=True)
class Sub2APIConfig:
    base_url: str = DEFAULT_ADMIN_BASE_URL
    timeout: int = 15

    @classmethod
    def from_env(cls) -> "Sub2APIConfig":
        base_url = env_text(
            "NEUOPS_SUB2API_ADMIN_BASE_URL", DEFAULT_ADMIN_BASE_URL,
        ).rstrip("/")
        if not base_url.startswith(("http://", "https://")):
            raise Sub2APIConfigError(
                "NEUOPS_SUB2API_ADMIN_BASE_URL 必须以 http:// 或 https:// 开头"
            )
        try:
            timeout = env_int("NEUOPS_SUB2API_TIMEOUT", 15)
        except ConfigError as exc:
            raise Sub2APIConfigError(str(exc)) from exc
        return cls(base_url=base_url, timeout=max(1, timeout))

    @property
    def safe_base_url(self) -> str:
        return _safe_url(self.base_url)


class Sub2APIClient:
    """Thin HTTP client; callers own token storage and access decisions."""

    def __init__(self, config: Sub2APIConfig | None = None):
        self.config = config or Sub2APIConfig.from_env()

    def _request(
        self,
        method: str,
        path: str,
        *,
        token: str = "",
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self.config.base_url}/{path.lstrip('/')}"
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        with requests.Session() as session:
            session.trust_env = False
            try:
                response = session.request(
                    method, url, headers=headers, params=params,
                    json=json_body, timeout=self.config.timeout,
                )
            except requests.RequestException as exc:
                logger.warning(
                    "sub2api 请求失败 method=%s path=%s error=%s",
                    method, path, type(exc).__name__,
                )
                raise Sub2APIError(
                    f"无法连接 sub2api（{type(exc).__name__}）"
                ) from exc

        try:
            payload = response.json()
        except ValueError:
            payload = None
        if response.status_code >= 400 or (
            isinstance(payload, dict)
            and payload.get("code") not in (None, 0)
        ):
            upstream_message = _safe_upstream_message(payload)
            detail = f"：{upstream_message}" if upstream_message else ""
            logger.warning(
                "sub2api 返回错误 method=%s path=%s status=%s",
                method, path, response.status_code,
            )
            raise Sub2APIError(
                f"sub2api 返回 HTTP {response.status_code}{detail}",
                status_code=response.status_code,
                upstream_message=upstream_message,
            )
        if isinstance(payload, dict) and "data" in payload:
            return payload["data"]
        return payload

    # ── Authentication ────────────────────────────────────────

    def login(self, email: str, password: str) -> dict[str, Any]:
        data = self._request(
            "POST", "auth/login",
            json_body={"email": email, "password": password},
        )
        if not isinstance(data, dict) or not data.get("access_token"):
            raise Sub2APIError("sub2api 登录响应缺少 access_token")
        return data

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        data = self._request(
            "POST", "auth/refresh",
            json_body={"refresh_token": refresh_token},
        )
        if not isinstance(data, dict) or not data.get("access_token"):
            raise Sub2APIError("sub2api 刷新响应缺少 access_token")
        return data

    def me(self, token: str) -> dict[str, Any]:
        data = self._request("GET", "auth/me", token=token)
        if not isinstance(data, dict):
            raise Sub2APIError("sub2api 用户响应格式不兼容")
        return data

    # ── Admin users / groups ──────────────────────────────────

    def admin_list_users(
        self, token: str, *, page: int = 1, page_size: int = 20,
        search: str = "",
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"page": page, "page_size": page_size}
        if search:
            params["search"] = search
        return self._paginated("GET", "admin/users", token, params=params)

    def admin_get_user(self, token: str, user_id: int) -> dict[str, Any]:
        data = self._request(
            "GET", f"admin/users/{int(user_id)}", token=token)
        if not isinstance(data, dict):
            raise Sub2APIError("sub2api 用户响应格式不兼容")
        return data

    def admin_create_user(self, token: str,
                          payload: dict[str, Any]) -> dict[str, Any]:
        data = self._request(
            "POST", "admin/users", token=token, json_body=payload)
        if not isinstance(data, dict):
            raise Sub2APIError("sub2api 创建用户响应格式不兼容")
        return data

    def admin_update_user(self, token: str, user_id: int,
                          payload: dict[str, Any]) -> dict[str, Any]:
        data = self._request(
            "PUT", f"admin/users/{int(user_id)}", token=token,
            json_body=payload)
        if not isinstance(data, dict):
            raise Sub2APIError("sub2api 更新用户响应格式不兼容")
        return data

    def admin_set_user_balance(self, token: str, user_id: int,
                               balance: float) -> dict[str, Any]:
        data = self._request(
            "POST", f"admin/users/{int(user_id)}/balance", token=token,
            json_body={"balance": balance, "operation": "set"},
        )
        if not isinstance(data, dict):
            raise Sub2APIError("sub2api 更新余额响应格式不兼容")
        return data

    def admin_list_groups(
        self, token: str, *, page: int = 1, page_size: int = 100,
    ) -> dict[str, Any]:
        return self._paginated(
            "GET", "admin/groups", token,
            params={"page": page, "page_size": page_size},
        )

    def admin_codex_accounts(self, token: str) -> Iterator[dict[str, Any]]:
        """Use existing snapshots only, without triggering account probes."""
        page = 1
        seen = 0
        while True:
            data = self._paginated("GET", "admin/accounts", token, params={
                "platform": "openai", "type": "oauth", "status": "active",
                "light": "true", "page": page, "page_size": 100,
            })
            items = data["items"]
            yield from items
            seen += len(items)
            if seen >= data.get("total", seen):
                return
            if not items or data.get("page", page) != page:
                raise Sub2APIError("sub2api 账号分页数据不完整")
            page += 1

    def admin_usage(self, token: str, user_id: int, *, dates: dict[str, str],
                    page: int, page_size: int) -> dict[str, Any]:
        return self._paginated(
            "GET", "admin/usage", token,
            params={**dates, "user_id": user_id, "page": page,
                    "page_size": page_size, "exact_total": "true"},
        )

    def usage_stats(self, token: str, *, dates: dict[str, str],
                    pool: bool = False, admin_user_id: int | None = None) -> dict[str, Any]:
        path = "admin/usage/stats" if pool or admin_user_id is not None else "usage/stats"
        params = dict(dates)
        if admin_user_id is not None:
            params["user_id"] = admin_user_id
        data = self._request("GET", path, token=token, params=params)
        if not isinstance(data, dict):
            raise Sub2APIError("sub2api 用量统计响应格式不兼容")
        return data

    # ── Personal user API (dedicated upstream account token) ────

    def user_usage(self, token: str, *, dates: dict[str, str],
                   page: int, page_size: int) -> dict[str, Any]:
        return self._paginated(
            "GET", "usage", token,
            params={**dates, "page": page, "page_size": page_size},
        )

    def user_groups(self, token: str) -> list[dict[str, Any]]:
        data = self._request("GET", "groups/available", token=token)
        if not isinstance(data, list):
            raise Sub2APIError("sub2api 分组响应格式不兼容")
        return [item for item in data if isinstance(item, dict)]

    def user_keys(self, token: str, *, page: int = 1,
                  page_size: int = 50) -> dict[str, Any]:
        return self._paginated(
            "GET", "keys", token,
            params={"page": page, "page_size": page_size},
        )

    def user_create_key(self, token: str,
                        payload: dict[str, Any]) -> dict[str, Any]:
        data = self._request("POST", "keys", token=token, json_body=payload)
        if not isinstance(data, dict):
            raise Sub2APIError("sub2api 创建密钥响应格式不兼容")
        return data

    def user_get_key(self, token: str, key_id: int) -> dict[str, Any]:
        """Read one personal key; upstream enforces subject ownership."""
        data = self._request("GET", f"keys/{int(key_id)}", token=token)
        if not isinstance(data, dict):
            raise Sub2APIError("sub2api 密钥响应格式不兼容")
        return data

    def user_delete_key(self, token: str, key_id: int) -> dict[str, Any]:
        data = self._request(
            "DELETE", f"keys/{int(key_id)}", token=token)
        return data if isinstance(data, dict) else {"message": "已撤销"}

    def _paginated(
        self, method: str, path: str, token: str, *,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        data = self._request(method, path, token=token, params=params)
        if isinstance(data, list):
            return {
                "items": data, "total": len(data), "page": 1,
                "page_size": len(data), "pages": 1,
            }
        if not isinstance(data, dict) or not isinstance(
                data.get("items"), list):
            raise Sub2APIError("sub2api 分页响应格式不兼容")
        return data
