from __future__ import annotations

from pathlib import Path

from ppcs.populi import create_populi_structure


def test_create_populi_structure_creates_template(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"

    create_populi_structure(output_dir)

    assert (output_dir / "imsmanifest.xml").is_file()
    assert (output_dir / "metadata" / "course.json").is_file()
    assert (output_dir / "metadata" / "term.json").is_file()
    assert (output_dir / "content").is_dir()
    assert (output_dir / "content" / "files").is_dir()
    assert (output_dir / "content" / "pages").is_dir()
