# NeuOps (Master) API

NeuOps 对浏览器前端（Vue SPA，构建产物在 `web/dist/`）暴露的 HTTP JSON
接口。基础路径：`http://<master-host>:25565`。

**前端与 API 分离**：所有业务 API 固定为 `/api/*`；`/tasks`、`/experiments`、
`/admin/users` 等是 SPA 页面，不再兼作 API，也不使用 `Accept` 头分流。

> Go 客户端（neu_box_goClient）不经过 NeuOps：它直连 worker 的
> `NEU_BOX_URL`（见 neu_box 仓库 `docs/worker-api.md`）。

**认证**：除 `/auth/login`、`/api/auth/login`、`/auth/register*`、
`/api/auth/register*`、`/api/auth/me`、`/healthz`、`/api/healthz`、静态资源外，
所有接口要求 session 登录（cookie）。

**权限**：
- 普通用户：查看/操作自己提交的任务、管理自己的实验与节点凭据；获得
  `sub2api_enabled` 准入后可管理自己的模型服务账户/密钥。
- 管理员：额外可删任意任务、管理任意实验、增删节点、用户管理、模型服务
  连接与上游用户管理；只有管理员能授予/撤销 `sub2api_enabled`。
- 任务日志（`/api/tasks/<id>/log`、`/api/experiments/log/<id>`）仅任务属主
  或管理员可看；`NEU_BOX_LOGS_SHARED=1` 对全体登录用户开放。
- 自助注册默认开放（`NEU_BOX_ALLOW_REGISTRATION=1`），仅创建普通用户。

**API 版本**：`/healthz` 和 `/api/healthz` 返回的 `api_version` 当前为 `2`。
仅破坏性变更时 +1；新增字段/端点不升版本。

## 旧路径兼容

无页面冲突的旧 API 别名仍可用：`/auth/*` ↔ `/api/auth/*`，
`/nodes/*` ↔ `/api/nodes/*`。`/tasks`、`/experiments/*`、`/admin/*` 的旧
API 路径已移除（这些路径现在是 SPA 页面）；旧客户端应迁移到 `/api/*`。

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

## 命令任务

任务物理上在 worker 节点队列中，NeuOps 原样转发；`task_submissions` 表记录
提交历史。`user_id` 由服务端注入：该节点已配置凭据用户名则用凭据用户名，
否则用 WebUI 用户名；客户端传值忽略。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/tasks` | 提交任务（202 + task_id）；普通任务禁止 `root` |
| GET | `/api/tasks?node_id=` | 队列快照（`&mine=1` 时按 user_id 过滤） |
| GET | `/api/tasks/mine?node_id=` | 单节点「我的任务」 |
| GET | `/api/tasks/mine` | 跨节点聚合「我的任务」 |
| DELETE | `/api/tasks` | 删除/终止任务；`sbx_*.slice` 走 `/sandbox/release` |
| GET | `/api/tasks/<task_id>` | 任务结果（`?node_id=`） |
| GET | `/api/tasks/<task_id>/log` | 任务日志（属主/管理员） |

`POST /api/tasks` 请求体字段见 neu_box 仓库 `docs/worker-api.md`。

> NeuOps 不再提供 root 工单审批/执行通道。普通队列拒绝 `user_id=root`；
> 节点特权操作应由外部运维流程直接管理，NeuOps 不作为提权入口。

## 实验记录

`created_by` 由服务端从 session 注入。PUT/DELETE 仅属主或管理员。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/experiments/` | 创建 |
| GET | `/api/experiments/` | 列表（`?folder_id=` / `?q=` / `?scope=mine`） |
| GET/PUT | `/api/experiments/<id>` | 详情 / 更新（属主/管理员） |
| DELETE | `/api/experiments/<id>` | 删除（属主/管理员） |
| POST | `/api/experiments/upload-image` | 上传图片 |
| GET/POST | `/api/experiments/folders` | 文件夹树 / 创建 |
| PUT/DELETE | `/api/experiments/folders/<fid>` | 重命名/移动 / 删除 |
| GET | `/api/experiments/log/<task_id>` | 关联任务日志（属主/管理员） |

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

### 个人账户与 Key（登录 + 准入）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/integrations/sub2api/service` | 管理员保存的客户端模型 API 地址（只含 `public_base_url`） |
| GET | `/api/integrations/sub2api/account` | 懒开通/读取本人专属上游账户、余额、额度、分组、映射状态 |
| GET | `/api/integrations/sub2api/keys` | 本人 Key 列表 |
| POST | `/api/integrations/sub2api/keys` | `{name, group_id?}` 创建本人 Key（返回一次性完整 Key） |
| DELETE | `/api/integrations/sub2api/keys/<id>` | 撤销本人 Key |
| GET | `/api/integrations/sub2api/codex-config` | `?key_id=&base_url=&include_secret=0/1` 按统一模板渲染 Codex 配置；默认遮罩密钥 |
| POST | `/api/integrations/sub2api/deploy-codex` | `{node_id, key_id, base_url}`；手动选在线节点，先备份再原子替换 Codex 配置 |

服务地址只保存一个根 URL，管理 API 派生 `/api/v1`、客户端模型 API 派生
`/v1`。保存新地址后旧管理/个人 token 缓存失效并要求重新连接，但用户映射与
加密专属凭据保留；后续会用保存的凭据在新地址重新登录并校验上游 ID/邮箱，
地址实际指向另一实例时明确拒绝复用，不创建账户、不改密码。

`deploy-codex` 只接受上述三个字段：`user_id`、`script`、`env`、目标路径和 Key
值均由服务端生成/解析，客户端不能自定义。节点必须有当前用户已保存的节点凭据，
且拒绝 `root`。完整配置仅放入 Worker 任务的 `target.env` 专属变量，不进入公开
脚本、`task_submissions.command`、响应或日志。返回 `task_id` 和日志入口；任务
入队不等于部署成功，前端明确提示用户查看执行日志。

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

## 健康检查

```json
{"status":"ok","service":"neuops","role":"master","api_version":2,
 "version":"0.2.0","schema_version":7}
```

## 与 worker 的兼容

心跳读取 worker `/status` 的 `api_version`，低于本仓库 `API_VERSION` 时打
WARNING（节点仍可用）。worker API 契约未因前端/API 路径调整而改变。
