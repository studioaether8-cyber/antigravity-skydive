"""Fast Russian/English voice command cleanup and smart correction for Antigravity Skydive."""

from __future__ import annotations

import difflib
import json
import re
from typing import Iterable, Optional
import urllib.request

# Phrase-level mishearing fixes (lowercased regex -> replacement)
PHRASE_REPLACEMENTS: list[tuple[str, str]] = [
    (r"\bскай[\s\-]?дай[вф]\b", "Skydive"),
    (r"\bчат[\s\-]?(?:жпт|джипити|джи[\s\-]?пи[\s\-]?ти|гпт|gpt)\b", "ChatGPT"),
    (r"\bанти[\s\-]?гравити\b", "Antigravity"),
    (r"\bфа[еий]?р[\s\-]?фокс[аеуыом]*\b", "Firefox"),
    (r"\bгугл[\s\-]?хром[аеуом]*\b", "Chrome"),
    (r"\bхром[аеуом]?\b", "Chrome"),
    (r"\bдискор[тд][аеуом]*\b", "Discord"),
    (r"\b(?:ю|ью)туб[аеуом]*\b", "YouTube"),
    (r"\bтелеграм+а?\b", "Telegram"),
    (r"\bтелег[уиеа]\b", "Telegram"),
    (r"\bвс[\s\-]?код\b", "VS Code"),
    (r"\bви[\s\-]?эс[\s\-]?код\b", "VS Code"),
    (r"\bблендер[аеуом]*\b", "Blender"),
    (r"\bспотифа[йяею]\b", "Spotify"),
    (r"\bстим[аеуом]?\b", "Steam"),
    (r"\bроблокс[аеуом]*\b", "Roblox"),
    (r"\bмайнкрафт[аеуом]*\b", "Minecraft"),
    (r"\bблокбенч[аеуом]*\b", "Blockbench"),
    (r"\bконтрол[\s\-]+(?:ц|це|си|c)\b", "Ctrl+C"),
    (r"\bконтрол[\s\-]+(?:в|ве|v)\b", "Ctrl+V"),
    (r"\bконтрол[\s\-]+(?:з|зет|z)\b", "Ctrl+Z"),
    (r"\bконтрол[\s\-]+(?:т|те|t)\b", "Ctrl+T"),
    (r"\bконтрол[\s\-]+(?:л|эль|l)\b", "Ctrl+L"),
    (r"\bконтрол[\s\-]+(?:эс|с|s)\b", "Ctrl+S"),
    (r"\bальт[\s\-]+таб\b", "Alt+Tab"),
    (r"\bэскейп\b", "Esc"),
    (r"\bэнтер\b", "Enter"),
    (r"\bбэкспейс\b", "Backspace"),
    (r"\bвиндоу[сз]\b", "Windows"),
]

# Multi-word & single-word filler disfluencies (stripped cleanly)
LEADING_FILLERS_RE = re.compile(
    r"^(?:(?:э+|а+|эм+|мм+|хм+|ну\s+типа|как\s+бы|короче\s+говоря|короче|типа|слушай|вот\s+ну|ну|значит|так\s+вот|пожалуйста)[\s,]+)+",
    re.IGNORECASE,
)
MID_FILLERS_RE = re.compile(
    r"(?:^|[\s,])(?:э{2,}|а{2,}|эм+|мм+|хм+|типа|короче|как\s+бы|ну\s+типа)(?=[\s,.!?]|$)",
    re.IGNORECASE,
)
# Immediate repeated word (stutter): "открой открой" or "открой, открой" -> "открой"
REPEAT_WORD_RE = re.compile(r"\b([а-яёa-z0-9]+)(?:[\s,]+\1\b)+", re.IGNORECASE)
# Whisper hallucinated trailing artifacts on short audio
HALLUCINATION_RE = re.compile(
    r"^(?:субтитры\s+(?:сделал|создавал|подготовил).*|продолжение\s+следует\.?|спасибо\s+за\s+просмотр\.?|редактор\s+субтитров.*)$",
    re.IGNORECASE,
)


