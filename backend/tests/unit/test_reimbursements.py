"""报账 API：隔离、金额精度、提交校验、附件、筛选汇总与 CSV。"""

from __future__ import annotations

import csv
import io
import json
import stat
from pathlib import Path

import pytest

from neuops.infra.migrations import migrate_database
from neuops.infra.database import (
    Database,
    MIGRATIONS_PACKAGE,
    REQUIRED_COLUMNS,
    REQUIRED_INDEXES,
)

PASSWORD = "pass1234"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
WEBP = b"RIFF" + (32).to_bytes(4, "little") + b"WEBP" + b"\x00" * 24
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    database = tmp_path / "master.db"
    nodes = tmp_path / "nodes.json"
    nodes.write_text(json.dumps({"nodes_pool": []}), encoding="utf-8")
    dist = tmp_path / "web-dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>NeuOps SPA</html>", encoding="utf-8")
    migrate_database(database, MIGRATIONS_PACKAGE,
                     REQUIRED_COLUMNS, REQUIRED_INDEXES)
    monkeypatch.setenv("NEU_BOX_DB_PATH", str(database))
    monkeypatch.setenv("NEU_BOX_NODES_CONFIG", str(nodes))
    monkeypatch.setenv("NEUOPS_WEB_DIST", str(dist))
    monkeypatch.setenv("NEU_BOX_REIMBURSEMENT_DIR", str(tmp_path / "reimbursements"))
    monkeypatch.setenv("NEU_BOX_REIMBURSEMENT_MAX_FILE_BYTES", "1048576")
    monkeypatch.setenv("NEU_BOX_REIMBURSEMENT_MAX_ATTACHMENTS", "3")
    monkeypatch.delenv("NEU_BOX_LOGS_SHARED", raising=False)

    db = Database(str(database))
    Database._instance = db
    for name, role in (("alice", "user"), ("bob", "user"), ("root", "admin")):
        assert db.create_user(name, PASSWORD, role=role)

    from neuops.app import create_app

    app = create_app()
    yield {
        "client": app.test_client(),
        "app": app,
        "db": db,
        "root": tmp_path / "reimbursements",
    }
    Database._instance = None


def _login(client, username):
    response = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.get_json()


def _record(**overrides):
    data = {
        "name": "张三",
        "student_id": "001234567",
        "project_group": "agent组",
        "title": "差旅报销",
        "amount": "123.45",
        "expense_date": "2026-01-15",
        "category": "差旅",
        "invoice_number": "INV-001",
        "note": "测试",
        "status": "draft",
    }
    data.update(overrides)
    return data


def _create(client, **overrides):
    data = _record(**overrides)
    submitted = data["status"] == "submitted"
    response = client.post("/api/reimbursements", json={**data, "status": "draft"})
    assert response.status_code == 201, response.get_json()
    record = response.get_json()["reimbursement"]
    if submitted:
        kinds = ["invoice", "payment"]
        kinds += {"差旅": ["travel_approval"], "交通": ["itinerary"]}.get(data["category"], [])
        for kind in kinds:
            assert _upload(client, record["id"], kind=kind).status_code == 201
        response = client.put(f"/api/reimbursements/{record['id']}", json={"status": "submitted"})
        assert response.status_code == 200, response.get_json()
        record = response.get_json()["reimbursement"]
    return record


def _upload(client, record_id, content=PNG, filename="invoice.png",
            kind="invoice", content_type="image/png"):
    return client.post(
        f"/api/reimbursements/{record_id}/attachments",
        data={"kind": kind, "file": (io.BytesIO(content), filename, content_type)},
        content_type="multipart/form-data",
    )


def _files(root: Path) -> list[Path]:
    if not root.exists():
        return []
    return sorted(path for path in root.iterdir() if path.is_file())


def test_requires_login(env):
    client = env["client"]
    assert client.get("/api/reimbursements").status_code == 401
    assert client.get("/api/reimbursements/summary").status_code == 401
    assert client.get("/api/reimbursements/export.csv").status_code == 401
    assert client.post("/api/reimbursements", json={}).status_code == 401


