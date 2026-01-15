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
WEEK_HEAD = re.compile(r"^\s*week\s*(\d+)\b(?:\s*[:\-]\s*(.*))?$", re.IGNORECASE)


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


def _course_overview_label_nodes(pop_course_overview_item: ET.Element) -> dict[str, ET.Element]:
    """Return label nodes that exist directly under Course Overview in the Populi template.

    Populi templates used by PPC place labeled sections (e.g., "Introduction",
    "Meet Your Instructor", etc.) directly under "Course Overview". We should
    not synthesize extra buckets like Pages/Assignments/Discussions/Files here,
    because that diverges from working templates.
    """
    existing = {_title_text(c): c for c in _item_children(pop_course_overview_item)}
    # Filter empty titles
    return {k: v for k, v in existing.items() if k}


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

    def override_dest(lms_rid: str) -> tuple[int | None, str, str | None] | None:
        ov = overrides.get(lms_rid)
        if not ov:
            return None
        week = ov.get("week")
        section = ov.get("section")
        label = ov.get("label")

        # section is required for week moves; for Course Overview we accept either:
        #   section="Course Overview" with label="<label>"
        # or legacy:
        #   section="<label>" (no label field)
        sec = (section.strip() if isinstance(section, str) else "")
        lab = (label.strip() if isinstance(label, str) else "") or None

        if week is None:
            if not sec:
                sec = "Course Overview"
            return (None, sec, lab)

        if isinstance(week, int):
            if not sec:
                return None
            return (week, sec, lab)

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

        # Remove identifierref from all items in the template organization skeleton
        for el in tmp_root.iter():
            if _is_item(el) and "identifierref" in el.attrib:
                del el.attrib["identifierref"]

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

        course_labels = _course_overview_label_nodes(pop_course_overview)

        for _wk, pop_week_item in pop_weeks.items():
            _ensure_week_structure(pop_week_item)

        lms_weeks = _find_bb_weeks(lms_root_item)

        lms_to_out_id: dict[str, str] = {}

        def ensure_out_resource(lms_rid: str) -> str:
            if lms_rid in lms_to_out_id:
                return lms_to_out_id[lms_rid]

            lms_res = lms_res_by_id.get(lms_rid)
            if lms_res is None:
                raise KeyError(f"LMS resource not found: {lms_rid}")

            new_id = _new_id("lmsres_")
            new_res = _clone_resource_with_new_id(lms_res, new_id)
            out_resources_el.append(new_res)

            _copy_bb_resource_files(lms_dir, lms_res, out_dir, logger=logger)

            lms_to_out_id[lms_rid] = new_id
            return new_id

        def place_with_override_or_fallback(
            *,
            lms_rid: str,
            title: str,
            out_id: str,
            fallback_week: int | None,
            fallback_section: str,
            fallback_label: str | None = None,
        ) -> None:
            dest = override_dest(lms_rid)
            if dest is not None:
                wk, sec, lab = dest
                if wk is None:
                    # Course Overview: place under a template label node when possible.
                    label_name = lab or (sec if sec != "Course Overview" else None)
                    target = course_labels.get(label_name or "") if label_name else None
                    if target is None:
                        target = pop_course_overview
                    _append_item(target, title, out_id)
                else:
                    pop_week = pop_weeks.get(wk)
                    if pop_week is not None:
                        wk_sections = _ensure_week_structure(pop_week)
                        target = wk_sections.get(sec) or wk_sections["Lecture Resources"]
                        _append_item(target, title, out_id)
                    else:
                        _append_item(pop_course_overview, title, out_id)
                return

            # No override: use fallback behavior.
            if fallback_week is None:
                # Course Overview: try to place under a label if provided and exists; else under root.
                if fallback_label:
                    target = course_labels.get(fallback_label)
                    if target is not None:
                        _append_item(target, title, out_id)
                        return
                _append_item(pop_course_overview, title, out_id)
            else:
                pop_week = pop_weeks.get(fallback_week)
                if pop_week is not None:
                    wk_sections = _ensure_week_structure(pop_week)
                    target = wk_sections.get(fallback_section) or wk_sections["Lecture Resources"]
                    _append_item(target, title, out_id)
                else:
                    _append_item(pop_course_overview, title, out_id)


        # 1) Course Overview
        start_here = None
        for it in _item_children(lms_root_item):
            if _title_text(it).strip().lower() == "start here: course overview":
                start_here = it
                break

        if start_here is not None:

            def _norm_label(s: str) -> str:
                return " ".join((s or "").strip().lower().split())

            _course_label_norm = {_norm_label(k): k for k in course_labels.keys()}

            def ingest_bb_subtree_into_course_overview(node: ET.Element, current_label: str | None = None) -> None:
                """Walk the Blackboard Course Overview subtree and place leaf resources.

                Blackboard exports typically represent Course Overview sections like
                'Meet Your Instructor' as a container <item> with no identifierref, and
                the actual content leaves beneath it as 'Content' / ultraDocumentBody items.

                To match the working Populi templates, we propagate the nearest matching
                label title from ancestors down to leaf resources.
                """
                for child in _item_children(node):
                    t = _title_text(child)
                    idref = (child.attrib.get('identifierref') or '').strip()

                    # If this is a container that matches a template label, update context.
                    next_label = current_label
                    if t:
                        maybe = _course_label_norm.get(_norm_label(t))
                        if maybe:
                            next_label = maybe

                    if idref and idref in lms_res_by_id:
                        out_id = ensure_out_resource(idref)

                        # Prefer the propagated label context; fall back to matching the leaf title.
                        fb_label = next_label
                        if fb_label is None and t:
                            fb_label = _course_label_norm.get(_norm_label(t))

                        place_with_override_or_fallback(
                            lms_rid=idref,
                            title=t,
                            out_id=out_id,
                            fallback_week=None,
                            fallback_section='Course Overview',
                            fallback_label=fb_label,
                        )

                    ingest_bb_subtree_into_course_overview(child, next_label)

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

        # 4) Remove question bank resources from output
        # NOTE: Do not drop question bank or any other LMS resources.
