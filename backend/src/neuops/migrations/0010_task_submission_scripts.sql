-- 任务提交的本地元数据：区分普通命令与上传脚本。
--
-- 边界：
--   * 上传脚本任务只保存展示所需的最小元数据：submission_kind、
--     script_name、owner_user_id；不保存上传脚本正文或 Worker 环境变量；
--   * 普通命令任务仍按既有行为在 command 列保存命令文本，并继续在队列/
--     详情中按原有规则公开；本迁移不改变该行为；
--   * owner_user_id 是 NeuOps 用户 ID，日志/删除归属以它为准，避免两人
--     使用相同节点 OS 用户名时串权；
--   * 历史记录默认 command，script_name 为空，因此旧数据无需回填。

ALTER TABLE task_submissions
    ADD COLUMN submission_kind TEXT NOT NULL DEFAULT 'command';
ALTER TABLE task_submissions
    ADD COLUMN script_name TEXT;
ALTER TABLE task_submissions
    ADD COLUMN owner_user_id TEXT;

CREATE INDEX idx_ts_owner ON task_submissions(owner_user_id, created_at);
