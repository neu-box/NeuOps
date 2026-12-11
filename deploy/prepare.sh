#!/usr/bin/env bash
# Initialize a source checkout: sync locked dependencies, create configuration
# and node list, generate a stable SECRET_KEY, and migrate the database.
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
PROJECT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd -P)"
CALLER_DIR="$(pwd -P)"
RUNTIME_DIR="$PROJECT_DIR/runtime"
BACKEND_DIR="$PROJECT_DIR/backend"
FRONTEND_DIR="$PROJECT_DIR/frontend"
DEFAULT_CONFIG="${NEUOPS_CONFIG:-${NEU_BOX_WEBUI_CONFIG:-$RUNTIME_DIR/config/webui.env}}"
CONFIG_PATH=""
UV_BIN=""
PYTHON_INTERPRETER=""
RESET_ADMIN_PASSWORD=0

die() {
    echo "error: $*" >&2
    exit 1
}

usage() {
    cat <<'EOF'
用法: deploy/prepare.sh [选项]

只初始化 NeuOps（同步依赖、配置、节点列表、SECRET_KEY、数据库迁移），
不启动服务。通常由 deploy/run.sh 或 deploy/install-systemd.sh 调用。

选项:
  --config PATH   使用指定配置文件（默认: NEUOPS_CONFIG /
                  NEU_BOX_WEBUI_CONFIG，或 runtime/config/webui.env）
  --uv PATH       指定 uv 可执行文件（默认从 PATH 和常见用户目录查找）
  --python PATH   指定 Python 3.11+ 解释器绝对路径；传给 uv sync --python
  --reset-admin-password
                  生成并保存新的管理员密码，更新数据库后退出
  -h, --help      显示帮助
EOF
}

