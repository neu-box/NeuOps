"""Validate discussion and ballot input before it reaches SQLite."""

from __future__ import annotations


class DiscussionError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def text(value, label: str, limit: int, *, required: bool = False) -> str:
    if not isinstance(value, str) or "\x00" in value:
        raise DiscussionError(f"{label}格式不正确")
    value = value.strip()
    if required and not value:
        raise DiscussionError(f"请填写{label}")
    if len(value) > limit:
        raise DiscussionError(f"{label}不能超过 {limit} 字")
    return value


def discussion_fields(data: dict) -> dict:
    title = text(data.get("title", ""), "标题", 120, required=True)
    body = text(data.get("body", ""), "正文", 10000)
    kind = data.get("poll_type", "none")
    if kind not in ("none", "single", "multiple", "text"):
        raise DiscussionError("投票类型不正确")
    options = data.get("options", [])
    if not isinstance(options, list):
        raise DiscussionError("投票选项格式不正确")
    if kind in ("single", "multiple"):
        if not 2 <= len(options) <= 20:
            raise DiscussionError("请设置 2 到 20 个选项")
        options = [text(v, "选项", 160, required=True) for v in options]
        if len({v.casefold() for v in options}) != len(options):
            raise DiscussionError("投票选项不能重复")
    elif options:
        raise DiscussionError("当前类型不能设置选项")

    prompt = text(data.get("prompt", ""), "填空问题", 160)
    required = data.get("answer_required", False)
    if not isinstance(required, bool) or (required and not prompt):
        raise DiscussionError("必填项需要设置填空问题")
    if kind == "none" and prompt:
        raise DiscussionError("纯讨论不能设置填空问题")
    if kind == "text" and not prompt:
        prompt = title
    deadline = data.get("deadline")
    if deadline is not None and (
        type(deadline) not in (int, float) or not 0 < deadline < 253402300800
    ):
        raise DiscussionError("截止时间不正确")
    return dict(title=title, body=body, poll_type=kind, options=options,
                prompt=prompt, answer_required=required or kind == "text",
                deadline=deadline)


def ballot_fields(data: dict, discussion, valid_ids: set[int]) -> tuple[list[int], str]:
    kind = discussion["poll_type"]
    if kind == "none":
        raise DiscussionError("该讨论没有投票")
    ids = data.get("option_ids", [])
    if (not isinstance(ids, list) or len(ids) > len(valid_ids)
            or any(type(i) is not int or i not in valid_ids for i in ids)
            or len(set(ids)) != len(ids)):
        raise DiscussionError("选项无效或重复")
    if kind == "single" and len(ids) != 1:
        raise DiscussionError("请选择一个选项")
    if kind == "multiple" and not ids:
        raise DiscussionError("请至少选择一个选项")
    answer = text(data.get("answer", ""), "填空回答", 2000,
                  required=discussion["answer_required"])
    if answer and not discussion["prompt"]:
        raise DiscussionError("此投票没有填空问题")
    return ids, answer
