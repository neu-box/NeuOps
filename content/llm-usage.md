## Codex 使用步骤

Codex 通过 OpenAI 兼容的 Responses API 访问共享 LLM 账号池。配置包含
`experimental_bearer_token`，请只在本人可信机器上处理，不要把真实密钥提交到
仓库、公告或聊天记录。

### 1. 选择密钥

在「共享LLM账号池」页面选择自己的 API Key，点击「使用」打开本教程。密钥在页面
和配置预览中始终遮罩；只有「复制配置」「下载 config.toml」和
「下载 codex-setup.sh」会在你明确点击后写入当前所选密钥。

### 2. 停止旧 Codex daemon（替换配置前）

如果本机已经运行 Codex daemon，先停止旧服务，再替换配置：

```bash
codex app-server daemon stop
```

停止 daemon 会影响使用该后台服务的其他会话，请先结束它们。旧版没有此子命令时，
按该版本的服务管理方式停止。**不需要**停止 sub2api 或 NeuOps。

### 3. 下载并执行 codex-setup.sh（推荐）

点击「下载 codex-setup.sh」。该脚本由后端使用当前登录用户自己的上游 token
解析所选密钥，并嵌入：

- 当前所选 API Key；
- 管理员在「模型服务管理」保存、弹窗中确认的 API Base URL；
- 完整的 `config.toml` 内容。

脚本可以在目标机器直接执行：

```bash
chmod 700 codex-setup.sh
bash codex-setup.sh
```

脚本行为：

- 先检查当前用户 `PATH` 中的 `codex` 和 `python3`；缺少任一命令就退出，
  不创建目录、不备份、不修改配置，也不会安装或启动 Codex；
- 拒绝以 root 身份写入；
- 如果原 `config.toml` 存在，先在同一目录创建权限 `0600` 的唯一时间戳备份，
  例如 `~/.codex/config.toml.bak-20260825-143012-123456`；备份失败时不替换；
- 新配置先写入同目录临时文件（`0600`），`fsync` 后原子替换；
- 使用当前用户的 `$CODEX_HOME` 或 `$HOME/.codex`；
- 不向终端输出配置或密钥，也不会自动启动 Codex。

下载的脚本本身包含真实密钥，请立即保存到只有你能读取的位置（建议
`chmod 700 codex-setup.sh`），执行后可删除；不要提交到 Git。

### 也可以：下载 config.toml 手动放置

点击「下载 config.toml」，先备份已有配置，再把它合并或替换到
`~/.codex/config.toml`；设置了 `CODEX_HOME` 时使用该目录中的配置文件。

### 也可以：在任务页上传脚本执行

如果目标就是某个 Worker 节点，可在「任务」页切换到「上传脚本」，手动选择节点
并上传 `codex-setup.sh` 或自己的 Bash 脚本。上传需要：

- 该节点已保存你的节点 Linux 用户凭据，且不是 `root`；
- Worker 为包含脚本提交与 Host 环境变量的新版（0.5.0 开发线、任务数据库版本
  至少 8）；旧 Worker 仍可使用普通命令提交，但不能使用上传脚本模式；
- 脚本 UTF-8 文本，不超过 32 KiB。

脚本正文只通过该节点 Worker 的 Host 环境变量传递，不写入 NeuOps 的提交登记；
队列、详情和提交响应只展示文件名。但 Worker 任务数据库仍会持有该环境变量，
HTTP 也不加密；脚本自己打印到执行日志的密钥同样会出现在日志中，因此不要在
脚本里输出密钥。其他普通用户只看到脚本名，不能读取正文。

### 4. 恢复旧配置

先停止 Codex daemon，再把备份文件复制回原路径：

```bash
codex app-server daemon stop
cp ~/.codex/config.toml.bak-20260825-143012-123456 ~/.codex/config.toml
chmod 600 ~/.codex/config.toml
```

### 5. 核对配置模板

弹窗中的 API Base URL 由管理员在「模型服务管理」保存的服务根地址自动派生
（`/v1`），打开时从后端读取；也可手动改为从 Codex 客户端可达的实际地址。
三处 URL 由同一个输入派生，空值会被后端拒绝，不会隐式回退。不要填写 NeuOps
的 `/api` 地址或管理 API 的 `/api/v1` 根路径。以下示例中的主机和密钥为占位符：

```toml
model_provider = "openai"
model = "gpt-6.1-sol"
review_model = "gpt-6.1-sol"
web_search = "live"
openai_base_url = "http://<sub2api-host>:<port>/v1"

[sandbox_workspace_write]
network_access = true

[model_providers.openai]
name = "openai"
base_url = "http://<sub2api-host>:<port>/v1"
model_catalog_url = "http://<sub2api-host>:<port>/v1/models"
wire_api = "responses"
supports_websockets = true
requires_openai_auth = false
experimental_bearer_token = "sk-neuops-placeholder"
http_headers = {"x-openai-actor-authorization" = "local-image-extension"}

[features]
api_key_model_discovery = true
image_generation = true
goals = true
```

模型须在密钥所属分组中可用，并支持 Responses API。配置使用
`experimental_bearer_token` 直接读取所选个人密钥；不再使用 `env_key` 环境变量
模板。

### 6. 启动 Codex

确认 daemon 已停止、配置已备份/替换后，在项目目录独立启动：

```bash
codex --no-daemon
```

如果版本不支持 `--no-daemon`，停止旧服务后运行 `codex`。无需为此密钥执行
ChatGPT 登录。

## 常见问题

- **401**：检查密钥是否正确、是否已撤销。
- **403**：检查账户准入、密钥状态和密钥分组权限。
- **模型不可用**：核对模型 ID 和分组中的可用模型。
- **连接失败**：确认填写的是当前 sub2api 的完整实际地址，且使用客户端的电脑
  能够访问；如使用域名或反向代理，请填写管理员提供的外部地址。
- **sub2api 换地址后**：管理员在 `/admin/sub2api` 保存新的服务根地址并重新连接。
  已有映射/加密凭据保留；后续会校验上游 ID/邮箱，指向不同实例时会明确拒绝复用。
  个人 Key/弹窗中的 LLM API Base URL 会跟随该设置更新。
- **codex-setup.sh 拒绝执行**：脚本会在找不到 `codex`/`python3`、以 root 运行、
  原配置备份失败或配置目录是符号链接时退出，并保持原文件不变。按提示修正后重试。
- **上传脚本被拒绝**：检查是否手动选择了节点、节点是否在线、是否保存了非 root
  的节点凭据、Worker 版本是否满足要求、脚本是否为 UTF-8 且不超过 32 KiB。

[Codex 官方配置参考](https://developers.openai.com/codex/config-reference/)
