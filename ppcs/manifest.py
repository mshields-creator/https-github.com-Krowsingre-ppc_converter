"""Parsing helpers for Blackboard IMSCC manifest files."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree


@dataclass(frozen=True)
class BlackboardResource:
    identifier: str | None
    type: str | None
    href: str | None
    files: tuple[str, ...]


@dataclass(frozen=True)
class BlackboardManifest:
    identifier: str | None
    title: str | None
    resources: tuple[BlackboardResource, ...]
    path: Path


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _find_course_title(root: ElementTree.Element) -> str | None:
    for organization in root.iter():
        if _local_name(organization.tag) != "organization":
            continue
        for child in organization:
            if _local_name(child.tag) == "title":
                if child.text:
                    return child.text.strip()
                return ""
    return None


def _parse_resources(root: ElementTree.Element) -> tuple[BlackboardResource, ...]:
    resources: list[BlackboardResource] = []
    for resource in root.iter():
        if _local_name(resource.tag) != "resource":
            continue
        files: list[str] = []
        for child in resource:
            if _local_name(child.tag) != "file":
                continue
            href = child.attrib.get("href")
            if href:
                files.append(href)
        resources.append(
            BlackboardResource(
                identifier=resource.attrib.get("identifier"),
                type=resource.attrib.get("type"),
                href=resource.attrib.get("href"),
                files=tuple(files),
            )
        )
    return tuple(resources)


def parse_blackboard_manifest(root_dir: Path) -> BlackboardManifest:
    if not root_dir.exists():
        raise FileNotFoundError(f"Root directory does not exist: {root_dir}")

    manifest_paths = sorted(root_dir.rglob("imsmanifest.xml"))
    if not manifest_paths:
        raise FileNotFoundError("imsmanifest.xml not found")

    manifest_path = manifest_paths[0]
    tree = ElementTree.parse(manifest_path)
    root = tree.getroot()

    identifier = root.attrib.get("identifier")
    title = _find_course_title(root)
    resources = _parse_resources(root)

    return BlackboardManifest(
        identifier=identifier,
        title=title,
        resources=resources,
        path=manifest_path,
    )
