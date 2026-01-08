from __future__ import annotations

import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

from .convert_core import convert_lmsraw_with_poptem, load_overrides_json
from .cartridge_reader import CartridgeModel


# -------------------- Template storage (App Data) --------------------

APP_DATA_DIRNAME = "PPC Converter"
TEMPLATE_SUBDIRNAME = "templates"
STORED_DEFAULT_TEMPLATE_NAME = "default.imscc"


def _user_data_dir() -> Path:
    """Cross-platform user data directory without external deps."""
    home = Path.home()
    plat = sys.platform.lower()

    if plat.startswith("win"):
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata)
        return home / "AppData" / "Roaming"

    if plat == "darwin":
        return home / "Library" / "Application Support"

    # Linux / BSD
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg)
    return home / ".local" / "share"


def _template_store_dir() -> Path:
    return _user_data_dir() / APP_DATA_DIRNAME / TEMPLATE_SUBDIRNAME


def stored_default_template_path() -> Path:
    return _template_store_dir() / STORED_DEFAULT_TEMPLATE_NAME


def archive_dir() -> Path:
    return _template_store_dir() / "archive"


def bundled_default_template_candidates() -> list[Path]:
    """Return candidate paths for the factory template shipped with the app."""
    rel = Path("assets") / "templates" / "populi_default.imscc"

    cands: list[Path] = []

    # PyInstaller onefile uses sys._MEIPASS as extraction root.
    meipass = getattr(sys, "_MEIPASS", None)
    if isinstance(meipass, str) and meipass:
        cands.append(Path(meipass) / rel)

    here = Path(__file__).resolve()
    # Typical layout: <base>/engine/pipeline.py and <base>/assets/templates/...
    cands.append(here.parent.parent / rel)
    # Alternate layout: <base>/pipeline.py and <base>/assets/templates/...
    cands.append(here.parent / rel)

    # If running from a frozen onedir exe, sys.executable parent is base.
    try:
        cands.append(Path(sys.executable).resolve().parent / rel)
    except Exception:
        pass

    # De-dup while preserving order
    out: list[Path] = []
    seen: set[str] = set()
    for p in cands:
        s = str(p)
        if s in seen:
            continue
        seen.add(s)
        out.append(p)
    return out


def find_bundled_default_template() -> Path | None:
    for p in bundled_default_template_candidates():
        if p.exists() and p.is_file():
            return p
    return None


def ensure_stored_default_template() -> Path:
    """Ensure the writable stored default exists in app data; return its path."""
    store = stored_default_template_path()
    if store.exists() and store.is_file():
        return store

    bundled = find_bundled_default_template()
    if bundled is None:
        raise FileNotFoundError(
            "Could not locate bundled Populi default template. "
            "Expected: assets/templates/populi_default.imscc"
        )

    store.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(bundled, store)
    return store


def get_default_populi_template_path() -> Path:
    """Public helper used by UI and CLI."""
    return ensure_stored_default_template()


def update_stored_default_template(
    *,
    new_template_imscc: Path,
    archive_old: bool = True,
) -> tuple[Path, Path | None]:
    """Replace the stored default template.

    Returns: (new_stored_path, archived_path_or_None)
    """
    new_template_imscc = new_template_imscc.expanduser().resolve()
    if not new_template_imscc.exists() or not new_template_imscc.is_file():
        raise FileNotFoundError(f"Template not found: {new_template_imscc}")

    store = ensure_stored_default_template()
    store.parent.mkdir(parents=True, exist_ok=True)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    archived: Path | None = None

    tmp = store.with_suffix(store.suffix + ".tmp")
    if tmp.exists():
        try:
            tmp.unlink()
        except Exception:
            pass

    shutil.copy2(new_template_imscc, tmp)

    if store.exists():
        if archive_old:
            adir = archive_dir()
            adir.mkdir(parents=True, exist_ok=True)
            archived = adir / f"default_{ts}.imscc"
            try:
                store.replace(archived)
            except Exception:
                # If move fails, attempt copy+unlink
                shutil.copy2(store, archived)
                try:
                    store.unlink()
                except Exception:
                    pass
        else:
            try:
                store.unlink()
            except Exception:
                pass

    tmp.replace(store)
    return (store, archived)


def convert_lms_to_populi(
    *,
    lms_cartridge: Path,
    pop_template: Path,
    out_imscc: Path,
    overrides_path: Path | None = None,
    logger=print,
) -> CartridgeModel:
    overrides = {}
    if overrides_path is not None and overrides_path.is_file():
        overrides = load_overrides_json(overrides_path)

    out_imscc = out_imscc.expanduser().resolve()
    out_imscc.parent.mkdir(parents=True, exist_ok=True)

    return convert_lmsraw_with_poptem(
        lms_imscc=lms_cartridge,
        pop_template_imscc=pop_template,
        out_imscc=out_imscc,
        overrides=overrides,
        logger=logger,
    )
