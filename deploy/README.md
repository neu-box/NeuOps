# deploy：部署、初始化与迁移

`deploy/` 是 NeuOps 源码部署的唯一运维入口。数据库版本 SQL 仍由
`backend/src/neuops/migrations/` 管理，不在这里复制或改写。

| 文件 | 职责 |
|---|---|
| `manage.sh` | 无额外依赖的数字菜单：systemd 安装/启动、临时前台启动、仅初始化/迁移、退出 |
| `install-systemd.sh` | 安装/更新 systemd 服务：前置检查、同步依赖、初始化配置/节点、迁移数据库、生成并替换 unit、enable/start |
| `run.sh` | 源码运行入口：解析 `./run.sh` 参数，调用 `prepare.sh`，再 `exec python -m neuops serve` |
| `prepare.sh` | 初始化：`uv sync --frozen --no-dev`、配置/节点默认文件、稳定 `SECRET_KEY`、随机首次管理员密码、数据库迁移 |
| `migrate-legacy-data.sh` | 从 `/var/lib/neu-box/master`（或指定目录）导入旧 SQLite 与文件；先备份、校验完整性，再迁移并重置管理员密码 |
| `config/master.env.example` | 运行时配置示例 |
| `config/nodes.json.example` | 首次节点列表示例 |
| `systemd/neuops.service` | unit 结构参考；实际安装使用脚本按真实路径生成，不是复制模板 |
| `nginx/neuops.conf.example` | 可选的反代示例；脚本不安装/修改 Nginx |

仓库根的 `run.sh` 是薄转发入口：交互式终端且无参数时进入 `manage.sh` 菜单，
带参数时保持原 CLI，非交互无参数时直接前台启动；调用者工作目录语义不变。

## 菜单

```bash
./run.sh          # 或 deploy/manage.sh
```

- `1` systemd 安装/更新并启动（仅此项使用 sudo/root；会先从当前用户 PATH
  找到 uv 并把绝对路径传给安装器，避免 sudo 重置 PATH）。
- `2` 临时前台启动（当前普通用户执行 `deploy/run.sh`，不 sudo，不停止
  systemd 服务，不 kill 未知进程；端口冲突会失败并提示，Ctrl+C 停止）。
- `3` 仅初始化/迁移数据库（`deploy/run.sh --prepare-only`）。
- `0` 退出。

`deploy/manage.sh` 可直接读取管道输入，便于自动化/临时目录测试；非交互
自动化仍建议直接调用下面的命令。

## 直接运行

```bash
./run.sh                          # 非交互无参数 = 直接前台启动
./run.sh --prepare-only           # 只初始化，不启动
./run.sh -- --listen 127.0.0.1 --port 25565
./run.sh --config /path/webui.env
./run.sh --python /usr/bin/python3 --prepare-only
```

默认配置路径依次读取 `NEUOPS_CONFIG`、`NEU_BOX_WEBUI_CONFIG`，最后才是
`<项目根>/runtime/config/webui.env`。相对 `--config` 仍相对于调用者当前目录。

首次创建配置时生成随机管理员密码；脚本不打印密码/密钥。已有配置中的非空
`SECRET_KEY`、`ADMIN_PASS` 原样保留，节点配置和数据库也不会被覆盖或轮换。

## systemd 安装

普通用户可先预览（不要求 root，不写文件、不建用户、不读配置内容、不调用
修改型 `systemctl`）：

```bash
deploy/install-systemd.sh --dry-run
```

root 安装或重复运行更新：

```bash
sudo deploy/install-systemd.sh
sudo deploy/install-systemd.sh --user neuops
sudo deploy/install-systemd.sh --uv /home/me/.local/bin/uv
sudo deploy/install-systemd.sh --python /usr/bin/python3
sudo deploy/install-systemd.sh --project-dir /srv/neuops
sudo deploy/install-systemd.sh --service-name neuops
sudo deploy/install-systemd.sh --no-start
```

安装器默认优先选择 `/usr/bin/python3`、`/usr/local/bin/python3` 或版本化的
系统 Python 3.11+，而不是直接拿 `PATH` 里的 Conda Python。`--python
/绝对路径/python3` 可显式覆盖，并会传给 `uv sync --python`；显式参数优先于
外层 `UV_PYTHON`。独立临时运行 `deploy/run.sh` 不会强制系统 Python，但也可
用同样的 `--python` 转发给初始化。

默认项目目录是脚本所在仓库，不强制 `/opt`；默认服务账号取 `SUDO_USER`
（非 root）或项目非 root 属主，两者都没有时创建非 root 系统用户 `neuops`。
`--user` 可显式指定；拒绝以 root 运行应用。已有用户/组不会被重建或改写。

支持正常的 root 拥有只读检出（例如 `/opt/neuops` 为 root:root、目录可遍历）：
源码只需服务用户可读；如果服务用户不能写 `backend/.venv`/`backend`，安装器
会以 installer/root 执行 `uv sync` 和初始化，完成后只把 `runtime/` 与
`backend/.venv/` 交给服务用户，不会递归 chown 整个仓库、用户 home 或外置
数据目录。root 同步时强制 `UV_LINK_MODE=copy`，避免 chown `.venv` 波及 uv
共享缓存中的硬链接；`prepare.sh` 固定
`UV_PROJECT_ENVIRONMENT=<项目>/backend/.venv`，不会使用调用终端指向其他
项目的 venv。随后安装器以服务用户实际执行
`backend/.venv/bin/python -m neuops --config ... db status`，验证导入、配置和
数据库读取权限后才写 unit/启动。若源码位于其他用户 `0700` home 等不可遍历
路径，会在停止服务前明确失败（若需要新建服务用户，用户创建后立即做这项
检查）；需要先把源码父目录调整为服务用户可遍历，或改用 `--user` 指定有权限
的属主账号。

