from __future__ import annotations

import shutil
from pathlib import Path

from ppcs.manifest import parse_blackboard_manifest


def test_parse_blackboard_manifest(tmp_path: Path) -> None:
    fixtures_dir = Path(__file__).parent / "fixtures"
    manifest_fixture = fixtures_dir / "imsmanifest.xml"
    course_dir = tmp_path / "course"
    course_dir.mkdir()
    shutil.copy2(manifest_fixture, course_dir / "imsmanifest.xml")

    manifest = parse_blackboard_manifest(tmp_path)

    assert manifest.identifier == "man-001"
    assert manifest.title == "Sample Blackboard Course"
    assert manifest.path == course_dir / "imsmanifest.xml"
    assert len(manifest.resources) == 2
    first_resource = manifest.resources[0]
    assert first_resource.identifier == "res-001"
    assert first_resource.type == "webcontent"
    assert first_resource.href == "index.html"
    assert first_resource.files == ("index.html", "docs/lesson.html")
