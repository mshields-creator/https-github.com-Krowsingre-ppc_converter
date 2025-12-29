# app.py
from __future__ import annotations

import os
import sys
import random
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


def _resource_path(base: Path, rel: str) -> Path:
    # Works for onedir and onefile.
    meipass = getattr(sys, "_MEIPASS", None)
    if isinstance(meipass, str) and meipass:
        return Path(meipass) / rel
    return base / rel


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

    _append_startup_log(logp, "PPC: importing PySide6")
    from PySide6.QtWidgets import QApplication, QSplashScreen
    from PySide6.QtGui import QIcon, QPixmap, QPainter, QPen
    from PySide6.QtCore import Qt, QTimer, QRectF

    app = QApplication(sys.argv)

    # App icon (for window/taskbar)
    ico_path = _resource_path(base, "assets/ppc.ico")
    if ico_path.exists():
        app.setWindowIcon(QIcon(str(ico_path)))

    # ---- Splash (scaled, not fullscreen) with spinner + flavor text ----
    class SpinningSplash(QSplashScreen):
        def __init__(self, pix: QPixmap):
            super().__init__(pix, Qt.WindowStaysOnTopHint)
            self._angle = 0
            self._timer = QTimer(self)
            self._timer.timeout.connect(self._tick)
            self._timer.start(30)  # smooth enough

            self._spinner_size = 44
            self._margin = 18

            self._flavor_lines = [
                "Waking up the hamsters.",
                "Starting slowly. On purpose.",
                "Making sure the lights are on.",
                "Assembling good-ish intentions.",
                "Ensuring everything looks ready.",
                "Painting a happy little file-tree.",
                "Establishing a sense of confidence.",
                "Checking pockets for spare updates.",
                "Turning bugs into happy little features…",
                "Captain Kirk always. Talked... Like this.",
                "Making room for some shy forest critters…",
                "Looking for, uh, I mean, loading components.",
                "Putting everything where it belongs. Probably.",
                "Stretching before doing something complicated.",
                "Loading, with no erros, only happy little accidents…",
                "Just tucking in a cozy, little cabin... right about, there",
                "Prepping the UI with a smooth, even coat of our Liquid Clear…",
                "Initializing things that really should have been ready already.",
            ]
            self._flavor = random.choice(self._flavor_lines)

        def stop(self) -> None:
            if self._timer.isActive():
                self._timer.stop()

        def _tick(self) -> None:
            self._angle = (self._angle + 6) % 360
            self.update()

        def paintEvent(self, event) -> None:  # type: ignore[override]
            # Draw the splash image first
            super().paintEvent(event)

            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing, True)

            # Spinner (bottom-right)
            pen = QPen(Qt.white)  # splash is mostly dark
            pen.setWidth(4)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)

            spinner_size = self._spinner_size
            margin = self._margin
            x = self.width() - spinner_size - margin
            y = self.height() - spinner_size - margin
            rect = QRectF(x, y, spinner_size, spinner_size)

            start = int(self._angle * 16)
            span = int(120 * 16)  # 120 degree arc
            painter.drawArc(rect, start, span)

            # Flavor text (centered below title)
            text_width = self.width() * 0.8
            text_left = (self.width() - text_width) / 2

            # Vertical position: just below the PPC CONVERTER title
            # Adjust +20 / +30 if you want it higher or lower
            title_offset_y = self.height() * 0.58

            text_rect = QRectF(
                text_left,
                title_offset_y,
                text_width,
                40,
            )

            painter.setPen(QPen(Qt.white))

            from PySide6.QtGui import QFont
            font = painter.font()
            font.setWeight(QFont.DemiBold)
            painter.setFont(font)

            painter.drawText(text_rect, Qt.AlignHCenter | Qt.AlignVCenter, self._flavor)

    splash = None
    splash_path = _resource_path(base, "assets/splash.png")
    if splash_path.exists():
        pix = QPixmap(str(splash_path))
        if not pix.isNull():
            # Scale down so it is not fullscreen
            max_w, max_h = 820, 460
            if pix.width() > max_w or pix.height() > max_h:
                pix = pix.scaled(max_w, max_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)

            splash = SpinningSplash(pix)
            splash.show()
            app.processEvents()

    # Hold the window reference so it doesn't get GC'd
    holder: dict[str, object] = {}

    def show_main_window() -> None:
        _append_startup_log(logp, "PPC: creating MainWindow")
        from ui_main import MainWindow

        w = MainWindow()
        w.resize(1100, 700)
        w.show()
        holder["w"] = w

        if splash is not None:
            splash.stop()
            splash.finish(w)

    # Keep splash visible for ~4 seconds, then open the app
    _append_startup_log(logp, "PPC: scheduling MainWindow show (+4s splash linger)")
    QTimer.singleShot(4000, show_main_window)

    _append_startup_log(logp, "PPC: entering event loop")
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
