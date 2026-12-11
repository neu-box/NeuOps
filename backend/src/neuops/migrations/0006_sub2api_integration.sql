-- sub2api 管理面集成：服务凭据 + NeuOps 本地用户到上游用户的显式映射。
--
-- 边界：
--   * NeuOps 只通过 sub2api 公开 HTTP API 管理账户/密钥；
--   * 不访问 sub2api 数据库、不修改上游代码、不维护其进程；
--   * 服务 access/refresh token 与专属上游账户随机密码均用 SECRET_KEY
--     派生的 Fernet 密钥加密，绝不保存 NeuOps 用户密码。
--
-- state:
--   active   已映射；password_enc 可用于后端登录该上游账户管理个人密钥
--   conflict 懒创建时上游已存在同邮箱账户；不静默接管，等待管理员显式处理
--   pending  预留状态（并发/异常后可由管理员重试）

CREATE TABLE sub2api_service_credentials (
    id                 TEXT PRIMARY KEY,
    base_url           TEXT NOT NULL,
    admin_user_id      INTEGER,
    admin_email        TEXT NOT NULL DEFAULT '',
    access_token_enc   TEXT NOT NULL,
    refresh_token_enc  TEXT,
    token_expires_at   REAL,
    created_at         REAL NOT NULL,
    updated_at         REAL NOT NULL
);

CREATE TABLE sub2api_user_links (
    local_user_id      TEXT PRIMARY KEY,
    upstream_user_id   INTEGER,
    upstream_email     TEXT NOT NULL,
    upstream_username  TEXT NOT NULL DEFAULT '',
    password_enc       TEXT,
    state              TEXT NOT NULL DEFAULT 'active'
                       CHECK (state IN ('active', 'conflict', 'pending')),
    conflict_detail    TEXT NOT NULL DEFAULT '',
    created_at         REAL NOT NULL,
    updated_at         REAL NOT NULL,
    FOREIGN KEY (local_user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX idx_sub2api_links_upstream
    ON sub2api_user_links(upstream_user_id)
    WHERE upstream_user_id IS NOT NULL;
CREATE INDEX idx_sub2api_links_state
    ON sub2api_user_links(state, updated_at);
