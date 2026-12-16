"""AT-SPI2 accessibility bridge package."""

from __future__ import annotations

from desktop.atspi.bridge import AtspiBridge, close_atspi_bridge, get_atspi_bridge
from desktop.atspi.constants import (
    ACTIVATION_ACTIONS,
    BROWSER_OR_ELECTRON_HINTS,
    DEFAULT_SYSTEM_PYTHON,
    IMPORTANT_STATES,
    INTERACTIVE_ROLES,
    TEXT_INPUT_ROLES,
)
from desktop.atspi.framing import encode_frame, read_frame
from desktop.atspi.matching import (
    check_toolkit_accessibility,
    classify_ui_tree,
    filter_ui_nodes,
    is_browser_or_electron,
)
from desktop.atspi.worker import _worker_main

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
