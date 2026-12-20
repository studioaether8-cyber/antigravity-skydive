"""Build script producing a standalone portable Windows executable (Antigravity-Skydive.exe)."""

from __future__ import annotations

import math
import os
import subprocess
import sys

from PIL import Image, ImageDraw

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_PATH = os.path.join(PROJECT_DIR, "skydive.ico")

EXCLUDES = [
    "torch",
    "torchvision",
    "torchaudio",
    "transformers",
    "cv2",
    "pandas",
    "matplotlib",
    "sklearn",
    "scikit_learn",
    "sympy",
    "pyarrow",
    "faster_whisper",
    "ctranslate2",
    "onnxruntime",
    "tokenizers",
    "huggingface_hub",
    "safetensors",
    "sentence_transformers",
    "openai",
    "anthropic",
    "litellm",
    "discord",
    "fastapi",
    "uvicorn",
    "starlette",
    "boto3",
    "botocore",
    "lxml",
    "reportlab",
    "openpyxl",
    "xlsxwriter",
    "xlrd",
    "yt_dlp",
    "tkinter",
    "IPython",
    "jupyter",
    "pytest",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtCharts",
    "PySide6.QtSql",
    "PySide6.QtNetwork",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtTest",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtWebChannel",
    "PySide6.QtWebSockets",
]


def generate_icon(out_path: str) -> None:
    """Render scalloped cloud-badge + cursor arrow icon as multi-size Windows .ico."""
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    cx, cy = size / 2.0, size / 2.0
    lobes = 8
    steps = 160
    base_r = size * 0.40
    amp = size * 0.048
    pts = []
    for i in range(steps):
        ang = (2.0 * math.pi * i) / steps
        r = base_r + amp * math.cos(lobes * ang)
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    draw.polygon(pts, fill=(142, 142, 149, 255))

    # Crisp dark cursor triangle arrow centered inside
    arrow = [
        (cx - size * 0.10, cy - size * 0.14),
        (cx + size * 0.15, cy - size * 0.01),
        (cx + size * 0.01, cy + size * 0.03),
        (cx - size * 0.05, cy + size * 0.16),
    ]
    draw.polygon(arrow, fill=(24, 24, 28, 255))

    img.save(
        out_path,
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    print(f"[OK] Icon generated: {out_path}")


def main() -> int:
    generate_icon(ICON_PATH)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--noconsole",
        "--clean",
        "--noconfirm",
        "--name",
        "Antigravity-Skydive",
        "--icon",
        ICON_PATH,
        "--collect-data",
        "_sounddevice_data",
        "--collect-data",
        "speech_recognition",
        "--collect-data",
        "tzdata",
        "--hidden-import",
        "winreg",
        "--hidden-import",
        "scipy.signal",
        "--hidden-import",
        "scipy.special._cdflib",
        "--hidden-import",
        "zoneinfo",
        "--hidden-import",
        "tzdata",
    ]
    for mod in EXCLUDES:
        cmd.extend(["--exclude-module", mod])
    cmd.append(os.path.join(PROJECT_DIR, "main.py"))

    print("[*] Running PyInstaller...")
    res = subprocess.run(cmd, cwd=PROJECT_DIR)
    if res.returncode != 0:
        print(f"[!] PyInstaller failed with code {res.returncode}")
        return res.returncode

    exe_path = os.path.join(PROJECT_DIR, "dist", "Antigravity-Skydive.exe")
    if os.path.exists(exe_path):
        size_mb = os.path.getsize(exe_path) / (1024 * 1024)
        print(f"[OK] Built: {exe_path} ({size_mb:.1f} MB)")
        return 0
    print("[!] EXE not found after build.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
