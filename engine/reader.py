# engine/reader.py
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import shutil
import tempfile
import zipfile
import xml.etree.ElementTree as ET
import os
import time
import uuid


@dataclass
class ReaderState:
    temp_dir: Path
    lms_root: Path
    manifest_path: Path | None
    manifest_tree: ET.ElementTree | None


@dataclass
class ManifestNode:
    title: str
    ref: str
    kind: str
    children: list["ManifestNode"] = field(default_factory=list)


def _is_frozen() -> bool:
    return bool(getattr(os.sys, "frozen", False))


def _app_base_dir() -> Path:
    # When bundled (PyInstaller), sys.executable points at the .exe
    if _is_frozen():
        return Path(os.sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]  # project root (engine/..)


def _ppc_work_dir() -> Path:
    """
    PPC portable work dir:
      <base>/data/work

    This matches ui_main.py's portable sandbox layout.
    If PPC isn't being used (dev scripts, etc.), this still creates a stable,
    project-local temp folder instead of system temp.
    """
    base = _app_base_dir()
    work = base / "data" / "work"
    work.mkdir(parents=True, exist_ok=True)
    return work


def _new_unpack_dir(prefix: str = "imscc_reader_") -> Path:
    work = _ppc_work_dir()
    # Unique folder name, no reliance on system temp
    stamp = time.strftime("%Y%m%d_%H%M%S")
    token = uuid.uuid4().hex[:8]
    p = work / f"{prefix}{stamp}_{token}"
    p.mkdir(parents=True, exist_ok=False)
    return p


def unzip_to_temp(imscc: Path) -> ReaderState:
    tmp = _new_unpack_dir(prefix="imscc_reader_")
    try:
        with zipfile.ZipFile(imscc, "r") as z:
            z.extractall(tmp)
    except Exception:
        # If unzip fails, clean up the folder we created
        try:
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:
            pass
        raise

    manifest = tmp / "imsmanifest.xml"
    tree = None
    if manifest.is_file():
        try:
            tree = ET.parse(manifest)
        except Exception:
            tree = None

    return ReaderState(
        temp_dir=tmp,
        lms_root=tmp,
        manifest_path=manifest if manifest.is_file() else None,
        manifest_tree=tree,
    )


def cleanup_reader_state(state: ReaderState) -> None:
    try:
        shutil.rmtree(state.temp_dir, ignore_errors=True)
    except Exception:
        pass


def list_all_files(root: Path) -> list[Path]:
    return sorted([p for p in root.rglob("*") if p.is_file()])


def parse_manifest_tree(state: ReaderState) -> list[ManifestNode]:
    """
    Builds a nested tree:
      - Organizations -> Organization -> Items (nested)
      - Resources -> Resource nodes (title shows file name when possible)
    """
    if not state.manifest_tree:
        return []

    root = state.manifest_tree.getroot()

    ns = {"cc": "http://www.imsglobal.org/xsd/imsccv1p1/imscp_v1p1"}

    def text_or_empty(el: ET.Element | None) -> str:
        return ((el.text or "").strip() if el is not None else "")

    def get_item_title(item_el: ET.Element) -> str:
        t_el = item_el.find("cc:title", ns)
        t = text_or_empty(t_el)
        return t or item_el.attrib.get("identifier", "item")

    def build_item_node(item_el: ET.Element) -> ManifestNode:
        identifier = item_el.attrib.get("identifier", "")
        identref = item_el.attrib.get("identifierref", "")
        title = get_item_title(item_el)

        node = ManifestNode(
            title=title,
            ref=identref or identifier,
            kind="item",
            children=[],
        )
        for child_item in item_el.findall("cc:item", ns):
            node.children.append(build_item_node(child_item))
        return node

    roots: list[ManifestNode] = []

    # Organizations
    orgs_root = ManifestNode("Organizations", "", "group", [])
    orgs_el = root.find("cc:organizations", ns)
    if orgs_el is not None:
        for org_el in orgs_el.findall("cc:organization", ns):
            org_id = org_el.attrib.get("identifier", "")
            org_node = ManifestNode(f"Organization: {org_id}", org_id, "organization", [])
            for top_item in org_el.findall("cc:item", ns):
                org_node.children.append(build_item_node(top_item))
            orgs_root.children.append(org_node)
    roots.append(orgs_root)

    # Resources
    res_root = ManifestNode("Resources", "", "group", [])
    res_el = root.find("cc:resources", ns)
    if res_el is not None:
        for r_el in res_el.findall("cc:resource", ns):
            rid = r_el.attrib.get("identifier", "")
            rtype = r_el.attrib.get("type", "resource")
            href = r_el.attrib.get("href", "")

            file_hrefs = [f.attrib.get("href", "") for f in r_el.findall("cc:file", ns)]
            file_hrefs = [h for h in file_hrefs if h]

            if file_hrefs:
                primary = file_hrefs[0]
                title = Path(primary).name
                ref = rid
                kind = rtype
                node = ManifestNode(title=title, ref=ref, kind=kind, children=[])

                for fh in file_hrefs:
                    node.children.append(
                        ManifestNode(
                            title=Path(fh).name,
                            ref=fh,
                            kind="file",
                            children=[],
                        )
                    )
            else:
                title = Path(href).name if href else rid
                ref = rid
                kind = rtype
                node = ManifestNode(title=title, ref=ref, kind=kind, children=[])

                if href:
                    node.children.append(ManifestNode(title=Path(href).name, ref=href, kind="href", children=[]))

            res_root.children.append(node)
    roots.append(res_root)

    return roots
