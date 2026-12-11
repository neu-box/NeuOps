#!/usr/bin/env bash
# Install or update the NeuOps systemd service for this source checkout.
#
# This script only owns the NeuOps unit. It does not manage nginx, firewalls,
# ports, workers, sub2api or any unrelated service.
set -Eeuo pipefail
umask 027

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
DEFAULT_PROJECT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd -P)"
CALLER_DIR="$(pwd -P)"
PROJECT_DIR="$DEFAULT_PROJECT_DIR"
SERVICE_USER=""
SERVICE_GROUP=""
SERVICE_HOME=""
SERVICE_NAME="neuops"
UNIT_DIR="/etc/systemd/system"
UV_BIN=""
PYTHON_OVERRIDE=""
START_SERVICE=1
DRY_RUN=0

PYTHON3_BIN=""
PYTHON_OK=0
PYTHON_BIN=""
CONFIG_PATH=""
USER_EXISTS=0
PREPARE_AS_SERVICE_USER=0
TMP_UNIT=""
VERIFY_DIR=""

die() {
    echo "error: $*" >&2
    exit 1
}

cleanup() {
    [[ -n "$TMP_UNIT" ]] && rm -f -- "$TMP_UNIT"
    [[ -n "$VERIFY_DIR" ]] && rm -rf -- "$VERIFY_DIR"
    return 0
}
trap cleanup EXIT

usage() {
    cat <<'EOF'
用法: sudo deploy/install-systemd.sh [选项]
      deploy/install-systemd.sh --dry-run [选项]

安装或更新 NeuOps 的 systemd 服务。默认使用脚本所在仓库作为项目目录，
服务账号默认取 SUDO_USER（非 root）或项目非 root 属主，否则创建 neuops。

选项:
  --project-dir PATH   项目根目录（默认: 本脚本所在仓库）
  --user NAME          运行服务的非 root 用户（已存在则保留，不存在则创建）
  --service-name NAME  服务名（默认: neuops，自动补 .service）
  --uv PATH            uv 可执行文件绝对路径（sudo 重置 PATH 时使用）
  --python PATH        Python 3.11+ 解释器绝对路径（默认优先 /usr/bin/python3 等系统 Python）
  --unit-dir PATH      unit 目录（默认: /etc/systemd/system，主要用于测试）
  --no-start           安装/初始化并启用，但保持服务停止
  --dry-run            只输出计划和 unit，不写文件、不建用户、不改 systemd
  -h, --help           显示帮助

首次没有配置文件时会生成随机管理员密码并写入
<项目>/runtime/config/webui.env（0600）；脚本不会打印密码或密钥。

示例:
  deploy/install-systemd.sh --dry-run
  sudo deploy/install-systemd.sh
  sudo deploy/install-systemd.sh --user neuops --uv /home/me/.local/bin/uv
  sudo deploy/install-systemd.sh --python /usr/bin/python3
  sudo deploy/install-systemd.sh --project-dir /srv/neuops --no-start
EOF
}

