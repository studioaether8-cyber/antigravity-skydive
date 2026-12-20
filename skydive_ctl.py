"""CLI control client for Antigravity Skydive v2 (used by agents and users)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any
import urllib.error
import urllib.request

DEFAULT_PORT = int(os.environ.get("SKYDIVE_PORT", "18492"))


def _request(port: int, method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 130.0) -> tuple[int, dict[str, Any]]:
    url = f"http://127.0.0.1:{port}{path}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, {"ok": False, "error": raw}
    except Exception as exc:
        return 503, {"ok": False, "error": f"Cannot reach Skydive server on port {port}: {exc}"}


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass

    parser = argparse.ArgumentParser(prog="skydive_ctl", description="Control Antigravity Skydive v2 desktop agent.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Local Skydive HTTP port")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("health", help="Check Skydive status and screen info")
    sub.add_parser("history", help="Fetch recorded action history")

    p_cfg = sub.add_parser("config", help="Get or update runtime config")
    p_cfg.add_argument("--mode", choices=["action", "guidance"], default=None)
    p_cfg.add_argument("--speed", choices=["deliberate", "balanced", "fast"], default=None)
    p_cfg.add_argument(
        "--model",
        choices=["gemini-helium-low", "flash_lite", "gemini-4-hydrogen-low", "flash", "pro"],
        default=None,
    )
    p_cfg.add_argument("--voice-lang", choices=["ru-RU", "en-US"], default=None)
    p_cfg.add_argument("--private-window", default=None)
    p_cfg.add_argument("--custom-instructions", default=None)

    p_shot = sub.add_parser("screenshot", help="Take a screenshot of the screen (or Private Mode window)")
    p_shot.add_argument("--path", default="", help="Optional output JPEG path")
    p_shot.add_argument("--quality", type=int, default=72, help="JPEG quality (1-100)")

    p_focus = sub.add_parser("focus", help="Bring an already-open window to foreground instantly")
    p_focus.add_argument("query")

    p_launch = sub.add_parser("launch", help="Focus open app or launch executable directly")
    p_launch.add_argument("app")
    p_launch.add_argument("--url", default="")

    p_url = sub.add_parser("open-url", help="Open URL directly in a browser")
    p_url.add_argument("url")
    p_url.add_argument("--browser", default="")

    p_batch = sub.add_parser("batch", help="Execute multiple actions in one fast HTTP call (JSON list)")
    p_batch.add_argument("steps_json", help="JSON array of step dicts")
    p_batch.add_argument("--shot", action="store_true", help="Take a screenshot after the batch finishes")

    p_toast = sub.add_parser("toast", help="Show a concise auto-dismissing toast notification on screen")
    p_toast.add_argument("text")
    p_toast.add_argument("--duration", type=float, default=5.0)

    p_click = sub.add_parser("click", help="Click at screen coordinates")
    p_click.add_argument("x", type=int)
    p_click.add_argument("y", type=int)
    p_click.add_argument("--button", choices=["left", "right", "middle"], default="left")
    p_click.add_argument("--clicks", type=int, default=1)
    p_click.add_argument("--label", default="")
    p_click.add_argument("--shot", action="store_true", help="Take a screenshot right after clicking")

    p_move = sub.add_parser("move", help="Move mouse smoothly")
    p_move.add_argument("x", type=int)
    p_move.add_argument("y", type=int)
    p_move.add_argument("--duration", type=float, default=None)

    p_drag = sub.add_parser("drag", help="Drag from (x1, y1) to (x2, y2)")
    p_drag.add_argument("x1", type=int)
    p_drag.add_argument("y1", type=int)
    p_drag.add_argument("x2", type=int)
    p_drag.add_argument("y2", type=int)
    p_drag.add_argument("--button", choices=["left", "right", "middle"], default="left")
    p_drag.add_argument("--duration", type=float, default=None)

    p_type = sub.add_parser("type", help="Type Unicode text (supports Cyrillic)")
    p_type.add_argument("text")
    p_type.add_argument("--interval", type=float, default=None)

    p_hk = sub.add_parser("hotkey", help="Press hotkey combo, e.g. ctrl+l or ctrl+shift+esc")
    p_hk.add_argument("keys")

    p_scroll = sub.add_parser("scroll", help="Scroll vertically (positive=up, negative=down)")
    p_scroll.add_argument("amount", type=int)
    p_scroll.add_argument("--x", type=int, default=None)
    p_scroll.add_argument("--y", type=int, default=None)

    p_wait = sub.add_parser("wait", help="Wait N seconds")
    p_wait.add_argument("seconds", type=float, default=1.0, nargs="?")

    p_hl = sub.add_parser("highlight", help="Draw a highlight rectangle on the overlay")
    p_hl.add_argument("x", type=int)
    p_hl.add_argument("y", type=int)
    p_hl.add_argument("w", type=int)
    p_hl.add_argument("h", type=int)
    p_hl.add_argument("label", nargs="?", default="")
    p_hl.add_argument("--duration", type=float, default=3.5)

    p_ann = sub.add_parser("annotate", help="Draw a box, circle, or pointer arrow annotation")
    p_ann.add_argument("kind", choices=["box", "circle", "pointer"])
    p_ann.add_argument("x", type=int)
    p_ann.add_argument("y", type=int)
    p_ann.add_argument("--w", type=int, default=120)
    p_ann.add_argument("--h", type=int, default=60)
    p_ann.add_argument("--label", default="")
    p_ann.add_argument("--duration", type=float, default=4.5)

    p_conf = sub.add_parser("confirm", help="Request human confirmation via Skydive sub-pill")
    p_conf.add_argument("message")
    p_conf.add_argument("--timeout", type=float, default=120.0)

    p_status = sub.add_parser("status", help="Update status text on the Skydive pill")
    p_status.add_argument("text")

    p_start = sub.add_parser("start", help="Mark a task as started")
    p_start.add_argument("prompt")

    p_finish = sub.add_parser("finish", help="Mark the active task as finished")
    p_finish.add_argument("summary", nargs="?", default="Готово")

    p_stop = sub.add_parser("stop", help="Stop the active task immediately")
    p_stop.add_argument("reason", nargs="?", default="Остановлено пользователем")

    args = parser.parse_args(argv)
    port = args.port

    if args.cmd == "health":
        code, data = _request(port, "GET", "/health")
    elif args.cmd == "history":
        code, data = _request(port, "GET", "/history")
    elif args.cmd == "config":
        patch: dict[str, Any] = {}
        if args.mode is not None:
            patch["mode"] = args.mode
        if args.speed is not None:
            patch["speed"] = args.speed
        if args.model is not None:
            patch["model"] = args.model
        if args.voice_lang is not None:
            patch["voice_lang"] = args.voice_lang
        if args.private_window is not None:
            patch["private_window"] = args.private_window
        if args.custom_instructions is not None:
            patch["custom_instructions"] = args.custom_instructions
        if patch:
            code, data = _request(port, "POST", "/config", patch)
        else:
            code, data = _request(port, "GET", "/config")
    elif args.cmd == "screenshot":
        code, data = _request(port, "POST", "/screenshot", {"path": args.path, "quality": args.quality})
    elif args.cmd == "focus":
        code, data = _request(port, "POST", "/action/focus", {"query": args.query})
    elif args.cmd == "launch":
        code, data = _request(port, "POST", "/action/launch", {"app": args.app, "url": args.url})
    elif args.cmd == "open-url":
        code, data = _request(port, "POST", "/action/open_url", {"url": args.url, "browser": args.browser})
    elif args.cmd == "batch":
        try:
            steps = json.loads(args.steps_json)
        except Exception as exc:
            print(json.dumps({"ok": False, "error": f"Invalid batch JSON: {exc}"}, ensure_ascii=False))
            return 1
        code, data = _request(port, "POST", "/batch", {"steps": steps, "screenshot": bool(args.shot)})
    elif args.cmd == "toast":
        code, data = _request(port, "POST", "/overlay/toast", {"text": args.text, "duration": args.duration})
    elif args.cmd == "click":
        code, data = _request(
            port,
            "POST",
            "/action/click",
            {
                "x": args.x,
                "y": args.y,
                "button": args.button,
                "clicks": args.clicks,
                "label": args.label,
                "screenshot": bool(args.shot),
            },
        )
    elif args.cmd == "move":
        body: dict[str, Any] = {"x": args.x, "y": args.y}
        if args.duration is not None:
            body["duration"] = args.duration
        code, data = _request(port, "POST", "/action/move", body)
    elif args.cmd == "drag":
        body = {"x1": args.x1, "y1": args.y1, "x2": args.x2, "y2": args.y2, "button": args.button}
        if args.duration is not None:
            body["duration"] = args.duration
        code, data = _request(port, "POST", "/action/drag", body)
    elif args.cmd == "type":
        body = {"text": args.text}
        if args.interval is not None:
            body["interval"] = args.interval
        code, data = _request(port, "POST", "/action/type", body)
    elif args.cmd == "hotkey":
        code, data = _request(port, "POST", "/action/hotkey", {"keys": args.keys})
    elif args.cmd == "scroll":
        code, data = _request(port, "POST", "/action/scroll", {"amount": args.amount, "x": args.x, "y": args.y})
    elif args.cmd == "wait":
        code, data = _request(port, "POST", "/action/wait", {"seconds": args.seconds})
    elif args.cmd == "highlight":
        code, data = _request(
            port,
            "POST",
            "/overlay/highlight",
            {"x": args.x, "y": args.y, "w": args.w, "h": args.h, "label": args.label, "duration": args.duration},
        )
    elif args.cmd == "annotate":
        code, data = _request(
            port,
            "POST",
            "/overlay/annotate",
            {"kind": args.kind, "x": args.x, "y": args.y, "w": args.w, "h": args.h, "label": args.label, "duration": args.duration},
        )
    elif args.cmd == "confirm":
        code, data = _request(
            port,
            "POST",
            "/action/confirm",
            {"message": args.message, "timeout": args.timeout},
            timeout=args.timeout + 15.0,
        )
    elif args.cmd == "status":
        code, data = _request(port, "POST", "/overlay/status", {"text": args.text})
    elif args.cmd == "start":
        code, data = _request(port, "POST", "/task/start", {"prompt": args.prompt})
    elif args.cmd == "finish":
        code, data = _request(port, "POST", "/task/finish", {"summary": args.summary})
    elif args.cmd == "stop":
        code, data = _request(port, "POST", "/task/stop", {"reason": args.reason})
    else:
        return 1

    print(json.dumps(data, ensure_ascii=False))
    if code == 409 or data.get("stopped"):
        return 2
    return 0 if data.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
