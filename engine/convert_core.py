# convert_core.py
from __future__ import annotations

from pathlib import Path
import json
from typing import Any
import re
import shutil
import uuid
import xml.etree.ElementTree as ET

IMSCP_V1P1 = "http://www.imsglobal.org/xsd/imsccv1p1/imscp_v1p1"
import os
import time
import sys

from .io_zip import unzip_to_dir, zip_dir

from .cartridge_reader import read_cartridge, CartridgeModel


WEEK_PLAIN = re.compile(r"^\s*week\s*(\d+)\s*$", re.IGNORECASE)
WEEK_LABELED = re.compile(r"^\s*week\s*(\d+)\s*:\s*(.+)$", re.IGNORECASE)
# Match "Week 2", "Week 2: ...", "Week 2 - ...", and also "Week 2 Discussion ..."
WEEK_HEAD = re.compile(r"^\s*week\s*(\d+)\b", re.IGNORECASE)


# ----------------------------
# Shared schema constants
# ----------------------------
# Import stable, shared names from a dedicated module so UI imports do not
# break when conversion logic is refactored.
from .schema_constants import COURSE_OVERVIEW_BUCKETS, WEEK_BUCKETS


def load_overrides_json(path: Path) -> dict[str, dict[str, Any]]:
    """
    Expected format:
      {
        "LMS_RESOURCE_ID": {"week": 3, "section": "Assignments"},
        "LMS_RESOURCE_ID2": {"week": null, "section": "Pages"}
      }
    """
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for k, v in data.items():
        if isinstance(k, str) and isinstance(v, dict):
            out[k] = v
    return out


def _is_frozen() -> bool:
    return bool(getattr(os.sys, "frozen", False))


def _app_base_dir() -> Path:
    # If bundled (PyInstaller), sys.executable is the .exe path
    if _is_frozen():
        return Path(os.sys.executable).resolve().parent
    # Dev: engine/convert_core.py -> project root is parents[1]
    return Path(__file__).resolve().parents[1]


def _ppc_app_data_dir(app_name: str = "PPC Converter") -> Path:
    """Per-user writable data directory (cross-platform).

    Windows: %APPDATA%/<app_name>
    macOS: ~/Library/Application Support/<app_name>
    Linux: $XDG_DATA_HOME/<app_name> or ~/.local/share/<app_name>
    """
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))

    p = base / app_name
    p.mkdir(parents=True, exist_ok=True)
    return p


def _factory_populi_template_path() -> Path:
    """Locate the shipped factory Populi template.

    We try a few locations so dev + bundled layouts both work:
      - <base>/assets/templates/populi_default.imscc
      - <base>/app/templates/populi_default.imscc  (legacy)
    """
    base = _app_base_dir()
    candidates = [
        base / "assets" / "templates" / "populi_default.imscc",
        base / "app" / "templates" / "populi_default.imscc",
    ]
    for c in candidates:
        if c.is_file():
            return c
    # Fall back to first candidate (useful for error messages)
    return candidates[0]


def _stored_populi_template_path() -> Path:
    """Path to the user-writable stored default template."""
    return _ppc_app_data_dir() / "templates" / "default.imscc"


def ensure_stored_default_template() -> Path:
    """Ensure there is a stored default template in App Data.

    If missing, copy the shipped factory template into place.
    """
    dst = _stored_populi_template_path()
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_file():
        return dst

    src = _factory_populi_template_path()
    if not src.is_file():
        raise FileNotFoundError(
            "Missing factory Populi template. Expected at: " + str(src)
        )
    shutil.copy2(src, dst)
    return dst


def default_populi_template_path() -> Path:
    """Return the default Populi template used by the converter.

    This is the stored (App Data) default. It is created on first run by
    copying the shipped factory template.
    """
    try:
        return ensure_stored_default_template()
    except Exception:
        # If something goes wrong, fall back to the factory path.
        return _factory_populi_template_path()


def _ppc_work_root() -> Path:
    """
    Per-user writable work root:
      <app data>/work
    """
    p = _ppc_app_data_dir() / "work"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _new_work_dir(prefix: str = "lms2pop_") -> Path:
    work_root = _ppc_work_root()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    token = uuid.uuid4().hex[:8]
    p = work_root / f"{prefix}{stamp}_{token}"
    p.mkdir(parents=True, exist_ok=False)
    return p


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _is_item(el: ET.Element) -> bool:
    return _local(el.tag) == "item"


def _item_children(el: ET.Element) -> list[ET.Element]:
    return [c for c in list(el) if _is_item(c)]


def _walk_items(node: ET.Element) -> list[ET.Element]:
    """All descendant <item> elements under node (not including node itself)."""
    out: list[ET.Element] = []

    def rec(parent: ET.Element) -> None:
        for c in _item_children(parent):
            out.append(c)
            rec(c)

    rec(node)
    return out


def _title_text(item_el: ET.Element) -> str:
    t = item_el.find("{*}title")
    return (t.text or "").strip() if t is not None else ""


