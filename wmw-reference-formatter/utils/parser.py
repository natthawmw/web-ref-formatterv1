"""
Phase 1 — Citation Extraction from local .docx using python-docx.

Format 1 regex (PRD v1.1):
  \[R(?:\s*,\s*R)*\](?:[\s,]*\[R(?:\s*,\s*R)*\])*
  Matches: [R], [R,R], [R][R], [R],[R], [R, R][R,R,R], etc.
  Each consecutive cluster = one citation group; each R = one reference.

Format 3 regex:
  \[(\d+(?:\s*[,\-–]\s*\d+)*)\] and superscript numbers.
"""
import re
from dataclasses import dataclass, field
from typing import Optional
from docx import Document


# ── Data models ───────────────────────────────────────────────────────────────

@dataclass
class CitationInstance:
    raw_text:    str        # e.g. "[R, R][R]"
    format_type: int        # 1 or 3
    para_index:  int        # paragraph index in document
    char_start:  int        # character offset within paragraph text
    char_end:    int
    ref_ids:     list = field(default_factory=list)  # e.g. ["0","1","2"]
    url:         Optional[str] = None


@dataclass
class RawReference:
    ref_id:      str
    raw_text:    str        # bibliography line text (if found)
    url:         Optional[str] = None
    doi:         Optional[str] = None
    pmid:        Optional[str] = None
    year:        Optional[str] = None
    source_type: str = "unknown"
    instances:   list = field(default_factory=list)


# ── Regex ─────────────────────────────────────────────────────────────────────

# Format 1: full cluster pattern (PRD v1.1)
RE_F1 = re.compile(
    r'\[R(?:\s*,\s*R)*\](?:[\s,]*\[R(?:\s*,\s*R)*\])*'
)

# Format 3: [1], [1,2], [1-5], [1–5]
RE_F3 = re.compile(r'\[(\d+(?:\s*[,\-–]\s*\d+)*)\]')

# Bibliography section header
RE_BIB_HEADER = re.compile(
    r'^(references?|bibliography|citations?|sources?)\s*$', re.IGNORECASE
)

# Metadata extractors
RE_DOI  = re.compile(r'10\.\d{4,9}/[^\s"\'<>]+', re.IGNORECASE)
RE_PMID = re.compile(r'(?:PMID[:\s]+|pubmed\.ncbi\.nlm\.nih\.gov/)(\d{4,9})', re.IGNORECASE)
RE_URL  = re.compile(r'https?://\S+')
RE_YEAR = re.compile(r'\b(19|20)\d{2}\b')

RE_RESEARCHGATE = re.compile(r'researchgate\.net',           re.IGNORECASE)
RE_CONSENSUS    = re.compile(r'consensus\.app',              re.IGNORECASE)
RE_PUBMED_URL   = re.compile(r'pubmed\.ncbi\.nlm\.nih\.gov', re.IGNORECASE)
RE_PMC_URL      = re.compile(r'(?:pmc\.ncbi\.nlm\.nih\.gov|ncbi\.nlm\.nih\.gov/pmc)', re.IGNORECASE)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _classify_url(url: str) -> str:
    if not url: return "unknown"
    if RE_PUBMED_URL.search(url):   return "pubmed"
    if RE_PMC_URL.search(url):      return "pmc"
    if RE_RESEARCHGATE.search(url): return "researchgate"
    if RE_CONSENSUS.search(url):    return "consensus"
    if "doi.org" in url or RE_DOI.search(url): return "doi"
    return "journal"   # catch-all for journal sites; will be scraped for DOI/meta


def _parse_meta(text: str) -> dict:
    meta = {}
    doi_m = RE_DOI.search(text)
    if doi_m: meta["doi"] = doi_m.group(0).rstrip(".,)")
    pmid_m = RE_PMID.search(text)
    if pmid_m: meta["pmid"] = pmid_m.group(1)
    year_m = RE_YEAR.search(text)
    if year_m: meta["year"] = year_m.group(0)
    url_m = RE_URL.search(text)
    if url_m: meta["url"] = url_m.group(0).rstrip(".,)")
    return meta