def test_owner_is_server_side_and_admin_scope_is_explicit(env):
    client, db = env["client"], env["db"]
    alice = db.get_user_by_username("alice")
    bob = db.get_user_by_username("bob")
    root = db.get_user_by_username("root")

    _login(client, "alice")
    alice_record = _create(client, user_id=bob["id"], owner_username="bob")
    assert alice_record["user_id"] == alice["id"]
    assert alice_record["owner_username"] == "alice"
    assert alice_record["is_owner"] is True

    # Another ordinary user cannot see or modify it even with a spoofed query.
    _login(client, "bob")
    assert client.get(
        f"/api/reimbursements/{alice_record['id']}").status_code == 404
    assert client.put(
        f"/api/reimbursements/{alice_record['id']}",
        json={"title": "hacked"}).status_code == 404
    assert client.delete(
        f"/api/reimbursements/{alice_record['id']}").status_code == 404
    assert client.get(
        f"/api/reimbursements?user_id={alice['id']}"
    ).get_json()["reimbursements"] == []

    _login(client, "alice")
    _create(client, title="Alice second", amount="0.20", status="submitted")

    _login(client, "root")
    _create(client, title="Root record", amount="7.00", status="submitted")

    # Admin: empty user_id means all users, not the admin's own rows.
    all_rows = client.get("/api/reimbursements").get_json()
    assert all_rows["total"] == 3
    assert {row["owner_username"] for row in all_rows["reimbursements"]} == {
        "alice", "root"}
    assert client.get("/api/reimbursements/summary").get_json()["count"] == 3
    assert client.post(
        "/api/reimbursements", json=_record(title="third")).status_code == 201
    # The created POST above is root's own record; clean it for exact counts.
    root_rows = client.get(
        f"/api/reimbursements?user_id={root['id']}").get_json()
    assert root_rows["total"] == 2

    alice_rows = client.get(
        f"/api/reimbursements?user_id={alice['id']}").get_json()
    assert alice_rows["total"] == 2
    assert all(row["owner_username"] == "alice"
               for row in alice_rows["reimbursements"])
    alice_summary = client.get(
        f"/api/reimbursements/summary?user_id={alice['id']}").get_json()
    assert alice_summary["count"] == 2
    assert alice_summary["total"] == "123.65"
    assert client.get(
        f"/api/reimbursements?user_id={bob['id']}").get_json()["total"] == 0

    # Admin can read another owner's record but cannot edit/delete it.
    assert client.get(
        f"/api/reimbursements/{alice_record['id']}").status_code == 200
    assert client.put(
        f"/api/reimbursements/{alice_record['id']}",
        json={"title": "admin edit"}).status_code == 403
    assert client.delete(
        f"/api/reimbursements/{alice_record['id']}").status_code == 403

    # Ordinary users cannot widen scope through list/summary/CSV filters.
    _login(client, "alice")
    forced = client.get(
        f"/api/reimbursements?user_id={root['id']}").get_json()
    assert forced["total"] == 2
    assert all(row["owner_username"] == "alice"
               for row in forced["reimbursements"])
    forced_summary = client.get(
        f"/api/reimbursements/summary?user_id={root['id']}").get_json()
    assert forced_summary["count"] == 2
    export = client.get(
        f"/api/reimbursements/export.csv?user_id={root['id']}")
    body = export.data.decode("utf-8-sig")
    assert "Root record" not in body
    assert "Alice second" in body
    assert export.status_code == 200


def test_submitted_owner_can_edit_delete_and_attachment_cleanup(env):
    client, root = env["client"], env["root"]
    _login(client, "alice")
    record = _create(client, category="办公")
    record_id = record["id"]

    invoice = _upload(client, record_id, PNG, "发票.png", "invoice", "image/png")
    payment = _upload(client, record_id, PDF, "支付.pdf", "payment",
                      "application/pdf")
    assert invoice.status_code == 201, invoice.get_json()
    assert payment.status_code == 201, payment.get_json()
    invoice_data = invoice.get_json()["attachment"]
    payment_data = payment.get_json()["attachment"]
    assert client.put(f"/api/reimbursements/{record_id}", json={"status": "submitted"}).status_code == 200

    stored = _files(root)
    assert len(stored) == 2
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in stored)

    # Images preview inline, PDFs download, both only after ownership check.
    image_resp = client.get(invoice_data["file_url"])
    assert image_resp.status_code == 200
    assert image_resp.mimetype == "image/png"
    assert image_resp.headers["X-Content-Type-Options"] == "nosniff"
    assert "inline" in image_resp.headers["Content-Disposition"]
    pdf_resp = client.get(payment_data["file_url"])
    assert pdf_resp.status_code == 200
    assert pdf_resp.mimetype == "application/pdf"
    assert "attachment" in pdf_resp.headers["Content-Disposition"]

    _login(client, "bob")
    assert client.get(invoice_data["file_url"]).status_code == 404
    _login(client, "root")
    assert client.get(invoice_data["file_url"]).status_code == 200
    assert client.delete(f"/api/reimbursements/{record_id}").status_code == 403
    assert len(_files(root)) == 2

    # Owner can still edit and delete a submitted record.
    _login(client, "alice")
    updated = client.put(
        f"/api/reimbursements/{record_id}",
        json={"title": "已提交后修改", "status": "submitted"})
    assert updated.status_code == 200, updated.get_json()
    assert updated.get_json()["reimbursement"]["title"] == "已提交后修改"
    assert client.delete(f"/api/reimbursements/{record_id}").status_code == 200
    assert _files(root) == []
    assert client.get(f"/api/reimbursements/{record_id}").status_code == 404


