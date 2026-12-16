"""
Low-level ctypes wrapper around libX11.so.6 and libXtst.so.6.
"""

from __future__ import annotations

import ctypes
from ctypes import POINTER, byref, c_char_p, c_int, c_long, c_ubyte, c_uint, c_ulong, c_void_p, cast
import os
import threading
from typing import Dict, List, Optional, Tuple

from .constants import (
    _ANY_PROPERTY_TYPE,
    _CLIENT_MESSAGE,
    _CURRENT_TIME,
    _NET_WM_STATE_ADD,
    _NET_WM_STATE_REMOVE,
    _SUBSTRUCTURE_NOTIFY_MASK,
    _SUBSTRUCTURE_REDIRECT_MASK,
    _XClassHint,
    _XERROR_HANDLER_TYPE,
    _XEvent,
    _XTextProperty,
)


class X11Backend:
    """Low-level ctypes wrapper around libX11.so.6 and libXtst.so.6."""

    def __init__(self, display_name: Optional[str] = None):
        self._lock = threading.RLock()
        self._display_name = display_name
        self._display: Optional[int] = None
        self._x11 = ctypes.CDLL("libX11.so.6")
        self._xtst = ctypes.CDLL("libXtst.so.6")
        self._configure_prototypes()
        self._x11.XInitThreads()
        self._last_error_code = 0
        self._err_cb = _XERROR_HANDLER_TYPE(self._on_x_error)
        self._x11.XSetErrorHandler(self._err_cb)

    def _on_x_error(self, _display, event_ptr) -> int:
        # XErrorEvent layout starts with: int type; Display *display; XID resourceid; unsigned long serial; unsigned char error_code;
        try:
            err_code = ctypes.c_ubyte.from_address(
                event_ptr + ctypes.sizeof(c_int) + 3 * ctypes.sizeof(c_ulong)
            ).value
            self._last_error_code = int(err_code)
        except Exception:
            self._last_error_code = 1
        return 0

    def _configure_prototypes(self) -> None:
        x11 = self._x11
        xtst = self._xtst

        x11.XInitThreads.argtypes = []
        x11.XInitThreads.restype = c_int

        x11.XSetErrorHandler.argtypes = [_XERROR_HANDLER_TYPE]
        x11.XSetErrorHandler.restype = c_void_p

        x11.XOpenDisplay.argtypes = [c_char_p]
        x11.XOpenDisplay.restype = c_void_p

        x11.XCloseDisplay.argtypes = [c_void_p]
        x11.XCloseDisplay.restype = c_int

        x11.XFlush.argtypes = [c_void_p]
        x11.XFlush.restype = c_int

        x11.XSync.argtypes = [c_void_p, c_int]
        x11.XSync.restype = c_int

        x11.XDefaultScreen.argtypes = [c_void_p]
        x11.XDefaultScreen.restype = c_int

        x11.XDefaultRootWindow.argtypes = [c_void_p]
        x11.XDefaultRootWindow.restype = c_ulong

        x11.XDisplayWidth.argtypes = [c_void_p, c_int]
        x11.XDisplayWidth.restype = c_int

        x11.XDisplayHeight.argtypes = [c_void_p, c_int]
        x11.XDisplayHeight.restype = c_int

        x11.XQueryPointer.argtypes = [
            c_void_p, c_ulong,
            POINTER(c_ulong), POINTER(c_ulong),
            POINTER(c_int), POINTER(c_int),
            POINTER(c_int), POINTER(c_int),
            POINTER(c_uint),
        ]
        x11.XQueryPointer.restype = c_int

        x11.XQueryKeymap.argtypes = [c_void_p, ctypes.c_char * 32]
        x11.XQueryKeymap.restype = c_int

        x11.XStringToKeysym.argtypes = [c_char_p]
        x11.XStringToKeysym.restype = c_ulong

        x11.XKeysymToKeycode.argtypes = [c_void_p, c_ulong]
        x11.XKeysymToKeycode.restype = c_ubyte

        x11.XKeycodeToKeysym.argtypes = [c_void_p, c_ubyte, c_int]
        x11.XKeycodeToKeysym.restype = c_ulong

        x11.XInternAtom.argtypes = [c_void_p, c_char_p, c_int]
        x11.XInternAtom.restype = c_ulong

        x11.XGetWindowProperty.argtypes = [
            c_void_p, c_ulong, c_ulong, c_long, c_long, c_int, c_ulong,
            POINTER(c_ulong), POINTER(c_int), POINTER(c_ulong), POINTER(c_ulong),
            POINTER(POINTER(c_ubyte)),
        ]
        x11.XGetWindowProperty.restype = c_int

        x11.XFree.argtypes = [c_void_p]
        x11.XFree.restype = c_int

        x11.XGetWMName.argtypes = [c_void_p, c_ulong, POINTER(_XTextProperty)]
        x11.XGetWMName.restype = c_int

        x11.XGetClassHint.argtypes = [c_void_p, c_ulong, POINTER(_XClassHint)]
        x11.XGetClassHint.restype = c_int

        x11.XGetGeometry.argtypes = [
            c_void_p, c_ulong,
            POINTER(c_ulong), POINTER(c_int), POINTER(c_int),
            POINTER(c_uint), POINTER(c_uint), POINTER(c_uint), POINTER(c_uint),
        ]
        x11.XGetGeometry.restype = c_int

        x11.XTranslateCoordinates.argtypes = [
            c_void_p, c_ulong, c_ulong, c_int, c_int,
            POINTER(c_int), POINTER(c_int), POINTER(c_ulong),
        ]
        x11.XTranslateCoordinates.restype = c_int

        x11.XIconifyWindow.argtypes = [c_void_p, c_ulong, c_int]
        x11.XIconifyWindow.restype = c_int

        x11.XRaiseWindow.argtypes = [c_void_p, c_ulong]
        x11.XRaiseWindow.restype = c_int

        x11.XMapRaised.argtypes = [c_void_p, c_ulong]
        x11.XMapRaised.restype = c_int

        x11.XSendEvent.argtypes = [c_void_p, c_ulong, c_int, c_long, POINTER(_XEvent)]
        x11.XSendEvent.restype = c_int

        xtst.XTestFakeMotionEvent.argtypes = [c_void_p, c_int, c_int, c_int, c_ulong]
        xtst.XTestFakeMotionEvent.restype = c_int

        xtst.XTestFakeButtonEvent.argtypes = [c_void_p, c_uint, c_int, c_ulong]
        xtst.XTestFakeButtonEvent.restype = c_int

        xtst.XTestFakeKeyEvent.argtypes = [c_void_p, c_uint, c_int, c_ulong]
        xtst.XTestFakeKeyEvent.restype = c_int

    def _ensure_display(self) -> int:
        if self._display:
            return self._display
        name = self._display_name or os.environ.get("DISPLAY")
        b_name = name.encode() if name else None
        dpy = self._x11.XOpenDisplay(b_name)
        if not dpy:
            raise RuntimeError(f"Cannot open X11 display ({name or 'default'})")
        self._display = dpy
        return dpy

    def close(self) -> None:
        with self._lock:
            if self._display:
                try:
                    self._x11.XCloseDisplay(self._display)
                finally:
                    self._display = None

    def get_screen_size(self) -> Tuple[int, int]:
        with self._lock:
            dpy = self._ensure_display()
            scr = self._x11.XDefaultScreen(dpy)
            return int(self._x11.XDisplayWidth(dpy, scr)), int(self._x11.XDisplayHeight(dpy, scr))

    def get_pointer_pos(self) -> Tuple[int, int]:
        with self._lock:
            dpy = self._ensure_display()
            root = self._x11.XDefaultRootWindow(dpy)
            r_ret = c_ulong()
            c_ret = c_ulong()
            rx = c_int()
            ry = c_int()
            wx = c_int()
            wy = c_int()
            mask = c_uint()
            self._x11.XQueryPointer(
                dpy, root, byref(r_ret), byref(c_ret),
                byref(rx), byref(ry), byref(wx), byref(wy), byref(mask),
            )
            return int(rx.value), int(ry.value)

    def query_keymap(self) -> bytes:
        with self._lock:
            dpy = self._ensure_display()
            buf = (ctypes.c_char * 32)()
            self._x11.XQueryKeymap(dpy, buf)
            return bytes(buf)

    def fake_motion(self, x: int, y: int) -> None:
        with self._lock:
            dpy = self._ensure_display()
            self._xtst.XTestFakeMotionEvent(dpy, -1, int(x), int(y), _CURRENT_TIME)
            self._x11.XFlush(dpy)

    def fake_button(self, button: int, is_press: bool) -> None:
        with self._lock:
            dpy = self._ensure_display()
            self._xtst.XTestFakeButtonEvent(dpy, int(button), 1 if is_press else 0, _CURRENT_TIME)
            self._x11.XFlush(dpy)

    def fake_key(self, keycode: int, is_press: bool) -> None:
        with self._lock:
            dpy = self._ensure_display()
            self._xtst.XTestFakeKeyEvent(dpy, int(keycode), 1 if is_press else 0, _CURRENT_TIME)
            self._x11.XFlush(dpy)

    def resolve_keysym(self, name: str) -> int:
        ks = self._x11.XStringToKeysym(name.encode())
        return int(ks)

    def keysym_to_keycode(self, keysym: int) -> Tuple[int, bool]:
        """Return (keycode, needs_shift) for a keysym, or (0, False) if unmapped."""
        with self._lock:
            dpy = self._ensure_display()
            kc = int(self._x11.XKeysymToKeycode(dpy, c_ulong(keysym)))
            if kc == 0:
                return 0, False
            # Check whether unshifted level (index 0) matches or shifted level (index 1) is required
            unshifted = int(self._x11.XKeycodeToKeysym(dpy, c_ubyte(kc), 0))
            if unshifted == keysym:
                return kc, False
            shifted = int(self._x11.XKeycodeToKeysym(dpy, c_ubyte(kc), 1))
            if shifted == keysym:
                return kc, True
            return kc, False

    def _get_property(self, win: int, atom_name: str, long_length: int = 1024) -> Tuple[int, int, bytes]:
        dpy = self._ensure_display()
        self._last_error_code = 0
        atom = self._x11.XInternAtom(dpy, atom_name.encode(), 0)
        atype = c_ulong()
        afmt = c_int()
        nitems = c_ulong()
        bytes_after = c_ulong()
        prop = POINTER(c_ubyte)()
        rc = self._x11.XGetWindowProperty(
            dpy, c_ulong(win), c_ulong(atom), 0, long_length, 0, _ANY_PROPERTY_TYPE,
            byref(atype), byref(afmt), byref(nitems), byref(bytes_after), byref(prop),
        )
        if rc != 0 or self._last_error_code != 0 or not prop or nitems.value == 0:
            if prop:
                self._x11.XFree(prop)
            return 0, 0, b""
        try:
            fmt = int(afmt.value)
            cnt = int(nitems.value)
            if fmt == 32:
                # Xlib stores 32-bit properties in arrays of c_long/c_ulong
                ulong_sz = ctypes.sizeof(c_ulong)
                arr = cast(prop, POINTER(c_ulong))
                raw = b"".join(int(arr[i]).to_bytes(ulong_sz, "little") for i in range(cnt))
                return fmt, cnt, raw
            elif fmt == 16:
                raw = ctypes.string_at(prop, cnt * 2)
                return fmt, cnt, raw
            elif fmt == 8:
                raw = ctypes.string_at(prop, cnt)
                return fmt, cnt, raw
            return fmt, cnt, b""
        finally:
            self._x11.XFree(prop)

    def get_active_window_id(self) -> Optional[int]:
        with self._lock:
            dpy = self._ensure_display()
            root = self._x11.XDefaultRootWindow(dpy)
            ulong_sz = ctypes.sizeof(c_ulong)
            fmt, cnt, raw = self._get_property(root, "_NET_ACTIVE_WINDOW", long_length=1)
            if fmt == 32 and cnt >= 1 and len(raw) >= ulong_sz:
                wid = int.from_bytes(raw[:ulong_sz], "little")
                return wid if wid != 0 else None
            return None

    def list_client_window_ids(self) -> List[int]:
        with self._lock:
            dpy = self._ensure_display()
            root = self._x11.XDefaultRootWindow(dpy)
            ulong_sz = ctypes.sizeof(c_ulong)
            fmt, cnt, raw = self._get_property(root, "_NET_CLIENT_LIST", long_length=512)
            if fmt != 32 or cnt == 0:
                return []
            return [
                int.from_bytes(raw[i * ulong_sz:(i + 1) * ulong_sz], "little")
                for i in range(cnt)
                if len(raw) >= (i + 1) * ulong_sz
            ]

    def get_window_info(self, wid: int) -> Optional[Dict]:
        with self._lock:
            dpy = self._ensure_display()
            root = self._x11.XDefaultRootWindow(dpy)
            self._last_error_code = 0

            # Title: _NET_WM_NAME (UTF8) -> WM_NAME fallback
            title = ""
            _, _, raw_name = self._get_property(wid, "_NET_WM_NAME", long_length=256)
            if raw_name:
                title = raw_name.decode("utf-8", errors="replace").rstrip("\x00")
            else:
                tp = _XTextProperty()
                if self._x11.XGetWMName(dpy, c_ulong(wid), byref(tp)) and tp.value:
                    try:
                        title = ctypes.string_at(tp.value, tp.nitems).decode("utf-8", errors="replace")
                    finally:
                        self._x11.XFree(tp.value)

            # WM_CLASS
            wm_instance = ""
            wm_class = ""
            ch = _XClassHint()
            if self._x11.XGetClassHint(dpy, c_ulong(wid), byref(ch)):
                try:
                    if ch.res_name:
                        wm_instance = ctypes.string_at(ch.res_name).decode("utf-8", errors="replace")
                    if ch.res_class:
                        wm_class = ctypes.string_at(ch.res_class).decode("utf-8", errors="replace")
                finally:
                    if ch.res_name:
                        self._x11.XFree(ch.res_name)
                    if ch.res_class:
                        self._x11.XFree(ch.res_class)

            # _NET_WM_PID
            pid: Optional[int] = None
            ulong_sz = ctypes.sizeof(c_ulong)
            fmt, cnt, raw_pid = self._get_property(wid, "_NET_WM_PID", long_length=1)
            if fmt == 32 and cnt >= 1 and len(raw_pid) >= ulong_sz:
                pid = int.from_bytes(raw_pid[:ulong_sz], "little")

            # Geometry translated to root coordinates
            rroot = c_ulong()
            gx = c_int()
            gy = c_int()
            gw = c_uint()
            gh = c_uint()
            bw = c_uint()
            depth = c_uint()
            ok_g = self._x11.XGetGeometry(
                dpy, c_ulong(wid), byref(rroot), byref(gx), byref(gy),
                byref(gw), byref(gh), byref(bw), byref(depth),
            )
            if not ok_g or self._last_error_code != 0:
                return None

            tx = c_int()
            ty = c_int()
            child = c_ulong()
            ok_t = self._x11.XTranslateCoordinates(
                dpy, c_ulong(wid), c_ulong(root), 0, 0, byref(tx), byref(ty), byref(child),
            )
            abs_x = int(tx.value) if ok_t else int(gx.value)
            abs_y = int(ty.value) if ok_t else int(gy.value)
            geom_w = int(gw.value)
            geom_h = int(gh.value)

            # _GTK_FRAME_EXTENTS (left, right, top, bottom) for GTK4 CSD shadows
            frame_extents = None
            content_geom = {
                "x": abs_x,
                "y": abs_y,
                "width": geom_w,
                "height": geom_h,
            }
            fmt_fe, cnt_fe, raw_fe = self._get_property(wid, "_GTK_FRAME_EXTENTS", long_length=4)
            if fmt_fe == 32 and cnt_fe >= 4 and len(raw_fe) >= 4 * ulong_sz:
                fe_left, fe_right, fe_top, fe_bottom = (
                    int.from_bytes(raw_fe[i * ulong_sz:(i + 1) * ulong_sz], "little")
                    for i in range(4)
                )
                frame_extents = {
                    "left": fe_left,
                    "right": fe_right,
                    "top": fe_top,
                    "bottom": fe_bottom,
                }
                content_geom = {
                    "x": abs_x + fe_left,
                    "y": abs_y + fe_top,
                    "width": max(1, geom_w - fe_left - fe_right),
                    "height": max(1, geom_h - fe_top - fe_bottom),
                }

            info = {
                "window_id": hex(wid),
                "window_id_int": int(wid),
                "title": title,
                "wm_class": wm_class or wm_instance,
                "wm_instance": wm_instance,
                "pid": pid,
                "geometry": {
                    "x": abs_x,
                    "y": abs_y,
                    "width": geom_w,
                    "height": geom_h,
                },
                "content_geometry": content_geom,
            }
            if frame_extents is not None:
                info["frame_extents"] = frame_extents
            return info

    def iconify_window(self, wid: int) -> bool:
        with self._lock:
            dpy = self._ensure_display()
            self._last_error_code = 0
            scr = self._x11.XDefaultScreen(dpy)
            rc = self._x11.XIconifyWindow(dpy, c_ulong(wid), scr)
            self._x11.XFlush(dpy)
            return bool(rc) and self._last_error_code == 0

    def _send_ewmh_client_message(
        self,
        wid: int,
        msg_atom_name: str,
        data0: int = 0,
        data1: int = 0,
        data2: int = 0,
        data3: int = 0,
    ) -> bool:
        with self._lock:
            dpy = self._ensure_display()
            self._last_error_code = 0
            root = self._x11.XDefaultRootWindow(dpy)
            msg_atom = self._x11.XInternAtom(dpy, msg_atom_name.encode(), 0)
            ev = _XEvent()
            ev.xclient.type = _CLIENT_MESSAGE
            ev.xclient.serial = 0
            ev.xclient.send_event = 1
            ev.xclient.display = dpy
            ev.xclient.window = c_ulong(wid)
            ev.xclient.message_type = c_ulong(msg_atom)
            ev.xclient.format = 32
            ev.xclient.data.l[0] = c_long(data0)
            ev.xclient.data.l[1] = c_long(data1)
            ev.xclient.data.l[2] = c_long(data2)
            ev.xclient.data.l[3] = c_long(data3)
            ev.xclient.data.l[4] = 0
            rc = self._x11.XSendEvent(
                dpy, c_ulong(root), 0,
                _SUBSTRUCTURE_REDIRECT_MASK | _SUBSTRUCTURE_NOTIFY_MASK,
                byref(ev),
            )
            self._x11.XFlush(dpy)
            return bool(rc) and self._last_error_code == 0

    def focus_window(self, wid: int) -> bool:
        with self._lock:
            dpy = self._ensure_display()
            ok = self._send_ewmh_client_message(wid, "_NET_ACTIVE_WINDOW", 2, _CURRENT_TIME, 0)
            self._x11.XMapRaised(dpy, c_ulong(wid))
            self._x11.XFlush(dpy)
            return ok

    def set_maximized(self, wid: int, maximize: bool) -> bool:
        with self._lock:
            dpy = self._ensure_display()
            h_atom = self._x11.XInternAtom(dpy, b"_NET_WM_STATE_MAXIMIZED_HORZ", 0)
            v_atom = self._x11.XInternAtom(dpy, b"_NET_WM_STATE_MAXIMIZED_VERT", 0)
            action = _NET_WM_STATE_ADD if maximize else _NET_WM_STATE_REMOVE
            return self._send_ewmh_client_message(wid, "_NET_WM_STATE", action, int(h_atom), int(v_atom), 2)

    def close_window(self, wid: int) -> bool:
        return self._send_ewmh_client_message(wid, "_NET_CLOSE_WINDOW", _CURRENT_TIME, 2)
