from __future__ import annotations

import importlib
import sqlite3
import sys
from pathlib import Path

import pytest

from neuops.infra.migrations import (
    MigrationError,
    backup_database,
    check_database,
    migrate_database,
    require_current_schema,
    schema_status,
)
from neuops.infra.database import (
    MIGRATIONS_PACKAGE as MASTER_MIGRATIONS,
    REQUIRED_COLUMNS as MASTER_COLUMNS,
    REQUIRED_INDEXES as MASTER_INDEXES,
)


@pytest.mark.parametrize(
    ("package", "columns", "indexes", "pending", "history"),
    [
        (
            MASTER_MIGRATIONS, MASTER_COLUMNS, MASTER_INDEXES,
            (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13),
            [(1, "initial"), (2, "user_system"),
             (3, "node_credentials_password"),
             (4, "ops_tickets"), (5, "user_email"),
             (6, "sub2api_integration"), (7, "sub2api_access"),
             (8, "sub2api_service_settings"),
             (9, "reimbursements"), (10, "task_submission_scripts"),
             (11, "reimbursement_requirements"),
             (12, "reimbursement_project_group"), (13, "discussions")],
        ),
    ],
)
def test_fresh_database_migrates_to_current(
    tmp_path, package, columns, indexes, pending, history,
):
    database = tmp_path / "fresh.db"

    before = schema_status(database, package)
    assert before.state == "missing"
    assert before.pending == pending

    after = migrate_database(database, package, columns, indexes)

    assert after.state == "current"
    assert after.current == history[-1][0]
    require_current_schema(database, package, columns, indexes)
    checked = check_database(database, package, columns, indexes)
    assert checked.state == "current"

    with sqlite3.connect(database) as conn:
        rows = conn.execute(
            "SELECT version, name, checksum FROM schema_migrations "
            "ORDER BY version"
        ).fetchall()
    assert [row[0:2] for row in rows] == history
    assert all(row[2].startswith("sha256:") for row in rows)


def test_unknown_existing_database_is_refused_without_mutation(tmp_path):
    database = tmp_path / "unknown.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE unrelated (value TEXT)")

    with pytest.raises(MigrationError, match="缺少"):
        migrate_database(
            database,
            MASTER_MIGRATIONS,
            MASTER_COLUMNS,
            MASTER_INDEXES,
        )

    with sqlite3.connect(database) as conn:
        history = conn.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
    assert history is None


