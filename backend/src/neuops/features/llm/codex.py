"""Canonical Codex configuration template and one-shot deploy script.

The browser preview and the node-side deployment must never drift.  Both use
:func:`render_codex_config`; the preview replaces only the bearer token with a
placeholder.  The downloaded setup script embeds the selected key; uploaded
scripts travel through the Worker task's private environment, while public
task metadata shows only the filename.

The generated script runs as the current non-root user, backs up existing
``config.toml`` and ``auth.json`` files, then replaces each with mode 0600.
"""

from __future__ import annotations

import shlex
from urllib.parse import urlsplit, urlunsplit

CODEX_MODEL = "gpt-6.1-sol"
CODEX_CONFIG_ENV = "NEUOPS_CODEX_CONFIG_TOML"
CODEX_API_KEY_ENV = "NEUOPS_CODEX_API_KEY"
CODEX_PREVIEW_KEY = "sk-neuops-placeholder"
CODEX_MAX_BASE_URL = 2048
CODEX_SETUP_FILENAME = "codex-setup.sh"


class CodexConfigError(ValueError):
    """Safe-to-display Codex configuration validation error."""


def normalize_codex_base_url(raw: str | None) -> str:
    """Validate and normalize the OpenAI-compatible API base URL.

    The same normalized value is used for ``openai_base_url`` and the
    ``[model_providers.OpenAI]`` table; ``model_catalog_url`` is derived by
    appending ``/models``.  Credentials, query strings and fragments are
    rejected so all three URLs stay consistent and cannot smuggle secrets into
    a config field.
    """
    value = str(raw or "").strip()
    if not value:
        raise CodexConfigError("必须填写完整的 API 地址（例如 http://<sub2api-host>:<port>/v1）")
    if len(value) > CODEX_MAX_BASE_URL:
        raise CodexConfigError("API 地址长度需 ≤ 2048")
    if any(ch in value for ch in "\r\n\t\x00"):
        raise CodexConfigError("API 地址不能包含控制字符")
    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise CodexConfigError("API 地址格式不正确") from exc
    if parts.scheme not in {"http", "https"}:
        raise CodexConfigError("API 地址必须以 http:// 或 https:// 开头")
    if not parts.hostname:
        raise CodexConfigError("API 地址缺少主机名")
    if parts.username or parts.password:
        raise CodexConfigError("API 地址不能包含用户名或密码")
    if parts.query or parts.fragment:
        raise CodexConfigError("API 地址不能包含查询参数或片段")
    path = parts.path.rstrip("/")
    netloc = parts.netloc
    return urlunsplit((parts.scheme, netloc, path, "", ""))


def codex_model_catalog_url(base_url: str) -> str:
    return f"{normalize_codex_base_url(base_url)}/models"


def toml_string(value: str) -> str:
    """Encode a TOML basic string without relying on JSON-specific escapes."""
    out = ['"']
    for char in str(value):
        code = ord(char)
        if char == '"':
            out.append('\\"')
        elif char == "\\":
            out.append("\\\\")
        elif char == "\b":
            out.append("\\b")
        elif char == "\t":
            out.append("\\t")
        elif char == "\n":
            out.append("\\n")
        elif char == "\f":
            out.append("\\f")
        elif char == "\r":
            out.append("\\r")
        elif code < 0x20 or code == 0x7F:
            out.append(f"\\u{code:04X}")
        else:
            out.append(char)
    out.append('"')
    return "".join(out)


