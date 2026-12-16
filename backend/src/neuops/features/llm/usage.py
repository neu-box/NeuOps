"""Shared calendar boundaries and the minimal usage data exposed to users."""

from __future__ import annotations

import math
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
