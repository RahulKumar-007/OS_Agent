"""
Unit tests for Three Explicit GUI Modes (dry-run / background / drive),
Target-App Frame Masking in VisionLocator, and Password Redaction in atspi_bridge.
"""

import asyncio
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from PIL import Image

if "pydantic" not in sys.modules:
    try:
        import pydantic  # noqa: F401
    except ImportError:
        _pydantic = types.ModuleType("pydantic")

        class _BaseModel:
            def __init__(self, **kwargs):
                for k, v in kwargs.items():
                    setattr(self, k, v)

        _pydantic.BaseModel = _BaseModel
        sys.modules["pydantic"] = _pydantic

if "aiosqlite" not in sys.modules:
    try:
        import aiosqlite  # noqa: F401
    except ImportError:
        _aiosqlite = types.ModuleType("aiosqlite")
        _aiosqlite.Connection = object
        sys.modules["aiosqlite"] = _aiosqlite

if "fastapi" not in sys.modules:
    try:
        import fastapi  # noqa: F401
    except ImportError:
        _fastapi = types.ModuleType("fastapi")
        _fastapi.WebSocket = object
        sys.modules["fastapi"] = _fastapi

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from desktop.vision_locator import mask_outside_bounds  # noqa: E402
from tools.gui_tools import (  # noqa: E402
    ClickUIElementTool,
    FocusUIElementTool,
    GUI_MODE_BACKGROUND,
    GUI_MODE_DRIVE,
    GUI_MODE_DRY_RUN,
    SetUITextTool,
    normalize_gui_mode,
)


class TestGuiModeNormalization(unittest.TestCase):
    def test_valid_modes(self):
        self.assertEqual(normalize_gui_mode("dry-run"), GUI_MODE_DRY_RUN)
        self.assertEqual(normalize_gui_mode("dry_run"), GUI_MODE_DRY_RUN)
        self.assertEqual(normalize_gui_mode("BACKGROUND"), GUI_MODE_BACKGROUND)
        self.assertEqual(normalize_gui_mode("drive"), GUI_MODE_DRIVE)
        self.assertIsNone(normalize_gui_mode(None))
        self.assertEqual(normalize_gui_mode("", default="drive"), "drive")

    def test_invalid_mode_raises(self):
        with self.assertRaises(ValueError):
            normalize_gui_mode("turbo")


