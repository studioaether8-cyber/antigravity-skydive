"""Local HTTP control server and thread-safe state for Antigravity Skydive v2."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import time
from typing import Any, Callable, Optional
from urllib.parse import urlparse

from config import SkydiveConfig
import win32_input


class SkydiveState:
    """Thread-safe shared state between UI, HTTP server, config, and Agent Bridge."""

    def __init__(
        self,
        screenshots_dir: str,
        backend_mode: str = "local",
        port: int = 18492,
        config: Optional[SkydiveConfig] = None,
        ui_callback: Optional[Callable[[dict[str, Any]], None]] = None,
    ) -> None:
        self._lock = threading.RLock()
        self.screenshots_dir = os.path.abspath(screenshots_dir)
        os.makedirs(self.screenshots_dir, exist_ok=True)
        self.mode = backend_mode  # "antigravity" | "gemini" | "local"
        self.port = port
        self.config = config or SkydiveConfig(os.path.join(os.path.dirname(self.screenshots_dir), "config.json"))
        self.ui_callback = ui_callback

        self.running = False
        self.stopped = False
        self.status_text = "Готов"
        self.task_prompt = ""
        self.conversation_id = ""
        self.active_hotkey = "Ctrl + Shift + Space"
        self.last_summary = ""
        self.started_at = 0.0
        self.screenshot_seq = 0
        self.history: list[dict[str, Any]] = []

        # Pending confirmation dialog state
        self._confirm_event = threading.Event()
        self._confirm_result: Optional[bool] = None
        self._confirm_message = ""

    def emit(self, event: str, **payload: Any) -> None:
        cb = self.ui_callback
        if cb is not None:
            try:
                cb({"event": event, **payload})
            except Exception:
                pass

    def add_history(self, action: str, label: str = "", x: int | None = None, y: int | None = None) -> None:
        with self._lock:
            entry = {
                "step": len(self.history) + 1,
                "action": action,
                "label": label[:80],
                "x": x,
                "y": y,
                "time": time.strftime("%H:%M:%S"),
            }
            self.history.append(entry)
            if len(self.history) > 100:
                self.history = self.history[-100:]

    def get_history(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.history)

    def clear_history(self) -> None:
        with self._lock:
            self.history.clear()

    def get_private_rect(self) -> tuple[Optional[tuple[int, int, int, int]], str]:
        target = str(self.config.get("private_window", "") or "").strip()
        if not target:
            return None, ""
        rect = win32_input.find_window_rect(target)
        return rect, target

    def map_point(self, x: int, y: int) -> tuple[int, int]:
        """Translate local screenshot coordinates to screen coordinates (clamped in Private Mode)."""
        rect, _ = self.get_private_rect()
        if rect is None:
            return x, y
        l, t, r, b = rect
        gx = max(l, min(r - 1, l + x))
        gy = max(t, min(b - 1, t + y))
        return gx, gy

    def request_confirmation(self, message: str, timeout: float = 120.0) -> bool:
        """Pause until user clicks Allow (True) or X/Cancel (False) on the sub-pill."""
        with self._lock:
            self._confirm_event.clear()
            self._confirm_result = None
            self._confirm_message = message
        self.emit("confirm_request", message=message)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.is_stopped():
                self.emit("confirm_clear")
                return False
            if self._confirm_event.wait(timeout=0.15):
                with self._lock:
                    return bool(self._confirm_result)
        self.emit("confirm_clear")
        return False

    def resolve_confirmation(self, approved: bool) -> None:
        with self._lock:
            self._confirm_result = bool(approved)
            self._confirm_message = ""
            self._confirm_event.set()
        self.emit("confirm_clear")

    def snapshot(self) -> dict[str, Any]:
        sw, sh = win32_input.get_screen_size()
        cfg = self.config.snapshot()
        rect, private_target = self.get_private_rect()
        with self._lock:
            return {
                "ok": True,
                "mode": self.mode,
                "skydive_mode": cfg["mode"],
                "speed": cfg["speed"],
                "private_window": private_target,
                "private_rect": list(rect) if rect else None,
                "port": self.port,
                "running": self.running,
                "stopped": self.stopped,
                "status_text": self.status_text,
                "task_prompt": self.task_prompt,
                "conversation_id": self.conversation_id,
                "active_hotkey": self.active_hotkey,
                "last_summary": self.last_summary,
                "history_count": len(self.history),
                "screen": {"width": sw, "height": sh},
                "active_window": win32_input.get_active_window(),
            }

    def is_stopped(self) -> bool:
        with self._lock:
            return self.stopped

    def set_hotkey(self, label: str) -> None:
        with self._lock:
            self.active_hotkey = label
        self.emit("hotkey_changed", hotkey=label)

    def start_task(self, prompt: str, conversation_id: str = "") -> None:
        with self._lock:
            self.running = True
            self.stopped = False
            self.task_prompt = prompt
            self.conversation_id = conversation_id
            self.last_summary = ""
            self.status_text = "Запуск..."
            self.started_at = time.time()
            self.history.clear()
        rect, _ = self.get_private_rect()
        self.emit(
            "task_started",
            prompt=prompt,
            status=self.status_text,
            conversation_id=conversation_id,
            private_rect=list(rect) if rect else None,
        )

    def set_conversation_id(self, conversation_id: str) -> None:
        with self._lock:
            self.conversation_id = conversation_id
        self.emit("status", text=self.status_text, conversation_id=conversation_id)

    def set_status(self, text: str) -> None:
        with self._lock:
            self.status_text = str(text)
        self.emit("status", text=str(text))

    def finish_task(self, summary: str = "Готово") -> None:
        self.resolve_confirmation(False)
        clean = str(summary).strip() or "Готово"
        with self._lock:
            self.running = False
            self.stopped = False
            self.last_summary = clean
            self.status_text = clean
        self.emit("task_finished", summary=clean)
        self.emit("toast", text=clean, duration=5.0)

    def stop_task(self, reason: str = "Остановлено") -> None:
        self.resolve_confirmation(False)
        with self._lock:
            self.running = False
            self.stopped = True
            self.status_text = reason
            self.last_summary = reason
        self.emit("task_stopped", reason=reason)

    def next_screenshot_path(self) -> str:
        with self._lock:
            self.screenshot_seq += 1
            seq = self.screenshot_seq
        return os.path.join(self.screenshots_dir, f"screen_{seq:04d}.jpg")


def _make_handler(state: SkydiveState):
    class SkydiveHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            if not raw:
                return {}
            return json.loads(raw.decode("utf-8"))

        def _send_json(self, data: dict[str, Any], code: int = 200) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _check_stopped(self) -> bool:
            if state.is_stopped():
                self._send_json(
                    {"ok": False, "stopped": True, "error": "STOPPED_BY_USER"},
                    code=409,
                )
                return True
            return False

        def _check_guidance_block(self) -> bool:
            if state.config.get("mode") == "guidance":
                self._send_json(
                    {
                        "ok": False,
                        "error": "GUIDANCE_MODE_ONLY",
                        "message": "Включён режим Guide: разрешены только подсказки/аннотации (annotate/highlight), без кликов и ввода.",
                    },
                    code=403,
                )
                return True
            return False

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path.rstrip("/") or "/"
            if path in ("/", "/health"):
                self._send_json(state.snapshot(), code=200)
                return
            if path == "/history":
                self._send_json({"ok": True, "history": state.get_history()}, code=200)
                return
            if path == "/config":
                self._send_json({"ok": True, "config": state.config.snapshot()}, code=200)
                return
            if path == "/windows":
                self._send_json({"ok": True, "windows": win32_input.list_windows(25)}, code=200)
                return
            self._send_json({"ok": False, "error": f"Unknown GET endpoint: {path}"}, code=404)

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path.rstrip("/")
            try:
                body = self._read_json()
            except Exception as exc:
                self._send_json({"ok": False, "error": f"Invalid JSON: {exc}"}, code=400)
                return

            try:
                if path == "/config":
                    updated = state.config.update(body)
                    state.emit("config_changed", config=updated)
                    self._send_json({"ok": True, "config": updated})
                    return

                if path == "/task/start":
                    state.start_task(
                        prompt=str(body.get("prompt", "")),
                        conversation_id=str(body.get("conversation_id", "")),
                    )
                    self._send_json(state.snapshot())
                    return

                if path == "/task/finish":
                    summary = str(body.get("summary", "Готово"))
                    state.finish_task(summary)
                    self._send_json({"ok": True, "summary": summary})
                    return

                if path == "/task/stop":
                    reason = str(body.get("reason", "Остановлено пользователем"))
                    state.stop_task(reason)
                    self._send_json({"ok": True, "stopped": True, "reason": reason})
                    return

                if path == "/overlay/status":
                    text = str(body.get("text", ""))
                    state.set_status(text)
                    self._send_json({"ok": True, "text": text})
                    return

                if path == "/ui/show":
                    state.emit("show_bar")
                    self._send_json({"ok": True})
                    return

                if path == "/overlay/toast":
                    text = str(body.get("text", "")).strip()
                    duration = float(body.get("duration", 5.0))
                    if text:
                        state.emit("toast", text=text, duration=max(1.0, min(20.0, duration)))
                    self._send_json({"ok": True, "text": text, "duration": duration})
                    return

                if path == "/overlay/highlight":
                    x, y = state.map_point(int(body.get("x", 0)), int(body.get("y", 0)))
                    w = int(body.get("w", 120))
                    h = int(body.get("h", 60))
                    label = str(body.get("label", ""))
                    duration = float(body.get("duration", 3.5))
                    state.emit("annotate", kind="box", x=x, y=y, w=w, h=h, label=label, duration=duration)
                    state.add_history("highlight", label, x, y)
                    self._send_json({"ok": True, "kind": "box", "x": x, "y": y, "w": w, "h": h, "label": label})
                    return

                if path == "/overlay/annotate":
                    kind = str(body.get("kind", "box")).lower()
                    if kind not in ("box", "circle", "pointer"):
                        kind = "box"
                    x, y = state.map_point(int(body.get("x", 0)), int(body.get("y", 0)))
                    w = int(body.get("w", 140))
                    h = int(body.get("h", 64))
                    label = str(body.get("label", ""))
                    duration = float(body.get("duration", 4.0))
                    state.emit("annotate", kind=kind, x=x, y=y, w=w, h=h, label=label, duration=duration)
                    state.add_history(f"annotate:{kind}", label, x, y)
                    self._send_json({"ok": True, "kind": kind, "x": x, "y": y, "w": w, "h": h, "label": label})
                    return

                if path == "/screenshot":
                    if self._check_stopped():
                        return
                    save_path = str(body.get("path") or state.next_screenshot_path())
                    quality = int(body.get("quality", 72))
                    rect, private_target = state.get_private_rect()
                    info = win32_input.take_screenshot(save_path, quality=quality, crop_rect=rect)
                    info["private_window"] = private_target if rect else ""
                    if rect:
                        state.emit("private_rect", rect=list(rect))
                    self._send_json({"ok": True, **info})
                    return

                if path == "/batch":
                    if self._check_stopped():
                        return
                    steps = body.get("steps", [])
                    if not isinstance(steps, list) or not steps:
                        self._send_json({"ok": False, "error": "steps must be a non-empty list"}, code=400)
                        return
                    if state.config.get("mode") == "guidance":
                        self._send_json(
                            {"ok": False, "error": "GUIDANCE_MODE_ONLY", "message": "В режиме Guide batch заблокирован."},
                            code=403,
                        )
                        return
                    sp = state.config.speed_profile()
                    results: list[dict[str, Any]] = []
                    for step in steps:
                        if state.is_stopped():
                            raise win32_input.StoppedByUserError("STOPPED_BY_USER")
                        cmd = str(step.get("cmd", "")).lower()
                        if cmd == "click":
                            tx_in, ty_in = state.map_point(int(step["x"]), int(step["y"]))
                            state.emit("ripple", x=tx_in, y=ty_in, label=str(step.get("label", "")))
                            tx, ty = win32_input.click(
                                tx_in,
                                ty_in,
                                button=str(step.get("button", "left")),
                                clicks=int(step.get("clicks", 1)),
                                duration=sp["click_duration"],
                                stop_check=state.is_stopped,
                            )
                            state.add_history("click", str(step.get("label", "")), tx, ty)
                            results.append({"cmd": "click", "x": tx, "y": ty})
                        elif cmd == "move":
                            tx_in, ty_in = state.map_point(int(step["x"]), int(step["y"]))
                            tx, ty = win32_input.move_mouse(
                                tx_in, ty_in, duration=float(step.get("duration", sp["move_duration"])), stop_check=state.is_stopped
                            )
                            results.append({"cmd": "move", "x": tx, "y": ty})
                        elif cmd == "type":
                            txt = str(step.get("text", ""))
                            sent = win32_input.type_text(txt, interval=float(step.get("interval", sp["type_interval"])), stop_check=state.is_stopped)
                            state.add_history("type", txt[:40])
                            results.append({"cmd": "type", "chars": sent})
                        elif cmd == "hotkey":
                            pressed = win32_input.hotkey(step.get("keys", []), stop_check=state.is_stopped)
                            state.add_history("hotkey", "+".join(pressed))
                            results.append({"cmd": "hotkey", "keys": pressed})
                        elif cmd == "scroll":
                            rx, ry = step.get("x"), step.get("y")
                            tx_in = ty_in = None
                            if rx is not None and ry is not None:
                                tx_in, ty_in = state.map_point(int(rx), int(ry))
                            tx, ty = win32_input.scroll(int(step.get("amount", -4)), x=tx_in, y=ty_in, stop_check=state.is_stopped)
                            results.append({"cmd": "scroll", "x": tx, "y": ty})
                        elif cmd == "wait":
                            secs = max(0.0, min(10.0, float(step.get("seconds", 0.3))))
                            deadline = time.time() + secs
                            while time.time() < deadline:
                                if state.is_stopped():
                                    raise win32_input.StoppedByUserError("STOPPED_BY_USER")
                                time.sleep(min(0.05, max(0.01, deadline - time.time())))
                            results.append({"cmd": "wait", "seconds": secs})
                        elif cmd == "status":
                            state.set_status(str(step.get("text", "")))
                            results.append({"cmd": "status"})
                        elif cmd == "focus":
                            win = win32_input.focus_window(str(step.get("query", "")))
                            state.add_history("focus", win or str(step.get("query", "")))
                            results.append({"cmd": "focus", "window": win})
                        elif cmd == "launch":
                            lr = win32_input.launch_app(str(step.get("app", "")), url=str(step.get("url", "")))
                            state.add_history("launch", str(step.get("app", "")))
                            results.append({"cmd": "launch", **lr})
                        elif cmd == "open_url":
                            ou = win32_input.open_url(str(step.get("url", "")), browser=str(step.get("browser", "")))
                            state.add_history("open_url", str(step.get("url", ""))[:40])
                            results.append({"cmd": "open_url", **ou})
                        elif cmd == "finish":
                            summary = str(step.get("summary", "Готово"))
                            state.finish_task(summary)
                            results.append({"cmd": "finish", "summary": summary})
                        else:
                            results.append({"cmd": cmd, "skipped": True})
                    resp_payload: dict[str, Any] = {"ok": True, "action": "batch", "results": results}
                    if body.get("screenshot"):
                        rect, private_target = state.get_private_rect()
                        shot_info = win32_input.take_screenshot(state.next_screenshot_path(), quality=72, crop_rect=rect)
                        shot_info["private_window"] = private_target if rect else ""
                        resp_payload["screenshot"] = shot_info
                    self._send_json(resp_payload)
                    return

                if path == "/action/confirm":
                    if self._check_stopped():
                        return
                    message = str(body.get("message", "Разрешить действие?"))
                    timeout = float(body.get("timeout", 120.0))
                    approved = state.request_confirmation(message, timeout=timeout)
                    state.add_history("confirm", f"{'OK' if approved else 'NO'}: {message}")
                    self._send_json({"ok": True, "approved": approved, "message": message})
                    return

                # All physical /action/* endpoints honor stop flag + Guidance Mode block + speed profile
                if path.startswith("/action/"):
                    if self._check_stopped():
                        return
                    if path == "/action/wait":
                        seconds = max(0.0, min(30.0, float(body.get("seconds", 1.0))))
                        deadline = time.time() + seconds
                        while time.time() < deadline:
                            if state.is_stopped():
                                raise win32_input.StoppedByUserError("STOPPED_BY_USER")
                            time.sleep(min(0.1, max(0.01, deadline - time.time())))
                        self._send_json({"ok": True, "action": "wait", "seconds": seconds})
                        return

                    if self._check_guidance_block():
                        return

                    sp = state.config.speed_profile()

                    if path == "/action/focus":
                        query = str(body.get("query", ""))
                        win = win32_input.focus_window(query)
                        state.add_history("focus", win or query)
                        self._send_json({"ok": bool(win), "action": "focus", "window": win})
                        return

                    if path == "/action/launch":
                        app_name = str(body.get("app", ""))
                        url = str(body.get("url", ""))
                        res = win32_input.launch_app(app_name, url=url)
                        state.add_history("launch", app_name)
                        self._send_json({"action": "launch", **res})
                        return

                    if path == "/action/open_url":
                        url = str(body.get("url", ""))
                        browser = str(body.get("browser", ""))
                        res = win32_input.open_url(url, browser=browser)
                        state.add_history("open_url", url[:40])
                        self._send_json({"action": "open_url", **res})
                        return

                    if path == "/action/click":
                        rx = body.get("x")
                        ry = body.get("y")
                        button = str(body.get("button", "left"))
                        clicks = int(body.get("clicks", 1))
                        label = str(body.get("label", ""))
                        tx_in = ty_in = None
                        if rx is not None and ry is not None:
                            tx_in, ty_in = state.map_point(int(rx), int(ry))
                            state.emit("ripple", x=tx_in, y=ty_in, label=label or f"click ({tx_in},{ty_in})")
                        tx, ty = win32_input.click(
                            x=tx_in,
                            y=ty_in,
                            button=button,
                            clicks=clicks,
                            duration=sp["click_duration"],
                            stop_check=state.is_stopped,
                        )
                        state.add_history("click", label or f"{button}×{clicks}", tx, ty)
                        out: dict[str, Any] = {"ok": True, "action": "click", "x": tx, "y": ty, "button": button, "clicks": clicks}
                        if body.get("screenshot"):
                            time.sleep(0.18)
                            rect, private_target = state.get_private_rect()
                            shot_info = win32_input.take_screenshot(state.next_screenshot_path(), quality=72, crop_rect=rect)
                            shot_info["private_window"] = private_target if rect else ""
                            out["screenshot"] = shot_info
                        self._send_json(out)
                        return

                    if path == "/action/move":
                        tx_in, ty_in = state.map_point(int(body["x"]), int(body["y"]))
                        duration = float(body.get("duration", sp["move_duration"]))
                        tx, ty = win32_input.move_mouse(
                            x=tx_in,
                            y=ty_in,
                            duration=duration,
                            stop_check=state.is_stopped,
                        )
                        state.add_history("move", "", tx, ty)
                        self._send_json({"ok": True, "action": "move", "x": tx, "y": ty})
                        return

                    if path == "/action/drag":
                        x1, y1 = state.map_point(int(body["x1"]), int(body["y1"]))
                        x2, y2 = state.map_point(int(body["x2"]), int(body["y2"]))
                        button = str(body.get("button", "left"))
                        duration = float(body.get("duration", sp["drag_duration"]))
                        state.emit("ripple", x=x1, y=y1, label="drag start")
                        res = win32_input.drag(
                            x1, y1, x2, y2, button=button, duration=duration, stop_check=state.is_stopped
                        )
                        state.emit("ripple", x=x2, y=y2, label="drag end")
                        state.add_history("drag", f"→ ({x2},{y2})", x1, y1)
                        self._send_json({"ok": True, "action": "drag", **res})
                        return

                    if path == "/action/type":
                        text = str(body.get("text", ""))
                        interval = float(body.get("interval", sp["type_interval"]))
                        sent = win32_input.type_text(text, interval=interval, stop_check=state.is_stopped)
                        state.add_history("type", text[:40])
                        self._send_json({"ok": True, "action": "type", "chars": sent})
                        return

                    if path == "/action/hotkey":
                        keys = body.get("keys", [])
                        pressed = win32_input.hotkey(keys, stop_check=state.is_stopped)
                        state.add_history("hotkey", "+".join(pressed))
                        self._send_json({"ok": True, "action": "hotkey", "keys": pressed})
                        return

                    if path == "/action/scroll":
                        amount = int(body.get("amount", -3))
                        rx = body.get("x")
                        ry = body.get("y")
                        tx_in = ty_in = None
                        if rx is not None and ry is not None:
                            tx_in, ty_in = state.map_point(int(rx), int(ry))
                        tx, ty = win32_input.scroll(
                            amount=amount,
                            x=tx_in,
                            y=ty_in,
                            stop_check=state.is_stopped,
                        )
                        state.add_history("scroll", f"{amount:+d}", tx, ty)
                        self._send_json({"ok": True, "action": "scroll", "amount": amount, "x": tx, "y": ty})
                        return

                self._send_json({"ok": False, "error": f"Unknown POST endpoint: {path}"}, code=404)

            except win32_input.StoppedByUserError as exc:
                reason = str(exc)
                if reason == "MOUSE_OVERRIDE":
                    state.stop_task("Прервано: вы сдвинули мышь")
                self._send_json({"ok": False, "stopped": True, "error": reason}, code=409)
            except KeyError as exc:
                self._send_json({"ok": False, "error": f"Missing field: {exc}"}, code=400)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, code=500)

    return SkydiveHandler


class _ExclusiveHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False


class SkydiveHTTPServer:
    """Wrapper running ThreadingHTTPServer in a daemon thread."""

    def __init__(self, state: SkydiveState, host: str = "127.0.0.1", port: int = 18492) -> None:
        self.state = state
        self.host = host
        self.port = port
        self._server = _ExclusiveHTTPServer((host, port), _make_handler(state))
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True, name="SkydiveHTTP")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        try:
            self._server.shutdown()
            self._server.server_close()
        except Exception:
            pass