def test_amount_precision_and_submit_validation(env):
    client, db = env["client"], env["db"]
    _login(client, "alice")

    draft = _create(client, status="draft", name="", title="",
                    amount="", expense_date="")
    assert draft["status"] == "draft"
    assert draft["amount"] == "0.00"

    submitted = _create(client, status="submitted", title="A", amount="0.10")
    _create(client, status="submitted", title="B", amount="0.20")
    assert submitted["amount_cents"] == 10
    summary = client.get("/api/reimbursements/summary").get_json()
    assert summary["total"] == "0.30"
    assert summary["submitted_total"] == "0.30"
    assert summary["draft_total"] == "0.00"

    exact = _create(client, status="draft", amount="123.45")
    assert exact["amount_cents"] == 12345
    assert exact["amount"] == "123.45"
    with db.connection() as conn:
        cents = conn.execute(
            "SELECT amount_cents FROM reimbursements WHERE id=?",
            (exact["id"],),
        ).fetchone()[0]
    assert cents == 12345

    for amount in ("1.234", "-1", "abc", "1e3"):
        response = client.post(
            "/api/reimbursements", json=_record(amount=amount))
        assert response.status_code == 400, amount
    for field in ("name", "student_id", "project_group", "title", "amount", "expense_date"):
        data = _record(status="submitted")
        data[field] = "" if field != "amount" else "0"
        assert client.post(
            "/api/reimbursements", json=data).status_code == 400, field
    for bad_date in ("2026-02-30", "2026/01/01", "20260101"):
        assert client.post(
            "/api/reimbursements",
            json=_record(expense_date=bad_date)).status_code == 400
    assert client.post(
        "/api/reimbursements",
        json=_record(expense_date=20260101)).status_code == 400
    assert client.post(
        "/api/reimbursements",
        json=_record(status=123)).status_code == 400


def test_attachment_validation_count_size_and_cleanup(env):
    client, app, root = env["client"], env["app"], env["root"]
    _login(client, "alice")
    record = _create(client)
    record_id = record["id"]

    # Extension/MIME are not trusted; HTML/SVG payloads are rejected.
    assert _upload(client, record_id, b"<html>bad</html>", "fake.png").status_code == 400
    assert _upload(
        client, record_id, b'<svg xmlns="http://www.w3.org/2000/svg"/>',
        "fake.png", "invoice", "image/png").status_code == 400
    assert _files(root) == []
    assert client.get(
        f"/api/reimbursements/{record_id}").get_json()[
            "reimbursement"]["attachment_count"] == 0

    # Traversal-looking original names are metadata only.
    traversal = _upload(
        client, record_id, PNG, "../../evil.png")
    assert traversal.status_code == 201
    assert traversal.get_json()["attachment"]["original_name"] == "evil.png"
    assert all(path.parent == root for path in _files(root))

    assert _upload(client, record_id, JPEG, "photo.jpg").status_code == 201
    assert _upload(client, record_id, WEBP, "photo.webp").status_code == 201
    before = _files(root)
    assert len(before) == 3
    # Per-record attachment count limit.
    assert _upload(client, record_id, PDF, "extra.pdf", "payment",
                   "application/pdf").status_code == 400
    assert _files(root) == before

    # Per-file size limit: no file is written when the limit is exceeded.
    record2 = _create(client, title="size check")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setenv("NEU_BOX_REIMBURSEMENT_MAX_FILE_BYTES", "16")
    try:
        assert _upload(client, record2["id"], PNG, "big.png").status_code == 413
        assert _files(root) == before
    finally:
        monkeypatch.undo()

    # Whole-request rejection happens before multipart parsing leaves files.
    app.config["MAX_CONTENT_LENGTH"] = 64
    oversize = client.post(
        f"/api/reimbursements/{record2['id']}/attachments",
        data=b"x" * 128,
        content_type="multipart/form-data; boundary=x",
    )
    assert oversize.status_code == 413
    assert oversize.is_json
    assert _files(root) == before
    app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024

    # Deleting a single attachment removes its file.
    attachment = traversal.get_json()["attachment"]
    assert client.delete(attachment["download_url"].split("?")[0]
                         .replace("/file", "")).status_code == 200
    assert len(_files(root)) == 2


