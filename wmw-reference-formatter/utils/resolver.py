"""
Phase 2 — Source Validation & Enrichment.
Resolves each RawReference to full bibliographic metadata via:
  DOI → CrossRef → PMID → PubMed → PMC → journal page scrape
  → Playwright browser (optional, for JS-rendered pages)
  → title search
"""
import os, re, time, logging
import requests
from .parser import RawReference
from .zotero import ZoteroManager

# Optional Playwright — install with: pip install playwright && playwright install chromium
try:
    from playwright.sync_api import sync_playwright as _sync_playwright
    _PLAYWRIGHT_AVAILABLE = True
except ImportError:
    _PLAYWRIGHT_AVAILABLE = False

log = logging.getLogger(__name__)

CROSSREF = "https://api.crossref.org/works"
PUBMED   = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
EMAIL    = os.environ.get("CROSSREF_EMAIL", "user@example.com")
HEADERS  = {"User-Agent": f"WMWFormatter/2.0 (mailto:{EMAIL})"}

RE_DOI  = re.compile(r'10\.\d{4,9}/[^\s"\'<>?#&=,;)(]+', re.IGNORECASE)
RE_PMID = re.compile(r'(?:PMID[:\s]+|/pubmed/|pubmed\.ncbi\.nlm\.nih\.gov/)(\d{4,9})', re.IGNORECASE)
RE_PMC  = re.compile(r'PMC(\d+)', re.IGNORECASE)


# ── CrossRef ──────────────────────────────────────────────────────────────────

def _crossref_doi(doi: str) -> dict | None:
    doi = doi.rstrip(".,);")
    try:
        r = requests.get(f"{CROSSREF}/{doi}", headers=HEADERS, timeout=10)
        if r.status_code == 200:
            return _parse_crossref(r.json().get("message", {}))
    except Exception as e:
        log.warning(f"CrossRef DOI {doi}: {e}")
    return None


def _crossref_search(title: str, author: str = "") -> dict | None:
    try:
        params = {"query.title": title, "rows": 1, "mailto": EMAIL}
        if author: params["query.author"] = author
        r = requests.get(CROSSREF, params=params, headers=HEADERS, timeout=10)
        if r.status_code == 200:
            items = r.json().get("message", {}).get("items", [])
            if items: return _parse_crossref(items[0])
    except Exception as e:
        log.warning(f"CrossRef search '{title}': {e}")
    return None


def _parse_crossref(msg: dict) -> dict:
    authors = []
    for a in msg.get("author", []):
        name = f"{a.get('family', '')}, {a.get('given', '')}".strip(", ")
        if name: authors.append(name)
    dp = msg.get("published", {}).get("date-parts", [[]])
    year = str(dp[0][0]) if dp and dp[0] else ""
    doi  = msg.get("DOI", "")
    return {
        "title":   (msg.get("title") or [""])[0],
        "authors": authors,
        "year":    year,
        "journal": (msg.get("container-title") or [""])[0],
        "volume":  msg.get("volume", ""),
        "issue":   msg.get("issue", ""),
        "pages":   msg.get("page", ""),
        "doi":     doi,
        "url":     f"https://doi.org/{doi}" if doi else "",
        "source":  "crossref",
    }


# ── PubMed ────────────────────────────────────────────────────────────────────

def _pubmed_pmid(pmid: str) -> dict | None:
    try:
        r = requests.get(
            f"{PUBMED}/esummary.fcgi",
            params={"db": "pubmed", "id": pmid, "retmode": "json"},
            headers=HEADERS, timeout=10,
        )
        if r.status_code == 200:
            result = r.json().get("result", {}).get(pmid, {})
            return _parse_pubmed(result, pmid)
    except Exception as e:
        log.warning(f"PubMed PMID {pmid}: {e}")
    return None


