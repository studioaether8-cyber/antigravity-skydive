"""Pixel-faithful PySide6 (Qt6) UI, animations, overlays, tray icon, and Settings for Antigravity Skydive v2."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import os
import queue
import threading
import time
from typing import Any, Callable, Optional

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QPushButton,
    QPlainTextEdit,
    QSizePolicy,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

import voice_input
import win32_input

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# Win32 window style constants
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

# Hotkey constants
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
VK_SPACE = 0x20
VK_ESCAPE = 0x1B
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

# ChatGPT Skydive exact palette
GLASS_TOP = QColor(52, 52, 56, 238)
GLASS_BOT = QColor(38, 38, 41, 234)
GLASS_SUB_TOP = QColor(46, 46, 50, 240)
GLASS_SUB_BOT = QColor(34, 34, 38, 236)
RIM_COLOR = QColor(255, 255, 255, 38)
RIM_SUB_COLOR = QColor(255, 255, 255, 32)
PLACEHOLDER_COLOR = QColor(190, 190, 196)
TEXT_LIGHT = QColor(245, 245, 247)
TEXT_MUTED = QColor(168, 168, 176)
SKY_BLUE = QColor("#9AC4F8")
SKY_BLUE_HOVER = QColor("#B2D2FA")
SKY_BLUE_PRESSED = QColor("#82B4F5")
SKY_TEXT_DARK = QColor("#11151C")
GLOW_CYAN = QColor("#38BDF8")
GLOW_INDIGO = QColor("#6366F1")

UI_FONT_FAMILY = "Segoe UI Variable Text"


def _make_font(px: float, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont(UI_FONT_FAMILY)
    if not f.exactMatch():
        f = QFont("Segoe UI")
    f.setPixelSize(int(round(px)))
    f.setWeight(weight)
    return f


def _apply_click_through(hwnd: int) -> None:
    try:
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            get_long = user32.GetWindowLongPtrW
            set_long = user32.SetWindowLongPtrW
            get_long.argtypes = [wintypes.HWND, ctypes.c_int]
            get_long.restype = ctypes.c_ssize_t
            set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
            set_long.restype = ctypes.c_ssize_t
        else:
            get_long = user32.GetWindowLongW
            set_long = user32.SetWindowLongW
        style = get_long(hwnd, GWL_EXSTYLE)
        new_style = style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        set_long(hwnd, GWL_EXSTYLE, new_style)
    except Exception:
        pass


def create_skydive_tray_icon(size: int = 64) -> QIcon:
    """Render scalloped cloud-badge with cursor arrow inside matching ChatGPT Skydive icon."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    cx, cy = size / 2.0, size / 2.0
    # Soft scalloped circle (8 lobes)
    path = QPainterPath()
    lobes = 8
    steps = 120
    base_r = size * 0.37
    amp = size * 0.045
    for i in range(steps + 1):
        ang = (2.0 * math.pi * i) / steps
        r = base_r + amp * math.cos(lobes * ang)
        x = cx + r * math.cos(ang)
        y = cy + r * math.sin(ang)
        if i == 0:
            path.moveTo(x, y)
        else:
            path.lineTo(x, y)
    path.closeSubpath()

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#8E8E95"))
    p.drawPath(path)

    # Crisp dark cursor triangle arrow in center
    arrow = QPainterPath()
    arrow.moveTo(cx - size * 0.09, cy - size * 0.13)
    arrow.lineTo(cx + size * 0.14, cy - size * 0.01)
    arrow.lineTo(cx + size * 0.01, cy + size * 0.03)
    arrow.lineTo(cx - size * 0.04, cy + size * 0.15)
    arrow.closeSubpath()

    p.setBrush(QColor("#1A1A1D"))
    p.drawPath(arrow)
    p.end()
    return QIcon(pm)


class HotkeyListener:
    """Global Win32 hotkey listener trying Ctrl+Shift+Space with automatic fallbacks."""

    CANDIDATES = [
        ("Ctrl + Shift + Space", MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_SPACE),
        ("Ctrl + Alt + Space", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_SPACE),
        ("Alt + Shift + Space", MOD_ALT | MOD_SHIFT | MOD_NOREPEAT, VK_SPACE),
    ]

    def __init__(self, on_trigger: Callable[[], None], on_bound: Callable[[str], None]) -> None:
        self._on_trigger = on_trigger
        self._on_bound = on_bound
        self._stop = threading.Event()
        self._thread_id: Optional[int] = None
        self._thread = threading.Thread(target=self._run, daemon=True, name="SkydiveHotkey")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread_id:
            try:
                user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass

    def _run(self) -> None:
        self._thread_id = int(kernel32.GetCurrentThreadId())
        bound_label = ""
        for label, mods, vk in self.CANDIDATES:
            if user32.RegisterHotKey(None, 1, mods, vk):
                bound_label = label
                break

        if not bound_label:
            self._on_bound("Без хоткея")
            return

        self._on_bound(bound_label)
        msg = wintypes.MSG()
        while not self._stop.is_set():
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                break
            if msg.message == WM_HOTKEY and msg.wParam == 1:
                self._on_trigger()
        try:
            user32.UnregisterHotKey(None, 1)
        except Exception:
            pass


class DoubleEscWatcher:
    """Monitors global Escape presses (two presses within 0.9s stops the active task)."""

    def __init__(self, is_running: Callable[[], bool], on_kill: Callable[[], None]) -> None:
        self._is_running = is_running
        self._on_kill = on_kill
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="SkydiveEscWatch")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        was_down = False
        last_press = 0.0
        while not self._stop.is_set():
            down = win32_input.is_key_down(VK_ESCAPE)
            if down and not was_down:
                now = time.time()
                if self._is_running() and (now - last_press) <= 0.9:
                    last_press = 0.0
                    self._on_kill()
                else:
                    last_press = now
            was_down = down
            time.sleep(0.025)


# --- Custom crisp vector buttons ---

