from __future__ import annotations

import zipfile
from pathlib import Path

from ppcs.ingest import ingest_blackboard


def _write_sample_files(root: Path) -> None:
    (root / "course").mkdir(parents=True)
    (root / "course" / "manifest.xml").write_text("<manifest/>", encoding="utf-8")
    (root / "course" / "content.txt").write_text("Hello", encoding="utf-8")


def test_ingest_imscc_file(tmp_path: Path) -> None:
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    _write_sample_files(source_dir)

    imscc_path = tmp_path / "export.imscc"
    with zipfile.ZipFile(imscc_path, "w") as zip_file:
        for file_path in source_dir.rglob("*"):
            if file_path.is_file():
                zip_file.write(file_path, file_path.relative_to(source_dir))

    ingested = ingest_blackboard(imscc_path)
    try:
        assert ingested.staged_zip_path is not None
        assert ingested.staged_zip_path.suffix == ".zip"
        assert ingested.staged_zip_path.exists()
        assert ingested.root_dir.is_dir()
        assert "course/manifest.xml" in ingested.file_index
        assert "course/content.txt" in ingested.file_index
    finally:
        ingested.cleanup()


def test_ingest_directory_input(tmp_path: Path) -> None:
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    _write_sample_files(content_dir)

    ingested = ingest_blackboard(content_dir)
    try:
        assert ingested.staged_zip_path is None
        assert ingested.root_dir == content_dir
        assert "course/manifest.xml" in ingested.file_index
        assert "course/content.txt" in ingested.file_index
    finally:
        ingested.cleanup()
