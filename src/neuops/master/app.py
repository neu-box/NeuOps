"""Compatibility entry point for source deployments and old systemd units.

New code should import :func:`neuops.master.factory.create_app` or use
``python -m neuops.master``.  The ``python -m neuops.master.app`` invocation
stays supported because existing deployments pin it.
"""

from __future__ import annotations

from neuops.master.factory import create_app  # noqa: F401
from neuops.master.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
