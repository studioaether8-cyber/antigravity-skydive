"""Agent brain bridges for Antigravity Skydive v2 (instant fast-router + Gemini Helium Low + pre-shot)."""

from __future__ import annotations

import base64
import json
import os
import threading
import time
from typing import Any, Optional
import urllib.error
import urllib.request

import fast_router
from server import SkydiveState
import win32_input


def detect_mode() -> str:
    if os.environ.get("ANTIGRAVITY_LS_ADDRESS") and os.environ.get("ANTIGRAVITY_CSRF_TOKEN"):
        return "antigravity"
    if os.environ.get("GEMINI_API_KEY"):
        return "gemini"
    return "local"


def build_skydive_prompt(
    user_task: str,
    project_dir: str,
    port: int,
    skydive_mode: str = "action",
    speed: str = "fast",
    private_window: str = "",
    custom_instructions: str = "",
    interrupted_prev: str = "",
    from_voice: bool = False,
    init_shot: Optional[dict[str, Any]] = None,
) -> str:
    ctl_path = os.path.join(project_dir, "skydive_ctl.py")
    mode_section = (
        "РЕЖИМ **GUIDE (ТОЛЬКО ПОДСКАЗКИ)**:\n"
        "- НЕ кликай и НЕ вводи текст.\n"
        "- Рисуй стрелки/круги/рамки на экране: `annotate pointer|circle|box`.\n"
        "- Заверши через `finish` с МАКСИМАЛЬНО коротким ответом."
        if skydive_mode == "guidance"
        else "РЕЖИМ **CONTROL (СВЕРХБЫСТРОЕ УПРАВЛЕНИЕ)**:\n"
        "- **НИКОГДА не нажимай `Win` и не вводи название программы в поиск Пуск!**\n"
        "- Если окно уже открыто — вызови `focus <имя>` (5 мс).\n"
        "- Чтобы открыть программу — вызови `launch <app>` (например, `launch firefox`, `launch discord`).\n"
        "- Чтобы открыть сайт/поиск в браузере — вызови `open-url \"https://...\" --browser firefox` (или без `--browser`)!\n"
        "- Объединяй действия в `batch` + `--shot` (один вызов вместо 3–5 ходов!).\n"
        "- Для опасных действий (удаление файлов, отправка сообщений, покупки) СНАЧАЛА вызови `confirm \"Разрешить ...?\"`."
    )

    shot_section = ""
    if init_shot:
        wins = ", ".join(init_shot.get("windows", [])[:10])
        shot_section = (
            f"\n## Текущий экран УЖЕ снят (не трать ход на screenshot!)\n"
            f"- Файл: `{init_shot['path']}` ({init_shot['width']}x{init_shot['height']}) — сразу открой через `read_file` если нужно видеть экран!\n"
            f"- Активное окно: `{init_shot.get('active_window', '')}`\n"
            f"- Открытые окна: `{wins}`\n"
        )

    private_note = (
        f"\n- **Private Mode**: обрезано до `{private_window}` (координаты 1:1 с обрезанного скриншота)."
        if private_window
        else ""
    )
    voice_note = (
        "\n- Команда с **микрофона**: учитывай возможные омофоны по контексту экрана.\n"
        if from_voice
        else ""
    )
    custom_note = f"\n## Предпочтения пользователя\n{custom_instructions.strip()}\n" if custom_instructions.strip() else ""
    interrupt_note = (
        f"\n## Перенаправление\nПредыдущая задача прервана: «{interrupted_prev}». Выполни новую:\n"
        if interrupted_prev
        else ""
    )

    return f"""Ты **Antigravity Skydive** — мгновенный компьютерный агент на Windows.

## Задача
{user_task}
{interrupt_note}{voice_note}{shot_section}
## Режим
{mode_section}
- Скорость: `{speed}`{private_note}
{custom_note}
## Команды `skydive_ctl.py` (порт `{port}`)
- Мгновенно переключиться на открытое окно:
  `python "{ctl_path}" focus firefox`
- Запустить программу напрямую (если уже открыта — просто сфокусирует!):
  `python "{ctl_path}" launch firefox [--url "https://..."]`
- Открыть сайт/ссылку в браузере (1 вызов, 0.1 сек!):
  `python "{ctl_path}" open-url "https://www.youtube.com" --browser firefox`
- Клик (+ мгновенный скриншот после клика через `--shot`):
  `python "{ctl_path}" click <x> <y> [--button left|right] [--clicks 1|2] [--shot]`
- Пакет действий за 1 вызов (+ `--shot` при необходимости):
  `python "{ctl_path}" batch '[{{"cmd":"click","x":500,"y":200}},{{"cmd":"finish","summary":"Готово"}}]'`
- Прочее: `type "текст"`, `hotkey ctrl+l`, `scroll -4`, `wait 0.4`, `screenshot`, `annotate pointer|circle|box <x> <y> --label "..."`, `toast "текст"`, `confirm "Разрешить ...?"`, `finish "МАКСИМАЛЬНО КОРОТКИЙ ОТВЕТ"`

## Жёсткие правила скорости
1. Решай задачу за **минимум ходов** (1–2 вызова `run_command`!).
2. `finish` автоматически показывает пользователю **короткое окно на 5 секунд с крестиком** — пиши туда только суть (например: `"Открыл MrBeast"`, `"В Турции 01:15"`, `"Готово"`).
3. Если код выхода `2` или `STOPPED_BY_USER` / `MOUSE_OVERRIDE` — немедленно стоп.
"""


