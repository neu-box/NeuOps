# NeuOps (Master) API

NeuOps 对浏览器前端（Vue SPA，构建产物在 `frontend/dist/`）暴露的 HTTP JSON
接口。基础路径：`http://<master-host>:25565`。

**前端与 API 分离**：所有业务 API 固定为 `/api/*`；`/tasks`、`/reimbursements`、
`/admin/users` 等是 SPA 页面，不再兼作 API，也不使用 `Accept` 头分流。

> Go 客户端（neu_box_goClient）不经过 NeuOps：它直连 worker 的
> `NEU_BOX_URL`（见 neu_box 仓库 `docs/worker-api.md`）。

**认证**：除 `/auth/login`、`/api/auth/login`、`/auth/register*`、
`/api/auth/register*`、`/api/auth/me`、`/healthz`、`/api/healthz`、静态资源外，
所有接口要求 session 登录（cookie）。

**权限**：
- 普通用户：查看/操作自己提交的任务、管理自己的报账记录与节点凭据；获得
  `sub2api_enabled` 准入后可管理自己的模型服务账户/密钥。
- 管理员：额外可删任意任务、查看全体报账记录并筛选/汇总/导出、增删节点、
  用户管理、模型服务连接与上游用户管理；只有管理员能授予/撤销
  `sub2api_enabled`。管理员不能修改或删除他人的报账记录。
- 任务日志（`/api/tasks/<id>/log`）仅任务属主或管理员可看；
  `NEU_BOX_LOGS_SHARED=1` 仅对普通命令任务放开。只要本地记录有
  `owner_user_id`，日志/删除归属就以该 NeuOps 用户为准，不会因 metadata.kind
  或相同节点 OS 用户名回退；共享日志开启但 Worker 明细读取失败、类型不明或
  是脚本任务时仍拒绝转发。没有本地元数据的旧任务才按 OS 用户名标签判断。
- 自助注册默认开放（`NEU_BOX_ALLOW_REGISTRATION=1`），仅创建普通用户。

**API 版本**：`/healthz` 和 `/api/healthz` 返回的 `api_version` 当前为 `2`。
仅破坏性变更时 +1；新增字段/端点不升版本。

## 旧路径兼容

无页面冲突的旧 API 别名仍可用：`/auth/*` ↔ `/api/auth/*`，
`/nodes/*` ↔ `/api/nodes/*`。`/tasks`、`/admin/*` 的旧 API 路径已移除
（这些路径现在是 SPA 页面）；旧客户端应迁移到 `/api/*`。实验 API
`/api/experiments/*` 与公开上传 URL `/static/uploads/*` 已移除，历史数据保留。

## 认证

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/auth/register` | 自助注册 `{username, password, email}`（邮箱必填，成功后自动登录）；开关关闭 403 |
| GET | `/api/auth/register` | 注册开关状态 `{allowed}` |
| POST | `/api/auth/login` | `{username, password}` → 建立 session |
| POST | `/api/auth/email-code` | `{email}` → 发送 6 位邮箱验证码（不泄露邮箱是否存在） |
| POST | `/api/auth/email-login` | `{email, code}` → 邮箱验证码登录 |
| PUT | `/api/auth/email` | 登录用户补充/修改自己的邮箱；邮箱唯一 |
| GET | `/api/auth/me` | 当前用户；未登录 401 |
| POST | `/api/auth/logout` | 注销 |
| PUT | `/api/auth/password` | `{old_password, new_password}` |

### 节点凭据（节点 OS 用户名 + 密码，仅本人）

WebUI 用户名不一定等于节点 OS 用户名。每个用户可为每个节点维护自己的
OS 账号；提交任务时以凭据用户名作为 worker 侧 `user_id`（未设置则用 WebUI
用户名）。密码 Fernet 加密存于 master，仅本人可查询，不会发送给 worker。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/auth/credentials` | 列表（不含密码，仅 `has_password`） |
| PUT | `/api/auth/credentials/<node_name>` | `{username, password?}`；缺省=不改，空串=清除 |
| GET | `/api/auth/credentials/<node_name>/password` | 查看已存密码（明文，仅本人） |
| DELETE | `/api/auth/credentials/<node_name>` | 删除凭据 |

