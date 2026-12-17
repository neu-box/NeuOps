"""Shared calendar boundaries and the minimal usage data exposed to users."""

from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from neuops.features.llm.client import Sub2APIError

USAGE_ZONE = ZoneInfo("Asia/Shanghai")
PAGE_SIZE = 20


def validate_usage_user_id(user_id: int) -> None:
    # Sub2API treats user_id=0 as the absence of a filter.
    if type(user_id) is not int or not 0 < user_id < 2**63:
        raise ValueError("上游用户 ID 无效")


def usage_page_dates(days: int, page: int) -> dict[str, str]:
    if not 1 <= page <= 100_000:
        raise ValueError("页码超出范围")
    return usage_dates(days)


def usage_dates(days: int, today: date | None = None) -> dict[str, str]:
    if days not in (1, 7, 30):
        raise ValueError("仅支持查询今日、近 7 天或近 30 天")
    # Both ends of a sub2api date range are inclusive.
    end = today or datetime.now(USAGE_ZONE).date()
    return {
        "start_date": (end - timedelta(days=days - 1)).isoformat(),
        "end_date": end.isoformat(),
        "timezone": USAGE_ZONE.key,
    }


def _number(value):
    if type(value) in (int, float) and value >= 0 and math.isfinite(value):
        return value
    return None


def _timestamp(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp if stamp.tzinfo else None


def weekly_quota(accounts: Iterable[dict], group_ids: set[int], now: datetime) -> list[dict]:
    """A Codex window belongs to one account, even when shared across groups."""
    windows = []
    for account in accounts:
        if not isinstance(account, dict) or (
            account.get("platform"), account.get("type"), account.get("status")
        ) != ("openai", "oauth", "active"):
            continue
        ids = account.get("group_ids")
        if not isinstance(ids, list):
            continue
        visible = sorted(group_ids.intersection(i for i in ids if type(i) is int))
        if not visible:
            continue

        extra = account.get("extra")
        extra = extra if isinstance(extra, dict) else {}
        used = _number(extra.get("codex_7d_used_percent"))
        updated = _timestamp(extra.get("codex_usage_updated_at"))
        reset = _timestamp(extra.get("codex_7d_reset_at"))
        after = _number(extra.get("codex_7d_reset_after_seconds"))
        if not reset and updated and updated <= now and after is not None and after <= 7 * 86400:
            reset = updated + timedelta(seconds=after)
        # A stale percentage is neither zero nor a newly replenished quota.
        current = (used is not None and reset is not None and now < reset <= now + timedelta(days=7)
                   and extra.get("codex_7d_window_minutes", 10080) == 10080
                   and (not updated or timedelta(0) < reset - updated <= timedelta(days=7, minutes=1)))
        windows.append({
            "group_ids": visible,
            "remaining_percent": max(0, 100 - used) if current else None,
            "reset_at": reset.isoformat() if current else None,
            "updated_at": updated.isoformat() if updated else None,
        })
    return windows


def usage_totals(raw: dict) -> dict:
    return {k: _number(raw.get(k)) for k in (
        "total_requests", "total_tokens", "total_actual_cost",
    )}


def usage_page(raw: dict, upstream_id: int, page: int) -> dict:
    rows = []
    for item in raw["items"]:
        if not isinstance(item, dict) or item.get("user_id") != upstream_id:
            raise Sub2APIError("sub2api 调用记录的账户信息不匹配")
        # Never relay nested api_key/user objects, request data or client IPs.
        row = {k: _number(item.get(k)) for k in (
            "id", "api_key_id", "input_tokens", "output_tokens",
            "cache_read_tokens", "cache_creation_tokens", "duration_ms", "actual_cost",
        )}
        for field in ("model", "created_at"):
            value = item.get(field)
            row[field] = value if isinstance(value, str) else None
        key = item.get("api_key")
        if isinstance(key, dict) and isinstance(key.get("name"), str):
            row["key_name"] = key["name"]
        rows.append(row)
    total = raw.get("total")
    if type(total) is not int or total < 0:
        raise Sub2APIError("sub2api 调用记录总数无效")
    return {"items": rows, "total": total, "page": page, "page_size": PAGE_SIZE}