def _find_default_org(root: ET.Element) -> ET.Element:
    orgs = root.find(".//{*}organizations")
    if orgs is None:
        raise ValueError("Manifest missing <organizations>")

    default_id = (orgs.attrib.get("default") or "").strip()
    if default_id:
        for o in orgs.findall("{*}organization"):
            if (o.attrib.get("identifier") or "").strip() == default_id:
                return o

    org = orgs.find("{*}organization")
    if org is None:
        raise ValueError("Manifest has no <organization>")
    return org


def _iterparse_namespaces(xml_path: Path) -> dict[str, str]:
    ns: dict[str, str] = {}
    for _event, data in ET.iterparse(str(xml_path), events=("start-ns",)):
        prefix, uri = data
        ns.setdefault(prefix or "", uri)
    return ns


def _register_namespaces(ns: dict[str, str]) -> None:
    """Register namespaces safely.

    ElementTree reserves prefixes like "ns0", "ns1", ... for internal use and will
    raise ValueError if you attempt to register them. Some manifests (or upstream
    tooling) may include these prefixes, so we skip them.
    """
    if "" in ns:
        ET.register_namespace("", ns[""])
    for prefix, uri in ns.items():
        if prefix == "":
            continue
        # Skip reserved/internal prefixes and other unsafe values
        if prefix.lower() == "xml":
            continue
        if prefix.startswith("ns") and prefix[2:].isdigit():
            continue
        ET.register_namespace(prefix, uri)


def _resource_map(root: ET.Element) -> dict[str, ET.Element]:
    res_el = root.find(".//{*}resources")
    if res_el is None:
        raise ValueError("Manifest missing <resources>")
    out: dict[str, ET.Element] = {}
    for r in res_el.findall("{*}resource"):
        rid = (r.attrib.get("identifier") or "").strip()
        if rid:
            out[rid] = r
    return out


def _resources_el(root: ET.Element) -> ET.Element:
    res_el = root.find(".//{*}resources")
    if res_el is None:
        raise ValueError("Manifest missing <resources>")
    return res_el


def _copy_bb_resource_files(
    lms_dir: Path,
    lms_res_el: ET.Element,
    out_dir: Path,
    *,
    logger=print,
) -> list[str]:
    """
    Copy all files referenced by <file href="..."> in a LMS resource into out_dir.
    Returns list of hrefs copied (relative).
    """
    copied: list[str] = []

    for f in lms_res_el.findall("{*}file"):
        href = (f.attrib.get("href") or "").strip()
        if not href:
            continue
        src = lms_dir / href
        if not src.is_file():
            continue
        dst = out_dir / href
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied.append(href)

    rhref = (lms_res_el.attrib.get("href") or "").strip()
    if rhref:
        src = lms_dir / rhref
        if src.is_file():
            dst = out_dir / rhref
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(rhref)

    if copied:
        logger(f"Copied {len(copied)} file(s) for LMS resource {lms_res_el.attrib.get('identifier','')}")
    return sorted(set(copied))


def _copy_bb_common_payloads(
    lms_dir: Path,
    out_dir: Path,
    *,
    logger=print,
) -> None:
    """
    LMS exports commonly place attachments and embedded assets under:
      - read_only/...
      - web_content000xx/...
      - question_bank000xx/...

    These are not always fully referenced by <resource><file href="...">, so a
    best-effort copy improves parity and prevents missing attachments.
    """
    # read_only is the big one (embedded files, assessment assets, etc.)
    read_only = lms_dir / "read_only"
    if read_only.is_dir():
        shutil.copytree(read_only, out_dir / "read_only", dirs_exist_ok=True)
        logger("Copied LMS payload folder: read_only/")

    # Ultra document bodies and related content
    for p in sorted(lms_dir.glob("web_content*")):
        if p.is_dir():
            shutil.copytree(p, out_dir / p.name, dirs_exist_ok=True)
            logger(f"Copied LMS payload folder: {p.name}/")
        elif p.is_file():
            dst = out_dir / p.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst)
            logger(f"Copied LMS payload file: {p.name}")

    # Question banks. These may be removed from the output manifest later,
    # but copying here preserves parity for debugging.
    for p in sorted(lms_dir.glob("question_bank*")):
        if p.is_dir():
            shutil.copytree(p, out_dir / p.name, dirs_exist_ok=True)
            logger(f"Copied LMS payload folder: {p.name}/")
        elif p.is_file():
            dst = out_dir / p.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst)
            logger(f"Copied LMS payload file: {p.name}")


def _new_id(prefix: str) -> str:
    return f"{prefix}{uuid.uuid4().hex[:10]}"


def _clone_resource_with_new_id(lms_res: ET.Element, new_id: str) -> ET.Element:
    new_res = ET.Element(lms_res.tag, attrib=dict(lms_res.attrib))
    new_res.attrib["identifier"] = new_id
    for child in list(lms_res):
        new_res.append(child)
    return new_res


def _bb_section_root(lms_org: ET.Element, title: str) -> ET.Element | None:
    for it in lms_org.iter():
        if _is_item(it) and _title_text(it) == title:
            return it
    return None


def _find_bb_weeks(lms_root_item: ET.Element) -> dict[int, ET.Element]:
    weeks: dict[int, ET.Element] = {}
    for it in _item_children(lms_root_item):
        t = _title_text(it)
        m = WEEK_PLAIN.match(t)
        if m:
            weeks[int(m.group(1))] = it
    return weeks