## 节点

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/nodes/get_all_nodes` | 全部节点（含缓存状态；`refresh=true` 实时刷新） |
| GET | `/api/nodes/<node_id>/status` | 代理 worker `/status` |
| GET | `/api/nodes/<node_id>/sandboxes` | 代理 worker `/sandbox/list` |
| GET | `/api/nodes/config` | 已配置节点列表 |
| POST | `/api/nodes/config/add` | `{name, host, port}` — **仅管理员** |
| POST | `/api/nodes/config/remove` | `{name}` — **仅管理员** |
| GET / PATCH | `/api/nodes/<node_id>/runtime` | 读取或部分更新该节点运行配置，仅管理员 |
| POST | `/api/nodes/<node_id>/runtime/reset` | 恢复启动配置，仅管理员 |

Master 的 `NEU_BOX_ADMIN_KEYS_FILE` 指向 JSON 文件，按节点配置中的 `host:port` 查找对应密钥。
Worker 的 `NEU_BOX_ADMIN_KEY_FILE` 文件保存对应的单行随机密钥（至少 32 字节）。两个文件仅服务账号可读。
由 Master 签名转发请求，浏览器不接触密钥。缺少映射返回 503，旧 Worker 不支持时返回 502。
PATCH 例子为 `{"revision":2,"policy":"fifo","idle":{"timeout_seconds":1200},"protected_devices":[0,2]}`。
写入与重置均须传入上次读取的 `protection.revision`。返回的 `pending_policy` 和 `protection.pending` 表示尚未生效的配置。

## 资源状态与任务页

登录用户可在 `/resources` 查看各节点状态。首次加载和手动刷新使用 `refresh=true`，默认每 5 秒读取一次缓存，页面隐藏时暂停。只请求当前展开节点的沙盒列表。
“在此提交任务”通过 `/tasks?submit=<node_id>` 打开表单，校验目标节点在线后预选该节点。入口参数用后移除，链接本身不会提交任务。

任务页左侧显示队列，右侧显示选中任务的日志和详情。拖动分隔条或聚焦后按左右方向键调整宽度，比例按账号在本机保存。窄屏时日志自动移到队列下方。
日志与详情分开查看，日志自动刷新默认关闭。

“新建任务”弹窗中的命令、批量命令和脚本共用设备参数。自动分配使用 `device_num`，省略 `device_ids`。
指定卡号时发送 `device_num: 0` 和非空字符串数组，如 `device_ids: ["1","3"]`。选卡使用当前节点的 `dev_status`，排除遥测中映射不确定的设备。

## 命令任务

任务物理上在 worker 节点队列中，NeuOps 原样转发；`task_submissions` 表记录
提交历史。`user_id` 由服务端注入：该节点已配置凭据用户名则用凭据用户名，
否则用 WebUI 用户名；客户端传值忽略。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/tasks` | 普通命令 JSON 提交（202 + Worker 原始响应字段，含校验 error）；禁止 `root` |
| POST | `/api/tasks` | multipart 上传脚本（`file` + `params` JSON + `node_id`）；固定安全响应，禁止 `root` |
| GET | `/api/tasks?node_id=` | 队列快照（`&mine=1` 时按 user_id 过滤） |
| GET | `/api/tasks/mine?node_id=` | 单节点「我的任务」 |
| GET | `/api/tasks/mine` | 跨节点聚合「我的任务」 |
| DELETE | `/api/tasks` | 删除/终止任务；`sbx_*.slice` 走 `/sandbox/release` |
| GET | `/api/tasks/<task_id>` | 任务结果（`?node_id=`） |
| GET | `/api/tasks/<task_id>/log` | 任务日志（属主/管理员） |

