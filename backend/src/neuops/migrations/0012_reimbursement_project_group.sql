-- 已有记录保留，项目组由用户在下次编辑或提交时补齐。
ALTER TABLE reimbursements ADD COLUMN project_group TEXT NOT NULL DEFAULT '';
