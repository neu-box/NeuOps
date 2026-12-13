"""Exercise discussion permissions, voting, deadlines and moderation via Flask."""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from neuops.app import create_app
from neuops.features.discussions import repository
from neuops.infra.database import Database, MIGRATIONS_PACKAGE, REQUIRED_COLUMNS, REQUIRED_INDEXES
from neuops.infra.migrations import migrate_database

BASE = "/api/discussions"


@pytest.fixture
def clients(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    nodes = tmp_path / "nodes.json"
    nodes.write_text('{"nodes_pool": []}')
    monkeypatch.setenv("NEU_BOX_NODES_CONFIG", str(nodes))
    monkeypatch.setenv("NEU_BOX_DB_PATH", str(path))
    migrate_database(path, MIGRATIONS_PACKAGE, REQUIRED_COLUMNS, REQUIRED_INDEXES)
    database = Database(str(path))
    monkeypatch.setattr(Database, "_instance", database)
    app = create_app()
    app.testing = True
    result = {"guest": app.test_client()}
    with database.connection() as db, db:
        for name in ("alice", "bob", "other", "admin", "disabled"):
            db.execute(
                "INSERT INTO users(id, username, password_hash, role, is_active) VALUES(?,?,?,?,?)",
                (name, name, "unused", "admin" if name == "admin" else "user", name != "disabled"))
    for name in ("alice", "bob", "other", "admin", "disabled", "bob2"):
        client = result[name] = app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = "bob" if name == "bob2" else name
    return result


def create(client, **fields):
    response = client.post(BASE, json={"title": "论文协作", **fields})
    assert response.status_code == 201, response.json
    return BASE + "/" + response.json["id"]


def test_comments_plain_discussion_and_moderation(clients):
    alice, bob, admin = (clients[k] for k in ("alice", "bob", "admin"))
    for key in ("guest", "disabled"):
        assert clients[key].get(BASE).status_code == 401
        assert clients[key].post(BASE, json={"title": "unauthorized"}).status_code == 401
    first = create(alice, body="是否需要 Overleaf？", pinned=True)
    second = create(bob, title="另一个话题")
    assert bob.get(first).json["pinned"] is False
    assert bob.put(first + "/vote", json={"option_ids": [1]}).status_code == 400
    assert bob.post(first + "/comments", json={"body": "  "}).status_code == 400
    assert bob.post(first + "/comments", json={"body": " 支持 ", "user_id": "alice"}).status_code == 201
    comment = alice.get(first).json["comments"][0]
    assert comment["author"] == "bob" and not comment["mine"]
    assert comment["body"] == "支持"
    suffix = "/comments/" + comment["id"]
    assert alice.delete(first + suffix).status_code == 403
    assert admin.delete(second + suffix).status_code == 404
    assert alice.put(first + "/pin", json={"pinned": True}).status_code == 403
    assert admin.put(first + "/pin", json={"pinned": True}).status_code == 200
    assert bob.get(BASE).json["items"][0]["pinned"]
    assert bob.get(BASE + "?status=mine").json["total"] == 1
    assert bob.get(BASE + "?q=overleaf").json["items"][0]["comment_count"] == 1
    assert bob.delete(first + suffix).status_code == 200
    alice.post(first + "/comments", json={"body": "测试"})
    cid = admin.get(first).json["comments"][0]["id"]
    assert admin.delete(first + "/comments/" + cid).status_code == 200
    assert alice.get(first).json["comment_count"] == 0
    assert bob.put(first + "/close", json={}).status_code == 403
    assert admin.put(first + "/close", json={"conclusion": "暂缓"}).status_code == 200
    assert bob.post(first + "/comments", json={"body": "late"}).status_code == 409
    assert alice.put(first + "/close", json={"conclusion": "改写"}).status_code == 409
    assert bob.get(first).json["conclusion"] == "暂缓"


def test_replace_vote_totals_private_answers_and_delete(clients):
    alice, bob, other, admin = (clients[k] for k in ("alice", "bob", "other", "admin"))
    url = create(alice, poll_type="multiple", options=["写作", "评审", "模板"],
                 prompt="具体建议", answer_required=True)
    def submit(client, choices, answer):
        return client.put(url + "/vote", json={"option_ids": choices, "answer": answer})
    assert submit(bob, [1], "").status_code == 400
    assert submit(bob, [1, 3], "旧选择").status_code == 200
    assert submit(bob, [2, 3], "私密回答").status_code == 200
    assert submit(other, [2], "别的意见").status_code == 200
    for ids in ([], [True], ["3"], [1, 1], [12], None):
        assert submit(bob, ids, "无效").status_code == 400
    topic = bob.get(url).json
    assert topic["participant_count"] == 2
    assert [opt["count"] for opt in topic["options"]] == [0, 2, 1]
    assert topic["my_vote"] == {"option_ids": [2, 3], "answer": "私密回答"}
    assert other.get(url + "/answers").status_code == 403
    assert other.get(url).json["my_vote"]["answer"] == "别的意见"
    assert "私密回答" not in str(other.get(url).json)
    assert "私密回答" not in str(other.get(BASE).json)
    for viewer in (alice, admin):
        answers = viewer.get(url + "/answers")
        assert "no-store" in answers.headers["Cache-Control"]
        assert {r["author"]: r["answer"] for r in answers.json["items"]} == {
            "bob": "私密回答", "other": "别的意见"}
    assert alice.put(url + "/close", json={}).status_code == 200
    assert submit(bob, [1], "too late").status_code == 409
    assert alice.delete(url).status_code == 403
    assert admin.delete(url).status_code == 200
    assert bob.get(url).status_code == 404
    with Database.get_instance().connection() as db:
        for table in ("discussion_options", "discussion_votes", "discussion_choices"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_deadline_inclusive_and_conclusion_after_expiry(clients, monkeypatch):
    clock = SimpleNamespace(time=lambda: 1000)
    monkeypatch.setattr(repository, "time", clock)
    alice, bob = clients["alice"], clients["bob"]
    url = create(alice, poll_type="text", deadline=1010)
    assert bob.put(url + "/vote", json={"answer": "  "}).status_code == 400
    assert bob.put(url + "/vote", json={"answer": "窗口期"}).status_code == 200
    assert bob.get(BASE + "?status=open").json["total"] == 1
    clock.time = lambda: 1010
    assert bob.get(BASE + "?status=open").json["total"] == 0
    assert bob.get(BASE + "?status=closed").json["total"] == 1
    assert bob.put(url + "/vote", json={"answer": "过期"}).status_code == 409
    assert bob.post(url + "/comments", json={"body": "过期"}).status_code == 409
    clock.time = lambda: 1200
    assert alice.put(url + "/close", json={"conclusion": "决定试用"}).status_code == 200
    topic = bob.get(url).json
    assert topic["closed_at"] == 1010 and topic["conclusion"] == "决定试用"
    assert topic["my_vote"]["answer"] == "窗口期"


def test_simultaneous_single_choice_updates(clients):
    url = create(clients["alice"], poll_type="single", options=["同意", "反对"])
    vote = url + "/vote"
    assert clients["bob"].put(vote, json={"option_ids": [1, 2]}).status_code == 400
    assert clients["bob"].put(vote, json={"option_ids": [1], "answer": "无填空"}).status_code == 400
    with ThreadPoolExecutor(2) as pool:
        responses = [pool.submit(clients[name].put, vote, json={"option_ids": [i]})
                     for i, name in enumerate(("bob", "bob2"), 1)]
        assert all(f.result().status_code == 200 for f in responses)
    topic = clients["bob"].get(url).json
    assert topic["participant_count"] == 1
    assert sum(o["count"] for o in topic["options"]) == 1
    assert [o["id"] for o in topic["options"] if o["count"]] == topic["my_vote"]["option_ids"]


def test_invalid_topics_and_pagination(clients):
    alice = clients["alice"]
    for bad in ([], {"title": " "}, {"deadline": -1}, {"deadline": "tomorrow"},
                {"poll_type": "single", "options": ["a", " A "]},
                {"poll_type": "multiple", "options": ["a"]},
                {"poll_type": "none", "prompt": "秘密"},
                {"poll_type": "text", "options": ["a", "b"]}):
        payload = {"title": "标题", **bad} if isinstance(bad, dict) else bad
        assert alice.post(BASE, json=payload).status_code == 400
    url = create(alice)
    for i in range(21):
        assert alice.post(url + "/comments", json={"body": str(i)}).status_code == 201
    assert len(alice.get(url).json["comments"]) == 20
    assert alice.get(url + "?page=2").json["comments"][0]["body"] == "0"
    assert alice.get(url + "?page=0").status_code == 400