普通命令 JSON 请求体字段见 neu_box 仓库 `docs/worker-api.md`。命令响应保持
原有行为：Worker 的 `task_id`、`position`、`queue_position`、`priority`、
`timeout`、`error` 等字段原样返回。

上传脚本使用 `multipart/form-data`：

- `node_id`：必须手动选择；服务端不会自动选择节点；
- `file`：UTF-8 Bash 脚本，文件名只作为展示名（`.sh`、`.bash` 或无扩展名），
  正文最多 32 KiB，拒绝 NUL/非 UTF-8/其他扩展名；CRLF 会归一为 LF；
- `params`：JSON 对象，沿用 `cpu`、`memory`、`mem_unit`、`device_num`、
  `device_ids`、`est_time`、`priority`、`timeout` 等资源字段。

`timeout` 可省略，设置时为有限正数（秒，最多 10 年）；排队时间不计入。到期由
Worker 强制结束任务并清理本任务沙盒/容器。设置有限时限的任务可参与窗口调度，
获得更早运行的机会；这不会把显式 `priority=0` 改成 `1`。节点管理员上限仍然生效。

脚本模式要求节点上已保存当前用户的非 root 节点凭据，且 Worker 为包含脚本
提交与 Host `target.env` 的新版（0.5.0 开发线、任务 schema ≥ 8，提交
`b484781` 之后）。旧 0.4.1 仍可提交普通命令，但上传脚本返回 409 且不提交。

公开给 Worker 的 `script` 是不含正文的固定 launcher，脚本正文只放在
`target.env.NEUOPS_TASK_SCRIPT`；普通命令不使用该机制。launcher 以 `umask 077`
写入临时文件、执行后清理、禁止 xtrace。NeuOps 的 `task_submissions` 对脚本任务
只保存 `submission_kind`、`script_name`、`owner_user_id` 和固定标签，不保存正文；
普通命令仍按原有行为保存/公开命令文本。

所有任务返回路径（主队列、我的队列单节点、跨节点聚合、详情、提交响应）都会
移除 Worker 的脚本正文、`command_argv`、环境变量和原始请求字段。**所有任务**
的 `result` 只保留返回码/超时等状态字段，不返回 `stdout`/`stderr`/`log`；
日志只能通过权限校验后的日志接口读取。脚本任务响应另外使用更严格的白名单。
`idle_watchdog` 仅转发已知的阶段、原因和计时数值，不透传任意嵌套字段。
上传脚本的提交响应为服务端固定字段（`message` 固定为“脚本任务已提交”），不
转发可能反射请求内容的 Worker message；普通命令仍原样返回 Worker 响应字段。
CLI 创建、无本地文件名的脚本任务显示为“脚本任务”。

> NeuOps 不再提供 root 工单审批/执行通道。普通队列拒绝 `user_id=root`；
> 节点特权操作应由外部运维流程直接管理，NeuOps 不作为提权入口。

## 讨论区

所有接口均需登录。下表路径相对于 `/api/discussions`，页码从 1 开始，每页 20 条。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | 空路径 | `status=all/open/closed/mine`，`q` 搜索标题和正文，`page` 分页；置顶优先，按创建时间倒序 |
| POST | 空路径 | 发起讨论，返回 201 和 `{id}` |
| GET | `/<id>` | 详情、各选项计数、参与人数、本人回答、评论（按 `page` 取最新在前的一页） |
| PUT | `/<id>/vote` | `{option_ids: [1, 2], answer: "..."}`，覆盖本人上一份投票 |
| GET | `/<id>/answers` | 仅发起人、管理员可分页查看非空填空回答及回答者，返回 `{items, more}` |
| POST | `/<id>/comments` | `{body}` 发表评论 |
| DELETE | `/<id>/comments/<cid>` | 评论本人或管理员删除 |
| PUT | `/<id>/close` | 发起人或管理员关闭，`{conclusion}` 可留空，之后可补写一次 |
| PUT | `/<id>/pin` | 管理员设置 `{pinned: true/false}` |
| DELETE | `/<id>` | 管理员删除讨论，级联删除投票和评论 |

