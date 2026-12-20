"""Persistent configuration for Antigravity Skydive v2."""

from __future__ import annotations

import json
import os
import threading
from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    "mode": "action",  # "action" (Control) or "guidance" (Guide only, annotations)
    "speed": "fast",  # "deliberate" | "balanced" | "fast"
    "model": "gemini-helium-low",  # fastest + smartest low-thinking Antigravity model
    "voice_lang": "ru-RU",  # "ru-RU" | "en-US"
    "voice_engine": "auto",  # "auto" | "whisper" | "google"
    "voice_model": "small",  # "small" | "base"
    "mic_device": "",  # empty = system default
    "voice_auto_send": True,
    "hotkey": "ctrl+shift+space",
    "private_window": "",
    "custom_instructions": "",
    "gemini_api_key": "",  # optional standalone key when running without Antigravity
}

SPEED_PROFILES: dict[str, dict[str, float]] = {
    "deliberate": {
        "move_duration": 0.34,
        "click_duration": 0.28,
        "drag_duration": 0.44,
        "type_interval": 0.015,
    },
    "balanced": {
        "move_duration": 0.14,
        "click_duration": 0.12,
        "drag_duration": 0.22,
        "type_interval": 0.002,
    },
    "fast": {
        "move_duration": 0.05,
        "click_duration": 0.04,
        "drag_duration": 0.11,
        "type_interval": 0.0,
    },
}

VALID_MODES = ("action", "guidance")
VALID_SPEEDS = ("deliberate", "balanced", "fast")
VALID_MODELS = (
    "gemini-helium-low",
    "flash_lite",
    "gemini-4-hydrogen-low",
    "flash",
    "pro",
)
VALID_VOICE_LANGS = ("ru-RU", "en-US")
VALID_VOICE_ENGINES = ("auto", "whisper", "google")
VALID_VOICE_MODELS = ("small", "base")


class SkydiveConfig:
    """Thread-safe JSON-backed settings store."""

    def __init__(self, path: str) -> None:
        self.path = os.path.abspath(path)
        self._lock = threading.RLock()
        self._data: dict[str, Any] = dict(DEFAULT_CONFIG)
        self.load()

    def load(self) -> dict[str, Any]:
        with self._lock:
            if os.path.exists(self.path):
                try:
                    with open(self.path, "r", encoding="utf-8") as f:
                        raw = json.load(f)
                    if isinstance(raw, dict):
                        for k, v in raw.items():
                            if k in DEFAULT_CONFIG:
                                self._data[k] = v
                except Exception:
                    pass
            return dict(self._data)

    def save(self) -> None:
        with self._lock:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                with open(self.path, "w", encoding="utf-8") as f:
                    json.dump(self._data, f, ensure_ascii=False, indent=2)
            except Exception:
                pass

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._data)

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "mode" in patch and str(patch["mode"]).lower() in VALID_MODES:
                self._data["mode"] = str(patch["mode"]).lower()
            if "speed" in patch and str(patch["speed"]).lower() in VALID_SPEEDS:
                self._data["speed"] = str(patch["speed"]).lower()
            if "model" in patch and str(patch["model"]) in VALID_MODELS:
                self._data["model"] = str(patch["model"])
            if "voice_lang" in patch and str(patch["voice_lang"]) in VALID_VOICE_LANGS:
                self._data["voice_lang"] = str(patch["voice_lang"])
            if "voice_engine" in patch and str(patch["voice_engine"]).lower() in VALID_VOICE_ENGINES:
                self._data["voice_engine"] = str(patch["voice_engine"]).lower()
            if "voice_model" in patch and str(patch["voice_model"]).lower() in VALID_VOICE_MODELS:
                self._data["voice_model"] = str(patch["voice_model"]).lower()
            if "mic_device" in patch:
                self._data["mic_device"] = str(patch["mic_device"] or "").strip()
            if "voice_auto_send" in patch:
                self._data["voice_auto_send"] = bool(patch["voice_auto_send"])
            if "hotkey" in patch and isinstance(patch["hotkey"], str) and patch["hotkey"].strip():
                self._data["hotkey"] = patch["hotkey"].strip().lower()
            if "private_window" in patch:
                self._data["private_window"] = str(patch["private_window"] or "").strip()
            if "custom_instructions" in patch:
                self._data["custom_instructions"] = str(patch["custom_instructions"] or "")
            if "gemini_api_key" in patch:
                self._data["gemini_api_key"] = str(patch["gemini_api_key"] or "").strip()
            self.save()
            return dict(self._data)

    def speed_profile(self) -> dict[str, float]:
        with self._lock:
            return dict(SPEED_PROFILES.get(self._data.get("speed", "fast"), SPEED_PROFILES["fast"]))
