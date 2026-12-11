"""Worker capability checks shared by task and Codex script submission."""

from __future__ import annotations

import re

MIN_SCRIPT_WORKER_VERSION = (0, 5, 0)
MIN_SCRIPT_SCHEMA_VERSION = 8


def parse_worker_version(raw) -> tuple[int, int, int] | None:
    match = re.fullmatch(
        r"(\d+)\.(\d+)\.(\d+)(?:[-+][\w.-]+)?", str(raw or ""))
    if not match:
        return None
    return tuple(map(int, match.groups()))


def host_env_script_support(health: dict | None) -> dict:
    """Return whether a Worker accepts script + Host ``target.env``.

    Worker ``API_VERSION`` stayed at 2 across the change; the reliable marker
    is the 0.5.0 development line after commit b484781 plus task schema 8.
    Older 0.4.x Workers still accept ordinary command submissions.
    """
    health = health if isinstance(health, dict) else {}
    version = health.get("version")
    schema = health.get("schema_version")
    parsed = parse_worker_version(version)
    supported = (
        parsed is not None
        and parsed >= MIN_SCRIPT_WORKER_VERSION
        and isinstance(schema, int)
        and schema >= MIN_SCRIPT_SCHEMA_VERSION
    )
    return {
        "supported": supported,
        "worker_version": parsed and ".".join(map(str, parsed)) or "未知",
        "worker_schema_version": schema,
        "required_version": ".".join(map(str, MIN_SCRIPT_WORKER_VERSION)),
        "required_schema_version": MIN_SCRIPT_SCHEMA_VERSION,
    }