while (($#)); do
    case "$1" in
        --project-dir)
            (($# >= 2)) || die "--project-dir 需要路径"
            PROJECT_DIR="$2"
            shift 2
            ;;
        --user)
            (($# >= 2)) || die "--user 需要用户名"
            SERVICE_USER="$2"
            shift 2
            ;;
        --service-name)
            (($# >= 2)) || die "--service-name 需要名称"
            SERVICE_NAME="$2"
            shift 2
            ;;
        --uv)
            (($# >= 2)) || die "--uv 需要绝对路径"
            UV_BIN="$2"
            shift 2
            ;;
        --python)
            (($# >= 2)) || die "--python 需要绝对路径"
            PYTHON_OVERRIDE="$2"
            shift 2
            ;;
        --unit-dir)
            (($# >= 2)) || die "--unit-dir 需要路径"
            UNIT_DIR="$2"
            shift 2
            ;;
        --no-start)
            START_SERVICE=0
            shift
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        --)
            shift
            break
            ;;
        *)
            die "未知参数: $1（使用 --help 查看用法）"
            ;;
    esac
done
(($# == 0)) || die "未知参数: $1"

[[ "$PROJECT_DIR" == /* ]] || PROJECT_DIR="$CALLER_DIR/$PROJECT_DIR"
[[ "$UNIT_DIR" == /* ]] || UNIT_DIR="$CALLER_DIR/$UNIT_DIR"
if [[ -d "$PROJECT_DIR" ]]; then
    PROJECT_DIR="$(cd -- "$PROJECT_DIR" && pwd -P)"
else
    die "项目目录不存在: $PROJECT_DIR"
fi

if [[ "$SERVICE_NAME" != *.service ]]; then
    SERVICE_NAME="${SERVICE_NAME}.service"
fi
[[ "$SERVICE_NAME" =~ ^[A-Za-z0-9][A-Za-z0-9_.@:-]*\.service$ ]] || \
    die "非法服务名: $SERVICE_NAME"
((${#SERVICE_NAME} <= 255)) || die "服务名过长: $SERVICE_NAME"

has_control_chars() {
    local value="$1"
    [[ "$value" == *$'\n'* || "$value" == *$'\r'* || "$value" == *$'\t'* ]] && return 0
    printf '%s' "$value" | LC_ALL=C grep -q '[[:cntrl:]]'
}
has_control_chars "$PROJECT_DIR" && die "项目路径不能包含换行或其他控制字符"
has_control_chars "$UNIT_DIR" && die "unit 目录不能包含换行或其他控制字符"
has_control_chars "$SERVICE_NAME" && die "服务名不能包含控制字符"
if [[ -L "$PROJECT_DIR/runtime" ]]; then
    die "runtime 是符号链接；安装器不会默认递归修改外部数据属权。请改用真实目录，或自行准备外部目录权限后使用 deploy/run.sh"
fi

CONFIG_PATH="$PROJECT_DIR/runtime/config/webui.env"
PYTHON_BIN="$PROJECT_DIR/backend/.venv/bin/python"
UNIT_PATH="$UNIT_DIR/$SERVICE_NAME"

require_layout() {
    local required
    for required in \
        "$PROJECT_DIR/backend/pyproject.toml" \
        "$PROJECT_DIR/backend/uv.lock" \
        "$PROJECT_DIR/backend/src/neuops/__init__.py" \
        "$PROJECT_DIR/frontend/dist/index.html" \
        "$PROJECT_DIR/deploy/config/master.env.example" \
        "$PROJECT_DIR/deploy/config/nodes.json.example" \
        "$PROJECT_DIR/deploy/prepare.sh" \
        "$PROJECT_DIR/deploy/run.sh" \
        "$PROJECT_DIR/content/overview.md"; do
        [[ -e "$required" ]] || die "项目布局不完整，缺少: $required"
    done
    [[ -d "$PROJECT_DIR/content" ]] || die "缺少内容目录: $PROJECT_DIR/content"
    [[ -x "$PROJECT_DIR/deploy/prepare.sh" ]] || die "不可执行: $PROJECT_DIR/deploy/prepare.sh"
}

find_uv() {
    if [[ -n "$UV_BIN" ]]; then
        [[ "$UV_BIN" == /* ]] || die "--uv 必须是绝对路径: $UV_BIN"
        if ((DRY_RUN == 0)); then
            [[ -x "$UV_BIN" ]] || die "uv 不可执行: $UV_BIN"
        fi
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
    UV_BIN=""
}

python_is_supported() {
    local candidate="$1"
    [[ -n "$candidate" && -x "$candidate" ]] || return 1
    "$candidate" -c \
        'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' \
        >/dev/null 2>&1
}

find_python() {
    if [[ -n "$PYTHON_OVERRIDE" ]]; then
        [[ "$PYTHON_OVERRIDE" == /* ]] || \
            die "--python 必须是绝对路径: $PYTHON_OVERRIDE"
        [[ -x "$PYTHON_OVERRIDE" ]] || \
            die "Python 解释器不可执行: $PYTHON_OVERRIDE"
        python_is_supported "$PYTHON_OVERRIDE" || \
            die "Python 解释器需要 3.11+: $PYTHON_OVERRIDE"
        PYTHON3_BIN="$PYTHON_OVERRIDE"
        PYTHON_OK=1
        return
    fi

    # Prefer distribution Python paths for systemd. A user Conda interpreter
    # may work interactively while its executable carries an SELinux label that
    # systemd cannot execute (203/EXEC).
    local candidate path
    for candidate in \
        /usr/bin/python3 \
        /usr/local/bin/python3 \
        /usr/bin/python3.13 \
        /usr/bin/python3.12 \
        /usr/bin/python3.11 \
        /usr/local/bin/python3.13 \
        /usr/local/bin/python3.12 \
        /usr/local/bin/python3.11; do
        if python_is_supported "$candidate"; then
            PYTHON3_BIN="$candidate"
            PYTHON_OK=1
            return
        fi
    done
    for candidate in python3 python3.13 python3.12 python3.11; do
        path="$(type -P "$candidate" 2>/dev/null || true)"
        if python_is_supported "$path"; then
            PYTHON3_BIN="$path"
            PYTHON_OK=1
            return
        fi
    done
    PYTHON3_BIN=""
    PYTHON_OK=0
}

resolve_service_user() {
    local owner requested="$SERVICE_USER"
    owner="$(stat -c '%U' "$PROJECT_DIR")"

    if [[ -z "$requested" ]]; then
        if [[ -n "${SUDO_USER:-}" && "${SUDO_USER}" != "root" ]] && \
            getent passwd "$SUDO_USER" >/dev/null 2>&1; then
            SERVICE_USER="$SUDO_USER"
        elif [[ "$owner" != "root" ]] && getent passwd "$owner" >/dev/null 2>&1; then
            SERVICE_USER="$owner"
        else
            SERVICE_USER="neuops"
        fi
    fi

    [[ -n "$SERVICE_USER" ]] || die "服务用户为空"
    has_control_chars "$SERVICE_USER" && die "非法服务用户: $SERVICE_USER"
    [[ "$SERVICE_USER" =~ ^[A-Za-z0-9_.@-]+$ ]] || \
        die "非法服务用户: $SERVICE_USER"

    local entry
    entry="$(getent passwd "$SERVICE_USER" 2>/dev/null || true)"
    if [[ -n "$entry" ]]; then
        USER_EXISTS=1
        IFS=: read -r _ _ service_uid service_gid _ SERVICE_HOME _ <<<"$entry"
        [[ "$service_uid" != "0" ]] || die "拒绝以 root 运行 NeuOps；请使用 --user 指定非 root 账号"
        local group_entry
        group_entry="$(getent group "$service_gid" 2>/dev/null || true)"
        [[ -n "$group_entry" ]] || die "找不到服务用户的主组 gid=$service_gid"
        IFS=: read -r SERVICE_GROUP _ _ <<<"$group_entry"
    else
        USER_EXISTS=0
        SERVICE_USER="${SERVICE_USER}"
        SERVICE_GROUP="$SERVICE_USER"
        if [[ -z "$SERVICE_HOME" ]]; then
            SERVICE_HOME="/home/$SERVICE_USER"
        fi
    fi

    [[ "$SERVICE_USER" == "root" ]] && die "拒绝以 root 运行 NeuOps"
    [[ "$SERVICE_GROUP" =~ ^[A-Za-z0-9_.@-]+$ ]] || \
        die "非法服务组: $SERVICE_GROUP"
}

create_service_user() {
    ((USER_EXISTS == 0)) || return 0
    local group_entry
    group_entry="$(getent group "$SERVICE_GROUP" 2>/dev/null || true)"
    if [[ -n "$group_entry" ]]; then
        useradd --system --no-create-home --shell /usr/sbin/nologin \
            --gid "$SERVICE_GROUP" "$SERVICE_USER"
    else
        useradd --system --no-create-home --shell /usr/sbin/nologin \
            --user-group "$SERVICE_USER"
    fi
    echo "[neuops] 已创建系统用户: $SERVICE_USER"

    local entry
    entry="$(getent passwd "$SERVICE_USER" 2>/dev/null || true)"
    [[ -n "$entry" ]] || die "创建用户后仍找不到账号: $SERVICE_USER"
    USER_EXISTS=1
    IFS=: read -r _ _ service_uid service_gid _ SERVICE_HOME _ <<<"$entry"
    [[ "$service_uid" != "0" ]] || die "新用户不应是 root"
    local group_name
    group_name="$(getent group "$service_gid" 2>/dev/null | cut -d: -f1)"
    [[ -n "$group_name" ]] || die "找不到新用户主组 gid=$service_gid"
    SERVICE_GROUP="$group_name"
}

as_service_user() {
    runuser -u "$SERVICE_USER" -- "$@"
}

set_private_dir_mode() {
    local path="$1"
    # Never chmod through a symlink into external data.
    if [[ -L "$path" ]]; then
        return 0
    fi
    [[ -d "$path" ]] && chmod 700 "$path"
}

python_needs_launcher() {
    [[ ! "$PYTHON_BIN" =~ ^[A-Za-z0-9/._+@:%$\ =-]+$ ]]
}

probe_systemd_exec() {
    local probe_unit output
    local -a probe_command=("$PYTHON_BIN")
    if python_needs_launcher; then
        [[ -x /usr/bin/env ]] || die "执行入口需要 /usr/bin/env，但该程序不可用"
        probe_command=(/usr/bin/env "$PYTHON_BIN")
    fi
    probe_unit="neuops-probe-$$-$(date +%s)"
    echo "[neuops] systemd 执行预检: $PYTHON_BIN（User=$SERVICE_USER）"
    if ! output="$(systemd-run --quiet --wait --collect --pipe \
        --unit="$probe_unit" \
        --property=Type=exec \
        --property=RuntimeMaxSec=30 \
        --property=User="$SERVICE_USER" \
        --property=Group="$SERVICE_GROUP" \
        --property=WorkingDirectory="$PROJECT_DIR" \
        --property=NoNewPrivileges=yes \
        --property=PrivateTmp=yes \
        --property=UMask=0027 \
        --property=Environment=PYTHONDONTWRITEBYTECODE=1 \
        -- "${probe_command[@]}" -c \
            'import neuops; import neuops.app; print("NEUOPS_OK")' \
        2>&1)"; then
        echo "$output" >&2
        echo "error: systemd 执行预检失败（常见 203/EXEC：解释器路径、用户不可执行或 SELinux 上下文）" >&2
        echo "       检查: journalctl -u $probe_unit -n 50 --no-pager" >&2
        echo "       解释器: readlink -f '$PYTHON_BIN'; ls -lZ '$PYTHON_BIN'" >&2
        echo "       建议保持 SELinux 开启，使用系统 Python 重试: sudo $SCRIPT_DIR/install-systemd.sh --python /usr/bin/python3" >&2
        echo "       未写入/启用永久 unit；服务保持停止" >&2
        exit 1
    fi
    if [[ "$output" != *NEUOPS_OK* ]]; then
        echo "$output" >&2
        die "systemd 执行预检返回了意外结果；未写入/启用永久 unit"
    fi
    echo "[neuops] systemd 执行预检通过"
}

check_service_access() {
    as_service_user test -x "$PROJECT_DIR" || \
        die "服务用户 $SERVICE_USER 无法进入项目目录 $PROJECT_DIR；请让源码父目录可遍历，或改用 --user"
    as_service_user test -x "$PROJECT_DIR/backend" && \
        as_service_user test -r "$PROJECT_DIR/backend/src" || \
        die "服务用户 $SERVICE_USER 无法读取 backend/src；源码只需可读，但当前路径不可访问"
    as_service_user test -r "$PROJECT_DIR/backend/pyproject.toml" || \
        die "服务用户 $SERVICE_USER 无法读取 backend/pyproject.toml"
    as_service_user test -r "$PROJECT_DIR/frontend/dist/index.html" || \
        die "服务用户 $SERVICE_USER 无法读取 frontend/dist/index.html"
    as_service_user test -r "$PROJECT_DIR/content/overview.md" || \
        die "服务用户 $SERVICE_USER 无法读取 content/overview.md"

    # Root-owned checkouts are supported: only runtime and backend/.venv are
    # writable by the service user. If those are not writable yet, prepare as
    # root and hand the generated environment/runtime back afterwards.
    if [[ -e "$PROJECT_DIR/backend/.venv" ]]; then
        if as_service_user test -w "$PROJECT_DIR/backend/.venv"; then
            PREPARE_AS_SERVICE_USER=1
        fi
    elif as_service_user test -w "$PROJECT_DIR/backend"; then
        PREPARE_AS_SERVICE_USER=1
    fi
    if ((PREPARE_AS_SERVICE_USER)); then
        as_service_user test -x "$UV_BIN" || \
            die "服务用户 $SERVICE_USER 无法执行 uv: $UV_BIN；请通过 --uv 指定可执行路径"
    else
        [[ -x "$UV_BIN" ]] || die "uv 不可执行: $UV_BIN"
    fi
}

config_value() {
    local key="$1"
    [[ -f "$CONFIG_PATH" ]] || return 0
    sed -n "s/^[[:space:]]*${key}[[:space:]]*=[[:space:]]*//p" "$CONFIG_PATH" | \
        tail -n 1 | sed -e 's/[[:space:]]*$//' -e 's/^["'\'']//' -e 's/["'\'']$//'
}

check_external_paths() {
    [[ -f "$CONFIG_PATH" ]] || return 0
    local key value path parent
    local writable_keys=(
        NEU_BOX_DB_PATH
        NEU_BOX_NODES_CONFIG
        NEU_BOX_REIMBURSEMENT_DIR
        NEU_BOX_UPLOAD_DIR
        NEU_BOX_EXPERIMENT_LOG_DIR
        NEU_BOX_LOG_DIR
        NEU_BOX_BACKUP_DIR
    )
    local readable_keys=(
        NEUOPS_WEB_DIST
        NEUOPS_CONTENT_DIR
    )

    for key in "${writable_keys[@]}" "${readable_keys[@]}"; do
        value="$(config_value "$key")"
        [[ -n "$value" ]] || continue
        has_control_chars "$value" && die "配置中的 $key 包含控制字符"
        if [[ "$value" != /* ]]; then
            path="$PROJECT_DIR/$value"
        else
            path="$value"
        fi
        case "$path" in
            "$PROJECT_DIR/runtime"|"$PROJECT_DIR/runtime/"*) continue ;;
        esac

        if [[ ! -e "$path" ]]; then
            parent="$(dirname -- "$path")"
            while [[ ! -e "$parent" && "$parent" != "/" ]]; do
                parent="$(dirname -- "$parent")"
            done
            if [[ " ${writable_keys[*]} " == *" $key "* ]]; then
                as_service_user test -w "$parent" || \
                    die "外置路径的父目录对 $SERVICE_USER 不可写: $parent（配置项 $key）；请先创建目录并授权，脚本不会递归修改外置数据目录"
            else
                as_service_user test -x "$parent" || \
                    die "外置路径的父目录对 $SERVICE_USER 不可访问: $parent（配置项 $key）"
            fi
            continue
        fi

        if [[ -d "$path" ]]; then
            as_service_user test -r "$path" && as_service_user test -x "$path" || \
                die "外置目录对 $SERVICE_USER 不可读: $path（配置项 $key）"
            if [[ " ${writable_keys[*]} " == *" $key "* ]]; then
                as_service_user test -w "$path" || \
                    die "外置目录对 $SERVICE_USER 不可写: $path（配置项 $key）；脚本不会递归 chown 外置数据目录"
            fi
        else
            as_service_user test -r "$path" || \
                die "外置文件对 $SERVICE_USER 不可读: $path（配置项 $key）"
            if [[ " ${writable_keys[*]} " == *" $key "* ]]; then
                as_service_user test -w "$path" || \
                    die "外置文件对 $SERVICE_USER 不可写: $path（配置项 $key）"
            fi
        fi
    done
}

require_layout
find_uv
find_python
resolve_service_user

unit_escape() {
    local value="$1" out="" ch hex i
    local LC_ALL=C
    for ((i = 0; i < ${#value}; i++)); do
        ch="${value:i:1}"
        case "$ch" in
            [A-Za-z0-9/._+@:,=-]) out+="$ch" ;;
            *)
                printf -v hex '\\x%02x' "'$ch"
                out+="$hex"
                ;;
        esac
    done
    printf '%s' "$out"
}

render_unit() {
    local exec_words
    exec_words="$(unit_escape "$PYTHON_BIN") -m neuops --config $(unit_escape "$CONFIG_PATH") serve"
    if python_needs_launcher; then
        # systemd 255 rejects quotes/backslashes in the ExecStart executable
        # path. Use a fixed, safe launcher and pass the real Python path as argv.
        [[ -x /usr/bin/env ]] || {
            echo "error: 路径包含 systemd 不支持的特殊字符，且缺少 /usr/bin/env" >&2
            return 1
        }
        exec_words="$(unit_escape /usr/bin/env) $exec_words"
    fi
    cat <<EOF
# Generated by deploy/install-systemd.sh
[Unit]
Description=NeuOps (master)
After=network-online.target
Wants=network-online.target

[Service]
Type=exec
User=$SERVICE_USER
Group=$SERVICE_GROUP
WorkingDirectory=$(unit_escape "$PROJECT_DIR")
EnvironmentFile=$(unit_escape "$CONFIG_PATH")
ExecStart=$exec_words
Restart=on-failure
RestartSec=3
TimeoutStopSec=30
UMask=0027
NoNewPrivileges=true
PrivateTmp=true
# ProtectHome is intentionally not set: source checkouts and user-managed
# Python/uv installations may live below /home.

[Install]
WantedBy=multi-user.target
EOF
}

if ((DRY_RUN)); then
    echo "[dry-run] 项目目录: $PROJECT_DIR"
    echo "[dry-run] 服务: $SERVICE_NAME"
    if ((USER_EXISTS)); then
        echo "[dry-run] 服务用户: $SERVICE_USER（已存在，组 $SERVICE_GROUP）"
    else
        echo "[dry-run] 服务用户: $SERVICE_USER（将创建非 root 系统用户）"
    fi
    echo "[dry-run] unit: $UNIT_PATH"
    echo "[dry-run] 初始化: 服务用户可写 backend/.venv/backend 时以该用户执行，否则由 installer/root 执行后只交接 runtime 与 .venv"
    echo "[dry-run] 依赖: 将执行 uv sync --frozen --no-dev --project $PROJECT_DIR/backend"
    if [[ -n "$UV_BIN" ]]; then
        echo "[dry-run] uv: $UV_BIN"
    else
        echo "[dry-run] uv: 未找到；真实安装会失败，请安装 uv 或使用 --uv /绝对路径/uv"
    fi
    if ((PYTHON_OK)); then
        echo "[dry-run] Python: $PYTHON3_BIN（3.11+）"
    else
        echo "[dry-run] Python: 未找到 3.11+；真实安装会失败"
    fi
    echo "[dry-run] systemd 执行预检: 以服务用户通过 systemd-run 导入 neuops/app（不启动 Web、不读配置秘密）"
    if ((START_SERVICE)); then
        echo "[dry-run] 之后: 备份已有 unit、daemon-reload、enable、restart"
    else
        echo "[dry-run] 之后: 备份已有 unit、daemon-reload、enable，但不启动"
    fi
    echo "[dry-run] 不会创建目录/用户/配置/依赖，不会调用修改型 systemctl，也不会读取配置内容"

    # Unit output is intentionally complete so it can be saved and checked with
    # systemd-analyze verify without running the installer.
    echo "# ---- systemd unit: $UNIT_PATH ----"
    render_unit
    echo "# ---- end systemd unit ----"
    exit 0
fi

[[ "$(id -u)" == "0" ]] || die "安装需要 root；请使用 sudo deploy/install-systemd.sh（预览可用 --dry-run）"
command -v systemctl >/dev/null 2>&1 || die "未找到 systemctl"
command -v runuser >/dev/null 2>&1 || die "未找到 runuser"
command -v useradd >/dev/null 2>&1 || die "未找到 useradd"
command -v systemd-analyze >/dev/null 2>&1 || die "未找到 systemd-analyze"
command -v systemd-run >/dev/null 2>&1 || die "未找到 systemd-run"

systemctl show-environment >/dev/null 2>&1 || \
    die "systemd manager 不可用（systemctl show-environment 失败）"
if ((PYTHON_OK == 0)); then
    die "需要 Python 3.11+；请先安装，或确保 python3 在 PATH 中"
fi
if [[ -z "$UV_BIN" ]]; then
    die "未找到 uv，请先安装: https://docs.astral.sh/uv/，或通过 --uv /绝对路径/uv 指定"
fi

create_service_user
check_service_access
check_external_paths

if systemctl is-active --quiet "$SERVICE_NAME"; then
    echo "[neuops] 停止已有服务: $SERVICE_NAME"
    systemctl stop "$SERVICE_NAME" || \
        die "停止 $SERVICE_NAME 失败；请运行 systemctl status $SERVICE_NAME 检查"
fi

mkdir -p \
    "$PROJECT_DIR/runtime" \
    "$PROJECT_DIR/runtime/config" \
    "$PROJECT_DIR/runtime/data/master/uploads" \
    "$PROJECT_DIR/runtime/data/master/experiment-logs" \
    "$PROJECT_DIR/runtime/data/master/reimbursements" \
    "$PROJECT_DIR/runtime/data/backups" \
    "$PROJECT_DIR/runtime/logs"
chown -hR "$SERVICE_USER:$SERVICE_GROUP" "$PROJECT_DIR/runtime"
# Keep the whole runtime private. Never widen an existing stricter directory;
# the service user owns it and does not need group/other access. Symlinked
# subdirectories are left untouched and only used if permissions already work.
for runtime_dir in \
    "$PROJECT_DIR/runtime" \
    "$PROJECT_DIR/runtime/config" \
    "$PROJECT_DIR/runtime/data" \
    "$PROJECT_DIR/runtime/data/master" \
    "$PROJECT_DIR/runtime/data/master/uploads" \
    "$PROJECT_DIR/runtime/data/master/experiment-logs" \
    "$PROJECT_DIR/runtime/data/master/reimbursements" \
    "$PROJECT_DIR/runtime/data/backups" \
    "$PROJECT_DIR/runtime/logs"; do
    set_private_dir_mode "$runtime_dir"
done
if [[ -f "$CONFIG_PATH" ]]; then
    chmod 600 "$CONFIG_PATH"
fi

PREPARE_HOME="$SERVICE_HOME"
if [[ -z "$PREPARE_HOME" || ! -d "$PREPARE_HOME" ]] || \
    ! as_service_user test -w "$PREPARE_HOME"; then
    PREPARE_HOME="$PROJECT_DIR/runtime"
fi
PREPARE_PATH="$(dirname -- "$UV_BIN"):/usr/local/bin:/usr/bin:/bin"

# Start from a clean application environment: terminal NEU_BOX_*/NEUOPS_*/
# SECRET_KEY/ADMIN_* values must not leak into the migration. Keep only
# tool/proxy/CA settings that uv or Python may legitimately need.
PREPARE_ARGS=(--config "$CONFIG_PATH" --uv "$UV_BIN")
if [[ -n "$PYTHON3_BIN" ]]; then
    PREPARE_ARGS+=(--python "$PYTHON3_BIN")
fi

PREPARE_ENV_ARGS=()
while IFS= read -r name; do
    case "$name" in
        HOME|PATH|LANG|LC_ALL|UV_CACHE_DIR|UV_PROJECT_ENVIRONMENT|NEUOPS_PROJECT_ROOT|NEU_BOX_*|NEUOPS_*|ADMIN_*|SECRET_KEY|db_dir|PYTHONDONTWRITEBYTECODE)
            continue
            ;;
        UV_*|PIP_*|HTTP_PROXY|HTTPS_PROXY|NO_PROXY|ALL_PROXY|http_proxy|https_proxy|no_proxy|all_proxy|SSL_CERT_*|REQUESTS_CA_BUNDLE|CURL_CA_BUNDLE|TMPDIR|TMP|TEMP|GIT_SSL_*|GIT_CONFIG_*)
            PREPARE_ENV_ARGS+=("$name=${!name}")
            ;;
    esac
done < <(compgen -e)

run_prepare() {
    if ((PREPARE_AS_SERVICE_USER)); then
        as_service_user env -i "${PREPARE_ENV_ARGS[@]}" \
            HOME="$PREPARE_HOME" \
            PATH="$PREPARE_PATH" \
            LANG=C.UTF-8 \
            UV_CACHE_DIR="$PROJECT_DIR/runtime/.cache/uv" \
            NEUOPS_PROJECT_ROOT="$PROJECT_DIR" \
            PYTHONDONTWRITEBYTECODE=1 \
            "$PROJECT_DIR/deploy/prepare.sh" "${PREPARE_ARGS[@]}"
    else
        # Root prepare later chowns .venv. Use copies (not hardlinks into the
        # uv shared cache) and override any inherited UV_LINK_MODE.
        env -i "${PREPARE_ENV_ARGS[@]}" \
            HOME="$PROJECT_DIR/runtime" \
            PATH="$PREPARE_PATH" \
            LANG=C.UTF-8 \
            UV_CACHE_DIR="$PROJECT_DIR/runtime/.cache/uv" \
            UV_LINK_MODE=copy \
            NEUOPS_PROJECT_ROOT="$PROJECT_DIR" \
            PYTHONDONTWRITEBYTECODE=1 \
            "$PROJECT_DIR/deploy/prepare.sh" "${PREPARE_ARGS[@]}"
    fi
}

if ((PREPARE_AS_SERVICE_USER)); then
    echo "[neuops] 同步依赖并初始化配置/数据库（用户: $SERVICE_USER）"
else
    echo "[neuops] 同步依赖并初始化配置/数据库（installer root；完成后仅 runtime 和 backend/.venv 交给 $SERVICE_USER）"
fi
if ! run_prepare; then
    echo "error: 初始化失败；服务当前保持停止状态" >&2
    echo "       修复后重新运行本脚本，或检查: systemctl status $SERVICE_NAME" >&2
    exit 1
fi

# prepare may run as root for a root-owned checkout. Hand back only runtime and
# the generated Python environment; never recursively chown the source tree.
chown -hR "$SERVICE_USER:$SERVICE_GROUP" "$PROJECT_DIR/runtime"
for runtime_dir in \
    "$PROJECT_DIR/runtime" \
    "$PROJECT_DIR/runtime/config" \
    "$PROJECT_DIR/runtime/data" \
    "$PROJECT_DIR/runtime/data/master" \
    "$PROJECT_DIR/runtime/data/master/uploads" \
    "$PROJECT_DIR/runtime/data/master/experiment-logs" \
    "$PROJECT_DIR/runtime/data/master/reimbursements" \
    "$PROJECT_DIR/runtime/data/backups" \
    "$PROJECT_DIR/runtime/logs"; do
    set_private_dir_mode "$runtime_dir"
done
if [[ -f "$CONFIG_PATH" ]]; then
    chmod 600 "$CONFIG_PATH"
fi
if ((PREPARE_AS_SERVICE_USER == 0)); then
    [[ -d "$PROJECT_DIR/backend/.venv" ]] || \
        die "初始化后仍缺少 backend/.venv"
    chown -hR "$SERVICE_USER:$SERVICE_GROUP" "$PROJECT_DIR/backend/.venv"
    if [[ -L "$PROJECT_DIR/backend/.venv" ]]; then
        echo "[neuops] 警告: backend/.venv 是符号链接；未修改其指向的外部目录，稍后以服务用户验证访问权限" >&2
    else
        find -P "$PROJECT_DIR/backend/.venv" \
            \( -type d -o -type f \) -exec chmod u+rwX {} +
    fi
fi

# Prove the service account can actually import neuops, load the same config,
# and read the migrated database before writing/starting the unit.
if ! as_service_user env -i \
    HOME="$PREPARE_HOME" \
    PATH="$PREPARE_PATH" \
    LANG=C.UTF-8 \
    NEUOPS_PROJECT_ROOT="$PROJECT_DIR" \
    PYTHONDONTWRITEBYTECODE=1 \
    "$PYTHON_BIN" -m neuops --config "$CONFIG_PATH" db status \
        >/dev/null; then
    die "服务用户 $SERVICE_USER 无法导入 neuops 或读取配置/数据库；请检查源码、runtime、backend/.venv 权限"
fi
echo "[neuops] 服务用户权限验证通过（导入 neuops、读取配置、db status）"

probe_systemd_exec

unit_content="$(render_unit)" || die "无法生成 systemd unit"

VERIFY_DIR="$(mktemp -d "${TMPDIR:-/tmp}/neuops-unit.XXXXXX")"
printf '%s\n' "$unit_content" >"$VERIFY_DIR/$SERVICE_NAME"
if ! systemd-analyze verify "$VERIFY_DIR/$SERVICE_NAME"; then
    die "生成的 unit 未通过 systemd-analyze verify；未写入 $UNIT_PATH"
fi

mkdir -p "$UNIT_DIR"
if [[ -f "$UNIT_PATH" ]]; then
    backup="${UNIT_PATH}.bak.$(date -u +%Y%m%dT%H%M%SZ).$$"
    cp -p "$UNIT_PATH" "$backup"
    echo "[neuops] 已备份原有 unit: $backup"
fi
TMP_UNIT="$(mktemp "$UNIT_DIR/.${SERVICE_NAME}.XXXXXX")"
printf '%s\n' "$unit_content" >"$TMP_UNIT"
chmod 0644 "$TMP_UNIT"
mv -f "$TMP_UNIT" "$UNIT_PATH"
TMP_UNIT=""

echo "[neuops] 已写入 unit: $UNIT_PATH"
systemctl daemon-reload || die "systemctl daemon-reload 失败"
systemctl enable "$SERVICE_NAME" || \
    die "systemctl enable $SERVICE_NAME 失败；请检查 unit 名称和 $UNIT_DIR 是否为 systemd 搜索路径"

if ((START_SERVICE)); then
    if ! systemctl restart "$SERVICE_NAME"; then
        echo "error: 启动 $SERVICE_NAME 失败" >&2
        echo "       检查: systemctl status $SERVICE_NAME" >&2
        echo "       日志: journalctl -u $SERVICE_NAME -n 100 --no-pager" >&2
        echo "       若监听端口被手动启动的旧进程占用，请自行确认并停止；本脚本不会 kill 未知进程" >&2
        exit 1
    fi
    if ! systemctl is-active --quiet "$SERVICE_NAME"; then
        echo "error: $SERVICE_NAME 未处于 active 状态" >&2
        echo "       检查: systemctl status $SERVICE_NAME" >&2
        echo "       日志: journalctl -u $SERVICE_NAME -n 100 --no-pager" >&2
        exit 1
    fi
    echo "[neuops] 服务已启动: $SERVICE_NAME"
else
    echo "[neuops] 服务已安装并启用，但保持停止（--no-start）"
    echo "       启动: systemctl start $SERVICE_NAME"
fi
echo "[neuops] 配置: $CONFIG_PATH（0600；首次密码请查看 ADMIN_PASS）"
echo "[neuops] 状态: systemctl status $SERVICE_NAME"
echo "[neuops] 日志: journalctl -u $SERVICE_NAME -f"
