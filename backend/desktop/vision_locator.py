"""
Selective Vision Locator for AEGIS Skydive (Phase 3).

Triggered ONLY when AT-SPI2 returns a stub tree (`is_stub=True`) or cannot
locate a requested UI element. Captures the active window in-memory via
X11/PIL (never writing screenshots to disk), optionally overlays a lightweight
coordinate grid, queries `LLMClient.chat(..., model_override=vision_model)`,
and strictly validates/clamps returned coordinates to active window bounds.
"""

from __future__ import annotations

import asyncio
import base64
import io
import math
from typing import Any, Dict, Optional, Tuple

from PIL import Image, ImageDraw, ImageGrab

from desktop.x11_input import get_x11_driver


def resolve_window_geometry(
    window_info: Optional[Dict[str, Any]],
    screen_size: Optional[Tuple[int, int]] = None,
) -> Optional[Dict[str, int]]:
    """Extract and sanitize active window geometry dict {x, y, width, height}."""
    if not isinstance(window_info, dict):
        return None
    raw = window_info.get("content_geometry") or window_info.get("geometry")
    if not isinstance(raw, dict):
        return None
    try:
        x = int(raw.get("x", 0))
        y = int(raw.get("y", 0))
        w = int(raw.get("width", 0))
        h = int(raw.get("height", 0))
    except (TypeError, ValueError):
        return None
    if w <= 0 or h <= 0:
        return None

    if screen_size is not None:
        sw, sh = int(screen_size[0]), int(screen_size[1])
        if sw > 0 and sh > 0:
            left = max(0, min(x, sw - 1))
            top = max(0, min(y, sh - 1))
            right = max(left + 1, min(x + w, sw))
            bottom = max(top + 1, min(y + h, sh))
            return {"x": left, "y": top, "width": right - left, "height": bottom - top}

    return {"x": x, "y": y, "width": w, "height": h}


def mask_outside_bounds(
    img: Image.Image,
    bounds: Dict[str, int],
    fill_color: Tuple[int, int, int] = (0, 0, 0),
) -> Image.Image:
    """
    Mask out everything outside `bounds` ({x, y, width, height}) in `img`.

    Returns a new image of the same size where only the target_app window
    region is preserved and all surrounding pixels are filled with `fill_color`.
    """
    w, h = img.size
    left = max(0, min(int(bounds.get("x", 0)), w))
    top = max(0, min(int(bounds.get("y", 0)), h))
    right = max(left, min(int(bounds.get("x", 0)) + int(bounds.get("width", 0)), w))
    bottom = max(top, min(int(bounds.get("y", 0)) + int(bounds.get("height", 0)), h))

    masked = Image.new(img.mode, (w, h), fill_color)
    if right > left and bottom > top:
        region = img.crop((left, top, right, bottom))
        masked.paste(region, (left, top))
    return masked


