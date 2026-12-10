# NeuOps 架构

## 1. 边界

```text
Browser ── page routes ──▶ Vue SPA (web/dist)
   │
   └── /api/* ──────────▶ Flask master (src/neuops)
                              │
                              ├── SQLite master.db (users/credentials/experiments/...)
                              ├── HTTP ──▶ Neu Box Worker (node pool)
                              └── HTTP ──▶ sub2api (public management API)
```

- **前端**：`web/`，独立构建为 `web/dist`，不进入 Python 包，不依赖后端
  `static` 目录。开发用 Vite 代理 `/api`；生产由 Flask 托管 dist 或由反向
  代理托管 dist 并将 `/api` 转发给 master。
- **后端**：`src/neuops`。Flask 只提供 JSON API、健康检查、SPA 入口和历史上传
  媒体 URL，不再用 `Accept` 头分流页面/API。
- **数据**：`master/services/db.py` 是 master SQLite 的唯一入口；迁移文件位于
  `master/migrations/`，由共享迁移引擎校验 checksum。
- **业务**：`master/api/*` 处理 HTTP/权限/输入校验；`master/services/*` 处理
  用户、节点池、加密、邮件等可复用逻辑。
- **外部客户端**：`master/clients/sub2api.py` 只负责 sub2api HTTP 调用；
  worker 的调用由 `services/nodes_pool.py` 持有，因为节点池需要维护连接状态。

保留 `web/`（而非重命名为 `frontend/`）和 `src/`，是因为 `uv`、`run.sh`、
systemd 单元及已有源码部署路径都依赖这两个目录；真正需要解耦的构建产物
（`web/dist`）和 API 前缀已经独立，没有必要为目录改名制造部署迁移成本。

这样划分是为了让应用工厂无副作用、CLI 不参与请求处理、外部服务客户端不
接触业务数据库，避免简单搬文件或引入不必要的服务层。

## 2. 路由规则

| 类型 | 路径 | 说明 |
|---|---|---|
| 页面 | `/`、`/tasks`、`/experiments/:id`、`/settings`、`/sub2api`、`/admin/*` | SPA 回退 |
| API | `/api/auth/*`、`/api/tasks/*`、`/api/nodes/*`、`/api/experiments/*`、`/api/admin/*`、`/api/integrations/*` | JSON，需 session |
| 健康检查 | `/healthz`、`/api/healthz` | 无需登录 |
| 历史媒体 | `/static/uploads/...` | 实验 markdown 中已保存的 URL |
| 旧 API 别名 | `/auth/*`、`/nodes/*` | 仅为无页面冲突的旧客户端保留 |

不再注册 `/tasks`、`/experiments/*`、`/admin/*` 的旧 API 别名：这些路径已是
SPA 页面，保留会造成无法区分页面与 API。旧客户端必须迁移到 `/api`。
worker 与 Go 客户端不经过 master 的 Web API，因此不受此变更影响。

## 3. 外部服务

### Neu Box Worker

- 连接信息来自 `nodes.json`；`Nodes_Pool` 定期并发查询 `/status` 并缓存。
- 任务转发只调用 worker 的 `/tasks`、`/tasks/<id>`、`/tasks/<id>/log`、
  `/sandbox/list`、`/sandbox/release` 等现有接口。
- worker 的 `api_version` 与 `API_VERSION` 兼容性只在心跳中告警，不修改协议。
- NeuOps 不安装、启动或升级 worker。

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
- NeuOps 不管理 sub2api 进程、升级、数据库、渠道授权或完整后台；低频功能
  仍在原 sub2api 后台完成，也不实现全协议代理。

## 4. 数据与兼容

- schema 当前为 7。`0004_ops_tickets.sql` 保留，因为已部署数据库的迁移历史
  checksum 必须一致；旧 `ops_*` 表和历史数据不删除、不读取。
  `0006_sub2api_integration.sql` 保存加密服务 token/用户映射，
  `0007_sub2api_access.sql` 增加默认拒绝的 `users.sub2api_enabled`。
- 功能移除只删除代码入口（页面、路由、API、执行器、知识库/自学习），
  不执行破坏性 SQL，也不修改 runtime 数据。
- `REQUIRED_COLUMNS` / `REQUIRED_INDEXES` 只保留当前功能需要的对象；
  迁移引擎允许旧库存在额外表/索引，因此旧库仍能通过校验。
- 用户、节点凭据、任务提交登记、实验和文件夹结构保持不变。
