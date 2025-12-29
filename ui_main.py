# ui_main.py
from __future__ import annotations

import contextlib
import html as _html
import io
import json
import os
import runpy
import shutil
import sys
import traceback
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.dom import minidom
import xml.etree.ElementTree as ET

from PySide6.QtCore import QObject, QThread, Signal, Qt, QUrl
from PySide6.QtGui import (
    QDesktopServices,
    QImageReader,
    QKeySequence,
    QPixmap,
    QShortcut,
    QTextCursor,
    QTextDocument,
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
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QComboBox,
    QScrollArea,
    QSplitter,
    QTabWidget,
    QTextBrowser,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

# -----------------------------
# Portable sandbox paths (PPC)
# -----------------------------


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _app_base_dir() -> Path:
    # When bundled (PyInstaller), sys.executable points at the .exe
    if _is_frozen():
        return Path(sys.executable).resolve().parent
    # In dev, ui_main.py lives in the project root
    return Path(__file__).resolve().parent


APP_BASE = _app_base_dir()

# You bundle "app/" as data into APP_BASE/app
APP_DIR = APP_BASE / "app"

# You bundle "tools/" as data into APP_BASE/tools (not APP_BASE/app/tools)
TOOLS_DIR = APP_BASE / "tools"

DATA_DIR = APP_BASE / "data"
LOG_DIR = DATA_DIR / "logs"
WORK_DIR = DATA_DIR / "work"
EXPORTS_DIR = DATA_DIR / "exports"
OVERRIDES_DIR = DATA_DIR / "overrides"

# Optional future use (kept, but not required right now)
TEMPLATES_DIR = APP_DIR / "templates"


def _ensure_dirs() -> None:
    for d in (APP_DIR, TOOLS_DIR, DATA_DIR, LOG_DIR, WORK_DIR, EXPORTS_DIR, OVERRIDES_DIR, TEMPLATES_DIR):
        d.mkdir(parents=True, exist_ok=True)

    # Force temp usage into the sandbox
    os.environ["TEMP"] = str(WORK_DIR)
    os.environ["TMP"] = str(WORK_DIR)
    os.environ["TMPDIR"] = str(WORK_DIR)

    # Make relative paths behave consistently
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


from engine.pipeline import convert_bb_to_populi
from engine.preview import build_preview, PreviewItem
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
    bb_ids: list[str]
    before: dict[str, dict]
    after: dict[str, dict]


class Worker(QObject):
    log = Signal(str)
    done = Signal(str)
    done_model = Signal(object)  # CartridgeModel
    error = Signal(str)

    def __init__(
        self,
        bb_cartridge: Path,
        pop_template: Path,
        out_path: Path,
        overrides_path: Path | None,
    ):
        super().__init__()
        self.bb_cartridge = bb_cartridge
        self.pop_template = pop_template
        self.out_path = out_path
        self.overrides_path = overrides_path

    def run(self):
        try:

            def logger(msg: str):
                self.log.emit(msg)

            convert_bb_to_populi(
                bb_cartridge=self.bb_cartridge,
                pop_template=self.pop_template,
                out_imscc=self.out_path,
                overrides_path=self.overrides_path,
                logger=logger,
            )

            out_model = read_cartridge(self.out_path, logger=logger)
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

    def relocate_selected_output_file(self) -> None:
        """
        Move a selected file inside the *output* unzipped folder, update manifest hrefs,
        rewrite basic references in text-like files, then re-zip to the output .imscc.
        """
        mode = self.view_mode.currentText().strip()
        if mode != "Unzipped view (Output raw)":
            QMessageBox.information(self, "Not available", "Switch to 'Unzipped view (Output raw)' to relocate output files.")
            return

        if self.out_reader_state is None or self.out_path_last is None:
            QMessageBox.warning(self, "No output loaded", "Load an output cartridge first.")
            return

        items = self.raw_list.selectedItems()
        if not items:
            QMessageBox.information(self, "No selection", "Select a file in the Output raw list first.")
            return

        path_str = items[0].data(Qt.UserRole)
        if not isinstance(path_str, str):
            QMessageBox.warning(self, "Invalid selection", "Could not resolve the selected file path.")
            return

        src_abs = Path(path_str)
        if not src_abs.exists() or not src_abs.is_file():
            QMessageBox.warning(self, "Missing file", f"Selected file not found:\n{src_abs}")
            return

        out_root = self.out_reader_state.bb_root
        try:
            old_rel = src_abs.relative_to(out_root).as_posix()
        except Exception:
            QMessageBox.warning(self, "Invalid selection", "Selected file is not inside the unzipped output root.")
            return

        # Pick a destination folder inside the unzipped output root
        dest_dir = QFileDialog.getExistingDirectory(
            self,
            "Choose destination folder (inside output)",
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
                "Destination must be inside the unzipped output folder.\n\n"
                f"Output root:\n{out_root}\n\n"
                f"Chosen destination:\n{dest_dir_abs}"
            )
            return

        new_abs = dest_dir_abs / src_abs.name
        new_rel = (Path(dest_dir_rel) / src_abs.name).as_posix()

        if new_rel == old_rel:
            QMessageBox.information(self, "No change", "That file is already in the selected folder.")
            return

        # Perform move
        try:
            new_abs.parent.mkdir(parents=True, exist_ok=True)
            if new_abs.exists():
                resp = QMessageBox.question(
                    self,
                    "Overwrite?",
                    f"A file already exists at the destination:\n{new_abs}\n\nOverwrite it?"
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

        self.log.appendPlainText(f"\nRelocated output file:\n  from: {old_rel}\n  to:   {new_rel}\n")

        # Update manifest
        try:
            self._update_output_manifest_paths(out_root, old_rel, new_rel)
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR updating imsmanifest.xml:\n" + tb)

        # Rewrite references in text-like files (best effort)
        try:
            self._rewrite_output_references(out_root, old_rel, new_rel)
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR rewriting references:\n" + tb)

        # Re-zip the unzipped output folder back into the output .imscc
        try:
            self._rezip_folder_to_imscc(out_root, self.out_path_last)
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR rezipping output:\n" + tb)
            QMessageBox.critical(self, "Rezip failed", "The file move happened, but re-zip failed. See log for details.")
            return

        # Reload output so UI reflects the changes
        try:
            self.load_output_cartridge(self.out_path_last, out_model=self.out_model)
            self.view_mode.setCurrentText("Unzipped view (Output raw)")
            self.render_current_view()
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR reloading output:\n" + tb)

        QMessageBox.information(
            self,
            "Relocate complete",
            "Relocated file, updated manifest and references (best effort), and rewrote the .imscc.\n\n"
            f"Old path:\n{old_rel}\n\nNew path:\n{new_rel}"
        )

    def _update_output_manifest_paths(self, out_root: Path, old_rel: str, new_rel: str) -> None:
        """
        Update imsmanifest.xml by replacing any attribute value that exactly equals old_rel with new_rel.
        """
        manifest_path = out_root / "imsmanifest.xml"
        if not manifest_path.exists():
            self.log.appendPlainText("Warning: imsmanifest.xml not found in output root, cannot update manifest paths.")
            return

        raw = manifest_path.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ET.ElementTree(ET.fromstring(raw))
        except Exception:
            # fallback: naive replace
            if old_rel in raw:
                manifest_path.write_text(raw.replace(old_rel, new_rel), encoding="utf-8")
                self.log.appendPlainText("Updated imsmanifest.xml using fallback text replace.")
            else:
                self.log.appendPlainText("No matching paths found in imsmanifest.xml.")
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
            self.log.appendPlainText(f"Updated imsmanifest.xml: {changed} href reference(s) changed.")
        else:
            self.log.appendPlainText("imsmanifest.xml: no exact href matches found to update.")

    def _rewrite_output_references(self, out_root: Path, old_rel: str, new_rel: str) -> None:
        """
        Best-effort rewrite references in text-like files inside out_root.
        This is a simple string replace of old_rel with new_rel.
        """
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
            self.log.appendPlainText(f"Rewrote references in {changed_files} file(s), {changed_hits} replacement(s).")
        else:
            self.log.appendPlainText("No text references found to rewrite (best effort).")

    def _rezip_folder_to_imscc(self, folder_root: Path, out_imscc_path: Path) -> None:
        """
        Overwrite out_imscc_path with a zip of folder_root.
        """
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

        # atomic-ish swap
        if out_imscc_path.exists():
            try:
                out_imscc_path.unlink()
            except Exception:
                pass
        tmp_path.replace(out_imscc_path)

        self.log.appendPlainText(f"Repacked output cartridge:\n{out_imscc_path}")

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
        self.log.blockSignals(True)
        try:
            self.log.setPlainText((text.rstrip() + "\n") if text else "")
            cur = self.log.textCursor()
            cur.movePosition(QTextCursor.Start)
            self.log.setTextCursor(cur)
        finally:
            self.log.blockSignals(False)

    def _build_info_for_view(self, view_name: str) -> str:
        view_name = view_name.strip()

        if view_name == "Blackboard view":
            if not self.bb_reader_state:
                return (
                    "Blackboard view\n\n"
                    "Status: Not loaded\n"
                    "Action: Click 'Read Blackboard'\n"
                )
            manifest = (
                "present"
                if (self.bb_reader_state.manifest_path and self.bb_reader_state.manifest_path.exists())
                else "missing"
            )
            return (
                "Blackboard view\n\n"
                f"BB file: {self.bb_path}\n"
                f"Unzipped root: {self.bb_reader_state.bb_root}\n"
                f"Manifest: {manifest}\n"
                f"Manifest nodes: {len(self.bb_tree)}\n"
                f"Raw files: {len(self.bb_raw_files)}\n"
            )

        if view_name == "Populi view":
            if not self.bb_path or not self.template_path:
                return (
                    "Populi view\n\n"
                    "Status: Not ready\n"
                    "Needs: Blackboard export and Populi template selected\n"
                    "Action: Click 'Read Both (Build Populi View)'\n"
                )
            if not self.preview_items:
                return (
                    "Populi view\n\n"
                    "Status: Preview not built\n"
                    "Action: Click 'Read Both (Build Populi View)'\n"
                )
            return (
                "Populi view\n\n"
                f"BB file: {self.bb_path}\n"
                f"Template file: {self.template_path}\n"
                f"Weeks detected: {len(self.pop_week_numbers)}\n"
                f"Preview items: {len(self.preview_items)}\n"
                f"Overrides loaded: {len(self.overrides)}\n"
            )

        if view_name == "Output view":
            if not self.out_path_last:
                return (
                    "Output view\n\n"
                    "Status: Not available yet\n"
                    "Action: Run Conversion or Read Output (.imscc)\n"
                )

            if not self.out_reader_state:
                return (
                    "Output view\n\n"
                    f"Output file: {self.out_path_last}\n"
                    "Status: Output not loaded\n"
                    "Action: Read Output (.imscc)\n"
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
                "Output view\n\n"
                f"Output file: {self.out_path_last}\n"
                f"Unzipped root: {self.out_reader_state.bb_root}\n"
                f"Manifest: {manifest}\n"
                f"Manifest nodes: {len(self.out_tree)}\n"
                f"Raw files: {len(self.out_raw_files)}\n"
                f"Parsed resources: {res_count}\n"
            )

        if view_name == "Unzipped view (Blackboard raw)":
            if not self.bb_reader_state:
                return (
                    "Unzipped view (Blackboard raw)\n\n"
                    "Status: Not loaded\n"
                    "Action: Click 'Read Blackboard'\n"
                )
            return (
                "Unzipped view (Blackboard raw)\n\n"
                f"BB file: {self.bb_path}\n"
                f"Unzipped root: {self.bb_reader_state.bb_root}\n"
                f"Raw files: {len(self.bb_raw_files)}\n\n"
                "Tip: Select a file to preview it. Ctrl+F searches this list.\n"
            )

        if view_name == "Unzipped view (Template raw)":
            if not self.template_reader_state:
                return (
                    "Unzipped view (Template raw)\n\n"
                    "Status: Not loaded\n"
                    "Action: Click 'Read Populi Template'\n"
                )
            return (
                "Unzipped view (Template raw)\n\n"
                f"Template file: {self.template_path}\n"
                f"Unzipped root: {self.template_reader_state.bb_root}\n"
                f"Raw files: {len(self.template_raw_files)}\n\n"
                "Tip: Select a file to preview it. Ctrl+F searches this list.\n"
            )

        if view_name == "Unzipped view (Output raw)":
            if not self.out_reader_state:
                return (
                    "Unzipped view (Output raw)\n\n"
                    "Status: Not loaded\n"
                    "Action: Run Conversion or Read Output (.imscc)\n"
                )
            return (
                "Unzipped view (Output raw)\n\n"
                f"Output file: {self.out_path_last}\n"
                f"Unzipped root: {self.out_reader_state.bb_root}\n"
                f"Raw files: {len(self.out_raw_files)}\n\n"
                "Tip: Select a file to preview it. Ctrl+F searches this list.\n"
            )

        return f"{view_name}\n\nNo info builder for this view yet.\n"

    def _docx_to_html(self, p: Path) -> str:
        if not _HAS_DOCX or Document is None:
            raise RuntimeError("python-docx is not available.")

        doc = Document(str(p))
        parts: list[str] = []
        parts.append("<html><head><meta charset='utf-8'></head><body>")
        parts.append("<div style='font-family: Segoe UI, Arial, sans-serif; font-size: 12pt; line-height: 1.4;'>")

        for para in doc.paragraphs:
            if not para.runs:
                txt = _html.escape(para.text or "")
                parts.append(f"<p>{txt}</p>")
                continue

            run_html: list[str] = []
            for r in para.runs:
                t = _html.escape(r.text or "")
                if not t:
                    continue
                if r.bold:
                    t = f"<b>{t}</b>"
                if r.italic:
                    t = f"<i>{t}</i>"
                if r.underline:
                    t = f"<u>{t}</u>"
                run_html.append(t)

            combined = "".join(run_html)
            if not combined:
                combined = _html.escape(para.text or "")
            parts.append(f"<p>{combined}</p>")

        parts.append("</div></body></html>")
        return "\n".join(parts)

    def _xml_as_webpage_html(self, pretty_xml: str, title: str) -> str:
        escaped = _html.escape(pretty_xml)
        return (
            "<html><head><meta charset='utf-8'>"
            f"<title>{_html.escape(title)}</title>"
            "<style>"
            "body{font-family:Segoe UI,Arial,sans-serif;font-size:11pt;margin:12px;}"
            "pre{white-space:pre-wrap;word-break:break-word;"
            "font-family:Consolas,'Courier New',monospace;font-size:10.5pt;"
            "border:1px solid #ddd;border-radius:8px;padding:10px;}"
            "</style></head><body>"
            f"<h3 style='margin:0 0 10px 0'>{_html.escape(title)}</h3>"
            f"<pre>{escaped}</pre>"
            "</body></html>"
        )

    # ---------- preview mode helpers ----------
    def _is_code_mode(self) -> bool:
        return self.preview_mode.currentIndex() == 1

    # ---------- external open ----------
    def _set_current_preview_path(self, p: Path | None) -> None:
        self._current_preview_path = p
        self.open_external_btn.setEnabled(p is not None and p.exists() and p.is_file())
        if p is None:
            self.open_external_btn.setToolTip("Select a file to enable this.")
        else:
            self.open_external_btn.setToolTip(f"Open externally: {p.name}")

    def open_current_file_external(self) -> None:
        p = getattr(self, "_current_preview_path", None)
        if not isinstance(p, Path) or not p.exists():
            QMessageBox.information(self, "Nothing to open", "No file is selected for preview.")
            return
        ok = QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))
        if not ok:
            QMessageBox.warning(self, "Open failed", f"Could not open:\n{p}")

    # ---------- preview render helpers ----------
    def _show_preview_widget(self, which: str) -> None:
        self.html_view.hide()
        if _HAS_QT_PDF and self.pdf_view is not None:
            self.pdf_view.hide()
        self.img_scroll.hide()
        self.text_view.hide()

        if which == "html":
            self.html_view.show()
        elif which == "pdf" and _HAS_QT_PDF and self.pdf_view is not None:
            self.pdf_view.show()
        elif which == "img":
            self.img_scroll.show()
        else:
            self.text_view.show()

    def _render_html_in_code_mode(self, p: Path) -> None:
        try:
            src = p.read_text(encoding="utf-8", errors="replace")
            self._show_preview_widget("text")
            self.text_view.setPlainText(src)
        except Exception as e:
            self._show_preview_widget("text")
            self.text_view.setPlainText(f"Could not read HTML.\n\n{p}\n\n{e}")

    def _render_xml(self, p: Path) -> None:
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
            pretty = self._pretty_xml(raw)

            if self._is_code_mode():
                self._show_preview_widget("text")
                self.text_view.setPlainText(pretty)
            else:
                self._show_preview_widget("html")
                self.html_view.setHtml(self._xml_as_webpage_html(pretty, title=p.name))
        except Exception as e:
            self._show_preview_widget("text")
            self.text_view.setPlainText(f"Could not read XML.\n\n{p}\n\n{e}")

    def _preview_file(self, p: Path) -> None:
        self._set_current_preview_path(p)
        ext = p.suffix.lower().lstrip(".")

        if ext == "doc":
            self._show_preview_widget("text")
            self.text_view.setPlainText(
                "DOC preview is not supported.\n\n"
                "Use the button above to open this file externally.\n\n"
                f"File: {p}"
            )
            return

        if ext == "docx":
            if not _HAS_DOCX or Document is None:
                self._show_preview_widget("text")
                self.text_view.setPlainText(
                    "DOCX preview is unavailable because python-docx is not installed.\n\n"
                    "Install it in your venv:\n"
                    "  pip install python-docx\n\n"
                    f"File: {p}"
                )
                return
            try:
                html_doc = self._docx_to_html(p)
                self._show_preview_widget("html")
                self.html_view.setHtml(html_doc)
                return
            except Exception as e:
                self._show_preview_widget("text")
                self.text_view.setPlainText(f"Could not render DOCX.\n\n{p}\n\n{e}")
                return

        if ext in {"html", "htm", "xhtml"}:
            if self._is_code_mode():
                self._render_html_in_code_mode(p)
                return
            try:
                self._show_preview_widget("html")
                self.html_view.setSource(QUrl.fromLocalFile(str(p)))
                return
            except Exception as e:
                self._show_preview_widget("text")
                self.text_view.setPlainText(f"Could not render HTML.\n\n{p}\n\n{e}")
                return

        if ext == "xml":
            self._render_xml(p)
            return

        if ext == "pdf":
            if not _HAS_QT_PDF or self.pdf_doc is None or self.pdf_view is None:
                self._show_preview_widget("text")
                self.text_view.setPlainText(
                    "PDF preview is unavailable because QtPdf is not installed/enabled in this PySide6 build.\n"
                    f"File: {p}"
                )
                return

            self.pdf_doc.load(str(p))
            err = self.pdf_doc.error()
            st = self.pdf_doc.status()
            if err != QPdfDocument.Error.None_ or st != QPdfDocument.Status.Ready:
                self._show_preview_widget("text")
                self.text_view.setPlainText(
                    "Could not load PDF.\n\n"
                    f"{p}\n\n"
                    f"Error: {err}\n"
                    f"Status: {st}"
                )
                return

            self._show_preview_widget("pdf")
            return

        if ext in {"png", "jpg", "jpeg", "bmp", "gif", "webp", "tif", "tiff"}:
            reader = QImageReader(str(p))
            img = reader.read()
            if img.isNull():
                supported = [bytes(x).decode("ascii", errors="replace") for x in QImageReader.supportedImageFormats()]
                self._show_preview_widget("text")
                self.text_view.setPlainText(
                    "Could not load image.\n\n"
                    f"File: {p}\n"
                    f"Reader error: {reader.errorString()}\n\n"
                    "Qt reports these supported formats: "
                    + ", ".join(sorted(set(supported)))
                )
                return
            pix = QPixmap.fromImage(img)
            self._show_preview_widget("img")
            self.img_label.setPixmap(pix)
            self.img_label.adjustSize()
            return

        if ext in {"txt", "json", "csv", "log"}:
            try:
                txt = p.read_text(encoding="utf-8", errors="replace")
                self._show_preview_widget("text")
                self.text_view.setPlainText(txt)
                return
            except Exception as e:
                self._show_preview_widget("text")
                self.text_view.setPlainText(f"Could not read file.\n\n{p}\n\n{e}")
                return

        self._show_preview_widget("text")
        self.text_view.setPlainText(f"No preview renderer for: .{ext}\n\n{p}")

    # ---------- tab behavior ----------
    def on_right_tab_changed(self, idx: int) -> None:
        if self.right_tabs.tabText(idx) != "Preview":
            return
        p = getattr(self, "_current_preview_path", None)
        if isinstance(p, Path) and p.exists() and p.is_file():
            self._preview_file(p)

    def on_preview_mode_changed(self) -> None:
        p = getattr(self, "_current_preview_path", None)
        if isinstance(p, Path) and p.exists() and p.is_file():
            if self.right_tabs.currentWidget() is self.preview_host:
                self._preview_file(p)

    # ---------- move button enable rules ----------
    def _can_apply_move_now(self) -> bool:
        if self.view_mode.currentText().strip() != "Populi view":
            return False
        target_text = self.move_combo.currentText().strip()
        if not target_text or target_text == "Move to...":
            return False
        return bool(self.selected_bb_ids())

    def _sync_move_controls(self) -> None:
        self.apply_move_btn.setEnabled(self._can_apply_move_now())

    def on_tree_selection_changed(self) -> None:
        self._sync_move_controls()
        for it in self.tree.selectedItems():
            bbid = it.data(0, Qt.UserRole)
            if isinstance(bbid, str) and bbid.strip():
                self.log.clear()
                return

    # ---------- FIND (Ctrl+F) ----------
    def _build_find_bar(self, label_text: str, on_next, on_prev, on_close) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(6, 4, 6, 4)

        lab = QLabel(label_text)
        edit = QLineEdit()
        btn_prev = QPushButton("Prev")
        btn_next = QPushButton("Next")
        btn_close = QPushButton("Close")

        lay.addWidget(lab)
        lay.addWidget(edit, 1)
        lay.addWidget(btn_prev)
        lay.addWidget(btn_next)
        lay.addWidget(btn_close)

        btn_next.clicked.connect(on_next)
        btn_prev.clicked.connect(on_prev)
        btn_close.clicked.connect(on_close)
        edit.returnPressed.connect(on_next)

        w.setVisible(False)
        w._find_edit = edit  # type: ignore[attr-defined]
        return w

    def _open_left_find(self) -> None:
        self.left_find_bar.setVisible(True)
        ed = self.left_find_bar._find_edit  # type: ignore[attr-defined]
        ed.setFocus()
        ed.selectAll()
        self._left_find_cache = []
        self._left_find_index = -1
        self._left_find_query = ""
        self._left_find_source = ""

    def _open_preview_find(self) -> None:
        self.preview_find_bar.setVisible(True)
        ed = self.preview_find_bar._find_edit  # type: ignore[attr-defined]
        ed.setFocus()
        ed.selectAll()
        self._pdf_find_index = -1
        self._pdf_find_query = ""

    def _active_left_source(self) -> str:
        fw = self.focusWidget()
        if fw is self.tree or self.tree.isAncestorOf(fw):
            return "tree"
        if fw is self.raw_list or self.raw_list.isAncestorOf(fw):
            return "raw"
        return "tree" if self.tree.isVisible() else "raw"

    def _left_collect_matches_tree(self, query: str) -> list[QTreeWidgetItem]:
        q = query.lower()
        matches: list[QTreeWidgetItem] = []

        def walk(item: QTreeWidgetItem) -> None:
            if (
                q in (item.text(0) or "").lower()
                or q in (item.text(1) or "").lower()
                or q in (item.text(2) or "").lower()
            ):
                matches.append(item)
            for i in range(item.childCount()):
                walk(item.child(i))

        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))
        return matches

    def _left_collect_matches_raw(self, query: str) -> list[int]:
        q = query.lower()
        out: list[int] = []
        for i in range(self.raw_list.count()):
            it = self.raw_list.item(i)
            if it and q in (it.text() or "").lower():
                out.append(i)
        return out

    def _left_find_next(self) -> None:
        ed = self.left_find_bar._find_edit  # type: ignore[attr-defined]
        query = ed.text().strip()
        if not query:
            return

        source = self._active_left_source()

        if getattr(self, "_left_find_query", "") != query or getattr(self, "_left_find_source", "") != source:
            self._left_find_query = query
            self._left_find_source = source
            self._left_find_index = -1
            self._left_find_cache = (
                self._left_collect_matches_raw(query)
                if source == "raw"
                else self._left_collect_matches_tree(query)
            )

        cache = getattr(self, "_left_find_cache", [])
        if not cache:
            return

        self._left_find_index = (self._left_find_index + 1) % len(cache)

        if source == "raw":
            row = cache[self._left_find_index]
            self.raw_list.setCurrentRow(row)
            self.raw_list.scrollToItem(self.raw_list.item(row))
        else:
            it = cache[self._left_find_index]
            self.tree.setCurrentItem(it)
            self.tree.scrollToItem(it)

    def _left_find_prev(self) -> None:
        ed = self.left_find_bar._find_edit  # type: ignore[attr-defined]
        query = ed.text().strip()
        if not query:
            return

        source = self._active_left_source()

        if getattr(self, "_left_find_query", "") != query or getattr(self, "_left_find_source", "") != source:
            self._left_find_query = query
            self._left_find_source = source
            self._left_find_index = 0
            self._left_find_cache = (
                self._left_collect_matches_raw(query)
                if source == "raw"
                else self._left_collect_matches_tree(query)
            )

        cache = getattr(self, "_left_find_cache", [])
        if not cache:
            return

        self._left_find_index = (self._left_find_index - 1) % len(cache)

        if source == "raw":
            row = cache[self._left_find_index]
            self.raw_list.setCurrentRow(row)
            self.raw_list.scrollToItem(self.raw_list.item(row))
        else:
            it = cache[self._left_find_index]
            self.tree.setCurrentItem(it)
            self.tree.scrollToItem(it)

    def _preview_can_find(self) -> bool:
        fw = self.focusWidget()
        if fw is None:
            return False
        if fw is self.text_view or self.text_view.isAncestorOf(fw):
            return True
        if fw is self.html_view or self.html_view.isAncestorOf(fw):
            return True
        if _HAS_QT_PDF and self.pdf_view is not None and (fw is self.pdf_view or self.pdf_view.isAncestorOf(fw)):
            return True
        return False

    def _preview_find_next(self) -> None:
        self._preview_find(direction="next")

    def _preview_find_prev(self) -> None:
        self._preview_find(direction="prev")

    def _preview_find(self, direction: str) -> None:
        ed = self.preview_find_bar._find_edit  # type: ignore[attr-defined]
        query = ed.text().strip()
        if not query:
            return

        if self.text_view.isVisible():
            flags = QTextDocument.FindFlag(0)
            if direction == "prev":
                flags |= QTextDocument.FindBackward
            self.text_view.find(query, flags)
            return

        if self.html_view.isVisible():
            flags = QTextDocument.FindFlag(0)
            if direction == "prev":
                flags |= QTextDocument.FindBackward
            self.html_view.find(query, flags)
            return

        if _HAS_QT_PDF and self.pdf_view is not None and self.pdf_doc is not None and QPdfSearchModel is not None:
            self._pdf_find(query, direction)

    def _ensure_pdf_search_model(self) -> None:
        if not hasattr(self, "_pdf_search_model"):
            if QPdfSearchModel is None:
                self._pdf_search_model = None
                return
            self._pdf_search_model = QPdfSearchModel(self)
            self._pdf_find_index = -1
            self._pdf_find_query = ""

    def _pdf_find(self, query: str, direction: str) -> None:
        self._ensure_pdf_search_model()
        model = getattr(self, "_pdf_search_model", None)
        if model is None:
            return

        if model.document() is not self.pdf_doc:
            model.setDocument(self.pdf_doc)
            self._pdf_find_index = -1
            self._pdf_find_query = ""

        if getattr(self, "_pdf_find_query", "") != query:
            self._pdf_find_query = query
            self._pdf_find_index = -1
            model.setSearchString(query)

        rows = model.rowCount()
        if rows <= 0:
            return

        self._pdf_find_index = (
            (self._pdf_find_index + 1) % rows
            if direction == "next"
            else (self._pdf_find_index - 1) % rows
        )

        idx = model.index(self._pdf_find_index, 0)
        res = model.data(idx, QPdfSearchModel.Role.Result)
        if res is None:
            return

        try:
            page = res.page()
            self.pdf_view.setCurrentPage(page)
        except Exception:
            pass

    def _on_ctrl_f(self) -> None:
        if self.right_tabs.currentWidget() is self.preview_host and self._preview_can_find():
            self._open_preview_find()
            return
        self._open_left_find()

    def __init__(self):
        super().__init__()

        _ensure_dirs()

        self.setWindowTitle("PPC (Portable Populi Converter)")

        self._current_preview_path: Path | None = None

        self.bb_path: Path | None = None
        self.template_path: Path | None = None

        self.pop_week_numbers: list[int] = []
        self.preview_items: list[PreviewItem] = []

        self.overrides: dict[str, dict] = {}
        self.undo_stack: list[MoveAction] = []
        self.redo_stack: list[MoveAction] = []

        self.bb_reader_state: ReaderState | None = None
        self.template_reader_state: ReaderState | None = None

        self.out_reader_state: ReaderState | None = None
        self.out_raw_files: list[Path] = []
        self.out_tree: list[ManifestNode] = []
        self.out_model: CartridgeModel | None = None
        self.out_path_last: Path | None = None

        self.bb_raw_files: list[Path] = []
        self.template_raw_files: list[Path] = []
        self.bb_tree: list[ManifestNode] = []

        self.thread: QThread | None = None
        self.worker: Worker | None = None

        self.scan_thread: QThread | None = None
        self.scan_worker: ScanWorker | None = None

        # Used to open the output picker in the last output directory
        self.last_output_dir: Path = EXPORTS_DIR

        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)

        top = QHBoxLayout()
        layout.addLayout(top)

        self.bb_edit = QLineEdit()
        self.bb_edit.setPlaceholderText("Blackboard cartridge (.imscc)")
        self.bb_edit.setReadOnly(True)

        self.template_edit = QLineEdit()
        self.template_edit.setPlaceholderText("Populi template cartridge (.imscc)")
        self.template_edit.setReadOnly(True)

        btn_bb = QPushButton("Choose Blackboard Export (.imscc)")
        btn_bb.clicked.connect(self.choose_bb)

        btn_template = QPushButton("Choose Populi Template (.imscc)")
        btn_template.clicked.connect(self.choose_template)

        top.addWidget(btn_bb)
        top.addWidget(self.bb_edit, 1)
        top.addWidget(btn_template)
        top.addWidget(self.template_edit, 1)

        out_row = QHBoxLayout()
        layout.addLayout(out_row)

        self.out_edit = QLineEdit()
        self.out_edit.setPlaceholderText("Output .imscc path (optional)")
        btn_out = QPushButton("Choose Output")
        btn_out.clicked.connect(self.choose_out)

        out_row.addWidget(QLabel("Output:"))
        out_row.addWidget(self.out_edit, 1)
        out_row.addWidget(btn_out)

        read_row = QHBoxLayout()
        layout.addLayout(read_row)

        self.read_bb_btn = QPushButton("Read Blackboard")
        self.read_bb_btn.clicked.connect(self.read_blackboard_only)

        self.read_template_btn = QPushButton("Read Populi Template")
        self.read_template_btn.clicked.connect(self.read_template_only)

        self.read_btn = QPushButton("Read Both (Build Populi View)")
        self.read_btn.clicked.connect(self.read_both_build_populi)

        self.undo_btn = QPushButton("Undo")
        self.undo_btn.clicked.connect(self.undo_move)
        self.undo_btn.setEnabled(False)

        self.redo_btn = QPushButton("Redo")
        self.redo_btn.clicked.connect(self.redo_move)
        self.redo_btn.setEnabled(False)

        read_row.addWidget(self.read_bb_btn)
        read_row.addWidget(self.read_template_btn)
        read_row.addWidget(self.read_btn)

        self.read_out_btn = QPushButton("Read Output (.imscc)")
        self.read_out_btn.clicked.connect(self.choose_and_read_output)
        self.read_out_btn.setEnabled(True)

        read_row.addWidget(self.read_out_btn)

        read_row.addWidget(self.undo_btn)
        read_row.addWidget(self.redo_btn)
        read_row.addStretch(1)

        # Video scan row is placed below read_row
        scan_row = QHBoxLayout()
        layout.addLayout(scan_row)

        self.scan_source = QComboBox()
        self.scan_source.addItems(["Scan: Blackboard", "Scan: Populi Template"])

        self.scan_links_btn = QPushButton("Scan Video Links")
        self.scan_links_btn.clicked.connect(self.scan_video_links)

        scan_row.addWidget(self.scan_source)
        scan_row.addWidget(self.scan_links_btn)
        scan_row.addStretch(1)

        action_row = QHBoxLayout()
        layout.addLayout(action_row)

        self.clear_log_btn = QPushButton("Clear Log")
        self.clear_log_btn.clicked.connect(self.clear_log)

        self.reset_btn = QPushButton("Reset App")
        self.reset_btn.clicked.connect(self.reset_app)

        self.fix_manifest_btn = QPushButton("Fix Output Manifest (Include All Files)")
        self.fix_manifest_btn.clicked.connect(self.fix_output_manifest)
        self.fix_manifest_btn.setEnabled(False)

        self.relocate_out_btn = QPushButton("Output: Relocate Selected File...")
        self.relocate_out_btn.clicked.connect(self.relocate_selected_output_file)
        self.relocate_out_btn.setEnabled(False)

        self.run_btn = QPushButton("Run Conversion")
        self.run_btn.clicked.connect(self.run_conversion)

        # Clean, single layout (no duplicates)
        action_row.addWidget(self.clear_log_btn)
        action_row.addWidget(self.reset_btn)
        action_row.addWidget(self.relocate_out_btn)
        action_row.addWidget(self.fix_manifest_btn)
        action_row.addStretch(1)
        action_row.addWidget(self.run_btn)

        splitter = QSplitter()
        splitter.setOrientation(Qt.Horizontal)
        layout.addWidget(splitter, 1)

        left = QWidget()
        left_layout = QVBoxLayout(left)

        self.left_find_bar = self._build_find_bar(
            "Find:",
            on_next=self._left_find_next,
            on_prev=self._left_find_prev,
            on_close=lambda: self.left_find_bar.setVisible(False),
        )
        left_layout.addWidget(self.left_find_bar)

        view_row = QHBoxLayout()
        left_layout.addLayout(view_row)

        self.view_mode = QComboBox()
        self.view_mode.addItems(
            [
                "Populi view",
                "Blackboard view",
                "Output view",
                "Unzipped view (Blackboard raw)",
                "Unzipped view (Template raw)",
                "Unzipped view (Output raw)",
            ]
        )
        self.view_mode.currentIndexChanged.connect(self.on_view_mode_changed)

        view_row.addWidget(QLabel("View:"))
        view_row.addWidget(self.view_mode, 1)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Title", "id/ref", "kind"])
        self.tree.setSelectionMode(QTreeWidget.ExtendedSelection)
        self.tree.itemSelectionChanged.connect(self.on_tree_selection_changed)

        self.raw_list = QListWidget()
        self.raw_list.itemSelectionChanged.connect(self.on_raw_selected)

        left_layout.addWidget(self.tree, 1)
        left_layout.addWidget(self.raw_list, 1)
        self.raw_list.hide()

        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)

        move_row = QHBoxLayout()
        right_layout.addLayout(move_row)

        self.move_combo = QComboBox()
        self.move_combo.addItem("Move to...")
        self.move_combo.currentIndexChanged.connect(self._sync_move_controls)

        self.apply_move_btn = QPushButton("Apply Move")
        self.apply_move_btn.clicked.connect(self.apply_move)
        self.apply_move_btn.setEnabled(False)

        move_row.addWidget(QLabel("Move to:"))
        move_row.addWidget(self.move_combo, 1)
        move_row.addWidget(self.apply_move_btn)

        self.right_tabs = QTabWidget()
        self.right_tabs.currentChanged.connect(self.on_right_tab_changed)
        right_layout.addWidget(self.right_tabs, 1)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.right_tabs.addTab(self.log, "Log")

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
        self.text_view.setPlainText("Select a file in an Unzipped view to preview it.\n")

        self.right_tabs.addTab(self.preview_host, "Preview")

        splitter.addWidget(right)
        splitter.setSizes([560, 440])

        self.shortcut_find = QShortcut(QKeySequence.Find, self)
        self.shortcut_find.activated.connect(self._on_ctrl_f)

        self.shortcut_find_next = QShortcut(QKeySequence.FindNext, self)
        self.shortcut_find_next.activated.connect(self._on_find_next)

        self.shortcut_find_prev = QShortcut(QKeySequence("Shift+F3"), self)
        self.shortcut_find_prev.activated.connect(self._on_find_prev)

        self._set_current_preview_path(None)
        self._sync_move_controls()

        self._set_log_view_info(self._build_info_for_view(self.view_mode.currentText().strip()))

    # ---------- Scan: Video links ----------
    def _scanner_script_path(self) -> Path:
        return TOOLS_DIR / "scan_video_links.py"

    def _set_main_controls_enabled(self, enabled: bool) -> None:
        self.run_btn.setEnabled(enabled)
        self.read_btn.setEnabled(enabled)
        self.read_bb_btn.setEnabled(enabled)
        self.read_template_btn.setEnabled(enabled)
        self.read_out_btn.setEnabled(enabled)
        self.scan_links_btn.setEnabled(enabled)
        self.scan_source.setEnabled(enabled)
        self.fix_manifest_btn.setEnabled(enabled and self.out_path_last is not None and self.out_path_last.exists())

        self._sync_move_controls()
        self.undo_btn.setEnabled(enabled and bool(self.undo_stack))
        self.redo_btn.setEnabled(enabled and bool(self.redo_stack))

    def scan_video_links(self) -> None:
        choice = self.scan_source.currentText().strip()
        if "Blackboard" in choice:
            target = self.bb_path
            label = "Blackboard"
        else:
            target = self.template_path
            label = "Populi Template"

        if not target:
            QMessageBox.warning(self, "Missing file", f"Select the {label} (.imscc) first.")
            return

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

    # ---------- Qt close cleanup ----------
    def closeEvent(self, event) -> None:  # type: ignore[override]
        try:
            if self.bb_reader_state is not None:
                cleanup_reader_state(self.bb_reader_state)
        except Exception:
            pass

        try:
            if self.template_reader_state is not None:
                cleanup_reader_state(self.template_reader_state)
        except Exception:
            pass

        try:
            if self.out_reader_state is not None:
                cleanup_reader_state(self.out_reader_state)
        except Exception:
            pass

        try:
            if self.thread is not None and self.thread.isRunning():
                self.thread.quit()
                self.thread.wait(1500)
        except Exception:
            pass

        try:
            if self.scan_thread is not None and self.scan_thread.isRunning():
                self.scan_thread.quit()
                self.scan_thread.wait(1500)
        except Exception:
            pass

        event.accept()

    # ---------- file picking ----------
    def choose_bb(self):
        p, _ = QFileDialog.getOpenFileName(self, "Select Blackboard cartridge", "", "Cartridge (*.imscc)")
        if p:
            self.bb_path = Path(p)
            self.bb_edit.setText(p)

    def choose_template(self):
        p, _ = QFileDialog.getOpenFileName(self, "Select Populi template cartridge", "", "Cartridge (*.imscc)")
        if p:
            self.template_path = Path(p)
            self.template_edit.setText(p)

    def choose_out(self):
        default_name = "converted.imscc"
        start_dir = str(self.last_output_dir if self.last_output_dir.exists() else EXPORTS_DIR)
        p, _ = QFileDialog.getSaveFileName(
            self,
            "Save output cartridge",
            str(Path(start_dir) / default_name),
            "Cartridge (*.imscc)",
        )
        if p:
            self.out_edit.setText(p)
            # Optional improvement: remember where the user chose to save
            try:
                self.last_output_dir = Path(p).resolve().parent
            except Exception:
                pass

    def _output_picker_start_dir(self) -> Path:
        if self.out_path_last and self.out_path_last.exists():
            return self.out_path_last.parent
        if self.last_output_dir and self.last_output_dir.exists():
            return self.last_output_dir
        if EXPORTS_DIR.exists():
            return EXPORTS_DIR
        return APP_BASE

    def choose_and_read_output(self) -> None:
        start_dir = str(self._output_picker_start_dir())
        p, _ = QFileDialog.getOpenFileName(
            self,
            "Select output cartridge to read",
            start_dir,
            "Cartridge (*.imscc)",
        )
        if not p:
            return

        imscc = Path(p).resolve()
        if not imscc.exists():
            QMessageBox.warning(self, "Not found", f"File not found:\n{imscc}")
            return

        self.last_output_dir = imscc.parent
        self.out_path_last = imscc

        try:
            self.log.appendPlainText("\nReading output cartridge...\n")
            model = read_cartridge(imscc, logger=lambda s: self.log.appendPlainText(s))
            self.on_done_model(model)
            self.load_output_cartridge(imscc, out_model=self.out_model)
            self.log.appendPlainText(f"Output read complete. Raw files: {len(self.out_raw_files)}\n")

            self.view_mode.setCurrentText("Unzipped view (Output raw)")
            self.render_current_view()

            self.fix_manifest_btn.setEnabled(True)
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR while reading output:\n" + tb)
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

        if self.bb_reader_state is not None:
            try:
                cleanup_reader_state(self.bb_reader_state)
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

        self.bb_path = None
        self.template_path = None

        self.bb_edit.clear()
        self.template_edit.clear()
        self.out_edit.clear()

        self.pop_week_numbers = []
        self.preview_items = []

        self.overrides = {}
        self.undo_stack.clear()
        self.redo_stack.clear()

        self.bb_reader_state = None
        self.template_reader_state = None
        self.bb_raw_files = []
        self.template_raw_files = []
        self.bb_tree = []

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

        self.raw_list.hide()
        self.tree.show()

        self.move_combo.clear()
        self.move_combo.addItem("Move to...")
        self.apply_move_btn.setEnabled(False)

        self.undo_btn.setEnabled(False)
        self.redo_btn.setEnabled(False)

        self._set_main_controls_enabled(True)

        self.log.appendPlainText("Reset complete. Ready for a fresh start.\n")

        self._set_current_preview_path(None)
        self.html_view.hide()
        if _HAS_QT_PDF and self.pdf_view is not None:
            self.pdf_view.hide()
        self.img_scroll.hide()
        self.text_view.show()
        self.text_view.setPlainText("Select a file in an Unzipped view to preview it.\n")

        self.left_find_bar.setVisible(False)
        self.preview_find_bar.setVisible(False)

        self.render_current_view()

    # ---------- overrides ----------
    def overrides_path(self) -> Path | None:
        if not self.bb_path:
            return None
        name = _safe_filename(self.bb_path.stem)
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

    # ---------- view switching ----------
    def on_view_mode_changed(self):
        self.render_current_view()
        self._sync_move_controls()

    def render_current_view(self):
        mode = self.view_mode.currentText().strip()

        if mode in {
            "Unzipped view (Blackboard raw)",
            "Unzipped view (Template raw)",
            "Unzipped view (Output raw)",
        }:
            self.tree.hide()
            self.raw_list.show()
            self.apply_move_btn.setEnabled(False)
            self.render_raw_view()
            self._set_log_view_info(self._build_info_for_view(mode))

            # enable relocate only when viewing output raw
            self.relocate_out_btn.setEnabled(mode == "Unzipped view (Output raw)" and self.out_reader_state is not None)
            return

        self.raw_list.hide()
        self.tree.show()

        # ensure relocate is off in non-raw views
        self.relocate_out_btn.setEnabled(False)

        if mode == "Blackboard view":
            self.apply_move_btn.setEnabled(False)
            self.render_blackboard_view()
            self._set_log_view_info(self._build_info_for_view(mode))
            return

        if mode == "Output view":
            self.apply_move_btn.setEnabled(False)
            self.render_output_view()
            self._set_log_view_info(self._build_info_for_view(mode))
            return

        self.render_populi_view()
        self._sync_move_controls()
        self._set_log_view_info(self._build_info_for_view(mode))

    def render_raw_view(self):
        self.raw_list.clear()
        mode = self.view_mode.currentText().strip()

        if mode == "Unzipped view (Template raw)":
            if not self.template_reader_state:
                self.raw_list.addItem("No template loaded. Click Read Populi Template first.")
                return
            base = self.template_reader_state.bb_root
            for p in self.template_raw_files:
                rel = p.relative_to(base).as_posix()
                it = QListWidgetItem(rel)
                it.setData(Qt.UserRole, str(p))
                self.raw_list.addItem(it)
            return

        if mode == "Unzipped view (Output raw)":
            if not self.out_reader_state:
                self.raw_list.addItem("No output loaded. Run Conversion or Read Output (.imscc).")
                return
            base = self.out_reader_state.bb_root
            for p in self.out_raw_files:
                rel = p.relative_to(base).as_posix()
                it = QListWidgetItem(rel)
                it.setData(Qt.UserRole, str(p))
                self.raw_list.addItem(it)
            return

        if not self.bb_reader_state:
            self.raw_list.addItem("No blackboard export loaded. Click Read Blackboard first.")
            return
        base = self.bb_reader_state.bb_root
        for p in self.bb_raw_files:
            rel = p.relative_to(base).as_posix()
            it = QListWidgetItem(rel)
            it.setData(Qt.UserRole, str(p))
            self.raw_list.addItem(it)

    def on_raw_selected(self):
        items = self.raw_list.selectedItems()
        if not items:
            return

        path_str = items[0].data(Qt.UserRole)
        if not isinstance(path_str, str):
            return

        p = Path(path_str)
        self._set_current_preview_path(p)

        mode = self.view_mode.currentText().strip()
        self.relocate_out_btn.setEnabled(mode == "Unzipped view (Output raw)" and self.out_reader_state is not None)

        self.log.clear()

        if self.right_tabs.currentWidget() is self.preview_host:
            self._preview_file(p)
            return

        try:
            text = p.read_text(encoding="utf-8", errors="replace")
            snippet = text[:4000]
            self.log.appendPlainText(f"\n--- {p.name} ---\n{snippet}\n")
        except Exception as e:
            self.log.appendPlainText(f"\nCould not read file: {p}\n{e}\n")

    def render_blackboard_view(self):
        self.tree.clear()
        self.tree.setHeaderLabels(["Blackboard view", "identifier", "type"])

        if not self.bb_reader_state:
            self.tree.addTopLevelItem(QTreeWidgetItem(["No blackboard export loaded. Click Read Blackboard first.", "", ""]))
            self.tree.expandToDepth(1)
            return

        top = QTreeWidgetItem(["imsmanifest.xml", "", ""])
        self.tree.addTopLevelItem(top)

        if not self.bb_tree:
            msg = "Manifest missing or could not be parsed."
            if self.bb_reader_state.manifest_path and self.bb_reader_state.manifest_path.exists():
                msg = "Manifest present but could not be parsed."
            top.addChild(QTreeWidgetItem([msg, "", ""]))
            self.tree.expandToDepth(2)
            return

        def add_node(parent: QTreeWidgetItem, n: ManifestNode):
            item = QTreeWidgetItem([n.title, n.ref, n.kind])
            parent.addChild(item)
            for ch in n.children:
                add_node(item, ch)

        for n in self.bb_tree:
            add_node(top, n)

        self.tree.expandToDepth(3)

    def render_output_view(self):
        self.tree.clear()
        self.tree.setHeaderLabels(["Output view", "identifier", "type"])

        if not self.out_reader_state:
            self.tree.addTopLevelItem(QTreeWidgetItem(["No output loaded. Run Conversion or Read Output (.imscc).", "", ""]))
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
            parent.addChild(item)
            for ch in n.children:
                add_node(item, ch)

        for n in self.out_tree:
            add_node(top, n)

        self.tree.expandToDepth(3)

    def render_populi_view(self):
        self.tree.setHeaderLabels(["Populi View", "BB id", "kind"])
        self.populate_tree()

    # ---------- READ actions ----------
    def read_blackboard_only(self):
        if not self.bb_path:
            QMessageBox.warning(self, "Missing file", "Select a Blackboard export (.imscc) first.")
            return

        if self.bb_reader_state is not None:
            try:
                cleanup_reader_state(self.bb_reader_state)
            except Exception:
                pass
            self.bb_reader_state = None

        self.log.appendPlainText("Reading Blackboard export (unzipping + manifest parse)...\n")
        try:
            self.bb_reader_state = unzip_to_temp(self.bb_path)
            self.bb_raw_files = list_all_files(self.bb_reader_state.bb_root)
            self.bb_tree = parse_manifest_tree(self.bb_reader_state)

            if self.view_mode.currentText().strip() in {"Blackboard view", "Unzipped view (Blackboard raw)"}:
                self.render_current_view()

            self.log.appendPlainText(f"Blackboard read complete. Raw files: {len(self.bb_raw_files)}\n")
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR while reading Blackboard:\n" + tb)
            QMessageBox.critical(self, "Read failed", "See log for details.")
        finally:
            self._sync_move_controls()

    def read_template_only(self):
        if not self.template_path:
            QMessageBox.warning(self, "Missing file", "Select a Populi template (.imscc) first.")
            return

        if self.template_reader_state is not None:
            try:
                cleanup_reader_state(self.template_reader_state)
            except Exception:
                pass
            self.template_reader_state = None

        self.log.appendPlainText("Reading Populi template (unzipping)...\n")
        try:
            self.template_reader_state = unzip_to_temp(self.template_path)
            self.template_raw_files = list_all_files(self.template_reader_state.bb_root)

            if self.view_mode.currentText().strip() == "Unzipped view (Template raw)":
                self.render_current_view()

            self.log.appendPlainText(f"Template read complete. Raw files: {len(self.template_raw_files)}\n")
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR while reading template:\n" + tb)
            QMessageBox.critical(self, "Read failed", "See log for details.")
        finally:
            self._sync_move_controls()

    def read_both_build_populi(self):
        if not self.bb_path or not self.template_path:
            QMessageBox.warning(self, "Missing files", "Select both BBRaw (.imscc) and Poptem (.imscc).")
            return

        self.load_overrides()

        self.log.appendPlainText("Reading both cartridges and building Populi preview structure...\n")
        try:
            pop_weeks, items = build_preview(
                bb_imscc=self.bb_path,
                pop_template_imscc=self.template_path,
                logger=lambda s: self.log.appendPlainText(s),
            )
            self.pop_week_numbers = pop_weeks
            self.preview_items = items
            self.populate_move_combo()

            self.log.appendPlainText(f"Populi preview build complete. Populi items: {len(items)}\n")

            if self.bb_reader_state is None:
                self.bb_reader_state = unzip_to_temp(self.bb_path)
                self.bb_raw_files = list_all_files(self.bb_reader_state.bb_root)
                self.bb_tree = parse_manifest_tree(self.bb_reader_state)

            if self.template_reader_state is None:
                self.template_reader_state = unzip_to_temp(self.template_path)
                self.template_raw_files = list_all_files(self.template_reader_state.bb_root)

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

            self.move_combo.addItem("Course Overview > Pages")
            self.move_combo.addItem("Course Overview > Assignments")
            self.move_combo.addItem("Course Overview > Discussions")
            self.move_combo.addItem("Course Overview > Files")

            for wk in self.pop_week_numbers:
                self.move_combo.addItem(f"Week {wk} > Overview")
                self.move_combo.addItem(f"Week {wk} > Lecture Resources")
                self.move_combo.addItem(f"Week {wk} > Discussions")
                self.move_combo.addItem(f"Week {wk} > Assignments")
                self.move_combo.addItem(f"Week {wk} > Summary")
        finally:
            self.move_combo.blockSignals(False)

        self._sync_move_controls()

    def _apply_overrides_to_item(self, it: PreviewItem) -> PreviewItem:
        ov = self.overrides.get(it.bb_identifierref)
        if not ov:
            return it
        week = ov.get("week")
        section = ov.get("section")
        if not isinstance(section, str) or not section.strip():
            return it
        if week is None:
            return PreviewItem(it.title, it.bb_identifierref, it.kind, None, section.strip(), it.source_bucket)
        if isinstance(week, int):
            return PreviewItem(it.title, it.bb_identifierref, it.kind, week, section.strip(), it.source_bucket)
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
            for sec in ["Pages", "Assignments", "Discussions", "Files"]:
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
                    if it.section in {"Overview", "Lecture Resources", "Discussions", "Assignments", "Summary"}:
                        parent = ensure_week_section(it.week_num, it.section)
                    else:
                        parent = unknown_node

                leaf = QTreeWidgetItem([it.title, it.bb_identifierref, it.kind])
                leaf.setData(0, Qt.UserRole, it.bb_identifierref)
                parent.addChild(leaf)

            self.tree.expandToDepth(2)
        finally:
            self.tree.blockSignals(False)

        self._sync_move_controls()

    # ---------- moves + undo ----------
    def selected_bb_ids(self) -> list[str]:
        ids: list[str] = []
        for item in self.tree.selectedItems():
            bbid = item.data(0, Qt.UserRole)
            if isinstance(bbid, str) and bbid.strip():
                ids.append(bbid.strip())
        return sorted(set(ids))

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
        if self.view_mode.currentText().strip() != "Populi view":
            QMessageBox.information(self, "Not available", "Moves are only available in Populi view.")
            return

        target_text = self.move_combo.currentText()
        target = self.parse_move_target(target_text)
        if target is None:
            return

        bb_ids = self.selected_bb_ids()
        if not bb_ids:
            QMessageBox.information(self, "No selection", "Select one or more items in the tree.")
            return

        week, section = target

        before = {k: dict(self.overrides.get(k, {})) for k in bb_ids}
        for bbid in bb_ids:
            self.overrides[bbid] = {"week": week, "section": section}
        after = {k: dict(self.overrides.get(k, {})) for k in bb_ids}

        self.undo_stack.append(MoveAction(bb_ids=bb_ids, before=before, after=after))
        self.redo_stack.clear()
        self.undo_btn.setEnabled(True)
        self.redo_btn.setEnabled(False)

        self.save_overrides()
        self.populate_tree()
        self.log.appendPlainText(f"Moved {len(bb_ids)} item(s) to: {target_text}")
        self._sync_move_controls()

    def undo_move(self):
        if not self.undo_stack:
            return
        action = self.undo_stack.pop()

        for bbid, state in action.before.items():
            if state:
                self.overrides[bbid] = state
            else:
                self.overrides.pop(bbid, None)

        self.redo_stack.append(action)
        self.undo_btn.setEnabled(bool(self.undo_stack))
        self.redo_btn.setEnabled(True)

        self.save_overrides()
        if self.view_mode.currentText().strip() == "Populi view":
            self.populate_tree()
        self.log.appendPlainText(f"Undo: restored {len(action.bb_ids)} item(s)")
        self._sync_move_controls()

    def redo_move(self):
        if not self.redo_stack:
            return
        action = self.redo_stack.pop()

        for bbid, state in action.after.items():
            if state:
                self.overrides[bbid] = state
            else:
                self.overrides.pop(bbid, None)

        self.undo_stack.append(action)
        self.undo_btn.setEnabled(True)
        self.redo_btn.setEnabled(bool(self.redo_stack))

        self.save_overrides()
        if self.view_mode.currentText().strip() == "Populi view":
            self.populate_tree()
        self.log.appendPlainText(f"Redo: applied {len(action.bb_ids)} item(s)")
        self._sync_move_controls()

    # ---------- output loading ----------
    def load_output_cartridge(self, out_path: Path, out_model: CartridgeModel | None = None) -> None:
        if self.out_reader_state is not None:
            try:
                cleanup_reader_state(self.out_reader_state)
            except Exception:
                pass
            self.out_reader_state = None

        self.out_path_last = out_path
        self.out_model = out_model

        self.out_reader_state = unzip_to_temp(out_path)
        self.out_raw_files = list_all_files(self.out_reader_state.bb_root)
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

        # Determine namespace, if any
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

        # Collect all files on disk (relative to extract_dir)
        all_files: list[str] = []
        for p in extract_dir.rglob("*"):
            if p.is_dir():
                continue
            rel = p.relative_to(extract_dir).as_posix()
            if self._manifest_should_skip(rel):
                continue
            all_files.append(rel)

        # Anything present on disk but not in manifest <file href="..."> gets added
        missing = [rel for rel in all_files if rel not in existing_hrefs]

        # Create or reuse a "catch-all" resource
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
            # Some importers like an href on webcontent resources
            if all_files:
                extra_res.set("href", all_files[0])

        added = 0
        for rel in missing:
            fe = ET.SubElement(extra_res, _q("file"))
            fe.set("href", rel)
            added += 1

        # Write back (with xml declaration)
        tree.write(str(manifest_path), encoding="utf-8", xml_declaration=True)

        # Repack to a temp zip, then replace original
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

    def fix_output_manifest(self) -> None:
        target = self.out_path_last
        if target is None or not target.exists():
            QMessageBox.information(self, "No output loaded", "Run Conversion or Read Output (.imscc) first.")
            return

        try:
            self._set_main_controls_enabled(False)
            self.log.appendPlainText("\n--- Fixing output imsmanifest.xml (include all files) ---\n")

            added, total = self._ensure_manifest_includes_all_files(target)

            self.log.appendPlainText(f"Manifest fix complete. Files seen: {total}. Added to manifest: {added}\n")

            # Reload output state so the viewer reflects the updated manifest
            try:
                model = read_cartridge(target, logger=lambda s: self.log.appendPlainText(s))
                self.on_done_model(model)
            except Exception:
                pass

            self.load_output_cartridge(target, out_model=self.out_model)
            self.view_mode.setCurrentText("Unzipped view (Output raw)")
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
        if not self.bb_path or not self.template_path:
            QMessageBox.warning(self, "Missing files", "Select both BBRaw (.imscc) and Poptem (.imscc).")
            return

        out_text = self.out_edit.text().strip()
        if out_text:
            out_path = Path(out_text)
        else:
            name = _safe_filename(self.bb_path.stem)
            out_path = EXPORTS_DIR / f"{name}.converted.imscc"

        self._set_main_controls_enabled(False)
        self.log.appendPlainText("Starting conversion...\n")

        op = self.overrides_path()

        self.thread = QThread()
        self.worker = Worker(self.bb_path, self.template_path, out_path, op)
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
        self.log.appendPlainText(f"\nDone.\nWrote: {p}")

        # Remember where we saved the last converted file, for the output picker default
        try:
            self.last_output_dir = p.parent
        except Exception:
            self.last_output_dir = EXPORTS_DIR

        try:
            self.log.appendPlainText("\nReading output cartridge (auto)...\n")
            self.load_output_cartridge(p, out_model=self.out_model)
            self.log.appendPlainText(f"Output read complete. Raw files: {len(self.out_raw_files)}\n")

            self.view_mode.setCurrentText("Unzipped view (Output raw)")
            self.render_current_view()
        except Exception:
            tb = traceback.format_exc()
            self.log.appendPlainText("\nERROR while reading output:\n" + tb)

        self._set_main_controls_enabled(True)
        QMessageBox.information(self, "Conversion complete", f"Created:\n{p}")

    def on_error(self, tb: str):
        self.log.appendPlainText("\nERROR:\n" + tb)
        self._set_main_controls_enabled(True)
        QMessageBox.critical(self, "Conversion failed", "See log for details.")


def main() -> None:
    app = QApplication(sys.argv)
    w = MainWindow()
    w.resize(1180, 760)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