def test_filters_summary_and_csv_injection(env):
    client, db = env["client"], env["db"]
    alice = db.get_user_by_username("alice")
    bob = db.get_user_by_username("bob")

    _login(client, "alice")
    _create(client, name="Alice", title="=SUM(A1:A2)", amount="100.10",
            expense_date="2026-01-05", category="差旅", status="submitted",
            note="+cmd|' /C calc'!A0")
    _create(client, name="Alice", title="Printer", amount="0.20",
            expense_date="2026-02-10", category="办公", status="draft")
    _login(client, "bob")
    _create(client, name="Bob", title="Train", amount="12.34",
            expense_date="2026-02-15", category="差旅", status="submitted")

    _login(client, "alice")
    assert client.get(
        "/api/reimbursements?q=Printer").get_json()["total"] == 1
    assert client.get(
        "/api/reimbursements?category=差旅").get_json()["total"] == 1
    assert client.get(
        "/api/reimbursements?status=submitted").get_json()["total"] == 1
    assert client.get(
        "/api/reimbursements?date_from=2026-01-01&date_to=2026-01-31"
    ).get_json()["total"] == 1
    assert client.get(
        "/api/reimbursements?date_from=2026-02-01&date_to=2026-01-01"
    ).status_code == 400
    assert client.get(
        "/api/reimbursements?status=approved").status_code == 400

    summary = client.get(
        "/api/reimbursements/summary?group_by=month").get_json()
    assert summary["total"] == "100.30"
    assert summary["draft_total"] == "0.20"
    assert summary["submitted_total"] == "100.10"
    assert {g["key"]: g["total"] for g in summary["groups"]} == {
        "2026-01": "100.10", "2026-02": "0.20"}
    by_category = client.get(
        "/api/reimbursements/summary?group_by=category").get_json()
    assert {g["key"]: g["total"] for g in by_category["groups"]} == {
        "差旅": "100.10", "办公": "0.20"}

    export = client.get("/api/reimbursements/export.csv")
    assert export.status_code == 200
    assert export.headers["Content-Type"].startswith("text/csv")
    assert export.data.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(export.data.decode("utf-8-sig"))))
    header = rows[0]
    assert header[0] == "ID"
    # Newest expense date first: Printer (Feb) before the injected title (Jan).
    printer, formula = rows[1], rows[2]
    assert printer[header.index("金额(CNY)")] == "0.20"
    assert formula[header.index("金额(CNY)")] == "100.10"
    assert formula[header.index("事项/标题")].startswith("'=SUM")
    assert formula[header.index("备注")].startswith("'+cmd")

    # Admin uses the same explicit all/users filter for list, summary, CSV.
    _login(client, "root")
    all_summary = client.get("/api/reimbursements/summary").get_json()
    assert all_summary["total"] == "112.64"
    alice_summary = client.get(
        f"/api/reimbursements/summary?user_id={alice['id']}").get_json()
    assert alice_summary["total"] == "100.30"
    bob_summary = client.get(
        f"/api/reimbursements/summary?user_id={bob['id']}").get_json()
    assert bob_summary["total"] == "12.34"
    alice_csv = client.get(
        f"/api/reimbursements/export.csv?user_id={alice['id']}"
    ).data.decode("utf-8-sig")
    assert "Train" not in alice_csv
    assert "'=SUM(A1:A2)" in alice_csv
    assert "Printer" in alice_csv


