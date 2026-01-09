# convert_core.py
from __future__ import annotations

from pathlib import Path
import json
from typing import Any
import re
import shutil
import uuid
import xml.etree.ElementTree as ET
import os
import time
import sys

from .io_zip import unzip_to_dir, zip_dir

from .cartridge_reader import read_cartridge, CartridgeModel


WEEK_PLAIN = re.compile(r"^\s*week\s*(\d+)\s*$", re.IGNORECASE)
WEEK_LABELED = re.compile(r"^\s*week\s*(\d+)\s*:\s*(.+)$", re.IGNORECASE)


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
    if "" in ns:
        ET.register_namespace("", ns[""])
    for prefix, uri in ns.items():
        if prefix == "":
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
    desired = ["Overview", "Lecture Resources", "Discussions", "Assignments", "Summary"]
    existing = {_title_text(c): c for c in _item_children(pop_week_item)}

    out: dict[str, ET.Element] = {}
    for name in desired:
        if name in existing:
            out[name] = existing[name]
            continue
        new_item = ET.SubElement(pop_week_item, "item", attrib={"identifier": _new_id("itm")})
        t = ET.SubElement(new_item, "title")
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
        new_item = ET.SubElement(pop_course_overview_item, "item", attrib={"identifier": _new_id("itm")})
        t = ET.SubElement(new_item, "title")
        t.text = name
        out[name] = new_item
    return out


def _pop_find_week_items(pop_org: ET.Element) -> dict[int, ET.Element]:
    weeks: dict[int, ET.Element] = {}
    for it in pop_org.iter():
        if not _is_item(it):
            continue
        t = _title_text(it)
        m = WEEK_LABELED.match(t)
        if m:
            weeks[int(m.group(1))] = it
    return weeks


def _pop_find_course_overview(pop_org: ET.Element) -> ET.Element | None:
    for it in pop_org.iter():
        if _is_item(it) and _title_text(it) == "Course Overview":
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
    it = ET.SubElement(parent, "item", attrib={"identifier": _new_id("itm"), "identifierref": identifierref})
    t = ET.SubElement(it, "title")
    t.text = title
    return it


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

        shutil.copytree(pop_dir, out_dir, dirs_exist_ok=True)

        # Best-effort parity: copy common LMS payload folders that often contain
        # embedded attachments not explicitly referenced by <resource><file>.
        _copy_bb_common_payloads(lms_dir, out_dir, logger=logger)

        lms_manifest = lms_dir / "imsmanifest.xml"
        out_manifest = out_dir / "imsmanifest.xml"

        if not lms_manifest.is_file():
            raise FileNotFoundError("LMS cartridge missing imsmanifest.xml")
        if not out_manifest.is_file():
            raise FileNotFoundError("Pop template missing imsmanifest.xml")

        ns_all = _iterparse_namespaces(out_manifest)
        _register_namespaces(ns_all)

        lms_tree = ET.parse(lms_manifest)
        lms_root = lms_tree.getroot()
        lms_org = _find_default_org(lms_root)
        lms_res_by_id = _resource_map(lms_root)

        out_tree = ET.parse(out_manifest)
        out_root = out_tree.getroot()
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

        course_sections = _ensure_course_overview_structure(pop_course_overview)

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
        ) -> None:
            dest = override_dest(lms_rid)
            if dest is not None:
                wk, sec = dest
                if wk is None:
                    target = course_sections.get(sec) or course_sections["Pages"]
                    _append_item(target, title, out_id)
                else:
                    pop_week = pop_weeks.get(wk)
                    if pop_week is not None:
                        wk_sections = _ensure_week_structure(pop_week)
                        target = wk_sections.get(sec) or wk_sections["Lecture Resources"]
                        _append_item(target, title, out_id)
                    else:
                        _append_item(course_sections["Pages"], title, out_id)
                return

            if fallback_week is None:
                target = course_sections.get(fallback_section) or course_sections["Pages"]
                _append_item(target, title, out_id)
            else:
                pop_week = pop_weeks.get(fallback_week)
                if pop_week is not None:
                    wk_sections = _ensure_week_structure(pop_week)
                    target = wk_sections.get(fallback_section) or wk_sections["Lecture Resources"]
                    _append_item(target, title, out_id)
                else:
                    _append_item(course_sections["Pages"], title, out_id)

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
                        out_id = ensure_out_resource(idref)
                        kind = _classify_bb_resource(lms_res_by_id[idref])

                        if kind == "discussion":
                            fb_section = "Discussions"
                        elif kind == "assessment":
                            fb_section = "Assignments"
                        elif kind == "file":
                            fb_section = "Files"
                        else:
                            fb_section = "Pages"

                        place_with_override_or_fallback(
                            lms_rid=idref,
                            title=t,
                            out_id=out_id,
                            fallback_week=None,
                            fallback_section=fb_section,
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
                if not idref or idref not in lms_res_by_id:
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
        removed_qb = 0
        for res in list(out_resources_el.findall("{*}resource")):
            rtype = (res.attrib.get("type") or "").strip().lower()
            if "question-bank" in rtype:
                out_resources_el.remove(res)
                removed_qb += 1
        if removed_qb:
            logger(f"Removed question bank resources: {removed_qb}")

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