def render_codex_config(api_key: str, base_url: str) -> str:
    """Render the complete Codex ``config.toml``.

    ``api_key`` is written verbatim (safely escaped) and must only be included
    in an explicit private download response or an uploaded script.
    """
    key = str(api_key or "")
    if not key or any(ch in key for ch in "\r\n\x00"):
        raise CodexConfigError("API Key 不能为空且不能包含换行")
    base = normalize_codex_base_url(base_url)
    catalog = codex_model_catalog_url(base)
    return (
        f'model_provider = {toml_string("OpenAI")}\n'
        f'model = {toml_string(CODEX_MODEL)}\n'
        f'review_model = {toml_string(CODEX_MODEL)}\n'
        f'web_search = {toml_string("live")}\n'
        f'openai_base_url = {toml_string(base)}\n'
        "\n"
        "[sandbox_workspace_write]\n"
        "network_access = true\n"
        "\n"
        "[model_providers.OpenAI]\n"
        f'name = {toml_string("OpenAI")}\n'
        f'base_url = {toml_string(base)}\n'
        f'model_catalog_url = {toml_string(catalog)}\n'
        f'wire_api = {toml_string("responses")}\n'
        "supports_websockets = true\n"
        "requires_openai_auth = false\n"
        f'experimental_bearer_token = {toml_string(key)}\n'
        'http_headers = {"x-openai-actor-authorization" = '
        '"local-image-extension"}\n'
        "\n"
        "[features]\n"
        "api_key_model_discovery = true\n"
        "image_generation = true\n"
        "goals = true\n"
    )


def render_codex_preview(base_url: str) -> str:
    """Masked template for browser display; never contains the selected key."""
    return render_codex_config(CODEX_PREVIEW_KEY, base_url)


def config_summary(base_url: str) -> dict:
    base = normalize_codex_base_url(base_url)
    return {
        "base_url": base,
        "model_catalog_url": codex_model_catalog_url(base),
        "model": CODEX_MODEL,
        "review_model": CODEX_MODEL,
        "config_env": CODEX_CONFIG_ENV,
    }


def render_codex_setup_script(api_key: str, base_url: str) -> str:
    """Render a standalone, directly executable ``codex-setup.sh``.

    The complete TOML and its selected key are embedded using ``shlex.quote``
    assignments, so special characters cannot inject shell syntax or trigger
    expansion. The same key is used for both config.toml and auth.json;
    previews and logs stay masked.
    """
    config = render_codex_config(api_key, base_url)
    return (
        "#!/usr/bin/env bash\n"
        "set +x\n"
        f"export {CODEX_CONFIG_ENV}={shlex.quote(config)}\n"
        f"export {CODEX_API_KEY_ENV}={shlex.quote(str(api_key))}\n"
        + CODEX_DEPLOY_SCRIPT
    )


