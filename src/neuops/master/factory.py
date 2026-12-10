"""Flask application factory.

Backend and frontend are separate build/deploy units:

* Backend: ``src/neuops`` (this package), Flask JSON API under ``/api``.
* Frontend: ``web/`` (Vue SPA), Vite build output in ``web/dist``.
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
from neuops.database.migrations import schema_status
from neuops.master.paths import (
    nodes_config_path,
    uploads_dir,
    web_dist_dir,
)
from neuops.master.services.db import (
    MIGRATIONS_PACKAGE,
    Database,
    database_path,
)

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
            "error": "前端构建产物不存在；请执行 cd web && npm ci && npm run build",
        }, 503
    return flask.send_file(index)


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

    app = flask.Flask("neuops.master", static_folder=None)
    raw_secret = env_text("SECRET_KEY")
    app.secret_key = raw_secret if raw_secret else secrets.token_hex(32)
    if not raw_secret:
        logger.warning("未设置 SECRET_KEY，重启后所有用户需要重新登录")
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=7)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

    # Import blueprints only after environment loading and schema validation.
    from neuops.master.api.admin import admin_bp
    from neuops.master.api.auth import auth_bp, login_required
    from neuops.master.api.experiment import experiment_bp
    from neuops.master.api.integrations import integrations_bp
    from neuops.master.api.nodes import nodes_bp
    from neuops.master.api.tasks import tasks_bp

    app.register_blueprint(auth_bp, url_prefix=f"{API_PREFIX}/auth",
                           name="api_auth")
    app.register_blueprint(tasks_bp, url_prefix=f"{API_PREFIX}/tasks",
                           name="api_tasks")
    app.register_blueprint(nodes_bp, url_prefix=f"{API_PREFIX}/nodes",
                           name="api_nodes")
    app.register_blueprint(experiment_bp,
                           url_prefix=f"{API_PREFIX}/experiments",
                           name="api_experiments")
    app.register_blueprint(admin_bp, url_prefix=f"{API_PREFIX}/admin",
                           name="api_admin")
    app.register_blueprint(integrations_bp,
                           url_prefix=f"{API_PREFIX}/integrations",
                           name="api_integrations")

    # Compatibility aliases without a matching SPA page.  /tasks,
    # /experiments and /admin/{users,nodes} intentionally have no legacy aliases:
    # those paths are SPA pages now, and Accept-based dispatch is gone.
    app.register_blueprint(auth_bp, url_prefix="/auth", name="legacy_auth")
    app.register_blueprint(nodes_bp, url_prefix="/nodes", name="legacy_nodes")

    @app.get(f"{API_PREFIX}/guides/llm-usage")
    @login_required
    def llm_usage_guide():
        # Read the source document for every request, independent of SPA builds.
        guide = Path(__file__).resolve().parents[3] / "docs" / "llm-usage.md"
        if not guide.is_file():
            return {"error": "使用教程文档不存在"}, 404
        response = flask.make_response(guide.read_text(encoding="utf-8"))
        response.mimetype = "text/markdown"
        response.headers["Cache-Control"] = "no-store"
        return response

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

    # Runtime uploads remain at their historical URL so experiment markdown
    # created before the refactor keeps working.  This is media, not an API.
    @app.get("/static/uploads/<path:filename>")
    def uploaded_file(filename: str):
        return flask.send_from_directory(str(uploads_dir()), filename)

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
