"""Ingestion helpers for Blackboard cartridges."""

from __future__ import annotations

import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path


@dataclass
class IngestedCartridge:
    root_dir: Path
    file_index: dict[str, Path]
    staged_zip_path: Path | None
    _temp_dirs: list[tempfile.TemporaryDirectory]

    def cleanup(self) -> None:
        for temp_dir in self._temp_dirs:
            temp_dir.cleanup()


def _build_file_index(root_dir: Path) -> dict[str, Path]:
    file_index: dict[str, Path] = {}
    for path in sorted(root_dir.rglob("*")):
        if not path.is_file():
            continue
        relative_path = path.relative_to(root_dir).as_posix()
        file_index[relative_path] = path
    return file_index


def ingest_blackboard(input_path: Path) -> IngestedCartridge:
    temp_dirs: list[tempfile.TemporaryDirectory] = []
    staged_zip_path: Path | None = None

    if input_path.is_file():
        staging_dir = tempfile.TemporaryDirectory(prefix="ppcs-imscc-")
        temp_dirs.append(staging_dir)
        staging_path = Path(staging_dir.name)
        staged_zip_path = staging_path / f"{input_path.stem}.zip"
        shutil.copy2(input_path, staged_zip_path)

        extract_dir = staging_path / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(staged_zip_path, "r") as zip_file:
            zip_file.extractall(extract_dir)
        root_dir = extract_dir
    else:
        root_dir = input_path

    file_index = _build_file_index(root_dir)
    return IngestedCartridge(
        root_dir=root_dir,
        file_index=file_index,
        staged_zip_path=staged_zip_path,
        _temp_dirs=temp_dirs,
    )
