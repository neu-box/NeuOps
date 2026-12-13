"""Shared SQLite connection lifecycle and schema boundary.

Feature SQL lives in each feature's ``repository.py``.  This module only owns
the connection factory, the single database path and the schema contract used
by the migration runner.  ``Database`` intentionally keeps a thin compatibility
facade (delegating, never duplicating SQL) for older source integrations and
existing tests; new code should import the feature repository directly.

Usage:
    from neuops.infra.database import Database
    db = Database.get_instance()
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager

from neuops.config import env_text, user_data_dir
from neuops.infra.migrations import require_current_schema
from neuops.infra.sqlite_runtime import sqlite_connection

MIGRATIONS_PACKAGE = "neuops.migrations"
REQUIRED_COLUMNS = {
    "users": (
        "id", "username", "password_hash", "role", "created_at",
        "is_active", "last_login_at", "email", "email_verified_at",
        "sub2api_enabled",
    ),
    "user_credentials": (
        "id", "user_id", "node_name", "username", "created_at",
        "password", "updated_at",
    ),
    "experiments": (
        "id", "title", "blocks", "tags", "created_by", "folder_id",
        "created_at", "updated_at",
    ),
    "folders": ("id", "name", "parent_id", "created_at"),
    "task_submissions": (
        "id", "task_id", "node_id", "user_name", "command", "created_at",
        "submission_kind", "script_name", "owner_user_id",
    ),
    "email_login_codes": (
        "id", "user_id", "email", "code_hash", "created_at", "expires_at",
        "used_at", "attempts",
    ),
    "sub2api_service_credentials": (
        "id", "base_url", "admin_user_id", "admin_email",
        "access_token_enc", "refresh_token_enc", "token_expires_at",
        "created_at", "updated_at",
    ),
    "sub2api_user_links": (
        "local_user_id", "upstream_user_id", "upstream_email",
        "upstream_username", "password_enc", "state", "conflict_detail",
        "created_at", "updated_at",
    ),
    "sub2api_service_settings": (
        "id", "base_url", "updated_at",
    ),
    "reimbursements": (
        "id", "user_id", "owner_username", "name", "student_id", "project_group", "title",
        "amount_cents", "expense_date", "category", "invoice_number",
        "note", "status", "created_at", "updated_at", "submitted_at",
    ),
    "reimbursement_attachments": (
        "id", "reimbursement_id", "kind", "stored_name",
        "original_name", "content_type", "size_bytes", "created_at",
    ),
    "discussions": (
        "id", "author_id", "title", "body", "poll_type", "prompt",
        "answer_required", "pinned", "created_at", "deadline", "closed_at", "conclusion",
    ),
    "discussion_options": ("discussion_id", "id", "label"),
    "discussion_votes": ("discussion_id", "user_id", "answer", "updated_at"),
    "discussion_choices": ("discussion_id", "user_id", "option_id"),
    "discussion_comments": ("id", "discussion_id", "user_id", "body", "created_at"),
}
# Neu Box 0.2.2 / schema v1 的原始结构：仅在接管“已有业务表但没有
# schema_migrations”的旧数据库时校验，避免后续迁移新增的表阻止数据迁移。
LEGACY_REQUIRED_COLUMNS = {
    "users": ("id", "username", "password_hash", "role", "created_at"),
    "user_credentials": (
        "id", "user_id", "node_name", "username", "created_at",
    ),
    "experiments": (
        "id", "title", "blocks", "tags", "created_by", "folder_id",
        "created_at", "updated_at",
    ),
    "folders": ("id", "name", "parent_id", "created_at"),
}
LEGACY_REQUIRED_INDEXES = (
    "idx_users_username",
    "idx_uc_user",
    "idx_exp_created",
    "idx_exp_created_by",
    "idx_exp_folder",
    "idx_folder_parent",
)

REQUIRED_INDEXES = (
    "idx_users_username",
    "idx_uc_user",
    "idx_exp_created",
    "idx_exp_created_by",
    "idx_exp_folder",
    "idx_folder_parent",
    "idx_ts_user",
    "idx_ts_node",
    "idx_ts_owner",
    "idx_users_email",
    "idx_email_codes_user",
    "idx_email_codes_email",
    "idx_sub2api_links_upstream",
    "idx_sub2api_links_state",
    "idx_reimb_user_created",
    "idx_reimb_expense_date",
    "idx_reimb_status",
    "idx_reimb_category",
    "idx_reimb_att_record",
    "idx_discussions_order",
    "idx_discussion_choices_option",
    "idx_discussion_comments_time",
)


def database_path() -> str:
    explicit = env_text("NEU_BOX_DB_PATH")
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    legacy_dir = env_text("db_dir")
    if legacy_dir:
        return os.path.abspath(os.path.join(os.path.expanduser(legacy_dir), "master.db"))
    return str(user_data_dir("master") / "master.db")


class Database:
    """SQLite database singleton — one short-lived connection per operation."""

    _instance: "Database | None" = None

    def __init__(self, db_path: str | None = None):
        self._db_path = os.path.abspath(db_path or database_path())
        os.makedirs(os.path.dirname(self._db_path), exist_ok=True)
        require_current_schema(
            self._db_path,
            MIGRATIONS_PACKAGE,
            REQUIRED_COLUMNS,
            REQUIRED_INDEXES,
        )
        # WAL 是数据库级持久设置，只在单线程启动阶段配置一次。
        with sqlite_connection(self._db_path, timeout=5) as conn:
            conn.execute("PRAGMA journal_mode=WAL")

    @classmethod
    def get_instance(cls) -> "Database":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @property
    def path(self) -> str:
        return self._db_path

    @contextmanager
    def connection(self):
        """每操作独立连接，用完自动关闭；外键与锁等待统一开启。"""
        with sqlite_connection(self._db_path, timeout=5) as conn:
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.row_factory = sqlite3.Row
            yield conn

    # Old private name kept for source compatibility; it is the same
    # short-lived connection context manager.
    _conn = connection

    # ── Compatibility facade ─────────────────────────────────
    # SQL is implemented in feature repositories; these wrappers exist only so
    # older imports/tests keep working during the directory migration.

    def _users(self):
        from neuops.features.auth.repository import UsersRepository
        return UsersRepository(self)

    def _credentials(self):
        from neuops.features.auth.repository import CredentialsRepository
        return CredentialsRepository(self)

    def _email_codes(self):
        from neuops.features.auth.repository import EmailCodesRepository
        return EmailCodesRepository(self)

    def _submissions(self):
        from neuops.features.tasks.repository import TaskSubmissionRepository
        return TaskSubmissionRepository(self)

    # users
    def create_user(self, *args, **kwargs):
        return self._users().create_user(*args, **kwargs)

    def verify_user(self, *args, **kwargs):
        return self._users().verify_user(*args, **kwargs)

    def get_user(self, *args, **kwargs):
        return self._users().get_user(*args, **kwargs)

    def get_user_by_username(self, *args, **kwargs):
        return self._users().get_user_by_username(*args, **kwargs)

    def get_user_by_email(self, *args, **kwargs):
        return self._users().get_user_by_email(*args, **kwargs)

    def update_email(self, *args, **kwargs):
        return self._users().update_email(*args, **kwargs)

    def mark_email_verified(self, *args, **kwargs):
        return self._users().mark_email_verified(*args, **kwargs)

    def list_admin_emails(self, *args, **kwargs):
        return self._users().list_admin_emails(*args, **kwargs)

    def list_users(self, *args, **kwargs):
        return self._users().list_users(*args, **kwargs)

    def update_last_login(self, *args, **kwargs):
        return self._users().update_last_login(*args, **kwargs)

    def set_user_role(self, *args, **kwargs):
        return self._users().set_user_role(*args, **kwargs)

    def set_user_sub2api_enabled(self, *args, **kwargs):
        return self._users().set_user_sub2api_enabled(*args, **kwargs)

    def set_user_active(self, *args, **kwargs):
        return self._users().set_user_active(*args, **kwargs)

    def count_active_admins(self, *args, **kwargs):
        return self._users().count_active_admins(*args, **kwargs)

    def update_password(self, *args, **kwargs):
        return self._users().update_password(*args, **kwargs)

    # node credentials
    def save_credential(self, *args, **kwargs):
        return self._credentials().save(*args, **kwargs)

    def get_credential(self, *args, **kwargs):
        return self._credentials().get(*args, **kwargs)

    def get_credential_password(self, *args, **kwargs):
        return self._credentials().get_password(*args, **kwargs)

    def get_credentials(self, *args, **kwargs):
        return self._credentials().list_for_user(*args, **kwargs)

    def delete_credential(self, *args, **kwargs):
        return self._credentials().delete(*args, **kwargs)

    # email login codes
    def clear_email_codes(self, *args, **kwargs):
        return self._email_codes().clear_for_user(*args, **kwargs)

    def create_email_code(self, *args, **kwargs):
        return self._email_codes().create(*args, **kwargs)

    def latest_email_code_at(self, *args, **kwargs):
        return self._email_codes().latest_at(*args, **kwargs)

    def get_email_code(self, *args, **kwargs):
        return self._email_codes().latest_active(*args, **kwargs)

    def increment_email_code_attempts(self, *args, **kwargs):
        return self._email_codes().increment_attempts(*args, **kwargs)

    def consume_email_code(self, *args, **kwargs):
        return self._email_codes().consume(*args, **kwargs)

    # task submission registry
    def record_submission(self, *args, **kwargs):
        return self._submissions().record(*args, **kwargs)

    def list_submissions(self, *args, **kwargs):
        return self._submissions().list_for_user(*args, **kwargs)