class AntigravityBridge:
    """Spawns and monitors dedicated Skydive conversations via Antigravity ConversationService."""

    def __init__(self, state: SkydiveState, project_dir: str) -> None:
        self.state = state
        self.project_dir = os.path.abspath(project_dir)
        self.ls_address = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
        self.csrf_token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
        self.project_id = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
        self._poll_thread: Optional[threading.Thread] = None

    def _rpc(self, method: str, payload: dict[str, Any], timeout: float = 20.0) -> dict[str, Any]:
        url = f"http://{self.ls_address}/product.v1.ConversationService/{method}"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": self.csrf_token,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}

    def start_task(self, user_task: str, model: str = "gemini-helium-low", interrupted_prev: str = "", from_voice: bool = False) -> dict[str, Any]:
        if not self.ls_address or not self.csrf_token:
            raise RuntimeError("ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN не заданы")

        cfg = self.state.config.snapshot()
        self.state.start_task(user_task)

        # Pre-capture initial screenshot (~40ms) so agent doesn't waste Turn 1 calling `screenshot`
        init_shot: Optional[dict[str, Any]] = None
        try:
            rect, _ = self.state.get_private_rect()
            init_shot = win32_input.take_screenshot(self.state.next_screenshot_path(), quality=72, crop_rect=rect)
        except Exception:
            init_shot = None

        prompt_text = build_skydive_prompt(
            user_task=user_task,
            project_dir=self.project_dir,
            port=self.state.port,
            skydive_mode=cfg["mode"],
            speed=cfg["speed"],
            private_window=cfg["private_window"],
            custom_instructions=cfg["custom_instructions"],
            interrupted_prev=interrupted_prev,
            from_voice=from_voice,
            init_shot=init_shot,
        )

        prefix = "Guide" if cfg["mode"] == "guidance" else "Skydive"
        title = f"{prefix}: {user_task[:40]}" + ("…" if len(user_task) > 40 else "")
        chosen_model = model or cfg["model"] or "gemini-helium-low"
        payload: dict[str, Any] = {
            "title": title,
            "model": chosen_model,
            "tags": ["skydive"],
            "prompt": [{"text": prompt_text}],
        }
        if self.project_id:
            payload["projectId"] = self.project_id

        try:
            res = self._rpc("CreateConversation", payload)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            self.state.stop_task(f"Ошибка Antigravity ({exc.code})")
            raise RuntimeError(f"CreateConversation HTTP {exc.code}: {err_body}") from exc
        except Exception as exc:
            self.state.stop_task("Ошибка соединения с Antigravity")
            raise RuntimeError(f"CreateConversation error: {exc}") from exc

        conv = res.get("conversation", {})
        conv_id = conv.get("id", "")
        self.state.set_conversation_id(conv_id)
        self.state.set_status("Готовлю подсказки..." if cfg["mode"] == "guidance" else "Выполняю...")

        if conv_id:
            self._poll_thread = threading.Thread(
                target=self._poll_loop,
                args=(conv_id,),
                daemon=True,
                name=f"SkydivePoll-{conv_id[:6]}",
            )
            self._poll_thread.start()
        return {"ok": True, "conversation_id": conv_id, "mode": "antigravity", "model": chosen_model}

    def _poll_loop(self, conv_id: str) -> None:
        seen_running = False
        start_time = time.time()
        while True:
            time.sleep(0.55)
            snap = self.state.snapshot()
            if not snap["running"] or snap["stopped"] or snap["conversation_id"] != conv_id:
                return
            try:
                res = self._rpc("GetConversation", {"conversationId": conv_id}, timeout=10.0)
                st = res.get("conversation", {}).get("state", {})
                run_state = st.get("runState", "")
                if run_state == "RUN_STATE_RUNNING":
                    seen_running = True
                elif run_state == "RUN_STATE_IDLE" and (seen_running or time.time() - start_time > 8.0):
                    self.state.finish_task("Готово")
                    return
                elif run_state == "RUN_STATE_CANCELLING":
                    self.state.stop_task("Остановлено")
                    return
            except Exception:
                if time.time() - start_time > 600:
                    return


