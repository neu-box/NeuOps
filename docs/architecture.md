# NeuOps 架构

## 1. 目录与边界

```text
Browser ── page routes ──▶ Vue SPA (frontend/dist)
   │
   └── /api/* ──────────▶ Flask (backend/src/neuops)
                              │
                              ├── SQLite master.db
                              ├── HTTP ──▶ Neu Box Worker (node pool)
                              └── HTTP ──▶ sub2api (public management API)
```

```text
frontend/                    Vue 3 + Vite（独立构建；不进入 Python 包）
├── src/
│   ├── shared/              共享 UI、HTTP、格式化、轮询、全局会话状态
│   │   ├── api/http.js
│   │   ├── ui/              AppShell / Icon / Modal / Stepper / Toasts
│   │   ├── format.js
│   │   ├── composables/polling.js
│   │   └── store.js
│   └── features/
│       ├── auth/            pages/LoginView, SettingsView + api.js
│       ├── users/           pages/AdminUsersView + api.js
│       ├── nodes/           pages/AdminNodesView + components/NodeList + api.js
│       ├── tasks/           pages + components + api.js
│       ├── reimbursements/  pages + components + uploads.js + api.js + composables/
│       ├── discussions/     pages + components + api.js
│       ├── llm/             pages + components + api.js
│       └── dashboard/       pages/DashboardView + api.js
├── test/                    Vue 组件 setup 源码级测试（node 直接执行）
└── dist/                    构建产物（Flask 或 Nginx 托管）

backend/
├── pyproject.toml, uv.lock  后端依赖与锁
├── src/neuops/
│   ├── __main__.py          `python -m neuops`
│   ├── app.py               Flask 应用工厂（API/SPA/内容接口）
│   ├── cli.py               serve / db / admin 命令
│   ├── config.py            配置与项目根路径
│   ├── logging_config.py
│   ├── infra/               共用基础设施
│   │   ├── database.py      SQLite 连接 + schema 契约（不写业务 SQL）
│   │   ├── migrations.py    迁移引擎（checksum/备份）
│   │   ├── cli.py           db status/migrate/check/backup
│   │   ├── sqlite_runtime.py
│   │   ├── crypto.py        SECRET_KEY 派生 Fernet
│   │   └── paths.py         runtime/frontend dist/content 路径
│   ├── migrations/          0001–0013 SQL（历史文件内容/checksum 不变）
│   └── features/
│       ├── auth/            api / permissions / repository / mailer
│       ├── users/           admin API（复用 auth repository）
│       ├── nodes/           pool / config_store / compat / api
│       ├── tasks/           api / service / repository / scripts
│       ├── reimbursements/  api / service / repository / files / export
│       ├── discussions/     api / models / repository
│       └── llm/             api / client / service / store / codex
└── tests/unit/              后端、API、迁移与外部客户端测试

content/                     可编辑 Markdown（概览公告、Codex 教程）
runtime/                     配置、SQLite、私有附件、日志、旧数据
docs/                        架构/API 文档
deploy/                      部署入口、初始化、systemd/nginx/配置示例与迁移工具
```

- **前后端完全分离**：`frontend/` 与 `backend/` 是独立构建/测试单元。
  `frontend/dist` 不进入 Python 包；`backend` 不包含 Vue 源码。
- **后端无 `master` 源码层**：入口统一为 `python -m neuops`。每个业务
  feature 内按 `api`（HTTP/权限/输入）、`service`（业务规则/展示）、
  `repository`（SQL）、`components/scripts/files`（专属实现）组织；
  共用数据库连接/迁移引擎/加密/路径集中在 `infra/`。
- **前端按业务分 feature**：页面与业务组件在 `features/<业务>/`，共享 UI、
  HTTP 客户端、格式化和轮询在 `shared/`。Feature 的 `api.js` 只封装该业务
  端点，页面不直接拼接散落的 URL。
- **项目根路径不依赖 cwd**：`config.project_root()` 从 editable 安装的包位置
  推导仓库根（可用 `NEUOPS_PROJECT_ROOT` 覆盖）；runtime、`frontend/dist`、
  `content/` 都从该根派生，`run.sh`/`deploy/run.sh`/systemd/教程/测试结果一致。

## 2. 路由规则

| 类型 | 路径 | 说明 |
|---|---|---|
| 页面 | `/`、`/tasks`、`/reimbursements`、`/discussions`、`/settings`、`/sub2api`、`/admin/*` | SPA 回退 |
| API | `/api/auth/*`、`/api/tasks/*`、`/api/nodes/*`、`/api/reimbursements/*`、`/api/discussions/*`、`/api/admin/*`、`/api/integrations/*` | JSON，需 session |
| 内容 | `/api/content/overview`、`/api/guides/llm-usage` | 运行时读取 `content/*.md` |
| 健康检查 | `/healthz`、`/api/healthz` | 无需登录 |
| 报账附件 | `/api/reimbursements/<id>/attachments/<aid>/file` | 登录 + 属主/管理员校验后读取 |
| 旧 API 别名 | `/auth/*`、`/nodes/*` | 仅为无页面冲突的旧客户端保留 |

