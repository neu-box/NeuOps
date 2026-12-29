# NeuOps (Master)

NeuOps 是 Neu Box 的中心节点与 Web 控制台：节点池、任务转发、报账/发票与
支付凭证记录、讨论与投票、用户权限和节点凭据，并提供受准入控制的 sub2api 账户/个人 Key
管理。报账只有草稿/已提交两种状态，不包含审批、财务审核或付款流程。
Worker 与 sub2api 都是与 NeuOps 平级的外部 API 服务；NeuOps 只通过公开
HTTP API 调用它们，不读取其数据库、不维护其进程。

2026-08-25 从 `neu_box` 单体仓库（0.2.2 线）拆分独立维护；Python 包与
项目名为 `neuops`，与 worker 的 HTTP 契约保持不变。`NEU_BOX_*` 环境变量
继续兼容已有部署。

三仓库/服务关系：

| 角色 | 说明 | 版本 |
|---|---|---|
| [neu_box](https://github.com/neu-box/NeuBox) | worker（节点侧设备沙盒）+ 聚合 | 0.3.0+ |
| **NeuOps**（本仓库） | WebUI / master：节点、任务、报账、用户 | 0.2.0+ |
| sub2api | 独立部署的 OpenAI 兼容模型服务（可选） | 外部服务 |

三者只通过 HTTP 契约相交，代码零依赖。NeuOps 不安装、启动、升级或管理
worker / sub2api，也不访问它们除公开 API 以外的数据。

## 架构：前后端分离

```text
frontend/             Vue 3 + Vite 前端源码
├── src/shared/       共享 UI、HTTP、格式化、轮询、会话状态
├── src/features/     按业务：auth/users/nodes/tasks/reimbursements/discussions/llm/dashboard
│   └── reimbursements/composables/  详情页表单/上传控制
├── test/             组件 setup 源码级测试
└── dist/             前端构建产物（不放进 Python 包）
backend/              Flask 后端项目
├── pyproject.toml    后端依赖与锁
├── src/neuops/       入口 python -m neuops
│   ├── app.py        应用工厂：/api、SPA、内容接口
│   ├── cli.py        serve / db / admin 命令
│   ├── infra/        数据库连接、迁移引擎、加密、路径
│   ├── migrations/   0001–0013 SQL
│   └── features/     auth/users/nodes/tasks/reimbursements/discussions/llm
└── tests/unit/       后端/API/迁移/脚本安全测试
content/              overview.md 公告 + llm-usage.md Codex 教程（运行时读取）
docs/                 API 与架构说明
```

**API 路径统一 `/api`。** 页面路由（`/tasks`、`/reimbursements/:id`、
`/admin/users`…）与 API 不再共用路径，也不再通过 `Accept: text/html`
猜测“页面还是 API”：

- 浏览器页面：`/tasks`、`/reimbursements`、`/settings` 等由 SPA 路由处理；
- 业务 API：`/api/auth/*`、`/api/tasks/*`、`/api/nodes/*`、
  `/api/reimbursements/*`、`/api/discussions/*`、`/api/admin/*`、`/api/integrations/*`；
- 健康检查：`/healthz` 与 `/api/healthz`；
- 报账附件：只经 `/api/reimbursements/<id>/attachments/<aid>/file` 读取，
  需要登录并通过属主/管理员校验；不存在公开静态目录。

兼容性：无页面冲突的旧 API 别名 `/auth/*`、`/nodes/*` 暂时保留；
`/tasks`、`/admin/*` 等旧 API 路径已让位给页面路由，旧客户端应迁移到
`/api/*`。实验模块（`/api/experiments/*`、`/static/uploads/*` 和前端页面）
已移除；旧 `experiments`/`folders` 表与历史文件保留，但不再提供入口，也不会
自动删除。worker 协议不在此次变更范围内。

架构细节见 [docs/architecture.md](docs/architecture.md)，API 见
[docs/master-api.md](docs/master-api.md)。

## 编辑公告与共享 LLM 使用教程

概览公告与 Codex 教程集中为两个可编辑 Markdown 文件：

- [content/overview.md](content/overview.md)：概览公告，`/api/content/overview`
  每次请求读取，保存后刷新概览即可生效，**不需要重新构建前端**。
- [content/llm-usage.md](content/llm-usage.md)：Codex 教程，
  `/api/guides/llm-usage`（兼容旧入口）每次请求读取。

支持标题、列表、链接和代码块。部署时保留项目 `content/` 目录。API 地址、
模型和可下载的 Codex 配置由弹窗动态生成，教程和公告中不要写入真实密钥。

## 前端开发与构建

```bash
cd frontend
npm install        # 首次
npm run dev        # :5173，开发代理 /api 与 /healthz 到 :25565
npm run build      # 输出 frontend/dist
```

`frontend/dist/` 已提交仓库，生产运行不需要 Node；只有修改前端时才需要重新
构建。Flask 默认从 `frontend/dist` 读取 SPA，可用 `NEUOPS_WEB_DIST` 指向单独
部署的静态目录。若目录不存在，页面路由返回带构建提示的 503，API 不受影响。

页面：`/` 概览 · `/tasks` 任务（我的队列/主队列/日志） ·
`/reimbursements` 报账（列表 + 新建/详情） · `/discussions` 讨论区 · `/sub2api` 个人模型服务 ·
`/settings` 个人设置（邮箱、节点凭据） · `/admin/users`、`/admin/nodes`、
`/admin/sub2api`（仅管理员）。

生产环境可由 Flask 直接托管 `frontend/dist`，也可使用 Nginx 等网关：静态页面走
`frontend/dist`，仅 `/api/` 与 `/healthz` 转发到后端。示例见
`deploy/nginx/neuops.conf.example`。

### 讨论区

登录用户均可发起纯文字讨论，或在一个讨论里发起一次单选、多选或填空投票。
选择题支持 2～20 个选项，可附加一个选填或必填问题。投票形式和选项发布后固定。
同一账号只计一人，改票会替换原回答。多选占比按参与人数计算，合计可超过 100%。

- 公开评论和汇总对登录用户可见。填空内容仅回答者本人、发起人和管理员可见。
- 可设置自动截止时间。发起人和管理员也能提前关闭讨论、填写或事后补充结论。
  关闭后保留统计和历史，不再接受投票、改票或新评论。
- 用户可删除本人评论。管理员可删除任意评论、置顶或删除整个讨论。

### 报账记录与附件

- 普通用户只能查看/编辑/删除本人记录；`created_by`/owner 由服务端从 session
  注入，不接受请求体篡改。已提交记录本人仍可编辑/删除。
- 管理员可查看全体、按用户筛选、查看汇总并导出 CSV，但不能修改或删除他人
  的财务记录。列表、汇总和 CSV 使用同一套筛选与权限规则，汇总不会只统计
  当前页。
- 金额以整数分保存，对外返回两位小数字符串，汇总无浮点误差。提交时校验
  姓名、学号、项目组、事项、正金额和合法费用日期，并要求至少一份发票和支付凭证；
  差旅类另需因公出差审批表，交通类另需行程单。草稿允许不完整。
- 附件默认单文件 10 MiB、每条记录 20 个，可用
  `NEU_BOX_REIMBURSEMENT_MAX_FILE_BYTES` /
  `NEU_BOX_REIMBURSEMENT_MAX_ATTACHMENTS` 调整。服务端按真实文件签名只接受
  PDF/JPEG/PNG/WebP；审批表另支持 Word（仅下载）。拒绝 SVG/HTML。
- 差旅页面提供 `content/因公出差审批表_示例.doc` 下载与示例图片预览。
- 新建报账可直接一次选择多个附件（可多次选择累加），每个文件
  可单独分类或移除；点击保存/提交时后端自动先创建草稿，再按队列顺序逐个
  上传，全部成功后才写入用户选择的 draft/submitted。不需要先保存草稿再
  上传。已保存记录同样可以批量追加附件。
- 上传失败时保留已保存草稿、已成功附件和失败/未上传队列，可重试；重试
  复用同一记录 ID，不会重复创建记录或重新上传已成功的文件。已提交记录
  补附件失败不会撤销已提交状态。
- 附件保存在私有目录 `runtime/data/master/reimbursements`（目录 `0700`、
  文件 `0600`），随机文件名 + 原文件名元数据；图片在页面内预览，PDF 走
  安全下载。删除记录或附件会清理对应文件。
- 列表支持导出当前筛选结果的 ZIP 压缩包：含 UTF-8 BOM 的
  `报账清单.csv` 和全部对应附件，按记录 ID 与附件类型分类；
  附件名保留中文、去掉路径并加 attachment ID 防重名。普通用户只导出本人，
  管理员可按用户/全体导出，筛选规则与列表一致，不只导当前页。若数据库
  中的附件文件缺失，接口明确返回错误而不是静默漏票。

## 直接运行与部署菜单

目标机需要 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)。仓库已包含
前端构建产物时，不需要 Node。在交互式终端无参数运行会进入数字菜单：

