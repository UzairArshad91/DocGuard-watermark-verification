"""Start DocGuard: python -m docguard [--demo]"""

import argparse
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QApplication, QMessageBox

from . import demo
from .application import Application, default_home, load_env
from .errors import DocGuardError
from .ui.window import MainWindow


def main() -> int:
    parser = argparse.ArgumentParser(prog="docguard", description="Encrypted document vault")
    parser.add_argument("--demo", action="store_true", help="use sample data in its own folder")
    options = parser.parse_args()

    load_env(Path(__file__).resolve().parents[2] / ".env")  # The project folder.
    home = default_home()
    if options.demo:
        home = home.with_name(home.name + "-demo")
    home.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            RotatingFileHandler(
                home / "docguard.log", maxBytes=500_000, backupCount=2, encoding="utf-8"
            )
        ],
    )

    qt = QApplication(sys.argv)
    qt.setStyle("Fusion")
    lock = QLockFile(str(home / "docguard.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(None, "DocGuard", "DocGuard is already running.")
        return 1
    try:
        app = Application(home)
        if options.demo:
            demo.fill(app)
    except DocGuardError as exc:
        QMessageBox.critical(None, "DocGuard cannot start", str(exc))
        return 1
    app.editing.start()
    app.alerts.start()
    window = MainWindow(app, demo.HINT if options.demo else "")
    window.show()
    try:
        return qt.exec()
    finally:
        app.alerts.stop()
        app.editing.stop()


if __name__ == "__main__":
    sys.exit(main())
