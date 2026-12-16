"""
AD mixing pipeline (FFmpeg only).

probe -> decode original -> measure original loudness
-> AD: resample, declick, pad -> measure AD loudness -> match AD level to original
-> detect AD speech -> build duck envelope -> duck + mix
-> measure mix -> final loudness trim -> split L / R -> zip
"""

import json
import os
import zipfile
from array import array

import config
import envelope
from ffmpeg_utils import (FFmpegError, ffprobe_audio, measure_loudness,
                          detect_silences, run_ffmpeg, parse_loudnorm_json)

# (key, label, weight in overall progress)
STAGES = [
    ("probe",     "Checking files",                 2),
    ("extract",   "Reading episode audio",          8),
    ("measure_o", "Measuring episode loudness",    12),
    ("conform",   "Cleaning AD track (declick)",   14),
    ("measure_a", "Matching AD level",              8),
    ("detect",    "Finding AD speech",              5),
    ("envelope",  "Building duck envelope",         2),
    ("mix",       "Ducking and mixing",            12),
    ("measure_m", "Measuring mix loudness",        10),
    ("normalise", "Final loudness trim",           20),
    ("split",     "Writing Left / Right files",     5),
    ("package",   "Packaging downloads",            2),
]
_TOTAL = sum(w for _, _, w in STAGES)

PCM_CODEC = {16: "pcm_s16le", 24: "pcm_s24le", 32: "pcm_f32le"}


class MixError(RuntimeError):
    pass


class Progress:
    def __init__(self, callback):
        self.callback = callback
        self.done_weight = 0

    def stage(self, key):
        for k, label, w in STAGES:
            if k == key:
                self.cur_label, self.cur_weight = label, w
                break
        self.cur_done = False
        self.update(0.0)
        return self.update

    def update(self, frac):
        if self.cur_done:
            return
        frac = min(frac, 0.999) if frac < 1.0 else 1.0
        pct = 100.0 * (self.done_weight + self.cur_weight * frac) / _TOTAL
        self.callback(self.cur_label, round(pct, 1))
        if frac >= 1.0:
            self.done_weight += self.cur_weight
            self.cur_done = True


def _declick_filter():
    if not config.DECLICK_ENABLED:
        return "anull"
    return (f"adeclick=w={config.DECLICK_WINDOW_MS}:o={config.DECLICK_OVERLAP_PCT}"
            f":a={config.DECLICK_AR_ORDER}:t={config.DECLICK_THRESHOLD}:b={config.DECLICK_BURST}")


