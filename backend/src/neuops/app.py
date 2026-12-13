"""Flask application factory.

Backend and frontend are separate build/deploy units:

* Backend: ``backend/src/neuops`` (this package), Flask JSON API under ``/api``.
* Frontend: ``frontend/`` (Vue SPA), Vite build output in ``frontend/dist``.
  ``NEUOPS_WEB_DIST`` can point at a separately deployed static directory.

HTTP routes never try to guess "page vs API" from the Accept header.  API
routes are explicit under ``/api``; every other GET is an SPA fallback.
"""

from __future__ import annotations

import logging
import secrets
from datetime import timedelta
from pathlib import Path

import flask

from neuops import API_VERSION, __version__
from neuops.config import ConfigError, env_text
from neuops.infra.migrations import schema_status
from neuops.infra.paths import (
    llm_usage_content_path,
    nodes_config_path,
    overview_content_path,
    web_dist_dir,
)
from neuops.infra.database import (
    MIGRATIONS_PACKAGE,
    Database,
    database_path,
)
from neuops.features.reimbursements.files import max_file_bytes

logger = logging.getLogger("master")

API_PREFIX = "/api"


def _dist_file(relative_path: str) -> Path | None:
    root = web_dist_dir()
    candidate = (root / relative_path).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def _index_response():
    index = _dist_file("index.html")
    if index is None:
        return {
            "error": (
                "前端构建产物不存在；请执行 "
                "cd frontend && npm ci && npm run build"
            ),
        }, 503
    return flask.send_file(index)


def _markdown_response(path: Path, missing: str):
    if not path.is_file():
        return {"error": missing}, 404
    response = flask.make_response(path.read_text(encoding="utf-8"))
    response.mimetype = "text/markdown"
    response.headers["Cache-Control"] = "no-store"
    return response


def _static_response(relative_path: str):
    path = _dist_file(relative_path)
    if path is None:
        flask.abort(404)
    return flask.send_file(path)


def create_app() -> flask.Flask:
    """Create the Flask app after configuration and schema validation."""
    nodes_path = nodes_config_path()
    if not nodes_path.is_file():
        raise ConfigError(
            f"节点配置不存在: {nodes_path}；请从 nodes.json.example 初始化"
        )
    Database.get_instance()

    app = flask.Flask("neuops", static_folder=None)
    raw_secret = env_text("SECRET_KEY")
    app.secret_key = raw_secret if raw_secret else secrets.token_hex(32)
    if not raw_secret:
        logger.warning("未设置 SECRET_KEY，重启后所有用户需要重新登录")
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=7)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    # One attachment per request.  Leave a small multipart overhead margin;
    # per-file and per-record limits are enforced again in the API/service.
    app.config["MAX_CONTENT_LENGTH"] = max_file_bytes() + 1024 * 1024

    # Import blueprints only after environment loading and schema validation.
    from neuops.features.users.api import admin_bp
    from neuops.features.auth.api import auth_bp, login_required
    from neuops.features.discussions.api import discussions_bp
    from neuops.features.llm.api import integrations_bp
    from neuops.features.nodes.api import nodes_bp
    from neuops.features.reimbursements.api import reimbursement_bp
    from neuops.features.tasks.api import tasks_bp

    app.register_blueprint(auth_bp, url_prefix=f"{API_PREFIX}/auth",
                           name="api_auth")
    app.register_blueprint(tasks_bp, url_prefix=f"{API_PREFIX}/tasks",
                           name="api_tasks")
    app.register_blueprint(nodes_bp, url_prefix=f"{API_PREFIX}/nodes",
                           name="api_nodes")
    app.register_blueprint(discussions_bp, url_prefix=f"{API_PREFIX}/discussions")
    app.register_blueprint(reimbursement_bp,
                           url_prefix=f"{API_PREFIX}/reimbursements",
                           name="api_reimbursements")
    app.register_blueprint(admin_bp, url_prefix=f"{API_PREFIX}/admin",
                           name="api_admin")
    app.register_blueprint(integrations_bp,
                           url_prefix=f"{API_PREFIX}/integrations",
                           name="api_integrations")

    # Compatibility aliases without a matching SPA page.  /tasks and
    # /admin/{users,nodes} intentionally have no legacy aliases: those paths
    # are SPA pages now, and Accept-based dispatch is gone.
    app.register_blueprint(auth_bp, url_prefix="/auth", name="legacy_auth")
    app.register_blueprint(nodes_bp, url_prefix="/nodes", name="legacy_nodes")

    @app.get(f"{API_PREFIX}/guides/llm-usage")
    @login_required
    def llm_usage_guide():
        # Compatibility endpoint. Read the editable content file per request.
        return _markdown_response(
            llm_usage_content_path(), "使用教程文档不存在")

    @app.get(f"{API_PREFIX}/content/overview")
    @login_required
    def overview_content():
        # Dashboard announcement is editable Markdown; no frontend rebuild.
        return _markdown_response(
            overview_content_path(), "概览公告文档不存在")

    @app.before_request
    def enforce_reimbursement_upload_limit():
        """Reject an oversized upload before Flask parses multipart form data.

        Flask/Werkzeug also enforce ``MAX_CONTENT_LENGTH`` on the request
        stream (including terminated chunked input); this Content-Length check
        gives an immediate JSON 413 instead of first spooling a large body.
        """
        if (flask.request.method == "POST"
                and flask.request.path.startswith(
                    f"{API_PREFIX}/reimbursements/")
                and flask.request.path.endswith("/attachments")):
            limit = app.config["MAX_CONTENT_LENGTH"]
            length = flask.request.content_length
            if length is not None and length > limit:
                return {"error": "上传请求过大"}, 413
        return None

    @app.errorhandler(413)
    def payload_too_large(_error):
        return {"error": "上传文件过大"}, 413

    @app.get("/healthz")
    @app.get(f"{API_PREFIX}/healthz")
    def health():
        status = schema_status(database_path(), MIGRATIONS_PACKAGE)
        return {
            "status": "ok",
            "service": "neuops",
            "role": "master",
            "api_version": API_VERSION,
            "version": __version__,
            "schema_version": status.current,
        }, 200

    # Old static root (notice.txt, explanation.png) compatibility; assets are
    # served from the frontend dist root.
    @app.get("/static/<path:filename>")
    def legacy_static(filename: str):
        return _static_response(filename)

    @app.get("/assets/<path:filename>")
    def app_assets(filename: str):
        return _static_response(f"assets/{filename}")

    @app.get("/")
    def home():
        return _index_response()

    @app.get("/<path:page_path>")
    def spa_page(page_path: str):
        """Serve existing dist files, otherwise the Vue SPA entry point."""
        if page_path == "api" or page_path.startswith("api/"):
            return {"error": "API 路径不存在"}, 404
        if page_path.startswith(("assets/", "static/")):
            flask.abort(404)
        candidate = _dist_file(page_path)
        if candidate is not None:
            return flask.send_file(candidate)
        return _index_response()

    return app
