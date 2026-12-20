"""Win32 input automation, window inspection, and screenshot capture for Antigravity Skydive."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import os
import shutil
import subprocess
import time
from typing import Callable, Optional
import winreg

from PIL import ImageGrab

# Ensure per-monitor DPI awareness before querying screen metrics
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
dwmapi = getattr(ctypes.windll, "dwmapi", None)


def enable_dpi_awareness() -> None:
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


enable_dpi_awareness()

# --- Win32 constants & ctypes structures ---
ULONG_PTR = ctypes.c_size_t

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
INPUT_HARDWARE = 2

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

WHEEL_DELTA = 120

SM_CXSCREEN = 0
SM_CYSCREEN = 1


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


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


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class StoppedByUserError(RuntimeError):
    """Raised when the user interrupts an active action (Escx2, Stop, or mouse override)."""


def _send_inputs(inputs: list[INPUT]) -> int:
    if not inputs:
        return 0
    arr = (INPUT * len(inputs))(*inputs)
    return int(user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)))


def get_screen_size() -> tuple[int, int]:
    return int(user32.GetSystemMetrics(SM_CXSCREEN)), int(user32.GetSystemMetrics(SM_CYSCREEN))


def get_cursor_pos() -> tuple[int, int]:
    pt = POINT()
    if user32.GetCursorPos(ctypes.byref(pt)):
        return int(pt.x), int(pt.y)
    return 0, 0


def _ease_out_cubic(t: float) -> float:
    return 1.0 - (1.0 - t) ** 3


def move_mouse(
    x: int,
    y: int,
    duration: float = 0.25,
    stop_check: Optional[Callable[[], bool]] = None,
    override_threshold: float = 80.0,
) -> tuple[int, int]:
    """Smoothly glide cursor to (x, y) while detecting user physical mouse override."""
    sw, sh = get_screen_size()
    tx = max(0, min(sw - 1, int(round(x))))
    ty = max(0, min(sh - 1, int(round(y))))

    sx, sy = get_cursor_pos()
    if duration <= 0.01 or (abs(tx - sx) < 2 and abs(ty - sy) < 2):
        if stop_check and stop_check():
            raise StoppedByUserError("STOPPED_BY_USER")
        user32.SetCursorPos(tx, ty)
        return tx, ty

    steps = max(8, int(duration / 0.012))
    step_sleep = duration / steps
    expected_x, expected_y = float(sx), float(sy)

    for i in range(1, steps + 1):
        if stop_check and stop_check():
            raise StoppedByUserError("STOPPED_BY_USER")

        cx, cy = get_cursor_pos()
        if math.hypot(cx - expected_x, cy - expected_y) > override_threshold:
            raise StoppedByUserError("MOUSE_OVERRIDE")

        p = _ease_out_cubic(i / steps)
        nx = sx + (tx - sx) * p
        ny = sy + (ty - sy) * p
        ix, iy = int(round(nx)), int(round(ny))
        user32.SetCursorPos(ix, iy)
        expected_x, expected_y = float(ix), float(iy)
        time.sleep(step_sleep)

    return tx, ty


def _mouse_flag_input(flags: int, mouse_data: int = 0) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.mi = MOUSEINPUT(dx=0, dy=0, mouseData=mouse_data, dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def click(
    x: Optional[int] = None,
    y: Optional[int] = None,
    button: str = "left",
    clicks: int = 1,
    duration: float = 0.22,
    stop_check: Optional[Callable[[], bool]] = None,
) -> tuple[int, int]:
    """Move cursor to (x, y) (if supplied) and perform mouse click(s)."""
    if x is not None and y is not None:
        tx, ty = move_mouse(x, y, duration=duration, stop_check=stop_check)
    else:
        tx, ty = get_cursor_pos()

    btn = button.lower().strip()
    if btn == "right":
        down, up = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
    elif btn == "middle":
        down, up = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
    else:
        down, up = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP

    count = max(1, min(3, int(clicks)))
    for i in range(count):
        if stop_check and stop_check():
            raise StoppedByUserError("STOPPED_BY_USER")
        _send_inputs([_mouse_flag_input(down), _mouse_flag_input(up)])
        if i + 1 < count:
            time.sleep(0.06)
    return tx, ty


def drag(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    button: str = "left",
    duration: float = 0.35,
    stop_check: Optional[Callable[[], bool]] = None,
) -> dict:
    """Press mouse button at (x1, y1), smoothly move to (x2, y2), and release."""
    btn = button.lower().strip()
    if btn == "right":
        down, up = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
    elif btn == "middle":
        down, up = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
    else:
        down, up = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP

    sx, sy = move_mouse(x1, y1, duration=0.18, stop_check=stop_check)
    _send_inputs([_mouse_flag_input(down)])
    try:
        time.sleep(0.05)
        ex, ey = move_mouse(x2, y2, duration=duration, stop_check=stop_check)
        time.sleep(0.05)
    finally:
        _send_inputs([_mouse_flag_input(up)])
    return {"from": [sx, sy], "to": [ex, ey]}


def scroll(
    amount: int,
    x: Optional[int] = None,
    y: Optional[int] = None,
    stop_check: Optional[Callable[[], bool]] = None,
) -> tuple[int, int]:
    """Scroll vertically by wheel notches (positive = up, negative = down)."""
    if x is not None and y is not None:
        tx, ty = move_mouse(x, y, duration=0.15, stop_check=stop_check)
    else:
        tx, ty = get_cursor_pos()

    if stop_check and stop_check():
        raise StoppedByUserError("STOPPED_BY_USER")

    delta = int(amount) * WHEEL_DELTA
    # Pack signed delta into unsigned DWORD for Win32 mouseData
    _send_inputs([_mouse_flag_input(MOUSEEVENTF_WHEEL, mouse_data=delta & 0xFFFFFFFF)])
    return tx, ty


# Virtual-key code table
VK_MAP: dict[str, int] = {
    "ctrl": 0x11,
    "control": 0x11,
    "lctrl": 0xA2,
    "rctrl": 0xA3,
    "shift": 0x10,
    "lshift": 0xA0,
    "rshift": 0xA1,
    "alt": 0x12,
    "menu": 0x12,
    "lalt": 0xA4,
    "ralt": 0xA5,
    "win": 0x5B,
    "lwin": 0x5B,
    "rwin": 0x5C,
    "super": 0x5B,
    "cmd": 0x5B,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
    "bs": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "insert": 0x2D,
    "ins": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pgup": 0x21,
    "pageup": 0x21,
    "page_up": 0x21,
    "pgdn": 0x22,
    "pagedown": 0x22,
    "page_down": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "capslock": 0x14,
    "numlock": 0x90,
    "printscreen": 0x2C,
    "prtsc": 0x2C,
    "plus": 0xBB,
    "equal": 0xBB,
    "=": 0xBB,
    "minus": 0xBD,
    "-": 0xBD,
    "comma": 0xBC,
    ",": 0xBC,
    "period": 0xBE,
    ".": 0xBE,
    "slash": 0xBF,
    "/": 0xBF,
    "semicolon": 0xBA,
    ";": 0xBA,
    "quote": 0xDE,
    "'": 0xDE,
    "backtick": 0xC0,
    "`": 0xC0,
    "lbracket": 0xDB,
    "[": 0xDB,
    "rbracket": 0xDD,
    "]": 0xDD,
    "backslash": 0xDC,
    "\\": 0xDC,
    "volume_mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
    "media_next": 0xB0,
    "media_prev": 0xB1,
    "media_stop": 0xB2,
    "media_play_pause": 0xB3,
}

for _i in range(1, 13):
    VK_MAP[f"f{_i}"] = 0x6F + _i

for _ch in "abcdefghijklmnopqrstuvwxyz":
    VK_MAP[_ch] = ord(_ch.upper())

for _ch in "0123456789":
    VK_MAP[_ch] = ord(_ch)

EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
    0x2D, 0x2E, 0x5B, 0x5C, 0xA3, 0xA5, 0x2C,
}


def _vk_input(vk: int, key_up: bool = False) -> INPUT:
    flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
    if key_up:
        flags |= KEYEVENTF_KEYUP
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def _unicode_char_inputs(code_unit: int) -> list[INPUT]:
    down = INPUT()
    down.type = INPUT_KEYBOARD
    down.ki = KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)
    up = INPUT()
    up.type = INPUT_KEYBOARD
    up.ki = KEYBDINPUT(
        wVk=0,
        wScan=code_unit,
        dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
        time=0,
        dwExtraInfo=0,
    )
    return [down, up]


def type_text(
    text: str,
    interval: float = 0.0,
    stop_check: Optional[Callable[[], bool]] = None,
) -> int:
    """Type arbitrary Unicode text (including Cyrillic/emoji) independent of keyboard layout."""
    sent = 0
    for ch in text:
        if stop_check and stop_check():
            raise StoppedByUserError("STOPPED_BY_USER")

        if ch == "\r":
            continue
        elif ch == "\n":
            _send_inputs([_vk_input(0x0D, False), _vk_input(0x0D, True)])
        elif ch == "\t":
            _send_inputs([_vk_input(0x09, False), _vk_input(0x09, True)])
        else:
            raw = ch.encode("utf-16-le")
            units = [int.from_bytes(raw[i : i + 2], "little") for i in range(0, len(raw), 2)]
            batch: list[INPUT] = []
            for unit in units:
                batch.extend(_unicode_char_inputs(unit))
            _send_inputs(batch)
        sent += 1
        if interval > 0:
            time.sleep(interval)
    return sent


def hotkey(keys: list[str] | str, stop_check: Optional[Callable[[], bool]] = None) -> list[str]:
    """Press and release a key combination like ['ctrl', 'shift', 'esc'] or 'ctrl+l'."""
    if stop_check and stop_check():
        raise StoppedByUserError("STOPPED_BY_USER")

    if isinstance(keys, str):
        parsed = [k.strip().lower() for k in keys.replace("-", "+").split("+") if k.strip()]
    else:
        parsed = [str(k).strip().lower() for k in keys if str(k).strip()]

    if not parsed:
        raise ValueError("Empty hotkey")

    vks: list[int] = []
    for name in parsed:
        if name not in VK_MAP:
            raise ValueError(f"Unknown key name: {name!r}")
        vks.append(VK_MAP[name])

    press_seq = [_vk_input(vk, False) for vk in vks]
    release_seq = [_vk_input(vk, True) for vk in reversed(vks)]
    _send_inputs(press_seq)
    time.sleep(0.04)
    _send_inputs(release_seq)
    return parsed


def _get_window_title(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


def get_active_window() -> str:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    return _get_window_title(hwnd)


def get_window_rect(hwnd: int) -> Optional[tuple[int, int, int, int]]:
    """Return extended DWM bounds (fallback to GetWindowRect) as (left, top, right, bottom)."""
    rect = RECT()
    if dwmapi is not None:
        try:
            # DWMWA_EXTENDED_FRAME_BOUNDS = 9
            res = dwmapi.DwmGetWindowAttribute(
                wintypes.HWND(hwnd),
                ctypes.c_uint(9),
                ctypes.byref(rect),
                ctypes.sizeof(rect),
            )
            if res == 0 and rect.right > rect.left and rect.bottom > rect.top:
                return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
        except Exception:
            pass
    try:
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        if user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
            if rect.right > rect.left and rect.bottom > rect.top:
                return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    except Exception:
        pass
    return None


def find_window_rect(title_substr: str) -> Optional[tuple[int, int, int, int]]:
    """Find first visible non-minimized window matching title_substr (case-insensitive) and return its rect."""
    needle = (title_substr or "").strip().lower()
    if not needle:
        return None

    matched: list[tuple[int, int, int, int]] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        if user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
            title = _get_window_title(hwnd)
            if title and needle in title.lower():
                r = get_window_rect(hwnd)
                if r:
                    matched.append(r)
                    return False
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return matched[0] if matched else None


def list_windows(limit: int = 15) -> list[str]:
    titles: list[str] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        if user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
            title = _get_window_title(hwnd)
            if title and title not in ("Program Manager", "Windows Input Experience"):
                titles.append(title)
                if len(titles) >= limit:
                    return False
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return titles


def take_screenshot(
    save_path: str,
    quality: int = 85,
    crop_rect: Optional[tuple[int, int, int, int]] = None,
) -> dict:
    """Capture the primary screen (or cropped window rect for Private Mode) as JPEG."""
    os.makedirs(os.path.dirname(save_path), exist_ok=True)
    img = ImageGrab.grab(all_screens=False)
    if img.mode != "RGB":
        img = img.convert("RGB")
    full_w, full_h = img.size

    offset_x, offset_y = 0, 0
    if crop_rect is not None:
        l, t, r, b = crop_rect
        l = max(0, min(full_w - 1, l))
        t = max(0, min(full_h - 1, t))
        r = max(l + 1, min(full_w, r))
        b = max(t + 1, min(full_h, b))
        img = img.crop((l, t, r, b))
        offset_x, offset_y = l, t

    img.save(save_path, format="JPEG", quality=quality)
    w, h = img.size
    return {
        "path": os.path.abspath(save_path),
        "width": w,
        "height": h,
        "offset_x": offset_x,
        "offset_y": offset_y,
        "active_window": get_active_window(),
        "windows": list_windows(15),
    }


def is_key_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def set_window_exclude_from_capture(hwnd: int) -> bool:
    """Exclude window from screenshots (WDA_EXCLUDEFROMCAPTURE = 0x11)."""
    try:
        user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
        return bool(user32.SetWindowDisplayAffinity(hwnd, 0x00000011))
    except Exception:
        return False


def set_window_rounded_corners(hwnd: int) -> bool:
    """Enable Windows 11 rounded corners via DWM attribute."""
    if dwmapi is None:
        return False
    try:
        val = ctypes.c_int(2)  # DWMWCP_ROUND
        res = dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            ctypes.c_uint(33),  # DWMWA_WINDOW_CORNER_PREFERENCE
            ctypes.byref(val),
            ctypes.sizeof(val),
        )
        return res == 0
    except Exception:
        return False


# --- Instant native window focus, app launch, and direct URL opening ---

APP_WINDOW_ALIASES: dict[str, list[str]] = {
    "firefox": ["Mozilla Firefox", "Firefox"],
    "chrome": ["Google Chrome", "Chrome"],
    "edge": ["Microsoft Edge", "Edge"],
    "discord": ["Discord"],
    "telegram": ["Telegram"],
    "spotify": ["Spotify"],
    "steam": ["Steam"],
    "chatgpt": ["ChatGPT"],
    "vscode": ["Visual Studio Code"],
    "notepad": ["Блокнот", "Notepad"],
    "calc": ["Калькулятор", "Calculator"],
    "explorer": ["Проводник", "File Explorer"],
    "settings": ["Параметры", "Settings"],
    "blender": ["Blender"],
}

APP_EXECUTABLES: dict[str, list[str]] = {
    "firefox": [
        r"C:\Program Files\Mozilla Firefox\firefox.exe",
        r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
        "firefox.exe",
    ],
    "chrome": [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        "chrome.exe",
    ],
    "edge": [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        "msedge.exe",
    ],
    "discord": [
        os.path.expandvars(r"%LOCALAPPDATA%\Discord\Update.exe"),
    ],
    "telegram": [
        os.path.expandvars(r"%APPDATA%\Telegram Desktop\Telegram.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Telegram Desktop\Telegram.exe"),
    ],
    "spotify": [
        os.path.expandvars(r"%APPDATA%\Spotify\Spotify.exe"),
        "spotify.exe",
    ],
    "steam": [
        r"C:\Program Files (x86)\Steam\steam.exe",
        r"C:\Program Files\Steam\steam.exe",
    ],
    "vscode": [
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe"),
        r"C:\Program Files\Microsoft VS Code\Code.exe",
        "code.cmd",
    ],
    "notepad": ["notepad.exe"],
    "calc": ["calc.exe"],
    "explorer": ["explorer.exe"],
    "paint": ["mspaint.exe"],
    "cmd": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "taskmgr": ["taskmgr.exe"],
}


def _find_reg_app_path(exe_name: str) -> Optional[str]:
    subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, subkey) as key:
                val, _ = winreg.QueryValueEx(key, "")
                val = str(val).strip().strip('"')
                if val and os.path.exists(val):
                    return val
        except OSError:
            continue
    return None


def find_app_executable(app_name: str) -> Optional[str]:
    key = (app_name or "").strip().lower()
    cands = APP_EXECUTABLES.get(key, [key if key.endswith(".exe") else f"{key}.exe"])
    for cand in cands:
        if os.path.isabs(cand):
            if os.path.exists(cand):
                return cand
        else:
            found = shutil.which(cand)
            if found:
                return found
            reg_found = _find_reg_app_path(cand)
            if reg_found:
                return reg_found
    return None


def focus_window(query: str) -> Optional[str]:
    """Bring an already-open window matching query (or alias) to the foreground in ~5ms."""
    raw = (query or "").strip().lower()
    if not raw:
        return None
    needles = [n.lower() for n in APP_WINDOW_ALIASES.get(raw, [raw])]
    matched: list[tuple[int, str]] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        if user32.IsWindowVisible(hwnd):
            title = _get_window_title(hwnd)
            if title and "antigravity skydive" not in title.lower():
                low = title.lower()
                if any(n in low for n in needles):
                    matched.append((int(hwnd), title))
                    return False
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    if not matched:
        return None

    hwnd, title = matched[0]
    try:
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.BringWindowToTop.restype = wintypes.BOOL
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        user32.AttachThreadInput.restype = wintypes.BOOL

        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        fg = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
        attached_fg = False
        attached_tgt = False
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if tgt_tid and tgt_tid != cur_tid:
            attached_tgt = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached_tgt:
                user32.AttachThreadInput(cur_tid, tgt_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
    except Exception:
        try:
            user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
    return title


def open_url(url: str, browser: str = "") -> dict:
    """Open URL directly in the specified browser (or default browser) without touching Start menu."""
    clean_url = (url or "").strip()
    if not clean_url:
        raise ValueError("Empty URL")
    if "://" not in clean_url:
        clean_url = "https://" + clean_url

    bkey = (browser or "").strip().lower()
    if bkey:
        exe = find_app_executable(bkey)
        if exe:
            subprocess.Popen([exe, clean_url], close_fds=True)
            time.sleep(0.12)
            focus_window(bkey)
            return {"ok": True, "url": clean_url, "browser": bkey, "exe": exe}

    os.startfile(clean_url)  # type: ignore[attr-defined]
    return {"ok": True, "url": clean_url, "browser": "default"}


def launch_app(app_name: str, url: str = "") -> dict:
    """Focus already-open app instantly, or launch it directly (or open URL in browser if url is supplied)."""
    key = (app_name or "").strip().lower()
    if not key:
        raise ValueError("Empty app name")

    if url:
        return open_url(url, browser=key)

    if key == "settings":
        os.startfile("ms-settings:")  # type: ignore[attr-defined]
        return {"ok": True, "app": "settings", "action": "launched"}

    focused = focus_window(key)
    if focused:
        return {"ok": True, "app": key, "action": "focused", "window": focused}

    exe = find_app_executable(key)
    if exe:
        if key == "discord" and exe.lower().endswith("update.exe"):
            subprocess.Popen([exe, "--processStart", "Discord.exe"], close_fds=True)
        else:
            subprocess.Popen([exe], close_fds=True)
        return {"ok": True, "app": key, "action": "launched", "exe": exe}

    os.startfile(app_name)  # type: ignore[attr-defined]
    return {"ok": True, "app": key, "action": "shell_start"}
