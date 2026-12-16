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
MAX_UPLOAD_GB = 10                 # per request (episode audio + AD)
MAX_CONCURRENT_JOBS = 1            # FFmpeg jobs running at once (per process)
JOB_TTL_HOURS = 24                 # job folders older than this are deleted

ALLOWED_AUDIO_EXT = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".aif", ".aiff"}

# ---------------------------------------------------------------------------
# Input handling
# ---------------------------------------------------------------------------
AD_LONGER_TOLERANCE_S = 2.0        # AD may be at most this much longer than the original
                                   # (a shorter AD is expected and padded with silence at the end)

# ---------------------------------------------------------------------------
# AD clean-up: click removal (FFmpeg adeclick)
# ---------------------------------------------------------------------------
DECLICK_ENABLED = True
DECLICK_WINDOW_MS = 55             # analysis window (10-100)
DECLICK_OVERLAP_PCT = 75           # window overlap (50-95)
DECLICK_AR_ORDER = 2               # autoregression order (0-25)
DECLICK_THRESHOLD = 2              # detection threshold (1-100); LOWER = more aggressive
DECLICK_BURST = 2                  # burst fusion (0-10); merges nearby clicks into one repair

# AD gate: mute the AD between detected lines. Removes clicks that sit in
# silence, which adeclick cannot repair (it needs surrounding signal).
AD_GATE_ENABLED = True
AD_GATE_PAD_MS = 150               # keep this much AD before/after each detected line
AD_GATE_FADE_MS = 10               # fade in/out at gate edges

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
# AD level (set BEFORE mixing)
# The AD track's integrated loudness is matched to the original episode's,
# then offset by this amount. 0 = AD speech as loud as the episode overall;
# negative = quieter AD.
# ---------------------------------------------------------------------------
AD_LOUDNESS_OFFSET_LU = 0.0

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
