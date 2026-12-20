"""Entry point for Antigravity Skydive v2 (PySide6 ChatGPT Skydive capsule replica & portable EXE)."""

from __future__ import annotations

import argparse
import ctypes
import importlib.util
import json
import os
import signal
import sys
import tempfile
import threading
import traceback
import urllib.request

IS_FROZEN = getattr(sys, "frozen", False)
APP_DIR = os.path.dirname(os.path.abspath(sys.executable)) if IS_FROZEN else os.path.dirname(os.path.abspath(__file__))
if not IS_FROZEN and APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

import agent_bridge
from config import SkydiveConfig
import overlay_ui
import server
import voice_input


def _show_error_box(title: str, message: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(0, str(message), str(title), 0x10)
    except Exception:
        pass


def _try_wake_existing(port: int) -> bool:
    """If an Antigravity Skydive instance is already listening on port, show it and return True."""
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/ui/show",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return bool(data.get("ok"))
    except Exception:
        return False


def _start_http_server(state: server.SkydiveState, preferred_port: int) -> tuple[server.SkydiveHTTPServer | None, int]:
    """Wake existing Skydive instance if already running on preferred_port; else bind a free local port."""
    if _try_wake_existing(preferred_port):
        return None, preferred_port
    for p in range(preferred_port, preferred_port + 11):
        try:
            srv = server.SkydiveHTTPServer(state, host="127.0.0.1", port=p)
            state.port = p
            srv.start()
            return srv, p
        except OSError:
            if p == preferred_port and _try_wake_existing(p):
                return None, p
            continue
    raise RuntimeError(f"Не удалось занять локальный порт ({preferred_port}-{preferred_port + 10})")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Antigravity Skydive v2 desktop computer-use overlay")
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("SKYDIVE_PORT", "18492")),
        help="Local HTTP control server port (default: 18492)",
    )
    parser.add_argument(
        "--no-show",
        action="store_true",
        help="Start hidden in tray until global hotkey is pressed",
    )
    parser.add_argument(
        "--render-preview",
        default="",
        help="Render a PNG preview of the Skydive capsule UI and exit",
    )
    return parser.parse_args()


def _run() -> int:
    args = parse_args()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Antigravity Skydive")

    if IS_FROZEN:
        data_dir = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "AntigravitySkydive")
        os.makedirs(data_dir, exist_ok=True)
        cfg_path = os.path.join(data_dir, "config.json")
        screenshots_dir = os.path.join(tempfile.gettempdir(), "AntigravitySkydive", "screenshots")
    else:
        cfg_path = os.path.join(APP_DIR, "config.json")
        screenshots_dir = os.path.join(APP_DIR, "screenshots")

    cfg = SkydiveConfig(cfg_path)
    has_whisper = importlib.util.find_spec("faster_whisper") is not None
    if IS_FROZEN and not has_whisper and str(cfg.get("voice_engine", "auto")) in ("auto", "whisper"):
        cfg.update({"voice_engine": "google"})

    backend_mode = agent_bridge.detect_mode()
    state = server.SkydiveState(
        screenshots_dir=screenshots_dir,
        backend_mode=backend_mode,
        port=args.port,
        config=cfg,
    )

    if args.render_preview:
        window = overlay_ui.SkydiveBar(
            state=state,
            on_submit=lambda _p, _m, _v=False: None,
            on_stop=lambda: None,
            on_voice_toggle=lambda: None,
            on_voice_send=lambda: None,
            on_voice_cancel=lambda: None,
            on_quit=lambda: None,
            start_visible=False,
            enable_system_hooks=False,
        )
        out = window.render_preview(args.render_preview)
        print(f"[Preview saved] {out}", flush=True)
        return 0

    http_srv, active_port = _start_http_server(state, args.port)
    if http_srv is None:
        # Existing instance was woken up cleanly
        return 0

    dispatcher = agent_bridge.AgentDispatcher(state, APP_DIR)
    recorder = voice_input.VoiceRecorder()

    # Pre-warm local faster-whisper model only when available
    if has_whisper and str(cfg.get("voice_engine", "auto")) in ("auto", "whisper"):
        recorder.warmup(str(cfg.get("voice_model", "small")))

    def handle_submit(prompt: str, model: str, from_voice: bool = False) -> None:
        def _worker() -> None:
            try:
                res = dispatcher.start_task(prompt, model=model, from_voice=from_voice)
                if not res.get("ok") and res.get("error"):
                    state.set_status(str(res["error"]))
            except Exception as exc:
                state.stop_task(f"Ошибка: {exc}")

        threading.Thread(target=_worker, daemon=True, name="SkydiveDispatch").start()

    def handle_stop() -> None:
        recorder.cancel()
        state.stop_task("Остановлено (Esc×2)")

    def handle_voice_toggle() -> None:
        if recorder.is_recording:
            recorder.stop_and_transcribe()
            return
        engine = str(cfg.get("voice_engine", "auto"))
        if not has_whisper and engine in ("auto", "whisper"):
            engine = "google"
        started = recorder.start(
            language=str(cfg.get("voice_lang", "ru-RU")),
            engine=engine,
            model_name=str(cfg.get("voice_model", "small")),
            mic_device=str(cfg.get("mic_device", "")),
            on_level=lambda lv: state.emit("voice_level", level=lv),
            on_transcribing=lambda: state.emit("voice_transcribing"),
            on_result=lambda res: state.emit(
                "voice_ready",
                text=res.corrected_text,
                raw_text=res.raw_text,
                modified=res.modified,
                engine=res.engine,
                elapsed_ms=res.elapsed_ms,
            ),
            on_error=lambda msg: state.emit("voice_error", message=msg),
        )
        if started:
            state.emit("voice_started")

    def handle_voice_send() -> None:
        if recorder.is_recording:
            recorder.stop_and_transcribe()

    def handle_voice_cancel() -> None:
        if recorder.is_recording:
            recorder.cancel()
        state.emit("voice_stopped")

    def handle_quit() -> None:
        recorder.cancel()
        state.stop_task("Skydive закрыт")
        http_srv.stop()

    window = overlay_ui.SkydiveBar(
        state=state,
        on_submit=handle_submit,
        on_stop=handle_stop,
        on_voice_toggle=handle_voice_toggle,
        on_voice_send=handle_voice_send,
        on_voice_cancel=handle_voice_cancel,
        on_quit=handle_quit,
        start_visible=not args.no_show,
        enable_system_hooks=True,
    )
    state.ui_callback = window.enqueue

    def _sigint(_signum, _frame) -> None:
        handle_quit()
        app.quit()

    try:
        signal.signal(signal.SIGINT, _sigint)
    except Exception:
        pass
    sig_timer = QTimer()
    sig_timer.setInterval(250)
    sig_timer.timeout.connect(lambda: None)
    sig_timer.start()

    if not IS_FROZEN:
        print(
            f"[Antigravity Skydive v2] Running on http://127.0.0.1:{active_port} "
            f"(mode={backend_mode}, skydive_mode={cfg.get('mode')}, speed={cfg.get('speed')}, voice={cfg.get('voice_engine')}:{cfg.get('voice_model')})",
            flush=True,
        )

    try:
        return int(app.exec())
    finally:
        recorder.cancel()
        http_srv.stop()


def main() -> int:
    try:
        return _run()
    except Exception as exc:
        if IS_FROZEN:
            _show_error_box(
                "Antigravity Skydive — Ошибка запуска",
                f"{exc}\n\n{traceback.format_exc()[-600:]}",
            )
            return 1
        raise


if __name__ == "__main__":
    raise SystemExit(main())
