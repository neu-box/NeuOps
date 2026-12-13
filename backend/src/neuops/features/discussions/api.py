"""Authenticated discussion and poll endpoints."""

from flask import Blueprint, request

from neuops.features.auth.api import get_current_user, login_required
from neuops.features.auth.permissions import require_admin
from neuops.features.discussions import repository as repo
from neuops.features.discussions.models import DiscussionError, text

discussions_bp = Blueprint("discussions", __name__)


@discussions_bp.errorhandler(DiscussionError)
def _error(exc):
    return {"error": str(exc)}, exc.status


@discussions_bp.after_request
def _private(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _data():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise DiscussionError("请求内容必须是 JSON 对象")
    return data


def _page():
    page = request.args.get("page", 1, type=int)
    if not 1 <= page <= 1_000_000:
        raise DiscussionError("页码不正确")
    return page


@discussions_bp.get("")
@login_required
def index():
    return repo.list_discussions(
        get_current_user(), request.args.get("status", "all"),
        text(request.args.get("q", ""), "关键词", 120), _page())


@discussions_bp.post("")
@login_required
def create():
    return {"id": repo.create_discussion(_data(), get_current_user())}, 201


@discussions_bp.get("/<did>")
@login_required
def detail(did):
    return repo.get_discussion(did, get_current_user(), _page())


@discussions_bp.put("/<did>/vote")
@login_required
def vote(did):
    repo.save_vote(did, get_current_user(), _data())
    return {"ok": True}


@discussions_bp.get("/<did>/answers")
@login_required
def answers(did):
    return repo.list_answers(did, get_current_user(), _page())


@discussions_bp.post("/<did>/comments")
@login_required
def comment(did):
    repo.add_comment(did, get_current_user(), _data())
    return {"ok": True}, 201


@discussions_bp.delete("/<did>/comments/<cid>")
@login_required
def remove_comment(did, cid):
    repo.delete_comment(did, cid, get_current_user())
    return {"ok": True}


@discussions_bp.put("/<did>/close")
@login_required
def close(did):
    repo.close_discussion(did, get_current_user(), _data())
    return {"ok": True}


@discussions_bp.put("/<did>/pin")
@require_admin
def pin(did):
    repo.pin_discussion(did, _data().get("pinned"))
    return {"ok": True}


@discussions_bp.delete("/<did>")
@require_admin
def remove(did):
    repo.delete_discussion(did)
    return {"ok": True}
