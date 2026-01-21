# ui_main.py
from __future__ import annotations

from dataclasses import dataclass

from pathlib import Path

from engine.logging_seg import SegmentedLogManager, VIEW_STARTUP, VIEW_RUNTIME, VIEW_ERROR
from engine.schema_constants import COURSE_OVERVIEW_BUCKETS, WEEK_BUCKETS


import contextlib
import html as _html
from html.parser import HTMLParser
import io
import json
import os
import runpy
import shutil
import sys
import traceback
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from xml.dom import minidom
import xml.etree.ElementTree as ET

from PySide6.QtCore import QObject, QThread, Signal, Qt, QUrl, QSettings, QStandardPaths, QTimer, QProcess
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QDesktopServices,
    QImageReader,
    QKeySequence,
    QPalette,
    QPixmap,
    QShortcut,
    QTextCursor,
    QTextDocument,
    QPainter,
    QPen
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMdiArea,
    QMenu,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QComboBox,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QTextBrowser,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
    QFormLayout,
    QDialog,
    QDialogButtonBox,
    QCheckBox,
    QRadioButton,
    QButtonGroup,
    QGroupBox,
    QGridLayout,
)

APP_ORG = "Krowsingre"
APP_NAME = "PPC Converter"
APP_VERSION = "0.0.0-prealpha"  # not beta yet

GITHUB_URL = "https://github.com/Krowsingre/ppcs-converter"


@dataclass
class Preferences:
    theme_mode: str = "system"
    locked_template_path: str = ""
    locked_converted_dir: str = ""
    auto_apply_locked_template: bool = False

    # Prompts / review UX
    prompt_duplicate_review: bool = True
    prompt_org_suggestions: bool = True

    # Persisted user decisions for duplicate detection (JSON string; list/dict schema handled by engine)
    duplicate_ignore_rules_json: str = "[]"

    # Converted options
    auto_subfolder_per_conversion: bool = True
    converted_naming_mode: str = "from_input"  # "from_input" or "fixed"
    fixed_converted_name: str = "converted.imscc"
    dev_mode: bool = False
    
    # Session autosave
    autosave_enabled: bool = False
    autosave_interval_minutes: int = 5



class PreferencesDialog(QDialog):
    applied = Signal(object)  # emits Preferences object without closing

    def __init__(self, parent: QWidget | None = None, prefs: Preferences | None = None):
        super().__init__(parent)
        self.setWindowTitle(APP_NAME)

        self._initial_prefs = prefs or Preferences()

        layout = QFormLayout(self)

        # Theme
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(["System", "Dark", "Light"])
        current = (self._initial_prefs.theme_mode or "system").strip().lower()
        if current == "dark":
            self.theme_combo.setCurrentText("Dark")
        elif current == "light":
            self.theme_combo.setCurrentText("Light")
        else:
            self.theme_combo.setCurrentText("System")
        layout.addRow("Theme:", self.theme_combo)        # Locked template + Converted dir (with Browse/Clear)
        self.template_edit = QLineEdit(self._initial_prefs.locked_template_path)
        self.template_edit.setMinimumWidth(520)
        self.template_edit.setReadOnly(True)
        tmpl_row = QWidget()
        tmpl_row_l = QHBoxLayout(tmpl_row)
        tmpl_row_l.setContentsMargins(0, 0, 0, 0)
        self.template_browse_btn = QPushButton("Browse...")
        self.template_browse_btn.clicked.connect(self._browse_locked_template)
        self.template_clear_btn = QPushButton("Clear")
        self.template_clear_btn.clicked.connect(self._clear_locked_template)
        tmpl_row_l.addWidget(self.template_edit, 1)
        tmpl_row_l.addWidget(self.template_browse_btn)
        tmpl_row_l.addWidget(self.template_clear_btn)
        layout.addRow("Locked Populi template (optional):", tmpl_row)

        self.converted_dir_edit = QLineEdit(self._initial_prefs.locked_converted_dir)
        self.converted_dir_edit.setReadOnly(True)
        out_row = QWidget()
        out_row_l = QHBoxLayout(out_row)
        out_row_l.setContentsMargins(0, 0, 0, 0)
        self.converted_dir_browse_btn = QPushButton("Browse...")
        self.converted_dir_browse_btn.clicked.connect(self._browse_locked_converted_folder)
        self.converted_dir_clear_btn = QPushButton("Clear")
        self.converted_dir_clear_btn.clicked.connect(self._clear_locked_converted_folder)
        out_row_l.addWidget(self.converted_dir_edit, 1)
        out_row_l.addWidget(self.converted_dir_browse_btn)
        out_row_l.addWidget(self.converted_dir_clear_btn)
        layout.addRow("Locked Converted folder (optional):", out_row)

        # Auto subfolder per conversion
        self.subfolder_cb = QCheckBox("Automatically create a subfolder for each conversion")
        self.subfolder_cb.setChecked(bool(self._initial_prefs.auto_subfolder_per_conversion))
        layout.addRow(self.subfolder_cb)

        # Converted naming
        naming_box = QGroupBox("Converted naming")
        naming_layout = QFormLayout(naming_box)

        self.rb_name_from_input = QRadioButton("Name from input: cnvrt_<inputfilename>.imscc")
        self.rb_name_fixed = QRadioButton("Use fixed default name:")

        self.name_group = QButtonGroup(self)
        self.name_group.addButton(self.rb_name_from_input)
        self.name_group.addButton(self.rb_name_fixed)

        if self._initial_prefs.converted_naming_mode == "fixed":
            self.rb_name_fixed.setChecked(True)
        else:
            self.rb_name_from_input.setChecked(True)

        self.fixed_name_edit = QLineEdit(self._initial_prefs.fixed_converted_name or "converted.imscc")
        self.fixed_name_edit.setEnabled(self.rb_name_fixed.isChecked())
        self.rb_name_fixed.toggled.connect(lambda checked: self.fixed_name_edit.setEnabled(checked))

        naming_layout.addRow(self.rb_name_from_input)
        naming_layout.addRow(self.rb_name_fixed, self.fixed_name_edit)

        layout.addRow(naming_box)

        # Developer mode
        self.dev_mode_cb = QCheckBox("Developer mode")
        try:
            self.dev_mode_cb.setChecked(bool(getattr(self._initial_prefs, "dev_mode", False)))
        except Exception:
            self.dev_mode_cb.setChecked(False)
        self.dev_mode_cb.stateChanged.connect(self._mark_dirty)
        layout.addRow(self.dev_mode_cb)

        # Session autosave
        self.autosave_cb = QCheckBox("Enable session autosave")
        try:
            self.autosave_cb.setChecked(bool(getattr(self._initial_prefs, 'autosave_enabled', False)))
        except Exception:
            self.autosave_cb.setChecked(False)
        self.autosave_cb.toggled.connect(self._mark_dirty)
        layout.addRow(self.autosave_cb)

        self.autosave_interval_combo = QComboBox()
        self.autosave_interval_combo.addItems(['1', '2', '5', '10', '15', '30'])
        try:
            cur_min = int(getattr(self._initial_prefs, 'autosave_interval_minutes', 5) or 5)
        except Exception:
            cur_min = 5
        if str(cur_min) in [self.autosave_interval_combo.itemText(i) for i in range(self.autosave_interval_combo.count())]:
            self.autosave_interval_combo.setCurrentText(str(cur_min))
        else:
            self.autosave_interval_combo.setCurrentText('5')
        self.autosave_interval_combo.currentIndexChanged.connect(self._mark_dirty)
        layout.addRow('Autosave interval (minutes):', self.autosave_interval_combo)

        def _sync_autosave_enabled() -> None:
            self.autosave_interval_combo.setEnabled(self.autosave_cb.isChecked())

        self.autosave_cb.toggled.connect(_sync_autosave_enabled)
        _sync_autosave_enabled()

        # Prompts / review UX
        self.prompt_dupes_cb = QCheckBox("Prompt to review potential duplicate resources")
        self.prompt_dupes_cb.setChecked(bool(getattr(self._initial_prefs, "prompt_duplicate_review", True)))
        self.prompt_dupes_cb.toggled.connect(self._mark_dirty)
        layout.addRow(self.prompt_dupes_cb)

        self.prompt_org_cb = QCheckBox("Prompt to review organization placement suggestions")
        self.prompt_org_cb.setChecked(bool(getattr(self._initial_prefs, "prompt_org_suggestions", True)))
        self.prompt_org_cb.toggled.connect(self._mark_dirty)
        layout.addRow(self.prompt_org_cb)


        # Buttons: OK / Cancel / Apply
        self.button_box = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.Apply
        )
        self.apply_btn = self.button_box.button(QDialogButtonBox.Apply)
        self.apply_btn.setEnabled(False)

        self.clear_prefs_btn = self.button_box.addButton("Clear Preferences", QDialogButtonBox.ResetRole)
        self.clear_prefs_btn.clicked.connect(self._on_clear_preferences_clicked)
        layout.addRow(self.button_box)

        # enable Apply when anything changes
        self.theme_combo.currentIndexChanged.connect(self._mark_dirty)
        self.template_edit.textChanged.connect(self._mark_dirty)
        self.converted_dir_edit.textChanged.connect(self._mark_dirty)
        self.subfolder_cb.toggled.connect(self._mark_dirty)

        self.rb_name_from_input.toggled.connect(self._mark_dirty)
        self.rb_name_fixed.toggled.connect(self._mark_dirty)
        self.fixed_name_edit.textChanged.connect(self._mark_dirty)

        self.button_box.accepted.connect(self._on_ok_clicked)
        self.button_box.rejected.connect(self.reject)
        self.apply_btn.clicked.connect(self._on_apply_clicked)

    def _browse_locked_template(self) -> None:
        start_dir = ""
        try:
            cur = (self.template_edit.text() or "").strip()
            if cur:
                start_dir = str(Path(cur).parent)
        except Exception:
            start_dir = ""

        p, _ = QFileDialog.getOpenFileName(
            self,
            "Select Populi Cartridge Template (.imscc)",
            start_dir,
            "Cartridge (*.imscc)",
        )
        if p:
            self.template_edit.setText(p)
            self._mark_dirty()

    def _browse_locked_converted_folder(self) -> None:
        start_dir = ""
        try:
            cur = (self.converted_dir_edit.text() or "").strip()
            if cur:
                start_dir = cur
        except Exception:
            start_dir = ""

        p = QFileDialog.getExistingDirectory(
            self,
            "Select Default Converted Folder",
            start_dir,
        )
        if p:
            self.converted_dir_edit.setText(p)
            self._mark_dirty()

    def _clear_locked_template(self) -> None:
        if self.template_edit.text().strip():
            self.template_edit.clear()
            self._mark_dirty()

    def _clear_locked_converted_folder(self) -> None:
        if self.converted_dir_edit.text().strip():
            self.converted_dir_edit.clear()
            self._mark_dirty()

    def _on_clear_preferences_clicked(self) -> None:
        resp = QMessageBox.question(
            self,
            "Clear Preferences",
            "This will clear all saved preferences and restore defaults. Continue?",
        )
        if resp != QMessageBox.StandardButton.Yes:
            return

        try:
            s = QSettings(APP_ORG, APP_NAME)
            s.beginGroup("prefs")
            s.remove("")
            s.endGroup()
        except Exception:
            pass

        # Reset UI controls to defaults
        self.theme_combo.setCurrentText("System")
        self.template_edit.clear()
        self.converted_dir_edit.clear()
        self.subfolder_cb.setChecked(True)

        self.rb_name_from_input.setChecked(True)
        self.fixed_name_edit.setText("converted.imscc")
        self.fixed_name_edit.setEnabled(False)

        try:
            self.dev_mode_cb.setChecked(False)
        except Exception:
            pass

        # Reset prompt toggles (defaults)
        try:
            self.prompt_dupes_cb.setChecked(True)
        except Exception:
            pass
        try:
            self.prompt_org_cb.setChecked(True)
        except Exception:
            pass

        # Clear persisted duplicate ignore rules for this app profile
        try:
            setattr(self._initial_prefs, "duplicate_ignore_rules_json", "[]")
        except Exception:
            pass


        # Apply immediately (keeps dialog open)
        self._emit_applied()

    def _mark_dirty(self) -> None:
        if self.apply_btn is not None:
            self.apply_btn.setEnabled(True)

    def get_prefs(self) -> Preferences:
        t = self.theme_combo.currentText().strip().lower()
        if t not in {"system", "dark", "light"}:
            t = "system"

        converted_naming_mode = "fixed" if self.rb_name_fixed.isChecked() else "from_input"
        fixed_name = (self.fixed_name_edit.text() or "converted.imscc").strip()
        if not fixed_name.lower().endswith(".imscc"):
            fixed_name += ".imscc"

        return Preferences(
            theme_mode=t,
            locked_template_path=self.template_edit.text().strip(),
            locked_converted_dir=self.converted_dir_edit.text().strip(),

            # Prompts / review UX
            prompt_duplicate_review=self.prompt_dupes_cb.isChecked(),
            prompt_org_suggestions=self.prompt_org_cb.isChecked(),

            # Duplicate ignore rules (persisted)
            duplicate_ignore_rules_json=str(getattr(self._initial_prefs, "duplicate_ignore_rules_json", "[]")),

            auto_subfolder_per_conversion=self.subfolder_cb.isChecked(),
            converted_naming_mode=converted_naming_mode,
            fixed_converted_name=fixed_name,
            dev_mode=self.dev_mode_cb.isChecked(),
            autosave_enabled=self.autosave_cb.isChecked(),
            autosave_interval_minutes=int(self.autosave_interval_combo.currentText() or '5'),
        )

    def _emit_applied(self) -> None:
        prefs = self.get_prefs()
        self.applied.emit(prefs)
        if self.apply_btn is not None:
            self.apply_btn.setEnabled(False)

    def _on_apply_clicked(self) -> None:
        self._emit_applied()

    def _on_ok_clicked(self) -> None:
        self._emit_applied()
        self.accept()


def load_preferences() -> Preferences:
    """Load persisted preferences.

    All accessibility-related options were removed by request.
    """
    s = QSettings(APP_ORG, APP_NAME)
    return Preferences(
        theme_mode=str(s.value("prefs/theme_mode", "system")),
        locked_template_path=str(s.value("prefs/locked_template_path", "")),
        locked_converted_dir=str(s.value("prefs/locked_converted_dir", "")),

        # Prompts / review UX
        prompt_duplicate_review=bool(int(str(s.value("prefs/prompt_duplicate_review", "1")))),
        prompt_org_suggestions=bool(int(str(s.value("prefs/prompt_org_suggestions", "1")))),

        # Duplicate ignore rules (persisted)
        duplicate_ignore_rules_json=str(s.value("prefs/duplicate_ignore_rules_json", "[]")),

        auto_subfolder_per_conversion=bool(int(str(s.value("prefs/auto_subfolder_per_conversion", "1")))),
        converted_naming_mode=str(s.value("prefs/converted_naming_mode", "from_input")),
        fixed_converted_name=str(s.value("prefs/fixed_converted_name", "converted.imscc")),
        dev_mode=bool(int(str(s.value("prefs/dev_mode", "0")))),
        autosave_enabled=bool(int(str(s.value('prefs/autosave_enabled', '0')))),
        autosave_interval_minutes=int(str(s.value('prefs/autosave_interval_minutes', '5'))),
    )








    



def save_preferences(p: Preferences) -> None:
    s = QSettings(APP_ORG, APP_NAME)
    s.setValue("prefs/theme_mode", p.theme_mode)
    s.setValue("prefs/locked_template_path", p.locked_template_path)
    s.setValue("prefs/locked_converted_dir", p.locked_converted_dir)
    # Prompts / review UX
    s.setValue("prefs/prompt_duplicate_review", "1" if getattr(p, "prompt_duplicate_review", True) else "0")
    s.setValue("prefs/prompt_org_suggestions", "1" if getattr(p, "prompt_org_suggestions", True) else "0")

    # Duplicate ignore rules (persisted)
    s.setValue("prefs/duplicate_ignore_rules_json", getattr(p, "duplicate_ignore_rules_json", "[]"))
    s.setValue("prefs/auto_subfolder_per_conversion", "1" if p.auto_subfolder_per_conversion else "0")
    s.setValue("prefs/converted_naming_mode", p.converted_naming_mode)
    s.setValue("prefs/fixed_converted_name", p.fixed_converted_name)
    s.setValue("prefs/dev_mode", "1" if getattr(p, "dev_mode", False) else "0")
    s.setValue('prefs/autosave_enabled', '1' if getattr(p, 'autosave_enabled', False) else '0')
    s.setValue('prefs/autosave_interval_minutes', str(int(getattr(p, 'autosave_interval_minutes', 5) or 5)))
def apply_theme(app: QApplication, mode: str) -> None:
    """Apply theme in a way that keeps selection highlighting stable.

    Lock rules:
      - Do not use global stylesheets (they can break selection + native widgets on Windows).
      - Force the Fusion style so palette selection colors apply consistently.
      - Always set both Active and Inactive Highlight roles so selection stays visible.
    """
    if app is None:
        return

    # Hard lock: never allow an app-wide stylesheet to persist.
    try:
        if app.styleSheet():
            app.setStyleSheet("")
    except Exception:
        pass

    # Hard lock: force Fusion for consistent palette behavior across platforms.
    try:
        if (app.style() is None) or (str(app.style().objectName()).lower() != "fusion"):
            app.setStyle("Fusion")
    except Exception:
        pass

    mode = (mode or "system").strip().lower()

    def _luma(c: QColor) -> float:
        # Relative luminance-ish (good enough for light/dark guess).
        return 0.2126 * c.red() + 0.7152 * c.green() + 0.0722 * c.blue()

    def _set_selection(pal: QPalette, bg: QColor, fg: QColor) -> None:
        # Set both Active and Inactive so selection remains visible when focus moves.
        for grp in (QPalette.Active, QPalette.Inactive):
            pal.setColor(grp, QPalette.Highlight, bg)
            pal.setColor(grp, QPalette.HighlightedText, fg)

    if mode == "dark":
        pal = QPalette()
        pal.setColor(QPalette.Window, QColor(30, 30, 30))
        pal.setColor(QPalette.WindowText, QColor(220, 220, 220))
        pal.setColor(QPalette.Base, QColor(20, 20, 20))
        pal.setColor(QPalette.AlternateBase, QColor(35, 35, 35))
        pal.setColor(QPalette.Text, QColor(220, 220, 220))
        pal.setColor(QPalette.Button, QColor(45, 45, 45))
        pal.setColor(QPalette.ButtonText, QColor(220, 220, 220))
        pal.setColor(QPalette.ToolTipBase, QColor(45, 45, 45))
        pal.setColor(QPalette.ToolTipText, QColor(240, 240, 240))
        pal.setColor(QPalette.Link, QColor(120, 170, 255))
        pal.setColor(QPalette.LinkVisited, QColor(180, 120, 255))

        # Opposite selection: light highlight on dark theme.
        _set_selection(pal, QColor(230, 230, 230), QColor(20, 20, 20))

        app.setPalette(pal)
        return

    if mode == "light":
        pal = QPalette()
        pal.setColor(QPalette.Window, QColor(245, 245, 245))
        pal.setColor(QPalette.WindowText, QColor(20, 20, 20))
        pal.setColor(QPalette.Base, QColor(255, 255, 255))
        pal.setColor(QPalette.AlternateBase, QColor(240, 240, 240))
        pal.setColor(QPalette.Text, QColor(20, 20, 20))
        pal.setColor(QPalette.Button, QColor(245, 245, 245))
        pal.setColor(QPalette.ButtonText, QColor(20, 20, 20))
        pal.setColor(QPalette.ToolTipBase, QColor(255, 255, 255))
        pal.setColor(QPalette.ToolTipText, QColor(20, 20, 20))
        pal.setColor(QPalette.Link, QColor(0, 102, 204))
        pal.setColor(QPalette.LinkVisited, QColor(102, 0, 153))

        # Opposite selection: dark highlight on light theme.
        _set_selection(pal, QColor(40, 40, 40), QColor(255, 255, 255))

        app.setPalette(pal)
        return

    # System: start from standard palette, then flip selection opposite the window brightness.
    pal = QApplication.style().standardPalette()
    try:
        win_bg = pal.color(QPalette.Window)
        is_light = _luma(win_bg) >= 140.0
    except Exception:
        is_light = True

    if is_light:
        _set_selection(pal, QColor(40, 40, 40), QColor(255, 255, 255))
    else:
        _set_selection(pal, QColor(230, 230, 230), QColor(20, 20, 20))

    app.setPalette(pal)


# -----------------------------
# Portable sandbox paths (PPC)
# -----------------------------

def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _app_base_dir() -> Path:
    if _is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_BASE = _app_base_dir()
APP_DIR = APP_BASE / "app"
TOOLS_DIR = APP_BASE / "tools"

DATA_DIR = APP_BASE / "data"
LOG_DIR = DATA_DIR / "logs"
WORK_DIR = DATA_DIR / "work"
EXPORTS_DIR = DATA_DIR / "exports"
OVERRIDES_DIR = DATA_DIR / "overrides"
SESSIONS_DIR = DATA_DIR / "sessions"

TEMPLATES_DIR = APP_DIR / "templates"


def _ensure_dirs() -> None:
    for d in (APP_DIR, TOOLS_DIR, DATA_DIR, LOG_DIR, WORK_DIR, EXPORTS_DIR, OVERRIDES_DIR, TEMPLATES_DIR):
        d.mkdir(parents=True, exist_ok=True)

    os.environ["TEMP"] = str(WORK_DIR)
    os.environ["TMP"] = str(WORK_DIR)
    os.environ["TMPDIR"] = str(WORK_DIR)

    try:
        os.chdir(str(APP_BASE))
    except Exception:
        pass


