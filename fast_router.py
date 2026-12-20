"""Zero-LLM instant command router (< 150ms) for common desktop tasks, searches, world time, math, and media."""

from __future__ import annotations

import ast
from datetime import datetime
import operator
import re
from typing import Any, Optional
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

from server import SkydiveState
import win32_input

# If any of these complex visual/UI verbs appear, delegate to the AI vision agent instead of intercepting
COMPLEX_UI_RE = re.compile(
    r"\b(?:кликни|нажми\s+на|нажми\s+кнопк\w*|поставь\s+лайк|подпиш\w*|комментар\w*|заполни|"
    r"отправь|скачай|сохрани|настрой|измени|удали|переименуй|переведи|прочитай|"
    r"объясни|покажи\s+где|подсвети|напиши\s+в|введи\s+в|выбери|перетащи|скопируй\s+с)\b",
    re.IGNORECASE,
)

BROWSER_ALIASES: list[tuple[str, str]] = [
    (r"\b(?:firefox|фа[еий]?рфокс[аеуом]*)\b", "firefox"),
    (r"\b(?:chrome|гугл\s*хром[аеуом]*|хром[аеуом]*)\b", "chrome"),
    (r"\b(?:edge|эдж[аеуом]*)\b", "edge"),
]

APP_ALIASES: list[tuple[str, str, str]] = [
    (r"\b(?:firefox|фа[еий]?рфокс[аеуом]*)\b", "firefox", "Firefox"),
    (r"\b(?:chrome|гугл\s*хром[аеуом]*|хром[аеуом]*)\b", "chrome", "Chrome"),
    (r"\b(?:edge|эдж[аеуом]*)\b", "edge", "Edge"),
    (r"\b(?:discord|дискор[тд][аеуом]*)\b", "discord", "Discord"),
    (r"\b(?:telegram|телеграм+[аеуом]*|телег[уиеа])\b", "telegram", "Telegram"),
    (r"\b(?:spotify|спотифа[йяею])\b", "spotify", "Spotify"),
    (r"\b(?:steam|стим[аеуом]*)\b", "steam", "Steam"),
    (r"\b(?:chatgpt|чат\s*жпт|чат\s*джипити)\b", "chatgpt", "ChatGPT"),
    (r"\b(?:vs\s*code|вс\s*код)\b", "vscode", "VS Code"),
    (r"\b(?:блокнот[аеуом]*|notepad)\b", "notepad", "Блокнот"),
    (r"\b(?:калькулятор[аеуом]*|calc(?:ulator)?)\b", "calc", "Калькулятор"),
    (r"\b(?:проводник[аеуом]*|explorer)\b", "explorer", "Проводник"),
    (r"\b(?:настройк[иу]|параметр[ыа]|settings)\b", "settings", "Настройки"),
    (r"\b(?:paint|пэинт|пейнт)\b", "paint", "Paint"),
    (r"\b(?:диспетчер\s+задач|task\s*manager)\b", "taskmgr", "Диспетчер задач"),
]

CITY_TIMEZONES: list[tuple[str, str, str]] = [
    (r"турц|стамбул|анкар|антал", "Europe/Istanbul", "В Турции"),
    (r"москв|мск|росси", "Europe/Moscow", "В Москве"),
    (r"питер|петербург", "Europe/Moscow", "В Санкт-Петербурге"),
    (r"нью[\s\-]?йорк|сша|америк", "America/New_York", "В Нью-Йорке"),
    (r"лос[\s\-]?анджелес|калифорн", "America/Los_Angeles", "В Лос-Анджелесе"),
    (r"лондон|британ|англи", "Europe/London", "В Лондоне"),
    (r"париж|франц", "Europe/Paris", "В Париже"),
    (r"берлин|герман", "Europe/Berlin", "В Берлине"),
    (r"дуба[йеи]|оаэ|эмират", "Asia/Dubai", "В Дубае"),
    (r"токио|япон", "Asia/Tokyo", "В Токио"),
    (r"сеул|коре", "Asia/Seoul", "В Сеуле"),
    (r"пекин|шанха|кита", "Asia/Shanghai", "В Пекине"),
    (r"алмат|астан|казахстан", "Asia/Almaty", "В Казахстане"),
    (r"киев|украин", "Europe/Kyiv", "В Киеве"),
    (r"минск|беларус", "Europe/Minsk", "В Минске"),
    (r"тбилис|груз", "Asia/Tbilisi", "В Тбилиси"),
    (r"ереван|армен", "Asia/Yerevan", "В Ереване"),
    (r"баку|азербайджан", "Asia/Baku", "В Баку"),
    (r"ташкент|узбекистан", "Asia/Tashkent", "В Ташкенте"),
    (r"бангкок|таиланд", "Asia/Bangkok", "В Таиланде"),
    (r"сидне|австрал", "Australia/Sydney", "В Сиднее"),
]

