"""SQL access for local task submission metadata.

Uploaded script bodies (and their Worker environment) are never persisted
locally: script tasks keep only the display name, owner and kind.  Ordinary
command tasks keep their existing ``command`` text behaviour, matching the
local history and public queue fields that existed before script uploads.
"""

from __future__ import annotations

import time
import uuid

from neuops.infra.database import Database

_SUBMISSION_COLUMNS = (
    "id", "task_id", "node_id", "user_name", "command", "created_at",
    "submission_kind", "script_name", "owner_user_id",
)
_SUBMISSION_SELECT = ", ".join(_SUBMISSION_COLUMNS)


class TaskSubmissionRepository:
    def __init__(self, database: Database | None = None):
        self.db = database or Database.get_instance()

    def record(
        self,
        task_id: str,
        node_id: str,
        user_name: str,
        command: str = "",
        *,
        submission_kind: str = "command",
        script_name: str | None = None,
        owner_user_id: str | None = None,
    ) -> str:
        """Register one submission and return the local record id.

        For script tasks ``command`` must stay the fixed, secret-free public
        label; the script body is never accepted by this repository.
        """
        if submission_kind not in ("command", "script"):
            raise ValueError("submission_kind 只能是 command 或 script")
        with self.db.connection() as conn:
            sub_id = uuid.uuid4().hex[:12]
            conn.execute(
                "INSERT INTO task_submissions "
                "(id, task_id, node_id, user_name, command, created_at, "
                " submission_kind, script_name, owner_user_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    sub_id, task_id, node_id, user_name, command, time.time(),
                    submission_kind, script_name, owner_user_id,
                ),
            )
            conn.commit()
            return sub_id

    def list_for_user(self, user_name: str, limit: int = 200) -> list[dict]:
        with self.db.connection() as conn:
            rows = conn.execute(
                f"SELECT {_SUBMISSION_SELECT} FROM task_submissions "
                "WHERE user_name=? ORDER BY created_at DESC LIMIT ?",
                (user_name, limit),
            ).fetchall()
            return [dict(row) for row in rows]

    def get_by_task(self, node_id: str, task_id: str) -> dict | None:
        """Look up one task's metadata scoped to its node.

        A Worker task id is not globally unique, so ownership checks must use
        the ``(node_id, task_id)`` pair and never task_id alone.
        """
        with self.db.connection() as conn:
            row = conn.execute(
                f"SELECT {_SUBMISSION_SELECT} FROM task_submissions "
                "WHERE node_id=? AND task_id=? "
                "ORDER BY created_at DESC LIMIT 1",
                (node_id, task_id),
            ).fetchone()
            return dict(row) if row else None

    def script_metadata_for_node(
        self, node_id: str, task_ids: list[str],
    ) -> dict[str, dict]:
        """Return local script metadata for the requested task ids.

        Queue/aggregate/detail responses use this to replace the public label
        with ``script_name`` and to decide ownership by NeuOps user id rather
        than the worker-visible OS username.
        """
        ids = [str(item) for item in task_ids if item]
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT task_id, submission_kind, script_name, owner_user_id, "
                "       user_name "
                "FROM task_submissions "
                f"WHERE node_id=? AND task_id IN ({placeholders}) "
                "ORDER BY created_at DESC",
                [node_id, *ids],
            ).fetchall()
        result: dict[str, dict] = {}
        for row in rows:
            # Newest record wins when a task id is re-registered.
            result.setdefault(row["task_id"], dict(row))
        return result
