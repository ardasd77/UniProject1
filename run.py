"""Локальный запуск: python run.py (слушает только 127.0.0.1).

python run.py --open — дополнительно открыть приложение в браузере
(так делает start.bat).
"""
import os
import sys
import threading
import webbrowser

from dotenv import load_dotenv

load_dotenv()

from app import create_app  # noqa: E402

app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    # при FLASK_DEBUG=1 Flask перезапускает процесс; браузер открываем один раз
    if "--open" in sys.argv and not os.environ.get("WERKZEUG_RUN_MAIN"):
        threading.Timer(1.5, webbrowser.open, [f"http://127.0.0.1:{port}"]).start()
    app.run(
        host="127.0.0.1",
        port=port,
        debug=os.environ.get("FLASK_DEBUG") == "1",
    )