def _ensure_week_structure(pop_week_item: ET.Element) -> dict[str, ET.Element]:
    # Populi-style week folders.
    # NOTE: These are structural buckets only. They may be empty unless resources
    # are auto-matched or the user manually reassigns content pre-conversion.
    desired = [
        "Overview",
        "Lecture",
        "Lecture Resources",
        "Discussions",
        "Assignments",
        "Files",
        "Summary",
    ]
    existing = {_title_text(c): c for c in _item_children(pop_week_item)}

    out: dict[str, ET.Element] = {}
    for name in desired:
        if name in existing:
            out[name] = existing[name]
            continue
        # IMPORTANT: Create organization items in the IMSCP namespace.
        # If we create non-namespaced <item>/<title> children under a namespaced
        # manifest, ElementTree serializes mixed namespaces (ns0 prefixes) and
        # Populi can reject the cartridge.
        new_item = ET.SubElement(pop_week_item, f"{{{IMSCP_V1P1}}}item", attrib={"identifier": _new_id("itm")})
        t = ET.SubElement(new_item, f"{{{IMSCP_V1P1}}}title")
        t.text = name
        out[name] = new_item
    return out


def _ensure_course_overview_structure(pop_course_overview_item: ET.Element) -> dict[str, ET.Element]:
    desired = ["Pages", "Assignments", "Discussions", "Files"]
    existing = {_title_text(c): c for c in _item_children(pop_course_overview_item)}

    out: dict[str, ET.Element] = {}
    for name in desired:
        if name in existing:
            out[name] = existing[name]
            continue
        # Keep Course Overview subfolders in the IMSCP namespace for the same
        # reason as week subfolders.
        new_item = ET.SubElement(pop_course_overview_item, f"{{{IMSCP_V1P1}}}item", attrib={"identifier": _new_id("itm")})
        t = ET.SubElement(new_item, f"{{{IMSCP_V1P1}}}title")
        t.text = name
        out[name] = new_item
    return out


def _pop_map_child_items_by_title(parent_item: ET.Element) -> dict[str, ET.Element]:
    """Return direct child IMSCP <item> elements keyed by normalized <title> text."""
    out: dict[str, ET.Element] = {}
    for ch in _item_children(parent_item):
        t = _title_text(ch)
        if not t:
            continue
        key = " ".join(t.split()).strip()
        out[key] = ch
    return out


def _pop_clear_direct_items(parent_item: ET.Element) -> None:
    """Remove all direct child <item> elements from parent_item."""
    for ch in list(parent_item):
        if _is_item(ch):
            parent_item.remove(ch)


def _pop_find_week_items(pop_org: ET.Element) -> dict[int, ET.Element]:
    weeks: dict[int, ET.Element] = {}
    for it in pop_org.iter():
        if not _is_item(it):
            continue
        t = _title_text(it)
        m = WEEK_HEAD.match(t)
        if m:
            weeks[int(m.group(1))] = it
    return weeks


def _pop_find_course_overview(pop_org: ET.Element) -> ET.Element | None:
    # Be tolerant of minor template variations (case, punctuation, extra spacing).
    # Populi templates typically contain a top-level "Course Overview" item.
    for it in pop_org.iter():
        if not _is_item(it):
            continue
        title = _title_text(it)
        if not title:
            continue
        tnorm = " ".join(title.split()).strip().lower()
        if tnorm == "course overview" or tnorm.endswith("course overview") or "course overview" in tnorm:
            return it
    return None


def _classify_bb_resource(lms_res: ET.Element) -> str:
    """
    Return one of: page, file, discussion, assessment, question_bank, non_course, unknown
    """
    rtype = (lms_res.attrib.get("type") or "").strip().lower()
    href = (lms_res.attrib.get("href") or "").strip().lower()
    files = [(f.attrib.get("href") or "").strip().lower() for f in lms_res.findall("{*}file")]

    # Non-course data (rosters, enrollments, grades, etc.)
    # Labeling-only. Conversion logic remains the same.
    if any(k in rtype for k in (
        "membership",
        "enrollment",
        "enrolment",
        "user",
        "users",
        "roster",
        "grade",
        "gradebook",
        "attempt",
        "result",
        "outcome",
        "analytics",
        "log",
        "audit",
    )):
        return "non_course"
    if any(k in href for k in ("users/", "roster/", "grade", "gradebook")):
        return "non_course"

    if "imsdt_xml" in rtype:
        return "discussion"
    if "assessment" in rtype:
        return "assessment"
    if "question-bank" in rtype:
        return "question_bank"
    if "webcontent" in rtype:
        all_paths = [href] + files
        if any(p.endswith((".html", ".htm", ".xhtml")) for p in all_paths if p):
            return "page"
        return "file"
    return "unknown"


def _append_item(parent: ET.Element, title: str, identifierref: str) -> ET.Element:
    it = ET.SubElement(parent, f"{{{IMSCP_V1P1}}}item", attrib={"identifier": _new_id("itm"), "identifierref": identifierref})
    t = ET.SubElement(it, f"{{{IMSCP_V1P1}}}title")
    t.text = title
    return it




