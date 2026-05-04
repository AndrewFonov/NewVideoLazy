from __future__ import annotations

import faulthandler
import os
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from video_lazy_editor.core.logging_config import configure_logging
from video_lazy_editor.core.paths import app_root, resource_path
from video_lazy_editor.ui.main_window import MainWindow

_CRASH_LOG_HANDLE = None


def main() -> int:
    # Windows backend is more stable than Qt FFmpeg backend for window dragging on some GPUs.
    if os.name == "nt":
        os.environ.setdefault("QT_MEDIA_BACKEND", "windows")

    logs_dir = app_root() / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    global _CRASH_LOG_HANDLE
    _CRASH_LOG_HANDLE = (logs_dir / "crash.log").open("a", encoding="utf-8")
    faulthandler.enable(file=_CRASH_LOG_HANDLE, all_threads=True)

    icon_path = resource_path("icon.ico")

    app = QApplication(sys.argv)
    app_icon = QIcon(str(icon_path)) if icon_path.exists() else QIcon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    configure_logging(log_dir=logs_dir)
    window = MainWindow()
    if not app_icon.isNull():
        window.setWindowIcon(app_icon)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