`/tasks`、`/admin/*` 不再注册旧 API 别名：这些路径已是 SPA 页面，保留会
造成无法区分页面与 API。旧客户端必须迁移到 `/api`。worker 与 Go 客户端
不经过 NeuOps 的 Web API，因此不受此变更影响。

实验模块的 `/api/experiments/*`、`/static/uploads/...` 和前端页面已移除；
历史表、日志和文件保留在磁盘/数据库中，但不再注册入口。

## 3. 外部服务

### Neu Box Worker

- 连接信息来自 `nodes.json`；`Nodes_Pool` 定期并发查询 `/status` 并缓存。
- 任务转发只调用 worker 的 `/tasks`、`/tasks/<id>`、`/tasks/<id>/log`、
  `/sandbox/list`、`/sandbox/release` 等现有接口。
- 普通命令保持原协议：JSON `command` 原样提交，Worker 响应字段原样返回。
- 上传脚本：NeuOps 只把固定 launcher 作为公开 `script`，正文放在 Host
  `target.env.NEUOPS_TASK_SCRIPT`；launcher 私有临时文件执行后清理。需要
  Worker 0.5.0 开发线（提交 `b484781` 之后）且任务 schema ≥ 8；旧 0.4.1
  仍可普通命令提交。NeuOps 不升级/修改 worker。
- 节点默认不自动选择；上传脚本必须手动选节点。

### sub2api

- 平级外部 API 服务，单例服务根地址默认 `http://219.216.64.157:59070`，管理员可在 `/admin/sub2api` 持久化修改；环境变量只作首次保存前引导。
- NeuOps 使用公开管理/用户 API 实现：管理员会话连接、上游用户状态/余额/
  分组、NeuOps 本地用户到上游用户的映射、个人 Key 列表/创建/撤销。
- 用户准入来自 `users.sub2api_enabled`，默认拒绝；每次个人请求（含懒开通）
  先检查准入，撤销后立即阻断 NeuOps 访问且不删除映射。该字段不撤销上游已发
  Key/账户，需要彻底停用时应在上游禁用账户或撤销 Key。
- 已验证上游没有可用的 SSO/impersonation 管理接口，因此不声称原生 UI
  免登录。每个本地用户懒开通一个专属上游账户，随机强密码用 SECRET_KEY
  派生密钥加密保存；绝不按邮箱/同名接管或修改已有账户密码。冲突落为
  `conflict`，由管理员显式创建专属账户或用现有密码验证后绑定。
- 管理员可在页面登录一次，后端将 access/refresh token 加密放入
  `sub2api_service_credentials`；也可由服务端环境变量引导。浏览器不持有
  上游管理/用户 token。
- Codex 配置/部署：后端生成统一 `config.toml` 与可直接执行的
  `codex-setup.sh`。下载脚本含当前用户自己解析出的 Key 和管理员保存的 URL，
  使用 `shlex.quote` 安全嵌入；不写入仓库/文档/日志，预览始终遮罩。
- NeuOps 不管理 sub2api 进程、升级、数据库、渠道授权或完整后台；低频功能
  仍在原 sub2api 后台完成，也不实现全协议代理。

## 4. 数据、任务与兼容

- schema 当前为 10。`0001`–`0009` 历史 SQL 原文与 checksum 不变；
  新 `0010_task_submission_scripts.sql` 只给 `task_submissions` 增加
  `submission_kind`（默认 command）、`script_name`、`owner_user_id` 和索引。
  脚本正文不进入本地登记；普通命令仍按原行为保存/公开命令文本。
- 任务列表/详情/提交响应统一经过展示层：移除 `script`、`env`、
  `target_spec`、`raw_request`、`request_body` 等字段；脚本任务使用字段白名单，
  `result` 只保留返回码/超时等，不返回 `stdout`/`stderr`/`log`。日志仅经
  权限接口读取。
- 只要本地记录有 `owner_user_id`，日志/删除就以其 NeuOps 用户 ID 为准，避免
  两人使用相同节点 OS 用户名时串权；不会因历史 `submission_kind=command`
  回退。`NEU_BOX_LOGS_SHARED=1` 只在确认是普通命令时共享日志；Worker 明细读取
  失败、类型不明或脚本任务均拒绝。没有本地元数据的旧任务才保留 OS 标签流程。
  管理员可按现有授权查看。脚本自身打印到日志的密钥无法由列表保护消除；
  Worker 任务数据库仍持有 Host env，HTTP 也不加密，不声称加密传输/存储。
- 旧 `ops_*` 表、`experiments`/`folders` 历史行保留；迁移只新增结构。
  `runtime/data/master/master.db` 与附件目录路径保持兼容。
- 报账金额以 `amount_cents` 整数分保存；状态只有 `draft` / `submitted`。
  普通用户读写均限制本人；管理员可读全体/筛选/汇总/导出，但写操作仍只
  允许记录本人。附件在私有目录（0700/0600），CSV/ZIP 导出独立在 `export.py`。
- 可编辑公告/教程位于 `content/overview.md`、`content/llm-usage.md`，运行时
  读取；概览公告修改后无需重新构建前端。
