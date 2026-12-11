"""Private reimbursement attachment storage and file-signature validation.

Files never live under ``frontend/`` or the SPA static roots.  The directory is
created with mode ``0700`` and each file with ``0600``.  Names are random;
the user-supplied name is kept only as metadata and is never used as a path.

Uploaded bytes are sniffed for PDF, JPEG, PNG or WebP signatures. Approval
forms also accept Word containers, always served as downloads. SVG and HTML
are rejected even if their extensions claim otherwise.
"""

from __future__ import annotations

import os
import io
import re
import tempfile
import uuid
import zipfile
from pathlib import Path

from neuops.config import env_int
from neuops.infra.paths import reimbursements_dir

DEFAULT_MAX_FILE_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_ATTACHMENTS = 20

_CONTENT_TYPES = {
    "pdf": "application/pdf",
    "jpg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
_STORED_NAME_RE = re.compile(r"^[a-f0-9]{32}\.(?:pdf|jpg|png|webp|doc|docx)$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class UploadError(ValueError):
    """An upload was rejected; ``status`` is a safe HTTP status code."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def max_file_bytes() -> int:
    value = env_int(
        "NEU_BOX_REIMBURSEMENT_MAX_FILE_BYTES",
        DEFAULT_MAX_FILE_BYTES,
    )
    return max(1, value)


def max_attachments() -> int:
    value = env_int(
        "NEU_BOX_REIMBURSEMENT_MAX_ATTACHMENTS",
        DEFAULT_MAX_ATTACHMENTS,
    )
    return max(1, value)


def sanitize_original_name(name: str) -> str:
    raw = (name or "").replace("\\", "/")
    base = os.path.basename(raw)
    base = _CONTROL_RE.sub("", base).strip().strip(".")
    if not base:
        base = "attachment"
    return base[:180]


def sniff_content_type(data: bytes, *, allow_word=False) -> tuple[str, str]:
    """Return ``(extension, content_type)`` from actual bytes, not metadata."""
    if not data:
        raise UploadError("文件为空")
    if data.startswith(b"%PDF-"):
        return "pdf", _CONTENT_TYPES["pdf"]
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", _CONTENT_TYPES["png"]
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", _CONTENT_TYPES["jpg"]
    if (len(data) >= 12 and data[:4] == b"RIFF"
            and data[8:12] == b"WEBP"):
        return "webp", _CONTENT_TYPES["webp"]
    if allow_word:
        if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            return "doc", _CONTENT_TYPES["doc"]
        if data.startswith(b"PK\x03\x04"):
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as document:
                    if {"[Content_Types].xml", "word/document.xml"} <= set(document.namelist()):
                        return "docx", _CONTENT_TYPES["docx"]
            except (zipfile.BadZipFile, ValueError):
                pass
        raise UploadError("审批表仅支持 Word、PDF、JPEG、PNG 或 WebP 文件")
    raise UploadError("仅支持 PDF、JPEG、PNG 或 WebP 文件")


def ensure_directory() -> Path:
    root = reimbursements_dir()
    if not root.exists():
        root.mkdir(parents=True, mode=0o700)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def store_upload(file_storage, *, allow_word=False) -> dict:
    """Validate and persist one uploaded file, returning attachment metadata.

    The caller must remove the stored file if the database insert fails.
    """
    if file_storage is None:
        raise UploadError("缺少 file 字段")

    try:
        file_storage.stream.seek(0)
    except (AttributeError, OSError):
        pass
    limit = max_file_bytes()
    data = file_storage.stream.read(limit + 1)
    if len(data) > limit:
        raise UploadError(
            f"文件过大（单个文件最多 {limit // (1024 * 1024)}MB）",
            413,
        )
    extension, content_type = sniff_content_type(data, allow_word=allow_word)

    root = ensure_directory()
    stored_name = f"{uuid.uuid4().hex}.{extension}"
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(
            prefix=".upload-", suffix=".tmp", dir=str(root))
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, root / stored_name)
        temporary = None
    except OSError as exc:
        raise UploadError(f"保存附件失败: {exc}", 500) from exc
    finally:
        if temporary:
            try:
                os.unlink(temporary)
            except OSError:
                pass

    return {
        "stored_name": stored_name,
        "original_name": sanitize_original_name(file_storage.filename or ""),
        "content_type": content_type,
        "size_bytes": len(data),
    }


def resolve_stored_path(stored_name: str) -> Path | None:
    """Resolve a generated filename safely; never accept user paths."""
    if not isinstance(stored_name, str) or not _STORED_NAME_RE.fullmatch(stored_name):
        return None
    root = ensure_directory().resolve()
    candidate = (root / stored_name).resolve()
    if candidate.parent != root:
        return None
    return candidate


def remove_stored(stored_name: str) -> bool:
    path = resolve_stored_path(stored_name)
    if path is None:
        return False
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False
