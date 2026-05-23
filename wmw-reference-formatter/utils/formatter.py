"""
Phase 4 — Build two output .docx files using python-docx.

ZoteroRefLinked_[name].docx
  • Replaces [R]/[R,R] clusters or [1][2] with properly formatted citations
    (author-date for APA/Chicago-AD; [N] for Vancouver/IEEE/etc.)
  • Appends Zotero-formatted bibliography with internal bookmarks
  • In-text citations hyperlink to their bibliography bookmark

ZoteroCleanCopy_[name].docx
  • Same text + bibliography
  • Study titles in bibliography hyperlinked to DOI / live URL
  • No internal citation hyperlinks (clean read copy)
"""
import os, re, copy, logging
from docx import Document
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docx.shared import Pt, RGBColor
from lxml import etree

log = logging.getLogger(__name__)

RE_BIB_HEADER = re.compile(
    r'^(references?|bibliography|citations?|sources?)\s*$', re.IGNORECASE
)
# Format 1 cluster pattern (PRD v1.1)
RE_F1 = re.compile(r'\[R(?:\s*,\s*R)*\](?:[\s,]*\[R(?:\s*,\s*R)*\])*')
# Format 3
RE_F3 = re.compile(r'\[(\d+(?:\s*[,\-–]\s*\d+)*)\]')

def _format_intext_from_meta(meta_list: list, style: str) -> str:
    """
    Last-resort in-text citation fallback when Zotero desktop is unavailable.
    Generates APA-style (Author et al., Year) for any style.
    """
    if not meta_list:
        return ""
    parts = []
    for meta in meta_list:
        authors    = meta.get("authors", [])
        year       = meta.get("year", "")
        last_names = []
        for a in authors:
            a = a.strip()
            if "," in a:
                last_names.append(a.split(",")[0].strip())
            else:
                words = a.split()
                last_names.append(words[-1] if words else a)
        if not last_names:
            name_part = (meta.get("title") or "Unknown")[:20].rstrip()
        elif len(last_names) == 1:
            name_part = last_names[0]
        elif len(last_names) == 2:
            name_part = f"{last_names[0]} & {last_names[1]}"
        else:
            name_part = f"{last_names[0]} et al."
        parts.append(f"{name_part}, {year}" if year else name_part)
    return "(" + "; ".join(parts) + ")" if parts else ""


# ── XML helpers ───────────────────────────────────────────────────────────────

def _add_bookmark(para, bookmark_id: int, bookmark_name: str):
    """Add a Word bookmark to the start of a paragraph."""
    bm_start = OxmlElement("w:bookmarkStart")
    bm_start.set(qn("w:id"),   str(bookmark_id))
    bm_start.set(qn("w:name"), bookmark_name)
    bm_end = OxmlElement("w:bookmarkEnd")
    bm_end.set(qn("w:id"), str(bookmark_id))
    para._p.insert(0, bm_start)
    para._p.append(bm_end)


def _add_internal_hyperlink(para, text: str, anchor: str, bold: bool = False):
    """Add an internal hyperlink (to a bookmark anchor) as a run in a paragraph."""
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("w:anchor"), anchor)
    r = OxmlElement("w:r")
    rPr = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "0563C1")
    u = OxmlElement("w:u")
    u.set(qn("w:val"), "single")
    rPr.append(color)
    rPr.append(u)
    if bold:
        b = OxmlElement("w:b")
        rPr.append(b)
    r.append(rPr)
    t = OxmlElement("w:t")
    t.text = text
    r.append(t)
    hyperlink.append(r)
    para._p.append(hyperlink)


def _add_external_hyperlink(doc: Document, para, text: str, url: str):
    """Add an external hyperlink (to a URL) as a run in a paragraph."""
    part = doc.part
    r_id = part.relate_to(
        url,
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        is_external=True,
    )
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), r_id)
    r = OxmlElement("w:r")
    rPr = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "0563C1")
    u = OxmlElement("w:u")
    u.set(qn("w:val"), "single")
    rPr.append(color)
    rPr.append(u)
    r.append(rPr)
    t = OxmlElement("w:t")
    t.text = text
    r.append(t)
    hyperlink.append(r)
    para._p.append(hyperlink)