def _normalize_discussion_xml_to_populi_style(src_xml_bytes: bytes) -> bytes:
    """Normalize an imsdt_xmlv1p1 discussion topic XML to match the Populi template style.

    Populi templates use the imsdt_v1p1 namespace as the default namespace (no prefix)
    and generally expect texttype="text/html".
    """
    try:
        root = ET.fromstring(src_xml_bytes)
    except Exception:
        # If it can't be parsed, return original bytes unchanged.
        return src_xml_bytes

    # Locate title/text regardless of prefix/default namespace.
    def _find_first(tag_local: str):
        for el in root.iter():
            if el.tag.endswith('}' + tag_local) or el.tag == tag_local:
                return el
        return None

    title_el = _find_first("title")
    text_el = _find_first("text")

    title = (title_el.text or "").strip() if title_el is not None else ""
    body = (text_el.text or "") if text_el is not None else ""

    # Build template-style XML (default namespace, html texttype)
    NS_DT = "http://www.imsglobal.org/xsd/imsccv1p1/imsdt_v1p1"
    NS_XSI = "http://www.w3.org/2001/XMLSchema-instance"

    topic = ET.Element(
        "topic",
        {
            "xmlns": NS_DT,
            f"{{{NS_XSI}}}schemaLocation": (
                f"{NS_DT} http://www.imsglobal.org/profile/cc/ccv1p1/ccv1p1_imsdt_v1p1.xsd"
            ),
        },
    )
    t_el = ET.SubElement(topic, "title")
    t_el.text = title

    txt_el = ET.SubElement(topic, "text", {"texttype": "text/html"})
    # If original had plain text, keep it as content. If empty, leave empty.
    if body.strip():
        txt_el.text = body

    out = ET.tostring(topic, encoding="utf-8", xml_declaration=True)
    return out


def _rewrite_discussion_resources_to_populi_layout(out_root: ET.Element, out_dir: Path, logger=print) -> None:
    """Move imsdt resources to /discussions and strip resource-level href to match Populi templates."""
    resources_el = _resources_el(out_root)
    discussions_dir = out_dir / "discussions"
    discussions_dir.mkdir(parents=True, exist_ok=True)

    for res in resources_el.findall("{*}resource"):
        rtype = (res.attrib.get("type") or "").strip()
        if rtype != "imsdt_xmlv1p1":
            continue

        rid = (res.attrib.get("identifier") or "").strip()
        if not rid:
            continue

        # Determine the source file href
        file_els = res.findall("{*}file")
        if not file_els:
            continue
        src_href = (file_els[0].attrib.get("href") or "").strip()
        if not src_href:
            continue

        src_path = out_dir / src_href
        if not src_path.exists():
            continue

        # Normalize XML to Populi template style
        try:
            normalized = _normalize_discussion_xml_to_populi_style(src_path.read_bytes())
        except Exception:
            normalized = src_path.read_bytes()

        new_rel = Path("discussions") / f"{rid}.xml"
        new_path = out_dir / new_rel
        new_path.parent.mkdir(parents=True, exist_ok=True)
        new_path.write_bytes(normalized)

        # Update resource: remove href attr, point <file> to discussions/<rid>.xml
        if "href" in res.attrib:
            del res.attrib["href"]
        for f in list(res.findall("{*}file")):
            res.remove(f)
        f_el = ET.SubElement(res, "file")
        f_el.attrib["href"] = str(new_rel).replace('\\', '/')