```bash
./run.sh
# 1 = systemd 安装/更新并启动（仅此项使用 sudo/root）
# 2 = 临时前台启动（当前用户，Ctrl+C 停止）
# 3 = 仅初始化/迁移数据库
# 0 = 退出
```

显式运行 `deploy/manage.sh` 也会进入同一菜单。带参数调用
`./run.sh --prepare-only`、`--config ...`、`--reset-admin-password` 或
`-- --listen ...` 时保持原 CLI 行为；脚本/非交互无参数调用不会挂起等待
菜单，而是直接前台启动。自动化场景请直接使用下文的 CLI 或
`deploy/install-systemd.sh`。

```bash
./run.sh
```

`run.sh` 只是 `deploy/run.sh` 的兼容入口，会检查 `frontend/dist`、同步
`backend` 锁定依赖、创建环境和节点配置、生成稳定的 `SECRET_KEY`、迁移数据库，
然后启动 Python 服务。首次创建配置时会生成随机管理员密码并写入
`runtime/config/webui.env`（0600），脚本不会打印密码；请在该文件中查看
`ADMIN_USER` / `ADMIN_PASS`。已有配置中的密码和密钥不会被覆盖或轮换。

### 用户、权限与节点凭据

- 登录页支持自助注册（默认普通用户，必须填写邮箱），可用
  `NEU_BOX_ALLOW_REGISTRATION=0` 关闭；管理员/禁用账号只能由管理员维护。
