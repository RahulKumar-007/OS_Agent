"""Shared constants and role/state sets for the AT-SPI2 accessibility bridge."""

from __future__ import annotations

from typing import Tuple

DEFAULT_SYSTEM_PYTHON = "/usr/bin/python3"

BROWSER_OR_ELECTRON_HINTS: Tuple[str, ...] = (
    "chrome",
    "chromium",
    "google-chrome",
    "firefox",
    "firefox-nightly",
    "navigator",
    "electron",
    "code",
    "vscode",
    "antigravity",
    "lm-studio",
    "lm studio",
    "discord",
    "slack",
    "spotify",
    "obsidian",
    "aegis-desktop",
    "brave",
    "vivaldi",
    "opera",
)

INTERACTIVE_ROLES = {
    "push button",
    "toggle button",
    "check box",
    "radio button",
    "text",
    "password text",
    "entry",
    "combo box",
    "list item",
    "menu item",
    "check menu item",
    "radio menu item",
    "menu",
    "page tab",
    "link",
    "slider",
    "spin button",
    "table cell",
    "tree item",
    "switch",
    "scroll bar",
    "icon",
    "document web",
    "paragraph",
    "heading",
    "terminal",
}

TEXT_INPUT_ROLES = {"text", "password text", "entry", "combo box", "spin button"}

IMPORTANT_STATES = {
    "focused",
    "editable",
    "checked",
    "selected",
    "expanded",
    "sensitive",
    "enabled",
    "pressed",
    "active",
    "multi-line",
}

ACTIVATION_ACTIONS = {"click", "press", "activate", "toggle", "open", "jump", "select"}