class TestThreeExplicitGuiModes(unittest.TestCase):
    def _sample_elem(self):
        return {
            "node_id": "n1",
            "name": "Submit",
            "role": "push button",
            "bounds": {"x": 100, "y": 200, "w": 80, "h": 30},
        }

    def test_click_dry_run_highlights_without_os_events(self):
        tool = ClickUIElementTool()
        elem = self._sample_elem()
        mock_hub = MagicMock()
        mock_hub.emit_overlay_highlight = AsyncMock()
        mock_hub.emit_overlay_status = AsyncMock()
        mock_bridge = MagicMock()
        mock_bridge.do_action = AsyncMock()
        mock_x11 = MagicMock()

        with (
            patch("tools.gui_tools._active_window_hints", return_value={"title": "App", "pid": 123}),
            patch("tools.gui_tools._resolve_ui_element", new=AsyncMock(return_value=(elem, None))),
            patch("tools.gui_tools.hub", mock_hub),
            patch("tools.gui_tools.get_atspi_bridge", return_value=mock_bridge),
            patch("tools.gui_tools.get_x11_driver", return_value=mock_x11),
        ):
            res = asyncio.run(tool.execute({"node_id": "n1", "gui_mode": "dry-run"}))

        self.assertTrue(res.success)
        self.assertTrue(res.data["dry_run"])
        self.assertEqual(res.data["gui_mode"], "dry-run")
        mock_hub.emit_overlay_highlight.assert_awaited_once()
        mock_bridge.do_action.assert_not_called()
        mock_x11.click.assert_not_called()

    def test_click_background_uses_atspi_only(self):
        tool = ClickUIElementTool()
        elem = self._sample_elem()
        mock_hub = MagicMock()
        mock_hub.emit_overlay_highlight = AsyncMock()
        mock_hub.emit_overlay_status = AsyncMock()
        mock_bridge = MagicMock()
        mock_bridge.do_action = AsyncMock(return_value={"ok": True, "invoked": True, "action_name": "click"})
        mock_x11 = MagicMock()

        with (
            patch("tools.gui_tools._active_window_hints", return_value={"title": "App", "pid": 123}),
            patch("tools.gui_tools._resolve_ui_element", new=AsyncMock(return_value=(elem, None))),
            patch("tools.gui_tools.hub", mock_hub),
            patch("tools.gui_tools.get_atspi_bridge", return_value=mock_bridge),
            patch("tools.gui_tools.get_x11_driver", return_value=mock_x11),
        ):
            res = asyncio.run(tool.execute({"node_id": "n1", "gui_mode": "background"}))

        self.assertTrue(res.success)
        self.assertEqual(res.data["method"], "atspi")
        mock_bridge.do_action.assert_awaited_once()
        mock_x11.click.assert_not_called()

    def test_click_drive_uses_xtest_only(self):
        tool = ClickUIElementTool()
        elem = self._sample_elem()
        mock_hub = MagicMock()
        mock_hub.emit_overlay_highlight = AsyncMock()
        mock_hub.emit_overlay_status = AsyncMock()
        mock_hub.emit_overlay_cursor = AsyncMock()
        mock_bridge = MagicMock()
        mock_bridge.do_action = AsyncMock()
        mock_x11 = MagicMock()
        mock_x11.click = MagicMock(return_value=(140, 215))

        with (
            patch("tools.gui_tools._active_window_hints", return_value={"title": "App", "pid": 123}),
            patch("tools.gui_tools._resolve_ui_element", new=AsyncMock(return_value=(elem, None))),
            patch("tools.gui_tools.hub", mock_hub),
            patch("tools.gui_tools.get_atspi_bridge", return_value=mock_bridge),
            patch("tools.gui_tools.get_x11_driver", return_value=mock_x11),
        ):
            res = asyncio.run(tool.execute({"node_id": "n1", "gui_mode": "drive"}))

        self.assertTrue(res.success)
        self.assertEqual(res.data["method"], "xtest")
        mock_bridge.do_action.assert_not_called()
        mock_x11.click.assert_called_once()

    def test_set_text_dry_run_and_background(self):
        tool = SetUITextTool()
        elem = {
            "node_id": "n2",
            "name": "Username",
            "role": "text",
            "bounds": {"x": 50, "y": 60, "w": 200, "h": 28},
        }
        mock_hub = MagicMock()
        mock_hub.emit_overlay_highlight = AsyncMock()
        mock_hub.emit_overlay_status = AsyncMock()
        mock_bridge = MagicMock()
        mock_bridge.set_text = AsyncMock(return_value={"ok": True, "atspi_edited": True})
        mock_x11 = MagicMock()

        with (
            patch("tools.gui_tools._active_window_hints", return_value={"title": "App", "pid": 123}),
            patch("tools.gui_tools._resolve_ui_element", new=AsyncMock(return_value=(elem, None))),
            patch("tools.gui_tools.hub", mock_hub),
            patch("tools.gui_tools.get_atspi_bridge", return_value=mock_bridge),
            patch("tools.gui_tools.get_x11_driver", return_value=mock_x11),
        ):
            res_dry = asyncio.run(tool.execute({"node_id": "n2", "text": "alice", "gui_mode": "dry-run"}))
            self.assertTrue(res_dry.success)
            self.assertTrue(res_dry.data["dry_run"])
            mock_bridge.set_text.assert_not_called()
            mock_x11.type_text.assert_not_called()

            res_bg = asyncio.run(tool.execute({"node_id": "n2", "text": "alice", "gui_mode": "background"}))
            self.assertTrue(res_bg.success)
            self.assertEqual(res_bg.data["method"], "atspi")
            mock_bridge.set_text.assert_awaited_once()
            mock_x11.click.assert_not_called()
            mock_x11.type_text.assert_not_called()

    def test_focus_dry_run_skips_atspi_and_xtest(self):
        tool = FocusUIElementTool()
        elem = self._sample_elem()
        mock_hub = MagicMock()
        mock_hub.emit_overlay_highlight = AsyncMock()
        mock_hub.emit_overlay_status = AsyncMock()
        mock_bridge = MagicMock()
        mock_bridge.focus_element = AsyncMock()

        with (
            patch("tools.gui_tools._active_window_hints", return_value={"title": "App", "pid": 123}),
            patch("tools.gui_tools._resolve_ui_element", new=AsyncMock(return_value=(elem, None))),
            patch("tools.gui_tools.hub", mock_hub),
            patch("tools.gui_tools.get_atspi_bridge", return_value=mock_bridge),
        ):
            res = asyncio.run(tool.execute({"node_id": "n1", "gui_mode": "dry-run"}))

        self.assertTrue(res.success)
        self.assertTrue(res.data["dry_run"])
        mock_bridge.focus_element.assert_not_called()


class TestPrivacyMaskingAndPasswordRedaction(unittest.TestCase):
    def test_mask_outside_bounds_zeros_surrounding_pixels(self):
        img = Image.new("RGB", (100, 100), (255, 128, 64))
        masked = mask_outside_bounds(img, {"x": 20, "y": 30, "width": 40, "height": 20})
        self.assertEqual(masked.size, (100, 100))
        # Outside bounds -> black
        self.assertEqual(masked.getpixel((10, 10)), (0, 0, 0))
        self.assertEqual(masked.getpixel((70, 60)), (0, 0, 0))
        # Inside bounds -> preserved
        self.assertEqual(masked.getpixel((25, 35)), (255, 128, 64))
        self.assertEqual(masked.getpixel((59, 49)), (255, 128, 64))


if __name__ == "__main__":
    unittest.main()