def draw_coordinate_grid(img: Image.Image, step_px: int = 100) -> Image.Image:
    """Return a copy of `img` with a subtle coordinate grid and pixel tick labels."""
    base = img.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    w, h = base.size

    step = max(50, int(step_px))
    if w < 240 or h < 240:
        step = max(40, min(step, max(40, min(w, h) // 4)))

    line_color = (34, 211, 238, 95)
    label_bg = (9, 13, 22, 185)
    label_fg = (165, 243, 252, 235)

    for gx in range(step, w, step):
        draw.line([(gx, 0), (gx, h)], fill=line_color, width=1)
        tag = str(gx)
        tw = len(tag) * 6 + 6
        draw.rectangle([gx + 2, 2, min(w - 1, gx + 2 + tw), 15], fill=label_bg)
        draw.text((gx + 5, 3), tag, fill=label_fg)

    for gy in range(step, h, step):
        draw.line([(0, gy), (w, gy)], fill=line_color, width=1)
        tag = str(gy)
        tw = len(tag) * 6 + 6
        draw.rectangle([2, gy + 2, min(w - 1, 2 + tw), min(h - 1, gy + 15)], fill=label_bg)
        draw.text((5, gy + 3), tag, fill=label_fg)

    # Compact size badge in top-left corner
    size_tag = f"{w}x{h}"
    draw.rectangle([2, 2, min(w - 1, len(size_tag) * 6 + 10), 15], fill=label_bg)
    draw.text((5, 3), size_tag, fill=(253, 224, 71, 240))

    composited = Image.alpha_composite(base, overlay)
    return composited.convert("RGB")


def clamp_vision_coordinates(
    raw_x: Any,
    raw_y: Any,
    window_geom: Dict[str, int],
    *,
    raw_w: Any = None,
    raw_h: Any = None,
    normalized: bool = False,
    scale_x: float = 1.0,
    scale_y: float = 1.0,
    screen_size: Optional[Tuple[int, int]] = None,
) -> Dict[str, Any]:
    """
    Validate and strictly clamp VLM coordinates to active window bounds.

    `raw_x`, `raw_y` are window-relative pixels (or 0..1000 normalized if `normalized=True`).
    """
    try:
        fx = float(raw_x)
        fy = float(raw_y)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid coordinate values: x={raw_x!r}, y={raw_y!r}") from exc

    if not (math.isfinite(fx) and math.isfinite(fy)):
        raise ValueError(f"Non-finite coordinates: x={raw_x!r}, y={raw_y!r}")

    win_x = int(window_geom["x"])
    win_y = int(window_geom["y"])
    win_w = int(window_geom["width"])
    win_h = int(window_geom["height"])
    if win_w <= 0 or win_h <= 0:
        raise ValueError("Invalid window geometry dimensions.")

    if normalized:
        fx = (fx / 1000.0) * win_w
        fy = (fy / 1000.0) * win_h
    else:
        fx *= float(scale_x)
        fy *= float(scale_y)

    rx = int(round(fx))
    ry = int(round(fy))

    max_rx = max(0, win_w - 1)
    max_ry = max(0, win_h - 1)
    clamped_rx = max(0, min(rx, max_rx))
    clamped_ry = max(0, min(ry, max_ry))
    was_clamped = (clamped_rx != rx) or (clamped_ry != ry)

    screen_x = win_x + clamped_rx
    screen_y = win_y + clamped_ry
    if screen_size is not None:
        sw, sh = int(screen_size[0]), int(screen_size[1])
        if sw > 0 and sh > 0:
            sx2 = max(0, min(screen_x, sw - 1))
            sy2 = max(0, min(screen_y, sh - 1))
            if sx2 != screen_x or sy2 != screen_y:
                was_clamped = True
                screen_x, screen_y = sx2, sy2
                clamped_rx = max(0, min(screen_x - win_x, max_rx))
                clamped_ry = max(0, min(screen_y - win_y, max_ry))

    # Optional bounding box strictly clamped inside the active window
    bw = 44
    bh = 32
    if raw_w is not None and raw_h is not None:
        try:
            fw = float(raw_w)
            fh = float(raw_h)
            if math.isfinite(fw) and math.isfinite(fh) and fw > 0 and fh > 0:
                if normalized:
                    fw = (fw / 1000.0) * win_w
                    fh = (fh / 1000.0) * win_h
                else:
                    fw *= float(scale_x)
                    fh *= float(scale_y)
                bw = max(12, min(int(round(fw)), win_w))
                bh = max(12, min(int(round(fh)), win_h))
        except (TypeError, ValueError):
            pass

    bx = max(win_x, min(screen_x - bw // 2, win_x + max(0, win_w - bw)))
    by = max(win_y, min(screen_y - bh // 2, win_y + max(0, win_h - bh)))
    bw = min(bw, max(1, (win_x + win_w) - bx))
    bh = min(bh, max(1, (win_y + win_h) - by))

    return {
        "rel_x": clamped_rx,
        "rel_y": clamped_ry,
        "screen_x": screen_x,
        "screen_y": screen_y,
        "clamped": was_clamped,
        "bounds": {"x": bx, "y": by, "w": bw, "h": bh},
    }


def _extract_coords_from_parsed(
    parsed: Dict[str, Any],
    *,
    default_normalized: bool = False,
) -> Tuple[Optional[Any], Optional[Any], Any, Any, bool]:
    """Normalize diverse VLM JSON coordinate schemas into (x, y, w, h, normalized)."""
    unit = str(parsed.get("unit") or "").lower()
    if "normalized" in parsed:
        normalized = bool(parsed["normalized"])
    elif unit in ("norm", "normalized", "0-1000"):
        normalized = True
    elif unit in ("px", "pixel", "pixels"):
        normalized = False
    elif "bbox_2d" in parsed or "box_2d" in parsed:
        normalized = True
    elif default_normalized and ("bbox" in parsed or "box" in parsed):
        normalized = True
    else:
        normalized = False

    if "x" in parsed and "y" in parsed and parsed["x"] is not None and parsed["y"] is not None:
        return parsed["x"], parsed["y"], parsed.get("width") or parsed.get("w"), parsed.get("height") or parsed.get("h"), normalized

    point = parsed.get("point") or parsed.get("point_2d") or parsed.get("center") or parsed.get("coordinates")
    if isinstance(point, (list, tuple)) and len(point) >= 2:
        return point[0], point[1], parsed.get("width") or parsed.get("w"), parsed.get("height") or parsed.get("h"), normalized
    if isinstance(point, dict) and "x" in point and "y" in point:
        return point["x"], point["y"], point.get("width") or point.get("w"), point.get("height") or point.get("h"), normalized

    bbox = parsed.get("bbox") or parsed.get("bbox_2d") or parsed.get("box") or parsed.get("box_2d")
    if isinstance(bbox, (list, tuple)) and len(bbox) >= 4:
        try:
            x1, y1, x2, y2 = float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])
            if x2 > x1 and y2 > y1:
                return (x1 + x2) / 2.0, (y1 + y2) / 2.0, x2 - x1, y2 - y1, normalized
            return x1, y1, abs(x2), abs(y2), normalized
        except (TypeError, ValueError):
            pass
    if isinstance(bbox, dict) and "x" in bbox and "y" in bbox:
        bw = bbox.get("width") or bbox.get("w")
        bh = bbox.get("height") or bbox.get("h")
        try:
            cx = float(bbox["x"]) + (float(bw) / 2.0 if bw else 0.0)
            cy = float(bbox["y"]) + (float(bh) / 2.0 if bh else 0.0)
            return cx, cy, bw, bh, normalized
        except (TypeError, ValueError):
            pass

    return None, None, None, None, normalized


def capture_window_in_memory(
    window_title: str = "",
    x11_driver=None,
    *,
    target_app: str = "",
    mask_outside: bool = True,
) -> Tuple[Optional[Image.Image], Dict[str, Any], Optional[str]]:
    """
    Capture the active (or titled) window strictly in-memory via X11 + PIL.
    Never writes any file to disk.
    """
    drv = x11_driver or get_x11_driver()
    lookup_title = window_title or target_app
    win_info: Optional[Dict[str, Any]] = None
    if lookup_title:
        wid = drv.find_window(title=lookup_title)
        if wid:
            win_info = drv.backend.get_window_info(wid)
    else:
        win_info = drv.get_active_window()

    if not win_info:
        return None, {}, (
            f"Could not find window matching '{window_title}'."
            if window_title
            else "Could not determine active window."
        )

    screen_size: Optional[Tuple[int, int]] = None
    try:
        screen_size = drv.backend.get_screen_size()
    except Exception:
        screen_size = None

    geom = resolve_window_geometry(win_info, screen_size=screen_size)
    if not geom:
        return None, win_info, "Active window has invalid or empty geometry."

    try:
        full_img = ImageGrab.grab()
    except Exception as exc:
        return None, win_info, f"Screen capture failed: {exc}"
    left = max(0, min(geom["x"], max(0, full_img.width - 1)))
    top = max(0, min(geom["y"], max(0, full_img.height - 1)))
    right = max(left + 1, min(geom["x"] + geom["width"], full_img.width))
    bottom = max(top + 1, min(geom["y"] + geom["height"], full_img.height))
    if right <= left or bottom <= top:
        return None, win_info, "Active window is outside screen bounds."

    if mask_outside:
        full_img = mask_outside_bounds(
            full_img,
            {"x": left, "y": top, "width": right - left, "height": bottom - top},
        )
    cropped = full_img.crop((left, top, right, bottom))
    actual_geom = {
        "x": left,
        "y": top,
        "width": cropped.width,
        "height": cropped.height,
    }
    meta = dict(win_info)
    meta["capture_geometry"] = actual_geom
    if screen_size is not None:
        meta["screen_size"] = list(screen_size)
    return cropped, meta, None


class VisionLocator:
    """Selective Vision UI element locator backed by in-memory capture + VLM."""

    async def locate(
        self,
        target: str,
        llm_client,
        *,
        window_title: str = "",
        draw_grid: bool = True,
        x11_driver=None,
        max_image_dim: int = 1280,
    ) -> Dict[str, Any]:
        target_clean = (target or "").strip()
        if not target_clean:
            return {"ok": False, "error": "Target description is required for vision_locate."}
        if llm_client is None:
            return {"ok": False, "error": "LLM client is not configured for vision_locate."}

        img, win_meta, cap_err = await asyncio.to_thread(
            capture_window_in_memory, window_title, x11_driver
        )
        if cap_err or img is None:
            return {"ok": False, "error": cap_err or "In-memory window capture failed."}

        geom = win_meta["capture_geometry"]
        orig_w, orig_h = img.size
        scale_x = 1.0
        scale_y = 1.0
        work_img = img

        if max(orig_w, orig_h) > max_image_dim:
            ratio = max_image_dim / float(max(orig_w, orig_h))
            new_w = max(1, int(round(orig_w * ratio)))
            new_h = max(1, int(round(orig_h * ratio)))
            work_img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
            scale_x = orig_w / float(new_w)
            scale_y = orig_h / float(new_h)

        if draw_grid:
            work_img = draw_coordinate_grid(work_img)

        if work_img.mode not in ("RGB", "L"):
            work_img = work_img.convert("RGB")

        buf = io.BytesIO()
        work_img.save(buf, format="PNG")
        b64_img = base64.b64encode(buf.getvalue()).decode("utf-8")

        img_w, img_h = work_img.size
        win_title_str = win_meta.get("title") or window_title or "Active Window"
        output_contract = (
            "Output contract: Return ONLY a single valid JSON object. "
            "No markdown fences, no commentary, no extra keys.\n"
        )
        if draw_grid:
            prompt = (
                f"You are locating a UI element inside a cropped screenshot of window '{win_title_str}'.\n"
                f"Image dimensions: {img_w}x{img_h} pixels (top-left is x=0, y=0; bottom-right is x={img_w - 1}, y={img_h - 1}).\n"
                "A cyan pixel coordinate grid is overlaid (x tick labels along the top edge, y tick labels along the left edge). "
                "Use the cyan grid ticks to find the geometric CENTER (x, y) inside the target element (not its top-left corner).\n"
                f"Target element to locate: {target_clean}\n\n"
                f"{output_contract}"
                'If visible: {"found": true, "x": <center_x_px>, "y": <center_y_px>, "width": <box_w_px>, "height": <box_h_px>, "label": "<element label>", "confidence": 0.9}\n'
                'If NOT visible: {"found": false, "reason": "<why not visible>"}'
            )
        else:
            prompt = (
                f"You are locating a UI element inside a cropped screenshot of window '{win_title_str}'.\n"
                "Use 0-1000 normalized coordinates where x=0 is left edge, x=1000 is right edge, y=0 is top edge, y=1000 is bottom edge.\n"
                f"Target element to locate: {target_clean}\n\n"
                f"{output_contract}"
                'If visible: {"found": true, "bbox": [x1, y1, x2, y2], "normalized": true, "label": "<element label>", "confidence": 0.9}\n'
                'If NOT visible: {"found": false, "reason": "<why not visible>"}'
            )

        vision_model = getattr(llm_client, "vision_model", None) or None
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_img}"}},
                ],
            }
        ]

        chat_kw: Dict[str, Any] = {
            "messages": messages,
            "temperature": 0.1,
            "max_tokens": 1024,
            "model_override": vision_model,
            "reasoning_effort": "none",
        }
        try:
            llm_res = await llm_client.chat(**chat_kw)
        except TypeError:
            chat_kw.pop("reasoning_effort", None)
            llm_res = await llm_client.chat(**chat_kw)

        if llm_res.get("error") and "reasoning_effort" in chat_kw and "400" in str(llm_res.get("error") or ""):
            chat_kw.pop("reasoning_effort", None)
            llm_res = await llm_client.chat(**chat_kw)

        if llm_res.get("error"):
            return {
                "ok": False,
                "error": f"Vision model error: {llm_res['error']}",
                "window": win_meta,
            }

        raw_content = str(llm_res.get("content") or "")
        if not raw_content.strip():
            raw_msg = (llm_res.get("raw") or {}).get("choices", [{}])[0].get("message", {})
            raw_content = str(raw_msg.get("reasoning_content") or "")
        parsed, parse_err = llm_client._repair_and_parse_json(raw_content)
        if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
            parsed = parsed[0]
        if not isinstance(parsed, dict):
            return {
                "ok": False,
                "error": f"Could not parse vision JSON: {parse_err or 'invalid output'}",
                "window": win_meta,
            }

        if parsed.get("found") is False:
            return {
                "ok": False,
                "found": False,
                "error": str(parsed.get("reason") or f"Target '{target_clean}' not found in window image."),
                "window": win_meta,
            }

        rx, ry, rw, rh, normalized = _extract_coords_from_parsed(parsed, default_normalized=not draw_grid)
        if rx is None or ry is None:
            return {
                "ok": False,
                "error": f"Vision response missing x/y coordinates: {parsed}",
                "window": win_meta,
            }

        screen_size = tuple(win_meta["screen_size"]) if win_meta.get("screen_size") else None
        try:
            clamped = clamp_vision_coordinates(
                rx,
                ry,
                geom,
                raw_w=rw,
                raw_h=rh,
                normalized=normalized,
                scale_x=scale_x,
                scale_y=scale_y,
                screen_size=screen_size,
            )
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "window": win_meta}

        try:
            conf = float(parsed.get("confidence", 0.75))
            if not math.isfinite(conf):
                conf = 0.75
            conf = max(0.0, min(1.0, conf))
        except (TypeError, ValueError):
            conf = 0.75

        return {
            "ok": True,
            "found": True,
            "target": target_clean,
            "label": str(parsed.get("label") or target_clean)[:120],
            "confidence": conf,
            "screen_x": clamped["screen_x"],
            "screen_y": clamped["screen_y"],
            "rel_x": clamped["rel_x"],
            "rel_y": clamped["rel_y"],
            "clamped": clamped["clamped"],
            "bounds": clamped["bounds"],
            "grid_used": bool(draw_grid),
            "vision_used": True,
            "model": llm_res.get("model") or vision_model or getattr(llm_client, "_last_used_model", None) or getattr(llm_client, "model", None),
            "window": {
                "title": win_meta.get("title", ""),
                "wm_class": win_meta.get("wm_class", ""),
                "pid": win_meta.get("pid"),
                "geometry": geom,
            },
        }


_VISION_LOCATOR = VisionLocator()


def get_vision_locator() -> VisionLocator:
    return _VISION_LOCATOR
