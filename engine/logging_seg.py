#logging_seg.py
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal, QSettings, QTimer


VIEW_STARTUP = "startup"
VIEW_RUNTIME = "runtime"
VIEW_ERROR = "error"

DEFAULT_VIEWS = (VIEW_STARTUP, VIEW_RUNTIME, VIEW_ERROR)


@dataclass
class LogRecord:
    ts: str
    level: str
    view: str
    msg: str


class SegmentedLogManager(QObject):
    """
    - Keeps three in-memory buffers (startup/runtime/error)
    - Emits lines for UI to display in the currently selected view
    - Appends ALL lines to a disk log file
    - Limits UI buffer size (auto clears old content) while disk grows
    """

    ui_line = Signal(str)  # emitted with already formatted line
    ui_line_view = Signal(str, str)  # (view, line) for UI routing
    ui_clear_view = Signal(str)  # view name to clear

    def __init__(
        self,
        settings: QSettings,
        log_dir: Path,
        ui_max_lines: int = 300,
        disk_filename: str = "ppcs_converter.log",
        flush_interval_ms: int = 500,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._ui_max_lines = max(50, int(ui_max_lines))
        self._buffers: dict[str, list[str]] = {k: [] for k in DEFAULT_VIEWS}
        self._active_view = str(self._settings.value("log/view", VIEW_STARTUP)).strip().lower()
        self._phase = VIEW_STARTUP  # routing default for appendPlainText

        log_dir.mkdir(parents=True, exist_ok=True)
        self._disk_path = log_dir / disk_filename

        self._pending_disk: list[str] = []
        self._flush_timer = QTimer(self)
        self._flush_timer.setInterval(int(flush_interval_ms))
        self._flush_timer.timeout.connect(self._flush_to_disk)
        self._flush_timer.start()

    # ----------------------------
    # View selection and persistence
    # ----------------------------
    def set_active_view(self, view: str) -> None:
        view = view.strip().lower()
        if view not in self._buffers:
            view = VIEW_RUNTIME
        self._active_view = view
        try:
            self._settings.setValue("log/view", view)
        except Exception:
            pass

    def active_view(self) -> str:
        return self._active_view

    def get_buffer_text(self, view: Optional[str] = None) -> str:
        v = (view or self._active_view).strip().lower()
        if v not in self._buffers:
            v = VIEW_RUNTIME
        return "".join(self._buffers[v])

    
    # ----------------------------
    # Compatibility API (legacy UI calls)
    # ----------------------------
    def set_phase(self, phase: str) -> None:
        phase = (phase or "").strip().lower()
        if phase in {VIEW_STARTUP, VIEW_RUNTIME}:
            self._phase = phase

    def appendPlainText(self, text: str, source: str | None = None) -> None:  # noqa: N802
        """Drop-in for legacy UI router.

        Routes messages into startup/runtime/errors buffers and disk.
        """
        if text is None:
            return
        msg = str(text)
        src = (source or "").strip().lower()

        # Explicit routing by source
        if src in {"errors", "error", "stderr"}:
            self.error(msg)
            return
        if src in {"startup", "boot"}:
            self.startup(msg)
            return
        if src in {"runtime", "info", "stdout"}:
            self.info(msg)
            return

        # Heuristic error detection
        lowered = msg.lower()
        if "traceback (most recent call last)" in lowered or "error:" in lowered or "exception" in lowered:
            self.error(msg)
            return

        # Phase-based default routing
        if self._phase == VIEW_STARTUP:
            self.startup(msg)
        else:
            self.info(msg)

    def clear(self) -> None:
        for v in list(self._buffers.keys()):
            self._buffers[v].clear()
            try:
                self.ui_clear_view.emit(v)
            except Exception:
                pass

    def blockSignals(self, block: bool) -> None:  # noqa: N802
        # Present for compatibility with legacy UI router; the manager itself doesn't rely on it.
        try:
            super().blockSignals(block)
        except Exception:
            pass

# ----------------------------
    # Logging API
    # ----------------------------
    def startup(self, msg: str) -> None:
        self._write("INFO", VIEW_STARTUP, msg)

    def info(self, msg: str) -> None:
        self._write("INFO", VIEW_RUNTIME, msg)

    def warn(self, msg: str) -> None:
        self._write("WARN", VIEW_RUNTIME, msg)

    def error(self, msg: str) -> None:
        self._write("ERROR", VIEW_ERROR, msg)

    def exception(self, msg: str) -> None:
        # same as error, but keeps name obvious
        self._write("EXC", VIEW_ERROR, msg)

    # ----------------------------
    # Internals
    # ----------------------------
    def _write(self, level: str, view: str, msg: str) -> None:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        clean = msg.rstrip("\n")
        line = f"[{ts}] [{level}] [{view}] {clean}\n"

        # disk always gets everything
        self._pending_disk.append(line)

        # UI buffers get per-view lines, but trimmed
        buf = self._buffers[view]
        buf.append(line)

        # trim by lines to enforce "clears as new content populates"
        if len(buf) > self._ui_max_lines:
            overflow = len(buf) - self._ui_max_lines
            del buf[:overflow]

        # emit for UI routing (all views)
        try:
            self.ui_line_view.emit(view, line)
        except Exception:
            pass

        # legacy: active-view-only line
        if view == self._active_view:
            self.ui_line.emit(line)

    def _flush_to_disk(self) -> None:
        if not self._pending_disk:
            return
        try:
            # append text, create if missing
            self._disk_path.parent.mkdir(parents=True, exist_ok=True)
            with self._disk_path.open("a", encoding="utf-8", newline="") as f:
                f.writelines(self._pending_disk)
        except Exception:
            # avoid crashing logger on disk issues
            pass
        finally:
            self._pending_disk.clear()

    def close(self) -> None:
        self._flush_to_disk()
        self._flush_timer.stop()
