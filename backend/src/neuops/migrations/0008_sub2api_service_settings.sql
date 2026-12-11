-- 单例 sub2api 服务根地址设置。
--
-- 管理员可在 /admin/sub2api 修改根地址，无需先连接上游即可保存：
--   * 管理 API = <root>/api/v1
--   * 客户端模型 API = <root>/v1
--
-- 原 sub2api_service_credentials / sub2api_user_links 数据保持不变。地址只应在
-- 同一个上游实例迁移时修改；若换成另一个实例，必须显式重新绑定账户映射。

CREATE TABLE sub2api_service_settings (
    id          TEXT PRIMARY KEY,
    base_url    TEXT NOT NULL,
    updated_at  REAL NOT NULL
);

INSERT INTO sub2api_service_settings (id, base_url, updated_at)
VALUES ('default', 'http://219.216.64.157:59070', 0)
ON CONFLICT(id) DO NOTHING;
