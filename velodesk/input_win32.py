"""Hardware-level Win32 SendInput mouse/keyboard injection & clipboard sync tailored for 3ds Max / 3D CAD."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Dict, Set

from velodesk.capture import MonitorInfo

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

XBUTTON1 = 0x0001
XBUTTON2 = 0x0002

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_union",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("_union", _INPUT_UNION),
    ]


# Configure clipboard API argtypes/restypes for 64-bit Windows safety
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.restype = wintypes.BOOL


# Full DOM KeyboardEvent.code -> Windows Virtual Key code mapping
CODE_TO_VK: Dict[str, int] = {
    "Backspace": 0x08,
    "Tab": 0x09,
    "Enter": 0x0D,
    "NumpadEnter": 0x0D,
    "ShiftLeft": 0xA0,
    "ShiftRight": 0xA1,
    "ControlLeft": 0xA2,
    "ControlRight": 0xA3,
    "AltLeft": 0xA4,
    "AltRight": 0xA5,
    "Pause": 0x13,
    "CapsLock": 0x14,
    "Escape": 0x1B,
    "Space": 0x20,
    "PageUp": 0x21,
    "PageDown": 0x22,
    "End": 0x23,
    "Home": 0x24,
    "ArrowLeft": 0x25,
    "ArrowUp": 0x26,
    "ArrowRight": 0x27,
    "ArrowDown": 0x28,
    "PrintScreen": 0x2C,
    "Insert": 0x2D,
    "Delete": 0x2E,
    "MetaLeft": 0x5B,
    "MetaRight": 0x5C,
    "ContextMenu": 0x5D,
    "NumLock": 0x90,
    "ScrollLock": 0x91,
    "Semicolon": 0xBA,
    "Equal": 0xBB,
    "Comma": 0xBC,
    "Minus": 0xBD,
    "Period": 0xBE,
    "Slash": 0xBF,
    "Backquote": 0xC0,
    "BracketLeft": 0xDB,
    "Backslash": 0xDC,
    "BracketRight": 0xDD,
    "Quote": 0xDE,
    "NumpadMultiply": 0x6A,
    "NumpadAdd": 0x6B,
    "NumpadSubtract": 0x6D,
    "NumpadDecimal": 0x6E,
    "NumpadDivide": 0x6F,
}

for _i in range(10):
    CODE_TO_VK[f"Digit{_i}"] = 0x30 + _i
    CODE_TO_VK[f"Numpad{_i}"] = 0x60 + _i

for _i, _ch in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
    CODE_TO_VK[f"Key{_ch}"] = 0x41 + _i

for _i in range(1, 13):
    CODE_TO_VK[f"F{_i}"] = 0x70 + (_i - 1)

EXTENDED_CODES: Set[str] = {
    "ControlRight",
    "AltRight",
    "Insert",
    "Delete",
    "Home",
    "End",
    "PageUp",
    "PageDown",
    "ArrowLeft",
    "ArrowUp",
    "ArrowRight",
    "ArrowDown",
    "NumpadDivide",
    "NumpadEnter",
    "MetaLeft",
    "MetaRight",
    "ContextMenu",
    "PrintScreen",
    "NumLock",
}


def _send_input(inp: INPUT) -> None:
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


class Win32InputController:
    """Injects mouse and keyboard events into Windows with full 3ds Max / CAD fidelity."""

    def __init__(self) -> None:
        self._pressed_keys: Set[tuple[int, bool]] = set()
        self._pressed_buttons: Set[int] = set()

    def _to_virtual_desktop_abs(self, mon: MonitorInfo, nx: float, ny: float) -> tuple[int, int]:
        nx = max(0.0, min(1.0, nx))
        ny = max(0.0, min(1.0, ny))
        px = mon.left + nx * max(1, mon.width - 1)
        py = mon.top + ny * max(1, mon.height - 1)

        vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw = max(1, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        vh = max(1, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))

        abs_x = int(round(((px - vx) * 65535.0) / max(1, vw - 1)))
        abs_y = int(round(((py - vy) * 65535.0) / max(1, vh - 1)))
        return max(0, min(65535, abs_x)), max(0, min(65535, abs_y))

    def move_absolute(self, mon: MonitorInfo, nx: float, ny: float) -> None:
        ax, ay = self._to_virtual_desktop_abs(mon, nx, ny)
        inp = INPUT(type=INPUT_MOUSE)
        inp.mi = MOUSEINPUT(
            dx=ax,
            dy=ay,
            mouseData=0,
            dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
            time=0,
            dwExtraInfo=0,
        )
        _send_input(inp)

    def move_relative(self, dx: int, dy: int) -> None:
        """Relative mouse movement — essential for 3ds Max Alt+Middle-Click orbit & infinite spinners."""
        if dx == 0 and dy == 0:
            return
        inp = INPUT(type=INPUT_MOUSE)
        inp.mi = MOUSEINPUT(
            dx=int(dx),
            dy=int(dy),
            mouseData=0,
            dwFlags=MOUSEEVENTF_MOVE,
            time=0,
            dwExtraInfo=0,
        )
        _send_input(inp)

    def mouse_button(
        self,
        button: int,
        down: bool,
        mon: MonitorInfo | None = None,
        nx: float | None = None,
        ny: float | None = None,
    ) -> None:
        """button: 0=left, 1=middle (3ds Max pan/orbit!), 2=right, 3=back(X1), 4=forward(X2)."""
        if mon is not None and nx is not None and ny is not None:
            self.move_absolute(mon, nx, ny)

        flag_map = {
            0: (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, 0),
            1: (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, 0),
            2: (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 0),
            3: (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON1),
            4: (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON2),
        }
        if button not in flag_map:
            return
        down_flag, up_flag, mdata = flag_map[button]
        if down:
            self._pressed_buttons.add(button)
        else:
            self._pressed_buttons.discard(button)

        inp = INPUT(type=INPUT_MOUSE)
        inp.mi = MOUSEINPUT(
            dx=0,
            dy=0,
            mouseData=mdata,
            dwFlags=down_flag if down else up_flag,
            time=0,
            dwExtraInfo=0,
        )
        _send_input(inp)

    def mouse_wheel(self, delta_x: int, delta_y: int) -> None:
        if delta_y != 0:
            inp = INPUT(type=INPUT_MOUSE)
            inp.mi = MOUSEINPUT(
                dx=0,
                dy=0,
                mouseData=ctypes.c_uint32(int(delta_y)).value,
                dwFlags=MOUSEEVENTF_WHEEL,
                time=0,
                dwExtraInfo=0,
            )
            _send_input(inp)
        if delta_x != 0:
            inp = INPUT(type=INPUT_MOUSE)
            inp.mi = MOUSEINPUT(
                dx=0,
                dy=0,
                mouseData=ctypes.c_uint32(int(delta_x)).value,
                dwFlags=MOUSEEVENTF_HWHEEL,
                time=0,
                dwExtraInfo=0,
            )
            _send_input(inp)

    def key_event(self, code: str, down: bool, key_code: int = 0) -> None:
        vk = CODE_TO_VK.get(code)
        if vk is None and 0 < key_code < 255:
            vk = key_code
        if vk is None:
            return

        extended = code in EXTENDED_CODES
        scan = user32.MapVirtualKeyW(vk, 0)  # MAPVK_VK_TO_VSC
        flags = 0
        if extended:
            flags |= KEYEVENTF_EXTENDEDKEY
        if not down:
            flags |= KEYEVENTF_KEYUP

        if down:
            self._pressed_keys.add((vk, extended))
        else:
            self._pressed_keys.discard((vk, extended))

        inp = INPUT(type=INPUT_KEYBOARD)
        inp.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
        _send_input(inp)

    def send_hotkey(self, codes: list[str]) -> None:
        for c in codes:
            self.key_event(c, True)
        for c in reversed(codes):
            self.key_event(c, False)

    def release_all(self) -> None:
        """Release any held keys/mouse buttons on disconnect or blur to prevent stuck Alt/Ctrl."""
        for vk, extended in list(self._pressed_keys):
            scan = user32.MapVirtualKeyW(vk, 0)
            flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if extended else 0)
            inp = INPUT(type=INPUT_KEYBOARD)
            inp.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
            _send_input(inp)
        self._pressed_keys.clear()

        for btn in list(self._pressed_buttons):
            self.mouse_button(btn, False)
        self._pressed_buttons.clear()


def get_clipboard_text() -> str:
    try:
        if not user32.OpenClipboard(None):
            return ""
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return ""
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()
    except Exception:
        return ""


def set_clipboard_text(text: str) -> bool:
    try:
        data = (text + "\0").encode("utf-16-le")
        if not user32.OpenClipboard(None):
            return False
        try:
            user32.EmptyClipboard()
            h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
            if not h_mem:
                return False
            ptr = kernel32.GlobalLock(h_mem)
            if not ptr:
                return False
            try:
                ctypes.memmove(ptr, data, len(data))
            finally:
                kernel32.GlobalUnlock(h_mem)
            user32.SetClipboardData(CF_UNICODETEXT, h_mem)
            return True
        finally:
            user32.CloseClipboard()
    except Exception:
        return False
