"""
AD Mixer configuration.

Every tunable value lives here. Ducking and level values are starting points
to be fine-tuned against the manual process.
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
MAX_AD_FILES = 3                   # AD tool output: main + up to 2 overlap tracks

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
# Level statistics of the original episode
# Measured as EBU R128 momentary loudness (400 ms windows, every 100 ms).
# Moments quieter than LEVEL_GATE_LUFS (silence, room tone) are ignored.
# ---------------------------------------------------------------------------
LEVEL_GATE_LUFS = -60.0
CEILING_PERCENTILE = 95            # reported only: "max" level = this percentile
CEILING_BELOW_DB = 5.0             # reported only (old rule: max level minus this)

# ---------------------------------------------------------------------------
# Ducking (applied to the ORIGINAL audio while AD is speaking)
# While AD plays, the original is kept at least MIN_SEPARATION_DB below the AD
# voice: anything louder than (AD level - MIN_SEPARATION_DB) is brought down to
# it. Quieter moments still get MIN_DUCK_DB, so every AD line has an audible
# dip. Outside AD lines the original is untouched.
# ---------------------------------------------------------------------------
MIN_SEPARATION_DB = 8.0            # background at least this far below the AD voice
MIN_DUCK_DB = 3.0                  # every AD line dips the background at least this much
MAX_REDUCTION_DB = 15.0            # never pull the original down by more than this
LOOKAHEAD_MS = 300                 # start reducing this early before a loud moment
GAIN_SMOOTH_MS = 500               # smoothing of the reduction curve (no pumping)

# Fade in/out of the ducking around each AD line
ATTACK_MS = 500                    # fade-in of the reduction
RELEASE_MS = 1000                  # fade-out of the reduction (longer = gentler recovery)
PRE_ROLL_MS = 200                  # reduction fully in this long before AD starts
POST_ROLL_MS = 300                 # hold this long after AD ends
MERGE_GAP_MS = 2000                # AD lines closer than this share one duck
RAMP_CURVE = "cosine"              # "cosine" (S-curve) or "linear"

# AD speech detection (FFmpeg silencedetect on the AD track)
VAD_THRESHOLD_DB = -40.0           # below this = silence
VAD_MIN_SILENCE_MS = 300           # pauses shorter than this count as speech
MIN_SPEECH_MS = 100                # speech shorter than this is ignored

ENVELOPE_RATE_HZ = 1000            # resolution of the gain envelope (upsampled by FFmpeg)

# ---------------------------------------------------------------------------
# AD level (set BEFORE mixing)
# The AD track's integrated loudness is set to the episode's MEDIAN momentary
# loudness (the level of a typical moment), plus this offset.
# 0 = AD as loud as a typical moment; negative = quieter AD.
# ---------------------------------------------------------------------------
AD_LOUDNESS_OFFSET_LU = 0.0

# ---------------------------------------------------------------------------
# Final loudness (EBU R128). Static gain; loudnorm only if peaks would exceed TRUE_PEAK_DB
# ---------------------------------------------------------------------------
LOUDNESS_TARGET = "probe"          # "probe" = match original episode, or a number in LUFS e.g. -24.0
FINAL_TOLERANCE_LU = 1.0           # final mix may differ from the target by this much
                                   # without any trim (keeps the original untouched
                                   # outside AD lines). 0 = always match exactly.
FINAL_ALLOW_BOOST = False          # False: the final trim may only LOWER the mix. Raising it
                                   # would lift the episode above the original outside AD lines.
TRUE_PEAK_DB = -1.0                # true-peak ceiling (dBTP)
LRA_MAX = 20.0                     # cap for the loudness-range target

# ---------------------------------------------------------------------------
# Google Drive (same service account + Shared Drive as the AD / Dubbing tools)
# Outputs go to <Shared Drive>/ad_mixer/<date>/<episode>/. Either value can be
# overridden with an environment variable of the same name.
# ---------------------------------------------------------------------------
DRIVE_ENABLED = True
GDRIVE_SA_JSON = os.environ.get("GDRIVE_SA_JSON", "/home/webserver/secrets/gdrive-sa.json")
GDRIVE_ROOT_FOLDER_ID = os.environ.get("GDRIVE_ROOT_FOLDER_ID", "0AEcbFjp43dkxUk9PVA")

# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
OUTPUT_BIT_DEPTH = 24              # 16, 24 or 32 (32 = float); sample rate always matches original