def _expand_range(token: str) -> list:
    ids = []
    for part in re.split(r',', token):
        part = part.strip()
        rng = re.match(r'^(\d+)\s*[-–]\s*(\d+)$', part)
        if rng:
            ids.extend(str(n) for n in range(int(rng.group(1)), int(rng.group(2)) + 1))
        elif part.isdigit():
            ids.append(part)
    return ids


def _para_text(para) -> str:
    """Full text of a paragraph including all runs AND text inside hyperlinks."""
    NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    return "".join(t.text or "" for t in para._p.iter(f"{{{NS}}}t"))


def _para_url(para) -> Optional[str]:
    """Return first hyperlink URL found in a paragraph (from XML)."""
    xml = para._p.xml if hasattr(para._p, 'xml') else str(para._p.xml)
    # Hyperlinks in .docx are in <w:hyperlink r:id="..."> elements
    # The URL is stored in the document relationships
    return None   # resolved separately via relationship map


def _get_hyperlink_urls(doc: Document) -> dict:
    """
    Return a dict mapping relationship ID → URL for all hyperlinks in the doc.
    Used to resolve URLs attached to hyperlinked [R] citations.
    """
    urls = {}
    for rel in doc.part.rels.values():
        if "hyperlink" in rel.reltype:
            urls[rel.rId] = rel._target
    return urls


def _extract_paragraph_hyperlinks(para, rel_map: dict) -> list:
    """
    Return list of (char_start, char_end, url) for hyperlinks in this paragraph.
    Hyperlinks in .docx XML are <w:hyperlink r:id="rIdX">...</w:hyperlink>.
    """
    import lxml.etree as etree
    NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    result = []
    char_pos = 0

    for child in para._p:
        tag = etree.QName(child).localname
        if tag == "hyperlink":
            rid = child.get(f"{{{R_NS}}}id")
            url = rel_map.get(rid, "")
            # Measure text length inside this hyperlink
            link_text = "".join(
                r.text or "" for r in child.iter(f"{{{NS}}}t")
            )
            if url:
                result.append((char_pos, char_pos + len(link_text), url))
            char_pos += len(link_text)
        elif tag == "r":
            t = child.find(f"{{{NS}}}t")
            char_pos += len(t.text or "") if t is not None else 0

    return result


# ── Bibliography extraction ───────────────────────────────────────────────────

def _extract_bibliography(doc: Document) -> list:
    """
    Find the References/Bibliography section and return list of
    {'text': ..., 'url': ..., 'doi': ..., 'pmid': ..., 'year': ...}
    """
    rel_map = _get_hyperlink_urls(doc)
    bib_entries = []
    in_bib = False

    for para in doc.paragraphs:
        text = _para_text(para).strip()
        if not in_bib:
            if RE_BIB_HEADER.match(text):
                in_bib = True
            continue
        if not text:
            continue

        meta = _parse_meta(text)

        # Also check for hyperlink URL in this paragraph
        links = _extract_paragraph_hyperlinks(para, rel_map)
        if links:
            meta["url"] = meta.get("url") or links[0][2]

        bib_entries.append({
            "text": text,
            **meta,
        })

    return bib_entries


# ── Main extraction ───────────────────────────────────────────────────────────

