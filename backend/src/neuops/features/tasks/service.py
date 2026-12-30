"""Task presentation and ownership rules.

The Worker stores the complete task record, including uploaded script bodies in
``target.env``.  Every response that leaves NeuOps passes through the helpers
here so only public metadata remains.  Local script metadata (display name and
NeuOps owner id) is merged in from ``task_submissions``.

Script tasks use an explicit output whitelist.  Ordinary command tasks retain
their historical public fields (including ``command``); only environment /
request-body / script keys are always removed.
"""

from __future__ import annotations

import math
from typing import Any, Iterable

from neuops.features.tasks.scripts import (
    SCRIPT_SUBMITTED_MESSAGE,
    public_task_script_name,
)

# Keys that can contain uploaded bodies, environment values or raw requests in
# either command or script tasks.  Ordinary commands keep all other fields.
_SENSITIVE_KEYS = {
    "script", "env", "target_env", "environment",
    "target_spec", "raw_request", "request_body", "request_json",
    # Task output must be read through the permission-checked log endpoint.
    "stdout", "stderr", "log",
}

# Explicit whitelist for script-task responses.  Anything not listed here is
# ignored even if a Worker adds a new field that echoes the request.
_SCRIPT_PUBLIC_TASK_FIELDS = (
    "task_id", "user_id", "status", "position", "priority", "eta",
    "est_time", "cpu", "mem", "mem_unit", "device_num", "devices",
    "device_ids", "created_at", "started_at", "finished_at", "queued_at",
    "timeout_seconds", "effective_timeout_seconds", "duration_seconds",
    "idle_watchdog", "kind", "mode", "queue_name", "result",
    "preemptible", "preempting", "preempt_count",
)
_SCRIPT_PUBLIC_RESULT_FIELDS = (
    "returncode", "timed_out", "duration_seconds", "elapsed_seconds",
    "exit_code", "signal", "started_at", "finished_at",
)

# Safe target fields that may be shown to other users.  ``env`` is never
# included: Host env may carry uploaded script bodies or other secrets.
_PUBLIC_TARGET_FIELDS = (
    "type", "container", "image", "workdir", "user", "network",
)

_WATCHDOG_FIELDS = (
    "phase", "reason", "observed_idle_seconds", "remaining_seconds",
    "warmup_remaining_seconds", "timeout_seconds", "warning_seconds",
    "sample_interval_seconds", "utilization_threshold_percent",
    "last_observation_at", "idle_since_at", "expires_at",
)


def _copy_public_watchdog(cleaned: dict, task: dict) -> None:
    """Do not let nested future metadata re-expose script bodies or env."""
    cleaned.pop("idle_watchdog", None)
    raw = task.get("idle_watchdog")
    if not isinstance(raw, dict):
        return
    safe = {}
    for key in _WATCHDOG_FIELDS:
        if key not in raw:
            continue
        value = raw[key]
        if value is None:
            safe[key] = None
        elif key in ("phase", "reason"):
            if isinstance(value, str) and len(value) <= 128:
                safe[key] = value
        elif type(value) in (int, float):
            try:
                if math.isfinite(value):
                    safe[key] = value
            except OverflowError:
                pass
    if safe:
        cleaned["idle_watchdog"] = safe


def public_target(target: Any) -> dict | None:
    """Return target metadata without environment variables."""
    if not isinstance(target, dict):
        return None
    cleaned = {
        field: target[field]
        for field in _PUBLIC_TARGET_FIELDS
        if field in target and target[field] is not None
    }
    return cleaned or None


def _public_result(result: Any) -> dict | None:
    """Only status-like result fields are public; output stays in the log API."""
    if not isinstance(result, dict):
        return None
    return {
        key: result[key]
        for key in _SCRIPT_PUBLIC_RESULT_FIELDS
        if key in result
    }


def _base_task(task: dict) -> dict:
    # ``result`` is allowed back through the generic path only after sanitizing
    # stdout/stderr/log/script/command.  Ordinary command text, public target
    # fields and submission validation errors remain unchanged elsewhere.
    cleaned = {
        key: value for key, value in task.items()
        if key not in _SENSITIVE_KEYS
        and key not in ("target", "result")
    }
    target = public_target(task.get("target"))
    if target is not None:
        cleaned["target"] = target
    result = _public_result(task.get("result"))
    if result is not None:
        cleaned["result"] = result
    _copy_public_watchdog(cleaned, task)
    return cleaned


def _looks_like_script(task: dict) -> bool:
    """Detect a script task from explicit Worker markers only.

    ``command_argv`` is also used by ordinary argv-based commands, so it is
    not a script signal by itself.  ``mode == "script"`` or a non-empty
    ``script`` field is.
    """
    if str(task.get("mode") or "").lower() == "script":
        return True
    return bool(task.get("script"))


def _script_task(task: dict, metadata: dict | None) -> dict:
    cleaned = {
        key: task[key]
        for key in _SCRIPT_PUBLIC_TASK_FIELDS
        if key in task
    }
    target = public_target(task.get("target"))
    if target is not None:
        cleaned["target"] = target
    result = _public_result(task.get("result"))
    if result is not None:
        cleaned["result"] = result
    name = public_task_script_name(metadata)
    cleaned["submission_kind"] = "script"
    cleaned["script_name"] = name
    cleaned["command"] = name
    _copy_public_watchdog(cleaned, task)
    return cleaned


def sanitize_task(task: Any, metadata: dict | None = None) -> dict:
    """Return one task record safe for ordinary users.

    Script tasks (local metadata or explicit Worker ``mode``/``script``) replace
    any Worker-provided command/script text with the local display name or the
    neutral fallback.  Ordinary command tasks keep their existing ``command``
    and public metadata behaviour.
    """
    if not isinstance(task, dict):
        return {}
    kind = str((metadata or {}).get("submission_kind") or "")
    if kind == "script" or _looks_like_script(task):
        # Even a historical local record defaulting to command is masked when
        # the Worker explicitly identifies a script task.
        return _script_task(task, metadata)

    cleaned = _base_task(task)
    cleaned["submission_kind"] = "command"
    if not cleaned.get("command") and isinstance(task.get("task_id"), str):
        # A Worker-created task with no command is shown neutrally instead of
        # exposing any hidden body.
        cleaned["command"] = "脚本任务"
    return cleaned


def sanitize_queue(
    queue: Iterable[Any],
    metadata_by_task: dict[str, dict] | None = None,
) -> list[dict]:
    metadata_by_task = metadata_by_task or {}
    result = []
    for task in queue:
        if not isinstance(task, dict):
            continue
        task_id = str(task.get("task_id") or "")
        result.append(sanitize_task(task, metadata_by_task.get(task_id)))
    return result


def sanitize_submission_response(payload: Any) -> dict:
    """Submission response: keep only queue/position identifiers."""
    if not isinstance(payload, dict):
        return {}
    allowed = ("task_id", "position", "message", "status")
    return {key: payload[key] for key in allowed if key in payload}


def script_submission_response(payload: Any, script_name: str) -> dict:
    """Fixed submission response for uploaded scripts.

    The Worker message is never forwarded because it may reflect request data
    (including the environment body).  Only the fixed server message and task
    identifiers are returned.
    """
    response = sanitize_submission_response(payload)
    response.pop("message", None)
    response.update({
        "message": SCRIPT_SUBMITTED_MESSAGE,
        "submission_kind": "script",
        "script_name": script_name,
    })
    return response
