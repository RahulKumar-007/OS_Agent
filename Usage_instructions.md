# 🚀 NetRunner Usage Instructions

## 1. Run Setup
```bash
chmod +x setup.sh && ./setup.sh
```

## 2. Launch NetRunner Desktop App (Recommended)
```bash
./launch.sh
# or: python3 desktop_app.py
```
This automatically starts the FastAPI backend and opens NetRunner as a native desktop application window (no browser needed).

## 3. Manual Backend / Headless Mode (Optional)
```bash
source backend/venv/bin/activate
cd backend && python main.py
```
The FastAPI server also serves the UI directly at `http://127.0.0.1:8000`.

## 4. Start Your LLM
- **LM Studio**: Load a model → Start server (default port 1234)
- **Ollama**: `ollama serve` → `ollama pull gemma3:4b`

## 5. Configure (Optional)
LLM provider/model, allowed/denied paths, and permissions can be managed from the UI **Settings** page, or by editing `backend/config.yaml` directly.

## 6. Desktop Tools (Optional)
For clipboard, screenshots, notifications, and window management support on Linux:
```bash
sudo apt install xclip scrot wmctrl xdotool libnotify-bin x11-xserver-utils
```

## 7. Voice & Audio Tools (Optional)
For transcription, TTS, and audio metadata:
```bash
sudo apt install ffmpeg espeak-ng
# Python engines are installed automatically by setup.sh (faster-whisper, pyttsx3, mutagen)
```

## 8. Testing
```bash
cd backend && python -m pytest tests/ -v   # unit / capability tests
python capability_test.py                  # live API smoke test (backend must be running)
```
