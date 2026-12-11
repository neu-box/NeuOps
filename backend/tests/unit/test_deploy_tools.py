"""Deployment tool tests that never touch the real runtime or systemd."""

from __future__ import annotations

import getpass
import hashlib
import os
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
DEPLOY_DIR = REPO_ROOT / "deploy"
PYTHON = sys.executable
USER = getpass.getuser()

FAKE_UV = r'''#!/usr/bin/env bash
set -euo pipefail
if [[ -n "${FAKE_UV_LOG:-}" ]]; then
    printf 'UV_PROJECT_ENVIRONMENT=%s\n' "${UV_PROJECT_ENVIRONMENT:-unset}" >> "$FAKE_UV_LOG"
fi
backend=""
while (($#)); do
    case "$1" in
        --project) backend="$2"; shift 2 ;;
        *) shift ;;
    esac
done
mkdir -p "$backend/.venv/bin"
cat > "$backend/.venv/bin/python" <<'INNER'
#!/usr/bin/env bash
if [[ " $* " == *" serve "* ]]; then
    if [[ -n "${FAKE_CWD_LOG:-}" ]]; then
        printf '%s\n' "$PWD" > "$FAKE_CWD_LOG"
    fi
    exit 0
fi
export PYTHONPATH="${FAKE_BACKEND_SRC:-}${PYTHONPATH:+:$PYTHONPATH}"
exec "${FAKE_PYTHON:?}" "$@"
INNER
chmod +x "$backend/.venv/bin/python"
'''


