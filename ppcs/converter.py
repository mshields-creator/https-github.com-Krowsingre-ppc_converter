"""Conversion helpers for Blackboard to Populi content mapping."""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass
from pathlib import Path

from ppcs.ingest import IngestedCartridge
from ppcs.manifest import parse_blackboard_manifest


SUPPORTED_RESOURCE_TYPES = frozenset({"webcontent"})
SUPPORTED_STATIC_EXTENSIONS = frozenset(
    {
        ".gif",
        ".htm",
        ".html",
        ".jpeg",
        ".jpg",
        ".pdf",
        ".png",
        ".svg",
        ".webp",
    }
)


@dataclass(frozen=True)
class ConversionReport:
    copied_files: tuple[Path, ...]
    skipped_resources: tuple[str, ...]


def _is_safe_relative(path: Path) -> bool:
    if path.is_absolute():
        return False
    return ".." not in path.parts


def _destination_root(output_dir: Path, source_path: Path) -> Path:
    if source_path.suffix.lower() in {".htm", ".html"}:
        return output_dir / "content" / "pages"
    return output_dir / "content" / "files"


def copy_raw_files(
    ingested: IngestedCartridge,
    output_dir: Path,
    logger: logging.Logger,
) -> tuple[Path, ...]:
    """Copy all discovered files into a raw mirror for debugging and parity."""
    raw_root = output_dir / "_raw_copy"
    copied_files: list[Path] = []

    for relative_path, source_path in ingested.file_index.items():
        relative = Path(relative_path)
        if not _is_safe_relative(relative):
            logger.warning("Skipping unsafe raw path: %s", relative_path)
            continue

        destination_path = raw_root / relative
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, destination_path)
        copied_files.append(destination_path)

    return tuple(copied_files)


def copy_static_content(
    ingested: IngestedCartridge,
    output_dir: Path,
    logger: logging.Logger,
) -> ConversionReport:
    """Copy supported static content referenced by the Blackboard manifest."""
    manifest = parse_blackboard_manifest(ingested.root_dir)
    copied_files: list[Path] = []
    skipped_resources: list[str] = []

    for resource in manifest.resources:
        resource_type = resource.type or "unknown"
        resource_id = resource.identifier or "unknown"
        if resource_type not in SUPPORTED_RESOURCE_TYPES:
            skipped_resources.append(resource_id)
            logger.warning(
                "Skipping unsupported resource type '%s' for resource '%s'",
                resource_type,
                resource_id,
            )
            continue

        resource_paths = {path for path in resource.files}
        if resource.href:
            resource_paths.add(resource.href)

        for resource_path in sorted(resource_paths):
            relative_path = Path(resource_path)
            if not _is_safe_relative(relative_path):
                logger.warning("Skipping unsafe resource path: %s", resource_path)
                continue

            if relative_path.suffix.lower() not in SUPPORTED_STATIC_EXTENSIONS:
                continue

            source_path = ingested.root_dir / relative_path
            if not source_path.exists() or not source_path.is_file():
                logger.warning("Referenced file not found: %s", resource_path)
                continue

            destination_root = _destination_root(output_dir, relative_path)
            destination_path = destination_root / relative_path
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, destination_path)
            copied_files.append(destination_path)

    return ConversionReport(
        copied_files=tuple(copied_files),
        skipped_resources=tuple(skipped_resources),
    )
