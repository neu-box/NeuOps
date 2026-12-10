"""权限装饰器 — login_required 见 auth.py，admin_required 在此。"""

from __future__ import annotations

import functools

from flask import session

from neuops.master.services.db import Database


def require_admin(f):
    """装饰器：要求已登录、账号启用且 role == admin，否则 401/403。"""
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        uid = session.get('user_id')
        if not uid:
            return {'error': '请先登录'}, 401
        user = Database.get_instance().get_user(uid)
        if not user or not user.get('is_active', 1):
            session.pop('user_id', None)
            return {'error': '请先登录（账号可能已被禁用）'}, 401
        if user.get('role') != 'admin':
            return {'error': '需要管理员权限'}, 403
        return f(*args, **kwargs)
    return wrapper


def require_sub2api_access(f):
    """要求已登录、账号启用且管理员已授予 sub2api 准入。

    该检查必须在每个个人模型服务请求（含懒开通）前执行；撤销准入后立即
    403，不创建/读取上游用户，但本地映射数据保留。
    """
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        uid = session.get('user_id')
        if not uid:
            return {'error': '请先登录'}, 401
        user = Database.get_instance().get_user(uid)
        if not user or not user.get('is_active', 1):
            session.pop('user_id', None)
            return {'error': '请先登录（账号可能已被禁用）'}, 401
        if not user.get('sub2api_enabled', 0):
            return {'error': '该账号尚未获得模型服务准入'}, 403
        return f(*args, **kwargs)
    return wrapper
