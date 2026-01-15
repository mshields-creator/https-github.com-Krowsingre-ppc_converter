from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import tempfile
import shutil
import xml.etree.ElementTree as ET

from .io_zip import unzip_to_dir
from .convert_core import default_populi_template_path
from .convert_core import (
    _find_default_org,
    _bb_section_root,
    _find_bb_weeks,
    _item_children,
    _title_text,
    _resource_map,
    _classify_bb_resource,
    WEEK_LABELED,
    WEEK_HEAD,
    _is_item,
    _pop_find_course_overview,
    _course_overview_label_nodes,
)

# A "destination" in the Expected Manifest tree.
# week_num: None means Course Overview
# section: coarse bucket name (Weeks) or 'Course Overview'
# label: optional finer destination for Course Overview (template child title)
@dataclass(frozen=True)
class PreviewItem:
    title: str
    lms_identifierref: str
    kind: str
    week_num: int | None
    section: str
    label: str | None
    source_bucket: str  # ROOT / INTERACTIVE / INDIRECT / other


_WEEK_IN_TITLE = re.compile(r"\bweek\s*(\d+)\b", re.IGNORECASE)


def _pop_week_numbers(pop_org: ET.Element) -> list[int]:
    """Return week numbers present in the Populi template organization.

    Accept both labeled and unlabeled Week titles (Week 1, Week 1: ..., Week 1 - ...).
    """
    out: list[int] = []
    for it in pop_org.iter():
        if not _is_item(it):
            continue
        t = _title_text(it)
        if not t:
            continue

        m = WEEK_LABELED.match(t)
        if m:
            try:
                out.append(int(m.group(1)))
            except Exception:
                pass
            continue

        m2 = WEEK_HEAD.match(t)
        if m2:
            try:
                out.append(int(m2.group(1)))
            except Exception:
                pass

    return sorted(set(out))


def _walk_items(node: ET.Element) -> list[ET.Element]:
    """Return all descendant <item> elements under node (excluding node itself if it's an item)."""
    out: list[ET.Element] = []

    def rec(parent: ET.Element) -> None:
        for c in _item_children(parent):
            out.append(c)
            rec(c)

    rec(node)
    return out


def _match_week_from_title(title: str, known_weeks: set[int]) -> int | None:
    m = _WEEK_IN_TITLE.search(title or "")
    if not m:
        return None
    try:
        wk = int(m.group(1))
    except Exception:
        return None
    return wk if wk in known_weeks else None