安装流程：

1. 检查项目布局、`frontend/dist`、Python 3.11+、uv、systemd manager、服务
   账号和现有外置路径权限；尽量在停止/写入前失败。
2. 已有同名服务存在时先停止，再同步锁定依赖、初始化配置/节点、迁移数据库。
   初始化使用干净的应用环境，只保留 uv/Python 的代理、CA、PATH 等工具变量，
   不会继承终端里指向其他项目的 `NEU_BOX_*` / `NEUOPS_*` 配置。服务用户可写
   `backend/.venv` 时以其身份初始化；root 只读检出则由 installer/root 初始化
   后再交还 runtime 与 `.venv` 权限。
3. 按真实路径生成 unit，必要时用 `/usr/bin/env` 作为固定 launcher 以兼容
   systemd 对特殊字符的限制；路径中的空格、`%`、`$`、引号、反斜杠使用
   systemd 转义，拒绝换行/控制字符。
4. 在写永久 unit 前，用 `systemd-run --wait --collect --pipe` 创建一次性 probe，
   以同一 `User`/`Group`/`WorkingDirectory`/`NoNewPrivileges`/`PrivateTmp`
   执行 `backend/.venv/bin/python -c 'import neuops; import neuops.app'`。
   probe 不启动 Web、不迁移数据、不读取配置秘密；失败则退出，不写 unit、不
   enable/restart。
5. 用 `systemd-analyze verify` 检查临时 unit；备份已有 unit 后同目录原子替换，
   再 `daemon-reload`、`enable`，默认 `restart`。`--no-start` 只安装/启用并
   保持停止。

生成的 unit 使用 `Type=exec`、`Restart=on-failure`、`NoNewPrivileges=true`、
`PrivateTmp=true` 和 `UMask=0027`，不设置会隐藏 `/home` 源码或用户 Python 的
`ProtectHome=true`。`ExecStart` 直接运行 `backend/.venv/bin/python -m neuops
--config <runtime>/config/webui.env serve`，不会在每次服务重启时同步依赖或迁移。

默认运行目录为 `<项目根>/runtime`；unit 默认写入
`/etc/systemd/system/neuops.service`。runtime 根、配置、数据库/附件/备份/日志
目录保持 `0700`，配置文件 `0600`；安装器不会把原有更严格的数据目录放宽。
修改属主使用 `chown -hR`，不跟随符号链接；runtime 子目录若链接到外部数据，
不 chmod/chown 目标，只验证服务用户能否访问。runtime 根本身若是符号链接会
直接拒绝，避免默认递归修改外部数据；如确需外置运行目录，请自行准备权限或
使用直接运行方式。`backend/.venv` 若是符号链接也不会修改其 target，随后用
服务用户验证 Python/导入/数据库权限。
首次没有配置时，随机管理员密码写入 `runtime/config/webui.env`（0600），在该
文件中查看 `ADMIN_PASS`；脚本不会打印密码或密钥。重复安装不会覆盖已有密码、
密钥、节点配置或数据库。

启动失败时脚本返回非零，并提示：

```bash
systemctl status neuops.service
journalctl -u neuops.service -n 100 --no-pager
```

### `203/EXEC` / SELinux 排查

`203/EXEC` 是 systemd 执行 `ExecStart` 阶段失败，不要先当成端口问题。用户
`runuser` 手动导入、`db status` 成功或 `systemd-analyze verify` 通过，都不等于
systemd 一定能 exec 解释器。常见原因是 `backend/.venv/bin/python` 最终指向
用户 Conda 解释器，而该 binary 在 SELinux Enforcing 下带有 `unlabeled_t` 等
systemd 不可执行标签；这不等同于账号 `pengyt` 或 unit 的 `User` 配错。

排查时只读检查、不要关闭 SELinux：

```bash
readlink -f backend/.venv/bin/python
ls -lZ "$(readlink -f backend/.venv/bin/python)"
getenforce 2>/dev/null || true
sudo systemctl status neuops.service
sudo journalctl -u neuops.service -n 100 --no-pager
```

推荐使用发行版 Python 重新初始化/安装（保留现有配置、密钥、节点和数据库）：

```bash
sudo deploy/install-systemd.sh --python /usr/bin/python3
```

安装器会重建到 `backend/.venv`，并在永久 unit 写入前用同一服务用户属性执行
`systemd-run` probe。probe 失败会明确提示并停止，不写新 unit、不 enable/
restart。不要递归 `chcon`/`restorecon` 用户 home 或 Conda，不要关闭 SELinux，
也不要靠 `NoNewPrivileges=false` 绕过。已经处于 active/running 且 `/healthz`
正常的服务无需仅为升级脚本立即重装；下次安装/更新会使用新的 Python 选择和
probe 逻辑。

脚本不会 kill 占用端口的未知进程，不做 HTTP 健康声明，也不安装/修改 Nginx、
防火墙或端口，不管理 worker / sub2api 生命周期。`--unit-dir` 主要用于在 `/tmp`
等临时目录做验证；正式安装请使用默认的 systemd 搜索路径。

## 旧数据迁移

先完成初始化并停止 WebUI，再以有权限读取旧目录的用户运行：

```bash
./run.sh --prepare-only
deploy/migrate-legacy-data.sh [旧数据目录]
```

默认旧目录为 `/var/lib/neu-box/master`。脚本会先备份当前数据库和文件，校验
旧库/暂存库完整性，再替换数据库、复制旧上传/实验文件、执行 `db migrate` 并从
配置重置管理员密码。旧目录不会被删除。数据库结构仍由
`backend/src/neuops/migrations/` 中的 SQL 决定。
