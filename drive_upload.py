"""
drive_upload.py: copy finished AD Mixer outputs to Google Drive.

Same service account and Shared Drive as the AD / Dubbing tools
(zibanka-drive-uploader@zibanka-main.iam.gserviceaccount.com).

Layout created in Drive (folders are made on first use):
    <GDRIVE_ROOT_FOLDER_ID>/ad_mixer/<YYYY-MM-DD>/<episode>/<files>

The root must be in a Shared Drive with the service account as Content
manager: a service account has no storage of its own, so uploads into a
normal "My Drive" folder fail with storageQuotaExceeded.

A failed upload is logged and returns None; it never fails the job, and the
files stay downloadable from the tool until the job cleanup.
"""

import datetime
import logging
import mimetypes
import os

import config

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/drive"]
FOLDER_MIME = "application/vnd.google-apps.folder"
CHUNK = 16 * 1024 * 1024  # 16 MB resumable chunks; episode WAVs are large


def enabled():
    return bool(config.DRIVE_ENABLED and config.GDRIVE_ROOT_FOLDER_ID
                and os.path.exists(config.GDRIVE_SA_JSON))


def _service():
    # googleapiclient service objects are not thread-safe: build one per upload.
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    creds = service_account.Credentials.from_service_account_file(config.GDRIVE_SA_JSON, scopes=SCOPES)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def _folder(svc, name, parent_id):
    """Return the id of folder `name` under `parent_id`, creating it if needed."""
    safe = name.replace("\\", "\\\\").replace("'", "\\'")
    q = (f"name = '{safe}' and mimeType = '{FOLDER_MIME}' "
         f"and '{parent_id}' in parents and trashed = false")
    found = svc.files().list(
        q=q, fields="files(id)", pageSize=1,
        supportsAllDrives=True, includeItemsFromAllDrives=True,
    ).execute().get("files", [])
    if found:
        return found[0]["id"]
    meta = {"name": name, "mimeType": FOLDER_MIME, "parents": [parent_id]}
    return svc.files().create(body=meta, fields="id", supportsAllDrives=True).execute()["id"]


def upload_outputs(paths, job_name, progress_cb=None, tool="ad_mixer"):
    """
    Upload each file in `paths` to <root>/<tool>/<today>/<job_name>/.
    progress_cb(fraction) is called as bytes go up.
    Returns (folder_link, error_message). folder_link is None on failure.
    """
    if not enabled():
        return None, "Google Drive is not configured on this server (key file or folder ID missing)."
    try:
        from googleapiclient.http import MediaFileUpload

        svc = _service()
        today = datetime.date.today().isoformat()
        job_folder = _folder(svc, job_name, _folder(svc, today, _folder(svc, tool, config.GDRIVE_ROOT_FOLDER_ID)))

        total = sum(os.path.getsize(p) for p in paths) or 1
        done = 0
        for p in paths:
            size = os.path.getsize(p)
            mime = mimetypes.guess_type(p)[0] or "application/octet-stream"
            media = MediaFileUpload(p, mimetype=mime, resumable=True, chunksize=CHUNK)
            req = svc.files().create(
                body={"name": os.path.basename(p), "parents": [job_folder]},
                media_body=media, fields="id", supportsAllDrives=True,
            )
            resp = None
            while resp is None:
                status, resp = req.next_chunk()
                if status and progress_cb:
                    progress_cb((done + status.resumable_progress) / total)
            done += size
            if progress_cb:
                progress_cb(done / total)
            log.info("Uploaded %s to Drive (file id %s)", p, resp["id"])

        return f"https://drive.google.com/drive/folders/{job_folder}", None
    except Exception as e:  # noqa: BLE001
        log.exception("Drive upload failed for job %s", job_name)
        return None, f"Google Drive upload failed: {e}"
