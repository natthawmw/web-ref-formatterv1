"""
Zotero — deduplication, entry creation, tagging, bibliography and
in-text citation generation.

Connects to the local Zotero desktop app (localhost:23119) first so the
full CSL processor is available for every style.  Falls back to the web
API if the desktop is not running.
"""
import re, html, logging
from pyzotero import zotero

log = logging.getLogger(__name__)


class ZoteroManager:
    def __init__(self, api_key: str, user_id: str, library_type: str = "user", doc_tag: str = ""):
        self.api_key      = api_key
        self.user_id      = user_id
        self.library_type = library_type
        self.doc_tag      = doc_tag
        self._cache: dict       = {}   # doi/pmid/title → zotero key
        self._cite_cache: dict  = {}   # (frozenset(keys), style) → citation string

        # Try local Zotero desktop first
        try:
            local_zot = zotero.Zotero(user_id, library_type, local=True)
            local_zot.items(limit=1)          # connectivity test
            self.zot = local_zot
            self._local = True
            log.info("Connected to local Zotero desktop (localhost:23119)")
        except Exception:
            self.zot = zotero.Zotero(user_id, library_type, api_key)
            self._local = False
            log.info("Local Zotero not available — using web API")

    # ── Library lookup / creation ──────────────────────────────────────────────

    def find_or_create(self, meta: dict) -> str:
        cache_key = meta.get("doi") or meta.get("pmid") or meta.get("title", "")[:60]
        if cache_key in self._cache:
            return self._cache[cache_key]

        key = None
        if meta.get("doi"):
            key = self._search_doi(meta["doi"])
        if not key and meta.get("pmid"):
            key = self._search_pmid(meta["pmid"])
        if not key and meta.get("title"):
            key = self._search_title(meta["title"])
        if not key:
            key = self._create(meta)

        if key:
            self._tag_entry(key)
            self._cache[cache_key] = key
        return key or ""

    def _search_doi(self, doi: str) -> str | None:
        try:
            for item in self.zot.items(q=doi, limit=5):
                if item["data"].get("DOI", "").lower() == doi.lower():
                    return item["data"]["key"]
        except Exception as e:
            log.warning(f"Zotero DOI search: {e}")
        return None

    def _search_pmid(self, pmid: str) -> str | None:
        try:
            for item in self.zot.items(q=pmid, limit=5):
                extra = item["data"].get("extra", "")
                url   = item["data"].get("url", "")
                if pmid in extra or pmid in url:
                    return item["data"]["key"]
        except Exception as e:
            log.warning(f"Zotero PMID search: {e}")
        return None

    def _search_title(self, title: str) -> str | None:
        try:
            for item in self.zot.items(q=title[:80], limit=5):
                stored = item["data"].get("title", "").lower()[:60]
                query  = title.lower()[:60]
                if stored and (stored in query or query in stored):
                    return item["data"]["key"]
        except Exception as e:
            log.warning(f"Zotero title search: {e}")
        return None

    def _create(self, meta: dict) -> str | None:
        try:
            template = self.zot.item_template("journalArticle")
            template["title"]            = meta.get("title", "")
            template["publicationTitle"] = meta.get("journal", "")
            template["volume"]           = meta.get("volume", "")
            template["issue"]            = meta.get("issue", "")
            template["pages"]            = meta.get("pages", "")
            template["DOI"]              = meta.get("doi", "")
            template["url"]              = meta.get("url", "")
            template["date"]             = meta.get("year", "")
            if meta.get("pmid"):
                template["extra"] = f"PMID: {meta['pmid']}"
            template["creators"] = []
            for a in meta.get("authors", []):
                if "," in a:
                    last, first = a.split(",", 1)
                    template["creators"].append({
                        "creatorType": "author",
          