def test_limits_are_exposed_without_breaking_record_shape(env):
    client = env["client"]
    _login(client, "alice")
    record = _create(client)
    detail = client.get(f"/api/reimbursements/{record['id']}").get_json()
    assert detail["limits"] == {
        "max_file_bytes": 1048576,
        "max_attachments": 3,
    }
    assert detail["reimbursement"]["id"] == record["id"]
    listing = client.get("/api/reimbursements").get_json()
    assert listing["limits"] == detail["limits"]
    created = client.post("/api/reimbursements", json=_record()).get_json()
    assert created["limits"] == detail["limits"]


def _zip_members(payload: bytes) -> dict[str, bytes]:
    import zipfile
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert archive.testzip() is None
        return {
            info.filename: archive.read(info.filename)
            for info in archive.infolist()
        }


def test_zip_export_contains_manifest_and_all_attachments(env):
    client, db, root = env["client"], env["db"], env["root"]
    alice = db.get_user_by_username("alice")
    bob = db.get_user_by_username("bob")

    _login(client, "alice")
    alice_record = _create(client, title="Alice ZIP")
    same_name_a = _upload(
        client, alice_record["id"], PNG, "../../发票/同名.png",
        "invoice", "image/png").get_json()["attachment"]
    same_name_b = _upload(
        client, alice_record["id"], JPEG, "同名.png",
        "invoice", "image/jpeg").get_json()["attachment"]
    payment = _upload(
        client, alice_record["id"], PDF, "支付:凭证?.pdf",
        "payment", "application/pdf").get_json()["attachment"]

    _login(client, "bob")
    bob_record = _create(client, title="Bob ZIP")
    _upload(client, bob_record["id"], WEBP, "同名.png",
            "invoice", "image/webp")

    _login(client, "alice")
    response = client.get("/api/reimbursements/export.zip")
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "application/zip"
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "attachment" in response.headers["Content-Disposition"]
    assert response.headers["Content-Disposition"].endswith(".zip")

    members = _zip_members(response.data)
    assert "报账清单.csv" in members
    manifest = members["报账清单.csv"].decode("utf-8-sig")
    assert manifest.startswith("ID,姓名")
    assert "Alice ZIP" in manifest
    assert "Bob ZIP" not in manifest

    prefix = alice_record["id"]
    invoice_names = [
        name for name in members
        if name.startswith(f"{prefix}/发票/")
    ]
    payment_names = [
        name for name in members
        if name.startswith(f"{prefix}/支付凭证/")
    ]
    assert len(invoice_names) == 2
    assert len(payment_names) == 1
    # Same original name must not overwrite; attachment ids suffix each file.
    assert len(set(invoice_names)) == 2
    assert all("同名" in name for name in invoice_names)
    assert same_name_a["id"] in " ".join(invoice_names)
    assert same_name_b["id"] in " ".join(invoice_names)
    assert "支付_凭证_" in payment_names[0]
    assert payment["id"] in payment_names[0]
    assert members[invoice_names[0]] == PNG
    assert members[invoice_names[1]] == JPEG
    assert members[payment_names[0]] == PDF
    name_a = next(name for name in invoice_names if same_name_a["id"] in name)
    name_b = next(name for name in invoice_names if same_name_b["id"] in name)
    assert members[name_a] == PNG
    assert members[name_b] == JPEG

    # Archive names are relative, path-free and never expose storage names.
    for name in members:
        assert not name.startswith("/")
        assert ".." not in name.split("/")
        assert "\\" not in name
        assert str(root) not in name
        assert not any(ch in name for ch in '<>:"|?*')
        assert all(part != "" for part in name.split("/"))

    # Filters use exactly the list semantics; admin can narrow by owner.
    _login(client, "root")
    all_members = _zip_members(
        client.get("/api/reimbursements/export.zip").data)
    all_names = "\n".join(all_members)
    assert alice_record["id"] in all_names
    assert bob_record["id"] in all_names
    alice_only = _zip_members(
        client.get(
            f"/api/reimbursements/export.zip?user_id={alice['id']}").data)
    assert alice_record["id"] in "\n".join(alice_only)
    assert bob_record["id"] not in "\n".join(alice_only)
    bob_only = _zip_members(
        client.get(
            f"/api/reimbursements/export.zip?user_id={bob['id']}").data)
    assert bob_record["id"] in "\n".join(bob_only)
    assert alice_record["id"] not in "\n".join(bob_only)

    # A status/keyword filter applies to both the manifest and attachments.
    submitted = _zip_members(
        client.get(
            "/api/reimbursements/export.zip?q=Alice").data)
    assert alice_record["id"] in "\n".join(submitted)
    assert bob_record["id"] not in "\n".join(submitted)
    assert "Alice ZIP" in submitted["报账清单.csv"].decode("utf-8-sig")

    _login(client, "alice")
    assert client.get(
        f"/api/reimbursements/export.zip?user_id={bob['id']}").status_code == 200
    forced = _zip_members(client.get(
        f"/api/reimbursements/export.zip?user_id={bob['id']}").data)
    assert bob_record["id"] not in "\n".join(forced)


