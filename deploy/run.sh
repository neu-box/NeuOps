#!/usr/bin/env bash
# Run NeuOps from a source checkout. The repository-root run.sh is a thin
# compatibility wrapper around this script.
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
PROJECT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd -P)"
CALLER_DIR="$(pwd -P)"
RUNTIME_DIR="$PROJECT_DIR/runtime"
BACKEND_DIR="$PROJECT_DIR/backend"
DEFAULT_CONFIG="${NEUOPS_CONFIG:-${NEU_BOX_WEBUI_CONFIG:-$RUNTIME_DIR/config/webui.env}}"
CONFIG_PATH="$DEFAULT_CONFIG"
PYTHON_INTERPRETER=""
PREPARE_ONLY=0
RESET_ADMIN_PASSWORD=0
SERVE_ARGS=()

usage() {
    cat <<'EOF'
用法: ./run.sh [选项] [-- serve 参数]

同步锁定依赖、初始化配置和节点列表、迁移数据库，然后直接启动 WebUI。
在交互式终端无参数运行 ./run.sh 会进入部署菜单；带参数调用保持下列 CLI
行为，非交互无参数调用直接前台启动。

选项:
  --config PATH   使用指定配置文件（默认: NEUOPS_CONFIG /
                  NEU_BOX_WEBUI_CONFIG，或 runtime/config/webui.env）
  --python PATH   指定 Python 3.11+ 解释器绝对路径（临时 run 默认不强制）
  --prepare-only  只完成初始化和数据库迁移，不启动服务
  --reset-admin-password
                  生成并保存新的管理员密码，更新数据库后退出
  -h, --help      显示帮助

示例:
  ./run.sh
  ./run.sh -- --listen 127.0.0.1 --port 25565
  ./run.sh --config /etc/neu-box/webui.env
EOF
}

while (($#)); do
    case "$1" in
        --config)
            (($# >= 2)) || {
                echo "error: --config 需要路径" >&2
                exit 2
            }
            CONFIG_PATH="$2"
            shift 2
            ;;
        --python)
            (($# >= 2)) || {
                echo "error: --python 需要绝对路径" >&2
                exit 2
            }
            PYTHON_INTERPRETER="$2"
            shift 2
            ;;
        --prepare-only)
            PREPARE_ONLY=1
            shift
            ;;
        --reset-admin-password)
            RESET_ADMIN_PASSWORD=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        --)
            shift
            SERVE_ARGS=("$@")
            break
            ;;
        *)
            SERVE_ARGS+=("$1")
            shift
            ;;
    esac
done

if [[ "$CONFIG_PATH" != /* ]]; then
    CONFIG_PATH="$CALLER_DIR/$CONFIG_PATH"
fi

PREPARE_ARGS=(--config "$CONFIG_PATH")
if [[ -n "$PYTHON_INTERPRETER" ]]; then
    PREPARE_ARGS+=(--python "$PYTHON_INTERPRETER")
fi
if ((RESET_ADMIN_PASSWORD)); then
    PREPARE_ARGS+=(--reset-admin-password)
fi
"$SCRIPT_DIR/prepare.sh" "${PREPARE_ARGS[@]}"

if ((RESET_ADMIN_PASSWORD || PREPARE_ONLY)); then
    exit 0
fi

export NEUOPS_PROJECT_ROOT="$PROJECT_DIR"
# 与 prepare/systemd 一致；--config 已按 CALLER_DIR 解析为绝对路径。
cd "$PROJECT_DIR"
echo "[neuops] 启动服务"
exec "$BACKEND_DIR/.venv/bin/python" -m neuops \
    --config "$CONFIG_PATH" serve "${SERVE_ARGS[@]}"