创建参数：`title` 必填，`body` 可选，`poll_type` 为 `none`（默认）、`single`、
`multiple` 或 `text`。选择题须提供 2～20 个互异字符串组成的 `options`，
可附加填空问题 `prompt` 和布尔值 `answer_required`。仅填空时回答必填。
`deadline` 为可选的 Unix 秒时间戳，达到截止时间即视为关闭；关闭后提交或修改投票、
新增评论返回 409。投票按账号去重，多选统计分母是参与人数。

## 报账/发票与支付记录

没有审批、财务审核或付款流程；记录只有 `draft`（草稿）和 `submitted`
（已提交）两种状态。`user_id`/提交人由服务端从 session 注入，请求体中的
owner 字段被忽略。普通用户只能读取/修改/删除本人记录（已提交也可删除）；
管理员可读取全体、按 `user_id` 筛选、汇总和导出 CSV，但修改/删除他人记录
返回 403。

金额字段对外为 `amount` 字符串（两位小数，CNY），数据库以整数分保存。
草稿允许不完整；提交时同时校验表单与分类所需附件（详见下文）。
列表、汇总和 CSV 使用同一套筛选与权限规则。

筛选参数（列表、`/summary`、`/export.csv` 共用）：
`date_from`、`date_to`、`category`、`q`（姓名/标题关键字）、`status`
（`draft`/`submitted`）；管理员额外可用 `user_id`，留空表示全体用户。
列表另有 `page` / `page_size`（最大 100）。

列表与详情响应附带 `limits`（`max_file_bytes`、`max_attachments`），旧客户端
可忽略该字段；前端只用于提前提示，服务端仍强制校验真实签名/大小/数量。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/reimbursements` | 分页列表 + 当前筛选的金额汇总 + `limits` |
| POST | `/api/reimbursements` | 创建草稿（上传材料后 PUT 提交） `{name,student_id,project_group,title,amount,expense_date,category,invoice_number,note,status}`，响应含 `limits` |
| GET | `/api/reimbursements/<id>` | 详情（本人或管理员）+ `limits` |
| PUT | `/api/reimbursements/<id>` | 更新（仅本人；已提交仍可改） |
| DELETE | `/api/reimbursements/<id>` | 删除（仅本人；清理附件文件） |
| GET | `/api/reimbursements/summary` | 汇总；`group_by=month|category` |
| GET | `/api/reimbursements/export.csv` | 当前筛选结果的 CSV（UTF-8 BOM、精确金额、防公式注入） |
| GET | `/api/reimbursements/export.zip` | 当前筛选结果的 ZIP：`报账清单.csv` + 全部附件，按记录/类型分类 |
| POST | `/api/reimbursements/<id>/attachments` | multipart：`file` + `kind=invoice|payment|travel_approval|itinerary`（仅本人，单个文件一个请求） |
| GET | `/api/reimbursements/<id>/attachments/<aid>/file` | 附件读取（本人或管理员）；图片 inline，PDF 默认下载 |
| DELETE | `/api/reimbursements/<id>/attachments/<aid>` | 删除附件（仅本人） |

提交时必填姓名、学号、项目组、事项、正金额、费用日期，且需发票和支付凭证各至少一份。
`category=差旅` 另需 `travel_approval`，`category=交通` 另需 `itinerary`。
草稿允许不完整；已提交记录不能删除最后一份必填附件，可先上传替换文件。
项目组为自由文本（如 agent组、infra组、db组），最长 64 个字符；关键字检索包含项目组。
CSV/ZIP 清单包含学号和项目组。登录后通过 `/api/reimbursements/examples/travel-approval.doc`
下载 Word 范例，`travel-approval.png` 查看示例图片。

ZIP 导出与列表使用同一套筛选/权限（普通用户仅本人，管理员可用 `user_id`
或留空表示全体；`date_from`、`date_to`、`category`、`q`、`status` 一致）。
包含 `报账清单.csv`（UTF-8 BOM）和全部对应附件：路径为
`<record_id>/<发票|支付凭证|因公出差审批表|行程单>/<安全原名>__<attachment_id>.<扩展名>`，保留中文、
去掉目录路径并清理 Windows 非法字符 `<>:"|?*`，attachment ID 防止同名覆盖；
不包含 `stored_name` 或服务器路径。ZIP 在临时文件中逐文件构建并在响应关闭
时清理（不会把全部附件/整包驻留内存），响应头为 `Content-Disposition:
attachment`、`Cache-Control: private, no-store`。任一附件缺失或不可读会返回
409 JSON 错误（包含记录/附件信息），不会静默遗漏文件；浏览器应在新页打开
下载链接，以便显示该错误而不是把 JSON 当成 ZIP。

