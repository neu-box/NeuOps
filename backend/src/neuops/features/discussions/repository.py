"""Discussion reads and atomic updates, including the deadline check."""

from __future__ import annotations

import time
import uuid
from contextlib import contextmanager

from neuops.features.discussions.models import (
    DiscussionError, ballot_fields, discussion_fields, text,
)
from neuops.infra.database import Database

PAGE_SIZE = 20

_SUMMARY = """
    SELECT d.id, d.title, d.poll_type, d.pinned, d.created_at, d.deadline,
           d.closed_at, u.username AS author, d.author_id = :viewer AS mine,
           (SELECT count(*) FROM discussion_comments WHERE discussion_id=d.id)
               AS comment_count,
           (SELECT count(*) FROM discussion_votes WHERE discussion_id=d.id)
               AS participant_count,
           EXISTS(SELECT 1 FROM discussion_votes
                  WHERE discussion_id=d.id AND user_id=:viewer) AS voted
"""
_FROM = " FROM discussions d JOIN users u ON u.id=d.author_id "
_IS_OPEN = "d.closed_at IS NULL AND (d.deadline IS NULL OR d.deadline > :now)"


def _summary(row, now):
    item = dict(row)
    for flag in ("mine", "voted", "pinned"):
        item[flag] = bool(item[flag])
    if item["closed_at"] is None and item["deadline"] is not None and item["deadline"] <= now:
        item["closed_at"] = item["deadline"]
    return item


def list_discussions(user, status, query, page):
    now = time.time()
    filters = []
    if status == "open":
        filters.append(_IS_OPEN)
    elif status == "closed":
        filters.append(f"NOT ({_IS_OPEN})")
    elif status == "mine":
        filters.append("d.author_id=:viewer")
    elif status != "all":
        raise DiscussionError("筛选条件不正确")
    if query:
        filters.append("(instr(lower(d.title), lower(:q)) OR instr(lower(d.body), lower(:q)))")
    where = " WHERE " + " AND ".join(filters) if filters else ""
    args = dict(viewer=user["id"], now=now, q=query, limit=PAGE_SIZE,
                offset=(page - 1) * PAGE_SIZE)
    with Database.get_instance().connection() as db:
        db.execute("BEGIN")
        total = db.execute("SELECT count(*) FROM discussions d" + where, args).fetchone()[0]
        rows = db.execute(
            _SUMMARY + ", substr(d.body, 1, 160) AS excerpt " + _FROM + where +
            " ORDER BY d.pinned DESC, d.created_at DESC, d.id LIMIT :limit OFFSET :offset",
            args,
        )
        return dict(items=[_summary(row, now) for row in rows], total=total,
                    page_size=PAGE_SIZE, page=page)


def get_discussion(did, user, page):
    uid = user["id"]
    with Database.get_instance().connection() as db:
        # Keep totals, option counts and my ballot on the same snapshot.
        db.execute("BEGIN")
        row = db.execute(
            _SUMMARY + ", d.body, d.prompt, d.answer_required, d.conclusion " +
            _FROM + " WHERE d.id=:did", dict(viewer=uid, did=did),
        ).fetchone()
        if not row:
            raise DiscussionError("讨论不存在或已删除", 404)
        item = _summary(row, time.time())
        item["answer_required"] = bool(item["answer_required"])
        item["options"] = [dict(opt) for opt in db.execute(
            """SELECT o.id, o.label, count(c.user_id) AS count
               FROM discussion_options o LEFT JOIN discussion_choices c
                 ON c.discussion_id=o.discussion_id AND c.option_id=o.id
               WHERE o.discussion_id=? GROUP BY o.id ORDER BY o.id""", (did,))]
        item["my_vote"] = None
        if item["voted"]:
            ids = [r[0] for r in db.execute(
                "SELECT option_id FROM discussion_choices "
                "WHERE discussion_id=? AND user_id=? ORDER BY option_id", (did, uid))]
            answer = db.execute(
                "SELECT answer FROM discussion_votes WHERE discussion_id=? AND user_id=?",
                (did, uid),
            ).fetchone()[0]
            item["my_vote"] = dict(option_ids=ids, answer=answer)
        item["comments"] = [dict(r, mine=bool(r["mine"])) for r in db.execute(
            """SELECT c.id, c.body, c.created_at, u.username AS author, c.user_id=? AS mine
               FROM discussion_comments c JOIN users u ON u.id=c.user_id
               WHERE c.discussion_id=? ORDER BY c.created_at DESC, c.id LIMIT ? OFFSET ?""",
            (uid, did, PAGE_SIZE, (page - 1) * PAGE_SIZE))]
        item["page_size"] = PAGE_SIZE
        return item


def _require_manager(row, user):
    if user["role"] != "admin" and row["author_id"] != user["id"]:
        raise DiscussionError("仅发起人或管理员可以执行此操作", 403)


