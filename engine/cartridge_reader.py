# engine/cartridge_reader.py
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
import shutil
import tempfile
import zipfile
import re
import xml.etree.ElementTree as ET


Logger = Callable[[str], None]


@dataclass
class ResourceModel:
    identifier: str
    type: str
    href: str
    files: list[str] = field(default_factory=list)


@dataclass
class CartridgeModel:
    imscc_path: Path
    temp_root: Path
    manifest_path: Path
    resources_by_id: dict[str, ResourceModel] = field(default_factory=dict)

    def cleanup(self) -> None:
        try:
            shutil.rmtree(self.temp_root, ignore_errors=True)
        except Exception:
            pass


def _iterparse_namespaces(xml_path: Path) -> dict[str, str]:
    ns: dict[str, str] = {}
    for _event, data in ET.iterparse(str(xml_path), events=("start-ns",)):
        prefix, uri = data
        ns.setdefault(prefix or "", uri)
    return ns


def _register_namespaces(ns: dict[str, str]) -> None:
    """Register XML namespaces safely.

    ElementTree reserves prefixes like 'ns0', 'ns1', etc., and will raise:
      ValueError: Prefix format reserved for internal use

    We skip those reserved prefixes, and also skip 'xml'.
    """
    if "" in ns:
        ET.register_namespace("", ns[""])
    for prefix, uri in ns.items():
        if prefix == "":
            continue
        if prefix == "xml":
            continue
        # ElementTree reserves ns\d+ for internal use (e.g., ns0, ns1, ...).
        if re.fullmatch(r"ns\d+", prefix):
            continue
        ET.register_namespace(prefix, uri)


def _unzip_to_temp_dir(imscc: Path) -> Path:
    temp_root = Path(tempfile.mkdtemp(prefix="ppcs_read_"))
    with zipfile.ZipFile(str(imscc), "r") as zf:
        zf.extractall(str(temp_root))
    return temp_root


def read_cartridge(imscc_path: Path, *, logger: Logger = print) -> CartridgeModel:
    """
    Read an IMSCC (zip) into a temp folder and parse imsmanifest.xml resources.

    Returns CartridgeModel with resources_by_id filled.

    Caller should call model.cleanup() when done.
    """
    imscc_path = Path(imscc_path).resolve()
    if not imscc_path.is_file():
        raise FileNotFoundError(f"IMSCC not found: {imscc_path}")

    temp_root = _unzip_to_temp_dir(imscc_path)
    manifest_path = temp_root / "imsmanifest.xml"
    if not manifest_path.is_file():
        # Some exports may nest it, but for now keep strict:
        raise FileNotFoundError(f"imsmanifest.xml not found at root of cartridge: {imscc_path}")

    ns_all = _iterparse_namespaces(manifest_path)
    _register_namespaces(ns_all)

    tree = ET.parse(str(manifest_path))
    root = tree.getroot()

    res_el = root.find(".//{*}resources")
    if res_el is None:
        raise ValueError("Manifest missing <resources>")

    resources_by_id: dict[str, ResourceModel] = {}

    for r in res_el.findall("{*}resource"):
        rid = (r.attrib.get("identifier") or "").strip()
        if not rid:
            continue

        rtype = (r.attrib.get("type") or "").strip()
        href = (r.attrib.get("href") or "").strip()

        files: list[str] = []
        for f in r.findall("{*}file"):
            fh = (f.attrib.get("href") or "").strip()
            if fh:
                files.append(fh)

        resources_by_id[rid] = ResourceModel(
            identifier=rid,
            type=rtype,
            href=href,
            files=sorted(set(files)),
        )

    logger(f"read_cartridge: {imscc_path.name} resources={len(resources_by_id)}")

    return CartridgeModel(
        imscc_path=imscc_path,
        temp_root=temp_root,
        manifest_path=manifest_path,
        resources_by_id=resources_by_id,
    )