def _safe_filename(s: str) -> str:
    keep: list[str] = []
    for ch in s:
        if ch.isalnum() or ch in ("-", "_", ".", " "):
            keep.append(ch)
        else:
            keep.append("_")
    out = "".join(keep).strip().replace(" ", "_")
    return out or "unknown"


def _wipe_dir_contents(p: Path) -> None:
    if not p.exists() or not p.is_dir():
        return
    for child in p.iterdir():
        try:
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                try:
                    child.unlink()
                except FileNotFoundError:
                    pass
        except Exception:
            pass


# Optional PDF rendering support (QtPdf)
try:
    from PySide6.QtPdf import QPdfDocument, QPdfSearchModel
    from PySide6.QtPdfWidgets import QPdfView

    _HAS_QT_PDF = True
except Exception:
    QPdfDocument = None  # type: ignore[assignment]
    QPdfView = None  # type: ignore[assignment]
    QPdfSearchModel = None  # type: ignore[assignment]
    _HAS_QT_PDF = False

# Optional DOCX support
try:
    from docx import Document  # type: ignore

    _HAS_DOCX = True
except Exception:
    Document = None  # type: ignore[assignment]
    _HAS_DOCX = False


from engine.pipeline import (
    convert_lms_to_populi,
    get_default_populi_template_path,
    stored_default_template_path,
    update_stored_default_template,
)
from engine.preview import build_preview, PreviewItem
from engine.io_zip import normalize_bb_archive_to_imscc
from engine.reader import (
    cleanup_reader_state,
    list_all_files,
    parse_manifest_tree,
    ReaderState,
    ManifestNode,
    unzip_to_temp,
)
from engine.cartridge_reader import read_cartridge, CartridgeModel


@dataclass
class MoveAction:
    lms_ids: list[str]
    before: dict[str, dict]
    after: dict[str, dict]


class Worker(QObject):
    log = Signal(str)
    done = Signal(str)
    done_model = Signal(object)  # CartridgeModel
    error = Signal(str)

    def __init__(
        self,
        lms_cartridge: Path,
        pop_template: Path,
        out_path: Path,
        overrides_path: Path | None,
    ):
        super().__init__()
        self.lms_cartridge = lms_cartridge
        self.pop_template = pop_template
        self.out_path = out_path
        self.overrides_path = overrides_path

    def run(self):
        try:
            def logger(msg: str):
                self.log.emit(msg)

            out_model = convert_lms_to_populi(
                lms_cartridge=self.lms_cartridge,
                pop_template=self.pop_template,
                out_imscc=self.out_path,
                overrides_path=self.overrides_path,
                logger=logger,
            )


            # Post-export Populi fixes (hard-coded, no template runtime dependency)
            try:
                if _populi_emit_template_schema(self.out_path, self.overrides_path):
                    self.log.emit("Post-export fix: emitted Populi template schema and referenced all resources.\n")
            except Exception:
                pass

            try:
                if _populi_normalize_package_structure(self.out_path):
                    self.log.emit("Post-export fix: normalized package to Populi folders (html/, discussions/, files/).\n")
            except Exception:
                pass


            self.done_model.emit(out_model)
            self.done.emit(str(self.out_path))
        except Exception:
            self.error.emit(traceback.format_exc())


class ScanWorker(QObject):
    """
    Runs tools/scan_video_links.py in-process to avoid calling sys.executable
    (which is PPC.exe in a bundled build and can cause slow recursion).
    """

    log = Signal(str)
    done = Signal()
    error = Signal(str)

    def __init__(self, imscc_path: Path, scanner_script: Path):
        super().__init__()
        self.imscc_path = imscc_path
        self.scanner_script = scanner_script

    def run(self):
        try:
            if not self.imscc_path.is_file():
                raise FileNotFoundError(f"Target not found: {self.imscc_path}")

            if not self.scanner_script.is_file():
                raise FileNotFoundError(f"Scanner script not found: {self.scanner_script}")

            self.log.emit(
                "\n--- Video link scan started ---\n"
                f"Target: {self.imscc_path}\n"
                f"Scanner: {self.scanner_script}\n"
            )

            buf_out = io.StringIO()
            buf_err = io.StringIO()

            old_argv = sys.argv[:]
            try:
                sys.argv = [str(self.scanner_script), str(self.imscc_path)]
                with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
                    runpy.run_path(str(self.scanner_script), run_name="__main__")
            finally:
                sys.argv = old_argv

            out_txt = buf_out.getvalue().strip()
            err_txt = buf_err.getvalue().strip()

            if out_txt:
                self.log.emit(out_txt)
            if err_txt:
                self.log.emit("\n[scanner stderr]\n" + err_txt)

            self.done.emit()
        except Exception:
            self.error.emit(traceback.format_exc())