# The node-side deploy script. It is fixed server-side and uses only Python's
# standard library. stdout/stderr intentionally contain no configuration/key.
CODEX_DEPLOY_SCRIPT = r'''set -euo pipefail
umask 077
if ! command -v codex >/dev/null 2>&1; then
    printf '%s\n' 'Codex 配置部署失败: 当前节点用户的 PATH 中找不到 codex，请先安装 Codex 或修正 PATH；未修改配置。' >&2
    exit 127
fi
if ! command -v python3 >/dev/null 2>&1; then
    printf '%s\n' 'Codex 配置部署失败: 找不到 python3；未修改配置。' >&2
    exit 127
fi
python3 - <<'NEUOPS_CODEX_DEPLOY'
import json
import os
import pwd
import sys
import tempfile
import time
from pathlib import Path

ENV_NAME = "NEUOPS_CODEX_CONFIG_TOML"
KEY_ENV_NAME = "NEUOPS_CODEX_API_KEY"


def fail(message):
    print("Codex 配置部署失败: " + message, file=sys.stderr)
    raise SystemExit(1)


secret = os.environ.get(ENV_NAME)
if not isinstance(secret, str) or not secret.strip():
    fail("缺少部署配置")
if "\x00" in secret:
    fail("配置内容非法")
api_key = os.environ.get(KEY_ENV_NAME)
if not api_key or any(char in api_key for char in "\r\n\x00"):
    fail("缺少或无效的部署密钥")
if os.geteuid() == 0:
    fail("拒绝以 root 身份写入 Codex 配置")

home = (os.environ.get("HOME") or "").strip()
if not home:
    try:
        home = pwd.getpwuid(os.getuid()).pw_dir
    except (KeyError, OSError):
        fail("无法确定当前用户 HOME")
if not os.path.isabs(home):
    fail("HOME 必须是绝对路径")

codex_home = (os.environ.get("CODEX_HOME") or "").strip()
if codex_home:
    if not os.path.isabs(codex_home):
        fail("CODEX_HOME 必须是绝对路径")
    config_dir = Path(codex_home)
else:
    config_dir = Path(home) / ".codex"

if config_dir.exists() and config_dir.is_symlink():
    fail("配置目录不能是符号链接")
if config_dir.exists() and not config_dir.is_dir():
    fail("配置目录路径不是目录")
try:
    config_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
except OSError:
    fail("无法创建配置目录")

paths = {name: config_dir / name for name in ("config.toml", "auth.json")}
originals = {}
for name, path in paths.items():
    if path.is_symlink():
        fail(name + " 不能是符号链接")
    if path.exists() and not path.is_file():
        fail(name + " 路径不是普通文件")
    try:
        originals[name] = path.read_bytes() if path.exists() else None
    except OSError:
        fail("无法读取 " + name + "，未修改配置")

auth = {}
if originals["auth.json"] is not None:
    try:
        auth = json.loads(originals["auth.json"].decode("utf-8"))
    except (ValueError, UnicodeError):
        fail("auth.json 不是有效的 JSON，未修改配置")
    if not isinstance(auth, dict):
        fail("auth.json 必须是 JSON 对象，未修改配置")
auth["auth_mode"] = "apikey"
auth["OPENAI_API_KEY"] = api_key
contents = {
    "config.toml": secret.encode("utf-8"),
    "auth.json": (json.dumps(auth, ensure_ascii=True, indent=2) + "\n").encode("utf-8"),
}

# Finish validation and both backups before replacing either file.
stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
stamp = stamp + "-" + f"{time.time_ns() % 1000000:06d}"
backups = {}
for name, old in originals.items():
    if old is None:
        continue
    backup = config_dir / (name + ".bak-" + stamp)
    try:
        fd = os.open(
            backup,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
        )
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(old)
                out.flush()
                os.fsync(out.fileno())
            os.chmod(backup, 0o600)
        except BaseException:
            try:
                os.unlink(backup)
            except OSError:
                pass
            raise
    except OSError:
        fail("无法备份 " + name + "，未修改配置")
    backups[name] = backup
    print("已备份原配置: " + backup.name)


def stage(name, data):
    fd, tmp_name = tempfile.mkstemp(
        prefix="." + name + ".", suffix=".tmp", dir=str(config_dir))
    try:
        with os.fdopen(fd, "wb") as out:
            os.fchmod(out.fileno(), 0o600)
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return tmp_name


pending = {}
replaced = []
try:
    for name, data in contents.items():
        pending[name] = stage(name, data)
    for name, path in paths.items():
        os.replace(pending[name], path)
        del pending[name]
        replaced.append(name)
except OSError:
    recovery_failed = False
    for name in reversed(replaced):
        try:
            if originals[name] is None:
                paths[name].unlink()
            else:
                pending[name] = stage(name, originals[name])
                os.replace(pending[name], paths[name])
                del pending[name]
        except OSError:
            recovery_failed = True
    if recovery_failed:
        fail("写入失败且无法完整恢复，请用同一时间戳的备份恢复 config.toml 和 auth.json")
    fail("无法写入配置，原配置保持不变")
finally:
    for tmp_path in pending.values():
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

if replaced:
    try:
        directory_fd = os.open(config_dir, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except OSError:
        recovery = "备份可恢复: " + ", ".join(
            path.name for path in backups.values()
        ) if backups else "没有旧配置备份"
        print(
            "警告: config.toml 和 auth.json 已替换，但目录 fsync 失败，持久化确认失败；"
            + recovery,
            file=sys.stderr,
        )
        raise SystemExit(2)

print("Codex 配置已部署: config.toml、auth.json（0600）")
NEUOPS_CODEX_DEPLOY
unset NEUOPS_CODEX_CONFIG_TOML NEUOPS_CODEX_API_KEY
if codex app-server daemon stop >/dev/null 2>&1; then
    printf '%s\n' 'Codex daemon 已停止'
else
    printf '%s\n' '提示: 配置已保存，但未能自动停止 Codex daemon；如有运行中的 daemon，请手动停止后再使用新配置。' >&2
fi
printf '%s\n' '配置完成，执行 codex 即可'
'''
