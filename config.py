"""
AD Mixer configuration.

Every tunable value lives here. Duck values are standard broadcast starting
points and should be fine-tuned against the manual process.
"""

import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------
PORT = 5073
JOBS_DIR = os.path.join(BASE_DIR, "jobs")
MAX_UPLOAD_GB = 10                 # per request (video + AD)
MAX_CONCURRENT_JOBS = 1            # FFmpeg jobs running at once (per process)
JOB_TTL_HOURS = 24                 # job folders older than this are deleted

ALLOWED_VIDEO_EXT = {".mp4", ".mov", ".mkv", ".mxf", ".avi", ".webm", ".m4v", ".ts"}
ALLOWED_AUDIO_EXT = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".aif", ".aiff"}

# ---------------------------------------------------------------------------
# Input handling
# ---------------------------------------------------------------------------
VIDEO_AUDIO_STREAM_INDEX = 0       # which audio stream of the video to use (0 = first)
AD_LONGER_TOLERANCE_S = 2.0        # AD may be at most this much longer than the video
                                   # (shorter AD is padded with silence)

# ---------------------------------------------------------------------------
# Ducking (applied to the ORIGINAL audio while AD is speaking)
# ---------------------------------------------------------------------------
DUCK_DEPTH_DB = -10.0              # gain on the original during AD
ATTACK_MS = 300                    # ramp-down length
RELEASE_MS = 500                   # ramp-up length
PRE_ROLL_MS = 200                  # duck fully down this long before AD starts
POST_ROLL_MS = 200                 # stay ducked this long after AD ends
MERGE_GAP_MS = 1500                # AD cues closer than this share one duck
RAMP_CURVE = "cosine"              # "cosine" (S-curve) or "linear"; interpolated in dB

# AD speech detection (FFmpeg silencedetect on the AD track)
VAD_THRESHOLD_DB = -40.0           # below this = silence
VAD_MIN_SILENCE_MS = 300           # pauses shorter than this count as speech
MIN_SPEECH_MS = 100                # speech shorter than this is ignored

ENVELOPE_RATE_HZ = 1000            # resolution of the gain envelope (upsampled by FFmpeg)

# ---------------------------------------------------------------------------
# AD level
# ---------------------------------------------------------------------------
AD_GAIN_DB = 0.0                   # gain applied to the AD track before mixing

# ---------------------------------------------------------------------------
# Loudness normalisation (EBU R128 via FFmpeg loudnorm, two-pass, linear)
# ---------------------------------------------------------------------------
LOUDNESS_TARGET = "probe"          # "probe" = match original episode, or a number in LUFS e.g. -24.0
TRUE_PEAK_DB = -1.0                # true-peak ceiling (dBTP)
LRA_MAX = 20.0                     # cap for the loudness-range target

# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
OUTPUT_BIT_DEPTH = 24              # 16, 24 or 32 (32 = float); sample rate always matches original
