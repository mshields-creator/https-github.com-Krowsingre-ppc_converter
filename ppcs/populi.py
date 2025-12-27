"""Helpers for generating Populi cartridge output structure."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PopuliMetadataFile:
    relative_path: Path
    payload: dict[str, object]


MANIFEST_PLACEHOLDER = """<?xml version="1.0" encoding="UTF-8"?>
<manifest identifier="ppcs-placeholder"/>
"""

METADATA_FILES: tuple[PopuliMetadataFile, ...] = (
    PopuliMetadataFile(
        relative_path=Path("metadata/course.json"),
        payload={
            "id": "COURSE-0000",
            "title": "Untitled Course",
            "term_id": "TERM-0000",
        },
    ),
    PopuliMetadataFile(
        relative_path=Path("metadata/term.json"),
        payload={
            "id": "TERM-0000",
            "name": "Default Term",
        },
    ),
)

DIRECTORY_PATHS: tuple[Path, ...] = (
    Path("metadata"),
    Path("content"),
    Path("content/files"),
    Path("content/pages"),
)


def create_populi_structure(output_dir: Path) -> None:
    """Create the Populi cartridge template structure with placeholder metadata."""
    output_dir.mkdir(parents=True, exist_ok=True)

    for directory in DIRECTORY_PATHS:
        (output_dir / directory).mkdir(parents=True, exist_ok=True)

    manifest_path = output_dir / "imsmanifest.xml"
    manifest_path.write_text(MANIFEST_PLACEHOLDER, encoding="utf-8")

    for metadata_file in METADATA_FILES:
        target_path = output_dir / metadata_file.relative_path
        target_path.write_text(
            json.dumps(metadata_file.payload, indent=2) + "\n",
            encoding="utf-8",
        )