class MainWindow(QMainWindow):


    def _build_export_overview_text(self, export_format: str, out_path, total_input_files: int) -> str:
        """Readable export summary (no full file paths)."""
        import re as _re
        from pathlib import Path as _Path

        try:
            out_name = _Path(out_path).name
            out_folder = str(_Path(out_path).resolve().parent)
        except Exception:
            out_name = str(out_path)
            out_folder = ""

        try:
            in_name = _Path(self.lms_path).name if getattr(self, "lms_path", None) else "(none)"
        except Exception:
            in_name = "(none)"

        def _parse_week(v):
            try:
                if v is None:
                    return None
                if isinstance(v, int):
                    return v if v > 0 else None
                s = str(v).strip()
                if not s:
                    return None
                m = _re.search(r"(?:^|\b)week\s*(\d+)(?:\b|$)", s, _re.IGNORECASE)
                if m:
                    w = int(m.group(1))
                    return w if w > 0 else None
                if s.isdigit():
                    w = int(s)
                    return w if w > 0 else None
            except Exception:
                return None
            return None

        # Weeks in term
        weeks = []
        try:
            for w in (getattr(self, "pop_week_numbers", None) or []):
                pw = _parse_week(w)
                if pw is not None:
                    weeks.append(pw)
        except Exception:
            pass
        if not weeks:
            try:
                for pi in (getattr(self, "preview_items", None) or []):
                    pw = _parse_week(getattr(pi, "week_num", None))
                    if pw is not None:
                        weeks.append(pw)
            except Exception:
                pass
        week_count = max(weeks) if weeks else 0

        # Placement counts
        known_week_sections = {"Overview", "Lecture Resources", "Discussions", "Assignments", "Summary"}
        known_course_sections = {"Course Overview", "Pages", "Assignments", "Discussions", "Files", "Overview", "Lecture Resources", "Summary"}

        assigned_week = 0
        assigned_course = 0
        unclaimed = 0
        duplicates = 0
        kind_counts = {}

        items = list(getattr(self, "preview_items", None) or [])
        for raw in items:
            try:
                it = self._apply_overrides_to_item(raw)
            except Exception:
                it = raw

            kind = str(getattr(it, "kind", "") or "").strip() or "unknown"
            kind_counts[kind] = kind_counts.get(kind, 0) + 1

            sb = str(getattr(it, "source_bucket", "") or "").strip().lower()
            if sb == "duplicates":
                duplicates += 1

            wk = getattr(it, "week_num", None)
            sec = str(getattr(it, "section", "") or "").strip()

            if wk is None:
                if sec in known_course_sections:
                    assigned_course += 1
                else:
                    unclaimed += 1
            else:
                pw = _parse_week(wk)
                if pw is not None and sec in known_week_sections:
                    assigned_week += 1
                else:
                    unclaimed += 1

        lines = []
        lines.append("Export")
        lines.append(f"  Format: {export_format}")
        lines.append(f"  Output File: {out_name}")
        if out_folder:
            lines.append(f"  Output Folder: {out_folder}")

        lines.append("")
        lines.append("Input")
        lines.append(f"  Cartridge: {in_name}")
        lines.append(f"  Total Input Files: {total_input_files}")

        lines.append("")
        lines.append("Course Structure")
        lines.append(f"  Weeks In Term: {week_count}")

        lines.append("")
        lines.append("Placement Summary")
        lines.append(f"  Assigned To Weeks: {assigned_week}")
        lines.append(f"  Assigned To Course Overview: {assigned_course}")
        lines.append(f"  Unclaimed: {unclaimed}")
        lines.append(f"  Duplicates Flagged: {duplicates}")

        if kind_counts:
            lines.append("")
            lines.append("Content Types")
            for k in sorted(kind_counts.keys()):
                lines.append(f"  {k}: {kind_counts[k]}")

        return "\n".join(lines)
    # ---------- XML + DOCX helpers ----------
    def _pretty_xml(self, raw: str) -> str:
        s = raw.strip()
        if not s:
            return ""

        try:
            dom = minidom.parseString(s.encode("utf-8", errors="replace"))
            pretty = dom.toprettyxml(indent="  ")
            lines = [ln.rstrip() for ln in pretty.splitlines() if ln.strip()]
            return "\n".join(lines).strip()
        except Exception:
            pass

        try:
            root = ET.fromstring(s)
            self._indent_etree(root)
            out = ET.tostring(root, encoding="unicode")
            return out.strip()
        except Exception:
            return raw



    def _markup_to_readable_text(self, raw: str, suf: str) -> str:
        # Best-effort: strip markup/code and return readable text for preview Webpage mode.
        raw = raw or ""
        s = raw.strip()
        if not s:
            return ""

        # Prefer real XML text extraction when we know it's XML
        if suf == ".xml":
            try:
                root = ET.fromstring(s)
                parts: list[str] = []
                for t in root.itertext():
                    t = (t or "").strip()
                    if t:
                        parts.append(t)
                return "\n\n".join(parts).strip()
            except Exception:
                # Fall back to tag stripping
                pass

        # HTML/XHTML/DAT or unknown markup: strip tags and ignore script/style
        try:
            class _Stripper(HTMLParser):
                def __init__(self) -> None:
                    super().__init__()
                    self.parts: list[str] = []
                    self._skip = False

                def handle_starttag(self, tag: str, attrs) -> None:
                    tl = (tag or "").lower()
                    if tl in {"script", "style"}:
                        self._skip = True
                        return
                    if tl in {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}:
                        self.parts.append("\n")

                def handle_endtag(self, tag: str) -> None:
                    tl = (tag or "").lower()
                    if tl in {"script", "style"}:
                        self._skip = False
                        return
                    if tl in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}:
                        self.parts.append("\n")

                def handle_data(self, data: str) -> None:
                    if self._skip:
                        return
                    if data:
                        self.parts.append(data)

            stripper = _Stripper()
            stripper.feed(s)
            text = "".join(stripper.parts)
        except Exception:
            text = s

        # Unescape entities
        try:
            text = _html.unescape(text)
        except Exception:
            pass

        # Normalize whitespace and keep paragraph breaks
        lines = [ln.strip() for ln in (text or "").splitlines()]
        out: list[str] = []
        blank_run = 0
        for ln in lines:
            if ln:
                blank_run = 0
                out.append(ln)
            else:
                blank_run += 1
                if blank_run == 1:
                    out.append("")
        return "\n".join(out).strip()

    def _readable_text_to_html(self, text: str) -> str:
        safe = _html.escape(text or "")
        safe = safe.replace("\r\n", "\n").replace("\r", "\n")
        safe = safe.replace("\n\n", "</p><p>")
        safe = safe.replace("\n", "<br>")
        return '<div style="font-family: inherit; white-space: normal;"><p>' + safe + "</p></div>"

    def _apply_preferences(self, prefs: Preferences) -> None:
        # Save + apply immediately
        self.prefs = prefs
        save_preferences(self.prefs)
        apply_theme(QApplication.instance(), self.prefs.theme_mode)

        # Apply autosave settings immediately
        try:
            self._configure_autosave_timer()
        except Exception:
            pass

        # Template selection is managed via the Template menu (stored default in app data
        # with optional session override). Preferences no longer auto-apply a locked template.
        try:
            self._refresh_template_ui()
        except Exception:
            pass

        if self.prefs.locked_converted_dir:
            d = Path(self.prefs.locked_converted_dir)
            if d.exists() and d.is_dir():
                self.last_converted_dir = d

        # Apply dev-mode related UI (menu visibility + log tab enforcement)
        try:
            self._apply_dev_mode_from_prefs()
        except Exception:
            pass

        try:
            self._configure_autosave_timer()
        except Exception:
            pass

        self.log.appendPlainText("Preferences applied.\n")

    def relocate_selected_converted_file(self) -> None:
        mode = self.view_mode.currentText().strip()
        if mode != "Unzipped (Converted raw)":
            QMessageBox.information(
                self,
                "Not available",
                "Switch to 'Unzipped (Converted raw)' to relocate Converted files.",
            )
            return

        if self.out_reader_state is None or self.out_path_last is None:
            QMessageBox.warning(self, "No Converted loaded", "Load an Converted cartridge first.")
            return

        items = self.raw_list.selectedItems()
        if not items:
            QMessageBox.information(self, "No selection", "Select a file in the Converted raw list first.")
            return

        path_str = items[0].data(Qt.UserRole)
        if not isinstance(path_str, str):
            QMessageBox.warning(self, "Invalid selection", "Could not resolve the selected file path.")
            return

        src_abs = Path(path_str)
        if not src_abs.exists() or not src_abs.is_file():
            QMessageBox.warning(self, "Missing file", f"Selected file not found:\n{src_abs}")
            return

        out_root = self.out_reader_state.lms_root
        try:
            old_rel = src_abs.relative_to(out_root).as_posix()
        except Exception:
            QMessageBox.warning(self, "Invalid selection", "Selected file is not inside the unzipped Converted root.")
            return

        dest_dir = QFileDialog.getExistingDirectory(
            self,
            "Choose destination folder (inside Converted)",
            str(src_abs.parent),
        )
        if not dest_dir:
            return

        dest_dir_abs = Path(dest_dir)
        try:
            dest_dir_rel = dest_dir_abs.relative_to(out_root).as_posix()
        except Exception:
            QMessageBox.warning(
                self,
                "Invalid destination",
                "Destination must be inside the unzipped Converted folder.\n\n"
                f"Converted root:\n{out_root}\n\n"
                f"Chosen destination:\n{dest_dir_abs}",
            )
            return

        new_abs = dest_dir_abs / src_abs.name
        new_rel = (Path(dest_dir_rel) / src_abs.name).as_posix()

        if new_rel == old_rel:
            QMessageBox.information(self, "No change", "That file is already in the selected folder.")
            return

        try:
            new_abs.parent.mkdir(parents=True, exist_ok=True)
            if new_abs.exists():
                resp = QMessageBox.question(
                    self,
                    "Overwrite?",
                    f"A file already exists at the destination:\n{new_abs}\n\nOverwrite it?",
                )
                if resp != QMessageBox.StandardButton.Yes:
                    return
                try:
                    new_abs.unlink()
                except Exception:
                    pass
            shutil.move(str(src_abs), str(new_abs))
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR during relocate move:\n" + tb)
            QMessageBox.critical(self, "Relocate failed", "Could not move the file. See log for details.")
            return

        self.log.appendPlainText(f"\nRelocated Converted file:\n  from: {old_rel}\n  to:   {new_rel}\n")

        try:
            self._update_converted_manifest_paths(out_root, old_rel, new_rel)
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR updating imsmanifest.xml:\n" + tb)

        try:
            self._rewrite_converted_references(out_root, old_rel, new_rel)
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR rewriting references:\n" + tb)

        try:
            self._rezip_folder_to_imscc(out_root, self.out_path_last)
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR rezipping Converted:\n" + tb)
            QMessageBox.critical(self, "Rezip failed", "The file move happened, but re-zip failed. See log for details.")
            return

        try:
            self.load_converted_cartridge(self.out_path_last, out_model=self.out_model)
            self.view_mode.setCurrentText("Unzipped (Converted raw)")
            self.render_current_view()
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR reloading Converted:\n" + tb)

        QMessageBox.information(
            self,
            "Relocate complete",
            "Relocated file, updated manifest and references (best effort), and rewrote the .imscc.\n\n"
            f"Old path:\n{old_rel}\n\nNew path:\n{new_rel}",
        )

    def _update_converted_manifest_paths(self, out_root: Path, old_rel: str, new_rel: str) -> None:
        manifest_path = out_root / "imsmanifest.xml"
        if not manifest_path.exists():
            self.log.appendPlainText("Warning: imsmanifest.xml not found in Converted root, cannot update manifest paths. \n")
            return

        raw = manifest_path.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ET.ElementTree(ET.fromstring(raw))
        except Exception:
            if old_rel in raw:
                manifest_path.write_text(raw.replace(old_rel, new_rel), encoding="utf-8")
                self.log.appendPlainText("Updated imsmanifest.xml using fallback text replace. \n")
            else:
                self.log.appendPlainText("No matching paths found in imsmanifest.xml. \n")
            return

        root = tree.getroot()
        changed = 0

        for elem in root.iter():
            for k, v in list(elem.attrib.items()):
                if v == old_rel:
                    elem.set(k, new_rel)
                    changed += 1

        if changed:
            xml_out = ET.tostring(root, encoding="unicode")
            manifest_path.write_text(xml_out, encoding="utf-8")
            self.log.appendPlainText(f"Updated imsmanifest.xml: {changed} href reference(s) changed. \n")
        else:
            self.log.appendPlainText("imsmanifest.xml: no exact href matches found to update. \n")

    def _rewrite_converted_references(self, out_root: Path, old_rel: str, new_rel: str) -> None:
        exts = {".html", ".htm", ".xhtml", ".xml", ".txt", ".json", ".csv"}
        changed_files = 0
        changed_hits = 0

        for p in list_all_files(out_root):
            if p.name.lower() == "imsmanifest.xml":
                continue
            if p.suffix.lower() not in exts:
                continue
            try:
                txt = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            if old_rel not in txt:
                continue
            new_txt = txt.replace(old_rel, new_rel)
            if new_txt != txt:
                try:
                    p.write_text(new_txt, encoding="utf-8")
                    changed_files += 1
                    changed_hits += txt.count(old_rel)
                except Exception:
                    pass

        if changed_files:
            self.log.appendPlainText(f"Rewrote references in {changed_files} file(s), {changed_hits} replacement(s). \n")
        else:
            self.log.appendPlainText("No text references found to rewrite (best effort). \n")

    def _rezip_folder_to_imscc(self, folder_root: Path, out_imscc_path: Path) -> None:
        out_imscc_path.parent.mkdir(parents=True, exist_ok=True)

        tmp_path = out_imscc_path.with_suffix(out_imscc_path.suffix + ".tmp")
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except Exception:
                pass

        with zipfile.ZipFile(str(tmp_path), "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in folder_root.rglob("*"):
                if p.is_dir():
                    continue
                rel = p.relative_to(folder_root).as_posix()
                zf.write(str(p), rel)

        if out_imscc_path.exists():
            try:
                out_imscc_path.unlink()
            except Exception:
                pass
        tmp_path.replace(out_imscc_path)

        self.log.appendPlainText(f"Repacked Converted cartridge:\n{out_imscc_path}")

    def _indent_etree(self, elem: ET.Element, level: int = 0) -> None:
        i = "\n" + level * "  "
        if len(elem):
            if not elem.text or not elem.text.strip():
                elem.text = i + "  "
            for child in elem:
                self._indent_etree(child, level + 1)
            if not elem.tail or not elem.tail.strip():
                elem.tail = i
        else:
            if level and (not elem.tail or not elem.tail.strip()):
                elem.tail = i

    # ---------- menu bar ----------
    def _build_menubar(self) -> None:
        menubar = self.menuBar()

        # -------- File --------
        file_menu = menubar.addMenu("File")

        # Session
        act_load_sess = QAction("Load Session...", self)
        act_load_sess.setShortcut("Ctrl+O")
        act_load_sess.triggered.connect(self.load_session_dialog)
        file_menu.addAction(act_load_sess)

        act_load_autosave = QAction("Load Last Autosave", self)
        act_load_autosave.triggered.connect(self.load_last_autosave)
        file_menu.addAction(act_load_autosave)

        act_save_sess = QAction("Save Session", self)
        act_save_sess.setShortcut("Ctrl+S")
        act_save_sess.triggered.connect(self.save_session)
        file_menu.addAction(act_save_sess)

        act_save_sess_as = QAction("Save Session As...", self)
        act_save_sess_as.setShortcut("Ctrl+Shift+S")
        act_save_sess_as.triggered.connect(self.save_session_as)
        file_menu.addAction(act_save_sess_as)

        file_menu.addSeparator()

        act_prefs = QAction("Preferences...", self)
        act_prefs.triggered.connect(self.open_preferences)
        file_menu.addAction(act_prefs)

        # Recent submenu (input files)
        self.recent_menu = file_menu.addMenu("Recent")
        self._refresh_recent_menu()

        file_menu.addSeparator()

        act_exit = QAction("Exit", self)
        act_exit.triggered.connect(self.close)
        file_menu.addAction(act_exit)

        # -------- Template --------
        # Template menu removed (no template runtime dependency)

        tools_menu = menubar.addMenu("Tools")

        act_video_scan = QAction("Scan Video Links", self)
        act_video_scan.triggered.connect(self.scan_video_links)
        tools_menu.addAction(act_video_scan)

        act_clear_log = QAction("Clear Log", self)
        act_clear_log.triggered.connect(self.clear_log)
        tools_menu.addAction(act_clear_log)

        act_reset = QAction("Clear Session", self)
        act_reset.triggered.connect(self.reset_app)
        tools_menu.addAction(act_reset)

        act_import_archive = QAction("Import Archive (.zip) as LMS Cartridge", self)
        act_import_archive.triggered.connect(self.import_archive_zip)
        tools_menu.addAction(act_import_archive)


        act_force_read = QAction("Force Read .imscc (Input)", self)
        act_force_read.triggered.connect(self.force_read_imscc_input)
        tools_menu.addAction(act_force_read)

        tools_menu.addSeparator()

        act_read_converted = QAction("Read .imscc (Converted)", self)
        act_read_converted.triggered.connect(self.choose_and_read_converted)
        tools_menu.addAction(act_read_converted)

        act_manifest_audit = QAction("Audit Manifest (Converted)", self)
        act_manifest_audit.triggered.connect(self.manifest_audit_converted)
        tools_menu.addAction(act_manifest_audit)

        # -------- Windows --------
        windows_menu = menubar.addMenu("Windows")

        act_new_tab = QAction("New Tab", self)
        act_new_tab.triggered.connect(self.open_new_tab_instance)
        windows_menu.addAction(act_new_tab)

        act_new_window = QAction("New Window", self)
        act_new_window.triggered.connect(self.open_new_window_instance)
        windows_menu.addAction(act_new_window)

        
        # -------- Dev --------
        self.dev_menu = menubar.addMenu("Dev")

        self.act_dev_show_log_tab = QAction("Show Log Tab", self)
        self.act_dev_show_log_tab.setCheckable(True)
        # Default: visible. If toggled before UI tabs exist, we cache and apply later.
        self.act_dev_show_log_tab.setChecked(True)
        self.act_dev_show_log_tab.toggled.connect(self._dev_toggle_log_tab)
        self.dev_menu.addAction(self.act_dev_show_log_tab)

        act_dev_restart = QAction("Restart App (Dev)", self)
        act_dev_restart.triggered.connect(self._dev_restart_app)
        self.dev_menu.addAction(act_dev_restart)


        # -------- Help --------
        help_menu = menubar.addMenu("Help")

        act_ppc_help = QAction("PPC Converter Help", self)
        act_ppc_help.setShortcut(QKeySequence("F1"))
        act_ppc_help.triggered.connect(self.show_ppc_help)
        help_menu.addAction(act_ppc_help)

        act_license = QAction("License", self)
        act_license.triggered.connect(self.show_license)
        help_menu.addAction(act_license)

        help_menu.addSeparator()

        act_version = QAction("Version", self)
        act_version.triggered.connect(self.show_version)
        help_menu.addAction(act_version)

        act_copyright = QAction("Copyright", self)
        act_copyright.triggered.connect(self.show_copyright)
        help_menu.addAction(act_copyright)

        act_about = QAction("About", self)
        act_about.triggered.connect(self.show_about)
        help_menu.addAction(act_about)

        act_github = QAction("GitHub", self)
        act_github.triggered.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_URL)))
        help_menu.addAction(act_github)

    def open_preferences(self) -> None:
        dlg = PreferencesDialog(self, self.prefs)
        dlg.applied.connect(self._apply_preferences)
        dlg.exec()
        # Preferences are saved in _apply_preferences via Apply/OK.


    def show_copyright(self) -> None:
        QMessageBox.information(
            self,
            "Copyright",
            "© 2025 Krowsingre Publishing LLC",
        )

    def show_version(self) -> None:
        QMessageBox.information(
            self,
            "PPC Converter Version",
            f"{APP_NAME}\nVersion: {APP_VERSION}\nStatus: pre-alpha (not beta)\n© 2025 Krowsingre Publishing LLC",
        )

    def show_about(self) -> None:
        text = (
            f"{APP_NAME}\n"
            "Portable Populi Cartridge Converter\n\n"
            "Version: Alpha\n"
            "License: Apache 2.0\n\n"
            "PPC Converter is a desktop application for converting LMS course cartridges into "
            "Populi-compatible IMSCC files. It restructures manifests, reorganizes resources, "
            "and separates unsupported data while preserving instructional content.\n\n"
            "What it does:\n"
            "• Reads an input .imscc\n"
            "• Detects LMS origin via manifest analysis\n"
            "• Re-structures content into a Populi template layout\n"
            "• Separates and labels non-course data\n"
            "• Packages a Populi-ready .imscc\n\n"
            "What it does not do:\n"
            "• Modify anything inside Populi after import\n\n"
            "This application is in active development. While core functionality is stable, "
            "some features are still experimental.\n\n"
            "Tip: Lock a template and Converted folder in Preferences for faster conversions.\n\n"
            "© 2025 Krowsingre Publishing LLC"
        )

        QMessageBox.information(self, "About PPC Converter", text)

    def show_ppc_help(self) -> None:
        text = (
            "PPC Converter Help\n\n"
            "PPC Converter assists with migrating LMS course cartridges into Populi.\n\n"
            "Basic Workflow\n\n"
            "Load an LMS cartridge (.imscc) or archive export (.zip)\n"
            "Ensure a Populi template is configured\n"
            "Review LMS and Populi manifests using the preview tabs\n"
            "Convert and export the Populi-ready cartridge\n"
            "Verify the converted course in Populi before publishing\n\n"
            "Important Notes\n\n"
            "Not all LMS data is transferable\n"
            "Student data and grades are intentionally separated\n"
            "Always review converted output before use\n\n"
            "For detailed instructions, see the User Guide."
        )

        QMessageBox.information(self, "PPC Converter Help", text)

    # ---------- Dev menu ----------
    def _set_log_tab_visible(self, visible: bool) -> None:
        """Show/hide the Log tab in the right-side tab widget."""
        self._dev_log_tab_visible = bool(visible)

        tabs = getattr(self, "right_tabs", None)
        logw = getattr(self, "log_tab_widget", None)
        if tabs is None or logw is None:
            return

        # Find existing log tab index (by widget identity)
        idx = -1
        try:
            for i in range(tabs.count()):
                if tabs.widget(i) is logw:
                    idx = i
                    break
        except Exception:
            idx = -1

        if self._dev_log_tab_visible:
            if idx == -1:
                # Prefer Log as the first tab.
                try:
                    tabs.insertTab(0, logw, "Log")
                except Exception:
                    try:
                        tabs.addTab(logw, "Log")
                    except Exception:
                        pass
        else:
            if idx != -1:
                try:
                    tabs.removeTab(idx)
                except Exception:
                    pass

        # Keep the menu check state consistent (best-effort)
        try:
            act = getattr(self, "act_dev_show_log_tab", None)
            if act is not None and act.isChecked() != self._dev_log_tab_visible:
                act.blockSignals(True)
                try:
                    act.setChecked(self._dev_log_tab_visible)
                finally:
                    act.blockSignals(False)
        except Exception:
            pass

    def _dev_toggle_log_tab(self, checked: bool) -> None:
        """Menu handler for toggling Log tab visibility."""
        self._set_log_tab_visible(bool(checked))

    def _dev_restart_app(self) -> None:
        """Restart the app process (best effort) so code changes take effect."""
        try:
            app = QApplication.instance()
        except Exception:
            app = None

        try:
            exe = sys.executable
            args = sys.argv[1:]
            if not getattr(sys, "frozen", False):
                # Preserve script path when running from source
                args = [sys.argv[0]] + args

            # Start detached before quitting
            QProcess.startDetached(exe, args)
        except Exception:
            try:
                QMessageBox.critical(self, "Restart failed", "Could not relaunch the application process.")
            except Exception:
                pass
            return

        # Close all windows then quit
        try:
            if app is not None:
                app.closeAllWindows()
                app.quit()
            else:
                self.close()
        except Exception:
            try:
                self.close()
            except Exception:
                pass
    def _apply_dev_mode_from_prefs(self) -> None:
            """Apply dev-mode preference to UI.
    
            - When dev_mode is OFF:
              * Dev menu is hidden
              * Log tab is forced hidden
              * The Dev > Show Log Tab action is unchecked
            - When dev_mode is ON:
              * Dev menu is visible
              * Log tab is forced visible (auto-enabled)
              * The Dev > Show Log Tab action is checked
            """
            enabled = bool(getattr(self.prefs, "dev_mode", False))
    
            # Show/hide the Dev menu itself
            try:
                if hasattr(self, "dev_menu") and self.dev_menu is not None:
                    self.dev_menu.menuAction().setVisible(enabled)
            except Exception:
                pass
    
            # Sync the check state of the log-tab toggle, without re-entering handlers
            try:
                act = getattr(self, "act_dev_show_log_tab", None)
                if act is not None:
                    act.blockSignals(True)
                    try:
                        act.setChecked(bool(enabled))
                    finally:
                        act.blockSignals(False)
            except Exception:
                pass
    
            # Enforce the actual Log tab visibility
            try:
                self._set_log_tab_visible(bool(enabled))
            except Exception:
                pass

    def _find_mdi_area(self) -> QMdiArea | None:
        p = self.parent()
        while p is not None:
            if isinstance(p, QMdiArea):
                return p
            p = p.parent()
        return None

    def open_new_tab_instance(self) -> None:
        """
        Open a new instance inside the app's tab host when available.
        Falls back to opening a separate window when not hosted.
        """
        try:
            from PySide6.QtWidgets import QApplication
            host = QApplication.instance().property("ppc_tab_host")  # type: ignore[attr-defined]
        except Exception:
            host = None

        if host is not None and hasattr(host, "add_new_tab"):
            try:
                host.add_new_tab()
                return
            except Exception:
                pass

        self.open_new_window_instance()

    def open_new_window_instance(self) -> None:
        try:
            w = MainWindow()
            w.resize(self.width(), self.height())
            w.show()
            # Keep a reference so it isn't GC'd
            if not hasattr(self, "_child_windows"):
                self._child_windows = []  # type: ignore[attr-defined]
            self._child_windows.append(w)  # type: ignore[attr-defined]
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR opening new window:\n" + tb)
            QMessageBox.critical(self, "New Window failed", "See log for details.")

    # ---------- manifest audit ----------
    def manifest_audit_converted(self) -> None:
        if not self.out_reader_state:
            QMessageBox.information(self, "No Converted cartridge loaded", "Run Conversion or load an Converted cartridge first.")
            return

        state = self.out_reader_state
        out_root = state.lms_root
        _, href_to_id = self._manifest_maps(state)

        all_rel = []
        try:
            all_rel = [p.relative_to(out_root).as_posix() for p in self.out_raw_files]
        except Exception:
            all_rel = []

        # Skip obvious non-content
        def skip(rel: str) -> bool:
            r = rel.replace("\\", "/").lstrip("/")
            name = r.split("/")[-1].lower()
            return name in {"imsmanifest.xml", ".ds_store", "thumbs.db"} or name.endswith("/")

        disk_files = [r for r in all_rel if not skip(r)]
        manifest_files = [r for r in href_to_id.keys() if not skip(r)]

        disk_set = set(disk_files)
        man_set = set(manifest_files)

        missing_in_manifest = sorted(disk_set - man_set)
        missing_on_disk = sorted(man_set - disk_set)

        text = (
            "Manifest Audit (Converted)\n\n"
            f"Unzipped root: {out_root}\n"
            f"Disk files (filtered): {len(disk_files)}\n"
            f"Manifest file hrefs (filtered): {len(manifest_files)}\n\n"
            f"Files on disk but NOT in manifest: {len(missing_in_manifest)}\n"
            f"Files in manifest but NOT on disk: {len(missing_on_disk)}\n"
        )

        dlg = QDialog(self)
        dlg.setWindowTitle("Manifest Audit (Converted)")
        dlg.resize(820, 620)

        v = QVBoxLayout(dlg)
        view = QTextBrowser()
        view.setPlainText(
            text
            + "\n--- On disk but not in manifest ---\n"
            + ("\n".join(missing_in_manifest) if missing_in_manifest else "(none)")
            + "\n\n--- In manifest but not on disk ---\n"
            + ("\n".join(missing_on_disk) if missing_on_disk else "(none)")
        )
        v.addWidget(view, 1)

        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.rejected.connect(dlg.reject)
        btns.accepted.connect(dlg.accept)
        v.addWidget(btns)

        dlg.exec()

    # ---------- Recent inputs + License ----------
    def _recent_settings_key(self) -> str:
        return "recent/input_files"

    def _load_recent_inputs(self) -> list[str]:
        s = QSettings(APP_ORG, APP_NAME)
        raw = s.value(self._recent_settings_key(), "")
        if isinstance(raw, list):
            items = [str(x) for x in raw if str(x).strip()]
        else:
            txt = str(raw or "").strip()
            items = [p for p in txt.split("|") if p.strip()] if txt else []
        # De-dupe preserving order
        seen: set[str] = set()
        out: list[str] = []
        for p in items:
            if p in seen:
                continue
            seen.add(p)
            out.append(p)
        return out

    def _save_recent_inputs(self) -> None:
        s = QSettings(APP_ORG, APP_NAME)
        # Store as a simple string for maximum compatibility across platforms.
        s.setValue(self._recent_settings_key(), "|".join(self._recent_inputs))
        try:
            s.sync()
        except Exception:
            pass

    def _add_recent_input(self, p: Path) -> None:
        try:
            p = p.resolve()
        except Exception:
            p = Path(str(p))

        sp = str(p)
        if not sp.strip():
            return

        # Move to front
        self._recent_inputs = [x for x in self._recent_inputs if x != sp]
        self._recent_inputs.insert(0, sp)

        # Cap length
        self._recent_inputs = self._recent_inputs[:15]
        self._save_recent_inputs()

        self._refresh_recent_menu()

    def _clear_recent_inputs(self) -> None:
        self._recent_inputs = []
        self._save_recent_inputs()
        self._refresh_recent_menu()

    def _open_recent_input(self, path_str: str) -> None:
        p = Path(path_str)
        try:
            p = p.resolve()
        except Exception:
            pass

        if not p.exists():
            QMessageBox.warning(self, "Not found", f"Recent file not found:\n{p}")
            return

        self.lms_path = p
        self.lms_edit.setText(str(p))

        # Keep recent list behavior consistent with manual selection
        try:
            self._add_recent_input(p)
        except Exception:
            pass

        # Match normal LMS load behavior
        self._load_lms_into_reader()

        # Auto-build Expected Manifest if possible
        self._try_auto_build_expected_manifest()

    def _refresh_recent_menu(self) -> None:
        menu = getattr(self, "recent_menu", None)
        if menu is None:
            return

        menu.clear()

        if not getattr(self, "_recent_inputs", None):
            act_none = QAction("(No recent files)", self)
            act_none.setEnabled(False)
            menu.addAction(act_none)
        else:
            for path_str in self._recent_inputs:
                label = path_str
                try:
                    label = Path(path_str).name
                except Exception:
                    pass
                act = QAction(label, self)
                act.setToolTip(path_str)
                act.triggered.connect(lambda checked=False, ps=path_str: self._open_recent_input(ps))
                menu.addAction(act)

            menu.addSeparator()
            act_clear = QAction("Clear Recent", self)
            act_clear.triggered.connect(self._clear_recent_inputs)
            menu.addAction(act_clear)

    def show_license(self) -> None:
        # Try to display a local LICENSE file if bundled, otherwise direct to GitHub.
        candidates = [
            APP_BASE / "LICENSE",
            APP_BASE / "LICENSE.txt",
            APP_BASE / "LICENSE.md",
            APP_BASE / "COPYING",
            APP_BASE / "COPYING.txt",
        ]
        license_text = ""
        for c in candidates:
            try:
                if c.exists() and c.is_file():
                    license_text = c.read_text(encoding="utf-8", errors="replace")
                    break
            except Exception:
                pass

        if not license_text.strip():
            license_text = (
                "License information was not found in the local app folder.\\n\\n"
                "Check the project repository for the LICENSE file:\\n"
                f"{GITHUB_URL}"
            )

        dlg = QDialog(self)
        dlg.setWindowTitle("License")
        dlg.resize(760, 560)

        v = QVBoxLayout(dlg)
        view = QTextBrowser()
        view.setPlainText(license_text)
        v.addWidget(view, 1)

        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.rejected.connect(dlg.reject)
        btns.accepted.connect(dlg.accept)
        v.addWidget(btns)

        dlg.exec()

    # ---------- Converted naming helpers ----------
    def _suggested_converted_name(self, input_path: Path) -> str:
        if self.prefs.converted_naming_mode == "fixed":
            name = (self.prefs.fixed_converted_name or "converted.imscc").strip()
            if not name.lower().endswith(".imscc"):
                name += ".imscc"
            return name

        ts = datetime.now().strftime("%d%m%Y_%H%M%S")
        return f"{input_path.stem}_converted_{ts}.imscc"

    # route FindNext/Prev to preview when Preview tab is active
    def _on_find_next(self) -> None:
        if self.right_tabs.currentWidget() is self.preview_host and self._preview_can_find():
            self._preview_find_next()
        else:
            self._left_find_next()

    def _on_find_prev(self) -> None:
        if self.right_tabs.currentWidget() is self.preview_host and self._preview_can_find():
            self._preview_find_prev()
        else:
            self._left_find_prev()

    def _set_log_view_info(self, text: str) -> None:
        """
        Append view/context info to the Runtime log without wiping history.
        Compatible with the _LogRouter abstraction.
        """
        try:
            t = (text or "").strip()
            if not t:
                return

            # Avoid repeating the same view info
            if getattr(self, "_last_view_info", None) == t:
                return

            self._last_view_info = t

            # Append as a formatted block
            self.log.appendPlainText(
                f"\n[View]\n{t}\n",
                source="Runtime",
            )
        except Exception:
            pass

    def _show_nonmodal_warning(self, title: str, message: str) -> None:
        """Dismissable, non-blocking warning."""
        try:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle(title)
            box.setText(message)
            box.setStandardButtons(QMessageBox.Ok)
            box.setWindowModality(Qt.NonModal)
            box.setAttribute(Qt.WA_DeleteOnClose, True)
            box.show()
            # keep reference briefly to avoid GC
            if not hasattr(self, "_toast_boxes"):
                self._toast_boxes = []  # type: ignore[attr-defined]
            self._toast_boxes.append(box)  # type: ignore[attr-defined]
        except Exception:
            # fallback to log only
            try:
                self.log.appendPlainText(f"WARNING: {title}: {message} \n")
            except Exception:
                pass

    def _try_auto_build_expected_manifest(self) -> None:
        """If LMS + Template are present, automatically build Expected Manifest (without changing the current view)."""
        if not self.lms_path or not self._effective_template_path():
            return
        try:
            # Build preview + move options + ensure reader states exist.
            # Do NOT switch the user's current view; they asked for LMS + Manifest to remain the default.
            self.read_both_build_expected_manifest()

            # Ensure the visible controls remain consistent with the active internal mode.
            # (read_both_build_expected_manifest may call render_current_view.)
            try:
                self._sync_view_controls_from_mode(self.view_mode.currentText().strip())
            except Exception:
                pass
        except Exception:
            # read_both_build_expected_manifest already logs + shows modal errors, but keep safe
            pass


    def _startup_auto_load_locked_template(self) -> None:
        """On startup, auto-read locked template if set; warn if missing."""
        locked = (self.prefs.locked_template_path or "").strip()
        if not locked:
            return
        try:
            tp = Path(locked)
            if tp.exists() and tp.is_file():
                self.template_path = tp
                self.template_edit.setText(str(tp))
                self._load_template_into_reader()
            else:
                self._show_nonmodal_warning(
                    "Locked template not found",
                    "Your saved Populi template path no longer exists.\n\n"
                    f"Saved path:\n{tp}\n\n"
                    "Open Preferences to choose a new template, or Clear the locked template setting.",
                )
        except Exception:
            pass

    # ---------- video scan ----------


    def _startup_apply_locked_template(self) -> None:
        """No-op: templates are not used at runtime."""
        return

    def _start_video_scan(self, target: Path, label: str) -> None:
        script = self._scanner_script_path()
        if not script.is_file():
            QMessageBox.critical(
                self,
                "Scanner missing",
                f"Could not find scanner script:\n{script}\n\n"
                "Expected: tools/scan_video_links.py next to the PPC executable",
            )
            return

        if self.scan_thread is not None and self.scan_thread.isRunning():
            QMessageBox.information(self, "Scan already running", "A video link scan is already in progress.")
            return

        if not target.exists():
            QMessageBox.warning(self, "Missing file", f"Target does not exist:\n{target}")
            return

        self._set_main_controls_enabled(False)
        self.log.appendPlainText(f"\n--- Starting video link scan ({label}) ---")

        self.scan_thread = QThread()
        self.scan_worker = ScanWorker(target, script)
        self.scan_worker.moveToThread(self.scan_thread)

        self.scan_thread.started.connect(self.scan_worker.run)
        self.scan_worker.log.connect(self.log.appendPlainText)
        self.scan_worker.done.connect(self.on_scan_done)
        self.scan_worker.error.connect(self.on_scan_error)

        self.scan_worker.done.connect(self.scan_thread.quit)
        self.scan_worker.error.connect(self.scan_thread.quit)
        self.scan_thread.finished.connect(self.scan_thread.deleteLater)
        self.scan_thread.finished.connect(self._on_scan_thread_finished)

        self.scan_thread.start()

    def scan_video_links(self) -> None:
        # Menu action handler. No UI row required.
        # We choose the best available target, then let the user override with a simple prompt.
        choices: list[tuple[str, Path | None]] = [
            ("LMS export", self.lms_path),
            ("Populi template", self.template_path),
            ("Last Converted", self.out_path_last),
        ]

        available = [(name, p) for (name, p) in choices if isinstance(p, Path) and p.exists()]
        if not available:
            QMessageBox.information(
                self,
                "Nothing to scan",
                "Load at least one cartridge first (LMS Export, Populi Template, or Converted File).",
            )
            return

        if len(available) == 1:
            name, p = available[0]
            self._start_video_scan(p, name)  # type: ignore[arg-type]
            return

        msg = "Which cartridge do you want to scan?"
        buttons: list[QMessageBox.StandardButton] = []
        box = QMessageBox(self)
        box.setWindowTitle("Scan Video Links")
        box.setText(msg)

        btn_map: dict[int, tuple[str, Path]] = {}
        for idx, (name, p) in enumerate(available):
            b = box.addButton(name, QMessageBox.ButtonRole.ActionRole)
            btn_map[id(b)] = (name, p)  # type: ignore[arg-type]

        cancel_btn = box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()

        clicked = box.clickedButton()
        if clicked is None or clicked == cancel_btn:
            return

        chosen = btn_map.get(id(clicked))
        if not chosen:
            return

        label, target = chosen
        self._start_video_scan(target, label)

    def _on_scan_thread_finished(self) -> None:
        try:
            if self.scan_worker is not None:
                self.scan_worker.deleteLater()
        except Exception:
            pass
        self.scan_worker = None
        self.scan_thread = None

    def on_scan_done(self) -> None:
        self.log.appendPlainText("--- Video link scan complete ---\n")
        self._set_main_controls_enabled(True)

    def on_scan_error(self, tb: str) -> None:
        self.log.appendPlainText("\nERROR during video link scan:\n" + tb + "\n")
        self._set_main_controls_enabled(True)
        QMessageBox.critical(self, "Scan failed", "See log for details.")

    # ---------- Converted naming helpers ----------
    # (rest of your file remains the same below this point, except for one fix in _set_main_controls_enabled)

    def _build_info_for_view(self, view_name: str) -> str:
        # ... unchanged ...
        view_name = view_name.strip()

        if view_name == "LMS":
            if not self.lms_reader_state:
                return (
                    "LMS\n\n"
                    "Status: Not loaded\n"
                    "Action: Click 'Read LMS'\n"
                )
            manifest = (
                "present"
                if (self.lms_reader_state.manifest_path and self.lms_reader_state.manifest_path.exists())
                else "missing"
            )
            return (
                "LMS\n\n"
                f"LMS file: {self.lms_path}\n"
                f"Unzipped root: {self.lms_reader_state.lms_root}\n"
                f"Manifest: {manifest}\n"
                f"Manifest nodes: {len(self.lms_tree)}\n"
                f"Raw files: {len(self.lms_raw_files)}\n"
            )
        if view_name == "Template":
            if not getattr(self, "template_reader_state", None):
                return (
                    "Template\n\n"
                    "Status: Not loaded\n"
                    "Action: Choose/Load Template\n"
                )
            manifest = (
                "present"
                if (
                    self.template_reader_state.manifest_path
                    and self.template_reader_state.manifest_path.exists()
                )
                else "missing"
            )
            return (
                "Template\n\n"
                f"Template file: {self.template_path}\n"
                f"Manifest: {manifest}\n"
                f"Files (unzipped): {len(getattr(self, 'template_raw_files', []) or [])}\n"
            )

        if view_name == "Expected Manifest":

            if not self.template_path:
                return (
                    "Expected Manifest\n\n"
                    "Status: Not ready\n"
                    "Needs: Import Template (Populi) Cartridge (.imscc).\n"
                    "Action: Use the buttons above to load the cartridges. If this persists, use Tools > Force Read .imscc (Input) or contact support.\n"
                )

            if not self.lms_path:
                return (
                    "Expected Manifest\n\n"
                    "Status: Not ready\n"
                    "Needs: Import LMS Cartridge (.imscc).\n"
                    "Action: Use the buttons above to load the cartridges. If this persists, use Tools > Force Read .imscc (Input) or contact support.\n"
                )

            if not self.preview_items:
                return (
                    "Expected Manifest\n\n"
                    "Status: Preview not built\n"
                    "Action: Use the buttons above to build the Expected Manifest. If this persists, use Tools > Force Read .imscc (Input) or contact support.\n"
                )

            return (
                "Expected Manifest\n\n"
                f"LMS file: {self.lms_path}\n"
                f"Template file: {self.template_path}\n"
                f"Weeks detected: {len(self.pop_week_numbers)}\n"
                f"Preview items: {len(self.preview_items)}\n"
                f"Overrides loaded: {len(self.overrides)}\n"
            )


        if view_name == "Converted":
            if not self.out_path_last:
                return (
                    "Converted\n\n"
                    "Status: Not available yet\n"
                    "Action: Run Conversion or Read Converted (.imscc)\n"
                )

            if not self.out_reader_state:
                return (
                    "Converted\n\n"
                    f"Converted file: {self.out_path_last}\n"
                    "Status: Converted not loaded\n"
                    "Action: Read Converted (.imscc)\n"
                )

            manifest = (
                "present"
                if (self.out_reader_state.manifest_path and self.out_reader_state.manifest_path.exists())
                else "missing"
            )

            res_count = 0
            try:
                res_count = len(self.out_model.resources_by_id) if self.out_model else 0
            except Exception:
                res_count = 0

            return (
                "Converted\n\n"
                f"Converted file: {self.out_path_last}\n"
                f"Unzipped root: {self.out_reader_state.lms_root}\n"
                f"Manifest: {manifest}\n"
                f"Manifest nodes: {len(self.out_tree)}\n"
                f"Raw files: {len(self.out_raw_files)}\n"
                f"Parsed resources: {res_count}\n"
            )

        if view_name == "Unzipped (LMS raw)":
            if not self.lms_reader_state:
                return (
                    "Unzipped (LMS raw)\n\n"
                    "Status: Not loaded\n"
                    "Action: Click 'Read LMS'\n"
                )
            return (
                "Unzipped (LMS raw)\n\n"
                f"LMS file: {self.lms_path}\n"
                f"Unzipped root: {self.lms_reader_state.lms_root}\n"
                f"Raw files: {len(self.lms_raw_files)}\n\n"
                "Tip: Select a file to preview it. Ctrl+F searches this list.\n"
            )

        if view_name == "Unzipped (Template raw)":
            if not self.template_reader_state:
                return (
                    "Unzipped (Template raw)\n\n"
                    "Status: Not loaded\n"
                    "Action: Set Populi template in Preferences\n"
                )
            return (
                "Unzipped (Template raw)\n\n"
                f"Template file: {self.template_path}\n"
                f"Unzipped root: {self.template_reader_state.lms_root}\n"
                f"Raw files: {len(self.template_raw_files)}\n\n"
                "Tip: Select a file to preview it. Ctrl+F searches this list.\n"
            )

        if view_name == "Unzipped (Converted raw)":
            if not self.out_reader_state:
                return (
                    "Unzipped (Converted raw)\n\n"
                    "Status: Not loaded\n"
                    "Action: Run Conversion or Read Converted (.imscc)\n"
                )
            return (
                "Unzipped (Converted raw)\n\n"
                f"Converted file: {self.out_path_last}\n"
                f"Unzipped root: {self.out_reader_state.lms_root}\n"
                f"Raw files: {len(self.out_raw_files)}\n\n"
                "Tip: Select a file to preview it. Ctrl+F searches this list.\n"
            )

        return f"{view_name}\n\nNo info builder for this view yet.\n"

    # ---------- preview / UI build ----------

    def __init__(self):
        super().__init__()

        _ensure_dirs()

        self.setWindowTitle(APP_NAME)
        try:
            self.window().setWindowTitle(APP_NAME)
        except Exception:
            pass

        self.prefs: Preferences = load_preferences()
        apply_theme(QApplication.instance(), self.prefs.theme_mode)

        self._recent_inputs: list[str] = self._load_recent_inputs()

        self._build_menubar()

        self._current_preview_path: Path | None = None

        self.lms_path: Path | None = None
        # Template selection:
        # - Stored default lives in app data (see engine.pipeline helpers)
        # - User can override for this session only
        self.template_path: Path | None = None
        self.session_template_override: Path | None = None

        self.pop_week_numbers: list[int] = []
        self.preview_items: list[PreviewItem] = []

        self.overrides: dict[str, dict] = {}
        self.undo_stack: list[MoveAction] = []
        self.redo_stack: list[MoveAction] = []

        # ---------- session persistence ----------
        self.session_path: Path | None = None
        self.session_dirty: bool = False
        self._last_session_save_kind: str | None = None  # 'manual' or 'autosave'
        self._last_session_save_iso: str | None = None

        self.autosave_timer = QTimer(self)
        self.autosave_timer.setSingleShot(False)
        self.autosave_timer.timeout.connect(self._on_autosave_timer)

        self.lms_reader_state: ReaderState | None = None
        self.template_reader_state: ReaderState | None = None

        self.out_reader_state: ReaderState | None = None
        self.out_raw_files: list[Path] = []
        self.out_tree: list[ManifestNode] = []
        self.out_model: CartridgeModel | None = None
        self.out_path_last: Path | None = None

        self.lms_raw_files: list[Path] = []
        self.template_raw_files: list[Path] = []
        self.lms_tree: list[ManifestNode] = []
        self.template_tree: list[ManifestNode] = []

        self.thread: QThread | None = None
        self.worker: Worker | None = None

        self.scan_thread: QThread | None = None
        self.scan_worker: ScanWorker | None = None

        self.last_converted_dir: Path = EXPORTS_DIR

        if self.prefs.locked_converted_dir:
            d = Path(self.prefs.locked_converted_dir)
            if d.exists() and d.is_dir():
                self.last_converted_dir = d

        # Default template is always available via app-data storage.
        # We do not require the user to pick a template at startup.
        try:
            self.template_path = get_default_populi_template_path()
        except Exception as e:
            self.template_path = None
            self._show_nonmodal_warning(
                "Default template missing",
                f"Could not initialize the stored default template.\n\n{e}",
            )

        root = QWidget()
        self.setCentralWidget(root)

        # Configure autosave timer after UI is ready
        try:
            self._configure_autosave_timer()
        except Exception:
            pass

        # Session starts as not saved
        self._update_session_status('Session: not saved')
        layout = QVBoxLayout(root)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        # Main split: left workspace vs right log/preview (keeps right side reaching the top)
        splitter = QSplitter()
        splitter.setOrientation(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter, 1)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)

        
        left.setMinimumWidth(520)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)

        top = QGridLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setHorizontalSpacing(6)
        top.setVerticalSpacing(6)
        left_layout.addLayout(top)

        # Row 0: LMS export
        self.lms_edit = QLineEdit()
        self.lms_edit.setMinimumWidth(520)
        self.lms_edit.setPlaceholderText("LMS cartridge (.imscc)")
        self.lms_edit.setReadOnly(True)

        btn_lms = QPushButton("Load LMS Cartridge (.imscc)")
        btn_lms.clicked.connect(self.choose_lms)

        top.addWidget(btn_lms, 0, 0)
        top.addWidget(self.lms_edit, 0, 1)

        # Template path (managed by app)
        # Kept as an attribute for internal updates, but removed from the front UI per request.
        self.template_edit = QLineEdit()
        self.template_edit.setMinimumWidth(520)
        self.template_edit.setPlaceholderText("Populi template cartridge (.imscc)")
        self.template_edit.setReadOnly(True)
        self.template_edit.setVisible(False)
        # Row 2: Run Conversion
        self.run_btn = QPushButton("Convert Cartridge")
        self.run_btn.clicked.connect(self.run_conversion)
        top.addWidget(self.run_btn, 1, 0)

        # Column sizing: keep path fields about half width
        top.addWidget(QWidget(), 0, 2)
        top.addWidget(QWidget(), 1, 2)
        top.setColumnStretch(1, 1)
        top.setColumnStretch(2, 1)
        top.setColumnMinimumWidth(1, 860)
        if self.template_path:
            self.template_edit.setText(str(self.template_path))
        # Limit path field width; let the remaining space be a stretch column
        tools_row = QHBoxLayout()
        left_layout.addLayout(tools_row)
        self.undo_btn = QPushButton("Undo")
        self.undo_btn.clicked.connect(self.undo_move)
        self.undo_btn.setEnabled(False)

        self.redo_btn = QPushButton("Redo")
        self.redo_btn.clicked.connect(self.redo_move)
        self.redo_btn.setEnabled(False)
        tools_row.addWidget(self.undo_btn)
        tools_row.addWidget(self.redo_btn)
        tools_row.addStretch(1)

        action_row = QHBoxLayout()
        left_layout.addLayout(action_row)

        self.fix_manifest_btn = QPushButton("Fix Converted Manifest (Include All Files)")
        self.fix_manifest_btn.clicked.connect(self.fix_converted_manifest)
        self.fix_manifest_btn.setEnabled(False)

        self.relocate_out_btn = QPushButton("Converted: Relocate Selected File...")
        self.relocate_out_btn.clicked.connect(self.relocate_selected_converted_file)
        self.relocate_out_btn.setEnabled(False)

        action_row.addWidget(self.relocate_out_btn)
        action_row.addWidget(self.fix_manifest_btn)
        action_row.addStretch(1)

        self.left_find_bar = self._build_find_bar(
            "Find:",
            on_next=self._left_find_next,
            on_prev=self._left_find_prev,
            on_close=lambda: self.left_find_bar.setVisible(False),
        )
        left_layout.addWidget(self.left_find_bar)
        view_row = QHBoxLayout()
        left_layout.addLayout(view_row)

        # Internal view selector (kept for compatibility with existing code paths that
        # call self.view_mode.setCurrentText(...)). This is not shown in the UI.
        self.view_mode = QComboBox()
        self.view_mode.addItems(
            [
                "Expected Manifest",
                "LMS",
                "Template",
                "Converted",
                "Unzipped (LMS raw)",
                "Unzipped (Template raw)",
                "Unzipped (Converted raw)",
            ]
        )
        self.view_mode.currentIndexChanged.connect(self.on_view_mode_changed)
        self.view_mode.hide()

        # New UI: Source tabs + View type dropdown.
        self.source_tabs = QTabWidget()
        self.source_tabs.setDocumentMode(True)
        self.source_tabs.setTabsClosable(False)
        self.source_tabs.setMovable(False)
        self.source_tabs.addTab(QWidget(), "LMS Reader")
        self.source_tabs.addTab(QWidget(), "Converted Reader")

        self.view_kind = QComboBox()
        self.view_kind.addItems(["Actual", "Manifest", "Expected"])

        view_row.addWidget(self.source_tabs, 1)
        view_row.addWidget(QLabel("View type:"))
        view_row.addWidget(self.view_kind)

        self.source_tabs.currentChanged.connect(self._on_view_controls_changed)
        self.view_kind.currentIndexChanged.connect(self._on_view_controls_changed)

        # Initialize to LMS + Manifest
        self._sync_view_controls_from_mode("LMS")

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Title", "id/ref", "kind"])
        self.tree.setSelectionMode(QTreeWidget.ExtendedSelection)
        self.tree.itemSelectionChanged.connect(self.on_tree_selection_changed)

        self.raw_list = QListWidget()
        self.raw_list.itemSelectionChanged.connect(self.on_raw_selected)



        # Context menu: jump between normal/raw views while keeping the same file selected
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._on_tree_context_menu)
        self.raw_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.raw_list.customContextMenuRequested.connect(self._on_raw_context_menu)

        left_layout.addWidget(self.tree, 1)
        left_layout.addWidget(self.raw_list, 1)
        self.raw_list.hide()

        self.right_tabs = QTabWidget()


        # --- Session status indicator (top-right, unobtrusive) ---
        # Displays when the current session was last saved (manual or autosave).
        self.session_status_label = QLabel("")
        self.session_status_label.setToolTip("Shows when the current session state was last saved")
        self.session_status_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        try:
            self.session_status_label.setStyleSheet("color: #666; font-size: 11px; padding-right: 6px;")
        except Exception:
            pass
        try:
            self.right_tabs.setCornerWidget(self.session_status_label, Qt.TopRightCorner)
        except Exception:
            pass

        # Default status (will update once session features are active)
        try:
            self.session_status_label.setText("Session: not saved")
        except Exception:
            pass

        right_layout.addWidget(self.right_tabs, 1)

        
        # --- Log: Startup / Runtime / Errors (selector relocated into current UI) ---
        self.log_tab_widget = QWidget()
        log_tab_layout = QVBoxLayout(self.log_tab_widget)
        log_tab_layout.setContentsMargins(0, 0, 0, 0)
        log_tab_layout.setSpacing(6)

        sel_bar = QWidget()
        sel_layout = QHBoxLayout(sel_bar)
        sel_layout.setContentsMargins(8, 6, 8, 0)
        sel_layout.setSpacing(8)

        sel_layout.addWidget(QLabel("Log:"))
        self.log_view_selector = QComboBox()
        self.log_view_selector.addItems(["Startup", "Runtime", "Errors"])
        try:
            s = QSettings(APP_ORG, APP_NAME)
            self.log_view_selector.setCurrentText(str(s.value("ui/log_view", "Startup")))
        except Exception:
            self.log_view_selector.setCurrentText("Startup")
        sel_layout.addWidget(self.log_view_selector, 0)
        sel_layout.addStretch(1)

        log_tab_layout.addWidget(sel_bar, 0)

        self.log_stack = QStackedWidget()
        log_tab_layout.addWidget(self.log_stack, 1)

        def _make_log_edit() -> QPlainTextEdit:
            e = QPlainTextEdit()
            e.setReadOnly(True)
            e.setLineWrapMode(QPlainTextEdit.WidgetWidth)
            try:
                # Keep the UI snappy by retaining only the most recent blocks.
                # Full history is still written to the on-disk log file.
                e.document().setMaximumBlockCount(2000)
            except Exception:
                pass
            return e

        self.log_edit_startup = _make_log_edit()
        self.log_edit_runtime = _make_log_edit()
        self.log_edit_errors = _make_log_edit()

        self.log_stack.addWidget(self.log_edit_startup)  # 0
        self.log_stack.addWidget(self.log_edit_runtime)  # 1
        self.log_stack.addWidget(self.log_edit_errors)   # 2

        def _sync_log_stack() -> None:
            t = self.log_view_selector.currentText().strip()
            if t == "Startup":
                self.log_stack.setCurrentIndex(0)
            elif t == "Errors":
                self.log_stack.setCurrentIndex(2)
            else:
                self.log_stack.setCurrentIndex(1)


            try:
                self.log.set_active_view(_view_key(t))
            except Exception:
                pass

            try:
                QSettings(APP_ORG, APP_NAME).setValue("ui/log_view", t)
            except Exception:
                pass

        self.log_view_selector.currentIndexChanged.connect(_sync_log_stack)


        # Segmented logger (all log routing and persistence lives in engine.logging_seg)
        self.log = SegmentedLogManager(QSettings(APP_ORG, APP_NAME), LOG_DIR, disk_filename="ppcs_converter.log", parent=self)

        def _view_key(label: str) -> str:
            t = (label or "").strip().lower()
            if t == "startup":
                return VIEW_STARTUP
            if t == "errors":
                return VIEW_ERROR
            return VIEW_RUNTIME

        def _append_to_view(view: str, line: str) -> None:
            try:
                if view == VIEW_STARTUP:
                    self.log_edit_startup.appendPlainText(line.rstrip("\\n"))
                elif view == VIEW_ERROR:
                    self.log_edit_errors.appendPlainText(line.rstrip("\\n"))
                else:
                    self.log_edit_runtime.appendPlainText(line.rstrip("\\n"))
            except Exception:
                pass

        def _clear_view(view: str) -> None:
            try:
                if view == VIEW_STARTUP:
                    self.log_edit_startup.clear()
                elif view == VIEW_ERROR:
                    self.log_edit_errors.clear()
                else:
                    self.log_edit_runtime.clear()
            except Exception:
                pass

        self.log.ui_line_view.connect(_append_to_view)
        self.log.ui_clear_view.connect(_clear_view)

        # Flush any startup messages gathered during splash (set by app.py) into the Startup log view.
        try:
            _app = QApplication.instance()
            _msgs = _app.property("ppc_startup_messages") if _app is not None else None
            if _msgs:
                for _m in _msgs:
                    try:
                        self.log.appendPlainText(str(_m), source="Startup")
                    except Exception:
                        pass
                try:
                    _app.setProperty("ppc_startup_messages", [])
                except Exception:
                    pass
        except Exception:
            pass


        _sync_log_stack()

        self.right_tabs.addTab(self.log_tab_widget, "Log")
        # Dev menu state (default: log tab visible)
        self._dev_log_tab_visible = True
        try:
            act = getattr(self, "act_dev_show_log_tab", None)
            if act is not None:
                self._dev_log_tab_visible = bool(act.isChecked())
        except Exception:
            self._dev_log_tab_visible = True


        # Startup: apply any preloaded template (from splash) or auto-load locked template
        
        self.preview_host = QWidget()
        ph_layout = QVBoxLayout(self.preview_host)

        self.preview_find_bar = self._build_find_bar(
            "Find in preview:",
            on_next=self._preview_find_next,
            on_prev=self._preview_find_prev,
            on_close=lambda: self.preview_find_bar.setVisible(False),
        )
        ph_layout.addWidget(self.preview_find_bar)

        preview_toolbar = QHBoxLayout()

        self.open_external_btn = QPushButton("Open Externally")
        self.open_external_btn.clicked.connect(self.open_current_file_external)

        self.preview_mode = QComboBox()
        self.preview_mode.addItems(["Webpage view", "Code view"])
        self.preview_mode.currentIndexChanged.connect(self.on_preview_mode_changed)

        preview_toolbar.addWidget(self.open_external_btn)
        preview_toolbar.addStretch(1)
        preview_toolbar.addWidget(QLabel("View:"))
        preview_toolbar.addWidget(self.preview_mode)
        preview_toolbar.addStretch(1)
        self.preview_clear_btn = QPushButton("Clear Preview")
        self.preview_clear_btn.setToolTip("Clear the preview pane")
        self.preview_clear_btn.clicked.connect(self.clear_preview)
        preview_toolbar.addWidget(self.preview_clear_btn)

        ph_layout.addLayout(preview_toolbar)

        self.html_view = QTextBrowser()
        self.html_view.setOpenLinks(True)
        self.html_view.setOpenExternalLinks(True)

        self.pdf_doc = QPdfDocument() if _HAS_QT_PDF else None
        self.pdf_view = QPdfView() if _HAS_QT_PDF else None
        if _HAS_QT_PDF and self.pdf_view is not None and self.pdf_doc is not None:
            self.pdf_view.setDocument(self.pdf_doc)

        self.img_label = QLabel("No image loaded.")
        self.img_label.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.img_label.setScaledContents(False)

        self.img_scroll = QScrollArea()
        self.img_scroll.setWidgetResizable(True)
        self.img_scroll.setWidget(self.img_label)

        self.text_view = QPlainTextEdit()
        self.text_view.setReadOnly(True)
        self.text_view.setLineWrapMode(QPlainTextEdit.WidgetWidth)

        ph_layout.addWidget(self.html_view, 1)
        if _HAS_QT_PDF and self.pdf_view is not None:
            ph_layout.addWidget(self.pdf_view, 1)
        ph_layout.addWidget(self.img_scroll, 1)
        ph_layout.addWidget(self.text_view, 1)

        self.html_view.hide()
        if _HAS_QT_PDF and self.pdf_view is not None:
            self.pdf_view.hide()
        self.img_scroll.hide()
        self.text_view.show()
        self.text_view.setPlainText("Select a file in an Unzipped mode to preview it.\n")

        self.right_tabs.addTab(self.preview_host, "Preview")

        # Enforce Dev preference immediately (in case it was toggled earlier)
        try:
            self._set_log_tab_visible(self._dev_log_tab_visible)
        except Exception:
            pass

        self.right_tabs.currentChanged.connect(self.on_right_tab_changed)


        move_row = QHBoxLayout()
        right_layout.addLayout(move_row)
        move_row.setContentsMargins(0, 0, 0, 0)

        self.move_combo = QComboBox()
        self.move_combo.addItem("Move to...")
        self.move_combo.currentIndexChanged.connect(self._sync_move_controls)

        self.apply_move_btn = QPushButton("Apply Move")
        self.apply_move_btn.clicked.connect(self.apply_move)
        self.apply_move_btn.setEnabled(False)

        move_row.addWidget(QLabel("Move to:"))
        move_row.addWidget(self.move_combo, 1)
        move_row.addWidget(self.apply_move_btn)

        self.shortcut_find = QShortcut(QKeySequence.Find, self)
        self.shortcut_find.activated.connect(self._on_ctrl_f)

        self.shortcut_find_next = QShortcut(QKeySequence.FindNext, self)
        self.shortcut_find_next.activated.connect(self._on_find_next)

        self.shortcut_find_prev = QShortcut(QKeySequence("Shift+F3"), self)
        self.shortcut_find_prev.activated.connect(self._on_find_prev)

        self._set_current_preview_path(None)
        self._sync_move_controls()

        self._set_log_view_info(self._build_info_for_view(self.view_mode.currentText().strip()))

        # Startup complete: subsequent log writes are considered Runtime by default.
        try:
            self.log.set_phase("runtime")
        except Exception:
            pass

        # Apply dev mode preference (hides Dev menu and forces Log tab off when disabled).
        try:
            self._apply_dev_mode_from_prefs()
        except Exception:
            pass

    def _set_main_controls_enabled(self, enabled: bool) -> None:
        self.run_btn.setEnabled(enabled)

        self.fix_manifest_btn.setEnabled(
            enabled and self.out_path_last is not None and self.out_path_last.exists()
        )

        # >>> ADD THESE TWO LINES HERE <<<
        viewing_converted_raw = (
            self.view_mode.currentText().strip() == "Unzipped (Converted raw)"
        )
        self.relocate_out_btn.setEnabled(
            enabled and viewing_converted_raw and self.out_reader_state is not None
        )
        # <<< END ADDITION >>>

        self._sync_move_controls()
        self.undo_btn.setEnabled(enabled and bool(self.undo_stack))
        self.redo_btn.setEnabled(enabled and bool(self.redo_stack))


    # ---------- file picking ----------
    # Everything below here is unchanged from your current file.
    # (choose_lms, choose_template, choose_out, choose_and_read_converted, reset_app, conversion, manifest fix, etc.)

    # ---------- template selection ----------
    def _effective_template_path(self) -> Path | None:
        return self.session_template_override or self.template_path

    def _refresh_template_ui(self) -> None:
        p = self._effective_template_path()
        self.template_edit.setText(str(p) if p else "")

        # Keep menu radio state consistent.
        try:
            if self.session_template_override is None:
                self.act_tmpl_use_default.setChecked(True)
            else:
                self.act_tmpl_use_alternate.setChecked(True)
        except Exception:
            pass

    def _reset_template_reader_state(self) -> None:
        if self.template_reader_state is not None:
            try:
                cleanup_reader_state(self.template_reader_state)
            except Exception:
                pass
        self.template_reader_state = None
        self.template_raw_files = []
        self.template_tree = []

    def use_default_template(self) -> None:
        """Use the stored default template (app data)."""
        self.session_template_override = None
        try:
            self.template_path = get_default_populi_template_path()
        except Exception as e:
            self.template_path = None
            QMessageBox.warning(
                self,
                "Default template missing",
                f"Could not initialize the stored default template.\n\n{e}",
            )
        self._reset_template_reader_state()
        self._refresh_template_ui()
        self._try_auto_build_expected_manifest()

    def choose_alternate_template_for_session(self) -> None:
        """Pick an alternate template for the current session/tab only."""
        p, _ = QFileDialog.getOpenFileName(
            self,
            "Select alternate Populi template cartridge",
            "",
            "Cartridge (*.imscc)",
        )
        if not p:
            # If user cancels, revert to default selection.
            self.use_default_template()
            return

        alt = Path(p)
        if (not alt.exists()) or (not alt.is_file()):
            QMessageBox.warning(self, "Not found", f"File not found:\n{alt}")
            self.use_default_template()
            return

        self.session_template_override = alt
        self._reset_template_reader_state()
        self._refresh_template_ui()
        self._try_auto_build_expected_manifest()

    def update_stored_default_template_via_dialog(self) -> None:
        """Replace the stored default template in app data, with archive/delete prompt."""
        p, _ = QFileDialog.getOpenFileName(
            self,
            "Select new default Populi template cartridge",
            "",
            "Cartridge (*.imscc)",
        )
        if not p:
            return

        new_t = Path(p)

        msg = QMessageBox(self)
        msg.setIcon(QMessageBox.Question)
        msg.setWindowTitle("Update stored default template")
        msg.setText(
            "This will replace the stored default template used by PPC Converter."
            "\n\nWhat should be done with the existing stored template?"
        )

        btn_archive = msg.addButton("Archive", QMessageBox.AcceptRole)
        btn_delete = msg.addButton("Delete", QMessageBox.DestructiveRole)
        btn_cancel = msg.addButton("Cancel", QMessageBox.RejectRole)
        msg.setDefaultButton(btn_archive)

        msg.exec()
        clicked = msg.clickedButton()
        if clicked == btn_cancel:
            return

        archive_old = clicked == btn_archive

        try:
            new_store, archived = update_stored_default_template(
                new_template_imscc=new_t,
                archive_old=archive_old,
            )
        except Exception as e:
            QMessageBox.critical(
                self,
                "Update failed",
                f"Could not update the stored default template.\n\n{e}",
            )
            return

        # Switch back to default after update.
        self.session_template_override = None
        self.template_path = new_store
        self._reset_template_reader_state()
        self._refresh_template_ui()

        if archived is not None:
            self.log.appendPlainText(f"Stored default template updated. Archived old template:\n{archived}\n")
        else:
            self.log.appendPlainText("Stored default template updated.\n")

        self._try_auto_build_expected_manifest()

    def open_template_folder(self) -> None:
        try:
            folder = stored_default_template_path().parent
        except Exception:
            return
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def import_archive_zip(self) -> None:
        """Import a non-IMSCC exported archive (.zip) and repackage it as an .imscc input, then load it."""
        start_dir = ""
        try:
            if getattr(self, "lms_path", None):
                start_dir = str(Path(self.lms_path).resolve().parent)
        except Exception:
            start_dir = ""

        p, _ = QFileDialog.getOpenFileName(
            self,
            "Select LMS export archive (.zip)",
            start_dir,
            "Archive (*.zip)",
        )
        if not p:
            return

        src_zip = Path(p).resolve()
        if not src_zip.exists():
            QMessageBox.warning(self, "Not found", f"File not found:\n{src_zip}")
            return

        # Where to put the repacked imscc
        try:
            import time
            ts = time.strftime("%Y%m%d_%H%M%S")
            out_dir = (WORK_DIR / "archive_imports" / ts)
            out_dir.mkdir(parents=True, exist_ok=True)
            out_imscc = out_dir / f"{src_zip.stem}.imscc"
        except Exception:
            QMessageBox.critical(self, "Import failed", "Could not create a working folder for archive import.")
            return

        self.log.appendPlainText(f"Importing archive as LMS cartridge:\n{src_zip}\n")
        try:
            normalize_bb_archive_to_imscc(src_zip, out_imscc, work_dir=out_dir)
        except Exception as e:
            QMessageBox.critical(
                self,
                "Import failed",
                "Could not repackage this archive as an IMSCC input.\n\n"
                f"{e}",
            )
            return

        # Treat the repacked imscc as the selected LMS input
        self.lms_path = out_imscc.resolve()
        try:
            self.lms_edit.setText(str(self.lms_path))
        except Exception:
            pass

        self._load_lms_into_reader()
        self._try_auto_build_expected_manifest()


    def choose_lms(self):


        p, _ = QFileDialog.getOpenFileName(self, "Select LMS cartridge", "", "Cartridge (*.imscc)")


        if not p:


            return


        self.lms_path = Path(p)


        self.lms_edit.setText(p)


        self._load_lms_into_reader()

        # If both LMS + Template are available, auto-build Expected Manifest
        self._try_auto_build_expected_manifest()

    def choose_template(self):
        # Backward-compat shim: "choose_template" now means selecting a session-only
        # alternate template via the Template menu.
        self.choose_alternate_template_for_session()
    def _converted_picker_start_dir(self) -> Path:
        if self.out_path_last and self.out_path_last.exists():
            return self.out_path_last.parent
        if self.last_converted_dir and self.last_converted_dir.exists():
            return self.last_converted_dir
        if EXPORTS_DIR.exists():
            return EXPORTS_DIR
        return APP_BASE

    def choose_and_read_converted(self) -> None:
        start_dir = str(self._converted_picker_start_dir())
        p, _ = QFileDialog.getOpenFileName(
            self,
            "Select Converted cartridge to read",
            start_dir,
            "Cartridge (*.imscc)",
        )
        if not p:
            return

        imscc = Path(p).resolve()
        if not imscc.exists():
            QMessageBox.warning(self, "Not found", f"File not found:\n{imscc}")
            return

        self.last_converted_dir = imscc.parent
        self.out_path_last = imscc

        try:
            self.log.appendPlainText("\nReading Converted cartridge...\n")
            model = read_cartridge(imscc, logger=lambda s: self.log.appendPlainText(s))
            self.on_done_model(model)
            self.load_converted_cartridge(imscc, out_model=self.out_model)
            self.log.appendPlainText(f"Converted read complete. Raw files: {len(self.out_raw_files)}\n")

            self.view_mode.setCurrentText("Unzipped (Converted raw)")
            self.render_current_view()

            self.fix_manifest_btn.setEnabled(True)
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR while reading Converted:\n" + tb)
            QMessageBox.critical(self, "Read failed", "See log for details.")

    # ---------- log controls ----------
    def clear_log(self):
        self.log.clear()

    # ---------- hard reset ----------
    def reset_app(self):
        try:
            if self.scan_thread is not None and self.scan_thread.isRunning():
                self.scan_thread.quit()
                self.scan_thread.wait(1500)
        except Exception:
            pass
        self.scan_thread = None
        self.scan_worker = None

        if self.lms_reader_state is not None:
            try:
                cleanup_reader_state(self.lms_reader_state)
            except Exception:
                pass

        if self.template_reader_state is not None:
            try:
                cleanup_reader_state(self.template_reader_state)
            except Exception:
                pass

        if self.out_reader_state is not None:
            try:
                cleanup_reader_state(self.out_reader_state)
            except Exception:
                pass

        _wipe_dir_contents(WORK_DIR)

        
        self.lms_path = None
        # Clear session override and restore stored default template
        self.session_template_override = None
        try:
            self.template_path = get_default_populi_template_path()
        except Exception:
            self.template_path = None

        self.lms_edit.clear()
        self._reset_template_reader_state()
        self._refresh_template_ui()

        # Reset Converted directory back to the locked Converted folder if one is set
        self.last_converted_dir = EXPORTS_DIR
        if self.prefs.locked_converted_dir:
            try:
                d = Path(self.prefs.locked_converted_dir)
                if d.exists() and d.is_dir():
                    self.last_converted_dir = d
            except Exception:
                pass

        self.pop_week_numbers = []
        self.preview_items = []

        self.overrides = {}
        self.undo_stack.clear()
        self.redo_stack.clear()

        self.lms_reader_state = None
        self.template_reader_state = None
        self.lms_raw_files = []
        self.template_raw_files = []
        self.lms_tree = []
        self.template_tree = []

        self.out_reader_state = None
        self.out_raw_files = []
        self.out_tree = []
        self.out_model = None
        self.out_path_last = None

        self.tree.clear()
        self.raw_list.clear()

        self.view_mode.blockSignals(True)
        try:
            self.view_mode.setCurrentIndex(0)
        finally:
            self.view_mode.blockSignals(False)

        try:
            self._sync_view_controls_from_mode(self.view_mode.currentText())
        except Exception:
            pass

        self.raw_list.hide()
        self.tree.show()

        self.move_combo.clear()
        self.move_combo.addItem("Move to...")
        self.apply_move_btn.setEnabled(False)

        self.undo_btn.setEnabled(False)
        self.redo_btn.setEnabled(False)

        self._set_main_controls_enabled(True)

        self.log.appendPlainText("Reset complete. Ready for a fresh start.\n")

        self.clear_preview("Select a file in an Unzipped mode to preview it.\n")

        self.left_find_bar.setVisible(False)
        self.preview_find_bar.setVisible(False)

        self.render_current_view()

    # ---------- overrides ----------
    def overrides_path(self) -> Path | None:
        if not self.lms_path:
            return None
        name = _safe_filename(self.lms_path.stem)
        return OVERRIDES_DIR / f"{name}.overrides.json"

    def load_overrides(self):
        self.overrides = {}
        op = self.overrides_path()
        if not op or not op.is_file():
            return
        try:
            data = json.loads(op.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self.overrides = {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, dict)}
        except Exception:
            self.log.appendPlainText("Warning: Could not load overrides JSON, starting fresh.")

    def save_overrides(self):
        op = self.overrides_path()
        if not op:
            return
        try:
            op.parent.mkdir(parents=True, exist_ok=True)
            op.write_text(json.dumps(self.overrides, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            self.log.appendPlainText("Warning: Could not write overrides JSON.")



    # ---------- session persistence ----------
    def _sessions_autosave_path(self) -> Path:
        try:
            SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        return SESSIONS_DIR / 'autosave.session.json'

    def _update_session_status(self, text: str) -> None:
        lab = getattr(self, 'session_status_label', None)
        if lab is None:
            return
        try:
            lab.setText(text)
        except Exception:
            pass

    def _mark_session_dirty(self) -> None:
        self.session_dirty = True
        # If never saved, keep 'not saved'. Otherwise indicate unsaved changes.
        if self._last_session_save_iso:
            kind = 'Manual' if self._last_session_save_kind == 'manual' else 'Auto'
            self._update_session_status(f"Session: {kind} saved {self._last_session_save_iso} (unsaved changes)")
        else:
            self._update_session_status('Session: not saved')

    def _mark_session_saved(self, kind: str) -> None:
        self.session_dirty = False
        self._last_session_save_kind = kind
        try:
            iso = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        except Exception:
            iso = ''
        self._last_session_save_iso = iso
        prefix = 'Manual saved' if kind == 'manual' else 'Auto saved'
        self._update_session_status(f"Session: {prefix} {iso}")

    def _serialize_session(self) -> dict:
        data: dict = {
            'version': 1,
            'saved_at': datetime.now().isoformat(timespec='seconds'),
            'lms_path': str(self.lms_path) if getattr(self, 'lms_path', None) else '',
            'out_path_last': str(getattr(self, 'out_path_last', '') or ''),
            'overrides': self.overrides if isinstance(getattr(self, 'overrides', None), dict) else {},
            'undo_stack': [ {'lms_ids': a.lms_ids, 'before': a.before, 'after': a.after} for a in getattr(self, 'undo_stack', []) ],
            'redo_stack': [ {'lms_ids': a.lms_ids, 'before': a.before, 'after': a.after} for a in getattr(self, 'redo_stack', []) ],
            'ui': {
                'source_tab': int(getattr(self, 'source_tabs', QTabWidget()).currentIndex()) if hasattr(self, 'source_tabs') else 0,
                'view_kind': str(getattr(self, 'view_kind', QComboBox()).currentText()) if hasattr(self, 'view_kind') else '',
                'right_tab': int(getattr(self, 'right_tabs', QTabWidget()).currentIndex()) if hasattr(self, 'right_tabs') else 0,
                'view_mode': str(getattr(self, 'view_mode', QComboBox()).currentText()) if hasattr(self, 'view_mode') else '',
            },
        }
        return data

    def _apply_session(self, data: dict) -> None:
        if not isinstance(data, dict):
            raise ValueError('Session data is not a dict')

        lms_path = str(data.get('lms_path') or '').strip()
        out_path_last = str(data.get('out_path_last') or '').strip()
        overrides = data.get('overrides') if isinstance(data.get('overrides'), dict) else {}

        # Paths
        self.lms_path = Path(lms_path) if lms_path else None
        try:
            self.lms_edit.setText(lms_path)
        except Exception:
            pass
        try:
            self.out_path_last = Path(out_path_last) if out_path_last else None
        except Exception:
            pass

        # Restore overrides and undo/redo
        self.overrides = {k: v for k, v in overrides.items() if isinstance(k, str) and isinstance(v, dict)}
        self.undo_stack = []
        self.redo_stack = []
        for k, target in (('undo_stack', self.undo_stack), ('redo_stack', self.redo_stack)):
            arr = data.get(k) or []
            if isinstance(arr, list):
                for it in arr:
                    if isinstance(it, dict):
                        try:
                            target.append(MoveAction(lms_ids=list(it.get('lms_ids') or []), before=dict(it.get('before') or {}), after=dict(it.get('after') or {})))
                        except Exception:
                            pass

        # Re-load LMS into reader and rebuild preview/bindings
        if self.lms_path and self.lms_path.exists():
            self._load_lms_into_reader()
            try:
                self._try_auto_build_expected_manifest()
            except Exception:
                pass
        else:
            self.log.appendPlainText('Session restore: LMS path missing or not found; load the cartridge manually.\n')

        # Apply UI selections
        ui = data.get('ui') if isinstance(data.get('ui'), dict) else {}
        try:
            if hasattr(self, 'source_tabs') and isinstance(ui.get('source_tab'), int):
                self.source_tabs.setCurrentIndex(max(0, ui.get('source_tab')))
        except Exception:
            pass
        try:
            if hasattr(self, 'right_tabs') and isinstance(ui.get('right_tab'), int):
                self.right_tabs.setCurrentIndex(max(0, ui.get('right_tab')))
        except Exception:
            pass
        try:
            vk = str(ui.get('view_kind') or '').strip()
            if hasattr(self, 'view_kind') and vk:
                self.view_kind.setCurrentText(vk)
        except Exception:
            pass
        try:
            vm = str(ui.get('view_mode') or '').strip()
            if hasattr(self, 'view_mode') and vm:
                self.view_mode.setCurrentText(vm)
        except Exception:
            pass

        self._sync_undo_redo()
        self.render_current_view()

    def _configure_autosave_timer(self) -> None:
        enabled = bool(getattr(self.prefs, 'autosave_enabled', False))
        minutes = int(getattr(self.prefs, 'autosave_interval_minutes', 5) or 5)
        if minutes < 1:
            minutes = 1
        if enabled:
            self.autosave_timer.start(minutes * 60 * 1000)
        else:
            self.autosave_timer.stop()

    def _on_autosave_timer(self) -> None:
        if not bool(getattr(self.prefs, 'autosave_enabled', False)):
            return
        if not self.session_dirty:
            return
        try:
            p = self._sessions_autosave_path()
            p.write_text(json.dumps(self._serialize_session(), indent=2, ensure_ascii=False), encoding='utf-8')
            self._mark_session_saved('autosave')
        except Exception:
            self._update_session_status('Session: autosave failed')

    def save_session(self) -> None:
        if self.session_path is None:
            self.save_session_as()
            return
        try:
            self.session_path.parent.mkdir(parents=True, exist_ok=True)
            self.session_path.write_text(json.dumps(self._serialize_session(), indent=2, ensure_ascii=False), encoding='utf-8')
            self._mark_session_saved('manual')
        except Exception:
            QMessageBox.critical(self, 'Save failed', 'Could not save session file. See log for details.')
            self.log.appendPlainText(traceback.format_exc())

    def save_session_as(self) -> None:
        start_dir = str(SESSIONS_DIR if SESSIONS_DIR.exists() else APP_BASE)
        p, _ = QFileDialog.getSaveFileName(self, 'Save Session As', start_dir, 'Session (*.session.json)')
        if not p:
            return
        self.session_path = Path(p)
        self.save_session()

    def load_session_dialog(self) -> None:
        start_dir = str(SESSIONS_DIR if SESSIONS_DIR.exists() else APP_BASE)
        p, _ = QFileDialog.getOpenFileName(self, 'Load Session', start_dir, 'Session (*.session.json)')
        if not p:
            return
        self.load_session(Path(p))

    def load_session(self, p: Path) -> None:
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
            self.session_path = p
            self._apply_session(data)
            self._mark_session_saved('manual')
        except Exception:
            QMessageBox.critical(self, 'Load failed', 'Could not load session file. See log for details.')
            self.log.appendPlainText(traceback.format_exc())

    def load_last_autosave(self) -> None:
        p = self._sessions_autosave_path()
        if not p.exists():
            QMessageBox.information(self, 'Autosave', 'No autosave session was found.')
            return
        self.load_session(p)
    # ---------- selection-aware view switching ----------

    def closeEvent(self, event) -> None:
        # Prompt to save session if there are unsaved changes.
        try:
            if getattr(self, 'session_dirty', False):
                resp = QMessageBox.question(
                    self,
                    'Unsaved session',
                    'You have unsaved session changes. Save before exiting?',
                    QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                    QMessageBox.Yes,
                )
                if resp == QMessageBox.Cancel:
                    event.ignore()
                    return
                if resp == QMessageBox.Yes:
                    self.save_session()
        except Exception:
            pass

        # Best-effort autosave on close if enabled
        try:
            if bool(getattr(self.prefs, 'autosave_enabled', False)) and getattr(self, 'session_dirty', False):
                p = self._sessions_autosave_path()
                p.write_text(json.dumps(self._serialize_session(), indent=2, ensure_ascii=False), encoding='utf-8')
        except Exception:
            pass

        return super().closeEvent(event)
    def _norm_rel(self, rel: str) -> str:
        return rel.replace("\\", "/").lstrip("/")

    def _manifest_maps(self, state: ReaderState | None) -> tuple[dict[str, str], dict[str, str]]:
        """
        Returns (id_to_href, href_to_id) from imsmanifest.xml for the given reader state.
        Best-effort: handles namespaces and picks sensible hrefs.
        """
        if state is None or not state.manifest_path or not state.manifest_path.exists():
            return ({}, {})

        # Cache by ReaderState identity, but invalidate automatically when the
        # manifest file changes on disk. This matters because features like
        # "Fix Manifest" edit imsmanifest.xml in-place while keeping the same
        # ReaderState object alive.
        cache_key = f"_manifest_cache_{id(state)}"
        cur_mtime = None
        try:
            cur_mtime = state.manifest_path.stat().st_mtime_ns
        except Exception:
            cur_mtime = None

        cached = getattr(self, cache_key, None)
        if isinstance(cached, tuple) and len(cached) == 3:
            a, b, m = cached
            if isinstance(a, dict) and isinstance(b, dict) and m == cur_mtime:
                return a, b

        id_to_href: dict[str, str] = {}
        href_to_id: dict[str, str] = {}

        try:
            raw = state.manifest_path.read_text(encoding="utf-8", errors="replace")
            root = ET.fromstring(raw)

            def _ns_of(tag: str) -> str:
                if tag.startswith("{") and "}" in tag:
                    return tag.split("}", 1)[0][1:]
                return ""

            ns = _ns_of(root.tag)

            def _q(name: str) -> str:
                return f"{{{ns}}}{name}" if ns else name

            # Build maps from <resources><resource identifier="..."> with @href or first <file href="...">
            resources = root.find(".//" + _q("resources"))
            if resources is not None:
                for res in resources.findall(_q("resource")):
                    rid = (res.get("identifier") or "").strip()
                    if not rid:
                        continue
                    href = (res.get("href") or "").strip()
                    if not href:
                        # pick first file href
                        file_el = res.find(_q("file"))
                        if file_el is not None:
                            href = (file_el.get("href") or "").strip()
                    if not href:
                        continue
                    href = self._norm_rel(href)
                    id_to_href[rid] = href
                    href_to_id.setdefault(href, rid)

                    # also map each <file href="..."> back to this resource id
                    for fe in res.findall(_q("file")):
                        fh = (fe.get("href") or "").strip()
                        if not fh:
                            continue
                        fh = self._norm_rel(fh)
                        href_to_id.setdefault(fh, rid)

        except Exception:
            # Best effort only
            id_to_href = {}
            href_to_id = {}

        setattr(self, cache_key, (id_to_href, href_to_id, cur_mtime))
        return id_to_href, href_to_id

    def _raw_item_index_for_rel(self, rel: str) -> int:
        reln = self._norm_rel(rel)
        for i in range(self.raw_list.count()):
            it = self.raw_list.item(i)
            if it and self._norm_rel(it.text()) == reln:
                return i
        return -1

    def _select_raw_by_rel(self, rel: str) -> bool:
        idx = self._raw_item_index_for_rel(rel)
        if idx < 0:
            return False
        self.raw_list.blockSignals(True)
        try:
            self.raw_list.setCurrentRow(idx)
            it = self.raw_list.item(idx)
            if it:
                self.raw_list.scrollToItem(it)
        finally:
            self.raw_list.blockSignals(False)
        return True

    def _find_tree_item_by_ref_or_href(self, ref_or_href: str) -> QTreeWidgetItem | None:
        target = (ref_or_href or "").strip()
        if not target:
            return None

        def walk(item: QTreeWidgetItem) -> QTreeWidgetItem | None:
            # Column 1 is "id/ref"
            try:
                if (item.text(1) or "").strip() == target:
                    return item
            except Exception:
                pass
            for i in range(item.childCount()):
                found = walk(item.child(i))
                if found is not None:
                    return found
            return None

        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            if top is None:
                continue
            found = walk(top)
            if found is not None:
                return found
        return None

    def _select_tree_item(self, item: QTreeWidgetItem) -> None:
        self.tree.blockSignals(True)
        try:
            self.tree.clearSelection()
            item.setSelected(True)
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)
        finally:
            self.tree.blockSignals(False)

    def _current_tree_ref(self) -> str | None:
        items = self.tree.selectedItems()
        if not items:
            return None
        ref = (items[0].text(1) or "").strip()
        return ref or None

    def _current_raw_rel(self) -> str | None:
        items = self.raw_list.selectedItems()
        if not items:
            return None
        rel = (items[0].text() or "").strip()
        return rel or None

    def _active_reader_state_for_mode(self, mode: str) -> ReaderState | None:
        mode = mode.strip()
        # Expected Manifest is still backed by the LMS reader state (we're previewing/mapping files from the LMS cartridge).
        if mode in {"LMS", "Expected Manifest", "Unzipped (LMS raw)"}:
            return self.lms_reader_state
        if mode in {"Converted", "Unzipped (Converted raw)"}:
            return self.out_reader_state
        if mode in {"Unzipped (Template raw)"}:
            return self.template_reader_state
        return None

    def _normal_mode_for_raw_mode(self, raw_mode: str) -> str | None:
        raw_mode = raw_mode.strip()
        if raw_mode == "Unzipped (LMS raw)":
            return "LMS"
        if raw_mode == "Unzipped (Converted raw)":
            return "Converted"
        return None  # template raw has no normal mode

    def _raw_mode_for_normal_mode(self, normal_mode: str) -> str | None:
        normal_mode = normal_mode.strip()
        if normal_mode in {"LMS", "Expected Manifest"}:
            return "Unzipped (LMS raw)"
        if normal_mode == "Converted":
            return "Unzipped (Converted raw)"
        return None

    def _resolve_tree_selection_to_rel(self, mode: str) -> str | None:
        """
        Given current tree selection in a "normal" view, return the best matching relative file path
        for the corresponding raw view.
        """
        ref = self._current_tree_ref()
        if not ref:
            return None

        # If it already looks like a file path, use it.
        if "/" in ref or "\\" in ref or "." in ref:
            candidate = self._norm_rel(ref)
            if candidate:
                return candidate

        state = self._active_reader_state_for_mode(mode)
        id_to_href, _ = self._manifest_maps(state)

        # Common case: ref is an identifier / identifierref
        href = id_to_href.get(ref)
        if href:
            return href

        # Sometimes ref strings contain an identifier embedded (best-effort)
        for k, v in id_to_href.items():
            if k and k in ref:
                return v

        return None

    def _resolve_raw_rel_to_tree_ref(self, raw_mode: str, rel: str) -> str | None:
        """
        Given a raw relative path, return a likely ref that exists in the tree (identifier or href).
        """
        reln = self._norm_rel(rel)
        if not reln:
            return None

        state = self._active_reader_state_for_mode(raw_mode)
        _, href_to_id = self._manifest_maps(state)

        # Prefer selecting by identifier if possible (more stable than href in some trees)
        rid = href_to_id.get(reln)
        if rid:
            return rid

        return reln

    def swap_to_raw_view_for_selected(self) -> None:
        mode = self.view_mode.currentText().strip()
        raw_mode = self._raw_mode_for_normal_mode(mode)
        if not raw_mode:
            return

        rel = self._resolve_tree_selection_to_rel(mode)
        if not rel:
            QMessageBox.information(self, "No file", "Select a file-like item first.")
            return

        # Switch view then select
        self.view_mode.setCurrentText(raw_mode)
        self.render_current_view()
        if not self._select_raw_by_rel(rel):
            # Fallback: try selecting by normalized match only
            QMessageBox.information(self, "Not found", "Could not locate that file in the raw view.")

    def swap_to_normal_view_for_selected(self) -> None:
        raw_mode = self.view_mode.currentText().strip()
        normal_mode = self._normal_mode_for_raw_mode(raw_mode)
        if not normal_mode:
            return

        rel = self._current_raw_rel()
        if not rel:
            QMessageBox.information(self, "No selection", "Select a file first.")
            return

        target_ref = self._resolve_raw_rel_to_tree_ref(raw_mode, rel)
        if not target_ref:
            return

        self.view_mode.setCurrentText(normal_mode)
        self.render_current_view()

        # Try identifier first, then href
        item = self._find_tree_item_by_ref_or_href(target_ref)
        if item is None and target_ref != rel:
            item = self._find_tree_item_by_ref_or_href(rel)

        if item is None:
            QMessageBox.information(self, "Not found", "Could not locate a matching item in the normal view.")
            return

        self._select_tree_item(item)


    
    def _modes_for_source(self, src: int) -> dict[str, str]:
        """
        Return internal view_mode strings for a given source tab index:
        0 = LMS, 1 = Converted.
        Keys: "Actual", "Manifest", optionally "Expected".
        """
        if int(src) == 0:
            return {
                "Actual": "Unzipped (LMS raw)",
                "Manifest": "LMS",
                "Expected": "Expected Manifest",
            }
        return {
            "Actual": "Unzipped (Converted raw)",
            "Manifest": "Converted",
        }

    def _jump_to_mode_by_rel(self, target_mode: str, rel: str, source_mode: str) -> None:
        """Jump to target view_mode and try to select the same file (by rel/href/id)."""
        if not rel:
            return

        target_mode = (target_mode or "").strip()
        source_mode = (source_mode or "").strip()

        # Raw (unzipped) target
        if target_mode.startswith("Unzipped"):
            self.view_mode.setCurrentText(target_mode)
            self.render_current_view()
            if not self._select_raw_by_rel(rel):
                QMessageBox.information(self, "Not found", "Could not locate that file in the Actual view.")
            return

        # Normal (tree) target
        self.view_mode.setCurrentText(target_mode)
        self.render_current_view()

        candidates: list[str] = []

        # If coming from raw, try resolving to an identifier first
        if source_mode.startswith("Unzipped"):
            tref = self._resolve_raw_rel_to_tree_ref(source_mode, rel)
            if tref:
                candidates.append(str(tref))

        # If coming from a tree, try current ref first
        if not source_mode.startswith("Unzipped"):
            cur_ref = self._current_tree_ref()
            if cur_ref:
                candidates.append(str(cur_ref))

        # Always try the rel itself
        candidates.append(rel)

        # Try normalized rel too
        nrel = self._norm_rel(rel)
        if nrel and nrel != rel:
            candidates.append(nrel)

        for c in candidates:
            if not c:
                continue
            item = self._find_tree_item_by_ref_or_href(c)
            if item is not None:
                self._select_tree_item(item)
                return

        QMessageBox.information(self, "Not found", "Could not locate a matching item in the target view.")


    def _on_tree_context_menu(self, pos) -> None:
        mode = self.view_mode.currentText().strip()
        raw_mode = self._raw_mode_for_normal_mode(mode) or ""
        if not self.tree.selectedItems():
            return

        rel = self._resolve_tree_selection_to_rel(mode)
        if not rel:
            QMessageBox.information(self, "No file", "Select a file-like item first.")
            return

        menu = QMenu(self)

        options = []
        src = int(self.source_tabs.currentIndex())
        modes = self._modes_for_source(src)

        # Offer jumps to any other available view types for this same source.
        for kind in ("Actual", "Manifest", "Expected"):
            if kind not in modes:
                continue
            target = modes[kind]
            if target == raw_mode:
                continue
            options.append((f"Show this file in {kind} view", target))


        for label, target in options:
            if target == mode:
                continue
            act = QAction(label, self)
            act.triggered.connect(lambda checked=False, t=target, r=rel, s=mode: self._jump_to_mode_by_rel(t, r, s))
            menu.addAction(act)

        menu.exec(self.tree.viewport().mapToGlobal(pos))


    def _on_raw_context_menu(self, pos) -> None:
        raw_mode = self.view_mode.currentText().strip()
        if not self.raw_list.selectedItems():
            return

        rel = self._current_raw_rel()
        if not rel:
            QMessageBox.information(self, "No selection", "Select a file first.")
            return

        menu = QMenu(self)

        options = []
        src = int(self.source_tabs.currentIndex())
        modes = self._modes_for_source(src)

        # Offer jumps to any other available view types for this same source.
        for kind in ("Actual", "Manifest", "Expected"):
            if kind not in modes:
                continue
            target = modes[kind]
            if target == raw_mode:
                continue
            options.append((f"Show this file in {kind} view", target))


        for label, target in options:
            if target == raw_mode:
                continue
            act = QAction(label, self)
            act.triggered.connect(lambda checked=False, t=target, r=rel, s=raw_mode: self._jump_to_mode_by_rel(t, r, s))
            menu.addAction(act)

        menu.exec(self.raw_list.viewport().mapToGlobal(pos))

    def _set_combo_item_enabled(self, combo: QComboBox, text: str, enabled: bool) -> None:
        """Enable/disable a specific QComboBox item by visible text."""
        try:
            model = combo.model()
            for i in range(combo.count()):
                if combo.itemText(i) == text:
                    it = model.item(i)
                    if it is not None:
                        it.setEnabled(enabled)
                    break
        except Exception:
            pass

    def _sync_view_controls_from_mode(self, mode: str) -> None:
        # Template views are not exposed; treat them as LMS.
        if (mode or '').strip() in {'Template', 'Unzipped (Template raw)'}:
            mode = 'LMS'
        """Keep Source tabs + View type in sync with the internal self.view_mode."""
        mode = (mode or "").strip()

        # Determine source tab + view kind
        if mode in {"LMS", "Unzipped (LMS raw)", "Expected Manifest"}:
            src = 0
            kind = "Manifest" if mode == "LMS" else ("Expected" if mode == "Expected Manifest" else "Actual")
        elif mode in {"Template", "Unzipped (Template raw)"}:
            src = 1
            kind = "Manifest" if mode == "Template" else "Actual"
        else:
            src = 2
            kind = "Manifest" if mode == "Converted" else "Actual"

        # Enable Expected only for LMS source
        self._set_combo_item_enabled(self.view_kind, "Expected", src == 0)

        # Apply without recursion
        self.source_tabs.blockSignals(True)
        self.view_kind.blockSignals(True)
        try:
            self.source_tabs.setCurrentIndex(src)
            self.view_kind.setCurrentText(kind)
        finally:
            self.source_tabs.blockSignals(False)
            self.view_kind.blockSignals(False)

    def _mode_from_view_controls(self) -> str:
        src = int(self.source_tabs.currentIndex())
        kind = self.view_kind.currentText().strip()

        if src == 0:  # LMS
            if kind == "Actual":
                return "Unzipped (LMS raw)"
            if kind == "Expected":
                return "Expected Manifest"
            return "LMS"

        # Converted
        if kind == "Actual":
            return "Unzipped (Converted raw)"
        return "Converted"

    def _on_view_controls_changed(self) -> None:
        """UI handler for Source tabs + View type."""
        try:
            # Enable Expected only for LMS.
            src = int(self.source_tabs.currentIndex())
            self._set_combo_item_enabled(self.view_kind, "Expected", src == 0)

            # If the user is on a source that doesn't allow Expected, fall back to Manifest.
            if src != 0 and self.view_kind.currentText().strip() == "Expected":
                self.view_kind.setCurrentText("Manifest")

            self.view_mode.setCurrentText(self._mode_from_view_controls())
        except Exception:
            pass

    # ---------- view switching ----------
    def on_view_mode_changed(self):
        # Keep the new UI controls in sync even when other code paths change view_mode.
        try:
            self._sync_view_controls_from_mode(self.view_mode.currentText())
        except Exception:
            pass
        self.render_current_view()
        self._sync_move_controls()

    def render_current_view(self):
        mode = self.view_mode.currentText().strip()

        if mode in {
            "Unzipped (LMS raw)",
            "Unzipped (Template raw)",
            "Unzipped (Converted raw)",
        }:
            self.tree.hide()
            self.raw_list.show()
            self.apply_move_btn.setEnabled(False)
            self.render_raw_view()
            self._set_log_view_info(self._build_info_for_view(mode))

            self.relocate_out_btn.setEnabled(mode == "Unzipped (Converted raw)" and self.out_reader_state is not None)
            return

        self.raw_list.hide()
        self.tree.show()

        self.relocate_out_btn.setEnabled(False)

        if mode == "LMS":
            self.apply_move_btn.setEnabled(False)
            self.render_lms_view()
            self._set_log_view_info(self._build_info_for_view(mode))
            return

        if mode == "Template":
            self.apply_move_btn.setEnabled(False)
            self.render_template_view()
            self._set_log_view_info(self._build_info_for_view(mode))
            return

        if mode == "Converted":
            self.apply_move_btn.setEnabled(False)
            self.render_converted_view()
            self._set_log_view_info(self._build_info_for_view(mode))
            return

        self.render_expected_manifest()
        self._sync_move_controls()
        self._set_log_view_info(self._build_info_for_view(mode))

    def render_raw_view(self):
        self.raw_list.clear()
        mode = self.view_mode.currentText().strip()

        if mode == "Unzipped (Template raw)":
            if not self.template_reader_state:
                self.raw_list.addItem("No template loaded. Click Read Populi Template first.")
                return
            base = self.template_reader_state.lms_root
            for p in self.template_raw_files:
                rel = p.relative_to(base).as_posix()
                it = QListWidgetItem(rel)
                it.setData(Qt.UserRole, str(p))
                self.raw_list.addItem(it)
            return

        if mode == "Unzipped (Converted raw)":
            if not self.out_reader_state:
                self.raw_list.addItem("No Converted loaded. Run Conversion or Read Converted (.imscc).")
                return
            base = self.out_reader_state.lms_root
            for p in self.out_raw_files:
                rel = p.relative_to(base).as_posix()
                it = QListWidgetItem(rel)
                it.setData(Qt.UserRole, str(p))
                self.raw_list.addItem(it)
            return

        if not self.lms_reader_state:
            self.raw_list.addItem("No LMS export loaded. Click Read LMS first.")
            return
        base = self.lms_reader_state.lms_root
        for p in self.lms_raw_files:
            rel = p.relative_to(base).as_posix()
            it = QListWidgetItem(rel)
            it.setData(Qt.UserRole, str(p))
            self.raw_list.addItem(it)

    def on_raw_selected(self):
        items = self.raw_list.selectedItems()
        if not items:
            self.clear_preview("No file selected.")
            return

        path_str = items[0].data(Qt.UserRole)
        if not isinstance(path_str, str):
            return

        p = Path(path_str)
        self._set_current_preview_path(p)

        mode = self.view_mode.currentText().strip()
        self.relocate_out_btn.setEnabled(mode == "Unzipped (Converted raw)" and self.out_reader_state is not None)

        # Keep log history; do not clear on selection.

        if self.right_tabs.currentWidget() is self.preview_host:
            self._preview_file(p)
            return

        try:
            text = p.read_text(encoding="utf-8", errors="replace")
            snippet = text[:4000]
            self.log.appendPlainText(f"\n--- {p.name} ---\n{snippet}\n")
        except Exception as e:
            self.log.appendPlainText(f"\nCould not read file: {p}\n{e}\n")

    def render_lms_view(self):
        self.tree.clear()
        self.tree.setHeaderLabels(["LMS", "identifier", "type"])

        if not self.lms_reader_state:
            self.tree.addTopLevelItem(QTreeWidgetItem(["No LMS export loaded. Click Read LMS first.", "", ""]))
            self.tree.expandToDepth(1)
            return

        top = QTreeWidgetItem(["imsmanifest.xml", "", ""])
        self.tree.addTopLevelItem(top)

        if not self.lms_tree:
            msg = "Manifest missing or could not be parsed."
            if self.lms_reader_state.manifest_path and self.lms_reader_state.manifest_path.exists():
                msg = "Manifest present but could not be parsed."
            top.addChild(QTreeWidgetItem([msg, "", ""]))
            self.tree.expandToDepth(2)
            return

        def add_node(parent: QTreeWidgetItem, n: ManifestNode):
            item = QTreeWidgetItem([n.title, n.ref, n.kind])
            # Store stable metadata so we can re-place or move references without guessing.
            # UI should not infer meaning; it should just move/place what the user selected.
            item.setData(0, Qt.UserRole, {"kind": n.kind, "ref": n.ref, "title": n.title})
            parent.addChild(item)
            for ch in n.children:
                add_node(item, ch)

        for n in self.lms_tree:
            add_node(top, n)

        self.tree.expandToDepth(3)

    def render_template_view(self):
        if not getattr(self, "template_reader_state", None):
            self.tree.clear()
            self.tree.show()
            self.raw_list.hide()
            self.tree.setHeaderLabels(["Title", "id/ref", "kind"])
            self.tree.addTopLevelItem(QTreeWidgetItem(["(No template loaded)", "", ""]))
            return

        self.tree.clear()
        self.tree.show()
        self.raw_list.hide()
        self.tree.setHeaderLabels(["Title", "id/ref", "kind"])

        top = QTreeWidgetItem(["imsmanifest.xml", "", ""])
        self.tree.addTopLevelItem(top)

        nodes = getattr(self, "template_tree", None)
        if not nodes:
            top.addChild(QTreeWidgetItem(["(Template manifest missing or could not be parsed)", "", ""]))
            self.tree.expandToDepth(2)
            return

        def add_node(parent: QTreeWidgetItem, n: ManifestNode):
            item = QTreeWidgetItem([n.title, n.ref, n.kind])
            # store best-effort identifierref/id for preview + cross-selection
            if isinstance(n.ref, str) and n.ref.strip():
                item.setData(0, Qt.UserRole, n.ref.strip())
            parent.addChild(item)
            for ch in getattr(n, "children", []) or []:
                add_node(item, ch)

        try:
            for n in nodes:
                add_node(top, n)
        except Exception:
            top.addChild(QTreeWidgetItem(["(Template manifest could not be rendered)", "", ""]))

        self.tree.expandToDepth(3)


    def render_converted_view(self):
        self.tree.clear()
        self.tree.setHeaderLabels(["Converted", "identifier", "type"])

        if not self.out_reader_state:
            self.tree.addTopLevelItem(QTreeWidgetItem(["No Converted loaded. Run Conversion or Read Converted (.imscc).", "", ""]))
            self.tree.expandToDepth(1)
            return

        top = QTreeWidgetItem(["imsmanifest.xml", "", ""])
        self.tree.addTopLevelItem(top)

        if not self.out_tree:
            msg = "Manifest missing or could not be parsed."
            if self.out_reader_state.manifest_path and self.out_reader_state.manifest_path.exists():
                msg = "Manifest present but could not be parsed."
            top.addChild(QTreeWidgetItem([msg, "", ""]))
            self.tree.expandToDepth(2)
            return

        def add_node(parent: QTreeWidgetItem, n: ManifestNode):
            item = QTreeWidgetItem([n.title, n.ref, n.kind])
            try:
                item.setData(0, Qt.UserRole, {"kind": n.kind, "ref": n.ref, "title": n.title})
            except Exception:
                pass
            parent.addChild(item)
            for ch in n.children:
                add_node(item, ch)

        for n in self.out_tree:
            add_node(top, n)

        # Include files that exist in the .imscc but are not referenced in imsmanifest.xml
        try:
            _, href_to_id = self._manifest_maps(self.out_reader_state)
            out_root = self.out_reader_state.lms_root
            disk = []
            for p in self.out_raw_files:
                try:
                    rel = p.relative_to(out_root).as_posix()
                except Exception:
                    continue
                # skip obvious non-content
                name = rel.split("/")[-1].lower()
                if name in {"imsmanifest.xml", ".ds_store", "thumbs.db"}:
                    continue
                disk.append(rel)
            disk_set = set(disk)
            man_set = set(href_to_id.keys())
            excluded = sorted(disk_set - man_set)
            if excluded:
                ex_root = QTreeWidgetItem(["Excluded (not in manifest)", "", ""])
                top.addChild(ex_root)
                for rel in excluded:
                    ex_root.addChild(QTreeWidgetItem([rel, rel, "excluded"]))
        except Exception:
            pass

        self.tree.expandToDepth(3)

    def render_expected_manifest(self):
        self.tree.setHeaderLabels(["Expected Manifest", "LMS id", "kind"])
        self.populate_tree()

    # ---------- READ actions ----------

    def _load_lms_into_reader(self) -> None:
        """Load the currently selected LMS export into the reader state (unzip + manifest parse)."""
        if not self.lms_path:
            return

        # clear any existing state
        if self.lms_reader_state is not None:
            try:
                cleanup_reader_state(self.lms_reader_state)
            except Exception:
                pass
            self.lms_reader_state = None

        self.log.appendPlainText("Loading LMS export (unzipping + manifest parse)...\n")
        try:
            self.lms_reader_state = unzip_to_temp(self.lms_path)
            self.lms_raw_files = list_all_files(self.lms_reader_state.lms_root)
            self.lms_tree = parse_manifest_tree(self.lms_reader_state)
            try:
                self._add_recent_input(self.lms_path)
            except Exception:
                pass

            # If user is already in LMS raw view, refresh immediately
            if self.view_mode.currentText().strip() == "Unzipped (LMS raw)":
                self.render_current_view()

            self.log.appendPlainText(f"LMS loaded. Raw files: {len(self.lms_raw_files)}\n")
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR while loading LMS export:\n" + tb)
            QMessageBox.critical(self, "Load failed", "See log for details.")
        finally:
            self._sync_move_controls()

    def _load_template_into_reader(self) -> None:
        """Load the currently selected Populi template into the reader state (unzip)."""
        tpl = self._effective_template_path()
        if not tpl:
            return

        if self.template_reader_state is not None:
            try:
                cleanup_reader_state(self.template_reader_state)
            except Exception:
                pass
            self.template_reader_state = None

        self.log.appendPlainText("Loading Populi template (unzipping)...\n")
        try:
            self.template_reader_state = unzip_to_temp(tpl)
            self.template_raw_files = list_all_files(self.template_reader_state.lms_root)
            self.template_tree = parse_manifest_tree(self.template_reader_state)

            if self.view_mode.currentText().strip() in {"Unzipped (Template raw)", "Template"}:
                self.render_current_view()

            self.log.appendPlainText(f"Template loaded. Raw files: {len(self.template_raw_files)}\n")
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR while loading template:\n" + tb)
            QMessageBox.critical(self, "Load failed", "See log for details.")
        finally:
            self._sync_move_controls()
    def read_lms_only(self):
        if not self.lms_path:
            QMessageBox.warning(self, "Missing file", "Select a LMS export (.imscc) first.")
            return
        self._load_lms_into_reader()


    def force_read_imscc_input(self) -> None:
        """Backup action: force re-read of selected .imscc inputs."""
        did_any = False

        if self.lms_path:
            self._load_lms_into_reader()
            did_any = True

        if getattr(self, "template_path", None):
            self._load_template_into_reader()
            did_any = True

        if not did_any:
            QMessageBox.information(
                self,
                "Nothing to read",
                "No LMS or Template .imscc is selected. Use the Load buttons first.",
            )
            return

        # Refresh left viewer based on current selection
        try:
            self.on_view_mode_changed()
        except Exception:
            pass

    def read_template_only(self):
        self._load_template_into_reader()

    def read_both_build_expected_manifest(self):
        tpl = self._effective_template_path()
        if not self.lms_path or not tpl:
            QMessageBox.warning(self, "Missing files", "Select a LMS export (.imscc) first.")
            return

        self.load_overrides()

        self.log.appendPlainText("Reading both cartridges and building Expected Manifest preview structure...\n")
        try:
            pop_weeks, items = build_preview(
                lms_imscc=self.lms_path,
                pop_template_imscc=tpl,
                logger=lambda s: self.log.appendPlainText(s.rstrip() + "\n"),
            )
            self.pop_week_numbers = pop_weeks
            self.preview_items = items
            self.populate_move_combo()

            self.log.appendPlainText(f"Expected Manifest preview build complete. Items: {len(items)}\n")

            if self.lms_reader_state is None:
                self.lms_reader_state = unzip_to_temp(self.lms_path)
                self.lms_raw_files = list_all_files(self.lms_reader_state.lms_root)
                self.lms_tree = parse_manifest_tree(self.lms_reader_state)

            if self.template_reader_state is None:
                self.template_reader_state = unzip_to_temp(tpl)
                self.template_raw_files = list_all_files(self.template_reader_state.lms_root)

            self.render_current_view()
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR while reading both:\n" + tb)
            QMessageBox.critical(self, "Read failed", "See log for details.")
        finally:
            self._sync_move_controls()

    def populate_move_combo(self):
        self.move_combo.blockSignals(True)
        try:
            self.move_combo.clear()
            self.move_combo.addItem("Move to...")

            for sec in COURSE_OVERVIEW_BUCKETS:
                self.move_combo.addItem(f"Course Overview > {sec}")

            for wk in self.pop_week_numbers:
                for sec in WEEK_BUCKETS:
                    self.move_combo.addItem(f"Week {wk} > {sec}")
        finally:
            self.move_combo.blockSignals(False)

        self._sync_move_controls()

    def _apply_overrides_to_item(self, it: PreviewItem) -> PreviewItem:
        ov = self.overrides.get(it.lms_identifierref)
        if not ov:
            return it
        week = ov.get("week")
        section = ov.get("section")
        if not isinstance(section, str) or not section.strip():
            return it
        if week is None:
            return PreviewItem(it.title, it.lms_identifierref, it.kind, None, section.strip(), it.source_bucket)
        if isinstance(week, int):
            return PreviewItem(it.title, it.lms_identifierref, it.kind, week, section.strip(), it.source_bucket)
        return it

    def populate_tree(self):
        self.tree.blockSignals(True)
        try:
            self.tree.clear()

            course_overview_node = QTreeWidgetItem(["Course Overview", "", ""])
            weeks_node = QTreeWidgetItem(["Weeks", "", ""])
            unknown_node = QTreeWidgetItem(["Unknown / Unplaced", "", ""])

            self.tree.addTopLevelItem(course_overview_node)
            self.tree.addTopLevelItem(weeks_node)
            self.tree.addTopLevelItem(unknown_node)

            week_nodes: dict[int, QTreeWidgetItem] = {}
            week_section_nodes: dict[tuple[int, str], QTreeWidgetItem] = {}

            for wk in self.pop_week_numbers:
                wn = QTreeWidgetItem([f"Week {wk}", "", ""])
                weeks_node.addChild(wn)
                week_nodes[wk] = wn

            co_sections: dict[str, QTreeWidgetItem] = {}
            for sec in list(COURSE_OVERVIEW_BUCKETS):
                n = QTreeWidgetItem([sec, "", ""])
                course_overview_node.addChild(n)
                co_sections[sec] = n

            def ensure_week_section(wk: int, sec: str) -> QTreeWidgetItem:
                key = (wk, sec)
                if key in week_section_nodes:
                    return week_section_nodes[key]
                parent = week_nodes.get(wk)
                if parent is None:
                    parent = QTreeWidgetItem([f"Week {wk}", "", ""])
                    weeks_node.addChild(parent)
                    week_nodes[wk] = parent
                sn = QTreeWidgetItem([sec, "", ""])
                parent.addChild(sn)
                week_section_nodes[key] = sn
                return sn

            for raw in self.preview_items:
                it = self._apply_overrides_to_item(raw)

                if it.week_num is None:
                    parent = co_sections.get(it.section) or unknown_node
                else:
                    if it.section in set(WEEK_BUCKETS):
                        parent = ensure_week_section(it.week_num, it.section)
                    else:
                        parent = unknown_node

                leaf = QTreeWidgetItem([it.title, it.lms_identifierref, it.kind])
                leaf.setData(0, Qt.UserRole, it.lms_identifierref)
                parent.addChild(leaf)

            self.tree.expandToDepth(2)
        finally:
            self.tree.blockSignals(False)

        self._sync_move_controls()

    # ---------- moves + undo ----------
    def selected_lms_ids(self) -> list[str]:
        ids: list[str] = []
        for item in self.tree.selectedItems():
            LMSid = item.data(0, Qt.UserRole)
            if isinstance(LMSid, str) and LMSid.strip():
                ids.append(LMSid.strip())
        return sorted(set(ids))

    def selected_converted_entries(self) -> list[dict]:
        entries: list[dict] = []
        for item in self.tree.selectedItems():
            d = item.data(0, Qt.UserRole)
            if isinstance(d, dict) and d.get("ref"):
                entries.append({
                    "kind": str(d.get("kind") or "").strip(),
                    "ref": str(d.get("ref") or "").strip(),
                    "title": str(d.get("title") or "").strip(),
                })
        # de-dupe
        seen = set()
        out: list[dict] = []
        for e in entries:
            key = (e.get("kind"), e.get("ref"), e.get("title"))
            if key in seen:
                continue
            seen.add(key)
            out.append(e)
        return out

    def parse_move_target(self, text: str) -> tuple[int | None, str] | None:
        text = text.strip()
        if not text or text == "Move to...":
            return None

        if text.startswith("Course Overview >"):
            sec = text.split(">", 1)[1].strip()
            return (None, sec) if sec else None

        if text.startswith("Week "):
            try:
                left, right = text.split(">", 1)
                parts = left.strip().split()
                if len(parts) < 2:
                    return None
                wk = int(parts[1])
                sec = right.strip()
                return (wk, sec) if sec else None
            except Exception:
                return None

        return None

    def apply_move(self):
        mode = self.view_mode.currentText().strip()

        target_text = self.move_combo.currentText()
        target = self.parse_move_target(target_text)
        if target is None:
            return

        # Expected Manifest: persist overrides (pre-conversion).
        if mode == "Expected Manifest":
            lms_ids = self.selected_lms_ids()
            if not lms_ids:
                QMessageBox.information(self, "No selection", "Select one or more items in the tree.")
                return

            week, section = target
            before = {k: dict(self.overrides.get(k, {})) for k in lms_ids}
            for LMSid in lms_ids:
                self.overrides[LMSid] = {"week": week, "section": section}
            after = {k: dict(self.overrides.get(k, {})) for k in lms_ids}

            self.undo_stack.append(MoveAction(lms_ids=lms_ids, before=before, after=after))
            self.redo_stack.clear()
            self.undo_btn.setEnabled(True)
            self.redo_btn.setEnabled(False)

            self.save_overrides()
            self._mark_session_dirty()
            self.populate_tree()
            self.log.appendPlainText(f"Moved {len(lms_ids)} item(s) to: {target_text}")
            self._sync_move_controls()
            return

        # Converted: move/place references inside the converted cartridge (post-conversion).
        if mode == "Converted":
            entries = self.selected_converted_entries()
            if not entries:
                QMessageBox.information(self, "No selection", "Select one or more items in the tree.")
                return
            try:
                self._apply_move_to_converted(entries, target)
                self.log.appendPlainText(f"Applied move to Converted: {len(entries)} item(s) -> {target_text}")
            except Exception:
                tb = traceback.format_exc()
                self.log.appendPlainText("\nERROR while applying move to Converted:\n" + tb)
                QMessageBox.critical(self, "Move failed", "See log for details.")
            finally:
                self._sync_move_controls()
            return

        QMessageBox.information(self, "Not available", "Moves are available in Expected Manifest or Converted Manifest.")
        return

    def _apply_move_to_converted(self, entries: list[dict], target: tuple[int | None, str]) -> None:
        """Apply a move/placement directly to the currently loaded converted cartridge."""
        if not self.out_reader_state or not self.out_reader_state.manifest_path or not self.out_reader_state.manifest_path.exists():
            raise RuntimeError("No Converted cartridge is loaded.")
        if not self.out_path_last or not self.out_path_last.exists():
            raise RuntimeError("No Converted .imscc path is available.")

        week, section = target
        mp = self.out_reader_state.manifest_path

        raw = mp.read_text(encoding="utf-8", errors="replace")
        tree = ET.ElementTree(ET.fromstring(raw))
        root = tree.getroot()

        def _ns_of(tag: str) -> str:
            if tag.startswith("{") and "}" in tag:
                return tag.split("}", 1)[0][1:]
            return ""

        ns_uri = _ns_of(root.tag)

        def _q(name: str) -> str:
            return f"{{{ns_uri}}}{name}" if ns_uri else name

        def _title_of_item(item_el: ET.Element) -> str:
            t = item_el.find(_q("title"))
            return ((t.text or "").strip() if t is not None else "")

        def _find_parent(el: ET.Element, needle: ET.Element) -> ET.Element | None:
            for child in list(el):
                if child is needle:
                    return el
                got = _find_parent(child, needle)
                if got is not None:
                    return got
            return None

        # Locate the main organization and the target section item.
        org_el = root.find(".//" + _q("organizations") + "/" + _q("organization"))
        if org_el is None:
            raise RuntimeError("imsmanifest.xml has no <organizations>/<organization>.")

        def _find_item_by_title(root_item: ET.Element, title: str) -> ET.Element | None:
            for it in root_item.findall(".//" + _q("item")):
                if _title_of_item(it) == title:
                    return it
            return None

        # Course Overview root item: best-effort match
        co_root = None
        for it in org_el.findall(".//" + _q("item")):
            t = _title_of_item(it)
            if t and "Course Overview" in t:
                co_root = it
                break
        if co_root is None:
            # fallback: first top-level item
            tops = org_el.findall(_q("item"))
            co_root = tops[0] if tops else None
        if co_root is None:
            raise RuntimeError("Could not locate Course Overview root item.")

        target_parent: ET.Element | None = None
        if week is None:
            # Course Overview section
            for child in co_root.findall(_q("item")):
                if _title_of_item(child) == section:
                    target_parent = child
                    break
        else:
            wk_title = f"Week {int(week)}"
            wk_root = _find_item_by_title(org_el, wk_title)
            if wk_root is not None:
                for child in wk_root.findall(_q("item")):
                    if _title_of_item(child) == section:
                        target_parent = child
                        break

        if target_parent is None:
            raise RuntimeError(f"Target section not found in Converted manifest: {target}")

        # Helpers: move an existing <item> node, or create a new <item> pointing to a <resource>.
        def _move_item_node(item_el: ET.Element) -> None:
            parent = _find_parent(org_el, item_el)
            if parent is None:
                return
            try:
                parent.remove(item_el)
            except Exception:
                return
            target_parent.append(item_el)

        def _place_resource(resource_id: str, title: str) -> None:
            new_item = ET.Element(_q("item"))
            new_item.set("identifier", "PPC_UI_" + uuid.uuid4().hex[:10])
            new_item.set("identifierref", resource_id)
            t = ET.SubElement(new_item, _q("title"))
            t.text = title or resource_id
            target_parent.append(new_item)

        # Apply each selected entry with no extra inference.
        for e in entries:
            kind = (e.get("kind") or "").strip()
            ref = (e.get("ref") or "").strip()
            title = (e.get("title") or "").strip()
            if not ref:
                continue

            if kind == "item":
                # Find the corresponding <item> element (match by ref + title).
                found = None
                for it in org_el.findall(".//" + _q("item")):
                    ident = (it.get("identifier") or "").strip()
                    identref = (it.get("identifierref") or "").strip()
                    if (identref == ref or ident == ref) and (_title_of_item(it) == title):
                        found = it
                        break
                if found is not None:
                    _move_item_node(found)
                continue

            # Resource node (or other manifest content): treat ref as a resource identifier.
            # Avoid placing file hrefs (paths) as identifierrefs.
            if kind not in {"group", "organization", "file", "href"} and ("/" not in ref and "\\" not in ref and "." not in ref):
                _place_resource(ref, title)

        # Write back + repack
        self._indent_etree(root)
        ET.ElementTree(root).write(str(mp), encoding="utf-8", xml_declaration=True)

        # Refresh cached state
        try:
            self.out_reader_state.manifest_tree = ET.parse(mp)
        except Exception:
            self.out_reader_state.manifest_tree = None

        # Repack converted cartridge and reload view
        self._rezip_folder_to_imscc(self.out_reader_state.lms_root, self.out_path_last)
        try:
            self.load_converted_cartridge(self.out_path_last, out_model=self.out_model)
        except Exception:
            pass
        self.render_current_view()

    def undo_move(self):
        if not self.undo_stack:
            return
        action = self.undo_stack.pop()

        for LMSid, state in action.before.items():
            if state:
                self.overrides[LMSid] = state
            else:
                self.overrides.pop(LMSid, None)

        self.redo_stack.append(action)
        self.undo_btn.setEnabled(bool(self.undo_stack))
        self.redo_btn.setEnabled(True)

        self.save_overrides()
        self._mark_session_dirty()
        if self.view_mode.currentText().strip() == "Expected Manifest":
            self.populate_tree()
        self.log.appendPlainText(f"Undo: restored {len(action.lms_ids)} item(s)")
        self._sync_move_controls()

    def redo_move(self):
        if not self.redo_stack:
            return
        action = self.redo_stack.pop()

        for LMSid, state in action.after.items():
            if state:
                self.overrides[LMSid] = state
            else:
                self.overrides.pop(LMSid, None)

        self.undo_stack.append(action)
        self.undo_btn.setEnabled(True)
        self.redo_btn.setEnabled(bool(self.redo_stack))

        self.save_overrides()
        self._mark_session_dirty()
        if self.view_mode.currentText().strip() == "Expected Manifest":
            self.populate_tree()
        self.log.appendPlainText(f"Redo: applied {len(action.lms_ids)} item(s)")
        self._sync_move_controls()

    # ---------- Converted loading ----------
    def load_converted_cartridge(self, out_path: Path, out_model: CartridgeModel | None = None) -> None:
        if self.out_reader_state is not None:
            try:
                cleanup_reader_state(self.out_reader_state)
            except Exception:
                pass
            self.out_reader_state = None

        self.out_path_last = out_path
        self.out_model = out_model

        self.out_reader_state = unzip_to_temp(out_path)
        self.out_raw_files = list_all_files(self.out_reader_state.lms_root)
        self.out_tree = parse_manifest_tree(self.out_reader_state)

        self.fix_manifest_btn.setEnabled(self.out_path_last is not None and self.out_path_last.exists())

    # ---------- manifest fix ----------
    def _manifest_should_skip(self, href: str) -> bool:
        h = href.replace("\\", "/").lstrip("/")
        if not h or h.endswith("/"):
            return True
        name = h.split("/")[-1].lower()
        if name in {"imsmanifest.xml", ".ds_store", "thumbs.db"}:
            return True
        if name.endswith(".tmp"):
            return True
        return False

    def _ensure_manifest_includes_all_files(self, imscc_path: Path) -> tuple[int, int]:
        """
        Returns: (added_count, total_files_seen)
        """
        imscc_path = imscc_path.resolve()
        if not imscc_path.exists():
            raise FileNotFoundError(str(imscc_path))

        work = WORK_DIR / "manifest_fix"
        work.mkdir(parents=True, exist_ok=True)

        extract_dir = work / f"extract_{imscc_path.stem}"
        if extract_dir.exists():
            shutil.rmtree(extract_dir, ignore_errors=True)
        extract_dir.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(str(imscc_path), "r") as zf:
            zf.extractall(str(extract_dir))

        manifest_path = extract_dir / "imsmanifest.xml"
        if not manifest_path.exists():
            raise FileNotFoundError(f"imsmanifest.xml not found in: {imscc_path}")

        raw = manifest_path.read_text(encoding="utf-8", errors="replace")
        tree = ET.ElementTree(ET.fromstring(raw))
        root = tree.getroot()

        def _ns_of(tag: str) -> str:
            if tag.startswith("{") and "}" in tag:
                return tag.split("}", 1)[0][1:]
            return ""

        ns_uri = _ns_of(root.tag)

        def _q(name: str) -> str:
            return f"{{{ns_uri}}}{name}" if ns_uri else name

        resources = root.find(".//" + _q("resources"))
        if resources is None:
            resources = ET.SubElement(root, _q("resources"))

        existing_hrefs: set[str] = set()
        for file_el in resources.findall(".//" + _q("file")):
            href = (file_el.get("href") or "").replace("\\", "/")
            if href:
                existing_hrefs.add(href)

        all_files: list[str] = []
        for p in extract_dir.rglob("*"):
            if p.is_dir():
                continue
            rel = p.relative_to(extract_dir).as_posix()
            if self._manifest_should_skip(rel):
                continue
            all_files.append(rel)

        missing = [rel for rel in all_files if rel not in existing_hrefs]

        extra_res_id = "PPC_EXTRA_FILES"
        extra_res = None
        for r in resources.findall(_q("resource")):
            if (r.get("identifier") or "").strip() == extra_res_id:
                extra_res = r
                break

        if extra_res is None:
            extra_res = ET.SubElement(resources, _q("resource"))
            extra_res.set("identifier", extra_res_id)
            extra_res.set("type", "webcontent")
            if all_files:
                extra_res.set("href", all_files[0])

        added = 0
        for rel in missing:
            fe = ET.SubElement(extra_res, _q("file"))
            fe.set("href", rel)
            added += 1

        tree.write(str(manifest_path), encoding="utf-8", xml_declaration=True)

        tmp_out = imscc_path.with_suffix(".imscc.tmp")
        if tmp_out.exists():
            tmp_out.unlink()

        with zipfile.ZipFile(str(tmp_out), "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in extract_dir.rglob("*"):
                if p.is_dir():
                    continue
                arcname = p.relative_to(extract_dir).as_posix()
                zf.write(str(p), arcname)

        tmp_out.replace(imscc_path)
        return (added, len(all_files))

    def fix_converted_manifest(self) -> None:
        target = self.out_path_last
        if target is None or not target.exists():
            QMessageBox.information(self, "No Converted loaded", "Run Conversion or Read Converted (.imscc) first.")
            return

        try:
            self._set_main_controls_enabled(False)
            self.log.appendPlainText("\n--- Fixing Converted imsmanifest.xml (include all files) ---\n")

            added, total = self._ensure_manifest_includes_all_files(target)
            self.log.appendPlainText(f"Manifest fix complete. Files seen: {total}. Added to manifest: {added}\n")

            try:
                model = read_cartridge(target, logger=lambda s: self.log.appendPlainText(s))
                self.on_done_model(model)
            except Exception:
                pass

            self.load_converted_cartridge(target, out_model=self.out_model)
            self.view_mode.setCurrentText("Unzipped (Converted raw)")
            self.render_current_view()

            QMessageBox.information(
                self,
                "Manifest updated",
                f"Updated imsmanifest.xml.\n\nAdded entries: {added}\nTotal files found: {total}\n\nFile:\n{target}",
            )
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR while fixing manifest:\n" + tb)
            QMessageBox.critical(self, "Manifest fix failed", "See log for details.")
        finally:
            self._set_main_controls_enabled(True)

    # ---------- conversion ----------
    def run_conversion(self):
        # Conversion is driven by the loaded LMS cartridge. The Populi export structure is internal.
        tpl = self._effective_template_path()
        if not self.lms_path:
            QMessageBox.warning(self, "Missing Files", "Load LMS Cartridge (.imscc) First.")
            return
        if not tpl:
            QMessageBox.warning(self, "Missing Export Structure", "Populi Export Structure Is Not Available.")
            return
    
        # ---- Export Options (location + format) ----
        class _ExportOptionsDialog(QDialog):
            def __init__(self, parent: QWidget, default_path: Path):
                super().__init__(parent)
                self.setWindowTitle(APP_NAME)
    
                self._out_path: Path | None = None
    
                root = QVBoxLayout(self)
    
                form = QFormLayout()
                root.addLayout(form)
    
                self.format_combo = QComboBox()
                self.format_combo.addItem("Populi")
                self.format_combo.addItem("Blackboard (Coming Soon)")
                self.format_combo.addItem("Placeholder (Coming Soon)")
    
                # Disable coming-soon items
                for i in (1, 2):
                    self.format_combo.setItemData(i, 0, Qt.UserRole - 1)
    
                form.addRow("Export Format", self.format_combo)
    
                path_row = QWidget()
                path_layout = QHBoxLayout(path_row)
                path_layout.setContentsMargins(0, 0, 0, 0)
                self.path_edit = QLineEdit(str(default_path))
                self.browse_btn = QPushButton("Browse")
                path_layout.addWidget(self.path_edit, 1)
                path_layout.addWidget(self.browse_btn, 0)
                form.addRow("Export File", path_row)
    
                self.button_box = QDialogButtonBox()
                self.continue_btn = self.button_box.addButton("Continue", QDialogButtonBox.AcceptRole)
                self.cancel_btn = self.button_box.addButton("Cancel", QDialogButtonBox.RejectRole)
                root.addWidget(self.button_box)
    
                self.browse_btn.clicked.connect(self._browse)
                self.button_box.accepted.connect(self._accept)
                self.button_box.rejected.connect(self.reject)
    
                self._sync_continue_enabled()
    
            def _sync_continue_enabled(self) -> None:
                p = (self.path_edit.text() or "").strip()
                self.continue_btn.setEnabled(bool(p))
    
            def _browse(self) -> None:
                current = (self.path_edit.text() or "").strip()
                start_path = Path(current) if current else EXPORTS_DIR
                p, _ = QFileDialog.getSaveFileName(
                    self,
                    "Select Export File",
                    str(start_path),
                    "Cartridge (*.imscc)",
                )
                if not p:
                    return
                out_path = Path(p)
                if out_path.suffix.lower() != ".imscc":
                    out_path = out_path.with_suffix(".imscc")
                self.path_edit.setText(str(out_path))
                self._sync_continue_enabled()
    
            def _accept(self) -> None:
                p = (self.path_edit.text() or "").strip()
                if not p:
                    return
                out_path = Path(p)
                if out_path.suffix.lower() != ".imscc":
                    out_path = out_path.with_suffix(".imscc")
                self._out_path = out_path
                self.accept()
    
            @property
            def out_path(self) -> Path | None:
                return self._out_path
    
            @property
            def export_format(self) -> str:
                return self.format_combo.currentText().strip()
    
        # Determine a reasonable default export path
        locked_dir = (self.prefs.locked_converted_dir or "").strip()
        start_dir = None
        if locked_dir:
            try:
                d = Path(locked_dir)
                if d.exists() and d.is_dir():
                    start_dir = d
            except Exception:
                start_dir = None
    
        if start_dir is None:
            start_dir = self.last_converted_dir if self.last_converted_dir.exists() else EXPORTS_DIR
    
        if self.prefs.auto_subfolder_per_conversion:
            try:
                start_dir = start_dir / f"{self.lms_path.stem} [converted]"
                start_dir.mkdir(parents=True, exist_ok=True)
            except Exception:
                start_dir = self.last_converted_dir if self.last_converted_dir.exists() else EXPORTS_DIR
    
        default_name = self._suggested_converted_name(self.lms_path)
        default_out = Path(start_dir) / default_name
    
        dlg = _ExportOptionsDialog(self, default_out)
        if dlg.exec() != QDialog.Accepted:
            return
    
        export_format = dlg.export_format
        out_path = dlg.out_path
        if out_path is None:
            return
    
        # ---- Expected Export Overview ----
        try:
            total_files = len(self.lms_raw_files or [])
        except Exception:
            total_files = 0
    
        overview_text = self._build_export_overview_text(export_format=export_format, out_path=out_path, total_input_files=total_files)
        confirm = QMessageBox(self)
        confirm.setIcon(QMessageBox.Question)
        confirm.setWindowTitle(APP_NAME)
        confirm.setText("Expected Export Overview")
        confirm.setInformativeText(overview_text)
    
        btn_confirm = confirm.addButton("Confirm Export", QMessageBox.AcceptRole)
        btn_back = confirm.addButton("Cancel And Return To Editing", QMessageBox.RejectRole)
        btn_new = confirm.addButton("Cancel And Start New Session", QMessageBox.DestructiveRole)
    
        confirm.exec()
    
        clicked = confirm.clickedButton()
        if clicked == btn_back or clicked is None:
            return
        if clicked == btn_new:
            try:
                self.reset_app()
            except Exception:
                pass
            return
        if clicked != btn_confirm:
            return
    
        try:
            self.last_converted_dir = out_path.resolve().parent
        except Exception:
            pass
    
        self._set_main_controls_enabled(False)
        self.log.appendPlainText("Starting conversion...\n")
    
        op = self.overrides_path()
    
        self.thread = QThread()
        self.worker = Worker(self.lms_path, tpl, out_path, op)
        self.worker.moveToThread(self.thread)
    
        self.thread.started.connect(self.worker.run)
        self.worker.log.connect(self.log.appendPlainText)
        self.worker.done_model.connect(self.on_done_model)
        self.worker.done.connect(self.on_done)
        self.worker.error.connect(self.on_error)
    
        self.worker.done.connect(self.thread.quit)
        self.worker.error.connect(self.thread.quit)
    
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.finished.connect(self._on_conversion_thread_finished)
    
        self.thread.start()
    
    def _on_conversion_thread_finished(self) -> None:
        try:
            if self.worker is not None:
                self.worker.deleteLater()
        except Exception:
            pass
        self.worker = None
        self.thread = None

    def on_done_model(self, model_obj: object) -> None:
        if isinstance(model_obj, CartridgeModel):
            self.out_model = model_obj
        else:
            self.out_model = None

    def on_done(self, out_path: str):
        p = Path(out_path).resolve()
        try:
            if self.lms_path is not None:
                self._add_recent_input(self.lms_path)
        except Exception:
            pass
        self.log.appendPlainText(f"\nDone.\nWrote: {p}")

        try:
            self.last_converted_dir = p.parent
        except Exception:
            self.last_converted_dir = EXPORTS_DIR

        try:
            self.log.appendPlainText("\nReading Converted cartridge (auto)...\n")
            self.load_converted_cartridge(p, out_model=self.out_model)
            self.log.appendPlainText(f"Converted read complete. Raw files: {len(self.out_raw_files)}\n")

            self.view_mode.setCurrentText("Unzipped (Converted raw)")
            self.render_current_view()
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR while reading Converted:\n" + tb)
        finally:
            # Signal to the engine that the UI is done with the conversion workspace.
            try:
                cleanup_fn = getattr(self.out_model, "cleanup_work_dir", None)
                if callable(cleanup_fn):
                    cleanup_fn()
            except Exception:
                pass

        self._set_main_controls_enabled(True)
        QMessageBox.information(self, "Conversion complete", f"Created:\n{p}")

    def on_error(self, tb: str):
        self.log.appendPlainText("\nERROR:\n" + tb)
        self._set_main_controls_enabled(True)
        QMessageBox.critical(self, "Conversion failed", "See log for details.")

    # ---------- find bars ----------
    def _build_find_bar(self, label: str, on_next, on_prev, on_close):
        bar = QWidget()
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)

        lab = QLabel(label)
        edit = QLineEdit()
        edit.setPlaceholderText("Type to search...")

        btn_prev = QPushButton("Prev")
        btn_next = QPushButton("Next")
        btn_close = QPushButton("X")

        btn_prev.clicked.connect(on_prev)
        btn_next.clicked.connect(on_next)
        btn_close.clicked.connect(on_close)

        # store the edit on the widget for easy access
        bar._find_edit = edit  # type: ignore[attr-defined]

        row.addWidget(lab)
        row.addWidget(edit, 1)
        row.addWidget(btn_prev)
        row.addWidget(btn_next)
        row.addWidget(btn_close)

        bar.setVisible(False)
        return bar

    def _on_ctrl_f(self) -> None:
        # If preview tab is active, search preview. Otherwise search raw list.
        if self.right_tabs.currentWidget() is self.preview_host:
            self.preview_find_bar.setVisible(True)
            edit = getattr(self.preview_find_bar, "_find_edit", None)
            if isinstance(edit, QLineEdit):
                edit.setFocus()
                edit.selectAll()
        else:
            self.left_find_bar.setVisible(True)
            edit = getattr(self.left_find_bar, "_find_edit", None)
            if isinstance(edit, QLineEdit):
                edit.setFocus()
                edit.selectAll()

    def _left_find_next(self) -> None:
        edit = getattr(self.left_find_bar, "_find_edit", None)
        if not isinstance(edit, QLineEdit):
            return
        term = edit.text().strip().lower()
        if not term:
            return
        if self.raw_list.isHidden():
            return

        start = self.raw_list.currentRow()
        n = self.raw_list.count()
        for i in range(1, n + 1):
            idx = (start + i) % n
            it = self.raw_list.item(idx)
            if it and term in it.text().lower():
                self.raw_list.setCurrentRow(idx)
                self.raw_list.scrollToItem(it)
                return

    def _left_find_prev(self) -> None:
        edit = getattr(self.left_find_bar, "_find_edit", None)
        if not isinstance(edit, QLineEdit):
            return
        term = edit.text().strip().lower()
        if not term:
            return
        if self.raw_list.isHidden():
            return

        start = self.raw_list.currentRow()
        n = self.raw_list.count()
        for i in range(1, n + 1):
            idx = (start - i) % n
            it = self.raw_list.item(idx)
            if it and term in it.text().lower():
                self.raw_list.setCurrentRow(idx)
                self.raw_list.scrollToItem(it)
                return

    # ---------- preview find ----------
    def _preview_can_find(self) -> bool:
        return self.text_view.isVisible() or self.html_view.isVisible()

    def _preview_find_next(self) -> None:
        edit = getattr(self.preview_find_bar, "_find_edit", None)
        if not isinstance(edit, QLineEdit):
            return
        term = edit.text().strip()
        if not term:
            return

        if self.text_view.isVisible():
            doc = self.text_view.document()
            cur = self.text_view.textCursor()
            found = doc.find(term, cur)
            if found.isNull():
                # wrap
                found = doc.find(term, QTextCursor(doc))
            if not found.isNull():
                self.text_view.setTextCursor(found)
        elif self.html_view.isVisible():
            # QTextBrowser has find() built in
            if not self.html_view.find(term):
                # wrap by resetting cursor and searching again
                c = self.html_view.textCursor()
                c.movePosition(QTextCursor.Start)
                self.html_view.setTextCursor(c)
                self.html_view.find(term)

    def _preview_find_prev(self) -> None:
        edit = getattr(self.preview_find_bar, "_find_edit", None)
        if not isinstance(edit, QLineEdit):
            return
        term = edit.text().strip()
        if not term:
            return

        if self.text_view.isVisible():
            doc = self.text_view.document()
            cur = self.text_view.textCursor()
            found = doc.find(term, cur, QTextDocument.FindBackward)
            if found.isNull():
                # wrap to end
                end_cur = QTextCursor(doc)
                end_cur.movePosition(QTextCursor.End)
                found = doc.find(term, end_cur, QTextDocument.FindBackward)
            if not found.isNull():
                self.text_view.setTextCursor(found)
        elif self.html_view.isVisible():
            if not self.html_view.find(term, QTextDocument.FindBackward):
                c = self.html_view.textCursor()
                c.movePosition(QTextCursor.End)
                self.html_view.setTextCursor(c)
                self.html_view.find(term, QTextDocument.FindBackward)

    # ---------- selection / preview plumbing ----------
    def _set_current_preview_path(self, p: Path | None) -> None:
        self._current_preview_path = p

    def clear_preview(self, message: str | None = None) -> None:
        """Clear the preview pane and forget the current preview target."""
        self._set_current_preview_path(None)

        # Reset widget content
        try:
            self.html_view.setHtml("")
        except Exception:
            pass
        try:
            self.text_view.setPlainText("")
        except Exception:
            pass
        try:
            self.img_label.clear()
        except Exception:
            pass

        # Hide all preview renderers
        try:
            self.html_view.hide()
        except Exception:
            pass
        if _HAS_QT_PDF and getattr(self, "pdf_view", None) is not None:
            try:
                self.pdf_view.hide()
            except Exception:
                pass
            try:
                if getattr(self, "pdf_doc", None) is not None:
                    self.pdf_doc.close()
            except Exception:
                pass
        try:
            self.img_scroll.hide()
        except Exception:
            pass

        # Show placeholder
        placeholder = message or "No file selected."
        try:
            self.text_view.setPlainText(placeholder)
            self.text_view.show()
        except Exception:
            pass

    def on_right_tab_changed(self, _idx: int) -> None:
        # If user switches to Preview, render current file if there is one.
        preview_host = getattr(self, "preview_host", None)
        if preview_host is not None and self.right_tabs.currentWidget() is preview_host and self._current_preview_path:
            self._preview_file(self._current_preview_path)

    def on_preview_mode_changed(self) -> None:
        # Re-render current file in chosen mode.
        if self._current_preview_path:
            self._preview_file(self._current_preview_path)

    def open_current_file_external(self) -> None:
        if not self._current_preview_path or not self._current_preview_path.exists():
            QMessageBox.information(self, "No file", "Select a file first.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._current_preview_path)))

    def _preview_file(self, p: Path) -> None:
        # Hide all first
        self.html_view.hide()
        if _HAS_QT_PDF and self.pdf_view is not None:
            self.pdf_view.hide()
        self.img_scroll.hide()
        self.text_view.hide()

        if not p.exists() or not p.is_file():
            self.text_view.show()
            self.text_view.setPlainText("File not found.")
            return

        suf = p.suffix.lower()
        mode = self.preview_mode.currentText().strip()

        # PDF
        if _HAS_QT_PDF and suf == ".pdf" and self.pdf_doc is not None and self.pdf_view is not None:
            self.pdf_doc.load(str(p))
            self.pdf_view.show()
            return

        # Images
        if suf in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}:
            pix = QPixmap(str(p))
            if pix.isNull():
                self.text_view.show()
                self.text_view.setPlainText("Could not load image.")
                return
            self.img_label.setPixmap(pix)
            self.img_scroll.show()
            return

        # Webpage view: show readable text (strip markup) for common markup-like files
        if mode == "Webpage view" and suf in {".html", ".htm", ".xhtml", ".xml", ".dat"}:
            try:
                raw = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                raw = ""
            readable = self._markup_to_readable_text(raw, suf)
            if not readable and (raw or "").strip():
                readable = (raw or "").strip()
            self.html_view.setHtml(self._readable_text_to_html(readable))
            self.html_view.show()
            return


        # Default: show as text
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            txt = ""
        if suf in {".xml", ".xhtml"} and txt.strip():
            txt = self._pretty_xml(txt)

        self.text_view.setPlainText(txt)
        self.text_view.show()

    # ---------- tree selection hook ----------
    def on_tree_selection_changed(self) -> None:
        # Always keep move controls in sync (they only enable in Expected Manifest).
        self._sync_move_controls()

        # Auto-clear preview when nothing is selected.
        try:
            if not self.tree.selectedItems():
                self.clear_preview("No file selected.")
                return
        except Exception:
            pass

        # Also allow tree selections to drive the Preview pane in normal views (LMS / Converted / Expected Manifest).
        mode = self.view_mode.currentText().strip()
        state = self._active_reader_state_for_mode(mode)
        if state is None:
            return

        rel = self._resolve_tree_selection_to_rel(mode)
        if not rel:
            return

        p = (state.lms_root / rel).resolve()
        self._set_current_preview_path(p)

        # If Preview tab is currently visible, render immediately.
        preview_host = getattr(self, "preview_host", None)
        if preview_host is not None and self.right_tabs.currentWidget() is preview_host:
            self._preview_file(p)

    # ---------- enable/disable logic ----------
    def _sync_move_controls(self) -> None:
        mode = self.view_mode.currentText().strip()
        target_ok = self.parse_move_target(self.move_combo.currentText()) is not None

        if mode == "Expected Manifest":
            any_selected = bool(self.selected_lms_ids())
            self.apply_move_btn.setEnabled(target_ok and any_selected)
            return

        if mode == "Converted":
            any_selected = bool(self.selected_converted_entries())
            self.apply_move_btn.setEnabled(target_ok and any_selected)
            return

        self.apply_move_btn.setEnabled(False)


    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Path bars should occupy exactly 48% of window width (52% reduction)
        try:
            w = int(self.width() * 0.35)
            self.lms_edit.setMaximumWidth(w)
            self.template_edit.setMaximumWidth(w)
        except Exception:
            pass


def main() -> None:
    app = QApplication(sys.argv)


    # App identity (helps Alt+Tab/taskbar label on Windows)
    app.setOrganizationName(APP_ORG)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    try:
        # Windows: improve taskbar grouping/labeling
        import ctypes  # type: ignore
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Krowsingre.PPCConverter")
    except Exception:
        pass
    # Apply saved theme early
    prefs = load_preferences()
    apply_theme(app, prefs.theme_mode)

    w = MainWindow()
    w.resize(1180, 760)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()