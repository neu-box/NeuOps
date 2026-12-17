"""sub2api public management client contract tests (mocked HTTP)."""

from __future__ import annotations

import json
import logging

import pytest
import requests

from neuops.features.llm.client import (
    Sub2APIClient,
    Sub2APIConfig,
    Sub2APIError,
)


def test_default_admin_base_url_and_env_override(monkeypatch):
    monkeypatch.delenv("NEUOPS_SUB2API_ADMIN_BASE_URL", raising=False)
    assert Sub2APIConfig.from_env().base_url == \
        "http://219.216.64.157:59070/api/v1"

    monkeypatch.setenv("NEUOPS_SUB2API_ADMIN_BASE_URL",
                       "https://sub2api.example/api/v1")
    monkeypatch.setenv("NEUOPS_SUB2API_TIMEOUT", "4")
    config = Sub2APIConfig.from_env()
    assert config.base_url == "https://sub2api.example/api/v1"
    assert config.timeout == 4


def test_codex_quota_uses_paginated_light_snapshots_only(monkeypatch):
    client = Sub2APIClient(Sub2APIConfig())

    def request(method, path, *, token, params):
        assert (method, path, token) == ("GET", "admin/accounts", "admin")
        page = params["page"]
        assert params == {"platform": "openai", "status": "active", "type": "oauth",
                          "light": "true", "page": page, "page_size": 100}
        return {"items": [{"id": page}], "page": page, "total": 2}

    monkeypatch.setattr(client, "_request", request)
    assert list(client.admin_codex_accounts("admin")) == [{"id": 1}, {"id": 2}]


def test_usage_contract_separates_personal_and_admin_routes(monkeypatch):
    client = Sub2APIClient(Sub2APIConfig())
    calls = []

    def request(method, path, *, token, params):
        calls.append((method, path, token, params))
        return {"items": [], "total": 0} if path.endswith("usage") else {"total_tokens": 4}

    monkeypatch.setattr(client, "_request", request)
    dates = {"start_date": "2026-12-10", "end_date": "2026-12-16",
             "timezone": "Asia/Shanghai"}
    client.usage_stats("personal", dates=dates)
    client.usage_stats("admin", dates=dates, pool=True)
    client.user_usage("personal", dates=dates, page=3, page_size=20)
    client.usage_stats("admin", dates=dates, admin_user_id=55)
    client.admin_usage("admin", 55, dates=dates, page=2, page_size=20)
    assert calls == [
        ("GET", "usage/stats", "personal", dates),
        ("GET", "admin/usage/stats", "admin", dates),
        ("GET", "usage", "personal", {**dates, "page": 3, "page_size": 20}),
        ("GET", "admin/usage/stats", "admin", {**dates, "user_id": 55}),
        ("GET", "admin/usage", "admin", {**dates, "user_id": 55,
                                         "page": 2, "page_size": 20, "exact_total": "true"}),
    ]


def test_login_unwraps_envelope_and_sends_bearer_on_admin_call(monkeypatch):
    calls = []

    class Response:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    def fake_request(self, method, url, **kwargs):
        calls.append((method, url, kwargs))
        if url.endswith("/auth/login"):
            return Response(200, {
                "code": 0, "message": "success",
                "data": {
                    "access_token": "admin-access-secret",
                    "refresh_token": "admin-refresh-secret",
                    "expires_in": 3600,
                    "user": {"id": 1, "email": "admin@example.invalid",
                             "role": "admin"},
                },
            })
        return Response(200, {
            "code": 0, "message": "success",
            "data": {"items": [{"id": 2}], "total": 1, "page": 1,
                     "page_size": 20, "pages": 1},
        })

    monkeypatch.setattr(requests.Session, "request", fake_request)
    client = Sub2APIClient(Sub2APIConfig(
        base_url="https://sub2api.example/api/v1", timeout=3))

    login = client.login("admin@example.invalid", "pw")
    assert login["user"]["role"] == "admin"
    users = client.admin_list_users(login["access_token"], search="bob")
    assert users["total"] == 1

    method, url, kwargs = calls[0]
    assert method == "POST"
    assert url == "https://sub2api.example/api/v1/auth/login"
    assert kwargs["json"]["email"] == "admin@example.invalid"
    assert kwargs["timeout"] == 3

    method, url, kwargs = calls[1]
    assert method == "GET"
    assert url == "https://sub2api.example/api/v1/admin/users"
    assert kwargs["headers"]["Authorization"] == "Bearer admin-access-secret"
    assert kwargs["params"]["search"] == "bob"


def test_upstream_error_is_sanitized_and_not_logged_with_secrets(
    monkeypatch, caplog,
):
    class Response:
        status_code = 401

        @staticmethod
        def json():
            return {
                "code": 401,
                "message": "bad Authorization: Bearer super-secret-token",
            }

    def fake_request(self, method, url, **kwargs):
        return Response()

    monkeypatch.setattr(requests.Session, "request", fake_request)
    with caplog.at_level(logging.WARNING):
        with pytest.raises(Sub2APIError) as error:
            Sub2APIClient(Sub2APIConfig(
                base_url="https://sub2api.example/api/v1",
            )).me("super-secret-token")

    assert error.value.status_code == 401
    assert "super-secret-token" not in str(error.value)
    assert "super-secret-token" not in caplog.text
    assert "super-secret-token" not in json.dumps(
        {"error": str(error.value)})


def test_create_key_uses_personal_token(monkeypatch):
    calls = []

    class Response:
        status_code = 201

        @staticmethod
        def json():
            return {"code": 0, "data": {
                "id": 7, "name": "laptop", "key": "sk-returned-user-key",
                "group_id": 2, "status": "active",
            }}

    def fake_request(self, method, url, **kwargs):
        calls.append((method, url, kwargs))
        return Response()

    monkeypatch.setattr(requests.Session, "request", fake_request)
    key = Sub2APIClient(Sub2APIConfig()).user_create_key(
        "user-token", {"name": "laptop", "group_id": 2})
    assert key["id"] == 7
    assert calls[0][0] == "POST"
    assert calls[0][1].endswith("/api/v1/keys")
    assert calls[0][2]["headers"]["Authorization"] == "Bearer user-token"


def test_balance_endpoint_sets_absolute_credit_instead_of_adding(monkeypatch):
    calls = []

    class Response:
        status_code = 200

        def json(self):
            return {'code': 0, 'data': {'id': 2, 'balance': 999999999}}

    def request(self, method, url, **kwargs):
        calls.append((method, url, kwargs))
        return Response()

    monkeypatch.setattr(requests.Session, 'request', request)
    client = Sub2APIClient(Sub2APIConfig(base_url='https://sub2api.example/api/v1'))
    assert client.admin_set_user_balance('admin-token', 2, 999999999)['balance'] == 999999999
    method, url, kwargs = calls[0]
    assert method == 'POST'
    assert url.endswith('/admin/users/2/balance')
    assert kwargs['json'] == {'balance': 999999999, 'operation': 'set'}
    assert kwargs['headers']['Authorization'] == 'Bearer admin-token'