def test_empty_migration_history_cannot_bypass_schema_adoption(tmp_path):
    database = tmp_path / "fake-tracked.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                checksum TEXT NOT NULL,
                applied_at TEXT NOT NULL
            );
            CREATE TABLE unrelated (value TEXT);
        """)

    with pytest.raises(MigrationError, match="没有任何记录"):
        migrate_database(
            database,
            MASTER_MIGRATIONS,
            MASTER_COLUMNS,
            MASTER_INDEXES,
        )


def test_current_history_does_not_hide_broken_schema(tmp_path):
    database = tmp_path / "broken-current.db"
    migrate_database(
        database,
        MASTER_MIGRATIONS,
        MASTER_COLUMNS,
        MASTER_INDEXES,
    )
    with sqlite3.connect(database) as conn:
        conn.execute("DROP INDEX idx_users_username")
        conn.commit()

    with pytest.raises(MigrationError, match="缺少索引"):
        require_current_schema(
            database,
            MASTER_MIGRATIONS,
            MASTER_COLUMNS,
            MASTER_INDEXES,
        )


def _temporary_migration_package(tmp_path: Path, files: dict[str, str]) -> str:
    package_name = f"migration_fixture_{tmp_path.name.replace('-', '_')}"
    package = tmp_path / package_name
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    for name, content in files.items():
        (package / name).write_text(content, encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    importlib.invalidate_caches()
    return package_name


def test_failed_migration_rolls_back_only_that_version(tmp_path):
    package = _temporary_migration_package(tmp_path, {
        "0001_initial.sql": "CREATE TABLE records (id INTEGER PRIMARY KEY);",
        "0002_broken.sql": (
            "ALTER TABLE records ADD COLUMN value TEXT;\n"
            "INSERT INTO table_that_does_not_exist VALUES (1);"
        ),
    })
    database = tmp_path / "broken.db"

    with pytest.raises(sqlite3.OperationalError):
        migrate_database(database, package, {}, ())

    with sqlite3.connect(database) as conn:
        versions = conn.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(records)")
        }
    assert versions == [(1,)]
    assert columns == {"id"}


def test_python_migration_cannot_commit_runner_transaction(tmp_path):
    package = _temporary_migration_package(tmp_path, {
        "0001_initial.py": (
            "def upgrade(conn):\n"
            "    conn.execute('CREATE TABLE escaped (value TEXT)')\n"
            "    conn.commit()\n"
        ),
    })
    database = tmp_path / "illegal-commit.db"

    with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
        migrate_database(database, package, {}, ())

    with sqlite3.connect(database) as conn:
        escaped = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='escaped'"
        ).fetchone()
        versions = conn.execute(
            "SELECT version FROM schema_migrations"
        ).fetchall()
    assert escaped is None
    assert versions == []


def test_applied_migration_checksum_drift_is_rejected(tmp_path):
    package = _temporary_migration_package(tmp_path, {
        "0001_initial.sql": "CREATE TABLE records (id INTEGER PRIMARY KEY);",
    })
    database = tmp_path / "drift.db"
    migrate_database(database, package, {}, ())

    package_path = tmp_path / package
    (package_path / "0001_initial.sql").write_text(
        "CREATE TABLE records (id INTEGER PRIMARY KEY, changed TEXT);",
        encoding="utf-8",
    )

    with pytest.raises(MigrationError, match="checksum"):
        schema_status(database, package)


def test_backup_uses_consistent_sqlite_copy(tmp_path):
    database = tmp_path / "source.db"
    migrate_database(
        database,
        MASTER_MIGRATIONS,
        MASTER_COLUMNS,
        MASTER_INDEXES,
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO users (id, username, password_hash, role, created_at) "
            "VALUES ('u1', 'alice', 'x', 'admin', 0.0)"
        )
        conn.commit()

    backup = backup_database(database, tmp_path / "backups", "master")

    assert backup.is_file()
    assert check_database(
        backup,
        MASTER_MIGRATIONS,
        MASTER_COLUMNS,
        MASTER_INDEXES,
    ).state == "current"
    with sqlite3.connect(backup) as conn:
        count = conn.execute("SELECT count(*) FROM users").fetchone()[0]
    assert count == 1


def test_legacy_v1_database_can_be_adopted_with_legacy_schema(tmp_path):
    """旧库没有 schema_migrations / ops 表时，按 v1 结构接管后继续迁移。"""
    from neuops.infra.database import (
        LEGACY_REQUIRED_COLUMNS,
        LEGACY_REQUIRED_INDEXES,
    )

    database = tmp_path / "legacy.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE folders (
                id TEXT PRIMARY KEY, name TEXT NOT NULL,
                parent_id TEXT DEFAULT NULL, created_at REAL
            );
            CREATE INDEX idx_folder_parent ON folders(parent_id);
            CREATE TABLE users (
                id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL, role TEXT DEFAULT 'user',
                created_at REAL
            );
            CREATE INDEX idx_users_username ON users(username);
            CREATE TABLE user_credentials (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                node_name TEXT NOT NULL, username TEXT NOT NULL,
                created_at REAL, UNIQUE(user_id, node_name)
            );
            CREATE INDEX idx_uc_user ON user_credentials(user_id);
            CREATE TABLE experiments (
                id TEXT PRIMARY KEY, title TEXT NOT NULL,
                blocks TEXT DEFAULT '[]', tags TEXT DEFAULT '[]',
                created_by TEXT DEFAULT '', folder_id TEXT DEFAULT NULL,
                created_at REAL, updated_at REAL
            );
            CREATE INDEX idx_exp_created ON experiments(created_at);
            CREATE INDEX idx_exp_created_by ON experiments(created_by);
            CREATE INDEX idx_exp_folder ON experiments(folder_id);
        """)
        conn.commit()

    status = migrate_database(
        database, MASTER_MIGRATIONS, MASTER_COLUMNS, MASTER_INDEXES,
        legacy_columns=LEGACY_REQUIRED_COLUMNS,
        legacy_indexes=LEGACY_REQUIRED_INDEXES,
    )
    assert status.state == "current"
    assert status.current == 13
    with sqlite3.connect(database) as conn:
        tables = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")
        }
        versions = [
            row[0] for row in conn.execute(
                "SELECT version FROM schema_migrations ORDER BY version")
        ]
    assert "ops_tickets" in tables
    assert "sub2api_user_links" in tables
    assert "sub2api_service_settings" in tables
    assert "reimbursements" in tables
    assert versions == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]