- 每个用户可为每个节点保存「节点上的 OS 用户名 + 密码」（设置 → 节点凭据）。
  用户名在提交任务时作为 worker 侧 `user_id`；密码 Fernet 加密存于 master，
  仅本人可见，不会发送给 worker。
- 普通任务队列拒绝以 `root` 身份提交；NeuOps 不提供绕过节点授权的入口。
- 当前用户系统尚未经过严格外部安全审计，请勿直接暴露公网。

### 资源状态

在左侧“任务”下方打开“资源状态”，可对比各节点的调度策略、CPU、内存和空闲卡。
卡表按卡号展示 NUMA、保护状态、利用率、显存和使用者，可展开查看进程。
旧 Worker 只上报卡号和忙闲时，页面只展示可用信息。展开“活跃沙盒”可查看明细，属主或管理员可确认销毁沙盒。

页面默认每 5 秒读取 Master 心跳缓存，切到后台时暂停。点击“刷新”可立即查询 Worker。
点击在线机器的“在此提交任务”会打开该机器的新建任务弹窗，仍需手动提交。

### 任务提交与脚本上传

任务页默认显示第一台机器的队列，可在顶部切换节点。“我的队列”和“全部队列”都只显示当前节点的任务。
点击“新建任务”打开弹窗，保留手动选择的节点、卡号和本页输入。仅浏览默认队列时仍须手动选择执行节点。
提交成功后自动收起；失败时保留输入，批量提交只保留失败行以便重试。