while (($#)); do
    case "$1" in
        --config)
            (($# >= 2)) || die "--config 需要路径"
            CONFIG_PATH="$2"
            shift 2
            ;;
        --uv)
            (($# >= 2)) || die "--uv 需要绝对路径"
            UV_BIN="$2"
            shift 2
            ;;
        --python)
            (($# >= 2)) || die "--python 需要绝对路径"
            PYTHON_INTERPRETER="$2"
            shift 2
            ;;
        --reset-admin-password)
            RESET_ADMIN_PASSWORD=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            die "未知参数: $1"
            ;;
    esac
done

if [[ -z "$CONFIG_PATH" ]]; then
    CONFIG_PATH="$DEFAULT_CONFIG"
fi
if [[ "$CONFIG_PATH" != /* ]]; then
    CONFIG_PATH="$CALLER_DIR/$CONFIG_PATH"
fi

# 与 systemd WorkingDirectory 一致：相对数据路径（NEU_BOX_DB_PATH 等）
# 必须相对于项目根解析，而不是调用者当前目录。
cd "$PROJECT_DIR"

[[ -f "$FRONTEND_DIR/dist/index.html" ]] || {
    echo "error: 前端构建产物不存在: $FRONTEND_DIR/dist/index.html" >&2
    echo "       请先执行: cd frontend && npm ci && npm run build" >&2
    exit 1
}

find_uv() {
    if [[ -n "$UV_BIN" ]]; then
        [[ "$UV_BIN" == /* ]] || die "--uv 必须是绝对路径: $UV_BIN"
        [[ -x "$UV_BIN" ]] || die "uv 不可执行: $UV_BIN"
        return
    fi

    local candidate
    if candidate="$(command -v uv 2>/dev/null)" && [[ -n "$candidate" ]]; then
        UV_BIN="$candidate"
        return
    fi
    for candidate in \
        "${HOME:-}/.local/bin/uv" \
        "${HOME:-}/.cargo/bin/uv" \
        /usr/local/bin/uv \
        /usr/bin/uv; do
        if [[ -n "$candidate" && -x "$candidate" ]]; then
            UV_BIN="$candidate"
            return
        fi
    done
    echo "error: 未找到 uv，请先安装: https://docs.astral.sh/uv/" >&2
    echo "       也可以通过 --uv /绝对路径/uv 指定" >&2
    exit 1
}

find_uv

if [[ -n "$PYTHON_INTERPRETER" ]]; then
    [[ "$PYTHON_INTERPRETER" == /* ]] || \
        die "--python 必须是绝对路径: $PYTHON_INTERPRETER"
    [[ -x "$PYTHON_INTERPRETER" ]] || \
        die "Python 解释器不可执行: $PYTHON_INTERPRETER"
    "$PYTHON_INTERPRETER" -c \
        'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' || \
        die "Python 解释器需要 3.11+: $PYTHON_INTERPRETER"
    echo "[neuops] 使用 Python 解释器: $PYTHON_INTERPRETER"
fi

mkdir -p \
    "$RUNTIME_DIR/config" \
    "$RUNTIME_DIR/data/master/uploads" \
    "$RUNTIME_DIR/data/master/experiment-logs" \
    "$RUNTIME_DIR/data/master/reimbursements" \
    "$RUNTIME_DIR/data/backups" \
    "$RUNTIME_DIR/logs"
# 配置与报账附件只允许运行用户读取。符号链接目录不 chmod，避免改到外置目标。
chmod_private_dir() {
    [[ -L "$1" ]] || chmod 700 "$1"
}
chmod_private_dir "$RUNTIME_DIR/config"
chmod_private_dir "$RUNTIME_DIR/data/master/reimbursements"
chmod_private_dir "$RUNTIME_DIR/data/backups"

echo "[neuops] 同步运行依赖: $UV_BIN"
(
    cd "$PROJECT_DIR"
    unset VIRTUAL_ENV
    # 固定使用本仓库 backend/.venv，不能让调用终端的
    # UV_PROJECT_ENVIRONMENT 指向另一个项目的虚拟环境。显式 --python 也要
    # 覆盖外层 UV_PYTHON，确保 systemd 可执行解释器不会被旧环境保护。
    if [[ -n "$PYTHON_INTERPRETER" ]]; then
        UV_PROJECT_ENVIRONMENT="$BACKEND_DIR/.venv" \
        UV_PYTHON="$PYTHON_INTERPRETER" \
            "$UV_BIN" sync --frozen --no-dev --project "$BACKEND_DIR" \
                --python "$PYTHON_INTERPRETER"
    else
        UV_PROJECT_ENVIRONMENT="$BACKEND_DIR/.venv" \
            "$UV_BIN" sync --frozen --no-dev --project "$BACKEND_DIR"
    fi
)
PYTHON_BIN="$BACKEND_DIR/.venv/bin/python"
[[ -x "$PYTHON_BIN" ]] || die "Python 环境不可用: $PYTHON_BIN"

run_python() {
    env NEUOPS_PROJECT_ROOT="$PROJECT_DIR" "$PYTHON_BIN" "$@"
}

NEW_CONFIG=0
if [[ ! -e "$CONFIG_PATH" ]]; then
    mkdir -p "$(dirname -- "$CONFIG_PATH")"
    cp "$PROJECT_DIR/deploy/config/master.env.example" "$CONFIG_PATH"
    chmod 600 "$CONFIG_PATH"
    NEW_CONFIG=1
    echo "[neuops] 已创建配置: $CONFIG_PATH"
elif [[ ! -f "$CONFIG_PATH" ]]; then
    die "配置路径不是普通文件: $CONFIG_PATH"
fi
chmod 600 "$CONFIG_PATH"

config_value() {
    run_python - "$CONFIG_PATH" "$1" <<'PY'
import sys

from dotenv import dotenv_values

value = dotenv_values(sys.argv[1], interpolate=False).get(sys.argv[2])
if value:
    sys.stdout.write(value)
PY
}

set_setting() {
    local key="$1"
    local value="$2"
    printf '%s' "$value" | run_python -c '
import os
import re
import sys
import tempfile

path, key = sys.argv[1], sys.argv[2]
value = sys.stdin.read()
pattern = re.compile(r"^\s*" + re.escape(key) + r"\s*=")
with open(path, "r", encoding="utf-8") as handle:
    lines = handle.readlines()

output = []
found = False
for line in lines:
    if pattern.match(line):
        output.append(f"{key}={value}\n")
        found = True
    else:
        output.append(line)
if not found:
    if output and not output[-1].endswith("\n"):
        output[-1] += "\n"
    output.append(f"{key}={value}\n")

directory = os.path.dirname(os.path.abspath(path)) or "."
fd, temporary = tempfile.mkstemp(
    prefix=os.path.basename(path) + ".tmp.", dir=directory)
try:
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.writelines(output)
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
except BaseException:
    try:
        os.unlink(temporary)
    except FileNotFoundError:
        pass
    raise
' "$CONFIG_PATH" "$key"
}

CURRENT_SECRET_KEY="$(config_value SECRET_KEY)"
if [[ -z "$CURRENT_SECRET_KEY" ]]; then
    set_setting \
        SECRET_KEY \
        "$(run_python -c 'import secrets; print(secrets.token_hex(32))')"
    echo "[neuops] 已生成并保存 SECRET_KEY"
fi
unset CURRENT_SECRET_KEY

CURRENT_ADMIN_PASS="$(config_value ADMIN_PASS)"
if ((NEW_CONFIG)) || [[ -z "$CURRENT_ADMIN_PASS" ]]; then
    set_setting \
        ADMIN_PASS \
        "$(run_python -c 'import secrets; print(secrets.token_urlsafe(18))')"
    echo "[neuops] 已生成随机管理员密码并写入: $CONFIG_PATH"
    echo "[neuops] 首次登录请查看该文件中的 ADMIN_PASS（文件权限 0600）"
elif [[ "$CURRENT_ADMIN_PASS" == "231415926@qq.com" ]]; then
    echo "[neuops] 警告: 当前仍使用公开的默认管理员密码，请尽快修改" >&2
elif [[ "$CURRENT_ADMIN_PASS" == "admin" ]]; then
    echo "[neuops] 警告: 当前 ADMIN_PASS 仍为旧默认值 admin，请立即修改" >&2
fi
unset CURRENT_ADMIN_PASS

NODES_PATH="$(run_python - "$CONFIG_PATH" <<'PY'
import sys

from neuops.config import load_role_environment
from neuops.infra.paths import nodes_config_path

load_role_environment("webui", sys.argv[1])
print(nodes_config_path())
PY
)"
if [[ ! -e "$NODES_PATH" ]]; then
    mkdir -p "$(dirname -- "$NODES_PATH")"
    cp "$PROJECT_DIR/deploy/config/nodes.json.example" "$NODES_PATH"
    echo "[neuops] 已创建节点配置: $NODES_PATH"
elif [[ ! -f "$NODES_PATH" ]]; then
    die "节点配置路径不是普通文件: $NODES_PATH"
fi

echo "[neuops] 执行数据库迁移"
run_python -m neuops --config "$CONFIG_PATH" db migrate

if ((RESET_ADMIN_PASSWORD)); then
    GENERATED_ADMIN_PASS="$(run_python -c 'import secrets; print(secrets.token_urlsafe(18))')"
    replace_setting ADMIN_PASS "$GENERATED_ADMIN_PASS"
    printf '%s\n' "$GENERATED_ADMIN_PASS" | \
        run_python -m neuops --config "$CONFIG_PATH" \
            admin reset-password --password-stdin
    echo "[neuops] 新管理员密码: $GENERATED_ADMIN_PASS"
    echo "[neuops] 密码已写入 $CONFIG_PATH，请妥善保存"
    exit 0
fi

echo "[neuops] 初始化完成"
