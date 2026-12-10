-- sub2api 准入开关：默认拒绝，只由 NeuOps 管理员在用户管理中授予。
--
-- 该字段只控制 NeuOps 是否允许该用户通过本系统懒开通/管理个人 sub2api
-- 账户与密钥，不会撤销 sub2api 已签发的 Key，也不代表上游账户被禁用。
-- 撤销后立即阻断 NeuOps 入口，但保留本地映射数据，便于审计/恢复。

ALTER TABLE users ADD COLUMN sub2api_enabled INTEGER NOT NULL DEFAULT 0;