- 选择执行节点后，默认“自动分配”，按卡数申请，填 0 可运行纯 CPU 任务。
- 切到“指定卡号”可按 NUMA 分组选卡，至少选一张。占用卡可以排队等待，卡号映射不明确时禁选。
  切换节点或切回“自动分配”会清空指定卡号，保留原来填写的自动分配卡数。
- 队列长命令仅截断预览，详情可展开全文；提交与重跑使用完整命令。
- 可选 `timeout` 放在默认折叠的“危险参数”中，单位为秒。到期强制结束本任务并
  清理沙盒/容器；限时任务可参与窗口调度，获得提前运行的机会，仍受资源和优先级约束。
  省略时不设置任务级时限，但节点管理员上限仍可生效；排队时间不计入执行时限。
- 单条、批量、上传脚本和重跑均遵循同样的超时参数；批量任务固定使用提交时的节点和资源。


任务页支持两种模式：

- **命令**：沿用原行为，命令文本在队列/详情中可见；Worker 响应字段（含校验
  `error`、`priority`、`queue_position`、`timeout`）原样返回。
- **上传脚本**：multipart 上传 UTF-8 Bash 脚本（`.sh`/`.bash`/无扩展名，
  最多 32 KiB，CRLF 归一为 LF）。必须手动选择节点，并使用本人在该节点保存的
  非 root 凭据。其他用户只看到文件名；脚本正文只通过 Worker 的 Host
  `target.env.NEUOPS_TASK_SCRIPT` 传递，不进入 NeuOps 提交登记。公开给 Worker
  的 `script` 是固定、无正文的 launcher（`umask 077` 临时文件、执行后清理、
  禁止 xtrace）。

上传模式需要包含脚本提交与 Host env 的新 Worker（0.5.0 开发线，提交
`b484781` 之后，任务 schema ≥ 8）。旧 0.4.1 仍可提交普通命令，但上传脚本返回
409 且不提交。所有队列/详情响应都会移除脚本正文、环境变量、原始请求字段以及
`result.stdout/stderr/log`；日志只能经权限校验后的日志接口读取。只要本地记录
有 `owner_user_id`，日志/删除归属就以该 NeuOps 用户为准，不会因历史
`submission_kind=command` 或相同节点 OS 用户名而回退；`NEU_BOX_LOGS_SHARED=1`
只在确认是普通命令时共享，Worker 明细读取失败、类型不明或脚本任务均拒绝。
没有本地元数据的旧任务才保留 OS 标签流程。脚本自己打印到日志的密钥仍会出现，
Worker 任务数据库也持有 Host env，HTTP 不加密，请勿在脚本中输出密钥。

节点未显式配置 `node_id` 时，按节点名生成 UUIDv5 稳定逻辑 ID，重启后不会变化；
生成 ID 不写回 `nodes.json`。已有普通记录不需要回填。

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
- **用量与占比**：按北京时间展示今日、近 7 个自然日（含今天）的实际扣费、
  Token 和请求次数。每项占比为本人用量（`/usage/stats`）除以当前 Sub2API
  实例所有用户的同期总量（`/admin/usage/stats`），不是套餐额度消耗率。
  管理员连接不可用时仍可查看本人统计；全池总量缺失或为零时占比显示为「—」。
- **Codex 周额度**：读取 Sub2API 已保存的 OpenAI OAuth 账号周窗口快照，
  展示剩余百分比、重置时间及快照时间（北京时间）。普通用户只见可用分组，
  管理员可在模型服务管理页查看各组。每个上游账号单独显示，多个分组共用
  一份额度时只显示一次，不将不同账号的百分比相加或平均。快照缺失或已过
  重置时间时显示「待更新」。页面刷新只读取快照，不发起模型调用。
- **个人调用记录**：使用本人上游会话按需读取 `/usage`，可按今日、近 7 天或
  近 30 天分页查看。只返回调用时间、模型、密钥 ID、Token、耗时和扣费等
  元数据，不返回请求或响应正文、密钥内容、IP 或其他用户的明细。