def run(job_dir, orig_path, ad_path, out_basename, on_progress, log):
    """Run the full mix. Returns a report dict with output file names."""
    work = os.path.join(job_dir, "work")
    out = os.path.join(job_dir, "output")
    os.makedirs(work, exist_ok=True)
    os.makedirs(out, exist_ok=True)
    prog = Progress(on_progress)
    warnings = []

    # 1. Probe + validate -------------------------------------------------
    cb = prog.stage("probe")
    try:
        v = ffprobe_audio(orig_path, 0)
    except FFmpegError as e:
        raise MixError(f"Could not read the original episode audio file: {e}")
    try:
        a = ffprobe_audio(ad_path, 0)
    except FFmpegError as e:
        raise MixError(f"Could not read the AD audio file: {e}")

    sr, dur = v["sample_rate"], v["duration"]
    log(f"Episode audio: {v['codec']}, {sr} Hz, {v['channels']} ch, {dur:.2f} s")
    log(f"AD audio: {a['codec']}, {a['sample_rate']} Hz, {a['channels']} ch, {a['duration']:.2f} s")

    if v["channels"] != 2:
        raise MixError(f"Episode audio has {v['channels']} channels. Only stereo is supported for now.")
    if a["duration"] > dur + config.AD_LONGER_TOLERANCE_S:
        raise MixError(f"AD audio ({a['duration']:.1f} s) is longer than the episode "
                       f"({dur:.1f} s). Check that the right files were uploaded.")
    if a["duration"] < dur:
        log(f"AD is {dur - a['duration']:.1f} s shorter than the episode; padding with silence at the end.")
    cb(1.0)

    # 2. Decode original audio (float, native sample rate) -----------------
    cb = prog.stage("extract")
    orig_wav = os.path.join(work, "original.wav")
    run_ffmpeg(["-i", orig_path, "-map", "0:a:0", "-vn",
                "-c:a", "pcm_f32le", orig_wav], dur, cb)

    # 3. Measure original loudness -> target ------------------------------
    cb = prog.stage("measure_o")
    orig_loud = measure_loudness(orig_wav, dur, cb)
    log(f"Episode loudness: {orig_loud['input_i']:.1f} LUFS, true peak "
        f"{orig_loud['input_tp']:.1f} dBTP, LRA {orig_loud['input_lra']:.1f} LU")
    if config.LOUDNESS_TARGET == "probe":
        target_i = orig_loud["input_i"]
        if target_i < -70:
            raise MixError("Episode audio appears to be silent; cannot probe a loudness target.")
    else:
        target_i = float(config.LOUDNESS_TARGET)
    target_i = max(-70.0, min(-5.0, target_i))
    log(f"Loudness target: {target_i:.1f} LUFS ({'probed' if config.LOUDNESS_TARGET == 'probe' else 'fixed'})")

    # 4. Clean AD: resample, remove clicks, centre in stereo, pad to episode length
    cb = prog.stage("conform")
    ad_wav = os.path.join(work, "ad.wav")
    if a["channels"] == 1:
        chan = "pan=stereo|c0=c0|c1=c0"          # mono AD -> centre, equal in L and R
    elif a["channels"] == 2:
        chan = "anull"
    else:
        chan = "pan=stereo|c0=FL|c1=FR"
        warnings.append(f"AD file has {a['channels']} channels; only front L/R were used.")
    # Declick runs before the mono->stereo pan (half the work) and before padding.
    run_ffmpeg(["-i", ad_path, "-map", "0:a:0",
                "-af", f"aresample={sr},{_declick_filter()},{chan},apad",
                "-t", f"{dur:.6f}", "-c:a", "pcm_f32le", ad_wav], dur, cb)
    if config.DECLICK_ENABLED:
        log(f"AD declicked (adeclick threshold {config.DECLICK_THRESHOLD})")

    # 5. Match AD level to the original BEFORE mixing ----------------------
    # Integrated loudness gates out silence, so this measures the AD speech.
    cb = prog.stage("measure_a")
    ad_loud = measure_loudness(ad_wav, dur, cb)
    if ad_loud["input_i"] < -69:
        ad_gain_db = 0.0
        warnings.append("AD track appears to be silent; its level was not adjusted.")
    else:
        ad_target = orig_loud["input_i"] + config.AD_LOUDNESS_OFFSET_LU
        ad_gain_db = ad_target - ad_loud["input_i"]
        log(f"AD loudness {ad_loud['input_i']:.1f} LUFS -> {ad_target:.1f} LUFS "
            f"(gain {ad_gain_db:+.1f} dB)")

    # 6. Detect AD speech --------------------------------------------------
    cb = prog.stage("detect")
    silences = detect_silences(ad_wav, dur, config.VAD_THRESHOLD_DB,
                               config.VAD_MIN_SILENCE_MS / 1000.0, cb)
    speech = envelope.speech_from_silences(silences, dur, config.MIN_SPEECH_MS / 1000.0)
    log(f"AD speech segments detected: {len(speech)}")
    if not speech:
        warnings.append("No AD speech was detected; the episode audio was not ducked.")

    # 7. Build envelope ----------------------------------------------------
    cb = prog.stage("envelope")
    ducks = envelope.build_ducks(
        speech, dur,
        attack_s=config.ATTACK_MS / 1000.0, release_s=config.RELEASE_MS / 1000.0,
        pre_roll_s=config.PRE_ROLL_MS / 1000.0, post_roll_s=config.POST_ROLL_MS / 1000.0,
        merge_gap_s=config.MERGE_GAP_MS / 1000.0)
    env = envelope.render_envelope(ducks, dur, config.DUCK_DEPTH_DB,
                                   config.ENVELOPE_RATE_HZ, config.RAMP_CURVE)
    env_path = os.path.join(work, "envelope.f32")
    envelope.write_f32le(env, env_path)
    gate = (envelope.render_gate(speech, dur, config.AD_GATE_PAD_MS / 1000.0,
                                 config.AD_GATE_FADE_MS / 1000.0, config.ENVELOPE_RATE_HZ)
            if config.AD_GATE_ENABLED else array("f", [1.0]) * len(env))
    gate_path = os.path.join(work, "gate.f32")
    envelope.write_f32le(gate, gate_path)
    ducked_s = sum(d.up_end - d.down_start for d in ducks)
    log(f"Ducks after merging: {len(ducks)} ({ducked_s:.1f} s of episode affected)")
    with open(os.path.join(work, "ducks.json"), "w") as f:
        json.dump([d.__dict__ for d in ducks], f, indent=1)
    cb(1.0)

    # 8. Duck + mix ----------------------------------------------------------
    cb = prog.stage("mix")
    mixed_wav = os.path.join(work, "mixed.wav")
    graph = (
        f"[2:a]aresample={sr},pan=stereo|c0=c0|c1=c0,apad[env];"
        f"[0:a][env]amultiply[duck];"
        f"[3:a]aresample={sr},pan=stereo|c0=c0|c1=c0,apad[gate];"
        f"[1:a]volume={ad_gain_db:.4f}dB[adv];"
        f"[adv][gate]amultiply[ad];"
        f"[duck][ad]amerge=inputs=2,pan=stereo|c0=c0+c2|c1=c1+c3[out]"
    )
    run_ffmpeg(["-i", orig_wav, "-i", ad_wav,
                "-f", "f32le", "-ar", str(config.ENVELOPE_RATE_HZ), "-ac", "1", "-i", env_path,
                "-f", "f32le", "-ar", str(config.ENVELOPE_RATE_HZ), "-ac", "1", "-i", gate_path,
                "-filter_complex", graph, "-map", "[out]",
                "-t", f"{dur:.6f}", "-c:a", "pcm_f32le", mixed_wav], dur, cb)

    # 8. Measure mix ---------------------------------------------------------
    cb = prog.stage("measure_m")
    mix_loud = measure_loudness(mixed_wav, dur, cb)
    log(f"Mix before normalising: {mix_loud['input_i']:.1f} LUFS, "
        f"true peak {mix_loud['input_tp']:.1f} dBTP")

    # 9. Normalise ------------------------------------------------------------
    # Preferred: one static gain change (exact, keeps the mix's dynamics).
    # If that gain would push true peak over the ceiling, fall back to
    # FFmpeg loudnorm, which limits peaks.
    cb = prog.stage("normalise")
    codec = PCM_CODEC.get(config.OUTPUT_BIT_DEPTH, "pcm_s24le")
    stereo_name = f"{out_basename}_AD_mix_stereo.wav"
    stereo_path = os.path.join(out, stereo_name)
    gain_db = target_i - mix_loud["input_i"]
    if mix_loud["input_tp"] + gain_db <= config.TRUE_PEAK_DB:
        norm_type = "static gain"
        log(f"Normalising with static gain {gain_db:+.2f} dB")
        run_ffmpeg(["-i", mixed_wav, "-af", f"volume={gain_db:.4f}dB",
                    "-c:a", codec, stereo_path], dur, cb)
    else:
        lra = max(1.0, min(config.LRA_MAX, mix_loud["input_lra"] + 1.0))
        ln = (f"loudnorm=I={target_i:.2f}:TP={config.TRUE_PEAK_DB}:LRA={lra:.1f}"
              f":measured_I={mix_loud['input_i']}:measured_TP={mix_loud['input_tp']}"
              f":measured_LRA={mix_loud['input_lra']}:measured_thresh={mix_loud['input_thresh']}"
              f":offset={mix_loud['target_offset']}:linear=true:print_format=json")
        stderr = run_ffmpeg(["-i", mixed_wav, "-af", f"{ln},aresample={sr}",
                             "-ar", str(sr), "-c:a", codec, stereo_path], dur, cb)
        norm_type = "loudnorm " + parse_loudnorm_json(stderr).get("normalization_type", "")
        w = (f"Reaching {target_i:.1f} LUFS needed {gain_db:+.1f} dB of gain, which would push "
             f"true peak above {config.TRUE_PEAK_DB} dBTP, so peaks were limited ({norm_type}). "
             f"Final loudness may differ slightly from the target.")
        warnings.append(w)
        log(w)

    # Verify the result
    final = measure_loudness(stereo_path, dur, None)
    log(f"Final mix: {final['input_i']:.1f} LUFS, true peak {final['input_tp']:.1f} dBTP")

    # 10. Split into Left / Right mono files --------------------------------
    cb = prog.stage("split")
    left_name = f"{out_basename}_AD_mix_L.wav"
    right_name = f"{out_basename}_AD_mix_R.wav"
    run_ffmpeg(["-i", stereo_path,
                "-filter_complex", "channelsplit=channel_layout=stereo[L][R]",
                "-map", "[L]", "-c:a", codec, os.path.join(out, left_name),
                "-map", "[R]", "-c:a", codec, os.path.join(out, right_name)], dur, cb)

    # 11. Report + zip --------------------------------------------------------
    cb = prog.stage("package")
    report = {
        "sample_rate": sr,
        "bit_depth": config.OUTPUT_BIT_DEPTH,
        "duration_s": round(dur, 3),
        "original_lufs": round(orig_loud["input_i"], 1),
        "original_true_peak": round(orig_loud["input_tp"], 1),
        "target_lufs": round(target_i, 1),
        "final_lufs": round(final["input_i"], 1),
        "final_true_peak": round(final["input_tp"], 1),
        "normalization_type": norm_type,
        "ad_original_lufs": round(ad_loud["input_i"], 1),
        "ad_gain_db": round(ad_gain_db, 1),
        "ad_segments": len(speech),
        "ducks": len(ducks),
        "ducked_seconds": round(ducked_s, 1),
        "settings": {
            "duck_depth_db": config.DUCK_DEPTH_DB, "attack_ms": config.ATTACK_MS,
            "release_ms": config.RELEASE_MS, "pre_roll_ms": config.PRE_ROLL_MS,
            "post_roll_ms": config.POST_ROLL_MS, "merge_gap_ms": config.MERGE_GAP_MS,
            "ad_loudness_offset_lu": config.AD_LOUDNESS_OFFSET_LU,
            "declick": _declick_filter(), "ad_gate": config.AD_GATE_ENABLED,
            "true_peak_db": config.TRUE_PEAK_DB,
        },
        "warnings": warnings,
        "files": {"stereo": stereo_name, "left": left_name, "right": right_name},
    }
    report_name = f"{out_basename}_AD_mix_report.json"
    with open(os.path.join(out, report_name), "w") as f:
        json.dump(report, f, indent=2)

    zip_name = f"{out_basename}_AD_mix.zip"
    with zipfile.ZipFile(os.path.join(out, zip_name), "w", zipfile.ZIP_STORED) as z:
        for name in (stereo_name, left_name, right_name, report_name):
            z.write(os.path.join(out, name), name)
    report["files"]["zip"] = zip_name
    cb(1.0)

    # Intermediates are large (float WAVs); remove them once done.
    for name in os.listdir(work):
        try:
            os.remove(os.path.join(work, name))
        except OSError:
            pass
    return report