# Unmapped content should be surfaced under Unclaimed/Unsorted instead of removed.


        # --- Unclaimed / Unsorted sweep ------------------------------------
        # Ensure EVERY file from the LMS import ends up referenced in the output manifest.
        # Anything not placed by the normal mapping logic is placed under Unclaimed / Unsorted,
        # grouped by template reference type when possible, otherwise by file extension.

        def _ensure_child_item(parent: ET.Element, title: str) -> ET.Element:
            for c in _item_children(parent):
                if _title_text(c).strip() == title:
                    return c
            new_item = ET.SubElement(parent, f"{{{IMSCP_V1P1}}}item", attrib={"identifier": _new_id("itm")})
            t_el = ET.SubElement(new_item, f"{{{IMSCP_V1P1}}}title")
            t_el.text = title
            return new_item

        def _bucket_for_extension(relpath: str) -> str:
            ext = Path(relpath).suffix.lower().lstrip(".")
            if ext in ("pdf",):
                return "PDF"
            if ext in ("ppt", "pptx"):
                return "PowerPoint"
            if ext in ("doc", "docx"):
                return "Word"
            if ext in ("xls", "xlsx"):
                return "Excel"
            if ext in ("xml", "dat"):
                return "XML / Data"
            if ext in ("html", "htm"):
                return "HTML"
            if ext in ("jpg", "jpeg", "png", "gif", "svg", "webp"):
                return "Images"
            if ext in ("mp3", "wav", "m4a", "ogg", "flac"):
                return "Audio"
            if ext in ("mp4", "mov", "m4v", "webm", "avi"):
                return "Video"
            if ext:
                return ext.upper()
            return "Other"

        def _bucket_for_resource(lms_res_el: ET.Element) -> str:
            rtype = (lms_res_el.attrib.get("type") or "").strip()
            rtype_l = rtype.lower()
            # If the type matches something the template already uses, prefer grouping by that reference type.
            if rtype and (rtype in template_types):
                if "discussion" in rtype_l:
                    return "Discussion"
                if "assignment" in rtype_l:
                    return "Assignment"
                if "syllabus" in rtype_l or "course" in rtype_l or "reference" in rtype_l:
                    return "Syllabus / Reference"
                short = re.split(r"[/:\-]", rtype)[-1].strip() or rtype
                return f"Reference Type: {short}"
            # Otherwise, group by the dominant file extension
            for f in lms_res_el.findall("{*}file"):
                href = (f.attrib.get("href") or "").strip()
                if href:
                    return _bucket_for_extension(href)
            rhref = (lms_res_el.attrib.get("href") or "").strip()
            if rhref:
                return _bucket_for_extension(rhref)
            return "Other"

        unclaimed_root = _ensure_child_item(pop_course_overview, "Unclaimed / Unsorted")

        # 1) Add any LMS resources that were never cloned/placed
        for lms_rid, lms_res in lms_res_by_id.items():
            if lms_rid in lms_to_out_id:
                continue
            out_rid = ensure_out_resource(lms_rid)

            bucket = _bucket_for_resource(lms_res)
            bucket_item = _ensure_child_item(unclaimed_root, bucket)

            new_item = ET.SubElement(
                bucket_item,
                f"{{{IMSCP_V1P1}}}item",
                attrib={"identifier": _new_id("itm"), "identifierref": out_rid},
            )
            t_el = ET.SubElement(new_item, f"{{{IMSCP_V1P1}}}title")
            t_el.text = f"Unclaimed: {lms_rid}"

        # 2) Ensure every file in out_dir is referenced by the output manifest.
        referenced_paths: set[str] = set()
        for res in out_resources_el.findall("{*}resource"):
            rhref = (res.attrib.get("href") or "").strip()
            if rhref:
                referenced_paths.add(rhref)
            for f in res.findall("{*}file"):
                href = (f.attrib.get("href") or "").strip()
                if href:
                    referenced_paths.add(href)

        all_out_files: list[str] = []
        for p in out_dir.rglob("*"):
            if not p.is_file():
                continue
            if p.name.lower() == "imsmanifest.xml":
                continue
            all_out_files.append(p.relative_to(out_dir).as_posix())

        missing_refs = sorted({p for p in all_out_files if p not in referenced_paths})

        for rel in missing_refs:
            bucket = _bucket_for_extension(rel)
            bucket_item = _ensure_child_item(unclaimed_root, bucket)

            res_id = _new_id("unclaimed_")
            res_el = ET.SubElement(out_resources_el, f"{{{IMSCP_V1P1}}}resource", attrib={"identifier": res_id, "type": fallback_type})
            ET.SubElement(res_el, f"{{{IMSCP_V1P1}}}file", attrib={"href": rel})
            if rel.lower().endswith((".html", ".htm")):
                res_el.attrib["href"] = rel

            new_item = ET.SubElement(bucket_item, f"{{{IMSCP_V1P1}}}item", attrib={"identifier": _new_id("itm"), "identifierref": res_id})
            t_el = ET.SubElement(new_item, f"{{{IMSCP_V1P1}}}title")
            t_el.text = f"Unclaimed file: {Path(rel).name}"

        
        # --- Final wiring safeguard ---------------------------------------
        # Populi requires organization items to reference resources via identifierref.
        # Ensure every output <resource> has at least one <item identifierref="...">.
        try:
            # Collect referenced resource IDs from namespaced items
            referenced: set[str] = set()
            for it in out_org_el.findall(f".//{{{IMSCP_V1P1}}}item"):
                rid = it.attrib.get("identifierref")
                if rid:
                    referenced.add(rid)

            all_rids = [r.attrib.get("identifier") for r in out_resources_el.findall(f"{{{IMSCP_V1P1}}}resource") if r.attrib.get("identifier")]
            missing_rids = [rid for rid in all_rids if rid not in referenced]

            if missing_rids:
                # Ensure Root -> Unclaimed container exists
                root_item = out_org_el.find(f".//{{{IMSCP_V1P1}}}item[@identifier='root']")
                if root_item is None:
                    # fallback: first item under organization
                    root_item = out_org_el.find(f".//{{{IMSCP_V1P1}}}item")
                unclaimed_item = None
                if root_item is not None:
                    for child in list(root_item):
                        if child.tag == f"{{{IMSCP_V1P1}}}item":
                            t = child.find(f"{{{IMSCP_V1P1}}}title")
                            if t is not None and (t.text or "").strip().lower() in ("unclaimed", "unclaimed / unsorted", "unclaimed/unsorted"):
                                unclaimed_item = child
                                break
                    if unclaimed_item is None:
                        unclaimed_item = ET.SubElement(root_item, f"{{{IMSCP_V1P1}}}item", attrib={"identifier": _new_id("sec")})
                        t = ET.SubElement(unclaimed_item, f"{{{IMSCP_V1P1}}}title")
                        t.text = "Unclaimed / Unsorted"

                    # Add missing resource items
                    for rid in missing_rids:
                        r_el = out_resources_el.find(f"{{{IMSCP_V1P1}}}resource[@identifier='{rid}']")
                        title = rid
                        if r_el is not None:
                            f_el = r_el.find(f"{{{IMSCP_V1P1}}}file")
                            if f_el is not None and f_el.attrib.get("href"):
                                title = Path(f_el.attrib["href"]).name
                        _append_item(unclaimed_item, title, rid)

                if logger and missing_rids:
                    logger(f"Added {len(missing_rids)} unreferenced resource(s) under Unclaimed / Unsorted.")
        except Exception as e:
            if logger:
                logger(f"Final wiring safeguard failed: {e}")

        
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