- **管理员页面 `/admin/sub2api`**：连接 sub2api 管理员会话；查看上游用户；
  修改状态、余额、允许分组；显式处理映射冲突/解除映射。低频的渠道、上游
  账号授权、复杂统计仍在原 sub2api 后台完成。
  点击上游用户邮箱、「查看用量」或已绑定的 NeuOps 用户名，在侧栏查看该用户
  的今日、近 7 天用量、同期全池占比及调用记录。管理员查询按上游用户 ID
  筛选，不需要本人模型准入，不代登录目标账户，也不展示密钥值和请求正文。
- **用户对齐但不静默接管**：首次访问时，如果本地用户还没有映射，后端用该
  用户的邮箱创建一个专属上游账户，并生成随机强密码加密保存在 NeuOps。
  新账户初始额度默认 `999999999`，可通过 `NEUOPS_SUB2API_INITIAL_BALANCE`
  调整；仅创建时设置，后续访问不会重置余额。余额计费分组的零余额账户
  可能无法调用模型；已有账户由管理员按需调整余额。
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
> 新地址重新登录并校验上游 ID/邮箱，不匹配时明确拒绝。个人 Key 使用弹窗中的
> LLM API Base URL 从该设置自动派生，可手动修改；空值会被后端拒绝。
>
> `sub2api_enabled` 只控制 NeuOps 是否允许访问和懒开通。撤销准入不会自动
> 禁用上游账户或撤销已签发 Key；如需彻底阻断，请在上游禁用账户或撤销 Key。

### 更换 sub2api 地址与多实例边界

当前后端只保存一个 sub2api 服务根地址（`sub2api_service_settings` 的单行
设置），不支持同时配置多个实例。页面接受裸根地址，也接受误填的 `/api/v1`
或 `/v1` 后缀；保存时统一去掉后缀，再派生管理 API `<root>/api/v1` 和公开
模型 API `<root>/v1`。地址实际变化时会清除旧的管理/个人 token 缓存并删除旧
管理连接凭据，管理员需要在新地址重新连接；用户映射、加密的专属账户密码和
上游 Key 不会被自动删除。

- 同一实例只改 IP/端口/域名且数据未变：更新地址后重新连接管理员即可，原
  映射通常可继续使用。
- 换成另一套独立 sub2api：NeuOps 不会复制账户、余额或 Key，也不会自动
  清空旧映射。首次个人请求会用保留的映射凭据尝试登录新实例；若登录失败或
  返回的上游 ID/邮箱与本地映射不一致，会明确拒绝复用并要求管理员显式解除/
  重新绑定。需要迁移账户/余额/Key 时请在 sub2api 侧单独处理。
- 保存新地址后，新下载/新生成的 `config.toml`、`codex-setup.sh` 和使用教程
  会使用新地址；已经下载到客户端或已经部署的旧配置不会自动更新，需要按新
  地址重新下载或手动修改。NeuOps 不会远程修改客户端配置。

### Codex 配置与脚本下载

「共享LLM账号池」的「使用」弹窗显示遮罩后的 `config.toml` 预览，并可在明确点击
后：复制配置、下载 `config.toml`、下载 `codex-setup.sh`。`codex-setup.sh` 由后端
用当前用户自己的上游 token 解析所选 Key，使用 `shlex.quote` 安全嵌入完整 TOML
和管理员保存的 API 地址；特殊字符不会触发 shell 注入或展开。可在目标机器执行
`bash codex-setup.sh`，也可到任务页上传执行。脚本先检查 `codex`/`python3`，
以唯一时间戳 `0600` 备份原配置，备份失败不替换，同目录 `0600` 临时文件后原子
替换；不安装或启动 Codex。下载是唯一把真实 Key 写给浏览器的路径，响应为
attachment/no-store，密钥不写入仓库、文档或日志。

## 配置与数据

默认运行状态收拢在项目 `runtime/`，首次运行自动创建：

```text
runtime/
├── config/webui.env
├── config/nodes.json
├── data/master/master.db
├── data/master/reimbursements/   # 私有报账附件，0700/0600
├── data/master/uploads/          # 历史实验文件，保留但不再提供 URL
├── data/master/experiment-logs/  # 历史实验日志，保留
├── data/backups/
└── logs/
```

