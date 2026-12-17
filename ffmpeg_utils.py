"""Thin wrappers around ffmpeg / ffprobe subprocess calls."""

import json
import re
import subprocess
import threading


class FFmpegError(RuntimeError):
    pass


def ffprobe_audio(path, stream_index=0):
    """Return sample_rate, channels and duration of one audio stream."""
    cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", f"a:{stream_index}",
        "-show_entries", "stream=sample_rate,channels,channel_layout,duration,codec_name",
        "-show_entries", "format=duration",
        "-of", "json", path,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise FFmpegError(f"ffprobe failed on {path}: {proc.stderr.strip()}")
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or []
    if not streams:
        raise FFmpegError(f"No audio stream found in {path}")
    s = streams[0]
    duration = s.get("duration")
    if duration in (None, "N/A"):
        duration = (data.get("format") or {}).get("duration")
    if duration in (None, "N/A"):
        raise FFmpegError(f"Could not read duration of {path}")
    return {
        "sample_rate": int(s["sample_rate"]),
        "channels": int(s["channels"]),
        "channel_layout": s.get("channel_layout", ""),
        "codec": s.get("codec_name", ""),
        "duration": float(duration),
    }


def run_ffmpeg(args, duration=None, progress_cb=None):
    """
    Run ffmpeg with the given arguments.

    If duration and progress_cb are given, progress_cb(fraction) is called
    as ffmpeg reports its position. Returns ffmpeg's stderr text.
    """
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y"]
    if progress_cb and duration:
        cmd += ["-progress", "pipe:1", "-nostats"]
    cmd += list(args)

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, bufsize=1)
    stderr_chunks = []

    def _drain_stderr():
        for line in proc.stderr:
            stderr_chunks.append(line)

    t = threading.Thread(target=_drain_stderr, daemon=True)
    t.start()

    for line in proc.stdout:
        if progress_cb and duration and line.startswith("out_time_us="):
            try:
                us = int(line.split("=", 1)[1])
                progress_cb(max(0.0, min(1.0, us / 1e6 / duration)))
            except ValueError:
                pass
    proc.wait()
    t.join()
    stderr = "".join(stderr_chunks)
    if proc.returncode != 0:
        tail = "\n".join(stderr.strip().splitlines()[-15:])
        raise FFmpegError(f"ffmpeg failed (exit {proc.returncode}):\n{tail}")
    if progress_cb:
        progress_cb(1.0)
    return stderr


def parse_loudnorm_json(stderr):
    """Extract the JSON block that loudnorm prints at the end of stderr."""
    start = stderr.rfind("{")
    end = stderr.rfind("}")
    if start == -1 or end == -1:
        raise FFmpegError("Could not find loudnorm measurement output")
    return json.loads(stderr[start:end + 1])


def measure_loudness(path, duration, progress_cb=None, input_args=None):
    """Integrated loudness, true peak, LRA and threshold (loudnorm pass 1)."""
    args = list(input_args or []) + ["-i", path, "-map", "0:a:0",
                                     "-af", "loudnorm=print_format=json",
                                     "-f", "null", "-"]
    stderr = run_ffmpeg(args, duration, progress_cb)
    m = parse_loudnorm_json(stderr)
    return {k: float(m[k]) for k in ("input_i", "input_tp", "input_lra", "input_thresh",
                                      "target_offset")}


_SIL_START = re.compile(r"silence_start:\s*(-?[\d.]+)")
_SIL_END = re.compile(r"silence_end:\s*(-?[\d.]+)")


def detect_silences(path, duration, threshold_db, min_silence_s, progress_cb=None):
    """Return a list of (start, end) silence intervals using silencedetect."""
    args = ["-i", path, "-map", "0:a:0",
            "-af", f"silencedetect=noise={threshold_db}dB:d={min_silence_s}",
            "-f", "null", "-"]
    stderr = run_ffmpeg(args, duration, progress_cb)
    silences, current = [], None
    for line in stderr.splitlines():
        ms = _SIL_START.search(line)
        if ms:
            current = max(0.0, float(ms.group(1)))
            continue
        me = _SIL_END.search(line)
        if me and current is not None:
            silences.append((current, float(me.group(1))))
            current = None
    if current is not None:              # silence runs to the end of the file
        silences.append((current, duration))
    return silences


_EBU_FRAME = re.compile(r"t:\s*([\d.]+)\s+TARGET:.*?M:\s*(-?[\d.]+)\s+S:\s*(-?[\d.]+)")


def measure_levels(path, duration, progress_cb=None):
    """
    EBU R128 measurement with the ebur128 filter, in one pass:
    integrated loudness, loudness range, true peak, and the momentary (400 ms)
    and short-term (3 s) loudness every 100 ms.

    Returns {"I", "LRA", "TP", "t", "M", "S"}. M and S are lists aligned with t
    (the END time of each measurement window, in seconds).
    """
    args = ["-v", "verbose", "-i", path, "-map", "0:a:0",
            "-af", "ebur128=peak=true:framelog=verbose", "-f", "null", "-"]
    stderr = run_ffmpeg(args, duration, progress_cb)

    t, m, s = [], [], []
    for line in stderr.splitlines():
        if "Parsed_ebur128" not in line or "TARGET:" not in line:
            continue
        hit = _EBU_FRAME.search(line)
        if hit:
            t.append(float(hit.group(1)))
            m.append(float(hit.group(2)))
            s.append(float(hit.group(3)))

    summary = stderr[stderr.rfind("Summary:"):]
    def grab(pattern):
        hit = re.search(pattern, summary)
        if not hit:
            raise FFmpegError(f"Could not parse ebur128 summary ({pattern})")
        return float(hit.group(1))

    return {
        "I": grab(r"I:\s*(-?[\d.]+|-inf)\s*LUFS") if "I:" in summary else -70.0,
        "LRA": grab(r"LRA:\s*(-?[\d.]+)\s*LU"),
        "TP": grab(r"Peak:\s*(-?[\d.]+|-inf)\s*dBFS"),
        "t": t, "M": m, "S": s,
    }