DIRECT_SITES: list[tuple[str, str, str]] = [
    (r"\b(?:youtube|ютуб[аеуом]*)\b", "https://www.youtube.com", "YouTube"),
    (r"\b(?:google|гугл[аеуом]*)\b", "https://www.google.com", "Google"),
    (r"\b(?:яндекс[аеуом]*|yandex)\b", "https://ya.ru", "Яндекс"),
    (r"\b(?:twitch|твич[аеуом]*)\b", "https://www.twitch.tv", "Twitch"),
    (r"\b(?:github|гитхаб[аеуом]*)\b", "https://github.com", "GitHub"),
    (r"\b(?:reddit|реддит[аеуом]*)\b", "https://www.reddit.com", "Reddit"),
    (r"\b(?:vk|вк|вконтакте)\b", "https://vk.com", "VK"),
    (r"\b(?:gmail|почт[уа])\b", "https://mail.google.com", "Gmail"),
    (r"\b(?:wikipedia|википеди[яюи])\b", "https://ru.wikipedia.org", "Википедия"),
]

_SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _safe_eval_math(expr: str) -> Optional[float]:
    def _eval(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPS:
            a, b = _eval(node.left), _eval(node.right)
            if isinstance(node.op, ast.Pow) and abs(b) > 100:
                raise ValueError("Exponent too large")
            return _SAFE_OPS[type(node.op)](a, b)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_OPS:
            return _SAFE_OPS[type(node.op)](_eval(node.operand))
        raise ValueError("Unsupported expr")

    tree = ast.parse(expr, mode="eval")
    return float(_eval(tree.body))


def _detect_browser(text: str) -> str:
    for pat, bkey in BROWSER_ALIASES:
        if re.search(pat, text, re.IGNORECASE):
            return bkey
    return ""


def try_handle(user_task: str, state: SkydiveState) -> Optional[dict[str, Any]]:
    """Attempt to execute common commands natively in <150ms without spawning an LLM turn."""
    if state.config.get("mode") == "guidance":
        return None

    text = (user_task or "").strip()
    if not text:
        return None

    low = text.lower()
    browser = _detect_browser(text)

    # 1. Instant World Time / Current Time
    if re.search(r"\b(?:сколько\s+(?:сейчас\s+)?врем[яени]*|который\s+час|какое\s+(?:сейчас\s+)?врем[яени]*|what\s+time)\b", low):
        tz_name = ""
        place_label = "Сейчас"
        for pat, tz, label in CITY_TIMEZONES:
            if re.search(pat, low):
                tz_name = tz
                place_label = label
                break
        try:
            now = datetime.now(ZoneInfo(tz_name)) if tz_name else datetime.now()
            msg = f"{place_label} {now.strftime('%H:%M')}"
            if browser:
                q = f"время {place_label}" if tz_name else "точное время"
                win32_input.open_url(f"https://www.google.com/search?q={quote_plus(q)}", browser=browser)
            state.start_task(text)
            state.add_history("instant:time", msg)
            state.finish_task(msg)
            return {"ok": True, "instant": True, "summary": msg}
        except Exception:
            pass

    # 2. Instant Math
    m_math = re.match(
        r"^(?:посчитай|вычисли|сколько\s+будет|чему\s+равно)\s+(.+)$",
        low.replace("×", "*").replace("х", "*").replace(":", "/").replace(",", "."),
    )
    if m_math:
        expr = m_math.group(1).strip(" ?.")
        expr = re.sub(r"\bплюс\b", "+", expr)
        expr = re.sub(r"\bминус\b", "-", expr)
        expr = re.sub(r"\bумножить\s+на\b", "*", expr)
        expr = re.sub(r"\bразделить\s+на\b|\bделить\s+на\b", "/", expr)
        if re.fullmatch(r"[0-9\s.+\-*/()%]+", expr):
            try:
                val = _safe_eval_math(expr)
                if val is not None:
                    formatted = str(int(val)) if abs(val - round(val)) < 1e-9 else f"{val:.4f}".rstrip("0").rstrip(".")
                    msg = f"{expr.strip()} = {formatted}"
                    state.start_task(text)
                    state.add_history("instant:math", msg)
                    state.finish_task(msg)
                    return {"ok": True, "instant": True, "summary": msg}
            except Exception:
                pass

    # Let AI vision agent handle complex in-page UI actions
    if COMPLEX_UI_RE.search(low):
        return None

    # 3. Instant Media & Window Controls
    media_rules: list[tuple[str, str, int, str]] = [
        (r"\b(?:сделай\s+)?(?:по)?громче\b|\bприбав[ьи]\s+звук\b", "volume_up", 5, "Громче"),
        (r"\b(?:сделай\s+)?(?:по)?тише\b|\bубав[ьи]\s+звук\b", "volume_down", 5, "Тише"),
        (r"\b(?:выключи|отключи|убери|включи)\s+звук\b|\bмут\b", "volume_mute", 1, "Звук переключён"),
        (r"\b(?:пауз[ау]|поставь\s+на\s+паузу|продолж[иь]|плей)\b", "media_play_pause", 1, "Пауза / Плей"),
        (r"\b(?:следующ(?:ий|ее)\s+(?:трек|видео|песн))\b", "media_next", 1, "Следующий трек"),
        (r"\b(?:предыдущ(?:ий|ее)\s+(?:трек|видео|песн))\b", "media_prev", 1, "Предыдущий трек"),
    ]
    for pat, key_name, repeats, msg in media_rules:
        if re.search(pat, low) and len(text.split()) <= 5:
            state.start_task(text)
            for _ in range(repeats):
                win32_input.hotkey([key_name])
            state.add_history("instant:media", msg)
            state.finish_task(msg)
            return {"ok": True, "instant": True, "summary": msg}

    if re.fullmatch(r"(?:сверни\s+вс[её](?:\s+окна)?|на\s+рабочий\s+стол)", low):
        state.start_task(text)
        win32_input.hotkey(["win", "d"])
        state.add_history("instant:hotkey", "win+d")
        state.finish_task("Свернул окна")
        return {"ok": True, "instant": True, "summary": "Свернул окна"}

    # 4. Instant YouTube Search / Open
    if re.search(r"\b(?:youtube|ютуб[аеуом]*)\b", low):
        m_yt = re.search(
            r"(?:найд[иь]|поищ[иь]|включ[иь]|открой|покаж[иь])\s+(?:там\s+|на\s+youtube\s+|на\s+ютубе\s+)?(?:канал\s+|видео\s+)?(.+)$",
            text,
            re.IGNORECASE,
        )
        query = ""
        if m_yt:
            cand = m_yt.group(1).strip(" .!?")
            if not re.fullmatch(r"(?:оттуда\s+)?(?:youtube|ютуб[аеуом]*)(?:\s+в\s+\S+)?", cand, re.IGNORECASE):
                cand = re.sub(
                    r"^(?:оттуда\s+)?(?:youtube|ютуб[аеуом]*)\s+(?:и\s+)?(?:найд[иь]|поищ[иь]|открой)?\s*(?:канал\s+|видео\s+)?",
                    "",
                    cand,
                    flags=re.IGNORECASE,
                ).strip(" .!?")
                query = cand
        if query:
            url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
            state.start_task(text)
            win32_input.open_url(url, browser=browser)
            msg = f"YouTube: {query}"
            state.add_history("instant:youtube", msg)
            state.finish_task(msg)
            return {"ok": True, "instant": True, "summary": msg}
        state.start_task(text)
        win32_input.open_url("https://www.youtube.com", browser=browser)
        msg = "Открыл YouTube"
        state.add_history("instant:url", msg)
        state.finish_task(msg)
        return {"ok": True, "instant": True, "summary": msg}

    # 5. Instant Web Search
    m_search = re.search(
        r"(?:найд[иь]|поищ[иь]|загугл[иь]|погугл[иь])\s+(?:в\s+(?:google|гугл[еа]?|яндекс[еа]?|браузер[еа]?|интернет[еа]?|firefox[еа]?|chrome[еа]?)\s+)?(.+)$",
        text,
        re.IGNORECASE,
    )
    if m_search and re.search(r"\b(?:загугл\w*|погугл\w*|google|гугл\w*|яндекс\w*|интернет\w*|браузер\w*|firefox\w*|chrome\w*|edge)\b", low):
        q = m_search.group(1).strip(" .!?")
        q = re.sub(r"\s+в\s+(?:google|гугл[еа]?|яндекс[еа]?|браузер[еа]?|firefox[еа]?|chrome[еа]?)$", "", q, flags=re.IGNORECASE).strip()
        if q:
            base = "https://ya.ru/search/?text=" if re.search(r"яндекс|yandex", low) else "https://www.google.com/search?q="
            state.start_task(text)
            win32_input.open_url(base + quote_plus(q), browser=browser)
            msg = f"Поиск: {q[:34]}"
            state.add_history("instant:search", msg)
            state.finish_task(msg)
            return {"ok": True, "instant": True, "summary": msg}

    # 6. Direct Known Site Open
    if re.search(r"\b(?:открой|запусти|включи|перейди\s+на)\b", low) and len(text.split()) <= 6:
        for pat, url, title in DIRECT_SITES:
            if re.search(pat, low):
                state.start_task(text)
                win32_input.open_url(url, browser=browser)
                msg = f"Открыл {title}"
                state.add_history("instant:url", msg)
                state.finish_task(msg)
                return {"ok": True, "instant": True, "summary": msg}

    # 7. Direct App Focus / Launch
    if re.search(r"^(?:открой|запусти|включи|переключи(?:сь)?\s+на|покажи)\b", low) and len(text.split()) <= 4:
        for pat, key, display in APP_ALIASES:
            if re.search(pat, low):
                state.start_task(text)
                res = win32_input.launch_app(key)
                verb = "Переключил на" if res.get("action") == "focused" else "Открыл"
                msg = f"{verb} {display}"
                state.add_history("instant:app", msg)
                state.finish_task(msg)
                return {"ok": True, "instant": True, "summary": msg}

    return None
