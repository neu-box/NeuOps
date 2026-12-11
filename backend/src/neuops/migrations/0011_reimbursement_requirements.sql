-- 保留已有记录；历史记录的学号待用户补齐，附件 ID、路径与所有权保持不变。
ALTER TABLE reimbursements ADD COLUMN student_id TEXT NOT NULL DEFAULT '';

CREATE TABLE reimbursement_attachments_new (
    id TEXT PRIMARY KEY,
    reimbursement_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('invoice', 'payment', 'travel_approval', 'itinerary')),
    stored_name TEXT NOT NULL UNIQUE,
    original_name TEXT NOT NULL,
    content_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
    created_at REAL NOT NULL,
    FOREIGN KEY (reimbursement_id) REFERENCES reimbursements(id) ON DELETE CASCADE
);
INSERT INTO reimbursement_attachments_new SELECT * FROM reimbursement_attachments;
DROP TABLE reimbursement_attachments;
ALTER TABLE reimbursement_attachments_new RENAME TO reimbursement_attachments;
CREATE INDEX idx_reimb_att_record
    ON reimbursement_attachments(reimbursement_id, created_at);
