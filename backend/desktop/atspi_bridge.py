"""
Persistent AT-SPI2 Accessibility Bridge for AEGIS Skydive (Phase 2).

Facade module re-exporting all public classes, functions, and constants from
`desktop.atspi` while keeping `--worker` script execution intact.
"""

from __future__ import annotations

import os
import sys

if __name__ == "__main__" and __package__ is None:
    _backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _backend_dir not in sys.path:
        sys.path.insert(0, _backend_dir)

from desktop.atspi import (  # noqa: E402
    ACTIVATION_ACTIONS,
    AtspiBridge,
    BROWSER_OR_ELECTRON_HINTS,
    DEFAULT_SYSTEM_PYTHON,
    IMPORTANT_STATES,
    INTERACTIVE_ROLES,
    TEXT_INPUT_ROLES,
    _worker_main,
    check_toolkit_accessibility,
    classify_ui_tree,
    close_atspi_bridge,
    encode_frame,
    filter_ui_nodes,
    get_atspi_bridge,
    is_browser_or_electron,
    read_frame,
)

__all__ = [
    "ACTIVATION_ACTIONS",
    "AtspiBridge",
    "BROWSER_OR_ELECTRON_HINTS",
    "DEFAULT_SYSTEM_PYTHON",
    "IMPORTANT_STATES",
    "INTERACTIVE_ROLES",
    "TEXT_INPUT_ROLES",
    "_worker_main",
    "check_toolkit_accessibility",
    "classify_ui_tree",
    "close_atspi_bridge",
    "encode_frame",
    "filter_ui_nodes",
    "get_atspi_bridge",
    "is_browser_or_electron",
    "read_frame",
]

if __name__ == "__main__":
    if "--worker" in sys.argv:
        _worker_main()