def test_existing_ops_schema_and_data_remain_after_feature_removal(tmp_path):
    """功能移除不删除历史 ops 表/数据，也不破坏迁移 checksum。"""
    database = tmp_path / "master-with-ops.db"
    migrate_database(
        database,
        MASTER_MIGRATIONS,
        MASTER_COLUMNS,
        MASTER_INDEXES,
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO ops_tickets "
            "(id, title, created_by, created_at, updated_at) "
            "VALUES ('legacy-ticket', '历史工单', 'alice', 1.0, 1.0)"
        )
        conn.commit()

    status = migrate_database(
        database,
        MASTER_MIGRATIONS,
        MASTER_COLUMNS,
        MASTER_INDEXES,
    )
    assert status.state == "current"
    assert status.current == 13
    with sqlite3.connect(database) as conn:
        title = conn.execute(
            "SELECT title FROM ops_tickets WHERE id='legacy-ticket'"
        ).fetchone()[0]
        tables = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert title == "历史工单"
    assert "ops_tickets" in tables
    assert "ops_knowledge" in tables


def test_migration_0009_preserves_existing_experiment_data(
    tmp_path, monkeypatch,
):
    """升级只新增报账表，旧 experiments/folders 历史行保持可读。"""
    import importlib.resources
    import sys
    import uuid

    package_name = f"legacy_migrations_{uuid.uuid4().hex[:8]}"
    package_dir = tmp_path / package_name
    package_dir.mkdir()
    (package_dir / "__init__.py").write_text("", encoding="utf-8")
    source = importlib.resources.files(MASTER_MIGRATIONS)
    for resource in source.iterdir():
        if resource.name[:4].isdigit() and int(resource.name[:4]) <= 8:
            (package_dir / resource.name).write_bytes(resource.read_bytes())

    script_columns = {"submission_kind", "script_name", "owner_user_id"}
    old_columns = {
        key: tuple(
            column for column in value
            if not (key == "task_submissions" and column in script_columns)
        )
        for key, value in MASTER_COLUMNS.items()
        if not key.startswith(("reimbursement", "discussion"))
    }
    old_indexes = tuple(
        name for name in MASTER_INDEXES
        if not name.startswith(("idx_reimb", "idx_discussion")) and name != "idx_ts_owner")

    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        database = tmp_path / "upgrade.db"
        before = migrate_database(
            database, package_name, old_columns, old_indexes)
        assert before.current == 8
        with sqlite3.connect(database) as conn:
            conn.execute(
                "INSERT INTO folders (id, name, created_at) "
                "VALUES ('folder-old', '历史文件夹', 1.0)"
            )
            conn.execute(
                "INSERT INTO experiments "
                "(id, title, blocks, tags, created_by, folder_id, "
                " created_at, updated_at) "
                "VALUES ('exp-old', '历史实验', '[]', '[]', 'alice', "
                " 'folder-old', 1.0, 1.0)"
            )
            conn.commit()

        after = migrate_database(
            database, MASTER_MIGRATIONS, MASTER_COLUMNS, MASTER_INDEXES)
        assert after.current == 13
        with sqlite3.connect(database) as conn:
            experiment = conn.execute(
                "SELECT title, created_by, folder_id FROM experiments "
                "WHERE id='exp-old'").fetchone()
            folder = conn.execute(
                "SELECT name FROM folders WHERE id='folder-old'").fetchone()
            tables = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")
            }
            versions = [
                row[0] for row in conn.execute(
                    "SELECT version FROM schema_migrations ORDER BY version")
            ]
        assert experiment == ("历史实验", "alice", "folder-old")
        assert folder == ("历史文件夹",)
        assert {"experiments", "folders", "reimbursements"} <= tables
        assert versions == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]
    finally:
        sys.path[:] = [
            path for path in sys.path if path != str(tmp_path)
        ]
        for module_name in list(sys.modules):
            if module_name == package_name or module_name.startswith(
                    package_name + "."):
                del sys.modules[module_name]


