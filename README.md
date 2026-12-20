# Antigravity Skydive v2

Лёгкий Windows-оверлей в стиле **Skydive** на **PySide6 (Qt6)**: тёмная плавающая капсула `"Control computer"`, голосовой ввод через локальный **faster-whisper**, автокоррекция речи, короткие всплывающие ответы на 5 секунд и мгновенное выполнение частых команд (< 150 мс).

## Быстрый старт (для Windows)
1. Скачай **`Antigravity-Skydive-v2.zip`** из [Releases](https://github.com/studioaether8-cyber/antigravity-skydive/releases/latest) (или клонируй репозиторий).
2. **Распакуй** архив в любую папку.
3. Запусти **`install_and_run.bat`** — он сам создаст `.venv`, один раз установит зависимости и откроет Skydive.
   - Требуется **Python 3.10+** (при установке отметить галочку *Add Python to PATH*).
   - Все быстрые команды (запуск `Firefox`/`Chrome`/`Discord`/`Telegram`/игр, YouTube-поиск, Google/Яндекс, время по миру, математика, громкость/медиа) работают **сразу и без API-ключа**.
   - Для сложных визуальных кликов по экрану без Antigravity открой **Настройки (`Ctrl + ,`)** и вставь свой **`Gemini API Key`** (опционально).

## Горячие клавиши
- **Показать / скрыть капсулу:** `Ctrl + Shift + Space` (если занят другим приложением — автоматически `Ctrl + Alt + Space`).
- **Голосовой ввод:** `Ctrl + D` или клик по иконке микрофона.
- **Настройки (микрофон, модель, режим, скорость, Private Mode, API-ключ):** `Ctrl + ,` или правый клик по пилюле / иконке в трее.
- **Экстренная остановка:** `Esc × 2` в любом окне (или физический сдвиг мыши).

## Возможности
- **Мгновенный роутер (`fast_router.py`, без LLM):** время по миру/городам, математика, громкость/медиа, свёртывание окон, YouTube-поиск, Google/Яндекс-поиск, открытие сайтов и фокус/запуск программ (`Firefox`, `Chrome`, `Discord`, `Telegram`, `Steam`, `Spotify`, `VS Code` и др.).
- **Режимы:** `Control` (управление ПК с подтверждениями `Allow`/`×`), `Guide` (только визуальные стрелки/круги/рамки без кликов), `Private Mode` (ограничение одним окном).
- **Умный микрофон (`voice_input.py` + `voice_corrector.py`):** native sample rate, pre-roll `0.45 сек`, high-pass фильтр `85 Гц`, спектральное шумоподавление, `faster-whisper small` int8 и автоочистка слов-паразитов/ослышек.
- **Короткое всплывающее окно ответа (5 сек):** с крестиком `×` и полоской обратного отсчёта; скрывается из скриншотов (`WDA_EXCLUDEFROMCAPTURE`).
- **Модель по умолчанию (при работе с Antigravity):** **`Gemini Helium Low`** (`gemini-helium-low`); в настройках также доступны `Flash Lite`, `Gemini Hydrogen Low`, `Flash` и `Pro`.

## CLI (`skydive_ctl.py`)
```powershell
python skydive_ctl.py health
python skydive_ctl.py focus firefox
python skydive_ctl.py launch firefox
python skydive_ctl.py open-url "https://www.youtube.com/results?search_query=MrBeast" --browser firefox
python skydive_ctl.py batch '[{"cmd":"click","x":500,"y":200},{"cmd":"finish","summary":"Готово"}]' --shot
python skydive_ctl.py toast "В Турции 01:15" --duration 5
```