def _find(db, did):
    row = db.execute("SELECT * FROM discussions WHERE id=?", (did,)).fetchone()
    if not row:
        raise DiscussionError("讨论不存在或已删除", 404)
    return row


def list_answers(did, user, page):
    with Database.get_instance().connection() as db:
        db.execute("BEGIN")
        _require_manager(_find(db, did), user)
        rows = db.execute(
            """SELECT u.username AS author, v.answer, v.updated_at
               FROM discussion_votes v JOIN users u ON u.id=v.user_id
               WHERE v.discussion_id=? AND v.answer<>''
               ORDER BY v.updated_at DESC, v.user_id LIMIT ? OFFSET ?""",
            (did, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE),
        ).fetchall()
        return dict(items=[dict(r) for r in rows[:PAGE_SIZE]], more=len(rows) > PAGE_SIZE)


def create_discussion(data, user):
    fields = discussion_fields(data)
    did = uuid.uuid4().hex
    with Database.get_instance().connection() as db, db:
        db.execute("BEGIN IMMEDIATE")
        now = time.time()
        if fields["deadline"] is not None and fields["deadline"] <= now:
            raise DiscussionError("截止时间必须晚于当前时间")
        db.execute(
            """INSERT INTO discussions
               (id,author_id,title,body,poll_type,prompt,answer_required,created_at,deadline)
               VALUES (:id,:uid,:title,:body,:poll_type,:prompt,:answer_required,:now,:deadline)""",
            dict(fields, id=did, uid=user["id"], now=now))
        db.executemany(
            "INSERT INTO discussion_options(discussion_id,id,label) VALUES (?,?,?)",
            [(did, i, label) for i, label in enumerate(fields["options"], 1)])
    return did


@contextmanager
def _write(did, *, require_open=False):
    with Database.get_instance().connection() as db, db:
        # Serialize closing and voting; a queued writer must check the time
        # after acquiring the lock, not when the HTTP request arrived.
        db.execute("BEGIN IMMEDIATE")
        row = _find(db, did)
        now = time.time()
        if require_open and (row["closed_at"] is not None or
                             (row["deadline"] is not None and row["deadline"] <= now)):
            raise DiscussionError("讨论已关闭", 409)
        yield db, row, now


def save_vote(did, user, data):
    uid = user["id"]
    with _write(did, require_open=True) as (db, row, now):
        valid_ids = {r[0] for r in db.execute(
            "SELECT id FROM discussion_options WHERE discussion_id=?", (did,))}
        ids, answer = ballot_fields(data, row, valid_ids)
        db.execute(
            """INSERT INTO discussion_votes(discussion_id,user_id,answer,updated_at)
               VALUES (?,?,?,?) ON CONFLICT(discussion_id,user_id) DO UPDATE
               SET answer=excluded.answer, updated_at=excluded.updated_at""",
            (did, uid, answer, now))
        db.execute("DELETE FROM discussion_choices WHERE discussion_id=? AND user_id=?",
                   (did, uid))
        db.executemany(
            "INSERT INTO discussion_choices(discussion_id,user_id,option_id) VALUES (?,?,?)",
            [(did, uid, i) for i in ids])


def add_comment(did, user, data):
    body = text(data.get("body", ""), "评论", 2000, required=True)
    with _write(did, require_open=True) as (db, _, now):
        db.execute(
            "INSERT INTO discussion_comments(id,discussion_id,user_id,body,created_at) "
            "VALUES (?,?,?,?,?)", (uuid.uuid4().hex, did, user["id"], body, now))


def delete_comment(did, cid, user):
    with _write(did) as (db, _, _):
        comment = db.execute(
            "SELECT user_id FROM discussion_comments WHERE discussion_id=? AND id=?",
            (did, cid)).fetchone()
        if not comment:
            raise DiscussionError("评论不存在或已删除", 404)
        if user["role"] != "admin" and comment["user_id"] != user["id"]:
            raise DiscussionError("只能删除自己的评论", 403)
        db.execute("DELETE FROM discussion_comments WHERE id=?", (cid,))


def close_discussion(did, user, data):
    conclusion = text(data.get("conclusion", ""), "结论", 3000)
    with _write(did) as (db, row, now):
        _require_manager(row, user)
        if row["closed_at"] is not None and row["conclusion"]:
            raise DiscussionError("讨论已有结论", 409)
        closed_at = row["closed_at"] or min(now, row["deadline"] or now)
        db.execute("UPDATE discussions SET closed_at=?, conclusion=? WHERE id=?",
                   (closed_at, conclusion, did))


def pin_discussion(did, pinned):
    if not isinstance(pinned, bool):
        raise DiscussionError("置顶参数不正确")
    with _write(did) as (db, _, _):
        db.execute("UPDATE discussions SET pinned=? WHERE id=?", (pinned, did))


def delete_discussion(did):
    with _write(did) as (db, _, _):
        db.execute("DELETE FROM discussions WHERE id=?", (did,))
