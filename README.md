# NeuOps (Master)

NeuOps 是 Neu Box 的中心节点与 Web 控制台：节点池、任务转发、实验记录、
用户权限和节点凭据，并提供受准入控制的 sub2api 账户/个人 Key 管理。
Worker 与 sub2api 都是与 NeuOps 平级的外部 API 服务；NeuOps 只通过公开
HTTP API 调用它们，不读取其数据库、不维护其进程。

2026-08-25 从 `neu_box` 单体仓库（0.2.2 线）拆分独立维护；Python 包与
项目名为 `neuops`，与 worker 的 HTTP 契约保持不变。`NEU_BOX_*` 环境变量
继续兼容已有部署。

三仓库/服务关系：

| 角色 | 说明 | 版本 |
|---|---|---|
| [neu_box](https://github.com/neusbox/neu_box) | worker（节点侧设备沙盒）+ 聚合 | 0.3.0+ |
| **NeuOps**（本仓库） | WebUI / master：节点、任务、实验、用户 | 0.2.0+ |
| [neu_box_goClient](https://github.com/neusbox/neu_box_goClient) | Go 客户端 `neu-sbox`（直连 worker） | 0.2.0+ |
| sub2api | 独立部署的 OpenAI 兼容模型服务（可选） | 外部服务 |

三者只通过 HTTP 契约相交，代码零依赖。NeuOps 不安装、启动、升级或管理
worker / sub2api，也不访问它们除公开 API 以外的数据。

## 架构：前后端分离

```text
web/                  Vue 3 + Vite 前端源码
└── dist/             前端构建产物（独立目录，不放进 Python 包）
src/neuops/           Flask 后端 Python 包
├── master/factory.py 应用工厂：显式注册 /api 与 SPA 回退
├── master/cli.py     CLI / waitress 启动 / 管理员恢复
├── master/api/       HTTP 业务边界（认证、任务、节点、实验、用户、集成）
├── master/services/  数据与业务服务（SQLite、节点池、邮件、凭据加密）
└── master/clients/   平级外部服务的独立 HTTP 客户端（sub2api）
tests/unit/           后端/API/外部客户端测试
docs/                 API 与架构说明
```

**API 路径统一 `/api`。** 页面路由（`/tasks`、`/experiments/:id`、
`/admin/users`…）与 API 不再共用路径，也不再通过 `Accept: text/html`
猜测“页面还是 API”：

- 浏览器页面：`/tasks`、`/experiments`、`/settings` 等由 SPA 路由处理；
- 业务 API：`/api/auth/*`、`/api/tasks/*`、`/api/nodes/*`、
  `/api/experiments/*`、`/api/admin/*`、`/api/integrations/*`；
- 健康检查：`/healthz` 与 `/api/healthz`；
- 历史实验图片：继续使用 `/static/uploads/...`（数据中已保存的 URL 不变）。

兼容性：无页面冲突的旧 API 别名 `/auth/*`、`/nodes/*` 暂时保留；
`/tasks`、`/experiments/*`、`/admin/*` 等旧 API 路径已让位给页面路由，
旧客户端应迁移到 `/api/*`。worker 协议不在此次变更范围内。

架构细节见 [docs/architecture.md](docs/architecture.md)，API 见
[docs/master-api.md](docs/master-api.md)。

## 编辑共享 LLM 账号池使用教程

直接编辑 [docs/llm-usage.md](docs/llm-usage.md)，支持标题、列表、链接和代码块。
用户重新打开「使用」弹窗即可读取最新内容，无需重新构建前端或重启服务。
部署时保留项目的 `docs/llm-usage.md`。API 地址、模型和可下载的 Codex
配置由弹窗动态生成，教程中不要写入真实密钥。文档内容由项目维护者管理。

## 前端开发与构建

```bash
cd web
npm install        # 首次
npm run dev        # :5173，开发代理 /api（及 /static/uploads、/healthz）到 :25565
npm run build      # 输出 web/dist
```

`web/dist/` 已提交仓库，生产运行不需要 Node；只有修改前端时才需要重新构建。
Flask 默认从 `web/dist` 读取 SPA，可用 `NEUOPS_WEB_DIST` 指向单独部署的
静态目录。若目录不存在，页面路由返回带构建提示的 503，API 不受影响。

页面：`/` 概览 · `/tasks` 任务（我的队列/主队列/日志） ·
`/experiments` 实验（列表 + 详情） · `/sub2api` 个人模型服务 ·
`/settings` 个人设置（邮箱、节点凭据） · `/admin/users`、`/admin/nodes`、
`/admin/sub2api`（仅管理员）。

生产环境可由 Flask 直接托管 `web/dist`，也可使用 Nginx 等网关：静态页面走
`web/dist`，仅 `/api/`、`/static/uploads/`、`/healthz` 转发到 master。示例见
`deploy/nginx/neuops.conf.example`。

## 直接运行

目标机需要 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)。仓库已包含
前端构建产物时，不需要 Node：

```bash
./run.sh
```

`run.sh` 会检查 `web/dist`、同步锁定依赖、创建环境和节点配置、生成稳定的
`SECRET_KEY`、迁移数据库，然后启动 Python 服务。测试阶段默认管理员账号为
`admin`，密码为 `231415926@qq.com`，公告中也会直接显示该信息。

### 用户、权限与节点凭据

- 登录页支持自助注册（默认普通用户，必须填写邮箱），可用
  `NEU_BOX_ALLOW_REGISTRATION=0` 关闭；管理员/禁用账号只能由管理员维护。
- 每个用户可为每个节点保存「节点上的 OS 用户名 + 密码」（设置 → 节点凭据）。
  用户名在提交任务时作为 worker 侧 `user_id`；密码 Fernet 加密存于 master，
  仅本人可见，不会发送给 worker。
- 普通任务队列拒绝以 `root` 身份提交；NeuOps 不提供绕过节点授权的入口。
- 当前用户系统尚未经过严格外部安全审计，请勿直接暴露公网。

### 邮箱与验证码登录

- 新用户注册必须填写邮箱；旧用户可在「设置 → 邮箱」补充。
- 登录页支持密码登录和邮箱验证码登录；验证码默认 10 分钟有效。
- QQ SMTP 必须使用授权码，不是 QQ 登录密码：

```bash
NEUOPS_SMTP_HOST=smtp.qq.com
NEUOPS_SMTP_PORT=465
NEUOPS_SMTP_USER=your@qq.com
NEUOPS_SMTP_PASSWORD=QQ邮箱授权码
NEUOPS_SMTP_FROM=your@qq.com
NEUOPS_SMTP_USE_SSL=1
```

## sub2api 账户与个人 Key 管理

sub2api 是独立运行的外部 API 服务（默认管理 API
`http://219.216.64.157:59070/api/v1`）。NeuOps 不复刻其完整后台，只实现当前业务
需要的核心闭环：

- **准入默认拒绝**：`users.sub2api_enabled` 默认 `0`。只有 NeuOps 管理员可
  在「用户管理」中授予/撤销；注册和普通资料接口不能自授。
- **普通用户页面 `/sub2api`**：余额、额度、可用分组、个人 Key 列表/创建/
  撤销。每次请求（包括首次懒开通）都检查准入；撤销后立即 403，不发上游
  请求、不创建账户，本地映射数据保留。
- **管理员页面 `/admin/sub2api`**：连接 sub2api 管理员会话；查看上游用户；
  修改状态、余额、允许分组；显式处理映射冲突/解除映射。低频的渠道、上游
  账号授权、复杂统计仍在原 sub2api 后台完成。
- **用户对齐但不静默接管**：首次访问时，如果本地用户还没有映射，后端用该
  用户的邮箱创建一个专属上游账户，并生成随机强密码加密保存在 NeuOps。
  若上游已存在同邮箱账户，则记录为 `conflict`，绝不按邮箱/同名接管，也
  绝不修改已有账户密码。管理员可显式创建专属账户，或输入该上游账户当前
  密码进行一次验证后绑定（只保存加密密码用于后端登录，不改密码）。
- **身份代理边界**：上游没有提供可用的 SSO/impersonation 管理接口，因此
  NeuOps 不声称原生 sub2api UI 自动登录；个人 Key 操作由后端使用专属账户
  的加密凭据登录并获取短时用户 token，浏览器不接触上游管理/用户 token。
- **服务凭据**：管理员在 NeuOps 页面输入上游管理员邮箱/密码一次，后端登录
  后将 access/refresh token 用 `SECRET_KEY` 派生的 Fernet 密钥加密存入专属
  integration 表；也可用服务端环境变量引导首次连接。凭据不写入文档、
  不返回浏览器、不打印日志。
- **维护边界**：NeuOps 不安装、启动、升级、重启或管理 sub2api，不访问其
  数据库或源码，不做完整 API 代理。

服务根地址默认 `http://219.216.64.157:59070`，管理员可在 `/admin/sub2api`
编辑并持久化到数据库（无需先连接上游）。首次保存前也可用环境变量覆盖管理
API；保存后以后台设置为准：

```bash
# 首次保存前可选：管理 API 根路径。
# 写入后台设置后以数据库中的服务根地址为准。
NEUOPS_SUB2API_ADMIN_BASE_URL=http://219.216.64.157:59070/api/v1
NEUOPS_SUB2API_TIMEOUT=15
# 可选：首次连接引导。也可在 /admin/sub2api 页面输入，登录后只保存加密 token。
# NEUOPS_SUB2API_ADMIN_EMAIL=
# NEUOPS_SUB2API_ADMIN_PASSWORD=
```

> sub2api 更换地址后，可在 `/admin/sub2api` 保存新的服务根地址；系统清理
> 管理/个人 token 缓存并要求重新连接，但保留用户映射和加密凭据。后续请求会在
> 新地址重新登录并校验上游 ID/邮箱，不匹配时明确拒绝。个人 Key/部署弹窗中的
> LLM API Base URL 从该设置自动派生，可手动修改；空值会被后端拒绝。
>
> `sub2api_enabled` 只控制 NeuOps 是否允许访问和懒开通。撤销准入不会自动
> 禁用上游账户或撤销已签发 Key；如需彻底阻断，请在上游禁用账户或撤销 Key。

## 配置与数据

默认运行状态收拢在项目 `runtime/`，首次运行自动创建：

```text
runtime/
├── config/webui.env
├── config/nodes.json
├── data/master/master.db
├── data/master/uploads/
├── data/master/experiment-logs/
├── data/backups/
└── logs/
```

`runtime/` 已加入 `.gitignore`。需要外置数据时，在
`runtime/config/webui.env` 中用 `NEU_BOX_DB_PATH` / `NEU_BOX_UPLOAD_DIR` /
`NEU_BOX_EXPERIMENT_LOG_DIR` 等变量覆盖。配置示例见
`deploy/config/master.env.example`。

### 历史迁移与数据兼容

`0004_ops_tickets.sql` 保留在迁移历史中（SQLite schema_version = 7）；
已部署数据库的迁移校验和数据不会被破坏；旧 ops 表及历史行保留在库中，
但新版本不再注册相关 API、页面或后台执行器，也不会主动删除这些数据。
`0006_sub2api_integration.sql` 保存加密后的服务 token 与用户映射，
`0007_sub2api_access.sql` 增加默认拒绝的准入字段；撤销准入不删除映射。
如确认不再需要旧 ops 数据，可在独立备份后人工清理，NeuOps 不会自动执行
破坏性删除。

如果数据库中已有旧管理员、配置密码与数据库不一致，或管理员密码丢失：

```bash
./run.sh --reset-admin-password
```

该命令生成新的随机密码，同时更新 `runtime/config/webui.env` 与管理员密码
哈希，然后退出而不启动服务。服务已运行时不需要删除数据库。

只初始化而不启动，或覆盖监听地址：

```bash
./run.sh --prepare-only
./run.sh -- --listen 127.0.0.1 --port 25565
```

底层入口（旧部署命令仍兼容）：

```bash
uv run python -m neuops.master --config runtime/config/webui.env serve
uv run python -m neuops.master.app --config runtime/config/webui.env db migrate
```

## 与 worker 的兼容

- 本仓库 `API_VERSION = 2`（`src/neuops/__init__.py`）。
- 心跳读取 worker `/status` 的 `api_version`，低于要求时打 WARNING。
- worker 接口、`/tasks` 与沙盒生命周期记录保持原协议。

| WebUI | 最低 worker |
|---|---|
| 0.2.0 | 0.4.0（`/tasks`，`api_version = 2`） |

worker 侧契约见 neu_box 仓库 `docs/worker-api.md`。

## 测试

```bash
uv sync --frozen
cd web && npm run build && node test/api.test.mjs && cd ..
uv run pytest
```

## systemd 托管

仓库提供 `deploy/systemd/neuops.service` 示例（假定仓库位于
`/opt/neuops`）：

```bash
cd /opt/neuops
uv sync --frozen --no-dev
sudo install -d -o neuops -g neuops /opt/neuops/runtime
sudo -u neuops ./run.sh --prepare-only

sudoedit /opt/neuops/runtime/config/webui.env
sudo install -m 0644 deploy/systemd/neuops.service \
  /etc/systemd/system/neuops.service
sudo systemctl daemon-reload
sudo systemctl enable --now neuops.service
```

更新源码后（前端有变化时先在构建机执行 `cd web && npm ci && npm run build`
并同步 `web/dist`）：

```bash
git pull --ff-only
uv sync --frozen --no-dev
sudo -u neuops .venv/bin/python -m neuops.master \
  --config runtime/config/webui.env db migrate
sudo systemctl restart neuops.service
```

## 版本规则

- 版本号：`src/neuops/__init__.py` 的 `__version__`
- `API_VERSION` 仅在破坏性变更时 +1（包名改为 `neuops` 不改变 worker 契约）
- 通过 Git 提交和 `uv.lock` 固定源码与依赖版本，不维护打包版本
