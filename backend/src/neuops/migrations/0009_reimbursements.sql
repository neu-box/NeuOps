-- 报账/发票与支付凭证记录。
--
-- 边界：
--   * 只有 draft / submitted 两种状态，没有审批、财务审核或付款状态；
--   * amount_cents 用整数分保存，避免浮点汇总误差；
--   * 附件只保存随机生成的文件名和原文件名元数据，实际文件位于
--     runtime/data/master/reimbursements（私有目录，0700/0600）；
--   * 不保存银行账号、收款账户或任何支付凭据。

CREATE TABLE reimbursements (
    id             TEXT PRIMARY KEY,
    user_id        TEXT NOT NULL,
    owner_username TEXT NOT NULL DEFAULT '',
    name           TEXT NOT NULL DEFAULT '',
    title          TEXT NOT NULL DEFAULT '',
    amount_cents   INTEGER NOT NULL DEFAULT 0 CHECK (amount_cents >= 0),
    expense_date   TEXT NOT NULL DEFAULT '',
    category       TEXT NOT NULL DEFAULT '',
    invoice_number TEXT NOT NULL DEFAULT '',
    note           TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL DEFAULT 'draft'
                   CHECK (status IN ('draft', 'submitted')),
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL,
    submitted_at   REAL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX idx_reimb_user_created
    ON reimbursements(user_id, created_at);
CREATE INDEX idx_reimb_expense_date
    ON reimbursements(expense_date);
CREATE INDEX idx_reimb_status
    ON reimbursements(status, created_at);
CREATE INDEX idx_reimb_category
    ON reimbursements(category, created_at);

CREATE TABLE reimbursement_attachments (
    id                TEXT PRIMARY KEY,
    reimbursement_id  TEXT NOT NULL,
    kind              TEXT NOT NULL
                      CHECK (kind IN ('invoice', 'payment')),
    stored_name       TEXT NOT NULL UNIQUE,
    original_name     TEXT NOT NULL,
    content_type      TEXT NOT NULL,
    size_bytes        INTEGER NOT NULL CHECK (size_bytes >= 0),
    created_at        REAL NOT NULL,
    FOREIGN KEY (reimbursement_id) REFERENCES reimbursements(id)
        ON DELETE CASCADE
);

CREATE INDEX idx_reimb_att_record
    ON reimbursement_attachments(reimbursement_id, created_at);