class GeminiBridge:
    """Optional standalone Gemini Vision REST API loop when running outside Antigravity."""

    def __init__(self, state: SkydiveState) -> None:
        self.state = state
        self._worker: Optional[threading.Thread] = None

    def _get_api_key(self) -> str:
        return (
            os.environ.get("GEMINI_API_KEY", "").strip()
            or str(self.state.config.get("gemini_api_key", "") or "").strip()
        )

    def start_task(self, user_task: str, model: str = "gemini-2.5-flash", interrupted_prev: str = "", from_voice: bool = False) -> dict[str, Any]:
        if not self._get_api_key():
            raise RuntimeError("GEMINI_API_KEY не задан (добавь в Настройках Ctrl+,)")
        model_name = model if model.startswith("gemini-") else "gemini-2.5-flash"
        self.state.start_task(user_task)
        self._worker = threading.Thread(
            target=self._run_loop,
            args=(user_task, model_name, interrupted_prev),
            daemon=True,
            name="SkydiveGemini",
        )
        self._worker.start()
        return {"ok": True, "mode": "gemini", "model": model_name}

    def _call_gemini(self, model: str, contents: list[dict[str, Any]]) -> dict[str, Any]:
        cfg = self.state.config.snapshot()
        api_key = self._get_api_key()
        guidance_rule = (
            "GUIDANCE mode: DO NOT click, type, or hotkey. Only annotate_pointer, annotate_circle, highlight, or finish."
            if cfg["mode"] == "guidance"
            else "ACTION mode: may click, double_click, right_click, type, hotkey, scroll, wait, annotate_pointer, annotate_circle, highlight, or finish."
        )
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        sys_instruction = (
            f"You are Skydive, a fast Windows desktop computer-use agent. {guidance_rule} "
            f"User preferences: {cfg['custom_instructions']}\n"
            "Respond with STRICT JSON only: "
            '{"status": "short Russian status", "action": "click|double_click|right_click|type|hotkey|scroll|wait|highlight|annotate_pointer|annotate_circle|finish", '
            '"x": 0, "y": 0, "w": 0, "h": 0, "text": "", "keys": [], "amount": -4, "seconds": 0.5, "summary": "ultra-short Russian answer"}. '
            "Coordinates must be 1:1 pixels on the screenshot."
        )
        body = {
            "systemInstruction": {"parts": [{"text": sys_instruction}]},
            "contents": contents,
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=25.0) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _run_loop(self, user_task: str, model: str, interrupted_prev: str = "") -> None:
        history: list[str] = []
        for step in range(1, 20):
            if self.state.is_stopped():
                return
            try:
                sp = self.state.config.speed_profile()
                self.state.set_status(f"Шаг {step}...")
                rect, _ = self.state.get_private_rect()
                shot = win32_input.take_screenshot(self.state.next_screenshot_path(), quality=72, crop_rect=rect)
                with open(shot["path"], "rb") as f:
                    b64 = base64.b64encode(f.read()).decode("ascii")

                prev_note = f"\nPrevious interrupted task: {interrupted_prev}" if interrupted_prev else ""
                prompt = (
                    f"Task: {user_task}{prev_note}\n"
                    f"Screen: {shot['width']}x{shot['height']}\n"
                    f"Active window: {shot['active_window']}\n"
                    f"Recent actions: {history[-5:]}\n"
                    "Return the single next action as JSON."
                )
                contents = [
                    {
                        "role": "user",
                        "parts": [
                            {"text": prompt},
                            {"inlineData": {"mimeType": "image/jpeg", "data": b64}},
                        ],
                    }
                ]
                res = self._call_gemini(model, contents)
                text = res["candidates"][0]["content"]["parts"][0]["text"]
                cmd = json.loads(text)
                status = str(cmd.get("status", f"Шаг {step}"))
                self.state.set_status(status)
                action = str(cmd.get("action", "wait")).lower()
                history.append(f"{step}:{action}")

                if action == "finish":
                    self.state.finish_task(str(cmd.get("summary") or status or "Готово"))
                    return
                elif action in ("highlight", "annotate_pointer", "annotate_circle"):
                    x, y = self.state.map_point(int(cmd.get("x", 0)), int(cmd.get("y", 0)))
                    kind = "box" if action == "highlight" else action.split("_", 1)[1]
                    self.state.emit("annotate", kind=kind, x=x, y=y, w=int(cmd.get("w", 140)), h=int(cmd.get("h", 70)), label=str(cmd.get("text", status)), duration=4.0)
                    self.state.add_history(f"annotate:{kind}", status, x, y)
                elif self.state.config.get("mode") == "guidance":
                    self.state.set_status("Guide: действие пропущено")
                elif action in ("click", "double_click", "right_click"):
                    x, y = self.state.map_point(int(cmd.get("x", 0)), int(cmd.get("y", 0)))
                    btn = "right" if action == "right_click" else "left"
                    cnt = 2 if action == "double_click" else 1
                    self.state.emit("ripple", x=x, y=y, label=status)
                    win32_input.click(x, y, button=btn, clicks=cnt, duration=sp["click_duration"], stop_check=self.state.is_stopped)
                    self.state.add_history(action, status, x, y)
                elif action == "type":
                    txt = str(cmd.get("text", ""))
                    win32_input.type_text(txt, interval=sp["type_interval"], stop_check=self.state.is_stopped)
                    self.state.add_history("type", txt[:40])
                elif action == "hotkey":
                    keys = cmd.get("keys", [])
                    win32_input.hotkey(keys, stop_check=self.state.is_stopped)
                    self.state.add_history("hotkey", str(keys))
                elif action == "scroll":
                    rx, ry = cmd.get("x"), cmd.get("y")
                    tx = ty = None
                    if rx is not None and ry is not None:
                        tx, ty = self.state.map_point(int(rx), int(ry))
                    win32_input.scroll(int(cmd.get("amount", -4)), x=tx, y=ty, stop_check=self.state.is_stopped)
                else:
                    time.sleep(max(0.1, min(5.0, float(cmd.get("seconds", 0.5)))))
                time.sleep(0.15)
            except win32_input.StoppedByUserError as exc:
                msg = "Прервано: вы сдвинули мышь" if str(exc) == "MOUSE_OVERRIDE" else "Остановлено"
                self.state.stop_task(msg)
                return
            except Exception as exc:
                self.state.stop_task(f"Ошибка Gemini: {exc}")
                return
        self.state.finish_task("Достигнут лимит шагов (19)")