def test_sub2api_access_defaults_to_denied_and_admin_can_grant(tmp_path):
    database = tmp_path / "master-access.db"
    migrate_database(
        database,
        MASTER_MIGRATIONS,
        MASTER_COLUMNS,
        MASTER_INDEXES,
    )
    from neuops.infra.database import Database

    db = Database(str(database))
    user_id = db.create_user("alice", "pass1234")
    assert db.get_user(user_id)["sub2api_enabled"] == 0

    assert db.set_user_sub2api_enabled(user_id, True) is True
    assert db.get_user(user_id)["sub2api_enabled"] == 1
    # 撤销准入只改变访问，不删除任何映射数据。
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO sub2api_user_links "
            "(local_user_id, upstream_user_id, upstream_email, state, "
            " created_at, updated_at) "
            "VALUES (?, 42, 'mapped@example.invalid', 'active', 1, 1)",
            (user_id,),
        )
        conn.commit()
    db.set_user_sub2api_enabled(user_id, False)
    with sqlite3.connect(database) as conn:
        link = conn.execute(
            "SELECT upstream_user_id FROM sub2api_user_links "
            "WHERE local_user_id=?", (user_id,)
        ).fetchone()
    assert link[0] == 42


def test_discussions_upgrade_from_v12_preserves_users_and_is_repeatable(tmp_path, monkeypatch):
    from neuops.infra import migrations

    database = tmp_path / "v12.db"
    history = migrations.discover_migrations(MASTER_MIGRATIONS)
    columns = {k: v for k, v in MASTER_COLUMNS.items() if not k.startswith("discussion")}
    indexes = tuple(i for i in MASTER_INDEXES if not i.startswith("idx_discussion"))
    with monkeypatch.context() as before:
        before.setattr(migrations, "discover_migrations", lambda _: history[:12])
        assert migrate_database(database, MASTER_MIGRATIONS, columns, indexes).current == 12
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO users(id,username,password_hash,role) VALUES('u','alice','hash','user')")
    for _ in range(2):
        status = migrate_database(database, MASTER_MIGRATIONS, MASTER_COLUMNS, MASTER_INDEXES)
        assert status.current == 13
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT username FROM users WHERE id='u'").fetchone() == ("alice",)
        assert conn.execute("SELECT count(*) FROM discussions").fetchone() == (0,)
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()


def test_migration_0011_preserves_attachment_metadata_and_cascade(tmp_path, monkeypatch):
    import importlib.resources
    import uuid
    name = f"before_requirements_{uuid.uuid4().hex[:8]}"
    package = tmp_path / name
    package.mkdir()
    (package / '__init__.py').write_text('')
    for resource in importlib.resources.files(MASTER_MIGRATIONS).iterdir():
        if resource.name[:4].isdigit() and int(resource.name[:4]) <= 10:
            (package / resource.name).write_bytes(resource.read_bytes())
    columns = {table: tuple(c for c in cols if not (table == 'reimbursements' and c in {'student_id', 'project_group'}))
               for table, cols in MASTER_COLUMNS.items() if not table.startswith("discussion")}
    indexes = tuple(i for i in MASTER_INDEXES if not i.startswith("idx_discussion"))
    monkeypatch.syspath_prepend(str(tmp_path))
    database = tmp_path / 'existing.db'
    migrate_database(database, name, columns, indexes)
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO users (id, username, password_hash, role) VALUES ('u1', 'alice', 'hash', 'user')")
        conn.execute("INSERT INTO reimbursements (id, user_id, name, title, amount_cents, status, created_at, updated_at) VALUES ('r1', 'u1', '张三', '旧记录', 12345, 'submitted', 1, 2)")
        conn.execute("INSERT INTO reimbursement_attachments VALUES ('a1', 'r1', 'invoice', 'stored.png', '发票.png', 'image/png', 32, 1)")
    migrated = migrate_database(database, MASTER_MIGRATIONS, MASTER_COLUMNS, MASTER_INDEXES)
    assert migrated.current == 13
    with sqlite3.connect(database) as conn:
        conn.execute('PRAGMA foreign_keys=ON')
        assert conn.execute('SELECT name, amount_cents, status, student_id, project_group FROM reimbursements').fetchone() == ('张三', 12345, 'submitted', '', '')
        assert conn.execute('SELECT id, stored_name, original_name FROM reimbursement_attachments').fetchone() == ('a1', 'stored.png', '发票.png')
        assert conn.execute('PRAGMA foreign_key_check').fetchall() == []
        conn.execute("INSERT INTO reimbursement_attachments VALUES ('a2', 'r1', 'itinerary', 'trip.pdf', '行程.pdf', 'application/pdf', 1, 2)")
        conn.execute("DELETE FROM reimbursements WHERE id='r1'")
        assert conn.execute('SELECT COUNT(*) FROM reimbursement_attachments').fetchone()[0] == 0