附件限制默认单文件 10 MiB、每条记录 20 个，可通过
`NEU_BOX_REIMBURSEMENT_MAX_FILE_BYTES` /
`NEU_BOX_REIMBURSEMENT_MAX_ATTACHMENTS` 调整。服务端只按真实文件签名接受
PDF/JPEG/PNG/WebP；`travel_approval` 另接受 Word（强制下载），拒绝 SVG/HTML 及伪装扩展名；文件保存在私有目录
`runtime/data/master/reimbursements`（0700/0600），不通过静态路径暴露。
上传超过请求/文件限制返回 413，失败不会修改记录或留下文件。

## 用户管理（仅管理员）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/admin/users` | 用户列表（不含密码哈希） |
| POST | `/api/admin/users` | 创建 `{username, password, role?, email?, sub2api_enabled?}` |
| PUT | `/api/admin/users/<id>` | 改角色/启用停用/`sub2api_enabled` |
| POST | `/api/admin/users/<id>/password` | 重置密码 |

## 模型服务（sub2api）

索引字段：`users.sub2api_enabled`，默认 `0`。普通用户的所有 `/sub2api/*`
接口（包括首次懒开通）都检查该字段；未准入返回 403 且不会调用/创建上游用户。
撤销准入立即阻断 NeuOps 访问，但保留映射数据。该字段不会撤销上游已发 Key。

所有接口仅 Admin 或本人可访问；上游管理/用户 token 不返回浏览器。

首次创建专属上游账户时显式设置 `balance`，初始值默认 `999999999`，
可用 `NEUOPS_SUB2API_INITIAL_BALANCE` 调整为非负有限值（上限 `999999999999`）。
已有映射的账户不会因访问、刷新或更改默认值而自动补充余额；可由管理员调整。

### 个人账户与 Key（登录 + 准入）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/integrations/sub2api/service` | 管理员保存的客户端模型 API 地址（只含 `public_base_url`） |
| GET | `/api/integrations/sub2api/account` | 懒开通/读取本人专属上游账户、余额、额度、分组、映射状态 |
| GET | `/api/integrations/sub2api/keys` | 本人 Key 列表 |
| POST | `/api/integrations/sub2api/keys` | `{name, group_id?}` 创建本人 Key（返回一次性完整 Key） |
| DELETE | `/api/integrations/sub2api/keys/<id>` | 撤销本人 Key |
| GET | `/api/integrations/sub2api/codex-config` | `?key_id=&base_url=&include_secret=0/1` 按统一模板渲染 Codex 配置；默认遮罩密钥 |
| GET | `/api/integrations/sub2api/codex-setup.sh` | `?key_id=&base_url=` 下载含当前所选密钥和管理员地址的 `codex-setup.sh`（attachment，no-store） |

服务地址只保存一个根 URL，管理 API 派生 `/api/v1`、客户端模型 API 派生
`/v1`。保存新地址后旧管理/个人 token 缓存失效并要求重新连接，但用户映射与
加密专属凭据保留；后续会用保存的凭据在新地址重新登录并校验上游 ID/邮箱，
地址实际指向另一实例时明确拒绝复用，不创建账户、不改密码。

