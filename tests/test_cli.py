from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from ppcs.__main__ import main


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
    </resource>
  </resources>
</manifest>
"""
    (root / "imsmanifest.xml").write_text(manifest_xml, encoding="utf-8")


def _write_content(root: Path) -> None:
    (root / "docs").mkdir(parents=True)
    (root / "index.html").write_text("<h1>Home</h1>", encoding="utf-8")
    (root / "docs" / "lesson.html").write_text("<p>Lesson</p>", encoding="utf-8")


def test_cli_nonexistent_path_exits_cleanly(capsys) -> None:
    exit_code = main(["convert", "/path/does/not/exist.imscc", "/tmp/output"])

    captured = capsys.readouterr()

    assert exit_code == 2
    assert "error: input path does not exist" in captured.err


def test_cli_convert_copies_raw_files(tmp_path: Path) -> None:
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    _write_manifest(source_dir)
    _write_content(source_dir)

    output_dir = tmp_path / "output"

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ppcs",
            "convert",
            str(source_dir),
            str(output_dir),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    assert "Conversion summary" in result.stdout
    assert (output_dir / "_raw_copy" / "index.html").is_file()
    assert (output_dir / "_raw_copy" / "docs" / "lesson.html").is_file()


def test_cli_convert_blackboard_fixture_uses_tempfile() -> None:
    fixture_dir = Path(__file__).resolve().parent / "fixtures" / "blackboard"

    with tempfile.TemporaryDirectory(prefix="ppcs-output-") as temp_dir:
        output_dir = Path(temp_dir)
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "ppcs",
                "convert",
                str(fixture_dir),
                str(output_dir),
            ],
            check=True,
            capture_output=True,
            text=True,
        )

        assert "Conversion summary" in result.stdout
        assert (output_dir / "content" / "pages" / "index.html").is_file()
        assert (output_dir / "content" / "files" / "files" / "handout.pdf").is_file()
