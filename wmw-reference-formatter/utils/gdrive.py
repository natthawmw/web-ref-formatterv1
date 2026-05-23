"""
Google Drive helpers:
  - get_file_info  : metadata (name, parents, folder name)
  - download_docx  : export Google Doc as .docx to local path
  - upload_docx    : upload a local .docx to a Drive folder
"""
import os, re, io
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaFileUpload


def _drive(creds):
    return build("drive", "v3", credentials=creds)


def _extract_file_id(doc_url: str) -> str:
    m = re.search(r"/document/d/([a-zA-Z0-9_-]+)", doc_url)
    if not m:
        raise ValueError(f"Cannot extract file ID from URL: {doc_url}")
    return m.group(1)


def get_file_info(doc_url: str, creds) -> dict:
    """Return name, parents, and human-readable folder name."""
    file_id = _extract_file_id(doc_url)
    svc = _drive(creds)

    meta = svc.files().get(
        fileId=file_id,
        fields="id, name, parents"
    ).execute()

    folder_name = "My Drive"
    parents = meta.get("parents", [])
    if parents:
        try:
            folder = svc.files().get(fileId=parents[0], fields="name").execute()
            folder_name = folder.get("name", "My Drive")
        except Exception:
            pass

    return {
        "id":          meta["id"],
        "name":        meta.get("name", "document"),
        "parents":     parents,
        "folder_name": folder_name,
    }


def download_docx(doc_url: str, creds, output_dir: str) -> str:
    """
    Export the Google Doc as .docx and save locally.
    Returns the local file path.
    """
    file_id = _extract_file_id(doc_url)
    svc = _drive(creds)

    # Get filename
    meta = svc.files().get(fileId=file_id, fields="name").execute()
    safe_name = re.sub(r'[\\/:*?"<>|]', "_", meta.get("name", "document"))
    local_path = os.path.join(output_dir, f"{safe_name}_original.docx")

    request = svc.files().export_media(
        fileId=file_id,
        mimeType="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )

    with open(local_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()

    return local_path


def upload_docx(local_path: str, filename: str, parent_ids: list, creds) -> dict:
    """
    Upload a local .docx file to Google Drive.
    Returns dict with webViewLink, name, size_kb.
    """
    svc = _drive(creds)

    file_meta = {
        "name":    filename,
        "parents": parent_ids,
        "mimeType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
    media = MediaFileUpload(
        local_path,
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        resumable=True,
    )
    uploaded = svc.files().create(
        body=file_meta,
        media_body=media,
        fields="id, name, webViewLink, size",
        supportsAllDrives=True,
    ).execute()

    size_bytes = int(uploaded.get("size", 0))
    return {
        "name":        uploaded.get("name", filename),
        "webViewLink": uploaded.get("webViewLink", ""),
        "size_kb":     round(size_bytes / 1024, 1) 