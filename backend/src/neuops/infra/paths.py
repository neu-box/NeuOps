"""Persistent-data, content and packaged-resource paths."""

from __future__ import annotations

from pathlib import Path

from neuops.config import (
    configured_path,
    content_dir,
    project_root,
    user_config_dir,
    user_data_dir,
)


def nodes_config_path() -> Path:
    return configured_path(
        "NEU_BOX_NODES_CONFIG",
        user_config_dir() / "nodes.json",
    )


def reimbursements_dir() -> Path:
    """Private reimbursement attachment root (never served as static files)."""
    return configured_path(
        "NEU_BOX_REIMBURSEMENT_DIR",
        user_data_dir("master") / "reimbursements",
    )


# Historical paths for already-uploaded experiment files.  The experiment
# module and its public URL are removed, but existing files are kept on disk.
def uploads_dir() -> Path:
    return configured_path(
        "NEU_BOX_UPLOAD_DIR",
        user_data_dir("master") / "uploads",
    )


def experiment_logs_dir() -> Path:
    return configured_path(
        "NEU_BOX_EXPERIMENT_LOG_DIR",
        user_data_dir("master") / "experiment-logs",
        legacy="EXP_LOG_DIR",
    )


def web_dist_dir() -> Path:
    """Frontend build output (Vite). Kept outside the Python package."""
    return configured_path(
        "NEUOPS_WEB_DIST",
        project_root() / "frontend" / "dist",
    )


def overview_content_path() -> Path:
    """Dashboard announcement; read at request time, no rebuild needed."""
    return content_dir() / "overview.md"


def llm_usage_content_path() -> Path:
    """Editable Codex/LLM tutorial; read at request time."""
    return content_dir() / "llm-usage.md"
