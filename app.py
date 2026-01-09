# app.py
from __future__ import annotations

import os
import sys
import traceback
import random
from pathlib import Path



APP_ORG = "Krowsingre"
APP_NAME = "PPC Converter"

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
    from PySide6.QtWidgets import QApplication, QSplashScreen, QMainWindow, QMdiArea, QMessageBox
    from PySide6.QtGui import QIcon, QPixmap, QPainter, QPen
    from PySide6.QtCore import Qt, QTimer, QRectF, QEvent

    app = QApplication(sys.argv)

    # App identity (helps Alt+Tab/taskbar label on Windows)
    app.setOrganizationName(APP_ORG)
    app.setApplicationName(APP_NAME)
    try:
        app.setApplicationDisplayName(APP_NAME)
    except Exception:
        pass
    try:
        # Windows taskbar grouping/labeling
        import ctypes  # type: ignore
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Krowsingre.PPCConverter")
    except Exception:
        pass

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
                "Waking up the 'hamsters'.",
                "I fight... for the users!",
                "It's bio-digital jazz, man!",
                "Starting slowly. On purpose.",
                "Assembling good-ish intentions.",
                "Painting a happy little file tree.",
                "Checking pockets for spare updates.",                
                "Establishing a sense of confidence.",
                "Ensuring everything works purrrfectly.",
                "Turning bugs into happy little features…",
                "Captain Kirk always. Talked... Like this.",
                "Looking for, uh, I mean, loading components.",
                "Making sure the lights are on. off. on. off.",
                "Stretching before doing something complicated.",
                "Making space for our shy, foresty, critter friends.",                
                "Putting everything back where it belongs. Probably.",
                "Loading, with no erros, only happy little accidents…",
                "Tucking in a cozy, little cabin... Right about, there.",
                "Prepping the UI with a smooth even coat of Liquid Clear…",
                "It's magic! And uh, yea, um ChatGPT... But, mostly magic!",
                "Initializing things that really should've been ready already.",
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
            # Preload preferences and (optionally) the locked template during the splash screen.
            # This runs in a background thread so the spinner keeps moving.
            # Results are forwarded to the first MainWindow instance via QApplication properties.
            try:
                from PySide6.QtCore import QObject, Signal, QThread, QSettings
                from PySide6.QtWidgets import QApplication
                from pathlib import Path

                class _PreloadTemplateWorker(QObject):
                    finished = Signal(dict)

                    def run(self) -> None:
                        res: dict = {"ok": False}

                        try:
                            settings = QSettings(APP_ORG, APP_NAME)

                            # Read preferences we care about at boot
                            theme = str(settings.value("prefs/theme_mode", "system") or "system").strip()
                            locked_template = str(settings.value("prefs/locked_template_path", "") or "").strip()
                            locked_outdir = str(settings.value("prefs/locked_output_dir", "") or "").strip()

                            res["prefs"] = {
                                "theme_mode": theme,
                                "locked_template_path": locked_template,
                                "locked_output_dir": locked_outdir,
                            }

                            # If no locked template, we're done.
                            if not locked_template:
                                res["skipped"] = True
                                self.finished.emit(res)
                                return

                            tp = Path(locked_template)
                            if not tp.exists() or not tp.is_file():
                                res["error"] = f"locked template missing: {tp}"
                                self.finished.emit(res)
                                return

                            # Import engine.reader here (during splash) so we can unzip before the UI shows.
                            from engine.reader import unzip_to_temp, list_all_files

                            state = unzip_to_temp(tp)
                            files = list_all_files(state.lms_root)

                            res.update(
                                {
                                    "ok": True,
                                    "path": str(tp),
                                    "reader_state": state,  # pass through to ui_main.py to reuse
                                    "raw_files": files,
                                    "raw_count": len(files),
                                }
                            )
                        except Exception as e:
                            res["error"] = str(e)

                        self.finished.emit(res)

                app = QApplication.instance()
                if app is not None:
                    # Seed a message list that ui_main will flush into the Log once it exists.
                    app.setProperty("ppc_startup_messages", ["Startup: reading saved preferences..."])

                    worker = _PreloadTemplateWorker()
                    thread = QThread()
                    worker.moveToThread(thread)

                    thread.started.connect(worker.run)

                    def _on_preload_done(res: dict) -> None:
                        try:
                            # Store full result for ui_main.py to consume.
                            app.setProperty("ppc_preloaded_template", res)

                            msgs = list(app.property("ppc_startup_messages") or [])
                            prefs = res.get("prefs") or {}

                            # Preference summary
                            try:
                                msgs.append(f"Startup: theme_mode={prefs.get('theme_mode', 'system')}")
                                lt = (prefs.get("locked_template_path") or "").strip()
                                lo = (prefs.get("locked_output_dir") or "").strip()
                                msgs.append(f"Startup: locked_template_path={'(none)' if not lt else lt}")
                                msgs.append(f"Startup: locked_output_dir={'(none)' if not lo else lo}")
                            except Exception:
                                pass

                            # Template preload status
                            if res.get("skipped"):
                                msgs.append("Startup: locked template preload skipped (no locked template set).")
                            elif res.get("ok"):
                                msgs.append(
                                    f"Startup: locked template unzipped during splash (files: {res.get('raw_count', 0)})."
                                )
                            else:
                                msgs.append(f"Startup: locked template preload failed ({res.get('error','unknown error')}).")

                            app.setProperty("ppc_startup_messages", msgs)
                        finally:
                            try:
                                thread.quit()
                            except Exception:
                                pass

                    worker.finished.connect(_on_preload_done)
                    thread.start()
            except Exception:
                # Never break startup if preload fails.
                pass
            app.processEvents()

    # ---- Tabbed host window (enables Windows → Navigation → New Tab) ----

    class TabHost(QMainWindow):
        """
        Hosts one or more MainWindow instances.

        - If there is only 1 instance, it is embedded directly as the central widget (no tab UI, no inner titlebar).
        - If there are 2+ instances, a QMdiArea in TabbedView is used (tabs shown; closable only when >1).
        """
        def __init__(self):
            super().__init__()
            self.setWindowTitle(APP_NAME)
            self._single: "MainWindow|None" = None
            self._mdi: "QMdiArea|None" = None

        def _on_subwindow_destroyed(self, *args) -> None:
            # Trigger cleanup after a subwindow is closed via the tab bar close button.
            QTimer.singleShot(0, self._post_tab_close_cleanup)

        def _ensure_mdi(self) -> "QMdiArea":
            if self._mdi is not None:
                return self._mdi

            mdi = QMdiArea()
            mdi.setViewMode(QMdiArea.TabbedView)
            mdi.setTabsMovable(True)
            mdi.setTabsClosable(True)  # we will toggle based on count
            self._mdi = mdi
            self.setCentralWidget(mdi)
            return mdi

        def _subwindow_count(self) -> int:
            if self._mdi is None:
                return 0
            try:
                return len(self._mdi.subWindowList())
            except Exception:
                return 0

        def _update_tabs_closable(self) -> None:
            if self._mdi is None:
                return
            n = self._subwindow_count()
            self._mdi.setTabsClosable(n > 1)

        def _wrap_single_into_tabs(self) -> None:
            # Move the current single embedded MainWindow into the tab host.
            if self._single is None:
                return
            mdi = self._ensure_mdi()

            w = self._single
            self._single = None

            # Ensure it can be embedded
            w.setWindowFlags(Qt.Widget)

            sub = mdi.addSubWindow(w)

            try:
                sub.setAttribute(Qt.WA_DeleteOnClose, True)
                sub.destroyed.connect(self._on_subwindow_destroyed)
            except Exception:
                pass
            # In TabbedView, the subwindow title becomes the tab label.
            try:
                sub.setWindowTitle(w.windowTitle())
            except Exception:
                pass

            # Hide the subwindow frame/titlebar so we do not get double window chrome.
            try:
                sub.setWindowFlags(Qt.FramelessWindowHint)
            except Exception:
                pass

            w.show()
            self._update_tabs_closable()

        def _unwrap_last_tab_to_single(self) -> None:
            if self._mdi is None:
                return
            subs = self._mdi.subWindowList()
            if len(subs) != 1:
                return

            sub = subs[0]
            w = sub.widget()
            if w is None:
                return

            try:
                sub.setWidget(None)
            except Exception:
                pass
            try:
                sub.close()
            except Exception:
                pass

            # Replace MDI with single widget
            self._mdi.deleteLater()
            self._mdi = None

            self._single = w  # type: ignore[assignment]
            try:
                w.setWindowFlags(Qt.Widget)
            except Exception:
                pass
            self.setCentralWidget(w)
            w.show()

        def add_new_tab(self):
            from ui_main import MainWindow

            # First instance: embed directly (no tabs)
            if self._single is None and self._mdi is None:
                w = MainWindow()
                w.setWindowFlags(Qt.Widget)
                self._single = w
                self.setCentralWidget(w)
                w.show()
                return w

            # Second instance: move single into tab host first
            if self._mdi is None and self._single is not None:
                self._wrap_single_into_tabs()

            mdi = self._ensure_mdi()
            w = MainWindow()
            w.setWindowFlags(Qt.Widget)
            sub = mdi.addSubWindow(w)

            try:
                sub.setAttribute(Qt.WA_DeleteOnClose, True)
                sub.destroyed.connect(self._on_subwindow_destroyed)
            except Exception:
                pass

            try:
                sub.setWindowTitle(w.windowTitle())
            except Exception:
                pass

            try:
                sub.setWindowFlags(Qt.FramelessWindowHint)
            except Exception:
                pass

            w.show()
            try:
                mdi.setActiveSubWindow(sub)
            except Exception:
                pass

            self._update_tabs_closable()
            return w

        def close_active_tab(self) -> None:
            # Only close a tab if there are 2+; otherwise close the whole app.
            if self._mdi is None:
                self.close()
                return
            if self._subwindow_count() <= 1:
                self.close()
                return
            sub = self._mdi.activeSubWindow()
            if sub is not None:
                sub.close()
            QTimer.singleShot(0, self._post_tab_close_cleanup)

        def _post_tab_close_cleanup(self) -> None:
            # After a tab closes, update closability and unwrap to single if only one remains.
            if self._mdi is None:
                return
            self._update_tabs_closable()
            if self._subwindow_count() == 1:
                self._unwrap_last_tab_to_single()



    # Hold references so nothing gets GC'd
    holder: dict[str, object] = {}

    def show_main_window() -> None:
        _append_startup_log(logp, "PPC: creating TabHost/MainWindow")
        host = None
        try:
            host = TabHost()
            try:
                host.setWindowTitle(APP_NAME)
            except Exception:
                pass
            host.resize(1100, 700)
            host.show()
            holder["host"] = host
            try:
                app.setProperty("ppc_tab_host", host)
            except Exception:
                pass

            # First tab
            w = host.add_new_tab()
            holder["w"] = w

        except Exception as e:
            _append_startup_log(logp, "PPC: ERROR while creating main window")
            _append_startup_log(logp, traceback.format_exc())

            # Ensure splash isn't left hanging on failure
            if splash is not None:
                try:
                    splash.stop()
                except Exception:
                    pass
                try:
                    splash.close()
                except Exception:
                    pass

            try:
                QMessageBox.critical(
                    None,
                    APP_NAME,
                    "The app failed to start.\\n\\n"
                    f"{e}\\n\\n"
                    "See the startup log for details."
                )
            except Exception:
                pass

            try:
                app.quit()
            except Exception:
                pass
            return

        # Normal success path: close splash cleanly
        if splash is not None and host is not None:
            try:
                splash.stop()
                splash.finish(host)
            except Exception:
                try:
                    splash.close()
                except Exception:
                    pass


    # Keep splash visible for ~4 seconds, then open the app
    if splash is not None:
        _append_startup_log(logp, "PPC: scheduling MainWindow show (+4s splash linger)")
        QTimer.singleShot(4000, show_main_window)
    else:
        show_main_window()

    _append_startup_log(logp, "PPC: entering event loop")
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())