def test_zip_export_rejects_missing_attachment_instead_of_silently_skipping(env):
    client, root = env["client"], env["root"]
    _login(client, "alice")
    record = _create(client)
    _upload(client, record["id"], PNG, "missing.png")
    stored = _files(root)
    assert len(stored) == 1
    stored[0].unlink()

    response = client.get("/api/reimbursements/export.zip")
    assert response.status_code == 409
    payload = response.get_json()
    assert payload and "缺失" in payload["error"]
    assert "missing.png" in payload["error"]
    assert str(root) not in payload["error"]
    # The failure is JSON, never a partial ZIP that silently omits the file.
    assert response.mimetype == "application/json"


def test_zip_export_requires_login(env):
    assert env["client"].get("/api/reimbursements/export.zip").status_code == 401


def test_zip_export_closes_temporary_spool_when_response_is_closed_unread(
        env, monkeypatch):
    client = env["client"]
    _login(client, "alice")
    _create(client)

    import neuops.features.reimbursements.export as export_module

    real_spool = export_module.tempfile.SpooledTemporaryFile
    created = {}

    class TrackingSpool:
        def __init__(self, *args, **kwargs):
            self.inner = real_spool(*args, **kwargs)
            self.cleaned_up = False
            created["spool"] = self

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def close(self):
            self.cleaned_up = True
            self.inner.close()

    monkeypatch.setattr(
        export_module.tempfile, "SpooledTemporaryFile", TrackingSpool)
    response = client.get("/api/reimbursements/export.zip")
    assert response.status_code == 200
    assert created["spool"].cleaned_up is False
    # Simulate a HEAD/aborted client: the streaming iterator is never consumed.
    response.close()
    assert created["spool"].cleaned_up is True


@pytest.mark.parametrize(('category', 'extra'), [('办公', None), ('差旅', 'travel_approval'), ('交通', 'itinerary')])
def test_required_student_id_and_attachments_on_submit(env, category, extra):
    client = env['client']
    _login(client, 'alice')
    # Even a forged JSON attachments list cannot bypass stored-file validation.
    response = client.post('/api/reimbursements', json=_record(
        status='submitted', category=category, attachments=[{'kind': 'invoice'}, {'kind': 'payment'}]))
    assert response.status_code == 400
    record = _create(client, category=category, student_id='')
    url = f"/api/reimbursements/{record['id']}"
    assert '学号' in client.put(url, json={'status': 'submitted'}).get_json()['error']
    assert client.put(url, json={'student_id': 123}).status_code == 400
    assert client.put(url, json={'student_id': '001234567'}).status_code == 200
    response = client.put(url, json={'status': 'submitted'})
    assert response.status_code == 400 and '发票' in response.get_json()['error']
    invoice = _upload(client, record['id']).get_json()['attachment']
    response = client.put(url, json={'status': 'submitted'})
    assert response.status_code == 400 and '支付凭证' in response.get_json()['error']
    _upload(client, record['id'], kind='payment')
    if extra:
        assert client.put(url, json={'status': 'submitted'}).status_code == 400
        _upload(client, record['id'], kind=extra)
    submitted = client.put(url, json={'status': 'submitted'})
    assert submitted.status_code == 200, submitted.get_json()
    assert submitted.get_json()['reimbursement']['student_id'] == '001234567'
    assert client.get('/api/reimbursements?q=001234567').get_json()['total'] == 1
    manifest = client.get('/api/reimbursements/export.csv').data.decode('utf-8-sig')
    assert '学号' in manifest and '001234567' in manifest
    # All required categories are protected, including category-specific ones.
    for attachment in submitted.get_json()['reimbursement']['attachments']:
        assert client.delete(url + '/attachments/' + attachment['id']).status_code == 400
    assert client.put(url, json={'student_id': ''}).status_code == 400
    assert client.put(url, json={'category': '交通' if category != '交通' else '差旅'}).status_code == 400
    assert client.delete(url).status_code == 200  # Whole-record deletion remains allowed.
    assert _files(env['root']) == []