def build_preview(
    *,
    lms_imscc: Path,
    pop_template_imscc: Path | None = None,
    logger=print,
) -> tuple[list[int], list[str], list[PreviewItem]]:
    """
    Returns:
      - pop_week_numbers: from the template, for the Move-to dropdown
      - course_overview_labels: labels that exist directly under Course Overview in the template
      - items: a flat list of PreviewItem entries, bucketed with "messy but honest" coverage
    """
    work_dir = Path(tempfile.mkdtemp(prefix="lms2pop_preview_"))
    lms_dir = work_dir / "lms"
    pop_dir = work_dir / "pop"

    try:
        if pop_template_imscc is None:
            pop_template_imscc = default_populi_template_path()

        unzip_to_dir(lms_imscc, lms_dir)
        unzip_to_dir(pop_template_imscc, pop_dir)

        lms_manifest = lms_dir / "imsmanifest.xml"
        pop_manifest = pop_dir / "imsmanifest.xml"

        if not lms_manifest.is_file():
            raise FileNotFoundError("LMS cartridge missing imsmanifest.xml")
        if not pop_manifest.is_file():
            raise FileNotFoundError("Pop template missing imsmanifest.xml")

        lms_tree = ET.parse(lms_manifest)
        lms_root = lms_tree.getroot()
        lms_org = _find_default_org(lms_root)
        lms_res_by_id = _resource_map(lms_root)

        pop_tree = ET.parse(pop_manifest)
        pop_root = pop_tree.getroot()
        pop_org = _find_default_org(pop_root)

        pop_weeks = _pop_week_numbers(pop_org)

        pop_course_overview = _pop_find_course_overview(pop_org)
        co_labels: list[str] = []
        if pop_course_overview is not None:
            co_labels = [t for t in (_title_text(c) for c in _item_children(pop_course_overview)) if t]

        pop_co = _pop_find_course_overview(pop_org)
        course_overview_labels = list(_course_overview_label_nodes(pop_co).keys()) if pop_co is not None else []

        lms_root_item = _bb_section_root(lms_org, "ROOT")
        lms_interactive_item = _bb_section_root(lms_org, "INTERACTIVE")
        lms_indirect_item = _bb_section_root(lms_org, "INDIRECT")

        if lms_root_item is None:
            raise ValueError("Could not find LMS ROOT section in organization")

        items: list[PreviewItem] = []
        seen: set[str] = set()  # de-dupe by lms_identifierref
        known_bb_weeks = set(_find_bb_weeks(lms_root_item).keys())

        def add_item(*, title: str, idref: str, kind: str, week_num: int | None, section: str, bucket: str) -> None:
            if not idref or idref not in lms_res_by_id:
                return
            if idref in seen:
                return
            seen.add(idref)
            items.append(PreviewItem(
                title=title,
                lms_identifierref=idref,
                kind=kind,
                week_num=week_num,
                section=section,
                label=None,
                source_bucket=bucket,
            ))

        # -------------------------
        # 1) Course Overview: from "Start Here: Course Overview"
        # -------------------------
        start_here = None
        for it in _item_children(lms_root_item):
            if _title_text(it).strip().lower() == "start here: course overview":
                start_here = it
                break

        if start_here is not None:
            for child in _walk_items(start_here):
                title = _title_text(child)
                idref = (child.attrib.get("identifierref") or "").strip()
                if not idref or idref not in lms_res_by_id:
                    continue
                kind = _classify_bb_resource(lms_res_by_id[idref])
                if kind == "discussion":
                    section = "Discussions"
                elif kind == "assessment":
                    section = "Assignments"
                elif kind == "file":
                    section = "Files"
                elif kind == "non_course":
                    section = "Non-course data"
                else:
                    section = "Pages"

                add_item(
                    title=title,
                    idref=idref,
                    kind=kind,
                    week_num=None,
                    section=section,
                    bucket="ROOT",
                )
        else:
            logger("Warning: LMS 'Start Here: Course Overview' not found")

        # -------------------------
        # 2) Weeks found under ROOT (keep your existing week mapping)
        # -------------------------
        lms_weeks = _find_bb_weeks(lms_root_item)

        for wk_num, lms_week_item in sorted(lms_weeks.items()):
            for lms_child in _item_children(lms_week_item):
                title = _title_text(lms_child)
                idref = (lms_child.attrib.get("identifierref") or "").strip()
                if not idref or idref not in lms_res_by_id:
                    continue

                kind = _classify_bb_resource(lms_res_by_id[idref])
                tl = title.lower()

                if "overview" in tl:
                    section = "Overview"
                elif "summary" in tl:
                    section = "Summary"
                else:
                    if kind == "assessment":
                        section = "Assignments"
                    elif kind == "file":
                        section = "Lecture Resources"
                    else:
                        section = "Lecture Resources"

                add_item(
                    title=title,
                    idref=idref,
                    kind=kind,
                    week_num=wk_num,
                    section=section,
                    bucket="ROOT",
                )

        # -------------------------
        # 3) INTERACTIVE: recursively include everything, match week from title if possible
        # -------------------------
        if lms_interactive_item is not None:
            for node in _walk_items(lms_interactive_item):
                title = _title_text(node)
                idref = (node.attrib.get("identifierref") or "").strip()
                if not idref or idref not in lms_res_by_id:
                    continue

                kind = _classify_bb_resource(lms_res_by_id[idref])
                wk = _match_week_from_title(title, known_bb_weeks)

                # Heuristic: discussions go to Discussions; everything else is Unknown (still movable)
                if kind == "discussion":
                    section = "Discussions" if wk is not None else "Unknown"
                else:
                    section = "Unknown"

                add_item(
                    title=title,
                    idref=idref,
                    kind=kind,
                    week_num=wk,
                    section=section,
                    bucket="INTERACTIVE",
                )

        # -------------------------
        # 4) INDIRECT: include everything as Unknown (Populi often shows these as odd links)
        # -------------------------
        if lms_indirect_item is not None:
            for node in _walk_items(lms_indirect_item):
                title = _title_text(node)
                idref = (node.attrib.get("identifierref") or "").strip()
                if not idref or idref not in lms_res_by_id:
                    continue

                kind = _classify_bb_resource(lms_res_by_id[idref])
                wk = _match_week_from_title(title, known_bb_weeks)

                add_item(
                    title=title,
                    idref=idref,
                    kind=kind,
                    week_num=wk,
                    section="Unknown",
                    bucket="INDIRECT",
                )

        # -------------------------
        # 5) ROOT leftovers (optional): anything else under ROOT not in weeks/start_here
        # -------------------------
        # This catches weird top-level items LMS sometimes dumps under ROOT.
        for node in _walk_items(lms_root_item):
            title = _title_text(node)
            idref = (node.attrib.get("identifierref") or "").strip()
            if not idref or idref not in lms_res_by_id:
                continue
            if idref in seen:
                continue

            kind = _classify_bb_resource(lms_res_by_id[idref])
            wk = _match_week_from_title(title, known_bb_weeks)

            add_item(
                title=title,
                idref=idref,
                kind=kind,
                week_num=wk,
                section="Unknown",
                bucket="ROOT",
            )

        return pop_weeks, course_overview_labels, items

    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
