"""
WMW Reference Formatter v2 — Local Desktop App
Flask server: open http://localhost:5000 after running run.bat
"""
import os, json, uuid, time
from flask import Flask, request, jsonify, render_template, send_from_directory
from dotenv import load_dotenv

load_dotenv()

from utils.google_auth import get_credentials
from utils.gdrive      import download_docx, upload_docx, get_file_info
from utils.parser      import extract_citations
from utils.resolver    import resolve_citations
from utils.zotero      import ZoteroManager
from utils.formatter   import build_output_files
from utils.styles      import get_styles

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "wmw-dev-key")

SESSIONS_DIR = os.path.join(os.path.dirname(__file__), "sessions")
DOWNLOADS_DIR = os.path.join(os.path.dirname(__file__), "downloads")
os.makedirs(SESSIONS_DIR, exist_ok=True)
os.makedirs(DOWNLOADS_DIR, exist_ok=True)


def save_session(data: dict) -> str:
    sid = str(uuid.uuid4())
    with open(os.path.join(SESSIONS_DIR, f"{sid}.json"), "w") as f:
        json.dump(data, f)
    return sid


def load_session(sid: str) -> dict:
    path = os.path.join(SESSIONS_DIR, f"{sid}.json")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


# ── UI ────────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/download/<filename>")
def download_file(filename):
    return send_from_directory(DOWNLOADS_DIR, filename, as_attachment=True)


# ── Styles ────────────────────────────────────────────────────────────────────

@app.route("/api/styles")
def list_styles():
    q = request.args.get("q", "")
    return jsonify(get_styles(q))


# ── Step 1: Process document (parse + resolve, return preview) ────────────────

@app.route("/api/process", methods=["POST"])
def process():
    t_start = time.time()
    data        = request.get_json()
    doc_url     = data.get("doc_url", "").strip()
    style_id    = data.get("style_id", "apa")
    format_hint = data.get("format_type", "auto")
    link_titles = data.get("link_titles", False)

    if "docs.google.com/document/d/" not in doc_url:
        return jsonify({"error": "Invalid Google Docs URL."}), 400

    try:
        creds = get_credentials()

        # Phase 1: Download .docx locally
        file_info = get_file_info(doc_url, creds)
        local_path = download_docx(doc_url, creds, DOWNLOADS_DIR)

        # Phase 2: Extract citations from .docx
        citations, detected_format, bib_entries, warnings = extract_citations(
            local_path, format_hint
        )

        if not citations and not bib_entries:
            return jsonify({
                "warning": "No citations detected. Check that citations use [R], [R,R], or [1][2] format.",
            }), 200

        # Phase 3: Resolve sources + Zotero
        zot = ZoteroManager(
            api_key      = os.environ["ZOTERO_API_KEY"],
            user_id      = os.environ["ZOTERO_USER_ID"],
            library_type = os.environ.get("ZOTERO_LIBRARY_TYPE", "user"),
            doc_tag      = file_info["name"],
        )
        resolved, pre_dedup_resolved, unverified = resolve_citations(citations, zot)

        def _ref_summary(r):
            return {
                "ref_id":  r["ref_id"],
                "title":   r.get("title", "(unknown title)"),
                "authors": ", ".join(r.get("authors", [])),
                "year":    r.get("year", ""),
                "journal": r.get("journal", ""),
                "doi":     r.get("doi", ""),
                "url":     r.get("url", ""),
                "status":  r.get("status", "verified"),
            }

        # Save state for Step 2
        sid = save_session({
            "doc_url":        doc_url,
            "local_path":     local_path,
            "style_id":       style_id,
            "detected_format": detected_format,
            "link_titles":    link_titles,
            "resolved":       resolved,
            "unverified":     unverified,
            "file_info":      file_info,
            "bib_entries":    bib_entries,
        })

        elapsed = round(time.time() - t_start, 1)

        return jsonify({
            "session_id":      sid,
            "citations_found": len(citations),
            "resolved_count":  len(resolved),
            "unverified":      unverified,
            "detected_format": detected_format,
            "format_warnings": warnings,
            "elapsed":         elapsed,
            # Stage 1: raw bibliography entries parsed from the document
            "bib_count":    len(bib_entries),
            "bib_preview":  [{"text": b.get("text", ""), "url": b.get("url", ""), "doi": b.get("doi", "")}
                             for b in bib_entries],
            # Stage 2: all resolved before deduplication
            "raw_resolved_count":   len(pre_dedup_resolved),
            "raw_resolved_preview": [_ref_summary(r) for r in pre_dedup_resolved],
            # Stage 3: final deduplicated list
            "preview": [_ref_summary(r) for r in resolved],
        })

    except PermissionError:
        return jsonify({"error": "Cannot access the document. Share it with the service account email first."}), 403
    except KeyError as e:
        return jsonify({"error": f"Missing config: {e}. Check your .env file."}), 500
    except Exception as e:
        app.logger.exception("Process error")
        return jsonify({"error": f"Processing failed: {e}"}), 500


# ── Step 2: Upload (format + upload both files to Drive) ──────────────────────

@app.route("/api/upload", methods=["POST"])
def upload():
    t_start = time.time()
    data = request.get_json()
    sid  = data.get("session_id", "")

    state = load_session(sid)
    if not state:
        return jsonify({"error": "Session expired. Please reprocess the document."}), 400

    try:
        creds = get_credentials()

        zot = ZoteroManager(
            api_key      = os.environ["ZOTERO_API_KEY"],
            user_id      = os.environ["ZOTERO_USER_ID"],
            library_type = os.environ.get("ZOTERO_LIBRARY_TYPE", "user"),
            doc_tag      = state["file_info"]["name"],
        )

        # Phase 4: Build two .docx output files
        ref_linked_path, clean_copy_path = build_output_files(
            local_path      = state["local_path"],
            resolved        = state["resolved"],
            style_id        = state["style_id"],
            detected_format = state["detected_format"],
            link_titles     = state["link_titles"],
            zot             = zot,
            output_dir      = DOWNLOADS_DIR,
            orig_name       = state["file_info"]["name"],
        )

        # Phase 5: Upload both files to same Drive folder (falls back to local if quota error)
        parent_ids   = state["file_info"].get("parents", [])
        drive_warning = None

        def _try_upload(local_path, filename):
            try:
                return upload_docx(local_path, filename, parent_ids, creds)
            except Exception as e:
                err = str(e)
                if "storageQuotaExceeded" in err or "quota" in err.lower():
                    return None   # handled below as local-only
                raise

        ref_linked_name = os.path.basename(ref_linked_path)
        clean_copy_name = os.path.basename(clean_copy_path)

        ref_linked_drive  = _try_upload(ref_linked_path, ref_linked_name)
        clean_copy_drive  = _try_upload(clean_copy_path, clean_copy_name)

        if ref_linked_drive is None or clean_copy_drive is None:
            drive_warning = (
                "Google Drive upload failed: the service account has no storage quota. "
                "Use the local download links below, or move your document to a Shared Drive "
    