`runtime/` 已加入 `.gitignore`。需要外置数据时，在
`runtime/config/webui.env` 中用 `NEU_BOX_DB_PATH` /
`NEU_BOX_REIMBURSEMENT_DIR` 等变量覆盖；
报账附件限额使用 `NEU_BOX_REIMBURSEMENT_MAX_FILE_BYTES` /
`NEU_BOX_REIMBURSEMENT_MAX_ATTACHMENTS`。配置示例见
`deploy/config/master.env.example`。

### 历史迁移与数据兼容

当前 schema 为 13。`0004_ops_tickets.sql` 保留在迁移历史中；已部署数据库的
迁移校验和数据不会被破坏；旧 ops 表及历史行保留在库中，但新版本不再注册
相关 API、页面或后台执行器，也不会主动删除这些数据。
`0006_sub2api_integration.sql` 保存加密后的服务 token 与用户映射，
`0007_sub2api_access.sql` 增加默认拒绝的准入字段；撤销准入不删除映射。
`0009_reimbursements.sql` 新增报账记录与附件元数据表；
`0011_reimbursement_requirements.sql` 增加学号与审批表、行程单附件类型，保留现有附件。
`0012_reimbursement_project_group.sql` 增加项目组，已有记录在下次编辑或提交时补齐。
`0013_discussions.sql` 新增讨论、选项、答卷、选择明细和评论表及索引。
`0010_task_submission_scripts.sql` 只给任务提交登记增加脚本元数据，不修改
旧迁移 checksum，也不保存上传脚本正文。旧 `experiments`/`folders` 表和历史行保留；实验 API、页面、
保存实验按钮与公开上传 URL 已移除。如确认不再需要旧数据，可在独立备份后
人工清理，NeuOps 不会自动执行破坏性删除。

如果数据库中已有旧管理员、配置密码与数据库不一致，或管理员密码丢失：

```bash
./run.sh --reset-admin-password
```

该命令生成新的随机密码，同时更新 `runtime/config/webui.env` 与管理员密码
哈希，然后退出而不启动服务。服务已运行时不需要删除数据库。

只初始化而不启动，或覆盖监听地址：

```bash
./run.sh --prepare-only
./run.sh --python /usr/bin/python3 --prepare-only
./run.sh -- --listen 127.0.0.1 --port 25565
```

底层入口（旧部署命令仍兼容）：

```bash
uv run --project backend python -m neuops \
  --config runtime/config/webui.env serve
uv run --project backend python -m neuops \
  --config runtime/config/webui.env db migrate
```

## 与 worker 的兼容

- 本仓库 `API_VERSION = 2`（`backend/src/neuops/__init__.py`）。
- 心跳读取 worker `/status` 的 `api_version`，低于要求时打 WARNING。
- worker 接口、`/tasks` 与沙盒生命周期记录保持原协议。

| WebUI | 最低 worker |
|---|---|
| 0.2.0 | 0.4.0（`/tasks`，`api_version = 2`） |

worker 侧契约见 neu_box 仓库 `docs/worker-api.md`。

## 测试

```bash
uv sync --frozen --project backend
cd frontend && npm run build && node test/api.test.mjs && \
  node test/utils.test.mjs && node test/log-refresh.test.mjs && \
  node test/device-telemetry.test.mjs && \
  node test/reimbursement-flow.test.mjs && cd ..
uv run --project backend pytest
git diff --check
```

## systemd 托管

