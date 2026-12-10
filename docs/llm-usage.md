## Codex 使用步骤

Codex 通过 OpenAI 兼容的 Responses API 访问共享 LLM 账号池。配置文件包含
`experimental_bearer_token`，请按下面的顺序操作，避免把旧 daemon 留在运行中。

### 1. 选择密钥

在「共享LLM账号池」页面选择自己的 API Key，点击「使用」打开本教程。密钥在页面
和配置预览中始终遮罩；只有「复制配置」和「下载 config.toml」会写入当前所选
密钥。

### 2. 停止旧 Codex daemon（切换配置前）

如果本机已经运行 Codex daemon，先停止旧服务，再替换配置：

```bash
codex app-server daemon stop
```

停止 daemon 会影响使用该后台服务的其他会话，请先结束它们。旧版没有此子命令时，
按该版本的服务管理方式停止。**不需要**停止 sub2api 或 NeuOps。

### 3. 部署或下载配置

有两种等价方式，任选一种：

- **弹窗部署（推荐）**：点击「部署到节点」，手动选择一个在线节点，确认节点名、
  节点凭据用户和“覆盖前先备份”后提交。每次打开弹窗或再次部署都默认不选节点，
  不会记忆，也不会自动选择第一台。该按钮只部署配置文件；入队不等于成功，提交后
  必须点击「查看执行日志」确认备份和替换结果。
- **本地下载**：点击「下载 config.toml」，先备份已有配置，再把它合并或替换到
  `~/.codex/config.toml`；设置了 `CODEX_HOME` 时使用该目录中的配置文件。

弹窗部署会以你在该节点保存的节点 Linux 用户身份执行，使用该用户实际的
`$CODEX_HOME` 或 `$HOME/.codex`。节点需使用 **Worker 0.5.0 或更新版本**，
并包含提交 `b484781` 引入的脚本提交功能（任务数据库版本至少为 8），
以支持脚本提交和 Host 环境变量。早期同样标记为 0.5.0 的开发构建可能没有此功能；
旧节点请先升级，或下载配置后手动安装。
脚本先检查该用户的 `PATH` 中是否有 `codex`
和 `python3`；缺少任一命令就退出，不创建目录、不备份、不修改配置，也不会自动安装。
如果原 `config.toml` 存在，会先在同一目录创建
权限为 `0600` 的唯一时间戳备份，例如：

```text
~/.codex/config.toml.bak-20260825-143012-123456
```

备份失败时不会替换原文件。新配置先写入同目录临时文件（`0600`），`fsync` 后通过
原子替换落到 `config.toml`，不会向任务日志输出配置或密钥。部署脚本使用 Python
标准库，不启动 Codex，也不修改其他配置。

恢复旧配置时，先停止 Codex daemon，再把备份文件复制回原路径：

```bash
codex app-server daemon stop
cp ~/.codex/config.toml.bak-20260825-143012-123456 ~/.codex/config.toml
chmod 600 ~/.codex/config.toml
```

### 4. 核对配置模板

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

### 5. 启动 Codex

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
- **节点部署被拒绝**：必须手动选择在线节点，并在该节点保存自己的节点凭据；
  `root` 节点用户会被拒绝。没有凭据时请先到「设置」添加。
- **部署任务已提交但没有成功日志**：任务入队不等于成功。打开执行日志查看
  `config.toml` 备份和原子替换结果；失败时原文件保持不变。

[Codex 官方配置参考](https://developers.openai.com/codex/config-reference/)
