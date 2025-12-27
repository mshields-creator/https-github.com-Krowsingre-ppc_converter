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