def _write_executable(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def _make_project(root: Path, name: str = "project") -> Path:
    project = root / name
    for directory in (
        "backend",
        "frontend/dist",
        "deploy/config",
        "content",
    ):
        (project / directory).mkdir(parents=True, exist_ok=True)
    (project / "backend/src").symlink_to(
        REPO_ROOT / "backend/src", target_is_directory=True)
    shutil.copy2(REPO_ROOT / "backend/pyproject.toml", project / "backend/")
    shutil.copy2(REPO_ROOT / "backend/uv.lock", project / "backend/")
    shutil.copy2(
        DEPLOY_DIR / "config/master.env.example", project / "deploy/config/")
    shutil.copy2(
        DEPLOY_DIR / "config/nodes.json.example", project / "deploy/config/")
    for script in ("prepare.sh", "run.sh", "manage.sh", "install-systemd.sh"):
        shutil.copy2(DEPLOY_DIR / script, project / "deploy/")
        (project / "deploy" / script).chmod(0o755)
    shutil.copy2(REPO_ROOT / "run.sh", project / "run.sh")
    (project / "run.sh").chmod(0o755)
    (project / "frontend/dist/index.html").write_text("", encoding="utf-8")
    (project / "content/overview.md").write_text("", encoding="utf-8")
    return project


def _fake_bin(root: Path) -> Path:
    bin_dir = root / "bin"
    bin_dir.mkdir()
    _write_executable(bin_dir / "uv", FAKE_UV)
    return bin_dir


def _env(bin_dir: Path | None = None, **extra: str) -> dict[str, str]:
    env = dict(os.environ)
    if bin_dir is not None:
        env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    env.update(extra)
    return env


def _run(
    args: list[os.PathLike[str] | str],
    *,
    cwd: Path,
    env: dict[str, str],
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [os.fspath(item) for item in args],
        cwd=os.fspath(cwd),
        env=env,
        input=input_text,
        text=True,
        capture_output=True,
        timeout=60,
    )


def _snapshot(root: Path) -> dict[str, tuple[object, ...]]:
    result: dict[str, tuple[object, ...]] = {}
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        for name in dirnames + filenames:
            path = Path(directory) / name
            relative = os.fspath(path.relative_to(root))
            if path.is_symlink():
                result[relative] = ("link", os.readlink(path))
            elif path.is_dir():
                result[relative] = (
                    "dir", stat.S_IMODE(path.stat().st_mode))
            else:
                result[relative] = (
                    "file",
                    stat.S_IMODE(path.stat().st_mode),
                    hashlib.sha256(path.read_bytes()).hexdigest(),
                )
    return result


def _extract_unit(output: str) -> str:
    start = output.index("# ---- systemd unit:")
    body = output[output.index("\n", start) + 1:]
    end = body.index("# ---- end systemd unit ----")
    return body[:end].rstrip() + "\n"


def test_manage_menu_branches_exit_and_invalid_input(tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    bin_dir = _fake_bin(tmp_path)
    install_log = tmp_path / "install.log"
    run_log = tmp_path / "run.log"
    sudo_log = tmp_path / "sudo.log"
    _write_executable(
        project / "deploy/install-systemd.sh",
        f'''#!/usr/bin/env bash
printf '%s\\n' "$*" >> {install_log!s}
echo "fake installer"
''',
    )
    _write_executable(
        project / "deploy/run.sh",
        f'''#!/usr/bin/env bash
printf '%s\\n' "$*" >> {run_log!s}
echo "fake run"
''',
    )
    _write_executable(
        bin_dir / "sudo",
        f'''#!/usr/bin/env bash
printf '%s\\n' "$*" >> {sudo_log!s}
exec "$@"
''',
    )
    env = _env(bin_dir)
    manage = project / "deploy/manage.sh"

    result = _run(
        [manage], cwd=tmp_path, env=env, input_text="1\n0\n")
    assert result.returncode == 0, result.stderr
    assert "systemd 安装/更新并启动" in result.stdout
    install_args = install_log.read_text(encoding="utf-8")
    assert f"--uv {bin_dir / 'uv'}" in install_args
    assert f"--project-dir {project}" in install_args
    sudo_args = sudo_log.read_text(encoding="utf-8")
    assert f"--project-dir {project}" in sudo_args
    assert f"--uv {bin_dir / 'uv'}" in sudo_args
    assert not run_log.exists()

    run_log.unlink(missing_ok=True)
    sudo_log.unlink(missing_ok=True)
    install_log.unlink(missing_ok=True)
    result = _run(
        [manage], cwd=tmp_path, env=env, input_text="2\n")
    assert result.returncode == 0, result.stderr
    assert "临时前台启动" in result.stdout
    assert "端口" in result.stdout
    assert run_log.read_text(encoding="utf-8").strip() == ""
    assert not sudo_log.exists()
    assert not install_log.exists()

    result = _run(
        [manage], cwd=tmp_path, env=env, input_text="9\n0\n")
    assert result.returncode == 0
    assert "无效选择: 9" in result.stderr

    run_log.unlink(missing_ok=True)
    result = _run(
        [manage], cwd=tmp_path, env=env, input_text="0\n")
    assert result.returncode == 0
    assert not run_log.exists()


def test_root_run_keeps_noninteractive_cli(tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    run_log = tmp_path / "run.log"
    _write_executable(
        project / "deploy/run.sh",
        f'''#!/usr/bin/env bash
printf '%s\\n' "$*" >> {run_log!s}
''',
    )
    env = _env()
    result = _run([project / "run.sh"], cwd=tmp_path, env=env)
    assert result.returncode == 0, result.stderr
    assert run_log.read_text(encoding="utf-8").strip() == ""

    run_log.unlink()
    result = _run(
        [project / "run.sh", "--prepare-only", "--config", "relative.env"],
        cwd=tmp_path,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert run_log.read_text(encoding="utf-8").strip() == (
        "--prepare-only --config relative.env")


def test_install_dry_run_has_no_side_effects_and_redacts_config(
        tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    config = project / "runtime/config/webui.env"
    config.parent.mkdir(parents=True)
    config.write_text(
        "SECRET_KEY=dry-run-secret-sentinel\n"
        "ADMIN_PASS=dry-run-admin-sentinel\n",
        encoding="utf-8",
    )
    units = tmp_path / "units"
    before = _snapshot(project)
    result = _run(
        [
            project / "deploy/install-systemd.sh",
            "--dry-run",
            "--project-dir", project,
            "--user", USER,
            "--unit-dir", units,
        ],
        cwd=tmp_path,
        env=_env(),
    )
    assert result.returncode == 0, result.stderr
    assert "# ---- systemd unit:" in result.stdout
    assert not units.exists()
    assert _snapshot(project) == before
    assert "dry-run-secret-sentinel" not in result.stdout + result.stderr
    assert "dry-run-admin-sentinel" not in result.stdout + result.stderr


def test_install_dry_run_special_path_unit_verification(
        tmp_path: Path) -> None:
    special = 'project with space % $ " \' \\ end'
    project = _make_project(tmp_path, special)
    (project / "runtime/config").mkdir(parents=True)
    (project / "runtime/config/webui.env").write_text("", encoding="utf-8")
    result = _run(
        [
            project / "deploy/install-systemd.sh",
            "--dry-run",
            "--user", USER,
            "--unit-dir", tmp_path / "units",
        ],
        cwd=tmp_path,
        env=_env(),
    )
    assert result.returncode == 0, result.stderr
    unit = _extract_unit(result.stdout)
    working = next(
        line for line in unit.splitlines()
        if line.startswith("WorkingDirectory=")
    )
    for escaped in ("\\x20", "\\x25", "\\x24", "\\x22", "\\x27", "\\x5c"):
        assert escaped in working
    assert "ExecStart=/usr/bin/env " in unit
    assert '\nUser=' + USER in unit

    verifier = shutil.which("systemd-analyze")
    if verifier is None:
        pytest.skip("systemd-analyze not installed")
    unit_path = tmp_path / "neuops-special.service"
    unit_path.write_text(unit, encoding="utf-8")
    verify = _run([verifier, "verify", unit_path], cwd=tmp_path, env=_env())
    assert verify.returncode == 0, verify.stderr


def test_prepare_preserves_spaced_quoted_secrets(tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    bin_dir = _fake_bin(tmp_path)
    caller = tmp_path / "caller"
    caller.mkdir()
    config = project / "runtime/config/webui.env"
    config.parent.mkdir(parents=True)
    original = (
        'SECRET_KEY = "old secret value"\n'
        "ADMIN_PASS = 'old admin value'\n"
    )
    config.write_text(original, encoding="utf-8")
    result = _run(
        [
            project / "deploy/prepare.sh",
            "--config", config,
            "--uv", bin_dir / "uv",
        ],
        cwd=caller,
        env=_env(
            bin_dir,
            FAKE_BACKEND_SRC=os.fspath(project / "backend/src"),
            FAKE_PYTHON=PYTHON,
            FAKE_UV_LOG=os.fspath(tmp_path / "uv.log"),
            UV_PROJECT_ENVIRONMENT=os.fspath(tmp_path / "wrong-venv"),
        ),
    )
    assert result.returncode == 0, result.stderr
    assert config.read_text(encoding="utf-8") == original
    assert (tmp_path / "uv.log").read_text(encoding="utf-8") == (
        f"UV_PROJECT_ENVIRONMENT={project / 'backend/.venv'}\n")
    assert "old secret value" not in result.stdout + result.stderr
    assert "old admin value" not in result.stdout + result.stderr


def test_relative_config_and_data_paths_use_project_root(
        tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    bin_dir = _fake_bin(tmp_path)
    caller = tmp_path / "caller"
    caller.mkdir()
    config = caller / "relative.env"
    config.write_text(
        'SECRET_KEY = "relative secret"\n'
        'ADMIN_PASS = "relative admin"\n'
        "NEU_BOX_DB_PATH=data/relative.db\n"
        "NEU_BOX_NODES_CONFIG=config/relative-nodes.json\n",
        encoding="utf-8",
    )
    cwd_log = tmp_path / "serve.cwd"
    result = _run(
        [
            project / "deploy/run.sh",
            "--config", "relative.env",
            "--", "--listen", "127.0.0.1", "--port", "1",
        ],
        cwd=caller,
        env=_env(
            bin_dir,
            FAKE_BACKEND_SRC=os.fspath(project / "backend/src"),
            FAKE_PYTHON=PYTHON,
            FAKE_CWD_LOG=os.fspath(cwd_log),
            FAKE_UV_LOG=os.fspath(tmp_path / "uv.log"),
            UV_PROJECT_ENVIRONMENT=os.fspath(tmp_path / "wrong-venv"),
        ),
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "uv.log").read_text(encoding="utf-8") == (
        f"UV_PROJECT_ENVIRONMENT={project / 'backend/.venv'}\n")
    assert (project / "data/relative.db").is_file()
    assert not (caller / "data/relative.db").exists()
    assert (project / "config/relative-nodes.json").is_file()
    assert not (caller / "config/relative-nodes.json").exists()
    assert cwd_log.read_text(encoding="utf-8").strip() == os.fspath(
        project.resolve())
    assert "relative secret" not in result.stdout + result.stderr
    assert "relative admin" not in result.stdout + result.stderr


def test_root_prepare_forces_uv_link_mode_copy(tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "uv.log"
    fake_uv = r'''#!/usr/bin/env bash
set -euo pipefail
printf 'UV_LINK_MODE=%s\n' "${UV_LINK_MODE:-unset}" >> __LOG__
printf 'UV_PROJECT_ENVIRONMENT=%s\n' "${UV_PROJECT_ENVIRONMENT:-unset}" >> __LOG__
printf 'UV_PYTHON=%s\n' "${UV_PYTHON:-unset}" >> __LOG__
printf 'ARGS=%s\n' "$*" >> __LOG__
backend=""
while (($#)); do
    case "$1" in
        --project) backend="$2"; shift 2 ;;
        *) shift ;;
    esac
done
chmod u+w "$backend"
mkdir -p "$backend/.venv/bin"
cat > "$backend/.venv/bin/python" <<INNER
#!/usr/bin/env bash
export PYTHONPATH="$backend/src\${PYTHONPATH:+:\$PYTHONPATH}"
exec __PYTHON__ "\$@"
INNER
chmod +x "$backend/.venv/bin/python"
chmod u-w "$backend"
'''
    fake_uv = fake_uv.replace("__LOG__", os.fspath(log))
    fake_uv = fake_uv.replace("__PYTHON__", shlex.quote(PYTHON))
    _write_executable(bin_dir / "uv", fake_uv)
    _write_executable(
        bin_dir / "id",
        '''#!/usr/bin/env bash
if [[ "${1:-}" == "-u" ]]; then echo 0; exit 0; fi
exec /usr/bin/id "$@"
''',
    )
    _write_executable(bin_dir / "chown", "#!/usr/bin/env bash\nexit 0\n")
    _write_executable(bin_dir / "useradd", "#!/usr/bin/env bash\nexit 0\n")
    _write_executable(
        bin_dir / "runuser",
        '''#!/usr/bin/env bash
set -euo pipefail
while (($#)); do
    case "$1" in
        -u|--user) shift 2 ;;
        --) shift; break ;;
        *) break ;;
    esac
done
exec "$@"
''',
    )
    _write_executable(
        bin_dir / "systemctl",
        '''#!/usr/bin/env bash
case "${1:-}" in
    show-environment) exit 0 ;;
    is-active) exit 3 ;;
    *) exit 0 ;;
esac
''',
    )
    _write_executable(
        bin_dir / "systemd-run",
        '''#!/usr/bin/env bash
echo NEUOPS_OK
''',
    )
    # Force the root-prepare branch: the service user cannot write backend.
    (project / "backend").chmod(0o555)
    env = _env(
        bin_dir,
        UV_LINK_MODE="hardlink",
        UV_PROJECT_ENVIRONMENT=os.fspath(tmp_path / "wrong-venv"),
        UV_PYTHON=os.fspath(tmp_path / "wrong-python"),
        FAKE_BACKEND_SRC=os.fspath(project / "backend/src"),
        FAKE_PYTHON=PYTHON,
    )
    result = _run(
        [
            project / "deploy/install-systemd.sh",
            "--project-dir", project,
            "--user", USER,
            "--unit-dir", tmp_path / "units",
            "--service-name", "neuops-root-prepare-test",
            "--uv", bin_dir / "uv",
            "--python", PYTHON,
            "--no-start",
        ],
        cwd=tmp_path,
        env=env,
    )
    try:
        assert result.returncode == 0, result.stderr
        assert "installer root" in result.stdout
        lines = log.read_text(encoding="utf-8").splitlines()
        assert "UV_LINK_MODE=copy" in lines
        assert f"UV_PROJECT_ENVIRONMENT={project / 'backend/.venv'}" in lines
        assert f"UV_PYTHON={PYTHON}" in lines
        assert any(
            line.startswith("ARGS=") and f"--python {PYTHON}" in line
            for line in lines
        )
        assert "systemd 执行预检通过" in result.stdout
        assert (
            tmp_path / "units/neuops-root-prepare-test.service"
        ).is_file()
    finally:
        (project / "backend").chmod(0o755)


def _write_live_install_fakes(
    tmp_path: Path, *, probe_exit: int = 0,
) -> tuple[Path, Path]:
    bin_dir = tmp_path / "live-bin"
    bin_dir.mkdir()
    log = tmp_path / "live.log"
    fake_uv = r'''#!/usr/bin/env bash
set -euo pipefail
echo "uv sync" >> __LOG__
backend=""
while (($#)); do
    case "$1" in
        --project) backend="$2"; shift 2 ;;
        *) shift ;;
    esac
done
mkdir -p "$backend/.venv/bin"
cat > "$backend/.venv/bin/python" <<INNER
#!/usr/bin/env bash
export PYTHONPATH="$backend/src\${PYTHONPATH:+:\$PYTHONPATH}"
exec __PYTHON__ "\$@"
INNER
chmod +x "$backend/.venv/bin/python"
'''
    fake_uv = fake_uv.replace("__LOG__", os.fspath(log))
    fake_uv = fake_uv.replace("__PYTHON__", shlex.quote(PYTHON))
    _write_executable(bin_dir / "uv", fake_uv)
    _write_executable(
        bin_dir / "id",
        '''#!/usr/bin/env bash
if [[ "${1:-}" == "-u" ]]; then echo 0; exit 0; fi
exec /usr/bin/id "$@"
''',
    )
    _write_executable(bin_dir / "chown", "#!/usr/bin/env bash\nexit 0\n")
    _write_executable(bin_dir / "useradd", "#!/usr/bin/env bash\nexit 0\n")
    _write_executable(
        bin_dir / "runuser",
        '''#!/usr/bin/env bash
set -euo pipefail
while (($#)); do
    case "$1" in
        -u|--user) shift 2 ;;
        --) shift; break ;;
        *) break ;;
    esac
done
exec "$@"
''',
    )
    state = tmp_path / "live.active"
    _write_executable(
        bin_dir / "systemctl",
        f'''#!/usr/bin/env bash
set -euo pipefail
cmd="${{1:-}}"
case "$cmd" in
    show-environment) exit 0 ;;
    is-active) [[ -f {state!s} ]] && exit 0 || exit 3 ;;
    stop) echo "systemctl stop" >> {log!s}; rm -f {state!s} ;;
    restart) echo "systemctl restart" >> {log!s}; touch {state!s} ;;
    start) echo "systemctl start" >> {log!s}; touch {state!s} ;;
    enable|daemon-reload) echo "systemctl $cmd" >> {log!s} ;;
esac
exit 0
''',
    )
    _write_executable(
        bin_dir / "systemd-run",
        f'''#!/usr/bin/env bash
echo "systemd-run $*" >> {log!s}
if (( {probe_exit} != 0 )); then
    echo "probe failed" >&2
    exit {probe_exit}
fi
echo NEUOPS_OK
''',
    )
    return bin_dir, log


def test_installer_defaults_to_system_python(tmp_path: Path) -> None:
    system_python = Path("/usr/bin/python3")
    if not system_python.is_file():
        pytest.skip("/usr/bin/python3 not available")
    check = _run(
        [system_python, "-c",
         "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"],
        cwd=tmp_path,
        env=_env(),
    )
    if check.returncode != 0:
        pytest.skip("/usr/bin/python3 is not 3.11+")

    project = _make_project(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    called = tmp_path / "python3.called"
    _write_executable(
        bin_dir / "python3",
        f'''#!/usr/bin/env bash
echo called >> {called!s}
exit 0
''',
    )
    result = _run(
        [
            project / "deploy/install-systemd.sh",
            "--dry-run",
            "--user", USER,
            "--unit-dir", tmp_path / "units",
        ],
        cwd=tmp_path,
        env=_env(bin_dir),
    )
    assert result.returncode == 0, result.stderr
    assert f"[dry-run] Python: {system_python}" in result.stdout
    assert not called.exists()


def test_systemd_probe_failure_blocks_permanent_unit(tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    bin_dir, log = _write_live_install_fakes(tmp_path, probe_exit=1)
    units = tmp_path / "units"
    result = _run(
        [
            project / "deploy/install-systemd.sh",
            "--project-dir", project,
            "--user", USER,
            "--unit-dir", units,
            "--service-name", "neuops-probe-failure-test",
            "--uv", bin_dir / "uv",
        ],
        cwd=tmp_path,
        env=_env(bin_dir),
    )
    assert result.returncode != 0
    assert "203/EXEC" in result.stderr
    assert not (units / "neuops-probe-failure-test.service").exists()
    lines = log.read_text(encoding="utf-8").splitlines()
    assert any(line.startswith("systemd-run ") for line in lines)
    assert not any(line == "systemctl daemon-reload" for line in lines)
    assert not any(line == "systemctl enable" for line in lines)
    assert not any(line == "systemctl restart" for line in lines)


def test_systemd_probe_success_precedes_unit_enable_and_restart(
        tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    bin_dir, log = _write_live_install_fakes(tmp_path, probe_exit=0)
    units = tmp_path / "units"
    result = _run(
        [
            project / "deploy/install-systemd.sh",
            "--project-dir", project,
            "--user", USER,
            "--unit-dir", units,
            "--service-name", "neuops-probe-success-test",
            "--uv", bin_dir / "uv",
        ],
        cwd=tmp_path,
        env=_env(bin_dir),
    )
    assert result.returncode == 0, result.stderr
    assert (units / "neuops-probe-success-test.service").is_file()
    lines = log.read_text(encoding="utf-8").splitlines()
    probe_index = next(
        index for index, line in enumerate(lines)
        if line.startswith("systemd-run "))
    daemon_index = lines.index("systemctl daemon-reload")
    enable_index = lines.index("systemctl enable")
    restart_index = lines.index("systemctl restart")
    assert probe_index < daemon_index < enable_index < restart_index
    probe = lines[probe_index]
    for token in (
        "--property=Type=exec",
        "--property=RuntimeMaxSec=30",
        "--property=User=",
        "--property=Group=",
        "--property=WorkingDirectory=",
        "--property=NoNewPrivileges=yes",
        "--property=PrivateTmp=yes",
    ):
        assert token in probe
    assert "systemd 执行预检通过" in result.stdout
    assert "RuntimeMaxSec" not in (
        units / "neuops-probe-success-test.service"
    ).read_text(encoding="utf-8")
