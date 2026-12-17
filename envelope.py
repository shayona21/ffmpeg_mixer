"""
Duck envelope: from AD speech intervals to a gain curve for the original audio.

Pure Python, no audio I/O, so it can be unit-tested on its own.
"""

import math
import sys
from array import array
from dataclasses import dataclass


@dataclass
class Duck:
    speech_start: float      # first AD speech in this duck (s)
    speech_end: float        # last AD speech in this duck (s)
    down_start: float = 0.0  # ramp-down begins
    down_end: float = 0.0    # fully ducked
    up_start: float = 0.0    # ramp-up begins
    up_end: float = 0.0      # back to unity


def speech_from_silences(silences, duration, min_speech_s):
    """Complement silence intervals into speech intervals; drop tiny blips."""
    speech, cursor = [], 0.0
    for s, e in sorted(silences):
        if s > cursor:
            speech.append((cursor, s))
        cursor = max(cursor, e)
    if cursor < duration:
        speech.append((cursor, duration))
    return [(s, e) for s, e in speech if e - s >= min_speech_s]


def build_ducks(speech, duration, attack_s, release_s, pre_roll_s, post_roll_s, merge_gap_s):
    """Turn speech intervals into merged duck windows with ramp timings."""
    ducks = []
    for s, e in speech:
        if ducks:
            prev = ducks[-1]
            gap = s - prev.speech_end
            # Merge if the gap is short, or if the ramps would collide.
            prev_up_end = prev.speech_end + post_roll_s + release_s
            this_down_start = s - pre_roll_s - attack_s
            if gap < merge_gap_s or this_down_start <= prev_up_end:
                prev.speech_end = max(prev.speech_end, e)
                continue
        ducks.append(Duck(speech_start=s, speech_end=e))

    for d in ducks:
        d.down_end = max(0.0, d.speech_start - pre_roll_s)
        d.down_start = max(0.0, d.down_end - attack_s)
        d.up_start = min(duration, d.speech_end + post_roll_s)
        d.up_end = min(duration, d.up_start + release_s)
    return ducks


def _shape(x, curve):
    """0 -> 1 transition shape for x in [0, 1]."""
    if curve == "linear":
        return x
    return 0.5 - 0.5 * math.cos(math.pi * x)   # cosine S-curve


def render_ceiling_envelope(ducks, duration, rate_hz, gain_grid_db, grid_step_s, curve="cosine"):
    """
    Linear gain for the original audio (1.0 = unchanged), at rate_hz.

    Outside duck windows the gain is 1.0. Inside a window the gain is the
    ceiling reduction gain_grid_db (sampled every grid_step_s), scaled by a
    0 -> 1 -> 0 weight that fades the reduction in before the AD line and out
    after it. Scaling the dB value means the fades are smooth in dB.

    Returns (envelope, stats) where stats has the mean and max reduction (dB)
    applied while the AD is playing.
    """
    n = int(math.ceil(duration * rate_hz)) + 1
    env = array("f", [1.0]) * n
    g_last = len(gain_grid_db) - 1
    total, count, deepest = 0.0, 0, 0.0

    def idx(t):
        return max(0, min(n, int(round(t * rate_hz))))

    def gain_at(t):
        pos = t / grid_step_s
        k = int(pos)
        if k >= g_last:
            return gain_grid_db[g_last]
        a = pos - k
        return gain_grid_db[k] + a * (gain_grid_db[k + 1] - gain_grid_db[k])

    for d in ducks:
        a0, a1 = idx(d.down_start), idx(d.down_end)
        r0, r1 = idx(d.up_start), idx(d.up_end)
        for i in range(a0, r1):
            if i < a1:
                w = _shape((i - a0) / max(1, a1 - a0), curve)          # fade in
            elif i < r0:
                w = 1.0                                                # hold
            else:
                w = 1.0 - _shape((i - r0) / max(1, r1 - r0), curve)    # fade out
            g = w * gain_at(i / rate_hz)
            env[i] = 10 ** (g / 20.0)
            if a1 <= i < r0:
                total += g
                count += 1
                deepest = min(deepest, g)
    stats = {"mean_reduction_db": (total / count) if count else 0.0,
             "max_reduction_db": deepest}
    return env, stats


def render_gate(speech, duration, pad_s, fade_s, rate_hz):
    """
    AD gate: 1.0 inside (padded) speech, 0.0 elsewhere, with raised-cosine
    fades. Silences the AD between lines, removing clicks that sit in
    digital silence (where adeclick has no signal to model).
    """
    n = int(math.ceil(duration * rate_hz)) + 1
    gate = array("f", [0.0]) * n
    f = max(1, int(round(fade_s * rate_hz)))

    # Union of padded intervals, so fades never cut into neighbouring speech.
    padded = []
    for s, e in sorted(speech):
        s, e = max(0.0, s - pad_s), min(duration, e + pad_s)
        if padded and s <= padded[-1][1]:
            padded[-1][1] = max(padded[-1][1], e)
        else:
            padded.append([s, e])

    for s, e in padded:
        a = max(0, min(n, int(round(s * rate_hz))))
        b = max(0, min(n, int(round(e * rate_hz))))
        if b <= a:
            continue
        gate[a:b] = array("f", [1.0]) * (b - a)
        k_max = min(f, (b - a) // 2)
        for k in range(k_max):
            g = _shape((k + 1) / (k_max + 1), "cosine")
            gate[a + k] = g
            gate[b - 1 - k] = g
    return gate


def write_f32le(env, path):
    """Write the envelope as raw little-endian float32 for FFmpeg (-f f32le)."""
    out = array("f", env)
    if sys.byteorder != "little":
        out.byteswap()
    with open(path, "wb") as f:
        out.tofile(f)