def extract_citations(docx_path: str, format_hint: str = "auto"):
    """
    Open a local .docx and extract all citation instances + bibliography.

    Returns:
        citations       : list of RawReference
        detected_format : int (1, 2, or 3)
        bib_entries     : list of raw bibliography dicts
        warnings        : list of warning strings
    """
    doc = Document(docx_path)
    rel_map = _get_hyperlink_urls(doc)
    bib_entries = _extract_bibliography(doc)
    warnings = []

    # Detect format from full document text
    full_text = "\n".join(_para_text(p) for p in doc.paragraphs)
    if format_hint not in ("auto", "1", "2", "3"):
        format_hint = "auto"

    if format_hint == "auto":
        f1_count = len(RE_F1.findall(full_text))
        f3_count = len(RE_F3.findall(full_text))
        if f1_count > 0 and f1_count >= f3_count:
            detected_format = 1
        elif f3_count > 0:
            detected_format = 3
        else:
            detected_format = 2
    else:
        detected_format = int(format_hint)

    references: dict = {}

    # ── Format 1 ──────────────────────────────────────────────────────────────
    if detected_format == 1:
        r_global = 0

        for pi, para in enumerate(doc.paragraphs):
            text = _para_text(para)
            if RE_BIB_HEADER.match(text.strip()):
                break  # stop at bibliography section

            links = _extract_paragraph_hyperlinks(para, rel_map)

            for m in RE_F1.finditer(text):
                cluster_text = m.group(0)
                # Count total R's across all bracket groups in this cluster
                r_count = cluster_text.count('R')

                # Collect ALL hyperlinks overlapping this cluster, sorted by position.
                # Each [R] in a multi-R cluster may have its own individual hyperlink
                # (e.g. [[R](url1), [R](url2)]).  We assign the i-th URL to the i-th R.
                cluster_links = sorted(
                    [(ls, le, lu) for (ls, le, lu) in links
                     if ls < m.end() and le > m.start()],
                    key=lambda x: x[0],
                )

                ref_ids_this = []
                for i in range(r_count):
                    ref_id = str(r_global + i)
                    ref_ids_this.append(ref_id)
                    if ref_id not in references:
                        bib = bib_entries[r_global + i] if (r_global + i) < len(bib_entries) else {}
                        # i-th inline hyperlink URL (each R may have its own link)
                        link_url = (cluster_links[i][2] if i < len(cluster_links)
                                    else (cluster_links[-1][2] if cluster_links else None))
                        # Priority: bib section URL → inline hyperlink URL
                        ref_url = bib.get("url") or link_url
                        references[ref_id] = RawReference(
                            ref_id      = ref_id,
                            raw_text    = bib.get("text", ""),
                            url         = ref_url,
                            doi         = bib.get("doi"),
                            pmid        = bib.get("pmid"),
                            year        = bib.get("year"),
                            source_type = _classify_url(ref_url or ""),
                        )

                inst = CitationInstance(
                    raw_text    = cluster_text,
                    format_type = 1,
                    para_index  = pi,
                    char_start  = m.start(),
                    char_end    = m.end(),
                    ref_ids     = ref_ids_this,
                    url         = cluster_links[0][2] if cluster_links else None,
                )
                for ref_id in ref_ids_this:
                    references[ref_id].instances.append(inst)
                r_global += r_count

    # ── Format 3 ──────────────────────────────────────────────────────────────
    elif detected_format == 3:
        bib_meta = {str(i + 1): e for i, e in enumerate(bib_entries)}
        cited_ids = set()

        for pi, para in enumerate(doc.paragraphs):
            text = _para_text(para)
            if RE_BIB_HEADER.match(text.strip()):
                break

            links = _extract_paragraph_hyperlinks(para, rel_map)

            for m in RE_F3.finditer(text):
                url = None
                for (ls, le, lu) in links:
                    if ls < m.end() and le > m.start():
                        url = lu
                        break

                ids = _expand_range(m.group(1))
                cited_ids.update(ids)

                inst = CitationInstance(
                    raw_text    = m.group(0),
                    format_type = 3,
                    para_index  = pi,
                    char_start  = m.start(),
                    char_end    = m.end(),
                    ref_ids     = ids,
                    url         = url,
                )
                for ref_id in ids:
                    if ref_id not in references:
                        bib = bib_meta.get(ref_id, {})
                        references[ref_id] = RawReference(
                            ref_id      = ref_id,
                            raw_text    = bib.get("text", ""),
                            url         = url or bib.get("url"),
                            doi         = bib.get("doi"),
                            pmid        = bib.get("pmid"),
                            year        = bib.get("year"),
                            source_type = _classify_url(url or bib.get("url", "")),
                        )
                    references[ref_id].instances.append(inst)

        # Format 3 cross-validation
        all_bib_ids = set(str(i + 1) for i in range(len(bib_entries)))
        missing_in_bib = cited_ids - all_bib_ids
        uncited_in_bib = all_bib_ids - cited_ids
        if missing_in_bib:
            warnings.append