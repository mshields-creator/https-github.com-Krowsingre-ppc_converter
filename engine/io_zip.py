# io_zip.py
from __future__ import annotations

from pathlib import Path
import zipfile


def unzip_to_dir(src_zip: Path, dst_dir: Path) -> None:
    if not src_zip.is_file():
        raise FileNotFoundError(f"File not found: {src_zip}")

    dst_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(src_zip, "r") as z:
        # Zip-slip protection: prevent writing outside dst_dir
        dst_root = dst_dir.resolve()

        for info in z.infolist():
            name = info.filename

            # Skip directory entries explicitly (we'll create dirs as needed)
            if name.endswith("/"):
                continue

            out_path = (dst_dir / name).resolve()
            if dst_root not in out_path.parents and out_path != dst_root:
                raise ValueError(f"Unsafe path in zip (zip-slip): {name}")

            out_path.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info, "r") as src, open(out_path, "wb") as dst:
                dst.write(src.read())


def zip_dir(src_dir: Path, out_zip: Path) -> None:
    if not src_dir.is_dir():
        raise FileNotFoundError(f"Source directory not found: {src_dir}")

    out_zip = out_zip.resolve()
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    if out_zip.exists():
        out_zip.unlink()

    # Collect + sort for deterministic output
    files = sorted([p for p in src_dir.rglob("*") if p.is_file()])

    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        for p in files:
            arcname = p.relative_to(src_dir).as_posix()
            z.write(p, arcname)

import tempfile
import shutil


def _pick_manifest_root(extracted_root: Path) -> Path | None:
    """Return the folder that contains imsmanifest.xml (shallowest match)."""
    matches: list[tuple[int, Path]] = []
    for p in extracted_root.rglob("imsmanifest.xml"):
        try:
            rel = p.relative_to(extracted_root)
            depth = len(rel.parts)
        except Exception:
            depth = 9999
        matches.append((depth, p))
    if not matches:
        return None
    matches.sort(key=lambda x: x[0])
    return matches[0][1].parent


def normalize_bb_archive_to_imscc(src_zip: Path, out_imscc: Path, *, work_dir: Path | None = None) -> Path:
    """Repack a Blackboard archive zip as an .imscc input by ensuring imsmanifest.xml is at the zip root."""
    src_zip = Path(src_zip)
    out_imscc = Path(out_imscc)

    if not src_zip.is_file():
        raise FileNotFoundError(f"File not found: {src_zip}")

    tmp_base = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="ppc_archive_"))
    tmp_base.mkdir(parents=True, exist_ok=True)
    extracted = tmp_base / "extract"
    if extracted.exists():
        shutil.rmtree(extracted, ignore_errors=True)
    extracted.mkdir(parents=True, exist_ok=True)

    try:
        unzip_to_dir(src_zip, extracted)
        root = _pick_manifest_root(extracted)
        if root is None:
            raise ValueError("Archive does not contain imsmanifest.xml (not an IMSCC-style export).")
        zip_dir(root, out_imscc)
        return out_imscc
    finally:
        if work_dir is None:
            shutil.rmtree(tmp_base, ignore_errors=True)
