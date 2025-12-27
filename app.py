# app.py
from __future__ import annotations

import os
import sys
from pathlib import Path


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _base_dir() -> Path:
    # If bundled, sys.executable is the PPC.exe path
    if _is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _ensure_ppc_dirs(base: Path) -> None:
    # PPC sandbox dirs
    for p in [
        base / "data",
        base / "data" / "work",
        base / "data" / "exports",
        base / "data" / "overrides",
        base / "data" / "logs",
        base / "tools",
    ]:
        p.mkdir(parents=True, exist_ok=True)


def _force_temp_into_sandbox(base: Path) -> None:
    # Helps any third-party lib that still uses tempfile
    t = (base / "data" / "work").resolve()
    os.environ["TMPDIR"] = str(t)
    os.environ["TEMP"] = str(t)
    os.environ["TMP"] = str(t)


def _force_qt_plugin_paths(base: Path) -> None:
    # Works for onedir and onefile.
    plugins = _resource_path(base, "PySide6/Qt/plugins").resolve()
    if plugins.exists():
        os.environ["QT_PLUGIN_PATH"] = str(plugins)

        platforms = plugins / "platforms"
        if platforms.exists():
            os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(platforms)



def _append_startup_log(logp: Path, line: str) -> None:
    try:
        logp.parent.mkdir(parents=True, exist_ok=True)
        with logp.open("a", encoding="utf-8") as f:
            f.write(line.rstrip() + "\n")
    except Exception:
        # Never block startup just because logging failed
        pass


def _resource_path(base: Path, rel: str) -> Path:
    # Works for onedir and onefile.
    meipass = getattr(sys, "_MEIPASS", None)
    if isinstance(meipass, str) and meipass:
        return Path(meipass) / rel
    return base / rel


def main() -> int:
    base = _base_dir()
    _ensure_ppc_dirs(base)

    logp = base / "data" / "logs" / "startup.log"
    try:
        logp.write_text("", encoding="utf-8")
    except Exception:
        pass

    _append_startup_log(logp, "PPC: starting")
    _append_startup_log(logp, f"PPC: base_dir={base}")

    _force_temp_into_sandbox(base)
    _append_startup_log(logp, "PPC: temp env set")

    _force_qt_plugin_paths(base)
    _append_startup_log(logp, "PPC: qt plugin paths set")

    _append_startup_log(logp, "PPC: importing PySide6 + ui_main")
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QIcon, QPixmap
    from PySide6.QtCore import Qt

    app = QApplication(sys.argv)

    # App icon (for window/taskbar)
    ico_path = _resource_path(base, "assets/ppc.ico")
    if ico_path.exists():
        app.setWindowIcon(QIcon(str(ico_path)))

    # Splash
    splash_path = _resource_path(base, "assets/splash.png")
    splash = None
    if splash_path.exists():
        from PySide6.QtWidgets import QSplashScreen
        pix = QPixmap(str(splash_path))
        if not pix.isNull():
            splash = QSplashScreen(pix, Qt.WindowStaysOnTopHint)
            splash.show()
            app.processEvents()

    _append_startup_log(logp, "PPC: creating MainWindow")
    from ui_main import MainWindow
    w = MainWindow()
    w.resize(1100, 700)
    w.show()

    # Close splash after the window is shown
    if splash is not None:
        splash.finish(w)

    _append_startup_log(logp, "PPC: entering event loop")
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