def _extract_app_tokens(open_windows: Iterable[str]) -> list[str]:
    tokens: list[str] = []
    seen: set[str] = set()
    for title in open_windows:
        for part in re.split(r"[\s\-—–|·:,()\[\]]+", title):
            p = part.strip()
            # Only consider clean English/brand-like tokens (length >= 4) for safe fuzzy matching
            if len(p) >= 4 and re.fullmatch(r"[A-Za-z][A-Za-z0-9]+", p):
                low = p.lower()
                if low not in seen and low not in {"windows", "input", "settings", "private", "default", "error", "search"}:
                    seen.add(low)
                    tokens.append(p)
    return tokens[:24]


def _fuzzy_fix_window_names(text: str, open_windows: Iterable[str]) -> str:
    app_tokens = _extract_app_tokens(open_windows)
    if not app_tokens:
        return text
    app_map = {t.lower(): t for t in app_tokens}
    low_keys = list(app_map.keys())

    def _repl(match: re.Match[str]) -> str:
        word = match.group(0)
        if len(word) < 4:
            return word
        lw = word.lower()
        if lw in app_map:
            return app_map[lw]
        hits = difflib.get_close_matches(lw, low_keys, n=1, cutoff=0.82)
        if hits:
            return app_map[hits[0]]
        return word

    return re.sub(r"\b[A-Za-z]{4,}\b", _repl, text)


def _gemini_polish(text: str, active_window: str, api_key: str) -> Optional[str]:
    """Optional ultra-fast Gemini Flash polish (only used when GEMINI_API_KEY is explicitly set)."""
    if not api_key or len(text) < 4:
        return None
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
        prompt = (
            "Fix minor speech-to-text errors, remove fillers, and keep the exact user intent in the same language. "
            f"Active window: {active_window!r}. Return ONLY the corrected command text with no quotes or extra commentary.\n"
            f"Text: {text}"
        )
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 120},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        out = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        if out and len(out) <= max(180, len(text) * 2):
            return out
    except Exception:
        return None
    return None


def correct_voice_text(
    raw_text: str,
    active_window: str = "",
    open_windows: list[str] | None = None,
    gemini_api_key: str = "",
) -> tuple[str, bool]:
    """Clean fillers, collapse stutters, fix common app/hotkey mishearings, and return (text, was_modified)."""
    orig = (raw_text or "").strip()
    if not orig:
        return "", False

    if HALLUCINATION_RE.match(orig):
        return "", True

    text = re.sub(r"\s+", " ", orig)

    # 1. Strip leading fillers and disfluencies
    text = LEADING_FILLERS_RE.sub("", text).strip(" ,")

    # 2. Strip mid-sentence vocal fillers
    text = MID_FILLERS_RE.sub(" ", text)

    # 3. Collapse immediate repeated words ("открой открой" -> "открой")
    text = REPEAT_WORD_RE.sub(r"\1", text)

    # 4. Fix common Russian STT mishearings of apps, AI names, and hotkeys
    for pattern, repl in PHRASE_REPLACEMENTS:
        text = re.sub(pattern, repl, text, flags=re.IGNORECASE)

    # 5. Gentle fuzzy match of Latin tokens against open window titles
    if open_windows:
        text = _fuzzy_fix_window_names(text, open_windows)

    # 6. Normalize spacing & punctuation
    text = re.sub(r"\s+([,.!?;:])", r"\1", text)
    text = re.sub(r",(?:\s*,)+", ",", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" ,;.")

    # 7. Capitalize first letter cleanly
    if text:
        text = text[0].upper() + text[1:]

    # 8. Optional Gemini API polish if key is explicitly configured
    if gemini_api_key and text:
        polished = _gemini_polish(text, active_window, gemini_api_key)
        if polished:
            text = polished

    modified = text.lower() != re.sub(r"\s+", " ", orig).strip(" ,;.").lower()
    return text, modified
