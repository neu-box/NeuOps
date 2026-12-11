"""Uploaded Shell-script task support.

Security boundary
-----------------
* The script body (which may contain secrets) travels only in the Worker task's
  private Host environment variable; it is never placed in the public
  ``script``/``command`` fields or the local submission registry.
* The public payload is a fixed launcher.  It writes the body to a private
  temporary file (``umask 077``), executes it with Bash, and always removes the
  file.  No base64 "obfuscation" is used and xtrace is explicitly disabled.
* Only the display file name is persisted locally.  Logs are still whatever the
  script itself prints; a script that prints its own secret leaks it through
  the execution log, which list-level protection cannot prevent.
"""

from __future__ import annotations

import os
import re

SCRIPT_ENV_NAME = "NEUOPS_TASK_SCRIPT"
MAX_SCRIPT_BYTES = 32 * 1024
MAX_SCRIPT_NAME = 120
FALLBACK_SCRIPT_NAME = "脚本任务"
SCRIPT_SUBMISSION_COMMAND = "上传脚本任务（正文已隐藏）"
SCRIPT_SUBMITTED_MESSAGE = "脚本任务已提交"
_ALLOWED_SUFFIXES = {"", ".sh", ".bash"}
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class ScriptValidationError(ValueError):
    """A script upload was rejected; ``status`` is a safe HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def normalize_script_name(filename: str | None) -> str:
    raw = str(filename or "").replace("\\", "/")
    base = os.path.basename(raw)
    base = _CONTROL_RE.sub("", base).strip().strip(".").strip()
    if not base:
        raise ScriptValidationError("脚本文件名不能为空")
    if len(base) > MAX_SCRIPT_NAME:
        raise ScriptValidationError(
            f"脚本文件名不能超过 {MAX_SCRIPT_NAME} 个字符")
    suffix = os.path.splitext(base)[1].lower()
    if suffix not in _ALLOWED_SUFFIXES:
        raise ScriptValidationError(
            "仅支持 Bash 脚本文件（.sh、.bash 或无扩展名）")
    return base


def validate_script_upload(filename: str | None, raw: bytes) -> tuple[str, str]:
    """Validate one uploaded script and return ``(display_name, text)``.

    Windows CRLF text is normalized to LF so Bash can execute the temporary
    file reliably; lone CR is also normalized for mixed uploads.
    """
    name = normalize_script_name(filename)
    if not isinstance(raw, (bytes, bytearray)):
        raise ScriptValidationError("脚本内容格式不正确")
    if len(raw) > MAX_SCRIPT_BYTES:
        raise ScriptValidationError(
            f"脚本过大（最多 {MAX_SCRIPT_BYTES // 1024} KiB）", 413)
    if b"\x00" in raw:
        raise ScriptValidationError("脚本不能包含 NUL 字节")
    try:
        text = bytes(raw).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ScriptValidationError("脚本必须是 UTF-8 文本") from exc
    if text.startswith("\ufeff"):
        text = text[1:]
    # Normalize Windows/mixed line endings before the byte-limit re-check.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        raise ScriptValidationError("脚本内容不能为空")
    if len(text.encode("utf-8")) > MAX_SCRIPT_BYTES:
        raise ScriptValidationError(
            f"脚本过大（最多 {MAX_SCRIPT_BYTES // 1024} KiB）", 413)
    return name, text


# Fixed launcher. Keep it free of the uploaded body and of any caller input.
SCRIPT_LAUNCHER = r'''set +x
set -euo pipefail
umask 077
: "${NEUOPS_TASK_SCRIPT:?缺少上传脚本内容}"
script_dir="${TMPDIR:-/tmp}"
script_file="$(mktemp "${script_dir%/}/neuops-task-script.XXXXXXXX")"
cleanup() {
    rm -f -- "${script_file}"
}
trap cleanup EXIT HUP INT TERM
printf '%s\n' "${NEUOPS_TASK_SCRIPT}" >"${script_file}"
# Do not let a long-running child inherit the complete script body.
unset NEUOPS_TASK_SCRIPT
bash "${script_file}"
'''


def public_script_payload(script_text: str) -> dict:
    """Worker request fields for one uploaded script task.

    ``script`` is the fixed launcher, ``target.env`` holds the body.  No raw
    script text is copied into the public fields.
    """
    if not isinstance(script_text, str) or not script_text.strip():
        raise ScriptValidationError("脚本内容不能为空")
    return {
        "script": SCRIPT_LAUNCHER,
        "target": {"type": "host", "env": {SCRIPT_ENV_NAME: script_text}},
    }


def public_script_label(script_name: str | None) -> str:
    """Local submission label; contains the display name only."""
    name = str(script_name or "").strip()
    return name or FALLBACK_SCRIPT_NAME


def public_task_script_name(metadata: dict | None) -> str:
    """Display name for queue/detail responses.

    CLI-created script tasks have no local file-name metadata and must fall
    back to the neutral label instead of exposing any command/script field.
    """
    if isinstance(metadata, dict):
        name = str(metadata.get("script_name") or "").strip()
        if name:
            return name
    return FALLBACK_SCRIPT_NAME