class AgentDispatcher:
    """Runs zero-LLM instant router (<150ms) first, then falls back to AI vision agent."""

    def __init__(self, state: SkydiveState, project_dir: str) -> None:
        self.state = state
        self.mode = state.mode
        self.ag = AntigravityBridge(state, project_dir)
        self.gemini = GeminiBridge(state)

    def start_task(self, user_task: str, model: str = "gemini-helium-low", from_voice: bool = False) -> dict[str, Any]:
        interrupted_prev = ""
        if self.state.running:
            interrupted_prev = self.state.task_prompt
            self.state.stop_task("Перенаправление...")
            time.sleep(0.1)

        # 1. Instant zero-LLM path (<150ms, no Start Search, no LLM wait!)
        try:
            instant_res = fast_router.try_handle(user_task, self.state)
            if instant_res is not None:
                return instant_res
        except Exception:
            pass

        # 2. Full AI vision agent path for complex visual tasks
        if self.mode == "antigravity":
            return self.ag.start_task(user_task, model=model, interrupted_prev=interrupted_prev, from_voice=from_voice)
        has_gemini_key = bool(
            os.environ.get("GEMINI_API_KEY", "").strip()
            or str(self.state.config.get("gemini_api_key", "") or "").strip()
        )
        if self.mode == "gemini" or has_gemini_key:
            return self.gemini.start_task(user_task, model=model, interrupted_prev=interrupted_prev, from_voice=from_voice)
        self.state.set_status("Добавь Gemini API Key в Настройках (Ctrl+,)")
        return {"ok": False, "mode": "local", "error": "Для сложных кликов нужен Antigravity или Gemini API Key (Ctrl+,)."}