`codex-setup.sh` 由后端用当前登录用户自己的上游 token 解析 `key_id`，并使用
`shlex.quote` 把完整 TOML（含真实 Key）安全嵌入脚本；Key/URL 中的引号、`$`、
反引号等不会触发 shell 展开或注入。下载是唯一把真实 Key 写给浏览器的路径，
响应为 attachment、`Cache-Control: no-store`，密钥不写入仓库/文档/日志，预览
保持遮罩。脚本可在目标机器直接 `bash codex-setup.sh`，或到任务页上传执行；脚本
先检查 `codex`/`python3`，以唯一时间戳 `0600` 备份原配置，备份失败不改文件，
同目录 `0600` 临时文件后原子替换，不安装/启动 Codex。教程在
`content/llm-usage.md`，按请求读取，无需重新构建前端。

首次访问时，后端用 NeuOps 邮箱创建专属上游用户（随机强密码加密保存）；
若上游已有同邮箱账户，返回 409 `mapping_conflict`，不静默接管、不改密。
管理员显式处理后个人接口恢复。

### 管理员连接与用户管理（仅管理员）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/integrations/sub2api/admin/connection` | 连接状态；不含任何 token |
| GET | `/api/integrations/sub2api/admin/service` | 单例服务根地址与派生的管理/客户端 URL |
| PUT | `/api/integrations/sub2api/admin/service` | `{base_url}` 保存根地址；无需先连上游，清理旧管理/个人 token 缓存 |
| POST | `/api/integrations/sub2api/admin/connect` | `{email, password}` 登录上游管理员，后端加密保存 token |
| POST | `/api/integrations/sub2api/admin/disconnect` | 删除本地加密连接；不动上游账户 |
| GET | `/api/integrations/sub2api/admin/users` | 上游用户列表（`page/page_size/search`），附本地映射 |
| PUT | `/api/integrations/sub2api/admin/users/<id>` | 仅允许 `status`、`balance`、`allowed_groups` |
| GET | `/api/integrations/sub2api/admin/groups` | 分组下拉数据 |
| GET | `/api/integrations/sub2api/admin/links` | 本地映射/冲突列表 |
| POST | `/api/integrations/sub2api/admin/links/<local_user_id>/resolve` | 为冲突创建专属上游账户 |
| POST | `/api/integrations/sub2api/admin/links/<local_user_id>/bind` | `{upstream_user_id,email,password}` 验证并显式绑定现有账户；不改密码 |
| DELETE | `/api/integrations/sub2api/admin/links/<local_user_id>` | 解除本地映射，不删除上游账户/Key |

服务根地址默认 `http://219.216.64.157:59070`，由
`PUT /api/integrations/sub2api/admin/service` 持久化；管理 API 派生
`/api/v1`、客户端 URL 派生 `/v1`。首次保存前可用环境变量
`NEUOPS_SUB2API_ADMIN_BASE_URL` 引导管理 API，保存后以后台设置为准。
`NEUOPS_SUB2API_TIMEOUT` 可选；`NEUOPS_SUB2API_ADMIN_EMAIL/PASSWORD` 仅作
首次连接引导。服务 token 与懒开通密码由 `SECRET_KEY` 派生密钥加密。

## 可编辑内容

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/content/overview` | 概览公告 Markdown，读取 `content/overview.md`；修改后刷新即生效 |
| GET | `/api/guides/llm-usage` | 兼容旧入口，读取 `content/llm-usage.md`；同样即时生效 |

两个接口均需登录，返回 `text/markdown` 且 `Cache-Control: no-store`，不依赖
前端构建产物。

## 健康检查

```json
{"status":"ok","service":"neuops","role":"master","api_version":2,
 "version":"0.2.0","schema_version":13}
```

## 与 worker 的兼容

心跳读取 worker `/status` 的 `api_version`，低于本仓库 `API_VERSION` 时打
WARNING（节点仍可用）。worker API 契约未因前端/API 路径调整而改变。