def convert_lmsraw_with_poptem(
    *,
    lms_imscc: Path,
    pop_template_imscc: Path,
    out_imscc: Path,
    overrides: dict[str, dict[str, object]] | None = None,
    logger=print,
) -> CartridgeModel:
    overrides = overrides or {}
    out_imscc = out_imscc.resolve()

    def override_dest(lms_rid: str) -> tuple[int | None, str] | None:
        ov = overrides.get(lms_rid)
        if not ov:
            return None
        week = ov.get("week")
        section = ov.get("section")

        if not isinstance(section, str) or not section.strip():
            return None
        section = section.strip()

        if week is None:
            return (None, section)
        if isinstance(week, int):
            return (week, section)
        return None

    # PPC portable sandbox work dir
    work_dir = _new_work_dir(prefix="lms2pop_")
    lms_dir = work_dir / "lms"
    pop_dir = work_dir / "pop"
    out_dir = work_dir / "out"

    success = False
    try:
        logger(f"Unzipping LMS: {lms_imscc}")
        unzip_to_dir(lms_imscc, lms_dir)

        logger(f"Unzipping Pop template: {pop_template_imscc}")
        unzip_to_dir(pop_template_imscc, pop_dir)

        # Build output from template manifest STRUCTURE only (schema-driven).
        # We do NOT copy template files/resources into the output.
        pop_manifest = pop_dir / "imsmanifest.xml"
        if not pop_manifest.is_file():
            raise FileNotFoundError("Pop template missing imsmanifest.xml")

        # Register namespaces from the Populi template BEFORE writing any XML.
        # This prevents ElementTree from emitting reserved 'ns0' prefixes that Populi may reject.
        ns_all = _iterparse_namespaces(pop_manifest)
        _register_namespaces(ns_all)

        # Ensure output directory exists and is empty
        if out_dir.exists():
            shutil.rmtree(out_dir, ignore_errors=True)
        out_dir.mkdir(parents=True, exist_ok=True)

        # Copy ALL LMS files into out_dir (excluding the LMS imsmanifest.xml).
        # The output manifest will reference every file (claimed or unclaimed).
        for src in lms_dir.rglob("*"):
            if not src.is_file():
                continue
            if src.name.lower() == "imsmanifest.xml":
                continue
            rel = src.relative_to(lms_dir)
            dst = out_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

        # Create a fresh output imsmanifest.xml using the template's organization structure,
        # but with EMPTY <resources> and no template identifierref links.
        out_manifest = out_dir / "imsmanifest.xml"
        tmp_tree = ET.parse(pop_manifest)
        tmp_root = tmp_tree.getroot()

        tmp_resources_el = _resources_el(tmp_root)

        # Snapshot template resource types (used to decide what "matches the template").
        template_types: set[str] = set()
        for res in tmp_resources_el.findall("{*}resource"):
            rtype = (res.attrib.get("type") or "").strip()
            if rtype:
                template_types.add(rtype)

        # Choose a safe fallback type for unclaimed file-only resources.
        fallback_type = "webcontent"
        for _tt in template_types:
            if _tt.strip().lower() == "webcontent":
                fallback_type = _tt
                break
        if not template_types:
            fallback_type = "webcontent"
        elif fallback_type == "webcontent" and template_types:
            # If template does not explicitly use "webcontent", fall back to any template type.
            fallback_type = next(iter(template_types))

        # Remove all template <resource> entries
        for child in list(tmp_resources_el):
            tmp_resources_el.remove(child)

        # IMPORTANT:
        # Do NOT blanket-strip identifierref from the template organization skeleton.
        # The Populi templates use a specific folder-and-leaf pattern:
        #   Week N -> (Overview/Lecture Resources/Discussions/Assignments/Summary) buckets -> leaf items (identifierref)
        #   Start Here: Course Overview -> (Intro/Meet/Guide/Introduce ...) sections -> leaf items (identifierref)
        #
        # If we remove identifierrefs wholesale, we then have to recreate the entire schema.
        # Instead, we preserve the template schema and only clear the leaf items in the
        # buckets/sections that we repopulate below.

        # Keep the modified template tree in-memory as the output manifest tree.
        # (We write it to disk once at the end, after all edits.)
        lms_manifest = lms_dir / "imsmanifest.xml"

        if not lms_manifest.is_file():
            raise FileNotFoundError("LMS cartridge missing imsmanifest.xml")

        lms_tree = ET.parse(lms_manifest)
        lms_root = lms_tree.getroot()
        lms_org = _find_default_org(lms_root)
        lms_res_by_id = _resource_map(lms_root)

        out_tree = tmp_tree
        out_root = tmp_root
        out_org = _find_default_org(out_root)
        out_resources_el = _resources_el(out_root)

        lms_root_item = _bb_section_root(lms_org, "ROOT")
        lms_interactive_item = _bb_section_root(lms_org, "INTERACTIVE")

        if lms_root_item is None:
            raise ValueError("Could not find LMS ROOT section in organization")
        if lms_interactive_item is None:
            logger("Warning: Could not find LMS INTERACTIVE section (discussions might be missed)")

        pop_weeks = _pop_find_week_items(out_org)
        pop_course_overview = _pop_find_course_overview(out_org)
        if pop_course_overview is None:
            raise ValueError("Pop template missing 'Course Overview' item")

        # Map template Course Overview sections (e.g., "Introduction", "Meet Your Instructor", etc.)
        # and clear their existing leaf items so we can repopulate without changing the schema.
        pop_co_sections = _pop_map_child_items_by_title(pop_course_overview)
        for _sec_el in pop_co_sections.values():
            _pop_clear_direct_items(_sec_el)

        # Map week bucket containers ("Overview", "Lecture Resources", "Discussions", "Assignments", "Summary", ...)
        # and clear their existing leaf items.
        pop_week_buckets: dict[int, dict[str, ET.Element]] = {}
        for _wk, pop_week_item in pop_weeks.items():
            buckets = _pop_map_child_items_by_title(pop_week_item)
            pop_week_buckets[_wk] = buckets
            for _b_el in buckets.values():
                _pop_clear_direct_items(_b_el)

        lms_weeks = _find_bb_weeks(lms_root_item)

        # --- Populi-style resource generation ---------------------------------
        # We generate Populi-compatible resource identifiers and write files into
        # the same /html, /files, /discussions, /exams layout used by the templates.

        id_seq = {
            "lps": 1000,
            "file": 1000,
            "r": 1000,
        }

        lms_to_out_id: dict[str, str] = {}

        def _next_lps_id() -> tuple[str, str]:
            id_seq["lps"] += 1
            base = f"I_LPS{id_seq['lps']}"
            return f"{base}_R", f"html/{base}.html"

        def _next_file_id() -> str:
            id_seq["file"] += 1
            return f"I_f{id_seq['file']}"

        def _next_r_id(suffix: str) -> tuple[str, str]:
            id_seq["r"] += 1
            rid = f"R_{id_seq['r']}_{suffix}"
            # discussion/assessment files omit the suffix in the filename in the templates
            base = f"R_{id_seq['r']}"
            if suffix == "DT":
                return rid, f"discussions/{base}.xml"
            return rid, f"exams/{base}.xml"

        def _ensure_dir_for(rel_href: str) -> None:
            (out_dir / Path(rel_href)).parent.mkdir(parents=True, exist_ok=True)

        def _read_first_resource_file(lms_res: ET.Element) -> bytes | None:
            for f in lms_res.findall("{*}file"):
                href = (f.attrib.get("href") or "").strip()
                if not href:
                    continue
                p = lms_dir / href
                if p.is_file():
                    return p.read_bytes()
            href = (lms_res.attrib.get("href") or "").strip()
            if href:
                p = lms_dir / href
                if p.is_file():
                    return p.read_bytes()
            return None

        def _read_first_html_file(lms_res: ET.Element) -> bytes | None:
            # Prefer an explicit HTML/HTM file under <file>, fall back to <resource href>.
            candidates: list[str] = []
            for f in lms_res.findall("{*}file"):
                href = (f.attrib.get("href") or "").strip()
                if href:
                    candidates.append(href)
            rhref = (lms_res.attrib.get("href") or "").strip()
            if rhref:
                candidates.append(rhref)
            for href in candidates:
                hl = href.lower()
                if hl.endswith((".html", ".htm", ".xhtml")):
                    p = lms_dir / href
                    if p.is_file():
                        return p.read_bytes()
            return None

        def _copy_file_to_files_folder(lms_res: ET.Element) -> str | None:
            # Choose the first non-HTML file in the resource and copy it into /files.
            # If none exists, fall back to any file.
            files: list[str] = []
            for f in lms_res.findall("{*}file"):
                href = (f.attrib.get("href") or "").strip()
                if href:
                    files.append(href)
            if not files:
                rhref = (lms_res.attrib.get("href") or "").strip()
                if rhref:
                    files.append(rhref)
            if not files:
                return None

            chosen = None
            for href in files:
                hl = href.lower()
                if not hl.endswith((".html", ".htm", ".xhtml")):
                    chosen = href
                    break
            if chosen is None:
                chosen = files[0]

            src = lms_dir / chosen
            if not src.is_file():
                return None

            name = src.name
            dst_rel = Path("files") / name
            dst = out_dir / dst_rel
            dst.parent.mkdir(parents=True, exist_ok=True)

            # Avoid collisions by prefixing with an incrementing counter.
            if dst.exists():
                stem = dst.stem
                suf = dst.suffix
                i = 2
                while True:
                    alt = out_dir / "files" / f"{stem}_{i}{suf}"
                    if not alt.exists():
                        dst = alt
                        dst_rel = Path("files") / alt.name
                        break
                    i += 1

            shutil.copy2(src, dst)
            return str(dst_rel).replace("\\", "/")

        def ensure_out_resource(lms_rid: str) -> str:
            if lms_rid in lms_to_out_id:
                return lms_to_out_id[lms_rid]

            lms_res = lms_res_by_id.get(lms_rid)
            if lms_res is None:
                raise KeyError(f"LMS resource not found: {lms_rid}")

            kind = _classify_bb_resource(lms_res)

            if kind == "discussion":
                rid, rel = _next_r_id("DT")
                payload = _read_first_resource_file(lms_res) or b""
                try:
                    payload = _normalize_discussion_xml_to_populi_style(payload)
                except Exception:
                    pass
                _ensure_dir_for(rel)
                (out_dir / rel).write_bytes(payload)

                res_el = ET.SubElement(out_resources_el, f"{{{IMSCP_V1P1}}}resource", attrib={
                    "identifier": rid,
                    "type": "imsdt_xmlv1p1",
                })
                f_el = ET.SubElement(res_el, f"{{{IMSCP_V1P1}}}file")
                f_el.attrib["href"] = rel

                lms_to_out_id[lms_rid] = rid
                return rid

            if kind == "assessment":
                rid, rel = _next_r_id("A")
                payload = _read_first_resource_file(lms_res) or b""
                _ensure_dir_for(rel)
                (out_dir / rel).write_bytes(payload)

                res_el = ET.SubElement(out_resources_el, f"{{{IMSCP_V1P1}}}resource", attrib={
                    "identifier": rid,
                    "type": "imsqti_xmlv1p2/imscc_xmlv1p1/assessment",
                })
                f_el = ET.SubElement(res_el, f"{{{IMSCP_V1P1}}}file")
                f_el.attrib["href"] = rel

                lms_to_out_id[lms_rid] = rid
                return rid

            if kind == "page":
                rid, rel = _next_lps_id()
                payload = _read_first_html_file(lms_res) or b""
                _ensure_dir_for(rel)
                (out_dir / rel).write_bytes(payload)

                res_el = ET.SubElement(out_resources_el, f"{{{IMSCP_V1P1}}}resource", attrib={
                    "identifier": rid,
                    "type": "webcontent",
                })
                f_el = ET.SubElement(res_el, f"{{{IMSCP_V1P1}}}file")
                f_el.attrib["href"] = rel

                lms_to_out_id[lms_rid] = rid
                return rid

            # Default: treat as a file-only webcontent resource
            rid = _next_file_id()
            rel = _copy_file_to_files_folder(lms_res)
            if rel is None:
                # Fallback to an empty webcontent resource (should be rare)
                rel = f"files/{rid}.bin"
                _ensure_dir_for(rel)
                (out_dir / rel).write_bytes(b"")

            res_el = ET.SubElement(out_resources_el, f"{{{IMSCP_V1P1}}}resource", attrib={
                "identifier": rid,
                "type": "webcontent",
            })
            f_el = ET.SubElement(res_el, f"{{{IMSCP_V1P1}}}file")
            f_el.attrib["href"] = rel

            lms_to_out_id[lms_rid] = rid
            return rid

        # --- Placement helpers ----------------------------------------------

        def _extract_week_from_title(title: str) -> int | None:
            m = WEEK_HEAD.match(title or "")
            if not m:
                return None
            try:
                n = int(m.group(1))
            except Exception:
                return None
            return n if n > 0 else None

        def _is_course_overview_relevant(title: str, kind: str) -> bool:
            """Heuristic: only a small subset of Start Here items belong in Course Overview."""
            low = (title or "").strip().lower()
            if not low:
                return False
            # If it looks like week content, do not treat as course overview.
            if WEEK_HEAD.match(low):
                return False
            # Common course-overview keywords
            co_keywords = (
                "start here", "welcome", "orientation", "getting started",
                "course guide", "online course", "syllabus", "schedule",
                "policies", "netiquette", "course expectations",
                "introduce yourself", "icebreaker", "introduction discussion",
                "meet your instructor", "instructor", "contact", "office hours",
                "bio", "about me", "about your instructor"
            )
            if any(k in low for k in co_keywords):
                return True
            # Discussions/assessments can belong in Course Overview if explicitly intro/guide related
            if kind in ("discussion", "assessment") and any(k in low for k in ("introduce", "icebreaker", "syllabus", "course guide", "orientation")):
                return True
            # File-only items are rarely course overview unless clearly guide/syllabus/instructor
            if kind == "file" and any(k in low for k in ("syllabus", "course guide", "netiquette", "instructor", "contact")):
                return True
            return False

        def _fallback_co_section(title: str, kind: str) -> ET.Element:
            # Keyword routing into template Course Overview sections when possible.
            low = title.lower()
            for key in pop_co_sections.keys():
                kl = key.lower()
                if "meet" in low and "instructor" in low and "meet" in kl:
                    return pop_co_sections[key]
                if "introduce" in low and "yourself" in low and "introduce" in kl:
                    return pop_co_sections[key]
                if any(k in low for k in ("syllabus", "course guide", "online course")) and ("guide" in kl or "course" in kl):
                    return pop_co_sections[key]
            # Default to the first section
            return next(iter(pop_co_sections.values()))

        def place_with_override_or_fallback(
            *,
            lms_rid: str,
            title: str,
            out_id: str,
            fallback_week: int | None,
            fallback_section: str,
        ) -> None:
            dest = override_dest(lms_rid)
            if dest is not None:
                wk, sec = dest
                if wk is None:
                    target = pop_co_sections.get(sec) or next(iter(pop_co_sections.values()))
                    _append_item(target, title, out_id)
                else:
                    buckets = pop_week_buckets.get(wk)
                    if buckets is not None:
                        target = buckets.get(sec) or buckets.get("Lecture Resources") or next(iter(buckets.values()))
                        _append_item(target, title, out_id)
                    else:
                        target = next(iter(pop_co_sections.values()))
                        _append_item(target, title, out_id)
                return

            if fallback_week is None:
                # Route course-level items into a best-fit Course Overview section.
                kind = _classify_bb_resource(lms_res_by_id[lms_rid])
                target = _fallback_co_section(title, kind)
                _append_item(target, title, out_id)
                return

            buckets = pop_week_buckets.get(fallback_week)
            if buckets is None:
                target = next(iter(pop_co_sections.values()))
                _append_item(target, title, out_id)
                return
            target = buckets.get(fallback_section) or buckets.get("Lecture Resources") or next(iter(buckets.values()))
            _append_item(target, title, out_id)

        # 1) Course Overview
        start_here = None
        for it in _item_children(lms_root_item):
            if _title_text(it).strip().lower() == "start here: course overview":
                start_here = it
                break

        if start_here is not None:

            def ingest_bb_subtree_into_course_overview(node: ET.Element) -> None:
                for child in _item_children(node):
                    t = _title_text(child)
                    idref = (child.attrib.get("identifierref") or "").strip()

                    if idref and idref in lms_res_by_id:
                        # Always include the resource in the manifest so it appears in Course Files,
                        # but only *link* it into Course Overview if it is truly overview-level.
                        out_id = ensure_out_resource(idref)
                        kind = _classify_bb_resource(lms_res_by_id[idref])

                        # If the title indicates a specific week, route it into that week instead of Course Overview.
                        wk_guess = _extract_week_from_title(t)
                        if wk_guess is not None and wk_guess in pop_week_buckets:
                            place_with_override_or_fallback(
                                lms_rid=idref,
                                title=t,
                                out_id=out_id,
                                fallback_week=wk_guess,
                                fallback_section="Lecture Resources",
                            )
                        else:
                            if _is_course_overview_relevant(t, kind):
                                # Route course-level items into a best-fit Course Overview section.
                                place_with_override_or_fallback(
                                    lms_rid=idref,
                                    title=t,
                                    out_id=out_id,
                                    fallback_week=None,
                                    fallback_section="Pages",
                                )

                    ingest_bb_subtree_into_course_overview(child)

            ingest_bb_subtree_into_course_overview(start_here)
        else:
            logger("Warning: LMS 'Start Here: Course Overview' not found")

        # 2) Weeks content
        for wk_num, lms_week_item in sorted(lms_weeks.items()):
            pop_week = pop_weeks.get(wk_num)
            if pop_week is None:
                logger(f"Warning: Pop template has no Week {wk_num} container; skipping")
                continue

            for lms_child in _item_children(lms_week_item):
                t = _title_text(lms_child)
                idref = (lms_child.attrib.get("identifierref") or "").strip()

                # Week buckets like "Week 1 Overview" often have no identifierref but contain leaf resources.
                if not idref:
                    tl = t.lower()
                    if "overview" in tl:
                        fb_section = "Overview"
                        fb_title = "Content"
                    elif "summary" in tl:
                        fb_section = "Summary"
                        fb_title = t.replace(f"Week {wk_num} ", "").strip() or t
                    else:
                        continue

                    for leaf in _walk_items(lms_child):
                        lidref = (leaf.attrib.get("identifierref") or "").strip()
                        if not lidref or lidref not in lms_res_by_id:
                            continue
                        out_id = ensure_out_resource(lidref)
                        place_with_override_or_fallback(
                            lms_rid=lidref,
                            title=fb_title,
                            out_id=out_id,
                            fallback_week=wk_num,
                            fallback_section=fb_section,
                        )
                    continue

                if idref not in lms_res_by_id:
                    continue

                out_id = ensure_out_resource(idref)
                kind = _classify_bb_resource(lms_res_by_id[idref])

                tl = t.lower()
                if "overview" in tl:
                    fb_section = "Overview"
                    fb_title = t.replace(f"Week {wk_num} ", "").strip() or t
                elif "summary" in tl:
                    fb_section = "Summary"
                    fb_title = t.replace(f"Week {wk_num} ", "").strip() or t
                else:
                    fb_title = t
                    if kind == "assessment":
                        fb_section = "Assignments"
                    elif kind == "file":
                        fb_section = "Lecture Resources"
                    else:
                        fb_section = "Lecture Resources"

                place_with_override_or_fallback(
                    lms_rid=idref,
                    title=fb_title,
                    out_id=out_id,
                    fallback_week=wk_num,
                    fallback_section=fb_section,
                )

        # 3) Discussions and other interactive items (recursive)
        if lms_interactive_item is not None:
            for node in _walk_items(lms_interactive_item):
                dt = _title_text(node)
                didref = (node.attrib.get("identifierref") or "").strip()
                if not didref or didref not in lms_res_by_id:
                    continue

                wk_match: int | None = None
                dl = dt.lower()
                for wk_num in sorted(lms_weeks.keys()):
                    if f"week {wk_num}" in dl:
                        wk_match = wk_num
                        break

                out_id = ensure_out_resource(didref)

                if wk_match is not None:
                    place_with_override_or_fallback(
                        lms_rid=didref,
                        title=dt,
                        out_id=out_id,
                        fallback_week=wk_match,
                        fallback_section="Discussions",
                    )
                else:
                    place_with_override_or_fallback(
                        lms_rid=didref,
                        title=dt,
                        out_id=out_id,
                        fallback_week=None,
                        fallback_section="Discussions",
                    )

        # --- Ensure all LMS resources are represented ----------------------
        # We keep the template organization schema intact (no extra "Unclaimed" tree).
        # Any LMS resources not mapped into the organization are still emitted as
        # Populi-style <resource> entries so they remain available in Course Files.
        for lms_rid in lms_res_by_id.keys():
            if lms_rid in lms_to_out_id:
                continue
            ensure_out_resource(lms_rid)

        # Normalize discussion resources to match Populi template expectations
        _rewrite_discussion_resources_to_populi_layout(out_root, out_dir, logger=logger)

        out_tree.write(out_manifest, encoding="utf-8", xml_declaration=True)
        zip_dir(out_dir, out_imscc)
        logger(f"Wrote: {out_imscc}")

        # Immediately read the output cartridge so caller can remap resources
        out_model = read_cartridge(out_imscc, logger=logger)

        # IMPORTANT:
        # Do NOT delete the conversion work_dir here.
        # The UI may still need access to the unpacked folders (lms/, pop/, out/) for
        # follow-on reads and diagnostics. The UI should call `cleanup_work_dir()` on
        # the returned model once it is finished.
        def _cleanup_work_dir() -> None:
            try:
                shutil.rmtree(work_dir, ignore_errors=True)
            except Exception:
                pass

        # Attach a callable cleanup hook for the UI.
        # (CartridgeModel is a dataclass without slots, so dynamic attrs are OK.)
        setattr(out_model, "work_dir", work_dir)
        setattr(out_model, "cleanup_work_dir", _cleanup_work_dir)

        success = True
        return out_model

    finally:
        # If the conversion failed, we clean up immediately.
        # If it succeeded, the UI will call out_model.cleanup_work_dir() when ready.
        if not success:
            shutil.rmtree(work_dir, ignore_errors=True)