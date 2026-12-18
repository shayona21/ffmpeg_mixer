"""
ad_inputs.py: turn the uploaded AD files into an ordered list of audio files.

Accepts either
  * the ZIP the AD tool delivers (<name>_main.wav, <name>_overlap_1.wav and,
    when needed, <name>_overlap_2.wav), or
  * 1 to MAX_AD_FILES individual audio files (the same tracks, uploaded loose).

All tracks start at 00:00 and have been checked by hand so their lines don't
overlap, so the mixer simply adds them together into one AD track.
"""

import os
import re
import zipfile

import config

MAX_UNPACKED_BYTES = 8 * 1024 ** 3      # refuse a ZIP that unpacks to more than this


class AdInputError(ValueError):
    """The AD upload can't be used. The message is shown to the user."""


def _is_audio_member(name):
    base = name.rsplit("/", 1)[-1]
    return (not name.endswith("/") and not name.startswith("__MACOSX/")
            and not base.startswith(".")
            and os.path.splitext(base)[1].lower() in config.ALLOWED_AUDIO_EXT)


def _order_key(path):
    """main track first, then overlap_1, overlap_2 ..., then anything else by name."""
    stem = os.path.splitext(os.path.basename(path))[0].lower()
    if stem == "main" or stem.endswith("_main"):
        return (0, 0, stem)
    m = re.search(r"overlap[_\- ]?(\d+)$", stem)
    if m:
        return (1, int(m.group(1)), stem)
    return (2, 0, stem)


def _extract_zip(zip_path, dest_dir):
    """Extract the audio files of an AD ZIP into dest_dir. Returns their paths."""
    try:
        with zipfile.ZipFile(zip_path) as z:
            members = [i for i in z.infolist() if _is_audio_member(i.filename)]
            if not members:
                raise AdInputError("The AD ZIP has no audio files in it. Upload the ZIP the AD tool "
                                   "delivered (main and overlap .wav tracks).")
            if sum(i.file_size for i in members) > MAX_UNPACKED_BYTES:
                raise AdInputError("The AD ZIP is too large to unpack.")
            paths = []
            for n, info in enumerate(members):
                # Never trust names inside a ZIP: write to our own file names.
                base = os.path.basename(info.filename)
                safe = re.sub(r"[^A-Za-z0-9._-]+", "_", base) or f"track{n}.wav"
                out = os.path.join(dest_dir, f"zip{n}_{safe}")
                with z.open(info) as src, open(out, "wb") as dst:
                    while True:
                        chunk = src.read(16 * 1024 * 1024)
                        if not chunk:
                            break
                        dst.write(chunk)
                paths.append(out)
            return paths
    except zipfile.BadZipFile:
        raise AdInputError("The AD ZIP couldn't be opened. Upload it exactly as the AD tool delivered it.") from None


def save_ad_uploads(file_storages, in_dir):
    """
    Save the uploaded AD files (Werkzeug FileStorage objects) into in_dir and
    return the list of audio paths in track order (main, overlap_1, overlap_2).
    """
    uploads = [f for f in file_storages if f and f.filename]
    if not uploads:
        raise AdInputError("Please upload the AD audio: the AD tool's ZIP or its audio files.")

    zips = [f for f in uploads if os.path.splitext(f.filename)[1].lower() == ".zip"]
    if zips and len(uploads) > 1:
        raise AdInputError("Upload either the AD tool's ZIP on its own, or the audio files, not both.")

    paths = []
    if zips:
        zip_path = os.path.join(in_dir, "ad_upload.zip")
        zips[0].save(zip_path)
        paths = _extract_zip(zip_path, in_dir)
        os.remove(zip_path)
    else:
        for n, f in enumerate(uploads):
            ext = os.path.splitext(f.filename)[1].lower()
            if ext not in config.ALLOWED_AUDIO_EXT:
                raise AdInputError(f"Unsupported AD file type '{ext}' ({f.filename}).")
            base = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(f.filename))
            out = os.path.join(in_dir, f"ad{n}_{base}")
            f.save(out)
            paths.append(out)

    if len(paths) > config.MAX_AD_FILES:
        raise AdInputError(f"Got {len(paths)} AD audio files; at most {config.MAX_AD_FILES} "
                           f"(main + overlap tracks) can be mixed.")
    return sorted(paths, key=_order_key)


def track_label(path):
    """Readable name for logs: the original file name without our prefix."""
    return re.sub(r"^(zip|ad)\d+_", "", os.path.basename(path))