class MicButton(QPushButton):
    """Outline microphone icon (idle) that morphs into a live 5-bar waveform while listening."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(32, 32)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Голосовой ввод (Ctrl+D)")
        self.setFlat(True)
        self._hovered = False
        self._listening = False
        self._level = 0.0
        self._phase = 0.0

    def set_listening(self, listening: bool) -> None:
        self._listening = listening
        self.update()

    def set_level(self, level: float, phase: float) -> None:
        self._level = max(0.0, min(1.0, level))
        self._phase = phase
        if self._listening:
            self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if self._hovered or self._listening:
            bg = QColor(154, 196, 248, 36) if self._listening else QColor(255, 255, 255, 24)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawEllipse(self.rect())

        cx, cy = self.width() / 2.0, self.height() / 2.0

        if self._listening:
            # Animated 5-bar live voice waveform
            bar_w = 2.4
            gap = 2.4
            total_w = 5 * bar_w + 4 * gap
            x0 = cx - total_w / 2.0
            for i in range(5):
                wave_mod = 0.55 + 0.45 * math.sin(self._phase * 6.0 + i * 1.15)
                shape = (0.55, 0.9, 1.0, 0.85, 0.55)[i]
                h = max(4.0, (4.5 + 14.0 * max(0.18, self._level) * wave_mod * shape))
                col = SKY_BLUE if i % 2 == 1 else QColor("#FFFFFF")
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(col)
                p.drawRoundedRect(QRectF(x0 + i * (bar_w + gap), cy - h / 2.0, bar_w, h), bar_w / 2, bar_w / 2)
            p.end()
            return

        # Minimalist outline microphone matching media_1797803638544_fd2fc251.png
        stroke = QColor("#FFFFFF") if self._hovered else QColor("#C9C9CF")
        pen = QPen(stroke, 1.55, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)

        # Rounded capsule head
        p.drawRoundedRect(QRectF(cx - 3.3, cy - 8.2, 6.6, 10.6), 3.3, 3.3)

        # U-shaped cradle around lower half
        cradle = QRectF(cx - 6.0, cy - 4.8, 12.0, 10.2)
        p.drawArc(cradle, 180 * 16, 180 * 16)

        # Vertical stem + small flat base
        p.drawLine(QPointF(cx, cy + 5.4), QPointF(cx, cy + 8.3))
        p.drawLine(QPointF(cx - 3.2, cy + 8.3), QPointF(cx + 3.2, cy + 8.3))
        p.end()


class SendArrowButton(QPushButton):
    """Sleek white circular submit button with upward arrow (appears while typing)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(28, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Отправить (Enter)")
        self.setFlat(True)
        self._hovered = False

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FFFFFF") if self._hovered else QColor("#EDEDEF"))
        p.drawEllipse(self.rect())

        cx, cy = self.width() / 2.0, self.height() / 2.0
        pen = QPen(QColor("#18181B"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.drawLine(QPointF(cx, cy + 5.2), QPointF(cx, cy - 5.2))
        p.drawLine(QPointF(cx - 4.5, cy - 0.8), QPointF(cx, cy - 5.2))
        p.drawLine(QPointF(cx + 4.5, cy - 0.8), QPointF(cx, cy - 5.2))
        p.end()


class CloseIconButton(QPushButton):
    """Crisp minimalist vector × button for the sub-pill."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(22, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Скрыть / отменить")
        self.setFlat(True)
        self._hovered = False

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        col = QColor("#FFFFFF") if self._hovered else TEXT_MUTED
        pen = QPen(col, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        r = 4.2
        p.drawLine(QPointF(cx - r, cy - r), QPointF(cx + r, cy + r))
        p.drawLine(QPointF(cx + r, cy - r), QPointF(cx - r, cy + r))
        p.end()


class SkyActionPill(QPushButton):
    """Soft sky-blue capsule button matching the exact CTA pill in media_1797803638544_fd2fc251.png."""

    def __init__(self, text: str = "Control", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setFixedHeight(26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(_make_font(12.5, QFont.Weight.Medium))
        self.setFlat(True)
        self._hovered = False
        self._pressed = False
        self._update_width()

    def setText(self, text: str) -> None:  # noqa: N802
        super().setText(text)
        self._update_width()
        self.update()

    def _update_width(self) -> None:
        fm = QFontMetrics(self.font())
        w = max(54, fm.horizontalAdvance(self.text()) + 26)
        self.setFixedWidth(w)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        self._pressed = True
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._pressed:
            fill = SKY_BLUE_PRESSED
        elif self._hovered:
            fill = SKY_BLUE_HOVER
        else:
            fill = SKY_BLUE
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(self.rect()), 13.0, 13.0)

        p.setPen(SKY_TEXT_DARK)
        p.setFont(self.font())
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())
        p.end()


class MainPillWidget(QWidget):
    """356x48 frosted dark glass capsule with 'Control computer', send arrow, and mic waveform."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(356, 48)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(26)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(0, 0, 0, 145))
        self.setGraphicsEffect(shadow)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(21, 0, 9, 0)
        lay.setSpacing(6)

        self.entry = QLineEdit(self)
        self.entry.setFont(_make_font(14.5, QFont.Weight.Normal))
        self.entry.setPlaceholderText("Control computer")
        self.entry.setStyleSheet(
            """
            QLineEdit {
                background: transparent;
                border: none;
                color: #F5F5F7;
                selection-background-color: rgba(154, 196, 248, 0.35);
                selection-color: #FFFFFF;
                padding: 0px;
            }
            """
        )
        pal = self.entry.palette()
        pal.setColor(pal.ColorRole.PlaceholderText, PLACEHOLDER_COLOR)
        self.entry.setPalette(pal)
        lay.addWidget(self.entry, 1)

        self.send_btn = SendArrowButton(self)
        self.send_btn.hide()
        lay.addWidget(self.send_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.mic_btn = MicButton(self)
        lay.addWidget(self.mic_btn, 0, Qt.AlignmentFlag.AlignVCenter)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        r = rect.height() / 2.0

        grad = QLinearGradient(0, 0, 0, self.height())
        grad.setColorAt(0.0, GLASS_TOP)
        grad.setColorAt(1.0, GLASS_BOT)
        p.setBrush(grad)
        p.setPen(QPen(RIM_COLOR, 1.0))
        p.drawRoundedRect(rect, r, r)
        p.end()


class SubPillWidget(QWidget):
    """36px frosted dark capsule directly below the main pill: × | status text | sky-blue CTA pill."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(36)
        self.setMinimumWidth(220)
        self.setMaximumWidth(460)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(22)
        shadow.setOffset(0, 5)
        shadow.setColor(QColor(0, 0, 0, 140))
        self.setGraphicsEffect(shadow)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 5, 0)
        lay.setSpacing(8)

        self.close_btn = CloseIconButton(self)
        lay.addWidget(self.close_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.label = QLabel("Antigravity Skydive", self)
        self.label.setFont(_make_font(12.5, QFont.Weight.Medium))
        self.label.setStyleSheet("background: transparent; color: #F2F2F6;")
        self.label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        lay.addWidget(self.label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.action_btn = SkyActionPill("Control", self)
        lay.addWidget(self.action_btn, 0, Qt.AlignmentFlag.AlignVCenter)

    def configure(self, text: str, action_text: str) -> None:
        short = text if len(text) <= 44 else text[:41] + "…"
        self.label.setText(short)
        self.action_btn.setText(action_text)
        self.adjustSize()
        # Ensure crisp capsule width
        fm = QFontMetrics(self.label.font())
        needed = 10 + 22 + 8 + fm.horizontalAdvance(short) + 10 + self.action_btn.width() + 5
        self.setFixedWidth(max(200, min(460, needed)))
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        r = rect.height() / 2.0

        grad = QLinearGradient(0, 0, 0, self.height())
        grad.setColorAt(0.0, GLASS_SUB_TOP)
        grad.setColorAt(1.0, GLASS_SUB_BOT)
        p.setBrush(grad)
        p.setPen(QPen(RIM_SUB_COLOR, 1.0))
        p.drawRoundedRect(rect, r, r)
        p.end()


# --- Fullscreen 60fps Click-Through Overlay ---

class SkydiveOverlay(QWidget):
    """Anti-aliased click-through overlay: breathing screen halo, click ripples, boxes, circles, pointers."""

    def __init__(self) -> None:
        super().__init__(None)
        self.sw, self.sh = win32_input.get_screen_size()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setGeometry(0, 0, self.sw, self.sh)

        self._active = False
        self._private_rect: Optional[tuple[int, int, int, int]] = None
        self._phase = 0.0
        self._ripples: list[dict[str, Any]] = []
        self._annotations: list[dict[str, Any]] = []

    def _ensure_shown(self) -> None:
        if not self.isVisible():
            self.show()
            hwnd = int(self.winId())
            _apply_click_through(hwnd)
            win32_input.set_window_exclude_from_capture(hwnd)

    def _maybe_hide(self) -> None:
        if not self._active and not self._ripples and not self._annotations:
            self.hide()

    def set_active(self, active: bool, private_rect: Optional[list[int]] = None) -> None:
        self._active = active
        if private_rect and len(private_rect) == 4:
            self._private_rect = (int(private_rect[0]), int(private_rect[1]), int(private_rect[2]), int(private_rect[3]))
        elif not active:
            self._private_rect = None
        if active:
            self._ensure_shown()
        else:
            self._maybe_hide()
        self.update()

    def set_private_rect(self, private_rect: Optional[list[int]]) -> None:
        if private_rect and len(private_rect) == 4:
            self._private_rect = (int(private_rect[0]), int(private_rect[1]), int(private_rect[2]), int(private_rect[3]))
        else:
            self._private_rect = None
        self.update()

    def add_ripple(self, x: int, y: int, label: str = "") -> None:
        self._ensure_shown()
        self._ripples.append(
            {
                "x": x,
                "y": y,
                "label": label[:36],
                "started": time.time(),
                "duration": 1.0,
            }
        )
        self.update()

    def add_annotation(
        self,
        kind: str,
        x: int,
        y: int,
        w: int = 120,
        h: int = 60,
        label: str = "",
        duration: float = 4.0,
    ) -> None:
        self._ensure_shown()
        self._annotations.append(
            {
                "kind": kind,
                "x": x,
                "y": y,
                "w": max(20, w),
                "h": max(20, h),
                "label": label[:64],
                "started": time.time(),
                "expires": time.time() + max(0.6, min(20.0, duration)),
            }
        )
        self.update()

    def tick(self, dt: float) -> None:
        if not self.isVisible():
            return
        now = time.time()
        self._phase += dt
        self._ripples = [r for r in self._ripples if (now - r["started"]) < r["duration"]]
        self._annotations = [a for a in self._annotations if now < a["expires"]]
        if not self._active and not self._ripples and not self._annotations:
            self.hide()
            return
        self.update()

    def _draw_frosted_tag(self, p: QPainter, x: float, y: float, text: str) -> None:
        if not text:
            return
        p.setFont(_make_font(12.0, QFont.Weight.DemiBold))
        fm = QFontMetrics(p.font())
        tw = fm.horizontalAdvance(text) + 22
        th = 26
        tx = max(12.0, min(self.sw - tw - 12.0, x))
        ty = max(12.0, min(self.sh - th - 12.0, y))
        rect = QRectF(tx, ty, tw, th)
        p.setPen(QPen(QColor(154, 196, 248, 175), 1.0))
        p.setBrush(QColor(34, 34, 38, 232))
        p.drawRoundedRect(rect, 13.0, 13.0)
        p.setPen(QColor("#F5F5F7"))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        now = time.time()

        # 1. Soft breathing edge halo while active (full screen or locked Private Mode window)
        if self._active:
            pulse = 0.68 + 0.32 * math.sin(self._phase * 2.8)
            if self._private_rect:
                l, t, r, b = self._private_rect
                halo_rect = QRectF(l, t, r - l, b - t)
            else:
                halo_rect = QRectF(0, 0, self.sw, self.sh)

            # Layered translucent strokes simulating smooth inward glow
            layers = (
                (16, QColor(99, 102, 241, int(24 * pulse))),
                (10, QColor(56, 189, 248, int(42 * pulse))),
                (5, QColor(154, 196, 248, int(92 * pulse))),
                (2, QColor(154, 196, 248, int(205 * pulse))),
            )
            for width, color in layers:
                inset = width / 2.0
                rr = 10.0 if self._private_rect else 0.0
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(color, float(width)))
                p.drawRoundedRect(halo_rect.adjusted(inset, inset, -inset, -inset), rr, rr)

        # 2. Click ripples
        for r in self._ripples:
            t = max(0.0, min(1.0, (now - r["started"]) / r["duration"]))
            eased = 1.0 - (1.0 - t) ** 2.6
            alpha = int(230 * (1.0 - t))
            rad = 8.0 + 36.0 * eased
            x, y = float(r["x"]), float(r["y"])
            # Radial fill flash
            rg = QRadialGradient(x, y, rad)
            rg.setColorAt(0.0, QColor(154, 196, 248, int(90 * (1.0 - t))))
            rg.setColorAt(1.0, QColor(154, 196, 248, 0))
            p.setBrush(rg)
            p.setPen(QPen(QColor(154, 196, 248, alpha), max(1.2, 3.2 * (1.0 - t))))
            p.drawEllipse(QPointF(x, y), rad, rad)
            # Crisp inner dot
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, alpha))
            p.drawEllipse(QPointF(x, y), 4.0, 4.0)
            if r["label"] and t < 0.85:
                p.setOpacity(max(0.0, 1.0 - max(0.0, (t - 0.55) / 0.3)))
                self._draw_frosted_tag(p, x + 14, y - 34, r["label"])
                p.setOpacity(1.0)

        # 3. Guidance / highlight annotations (box, circle, pointer)
        for a in self._annotations:
            rem = a["expires"] - now
            fade_in = min(1.0, (now - a["started"]) / 0.18)
            fade_out = min(1.0, rem / 0.35)
            alpha = max(0.0, min(1.0, min(fade_in, fade_out)))
            p.setOpacity(alpha)

            kind = a["kind"]
            x, y, w, h = float(a["x"]), float(a["y"]), float(a["w"]), float(a["h"])
            label = a["label"]
            pulse = 0.5 + 0.5 * math.sin(self._phase * 5.0)

            if kind == "circle":
                rad = max(w, h) / 2.0 + 4.0 * pulse
                cx, cy = x, y
                p.setBrush(QColor(154, 196, 248, 22))
                p.setPen(QPen(QColor(99, 102, 241, 90), 6.0))
                p.drawEllipse(QPointF(cx, cy), rad + 2.0, rad + 2.0)
                p.setPen(QPen(SKY_BLUE, 2.5))
                p.drawEllipse(QPointF(cx, cy), rad, rad)
                self._draw_frosted_tag(p, cx - 50, cy - rad - 34, label)

            elif kind == "pointer":
                bounce = 7.0 * math.sin(self._phase * 5.5)
                tx, ty = x, y
                sx, sy = tx + 34 + bounce, ty + 34 + bounce
                # Target pulsing ring at tip
                p.setBrush(QColor(154, 196, 248, 60))
                p.setPen(QPen(SKY_BLUE, 2.0))
                p.drawEllipse(QPointF(tx, ty), 8.0 + 5.0 * pulse, 8.0 + 5.0 * pulse)
                p.setBrush(QColor("#FFFFFF"))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(tx, ty), 4.0, 4.0)
                # Sleek arrow shaft
                p.setPen(QPen(QColor("#11151C"), 5.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(tx + 5 + bounce * 0.3, ty + 5 + bounce * 0.3), QPointF(sx, sy))
                p.setPen(QPen(SKY_BLUE, 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(tx + 5 + bounce * 0.3, ty + 5 + bounce * 0.3), QPointF(sx, sy))
                # Tooltip card right beside tail
                self._draw_frosted_tag(p, sx + 8, sy - 10, label)

            else:  # "box"
                rect = QRectF(x, y, w, h)
                p.setBrush(QColor(154, 196, 248, 18))
                p.setPen(QPen(QColor(99, 102, 241, 80), 6.0))
                p.drawRoundedRect(rect.adjusted(-1, -1, 1, 1), 10.0, 10.0)
                p.setPen(QPen(SKY_BLUE, 2.2))
                p.drawRoundedRect(rect, 9.0, 9.0)
                self._draw_frosted_tag(p, x, y - 34, label)

            p.setOpacity(1.0)

        p.end()


# --- Floating 5-Second Answer Toast Card ---

class SkydiveToast(QWidget):
    """Sleek frosted floating answer card shown for 5s with a close × button and countdown bar."""

    def __init__(self) -> None:
        super().__init__(None)
        self.sw, self.sh = win32_input.get_screen_size()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._started = 0.0
        self._duration = 5.0
        self._progress = 1.0
        self._text = ""

        # Outer padding so drop shadow never clips
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 12, 20, 20)

        self._card = QWidget(self)
        self._card.setMinimumWidth(240)
        self._card.setMaximumWidth(420)
        self._card.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        shadow = QGraphicsDropShadowEffect(self._card)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(0, 0, 0, 155))
        self._card.setGraphicsEffect(shadow)

        row = QHBoxLayout(self._card)
        row.setContentsMargins(14, 11, 10, 13)
        row.setSpacing(10)

        self._dot = QLabel("●", self._card)
        self._dot.setFont(_make_font(10.0, QFont.Weight.Bold))
        self._dot.setStyleSheet("background: transparent; color: #9AC4F8;")
        row.addWidget(self._dot, 0, Qt.AlignmentFlag.AlignTop)

        self._label = QLabel("", self._card)
        self._label.setWordWrap(True)
        self._label.setFont(_make_font(13.5, QFont.Weight.Medium))
        self._label.setStyleSheet("background: transparent; color: #F5F5F7;")
        row.addWidget(self._label, 1, Qt.AlignmentFlag.AlignVCenter)

        self._close_btn = CloseIconButton(self._card)
        self._close_btn.clicked.connect(self.dismiss)
        row.addWidget(self._close_btn, 0, Qt.AlignmentFlag.AlignTop)

        # Install paint hook on card
        self._card.paintEvent = self._paint_card  # type: ignore[method-assign]
        outer.addWidget(self._card)

        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(180)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _paint_card(self, _event) -> None:
        p = QPainter(self._card)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self._card.width() - 1.0, self._card.height() - 1.0)
        grad = QLinearGradient(0, 0, 0, self._card.height())
        grad.setColorAt(0.0, GLASS_TOP)
        grad.setColorAt(1.0, GLASS_BOT)
        p.setBrush(grad)
        p.setPen(QPen(RIM_COLOR, 1.0))
        p.drawRoundedRect(rect, 17.0, 17.0)

        # Subtle thin countdown bar along bottom inside rounded capsule
        if self._progress > 0.0:
            clip = QPainterPath()
            clip.addRoundedRect(rect.adjusted(1, 1, -1, -1), 16.0, 16.0)
            p.setClipPath(clip)
            bar_w = (self._card.width() - 28.0) * max(0.0, min(1.0, self._progress))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(154, 196, 248, 190))
            p.drawRoundedRect(QRectF(14.0, self._card.height() - 4.0, bar_w, 2.5), 1.25, 1.25)
        p.end()

    def show_message(self, text: str, duration: float = 5.0) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        self._text = clean
        self._duration = max(1.0, min(20.0, float(duration)))
        self._started = time.time()
        self._progress = 1.0
        self._label.setText(clean)
        self._card.adjustSize()
        fm = QFontMetrics(self._label.font())
        est_w = min(380, max(240, fm.horizontalAdvance(clean) + 74))
        self._card.setFixedWidth(est_w)
        self.adjustSize()

        x = (self.sw - self.width()) // 2
        y = 148
        self.move(x, y)
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        win32_input.set_window_exclude_from_capture(int(self.winId()))

        self._fade.stop()
        try:
            self._fade.finished.disconnect()
        except Exception:
            pass
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()

    def dismiss(self) -> None:
        if not self.isVisible():
            return
        self._started = 0.0
        self._fade.stop()
        try:
            self._fade.finished.disconnect()
        except Exception:
            pass
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self._finish_hide)
        self._fade.start()

    def _finish_hide(self) -> None:
        try:
            self._fade.finished.disconnect(self._finish_hide)
        except Exception:
            pass
        if self.windowOpacity() <= 0.05:
            self.hide()

    def tick(self) -> None:
        if not self.isVisible() or self._started <= 0.0:
            return
        elapsed = time.time() - self._started
        if elapsed >= self._duration:
            self._progress = 0.0
            self.dismiss()
            return
        self._progress = max(0.0, 1.0 - (elapsed / self._duration))
        self._card.update()


# --- Settings Dialog matching dark ChatGPT Desktop aesthetic ---

class SkydiveSettingsDialog(QDialog):
    """Dark settings modal for Mode, Speed, Model, Voice/Mic, Private Mode, Instructions, and History."""

    def __init__(self, state: Any, on_replay_history: Callable[[], None], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.state = state
        self._on_replay_history = on_replay_history
        self.setWindowTitle("Antigravity Skydive — Настройки")
        self.setFixedSize(460, 728)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
        self.setStyleSheet(
            """
            QDialog { background: #1C1C1F; color: #F5F5F7; }
            QLabel { color: #D4D4DA; font-size: 12.5px; }
            QLabel#Heading { color: #FFFFFF; font-size: 15px; font-weight: 600; }
            QCheckBox { color: #E4E4E9; font-size: 12.5px; spacing: 8px; }
            QComboBox, QPlainTextEdit, QListWidget, QLineEdit {
                background: #27272B;
                border: 1px solid #3A3A40;
                border-radius: 10px;
                color: #F5F5F7;
                padding: 6px 10px;
                font-size: 12.5px;
            }
            QComboBox::drop-down { border: none; width: 22px; }
            QComboBox QAbstractItemView {
                background: #27272B;
                color: #F5F5F7;
                border: 1px solid #3A3A40;
                selection-background-color: #9AC4F8;
                selection-color: #11151C;
            }
            QPushButton {
                background: #2E2E33;
                color: #F5F5F7;
                border: 1px solid #3F3F46;
                border-radius: 14px;
                padding: 6px 14px;
                font-size: 12.5px;
                font-weight: 500;
            }
            QPushButton:hover { background: #3A3A40; }
            QPushButton#PrimaryBtn {
                background: #9AC4F8;
                color: #11151C;
                border: none;
                font-weight: 600;
            }
            QPushButton#PrimaryBtn:hover { background: #B2D2FA; }
            """
        )

        cfg = self.state.config.snapshot()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(8)

        head = QLabel("Skydive Settings", self)
        head.setObjectName("Heading")
        lay.addWidget(head)

        hk_lbl = QLabel(f"Хоткей: {self.state.active_hotkey}   •   Стоп: Esc × 2   •   Голос: Ctrl + D", self)
        hk_lbl.setStyleSheet("color: #9CA3AF; font-size: 11.5px;")
        lay.addWidget(hk_lbl)

        # Mode
        lay.addWidget(QLabel("Режим работы:", self))
        self.mode_combo = QComboBox(self)
        self.mode_combo.addItem("Control (полное управление ПК)", "action")
        self.mode_combo.addItem("Guide (только подсказки и стрелки)", "guidance")
        self.mode_combo.setCurrentIndex(1 if cfg["mode"] == "guidance" else 0)
        lay.addWidget(self.mode_combo)

        # Speed & Model row
        row = QHBoxLayout()
        row.setSpacing(10)
        col1 = QVBoxLayout()
        col1.addWidget(QLabel("Скорость:", self))
        self.speed_combo = QComboBox(self)
        self.speed_combo.addItem("Deliberate (плавно)", "deliberate")
        self.speed_combo.addItem("Balanced (обычная)", "balanced")
        self.speed_combo.addItem("Fast (макс. скорость)", "fast")
        self.speed_combo.setCurrentIndex({"deliberate": 0, "balanced": 1, "fast": 2}.get(cfg["speed"], 2))
        col1.addWidget(self.speed_combo)
        row.addLayout(col1)

        col2 = QVBoxLayout()
        col2.addWidget(QLabel("Модель:", self))
        self.model_combo = QComboBox(self)
        model_opts = [
            ("Gemini Helium Low (лучшая)", "gemini-helium-low"),
            ("Flash Lite (макс. скорость)", "flash_lite"),
            ("Gemini Hydrogen Low", "gemini-4-hydrogen-low"),
            ("Flash (стандарт)", "flash"),
            ("Pro (сложные задачи)", "pro"),
        ]
        for label, val in model_opts:
            self.model_combo.addItem(label, val)
        midx = next((i for i, (_l, v) in enumerate(model_opts) if v == cfg["model"]), 0)
        self.model_combo.setCurrentIndex(midx)
        col2.addWidget(self.model_combo)
        row.addLayout(col2)
        lay.addLayout(row)

        # Microphone picker
        lay.addWidget(QLabel("Микрофон:", self))
        self.mic_combo = QComboBox(self)
        self.mic_combo.addItem("Системный по умолчанию", "")
        mic_idx = 0
        for i, mname in enumerate(voice_input.list_input_devices(), start=1):
            self.mic_combo.addItem(mname[:52], mname)
            if cfg.get("mic_device") and cfg["mic_device"].lower() in mname.lower():
                mic_idx = i
        self.mic_combo.setCurrentIndex(mic_idx)
        lay.addWidget(self.mic_combo)

        # Voice Engine & Language row
        vrow = QHBoxLayout()
        vrow.setSpacing(10)
        vc1 = QVBoxLayout()
        vc1.addWidget(QLabel("Движок речи:", self))
        self.engine_combo = QComboBox(self)
        self.engine_combo.addItem("Auto (Whisper small + Google)", ("auto", "small"))
        self.engine_combo.addItem("Whisper small (точнее)", ("whisper", "small"))
        self.engine_combo.addItem("Whisper base (быстрее)", ("whisper", "base"))
        self.engine_combo.addItem("Google Speech", ("google", "small"))
        cur_pair = (cfg.get("voice_engine", "auto"), cfg.get("voice_model", "small"))
        eidx = {
            ("auto", "small"): 0,
            ("auto", "base"): 0,
            ("whisper", "small"): 1,
            ("whisper", "base"): 2,
            ("google", "small"): 3,
            ("google", "base"): 3,
        }.get(cur_pair, 0)
        self.engine_combo.setCurrentIndex(eidx)
        vc1.addWidget(self.engine_combo)
        vrow.addLayout(vc1)

        vc2 = QVBoxLayout()
        vc2.addWidget(QLabel("Язык голоса:", self))
        self.lang_combo = QComboBox(self)
        self.lang_combo.addItem("Русский (ru-RU)", "ru-RU")
        self.lang_combo.addItem("English (en-US)", "en-US")
        self.lang_combo.setCurrentIndex(1 if cfg["voice_lang"] == "en-US" else 0)
        vc2.addWidget(self.lang_combo)
        vrow.addLayout(vc2)
        lay.addLayout(vrow)

        self.auto_send_chk = QCheckBox("Автоотправка после распознавания (через 0.8 сек, можно отменить ×)", self)
        self.auto_send_chk.setChecked(bool(cfg.get("voice_auto_send", True)))
        lay.addWidget(self.auto_send_chk)

        # Private Mode window picker
        lay.addWidget(QLabel("Private Mode (ограничить одним окном):", self))
        pw_row = QHBoxLayout()
        self.private_combo = QComboBox(self)
        pw_row.addWidget(self.private_combo, 1)
        btn_refresh = QPushButton("↻", self)
        btn_refresh.setFixedWidth(36)
        btn_refresh.clicked.connect(lambda: self._populate_windows(self.private_combo.currentData() or ""))
        pw_row.addWidget(btn_refresh)
        lay.addLayout(pw_row)
        self._populate_windows(cfg["private_window"])

        # Custom instructions
        lay.addWidget(QLabel("Пользовательские инструкции:", self))
        self.custom_edit = QPlainTextEdit(self)
        self.custom_edit.setFixedHeight(52)
        self.custom_edit.setPlaceholderText("Например: всегда используй Firefox, отвечай максимально коротко...")
        self.custom_edit.setPlainText(cfg["custom_instructions"])
        lay.addWidget(self.custom_edit)

        # Optional standalone Gemini API Key (for friends running without Antigravity)
        lay.addWidget(QLabel("Gemini API Key (опционально, если без Antigravity):", self))
        self.api_key_edit = QLineEdit(self)
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText("AIza... (быстрые команды работают и без ключа)")
        self.api_key_edit.setText(str(cfg.get("gemini_api_key", "") or ""))
        lay.addWidget(self.api_key_edit)

        # Step history
        h_row = QHBoxLayout()
        h_row.addWidget(QLabel("История последних шагов:", self))
        btn_replay = QPushButton("Повторить подсветки", self)
        btn_replay.clicked.connect(self._on_replay_history)
        h_row.addWidget(btn_replay)
        lay.addLayout(h_row)

        self.hist_list = QListWidget(self)
        self.hist_list.setFixedHeight(74)
        hist = self.state.get_history()
        if not hist:
            self.hist_list.addItem("Пока пусто")
        else:
            for item in hist[-15:]:
                pos = f" ({item['x']},{item['y']})" if item.get("x") is not None else ""
                self.hist_list.addItem(f"#{item['step']} [{item['time']}] {item['action']}{pos} {item['label']}")
        lay.addWidget(self.hist_list)

        # Buttons
        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_cancel = QPushButton("Отмена", self)
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_cancel)
        btn_save = QPushButton("Сохранить", self)
        btn_save.setObjectName("PrimaryBtn")
        btn_save.clicked.connect(self._save)
        btns.addWidget(btn_save)
        lay.addLayout(btns)

    def _populate_windows(self, selected: str) -> None:
        self.private_combo.clear()
        self.private_combo.addItem("Весь экран (обычный режим)", "")
        idx = 0
        for i, title in enumerate(win32_input.list_windows(20), start=1):
            if "Antigravity Skydive" in title:
                continue
            self.private_combo.addItem(title[:48], title)
            if selected and selected.lower() in title.lower():
                idx = i
        self.private_combo.setCurrentIndex(idx)

    def _save(self) -> None:
        eng, vmod = self.engine_combo.currentData()
        self.state.config.update(
            {
                "mode": self.mode_combo.currentData(),
                "speed": self.speed_combo.currentData(),
                "model": self.model_combo.currentData(),
                "voice_lang": self.lang_combo.currentData(),
                "voice_engine": eng,
                "voice_model": vmod,
                "mic_device": self.mic_combo.currentData() or "",
                "voice_auto_send": bool(self.auto_send_chk.isChecked()),
                "private_window": self.private_combo.currentData() or "",
                "custom_instructions": self.custom_edit.toPlainText().strip(),
                "gemini_api_key": self.api_key_edit.text().strip(),
            }
        )
        self.state.emit("config_changed", config=self.state.config.snapshot())
        self.accept()


# --- Main Floating Skydive Window (Top Main Pill + Lower Sub-Pill) ---

class SkydiveBar(QWidget):
    """Floating ChatGPT Skydive capsule replica powered by Antigravity."""

    MARGIN_X = 28
    MARGIN_TOP = 18
    MARGIN_BOT = 28

    def __init__(
        self,
        state: Any,
        on_submit: Callable[[str, str], None],
        on_stop: Callable[[], None],
        on_voice_toggle: Callable[[], None],
        on_voice_send: Callable[[], None],
        on_voice_cancel: Callable[[], None],
        on_quit: Callable[[], None],
        start_visible: bool = True,
        enable_system_hooks: bool = True,
    ) -> None:
        super().__init__(None)
        self.state_obj = state
        self._on_submit = on_submit
        self._on_stop = on_stop
        self._on_voice_toggle = on_voice_toggle
        self._on_voice_send = on_voice_send
        self._on_voice_cancel = on_voice_cancel
        self._on_quit = on_quit

        self._queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._drag_offset: Optional[QPoint] = None
        self._sub_mode = "ready"  # "ready" | "running" | "voice" | "confirm" | "finished" | "stopped" | "hidden"
        self._voice_active = False
        self._voice_level = 0.0
        self._voice_pending_deadline = 0.0
        self._voice_pending_text = ""
        self._programmatic_text_set = False
        self._last_from_voice = False
        self._anim_phase = 0.0
        self._last_tick = time.time()
        self._exclude_from_capture = True
        self._settings_dlg: Optional[SkydiveSettingsDialog] = None

        self.sw, self.sh = win32_input.get_screen_size()
        self.setWindowTitle("Antigravity Skydive")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(self.MARGIN_X, self.MARGIN_TOP, self.MARGIN_X, self.MARGIN_BOT)
        outer.setSpacing(8)
        outer.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)

        self.main_pill = MainPillWidget(self)
        outer.addWidget(self.main_pill, 0, Qt.AlignmentFlag.AlignHCenter)

        self.sub_pill = SubPillWidget(self)
        outer.addWidget(self.sub_pill, 0, Qt.AlignmentFlag.AlignHCenter)

        # Wire controls
        self.main_pill.entry.textChanged.connect(self._on_text_changed)
        self.main_pill.entry.returnPressed.connect(self._submit)
        self.main_pill.send_btn.clicked.connect(self._submit)
        self.main_pill.mic_btn.clicked.connect(self._on_voice_toggle)
        self.sub_pill.close_btn.clicked.connect(self._on_sub_close)
        self.sub_pill.action_btn.clicked.connect(self._on_sub_action)

        # Shortcuts inside pill
        sc_voice = QShortcut(QKeySequence("Ctrl+D"), self)
        sc_voice.activated.connect(self._on_voice_toggle)
        sc_esc = QShortcut(QKeySequence("Escape"), self)
        sc_esc.activated.connect(self._on_escape_key)
        sc_settings = QShortcut(QKeySequence("Ctrl+,"), self)
        sc_settings.activated.connect(self.open_settings)

        # Smooth fade animation
        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_anim.setDuration(150)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        # Fullscreen overlay + 5-second answer toast
        self.overlay = SkydiveOverlay()
        self.toast = SkydiveToast()

        # Set default ready sub-pill state
        self._refresh_ready_subpill()
        self._reposition_top_center()

        # System tray & hooks
        self._hotkey: Optional[HotkeyListener] = None
        self._esc_watch: Optional[DoubleEscWatcher] = None
        self.tray: Optional[QSystemTrayIcon] = None

        if enable_system_hooks:
            self._setup_tray()
            self._hotkey = HotkeyListener(
                on_trigger=lambda: self.enqueue({"event": "toggle_bar"}),
                on_bound=lambda label: self.state_obj.set_hotkey(label),
            )
            self._hotkey.start()
            self._esc_watch = DoubleEscWatcher(
                is_running=lambda: bool(self.state_obj.running),
                on_kill=lambda: self.enqueue({"event": "kill_switch"}),
            )
            self._esc_watch.start()

            if start_visible:
                self.show_animated()

        # 60fps UI & overlay ticker
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(create_skydive_tray_icon(64), self)
        self.tray.setToolTip(f"Открыть Skydive ({self.state_obj.active_hotkey})")
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.setContextMenu(self._build_context_menu())
        self.tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._toggle_visibility()

    def _build_context_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setStyleSheet(
            """
            QMenu {
                background: #232327;
                color: #F2F2F6;
                border: 1px solid rgba(255,255,255,0.14);
                border-radius: 12px;
                padding: 6px;
                font-size: 12.5px;
            }
            QMenu::item {
                padding: 6px 18px 6px 12px;
                border-radius: 7px;
            }
            QMenu::item:selected {
                background: #9AC4F8;
                color: #11151C;
            }
            QMenu::separator {
                height: 1px;
                background: rgba(255,255,255,0.10);
                margin: 4px 8px;
            }
            """
        )
        cfg = self.state_obj.config.snapshot()

        # Mode submenu
        mode_menu = menu.addMenu("Режим")
        mg = QActionGroup(mode_menu)
        for label, val in (("Control (управление ПК)", "action"), ("Guide (только подсказки)", "guidance")):
            act = QAction(label, mode_menu, checkable=True, checked=(cfg["mode"] == val))
            act.triggered.connect(lambda _c, v=val: self._update_config(mode=v))
            mg.addAction(act)
            mode_menu.addAction(act)

        # Speed submenu
        speed_menu = menu.addMenu("Скорость")
        sg = QActionGroup(speed_menu)
        for label, val in (("Deliberate", "deliberate"), ("Balanced", "balanced"), ("Fast", "fast")):
            act = QAction(label, speed_menu, checkable=True, checked=(cfg["speed"] == val))
            act.triggered.connect(lambda _c, v=val: self._update_config(speed=v))
            sg.addAction(act)
            speed_menu.addAction(act)

        # Model submenu
        model_menu = menu.addMenu("Модель")
        modg = QActionGroup(model_menu)
        for label, val in (
            ("Gemini Helium Low (рекомендую)", "gemini-helium-low"),
            ("Flash Lite (макс. скорость)", "flash_lite"),
            ("Gemini Hydrogen Low", "gemini-4-hydrogen-low"),
            ("Flash (стандарт)", "flash"),
            ("Pro (сложные задачи)", "pro"),
        ):
            act = QAction(label, model_menu, checkable=True, checked=(cfg["model"] == val))
            act.triggered.connect(lambda _c, v=val: self._update_config(model=v))
            modg.addAction(act)
            model_menu.addAction(act)

        # Voice language
        lang_menu = menu.addMenu("Язык голоса")
        lg = QActionGroup(lang_menu)
        for label, val in (("Русский (ru-RU)", "ru-RU"), ("English (en-US)", "en-US")):
            act = QAction(label, lang_menu, checkable=True, checked=(cfg["voice_lang"] == val))
            act.triggered.connect(lambda _c, v=val: self._update_config(voice_lang=v))
            lg.addAction(act)
            lang_menu.addAction(act)

        menu.addSeparator()
        act_show_sub = QAction("Показать статус-бар", menu)
        act_show_sub.triggered.connect(self._show_ready_subpill)
        menu.addAction(act_show_sub)

        act_settings = QAction("Настройки Skydive...", menu)
        act_settings.triggered.connect(self.open_settings)
        menu.addAction(act_settings)

        act_reset = QAction("Сбросить позицию", menu)
        act_reset.triggered.connect(self._reposition_top_center)
        menu.addAction(act_reset)

        menu.addSeparator()
        act_quit = QAction("Выход", menu)
        act_quit.triggered.connect(self._handle_quit)
        menu.addAction(act_quit)
        return menu

    def contextMenuEvent(self, event) -> None:
        menu = self._build_context_menu()
        menu.exec(event.globalPos())

    def _update_config(self, **patch: Any) -> None:
        updated = self.state_obj.config.update(patch)
        self.enqueue({"event": "config_changed", "config": updated})

    def _reposition_top_center(self) -> None:
        self.adjustSize()
        x = (self.sw - self.width()) // 2
        y = 42 - self.MARGIN_TOP
        self.move(x, y)

    def _apply_capture_exclusion(self) -> None:
        if self._exclude_from_capture and self.isVisible():
            win32_input.set_window_exclude_from_capture(int(self.winId()))

    def show_animated(self) -> None:
        self.adjustSize()
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.main_pill.entry.setFocus()
        self._apply_capture_exclusion()
        self._fade_anim.stop()
        self._fade_anim.setStartValue(0.0)
        self._fade_anim.setEndValue(1.0)
        self._fade_anim.start()

    def hide_animated(self) -> None:
        self._fade_anim.stop()
        self._fade_anim.setStartValue(self.windowOpacity())
        self._fade_anim.setEndValue(0.0)
        try:
            self._fade_anim.finished.disconnect()
        except Exception:
            pass
        self._fade_anim.finished.connect(self._finish_hide)
        self._fade_anim.start()

    def _finish_hide(self) -> None:
        try:
            self._fade_anim.finished.disconnect(self._finish_hide)
        except Exception:
            pass
        if self.windowOpacity() <= 0.05:
            self.hide()

    def _toggle_visibility(self) -> None:
        if self.isVisible() and self.windowOpacity() > 0.2:
            self.hide_animated()
        else:
            self.show_animated()

    def enqueue(self, payload: dict[str, Any]) -> None:
        self._queue.put(payload)

    def _on_text_changed(self, text: str) -> None:
        has_text = bool(text.strip())
        self.main_pill.send_btn.setVisible(has_text)
        # If the user manually edits text during the voice auto-send countdown, cancel auto-send
        if not self._programmatic_text_set and self._voice_pending_deadline > 0.0:
            self._voice_pending_deadline = 0.0
            self._voice_pending_text = ""
            if self._sub_mode == "voice_preview":
                self._refresh_ready_subpill()

    def _submit(self, from_voice: bool = False) -> None:
        self._voice_pending_deadline = 0.0
        self._voice_pending_text = ""
        prompt = self.main_pill.entry.text().strip()
        if not prompt:
            return
        self._programmatic_text_set = True
        self.main_pill.entry.clear()
        self._programmatic_text_set = False
        model = str(self.state_obj.config.get("model", "flash"))
        try:
            self._on_submit(prompt, model, from_voice)
        except TypeError:
            self._on_submit(prompt, model)

    def _on_escape_key(self) -> None:
        if self._voice_active:
            self._on_voice_cancel()
            return
        if not self.state_obj.running:
            self.hide_animated()

    def _set_subpill(self, mode: str, text: str = "", action_text: str = "") -> None:
        self._sub_mode = mode
        if mode == "hidden":
            self.sub_pill.hide()
            self.adjustSize()
            return
        self.sub_pill.configure(text, action_text)
        self.sub_pill.show()
        self.adjustSize()

    def _refresh_ready_subpill(self) -> None:
        cfg = self.state_obj.config.snapshot()
        hk = self.state_obj.active_hotkey
        if cfg["private_window"]:
            text = f"Private · {cfg['private_window'][:20]}"
        else:
            text = f"Antigravity · {hk}"
        btn_label = "Guide" if cfg["mode"] == "guidance" else "Control"
        self._set_subpill("ready", text, btn_label)

    def _show_ready_subpill(self) -> None:
        self._refresh_ready_subpill()
        if not self.isVisible():
            self.show_animated()

    def _on_sub_close(self) -> None:
        if self._sub_mode == "confirm":
            self.state_obj.resolve_confirmation(False)
            self._set_subpill("running", "Действие отклонено", "Stop")
        elif self._sub_mode == "voice_preview":
            self._voice_pending_deadline = 0.0
            self._voice_pending_text = ""
            self._refresh_ready_subpill()
            self.main_pill.entry.setFocus()
        elif self._sub_mode == "voice":
            self._on_voice_cancel()
        elif self._sub_mode == "running":
            self._on_stop()
        else:
            self._set_subpill("hidden")

    def _on_sub_action(self) -> None:
        if self._sub_mode == "confirm":
            self.state_obj.resolve_confirmation(True)
            self._set_subpill("running", "Выполняю...", "Stop")
        elif self._sub_mode == "voice_preview":
            self._submit(from_voice=True)
        elif self._sub_mode == "voice":
            self._on_voice_send()
        elif self._sub_mode == "running":
            self._on_stop()
        elif self._sub_mode == "ready":
            # Clicking sky-blue pill toggles Control <-> Guide mode cleanly!
            cur = self.state_obj.config.get("mode", "action")
            nxt = "guidance" if cur == "action" else "action"
            self._update_config(mode=nxt)
        else:
            self._set_subpill("hidden")

    def open_settings(self) -> None:
        if self._settings_dlg is not None and self._settings_dlg.isVisible():
            self._settings_dlg.raise_()
            self._settings_dlg.activateWindow()
            return
        self._settings_dlg = SkydiveSettingsDialog(self.state_obj, self._replay_history_highlights, self)
        self._settings_dlg.exec()
        self._settings_dlg = None

    def _replay_history_highlights(self) -> None:
        for item in self.state_obj.get_history():
            if item.get("x") is not None and item.get("y") is not None:
                self.overlay.add_annotation(
                    "circle",
                    int(item["x"]),
                    int(item["y"]),
                    w=44,
                    h=44,
                    label=f"#{item['step']} {item['action']}",
                    duration=3.5,
                )

    # Draggable window anywhere on pill background
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def _handle_quit(self) -> None:
        if self._hotkey:
            self._hotkey.stop()
        if self._esc_watch:
            self._esc_watch.stop()
        if self.tray:
            self.tray.hide()
        self._on_quit()
        self.toast.close()
        self.overlay.close()
        self.close()
        QApplication.quit()

    def _tick(self) -> None:
        now = time.time()
        dt = max(0.008, min(0.1, now - self._last_tick))
        self._last_tick = now
        self._anim_phase += dt

        while True:
            try:
                ev = self._queue.get_nowait()
            except queue.Empty:
                break
            self._handle_event(ev)

        if self._voice_pending_deadline > 0.0 and now >= self._voice_pending_deadline:
            self._submit(from_voice=True)

        if self._voice_active:
            self.main_pill.mic_btn.set_level(self._voice_level, self._anim_phase)
        self.overlay.tick(dt)
        self.toast.tick()

    def _handle_event(self, ev: dict[str, Any]) -> None:
        kind = ev.get("event")
        if kind == "toggle_bar":
            self._toggle_visibility()
        elif kind == "show_bar":
            self.show_animated()
        elif kind == "kill_switch":
            self._on_stop()
        elif kind == "hotkey_changed":
            hk = str(ev.get("hotkey", ""))
            if self.tray:
                self.tray.setToolTip(f"Открыть Skydive ({hk})")
            if self._sub_mode == "ready":
                self._refresh_ready_subpill()
        elif kind == "config_changed":
            if self._sub_mode == "ready":
                self._refresh_ready_subpill()
            rect, _ = self.state_obj.get_private_rect()
            self.overlay.set_private_rect(list(rect) if rect else None)
            if self.tray:
                self.tray.setContextMenu(self._build_context_menu())
        elif kind == "private_rect":
            self.overlay.set_private_rect(ev.get("rect"))
        elif kind == "task_started":
            if not self.isVisible():
                self.show_animated()
            self.overlay.set_active(True, ev.get("private_rect"))
            self._set_subpill("running", str(ev.get("status", "Запуск...")), "Stop")
        elif kind == "status":
            txt = str(ev.get("text", ""))
            if self._sub_mode not in ("confirm", "voice"):
                action_lbl = "Stop" if self.state_obj.running else ("Guide" if self.state_obj.config.get("mode") == "guidance" else "Control")
                mode = "running" if self.state_obj.running else "ready"
                self._set_subpill(mode, txt, action_lbl)
        elif kind == "task_finished":
            self.overlay.set_active(False)
            self._set_subpill("finished", str(ev.get("summary", "Готово")), "OK")
            if not self.isVisible():
                self.show_animated()
        elif kind == "task_stopped":
            self.overlay.set_active(False)
            self._set_subpill("stopped", str(ev.get("reason", "Остановлено")), "OK")
            if not self.isVisible():
                self.show_animated()
        elif kind == "confirm_request":
            if not self.isVisible():
                self.show_animated()
            self._set_subpill("confirm", str(ev.get("message", "Разрешить действие?")), "Allow")
        elif kind == "confirm_clear":
            if self._sub_mode == "confirm":
                if self.state_obj.running:
                    self._set_subpill("running", self.state_obj.status_text or "Работаю...", "Stop")
                else:
                    self._refresh_ready_subpill()
        elif kind == "voice_started":
            self._voice_pending_deadline = 0.0
            self._voice_active = True
            self._voice_level = 0.20
            self.main_pill.mic_btn.set_listening(True)
            self._set_subpill("voice", "Слушаю голос...", "Send")
        elif kind == "voice_transcribing":
            self._voice_active = False
            self._voice_level = 0.0
            self.main_pill.mic_btn.set_listening(False)
            self._set_subpill("voice", "Распознаю речь...", "Stop")
        elif kind == "voice_ready":
            self._voice_active = False
            self._voice_level = 0.0
            self.main_pill.mic_btn.set_listening(False)
            corrected = str(ev.get("text", "")).strip()
            modified = bool(ev.get("modified", False))
            if corrected:
                self._programmatic_text_set = True
                self.main_pill.entry.setText(corrected)
                self._programmatic_text_set = False
                if not self.isVisible():
                    self.show_animated()
                if self.state_obj.config.get("voice_auto_send", True):
                    self._voice_pending_text = corrected
                    self._voice_pending_deadline = time.time() + 0.85
                    lbl = "Исправлено · запуск..." if modified else "Распознано · запуск..."
                    self._set_subpill("voice_preview", lbl, "Send")
                else:
                    lbl = "Исправлено — проверь и Enter" if modified else "Проверь и нажми Enter"
                    self._set_subpill("voice_preview", lbl, "Send")
        elif kind == "voice_level":
            self._voice_level = float(ev.get("level", 0.0))
        elif kind == "voice_stopped":
            self._voice_active = False
            self._voice_level = 0.0
            self.main_pill.mic_btn.set_listening(False)
            if self._sub_mode == "voice":
                if self.state_obj.running:
                    self._set_subpill("running", self.state_obj.status_text, "Stop")
                else:
                    self._refresh_ready_subpill()
        elif kind == "voice_error":
            self._voice_active = False
            self._voice_level = 0.0
            self._voice_pending_deadline = 0.0
            self.main_pill.mic_btn.set_listening(False)
            self._set_subpill("stopped", str(ev.get("message", "Ошибка голоса")), "OK")
        elif kind == "toast":
            self.toast.show_message(str(ev.get("text", "")), float(ev.get("duration", 5.0)))
        elif kind == "ripple":
            self.overlay.add_ripple(int(ev["x"]), int(ev["y"]), str(ev.get("label", "")))
        elif kind == "annotate":
            self.overlay.add_annotation(
                str(ev.get("kind", "box")),
                int(ev["x"]),
                int(ev["y"]),
                int(ev.get("w", 120)),
                int(ev.get("h", 60)),
                str(ev.get("label", "")),
                float(ev.get("duration", 4.0)),
            )

    def render_preview(self, output_path: str) -> str:
        """Render the floating capsule + sub-pill onto a dark simulated desktop PNG for visual verification."""
        self._exclude_from_capture = False
        self._refresh_ready_subpill()
        self.adjustSize()
        self.ensurePolished()
        self.show()
        QApplication.processEvents()

        # Simulated dark app background with faint text behind the frosted glass
        pw = max(self.width() + 80, 520)
        ph = self.height() + 60
        canvas = QPixmap(pw, ph)
        canvas.fill(QColor("#111318"))
        cp = QPainter(canvas)
        cp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cp.setPen(QColor(255, 255, 255, 36))
        cp.setFont(_make_font(13.0, QFont.Weight.Normal))
        cp.drawText(26, 36, "main.py — Antigravity Workspace")
        cp.drawText(26, 98, "скрипт управления рабочим столом   оверлей   опционально")
        cp.drawText(26, 134, "def start_skydive(port=18492):   # WDA_EXCLUDEFROMCAPTURE")
        cp.end()

        ox = (pw - self.width()) // 2
        oy = (ph - self.height()) // 2
        grabbed = self.grab()
        cp = QPainter(canvas)
        cp.drawPixmap(ox, oy, grabbed)
        cp.end()

        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        canvas.save(output_path, "PNG")
        self.hide()
        return os.path.abspath(output_path)
