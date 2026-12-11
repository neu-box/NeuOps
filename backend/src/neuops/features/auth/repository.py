"""SQL access for users, node credentials and email login codes.

All SQL for the auth/users features lives here.  API/service modules must not
open ad-hoc queries; they use these repositories through the database
connection factory.
"""

from __future__ import annotations

import sqlite3
import time
import uuid

from neuops.infra.crypto import decrypt_secret, encrypt_secret
from neuops.infra.database import Database

_USER_PUBLIC_COLUMNS = (
    "id, username, role, created_at, is_active, last_login_at, "
    "email, email_verified_at, sub2api_enabled"
)


def hash_password(password: str) -> str:
    import bcrypt
    return bcrypt.hashpw(
        password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def check_password(password: str, password_hash: str) -> bool:
    import bcrypt
    return bcrypt.checkpw(
        password.encode("utf-8"), password_hash.encode("utf-8"))


class UsersRepository:
    def __init__(self, database: Database | None = None):
        self.db = database or Database.get_instance()

    def create_user(
        self,
        username: str,
        password: str,
        role: str = "user",
        email: str = "",
        sub2api_enabled: bool = False,
    ) -> str | None:
        """Create a user and return its id; duplicate username/email → None.

        sub2api access defaults to denied; only the administrator creation
        entry point may enable it explicitly.
        """
        with self.db.connection() as conn:
            uid = uuid.uuid4().hex[:12]
            now = time.time()
            try:
                conn.execute(
                    "INSERT INTO users "
                    "(id, username, password_hash, role, created_at, email, "
                    " sub2api_enabled) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        uid, username, hash_password(password), role, now,
                        email.strip().lower() or None,
                        1 if sub2api_enabled else 0,
                    ),
                )
                conn.commit()
                return uid
            except sqlite3.IntegrityError:
                return None

    def verify_user(self, username: str, password: str) -> dict | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE username=?", (username,),
            ).fetchone()
            if not row:
                return None
            if not check_password(password, row["password_hash"]):
                return None
            return dict(row)

    def get_user(self, user_id: str) -> dict | None:
        with self.db.connection() as conn:
            row = conn.execute(
                f"SELECT {_USER_PUBLIC_COLUMNS} FROM users WHERE id=?",
                (user_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_user_by_username(self, username: str) -> dict | None:
        with self.db.connection() as conn:
            row = conn.execute(
                f"SELECT {_USER_PUBLIC_COLUMNS} FROM users WHERE username=?",
                (username,),
            ).fetchone()
            return dict(row) if row else None

    def get_user_by_email(self, email: str) -> dict | None:
        with self.db.connection() as conn:
            row = conn.execute(
                f"SELECT {_USER_PUBLIC_COLUMNS} FROM users WHERE email=?",
                (email.strip().lower(),),
            ).fetchone()
            return dict(row) if row else None

    def update_email(self, user_id: str, email: str) -> bool:
        with self.db.connection() as conn:
            try:
                cursor = conn.execute(
                    "UPDATE users SET email=?, email_verified_at=NULL WHERE id=?",
                    (email.strip().lower() or None, user_id),
                )
                conn.commit()
                return cursor.rowcount > 0
            except sqlite3.IntegrityError:
                return False

    def mark_email_verified(self, user_id: str) -> bool:
        with self.db.connection() as conn:
            cursor = conn.execute(
                "UPDATE users SET email_verified_at=? WHERE id=?",
                (time.time(), user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def list_admin_emails(self) -> list[str]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT email FROM users "
                "WHERE role='admin' AND is_active=1 "
                "AND email IS NOT NULL AND email != ''"
            ).fetchall()
            return [str(row["email"]) for row in rows]

    def list_users(self) -> list[dict]:
        with self.db.connection() as conn:
            rows = conn.execute(
                f"SELECT {_USER_PUBLIC_COLUMNS} FROM users ORDER BY created_at"
            ).fetchall()
            return [dict(row) for row in rows]

    def update_last_login(self, user_id: str) -> None:
        with self.db.connection() as conn:
            conn.execute(
                "UPDATE users SET last_login_at=? WHERE id=?",
                (time.time(), user_id),
            )
            conn.commit()

    def set_user_role(self, user_id: str, role: str) -> bool:
        if role not in ("user", "admin"):
            return False
        with self.db.connection() as conn:
            cursor = conn.execute(
                "UPDATE users SET role=? WHERE id=?", (role, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def set_user_sub2api_enabled(self, user_id: str, enabled: bool) -> bool:
        with self.db.connection() as conn:
            cursor = conn.execute(
                "UPDATE users SET sub2api_enabled=? WHERE id=?",
                (1 if enabled else 0, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def set_user_active(self, user_id: str, active: bool) -> bool:
        with self.db.connection() as conn:
            cursor = conn.execute(
                "UPDATE users SET is_active=? WHERE id=?",
                (1 if active else 0, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def count_active_admins(self) -> int:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM users "
                "WHERE role='admin' AND is_active=1"
            ).fetchone()
            return int(row["n"]) if row else 0

    def update_password(self, user_id: str, new_password: str) -> bool:
        with self.db.connection() as conn:
            cursor = conn.execute(
                "UPDATE users SET password_hash=? WHERE id=?",
                (hash_password(new_password), user_id),
            )
            conn.commit()
            return cursor.rowcount > 0


class CredentialsRepository:
    def __init__(self, database: Database | None = None):
        self.db = database or Database.get_instance()

    def save(
        self,
        user_id: str,
        node_name: str,
        username: str,
        password: str | None = None,
    ) -> bool:
        """Save a credential.

        ``password=None`` keeps the existing password, ``""`` clears it and a
        non-empty string replaces the encrypted value.
        """
        with self.db.connection() as conn:
            now = time.time()
            existing = conn.execute(
                "SELECT id, password FROM user_credentials "
                "WHERE user_id=? AND node_name=?",
                (user_id, node_name),
            ).fetchone()
            if existing:
                if password is None:
                    conn.execute(
                        "UPDATE user_credentials "
                        "SET username=?, updated_at=? WHERE id=?",
                        (username, now, existing["id"]),
                    )
                else:
                    token = encrypt_secret(password) if password else None
                    conn.execute(
                        "UPDATE user_credentials "
                        "SET username=?, password=?, updated_at=? WHERE id=?",
                        (username, token, now, existing["id"]),
                    )
            else:
                cid = uuid.uuid4().hex[:12]
                token = encrypt_secret(password) if password else None
                conn.execute(
                    "INSERT INTO user_credentials "
                    "(id, user_id, node_name, username, password, "
                    " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (cid, user_id, node_name, username, token, now, now),
                )
            conn.commit()
            return True

    def get(self, user_id: str, node_name: str) -> dict | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT node_name, username, password, created_at, updated_at "
                "FROM user_credentials WHERE user_id=? AND node_name=?",
                (user_id, node_name),
            ).fetchone()
            return dict(row) if row else None

    def get_password(self, user_id: str, node_name: str) -> str | None:
        cred = self.get(user_id, node_name)
        if not cred or not cred.get("password"):
            return None
        return decrypt_secret(cred["password"])

    def list_for_user(self, user_id: str) -> list[dict]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT node_name, username, created_at, updated_at, password "
                "FROM user_credentials WHERE user_id=? ORDER BY node_name",
                (user_id,),
            ).fetchall()
            return [
                {
                    "node_name": row["node_name"],
                    "username": row["username"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "has_password": bool(row["password"]),
                }
                for row in rows
            ]

    def delete(self, user_id: str, node_name: str) -> bool:
        with self.db.connection() as conn:
            cursor = conn.execute(
                "DELETE FROM user_credentials WHERE user_id=? AND node_name=?",
                (user_id, node_name),
            )
            conn.commit()
            return cursor.rowcount > 0


class EmailCodesRepository:
    def __init__(self, database: Database | None = None):
        self.db = database or Database.get_instance()

    def clear_for_user(self, user_id: str) -> None:
        with self.db.connection() as conn:
            conn.execute(
                "DELETE FROM email_login_codes WHERE user_id=?", (user_id,),
            )
            conn.commit()

    def create(
        self,
        user_id: str,
        email: str,
        code_hash: str,
        expires_at: float,
    ) -> str:
        with self.db.connection() as conn:
            code_id = uuid.uuid4().hex[:16]
            conn.execute(
                "INSERT INTO email_login_codes "
                "(id, user_id, email, code_hash, created_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    code_id, user_id, email.strip().lower(), code_hash,
                    time.time(), expires_at,
                ),
            )
            conn.commit()
            return code_id

    def latest_at(self, user_id: str) -> float | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT created_at FROM email_login_codes "
                "WHERE user_id=? ORDER BY created_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            return float(row["created_at"]) if row else None

    def latest_active(self, user_id: str) -> dict | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM email_login_codes "
                "WHERE user_id=? AND used_at IS NULL "
                "ORDER BY created_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            return dict(row) if row else None

    def increment_attempts(self, code_id: str) -> int:
        with self.db.connection() as conn:
            conn.execute(
                "UPDATE email_login_codes SET attempts=attempts+1 WHERE id=?",
                (code_id,),
            )
            conn.commit()
            row = conn.execute(
                "SELECT attempts FROM email_login_codes WHERE id=?",
                (code_id,),
            ).fetchone()
            return int(row["attempts"]) if row else 0

    def consume(self, code_id: str) -> bool:
        with self.db.connection() as conn:
            cursor = conn.execute(
                "UPDATE email_login_codes SET used_at=? "
                "WHERE id=? AND used_at IS NULL",
                (time.time(), code_id),
            )
            conn.commit()
            return cursor.rowcount > 0