def _pubmed_search(title: str, author: str = "") -> dict | None:
    try:
        query = f'"{title}"[Title]'
        if author: query += f' AND "{author}"[Author]'
        sr = requests.get(
            f"{PUBMED}/esearch.fcgi",
            params={"db": "pubmed", "term": query, "retmax": 1, "retmode": "json"},
            headers=HEADERS, timeout=10,
        )
        if sr.status_code == 200:
            ids = sr.json().get("esearchresult", {}).get("idlist", [])
            if ids: return _pubmed_pmid(ids[0])
    except Exception as e:
        log.warning(f"PubMed search '{title}': {e}")
    return None


def _parse_pubmed(result: dict, pmid: str) -> dict:
    authors = [a.get("name", "") for a in result.get("authors", [])]
    eloc = result.get("elocationid", "")
    doi  = eloc.replace("doi: ", "").strip() if "doi" in eloc.lower() else ""
    return {
        "title":   result.get("title", ""),
        "authors": authors,
        "year":    result.get("pubdate", "")[:4],
        "journal": result.get("source", ""),
        "volume":  result.get("volume", ""),
        "issue":   result.get("issue", ""),
        "pages":   result.get("pages", ""),
        "doi":     doi,
        "pmid":    pmid,
        "url":     f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        "source":  "pubmed",
    }


# ── PMC → PMID ────────────────────────────────────────────────────────────────

def _pmc_to_meta(pmc_id: str) -> dict | None:
    """Convert PMC ID to metadata via PubMed elink (PMC→PMID) then esummary."""
    try:
        r = requests.get(
            f"{PUBMED}/elink.fcgi",
            params={"dbfrom": "pmc", "db": "pubmed", "id": pmc_id, "retmode": "json"},
            headers=HEADERS, timeout=10,
        )
        if r.status_code == 200:
            linksets = r.json().get("linksets", [])
            if linksets:
                links = linksets[0].get("linksetdbs", [{}])[0].get("links", [])
                if links:
                    return _pubmed_pmid(str(links[0]))
    except Exception as e:
        log.warning(f"PMC {pmc_id} → PMID: {e}")
    return None


# ── Journal page scraper ──────────────────────────────────────────────────────

# Scholarly meta tags used by most journal publishers
_META_DOI_PATTERNS = [
    # name/property="citation_doi" content="..."
    re.compile(r'<meta[^>]+(?:name|property)=["\']citation_doi["\'][^>]+content=["\']([^"\']+)["\']', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:name|property)=["\']citation_doi["\']', re.I),
    # dc.identifier
    re.compile(r'<meta[^>]+(?:name|property)=["\']dc\.identifier["\'][^>]+content=["\']([^"\']+)["\']', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:name|property)=["\']dc\.identifier["\']', re.I),
    # prism.doi
    re.compile(r'<meta[^>]+(?:name|property)=["\']prism\.doi["\'][^>]+content=["\']([^"\']+)["\']', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:name|property)=["\']prism\.doi["\']', re.I),
]

_META_TITLE_PATTERNS = [
    re.compile(r'<meta[^>]+(?:name|property)=["\']citation_title["\'][^>]+content=["\']([^"\']+)["\']', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:name|property)=["\']citation_title["\']', re.I),
]


# MDPI URL pattern: mdpi.com/{ISSN}/{volume}/{issue}/{article-number}
RE_MDPI = re.compile(r'mdpi\.com/(\d{4}-\d{4}[xX]?)/(\d+)/(\d+)/(\d+)', re.I)


def _crossref_by_url(url: str) -> dict | None:
    """Ask CrossRef to find an article by its landing-page URL."""
    try:
        params = {"filter": f"url:{url}", "rows": 1, "mailto": EMAIL}
        r = requests.get(CROSSREF, params=params, headers=HEADERS, timeout=10)
        if r.status_code == 200:
            items = r.json().get("message", {}).get("items", [])
            if items:
                return _parse_crossref(items[0])
    except Exception as e:
        log.warning(f"CrossRef URL lookup {url}: {e}")
    return None


def _mdpi_resolve(url: str) -> dict | None:
    """
    Resolve an MDPI article URL without scraping the page.
    Strategy 1: Search CrossRef by article number within the journal ISSN.
    Strategy 2: Filter CrossRef by ISSN + volume + issue, match by article number.
    Strategy 3: Try constructing the DOI directl