`deploy/install-systemd.sh` 会按仓库真实路径生成 unit，完成依赖同步、配置/节点
初始化、数据库迁移、unit 备份和原子替换，然后 `daemon-reload`、开机启用并
启动服务。默认项目目录是脚本所在仓库，不要求 `/opt`；服务账号默认取
`SUDO_USER`（非 root）或项目非 root 属主，否则创建专用非 root 用户。
正常的 root 拥有只读检出也可安装：源码只需服务用户可读，安装器会在需要时
以 root 完成依赖/初始化，然后只交接 `runtime/` 和 `backend/.venv/` 权限，并用
服务用户执行 `db status` 验证，不递归修改整个源码或用户 home。若源码放在
其他用户 `0700` home 等不可遍历路径，会在停止服务前明确失败（新建服务用户
时会在创建后立即检查）。
默认优先使用 `/usr/bin/python3` 等系统 Python 3.11+，而不是直接复用 `PATH`
里的 Conda Python；可用 `--python /usr/bin/python3` 显式指定，显式参数优先于
外层 `UV_PYTHON`。写入永久 unit 前还会用 `systemd-run` 以同一服务用户/目录/
安全属性执行一次只 import `neuops`/`neuops.app` 的临时 probe；probe 失败不会
安装/启用/重启 unit。不会安装 nginx、修改防火墙/端口，也不会管理 worker 或
sub2api。

先以普通用户预览计划和完整 unit（不写文件、不建用户、不调用修改型 systemctl）：

```bash
deploy/install-systemd.sh --dry-run
```

安装或重复运行以更新（root）：

```bash
./run.sh   # 菜单选 1
sudo deploy/install-systemd.sh
sudo deploy/install-systemd.sh --user neuops
sudo deploy/install-systemd.sh --uv /home/me/.local/bin/uv   # sudo 重置 PATH 时
sudo deploy/install-systemd.sh --python /usr/bin/python3     # 推荐系统 Python
sudo deploy/install-systemd.sh --project-dir /srv/neuops --service-name neuops
sudo deploy/install-systemd.sh --no-start   # 初始化/启用，但保持停止
```

默认运行目录是 `<项目根>/runtime`，unit 默认写入
`/etc/systemd/system/neuops.service`。首次没有配置时会生成随机管理员密码并
保存到 `runtime/config/webui.env`（0600），脚本不打印密码/密钥；在该文件中
查看 `ADMIN_PASS`。已有 `SECRET_KEY`、`ADMIN_PASS`、节点配置和数据库不会被
覆盖或轮换。

重复运行会先停止已有的同名 NeuOps 服务，再同步依赖/迁移并重启；前端有变化时
先在构建机执行 `cd frontend && npm ci && npm run build` 并同步
`frontend/dist`。安装后常用命令：

```bash
systemctl status neuops.service
journalctl -u neuops.service -f
sudo systemctl restart neuops.service
```

若启动失败，脚本会返回非零并提示 `systemctl status` / `journalctl`；不会 kill
占用端口的未知进程，也不会声称接口健康。

`203/EXEC` 是 systemd 执行 `ExecStart` 阶段的错误，不是端口问题的默认解释。
账号本身或 `runuser`/`db status` 能运行，不代表 systemd 能 exec 该解释器：
用户 Conda Python 在 SELinux Enforcing 下可能带 `unlabeled_t` 标签。排查时
保持 SELinux 开启：

```bash
readlink -f backend/.venv/bin/python
ls -lZ "$(readlink -f backend/.venv/bin/python)"
getenforce 2>/dev/null || true
sudo journalctl -u neuops.service -n 100 --no-pager
```

推荐用系统 Python 重新安装（保留已有配置/密钥/节点/数据库）：

```bash
sudo deploy/install-systemd.sh --python /usr/bin/python3
```

安装器的 `systemd-run` probe 会在写 unit 前发现这类 exec 问题；失败时明确
提示并停止，不写新 unit、不 enable/restart。不要递归 `chcon`/`restorecon`
用户 home 或 Conda，不要关闭 SELinux，也不要通过关闭 `NoNewPrivileges` 绕过。
当前已处于 active/running 且 `/healthz` 正常的服务不需要仅为升级脚本立即
重装；下次安装/更新会自动使用新的 Python 选择和 probe 逻辑。

## 版本规则

- 版本号：`backend/src/neuops/__init__.py` 的 `__version__`
- `API_VERSION` 仅在破坏性变更时 +1（包名改为 `neuops` 不改变 worker 契约）
- 通过 Git 提交和 `uv.lock` 固定源码与依赖版本，不维护打包版本
