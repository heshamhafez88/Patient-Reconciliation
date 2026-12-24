import ctypes
import logging
import os
import socket
import sys
import threading
import time
import traceback
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = DATA_DIR / "desktop_app.log"


def _setup_streams_and_logging():
    """Ensure pythonw.exe (where stdout/stderr are None) never crashes uvicorn or logging."""
    if sys.stdout is None or sys.stderr is None:
        log_stream = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_stream
        if sys.stderr is None:
            sys.stderr = log_stream

    logging.basicConfig(
        filename=str(LOG_FILE),
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        encoding="utf-8",
    )


def _show_error_box(title: str, message: str):
    try:
        ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
    except Exception:
        pass


_setup_streams_and_logging()

import uvicorn
import webview

from app.config import APP_NAME, SERVER_PORT
from app.database import init_db
from app.main import app


def get_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def find_free_port(preferred: int = SERVER_PORT) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("0.0.0.0", 0))
        return s.getsockname()[1]


def wait_for_server(port: int, timeout: float = 12.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def main():
    logging.info("Starting desktop application...")
    init_db()
    port = find_free_port(SERVER_PORT)
    lan_ip = get_local_ip()
    logging.info("Selected port: %s | LAN URL: http://%s:%s", port, lan_ip, port)

    server_error = []

    config = uvicorn.Config(
        app,
        host="0.0.0.0",
        port=port,
        log_level="warning",
        log_config=None,
        access_log=False,
    )
    server = uvicorn.Server(config)

    def run_server():
        try:
            server.run()
        except Exception:
            err = traceback.format_exc()
            server_error.append(err)
            logging.error("Uvicorn server crashed:\n%s", err)

    t = threading.Thread(target=run_server, daemon=True)
    t.start()

    if not wait_for_server(port, timeout=12.0):
        detail = server_error[0] if server_error else "انتهت مهلة تشغيل الخادم المحلي."
        raise RuntimeError(f"تعذر تشغيل خادم التطبيق المحلي:\n{detail}")

    url = f"http://127.0.0.1:{port}/"
    logging.info("Opening PyWebView window at %s", url)

    icon_path = BASE_DIR / "app_icon.ico"
    window = webview.create_window(
        title=APP_NAME,
        url=url,
        width=1360,
        height=840,
        min_size=(1024, 680),
        text_select=True,
        confirm_close=False,
        hidden=False,
        focus=True,
    )

    def _on_start():
        try:
            window.show()
            window.restore()
            logging.info("PyWebView window shown and focused.")
        except Exception as exc:
            logging.warning("Could not force show/restore window: %s", exc)

    try:
        webview.start(
            func=_on_start,
            debug=False,
            icon=str(icon_path) if icon_path.exists() else None,
        )
    finally:
        server.should_exit = True
        logging.info("Application closed cleanly.")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        tb = traceback.format_exc()
        logging.critical("Fatal error:\n%s", tb)
        _show_error_box(
            "خطأ في تشغيل نظام متابعة مرضى التعهدات",
            f"تعذر فتح التطبيق.\n\nيرجى مراجعة ملف السجل:\n{LOG_FILE}\n\nالتفاصيل:\n{tb[-600:]}",
        )