def test_submitted_required_attachment_can_be_replaced(env):
    client = env['client']
    _login(client, 'alice')
    record = _create(client, category='办公', status='submitted')
    old = next(a for a in record['attachments'] if a['kind'] == 'invoice')
    replacement = _upload(client, record['id']).get_json()['attachment']
    url = f"/api/reimbursements/{record['id']}/attachments/"
    assert client.delete(url + old['id']).status_code == 200
    assert client.delete(url + replacement['id']).status_code == 400


def test_travel_approval_word_and_examples(env, tmp_path, monkeypatch):
    client = env['client']
    sample = Path(__file__).resolve().parents[3] / 'content' / '因公出差审批表_示例.doc'
    content = tmp_path / 'content'
    content.mkdir()
    word = sample.read_bytes()
    (content / sample.name).write_bytes(word)
    (content / '因公初查审批表_示例2.png').write_bytes(PNG)
    monkeypatch.setenv('NEUOPS_CONTENT_DIR', str(content))
    assert client.get('/api/reimbursements/examples/travel-approval.doc').status_code == 401
    _login(client, 'alice')
    for name in ('travel-approval.doc', 'travel-approval.png'):
        response = client.get('/api/reimbursements/examples/' + name)
        assert response.status_code == 200
        assert response.headers['X-Content-Type-Options'] == 'nosniff'
    assert client.get('/api/reimbursements/examples/overview.md').status_code == 404
    record = _create(client)
    assert _upload(client, record['id'], word, '审批表.doc', kind='invoice').status_code == 400
    response = _upload(client, record['id'], word, '审批表.doc', kind='travel_approval')
    assert response.status_code == 201
    attachment = response.get_json()['attachment']
    assert attachment['previewable'] is False
    assert 'attachment' in client.get(attachment['file_url'] + '?inline=1').headers['Content-Disposition']
    assert _upload(client, record['id'], b'<html>bad</html>', 'fake.doc', kind='travel_approval').status_code == 400
    import zipfile
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('[Content_Types].xml', '<Types/>')
        archive.writestr('word/document.xml', '<document/>')
    assert _upload(client, record['id'], buffer.getvalue(), '审批表.docx', kind='travel_approval').status_code == 201
    members = _zip_members(client.get('/api/reimbursements/export.zip').data)
    assert any('/因公出差审批表/' in name for name in members)


def test_project_group_required_persisted_searchable_and_exported(env):
    client = env['client']
    _login(client, 'alice')
    record = _create(client, category='办公', project_group='')
    url = f"/api/reimbursements/{record['id']}"
    assert record['project_group'] == ''  # Drafts may be incomplete.
    _upload(client, record['id'])
    _upload(client, record['id'], kind='payment')
    response = client.put(url, json={'status': 'submitted'})
    assert response.status_code == 400 and '项目组' in response.get_json()['error']
    for invalid in (123, 'x' * 65):
        assert client.put(url, json={'project_group': invalid}).status_code == 400
    response = client.put(url, json={'project_group': '  infra组  ', 'status': 'submitted'})
    assert response.status_code == 200, response.get_json()
    assert response.get_json()['reimbursement']['project_group'] == 'infra组'
    assert client.get(url).get_json()['reimbursement']['project_group'] == 'infra组'
    assert client.get('/api/reimbursements?q=infra组').get_json()['total'] == 1
    assert client.get('/api/reimbursements?q=db组').get_json()['total'] == 0
    assert client.put(url, json={'project_group': '  '}).status_code == 400
    response = client.put(url, json={'project_group': 'db组'})
    assert response.status_code == 200
    assert response.get_json()['reimbursement']['project_group'] == 'db组'
    listing = client.get('/api/reimbursements?q=db组').get_json()
    assert listing['reimbursements'][0]['project_group'] == 'db组'
    exported = client.get('/api/reimbursements/export.csv').data.decode('utf-8-sig')
    assert list(csv.DictReader(io.StringIO(exported)))[0]['项目组'] == 'db组'
    zipped = _zip_members(client.get('/api/reimbursements/export.zip').data)
    manifest = zipped['报账清单.csv'].decode('utf-8-sig')
    assert list(csv.DictReader(io.StringIO(manifest)))[0]['项目组'] == 'db组'
