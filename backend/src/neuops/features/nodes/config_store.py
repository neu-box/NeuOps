"""Atomic read/write access to the ``nodes.json`` node pool file."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path

from neuops.infra.paths import nodes_config_path

_LOCK = threading.Lock()


def config_path() -> Path:
    return nodes_config_path()


def read() -> dict:
    with _LOCK:
        return _read_unlocked()


def _read_unlocked() -> dict:
    with open(config_path()) as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("节点配置根对象必须是 JSON 对象")
    if not isinstance(data.get("nodes_pool", []), list):
        raise ValueError("nodes_pool 必须是数组")
    return data


def _write_unlocked(config: dict) -> None:
    """Write to a sibling temporary file then atomically replace."""
    target = config_path()
    fd, temporary = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(config, handle, indent=4, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        directory_fd = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def add_node(name: str, host: str, port: int) -> None:
    with _LOCK:
        config = _read_unlocked()
        nodes = config.setdefault("nodes_pool", [])
        if any(node.get("name") == name for node in nodes):
            raise FileExistsError(f"节点名称 '{name}' 已存在")
        nodes.append({"name": name, "host": host, "port": port})
        _write_unlocked(config)


def remove_node(name: str) -> None:
    with _LOCK:
        config = _read_unlocked()
        nodes = config.get("nodes_pool", [])
        remaining = [node for node in nodes if node.get("name") != name]
        if len(remaining) == len(nodes):
            raise KeyError(f"节点 '{name}' 不存在")
        config["nodes_pool"] = remaining
        _write_unlocked(config)