def _plain_run(para, text: str, bold: bool = False, color: str = None):
    """Add a plain text run to a paragraph."""
    run = para.add_run(text)
    run.bold = bold
    if color:
        run.font.color.rgb = RGBColor.from_string(color)
    return run


# ── Citation replacement in paragraphs ───────────────────────────────────────

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _para_full_text(para) -> str:
    """Full paragraph text including text inside hyperlinks."""
    return "".join(t.text or "" for t in para._p.iter(f"{{{_W_NS}}}t"))


def _build_ref_id_to_num(resolved: list) -> dict:
    """
    Map every ref_id → citation number (1-based index in resolved list).
    Uses all_ref_ids so merged duplicates all resolve to the same number.
    """
    mapping = {}
    for num, r in enumerate(resolved, start=1):
        for rid in r.get("all_ref_ids", [r["ref_id"]]):
            mapping[rid] = num
    return mapping


def _replace_citations_in_doc(doc: Document, resolved: list, detected_format: int,
                              add_links: bool = True, inst_citations: dict = None):
    """
    Walk all body paragraphs (before bibliography), replace [R]/[1] markers
    with formatted in-text citations.
    - inst_citations: (para_index, char_start) → citation string
    - add_links: if True, wrap citation in internal hyperlink to bib bookmark
    """
    ref_id_to_num = _build_ref_id_to_num(resolved)

    # Build lookup: (para_index, char_start) → instance dict
    inst_lookup = {}
    for ref in resolved:
        for inst in ref.get("instances", []):
            key = (inst["para"], inst["start"])
            inst_lookup[key] = inst

    for pi, para in enumerate(doc.paragraphs):
        text = _para_full_text(para)
        if RE_BIB_HEADER.match(text.strip()):
            break

        pattern = RE_F1 if detected_format == 1 else RE_F3
        matches = list(pattern.finditer(text))
        if not matches:
            continue

        # Rebuild paragraph XML with replacements
        new_xml = etree.Element(qn("w:p"))
        pPr = para._p.find(qn("w:pPr"))
        if pPr is not None:
            new_xml.append(copy.deepcopy(pPr))

        last_end = 0
        for m in matches:
            if m.start() > last_end:
                _append_text_run(new_xml, text[last_end:m.start()])

            inst    = inst_lookup.get((pi, m.start()))
            ref_ids = inst.get("ref_ids", []) if inst else []

            # Deduplicate citation numbers (same article cited twice in one cluster)
            seen_nums = set()
            unique_nums = []
            for rid in ref_ids:
                n = str(ref_id_to_num.get(rid, "?"))
                if n not in seen_nums:
                    seen_nums.add(n)
                    unique_nums.append(n)
            nums      = unique_nums
            first_num = nums[0] if nums else "?"

            # Use pre-generated citation text if available
            citation_text = (inst_citations or {}).get((pi, m.start()), "")
            if not citation_text:
                # Fallback: numbered format  [1] or [1, 2]
                citation_text = "[" + ", ".join(nums) + "]" if nums else m.group(0)

            if add_links:
                # Wrap entire citation in an internal hyperlink to bib bookmark
                hl = OxmlElement("w:hyperlink")
                hl.set(qn("w:anchor"), f"bib_ref_{first_num}")
                r = OxmlElement("w:r")
                rPr = OxmlElement("w:rPr")
                c = OxmlElement("w:color"); c.set(qn("w:val"), "0563C1"); rPr.append(c)
                u = OxmlElement("w:u"); u.set(qn("w:val"), "single"); rPr.append(u)
                r.append(rPr)
                t = OxmlElement("w:t"); t.text = citation_text; r.append(t)
                hl.append(r)
                new_xml.append(hl)
            else:
                _append_text_run(new_xml, citation_text)

            last_end = m.end()

        # Remaining text after last match
        if last_end < len(text):
            _append_text_run(new_xml, text[last_end:])

        # Swap paragraph XML in-place
        para._p.getparent().replace(para._p, new_xml)


