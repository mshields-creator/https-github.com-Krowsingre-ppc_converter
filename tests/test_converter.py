from __future__ import annotations

import logging
from pathlib import Path

import pytest

from ppcs.converter import copy_static_content
from ppcs.ingest import ingest_blackboard
from ppcs.populi import create_populi_structure


def _write_manifest(root: Path) -> None:
    manifest_xml = """<?xml version="1.0" encoding="UTF-8"?>
<manifest identifier="man-001">
  <organizations>
    <organization>
      <title>Sample Course</title>
    </organization>
  </organizations>
  <resources>
    <resource identifier="res-web" type="webcontent" href="index.html">
      <file href="index.html"/>
      <file href="docs/lesson.html"/>
      <file href="files/handout.pdf"/>
    </resource>
    <resource identifier="res-assess" type="assessment/x-bb-qti-test">
      <file href="assessments/test.xml"/>
    </resource>
  </resources>
</manifest>
"""
    (root / "imsmanifest.xml").write_text(manifest_xml, encoding="utf-8")


def _write_content(root: Path) -> None:
    (root / "docs").mkdir(parents=True)
    (root / "files").mkdir(parents=True)
    (root / "assessments").mkdir(parents=True)
    (root / "index.html").write_text("<h1>Home</h1>", encoding="utf-8")
    (root / "docs" / "lesson.html").write_text("<p>Lesson</p>", encoding="utf-8")
    (root / "files" / "handout.pdf").write_bytes(b"%PDF-1.4")
    (root / "assessments" / "test.xml").write_text("<test/>", encoding="utf-8")


def test_copy_static_content_copies_html_with_relative_paths(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    _write_manifest(source_dir)
    _write_content(source_dir)

    output_dir = tmp_path / "output"
    create_populi_structure(output_dir)

    caplog.set_level(logging.WARNING)
    ingested = ingest_blackboard(source_dir)
    try:
        report = copy_static_content(
            ingested,
            output_dir,
            logging.getLogger("ppcs.converter"),
        )
    finally:
        ingested.cleanup()

    assert (output_dir / "content" / "pages" / "index.html").is_file()
    assert (output_dir / "content" / "pages" / "docs" / "lesson.html").is_file()
    assert (output_dir / "content" / "files" / "files" / "handout.pdf").is_file()
    assert "res-assess" in report.skipped_resources
    assert any(
        "unsupported resource type" in record.message for record in caplog.records
    )
