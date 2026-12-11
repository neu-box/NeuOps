#!/usr/bin/env bash
# Small dependency-free menu for source deployments.
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
PROJECT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd -P)"

usage() {
    cat <<'EOF'
用法: deploy/manage.sh

数字菜单：
  1  systemd 安装/更新并启动（仅此选项使用 sudo/root）
  2  临时前台启动（当前普通用户运行 deploy/run.sh，Ctrl+C 停止）
  3  仅初始化/迁移数据库（deploy/run.sh --prepare-only）
  0  退出

也可通过管道输入数字，便于测试。非交互场景请直接使用
deploy/run.sh、deploy/install-systemd.sh 等命令。
EOF
}

while (($#)); do
    case "$1" in
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "error: 未知参数: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

find_uv() {
    local candidate
    if candidate="$(type -P uv 2>/dev/null)" && \
        [[ -n "$candidate" && "$candidate" == /* ]]; then
        printf '%s\n' "$candidate"
        return 0
    fi
    for candidate in \
        "${HOME:-}/.local/bin/uv" \
        "${HOME:-}/.cargo/bin/uv" \
        /usr/local/bin/uv \
        /usr/bin/uv; do
        if [[ -n "$candidate" && -x "$candidate" ]]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

run_systemd_install() {
    local uv_bin
    if ! uv_bin="$(find_uv)"; then
        echo "error: 当前用户 PATH/常见目录中未找到 uv" >&2
        echo "       请先安装 uv，或直接运行:" >&2
        echo "       sudo $SCRIPT_DIR/install-systemd.sh --uv /绝对路径/uv" >&2
        return 1
    fi
    echo "[manage] 使用 uv: $uv_bin"
    echo "[manage] 通过 systemd 安装/更新并启动 NeuOps"
    local install_cmd=( "$SCRIPT_DIR/install-systemd.sh" --project-dir "$PROJECT_DIR" --uv "$uv_bin" )
    if [[ "$(id -u)" == "0" ]]; then
        "${install_cmd[@]}"
    else
        command -v sudo >/dev/null 2>&1 || {
            echo "error: 未找到 sudo；请以 root 运行 install-systemd.sh" >&2
            return 1
        }
        sudo "${install_cmd[@]}"
    fi
}

run_temporary() {
    echo "[manage] 临时前台启动；不会 sudo，不会停止 systemd 服务或 kill 未知进程"
    echo "[manage] 若端口已被其他服务占用，启动会失败；请自行确认并处理，Ctrl+C 停止"
    exec "$SCRIPT_DIR/run.sh"
}

run_prepare() {
    echo "[manage] 仅初始化配置/节点并迁移数据库"
    "$SCRIPT_DIR/run.sh" --prepare-only
}

while true; do
    cat <<'EOF'

NeuOps 部署菜单
  1) systemd 安装/更新并启动
  2) 临时前台启动（Ctrl+C 停止）
  3) 仅初始化/迁移数据库
  0) 退出
EOF
    printf '请选择 [0-3]: '
    if ! IFS= read -r choice; then
        echo
        exit 0
    fi
    case "$choice" in
        1)
            if ! run_systemd_install; then
                echo "[manage] systemd 安装未完成" >&2
            fi
            ;;
        2)
            run_temporary
            ;;
        3)
            if ! run_prepare; then
                echo "[manage] 初始化未完成" >&2
            fi
            ;;
        0|q|Q)
            exit 0
            ;;
        *)
            echo "无效选择: $choice（请输入 0-3）" >&2
            ;;
    esac
done