def _append_text_run(parent_xml, text: str):
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = text
    if text.startswith(" ") or text.endswith(" "):
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    r.append(t)
    parent_xml.append(r)


# ── Remove existing bibliography section ──────────────────────────────────────

def _remove_bib_section(doc: Document):
    """Remove all paragraphs from the bibliography header onward."""
    paras = doc.paragraphs
    bib_start = None
    for i, para in enumerate(paras):
        if RE_BIB_HEADER.match(_para_full_text(para).strip()):
            bib_start = i
            break
    if bib_start is None:
        return
    body = doc.element.body
    to_remove = []
    count = 0
    for child in body:
        if child.tag == qn("w:p"):
            if count >= bib_start:
                to_remove.append(child)
            count += 1
    for el in to_remove:
        body.remove(el)


# ── Append bibliography ───────────────────────────────────────────────────────

_RE_BIB_DOI = re.compile(r'https?://doi\.org/(10\.\d{4,9}/[^\s"\'<>]+)', re.I)


def _append_bibliography(doc: Document, resolved: list, bib_entries_text: list,
                         detected_format: int, link_titles: bool, add_anchors: bool):
    """
    Append a References section to the document.
    - add_anchors=True  → add Word bookmarks (ZoteroRefLinked internal links)
    - link_titles=True  → hyperlink study title to DOI/URL (ZoteroCleanCopy)

    Metadata is matched to each entry by DOI extracted from the entry text,
    so order of bib_entries_text need not match order of resolved.
    """
    # Build DOI → ref and title → ref lookups for metadata matching
    doi_to_ref   = {}
    title_to_ref = {}
    for r in resolved:
        if r.get("doi"):
            doi_to_ref[r["doi"].lower().rstrip(".,);")] = r
        if r.get("title"):
            title_to_ref[r["title"].lower()[:50]] = r

    body = doc.element.body

    # Section heading
    heading_para = OxmlElement("w:p")
    heading_pPr  = OxmlElement("w:pPr")
    pStyle = OxmlElement("w:pStyle"); pStyle.set(qn("w:val"), "Heading2")
    heading_pPr.append(pStyle)
    heading_para.append(heading_pPr)
    heading_r = OxmlElement("w:r")
    heading_t = OxmlElement("w:t"); heading_t.text = "References"
    heading_r.append(heading_t)
    heading_para.append(heading_r)
    body.append(heading_para)

    for i, bib in enumerate(bib_entries_text):
        ref_num    = i + 1
        entry_text = bib.get("text", "").strip()

        # Match metadata by DOI embedded in the formatted entry text
        ref = {}
        doi_m = _RE_BIB_DOI.search(entry_text)
        if doi_m:
            doi_key = doi_m.group(1).lower().rstrip(".,);")
            ref = doi_to_ref.get(doi_key, {})
        if not ref:
            # Fallback: try matching by title prefix
            for t_key, t_ref in title_to_ref.items():
                if t_key and t_key in entry_text.lower():
                    ref = t_ref
                    break

        doi   = ref.get("doi", doi_m.group(1) if doi_m else "")
        url   = ref.get("url", f"https://doi.org/{doi}" if doi else "")
        title = ref.get("title", "")

        para_el = OxmlElement("w:p")

        # Bookmark anchor for internal hyperlinks (ZoteroRefLinked only)
        if add_anchors:
            bm_start = OxmlElement("w:bookmarkStart")
            bm_start.set(qn("w:id"),   str(ref_num))
            bm_start.set(qn("w:name"), f"bib_ref_{ref_num}")
            bm_end = OxmlElement("w:bookmarkEnd")
            bm_end.set(qn("w:id"), str(ref_num))
            para_el.append(bm_start)
            para_el.append(bm_end)

        # ── Render entry text ─────────────────────────────────────────────
        # Zotero already produces a complete formatted entry; no prefix needed.
        if link_titles and title and url:
            # Hyperlink the study title to its DOI/URL
            title_pos = entry_text.lower().find(title.lower()[:40])
            if title_pos >= 0:
                before = entry_text[:title_pos]
                after  =