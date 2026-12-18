"""
AD mixing pipeline (FFmpeg only).

probe -> decode original -> measure original levels (I, P95, median)
-> AD: resample, declick, pad/trim -> measure AD -> set AD level to episode median
-> detect AD speech -> duck envelope (background kept MIN_SEPARATION_DB under the AD) + AD gate -> duck + mix
-> measure mix -> final loudness trim -> verify + level graph -> split L / R -> zip
"""

import json
import os
import zipfile
from array import array

import ad_inputs
import config
import drive_upload
import envelope
import levelplot
import levelviewer
import levels
from ffmpeg_utils import (FFmpegError, ffprobe_audio, measure_loudness, measure_levels,
                          detect_silences, run_ffmpeg, parse_loudnorm_json)

# (key, label, weight in overall progress)
STAGES = [
    ("probe",     "Checking files",                 2),
    ("extract",   "Reading episode audio",          7),
    ("measure_o", "Measuring episode levels",      11),
    ("conform",   "Cleaning AD track (declick)",   13),
    ("measure_a", "Setting AD level",               7),
    ("detect",    "Finding AD speech",              5),
    ("envelope",  "Building ducking curve",         4),
    ("mix",       "Ducking and mixing",            11),
    ("measure_m", "Measuring mix loudness",        10),
    ("normalise", "Final loudness trim",           12),
    ("verify",    "Checking final levels",         10),
    ("split",     "Writing Left / Right files",     5),
    ("package",   "Packaging downloads",            3),
    ("drive",     "Uploading to Google Drive",     10),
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


def run(job_dir, orig_path, ad_paths, out_basename, on_progress, log):
    """
    Run the full mix. ad_paths is one path or a list of 1-3 AD tracks
    (main + overlap tracks from the AD tool); they are summed into one AD track.
    Returns a report dict with output file names.
    """
    if isinstance(ad_paths, str):
        ad_paths = [ad_paths]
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
    ad_info = []
    for p in ad_paths:
        try:
            ad_info.append(ffprobe_audio(p, 0))
        except FFmpegError as e:
            raise MixError(f"Could not read the AD audio file {ad_inputs.track_label(p)}: {e}")

    sr, dur = v["sample_rate"], v["duration"]
    log(f"Episode audio: {v['codec']}, {sr} Hz, {v['channels']} ch, {dur:.2f} s")
    if v["channels"] != 2:
        raise MixError(f"Episode audio has {v['channels']} channels. Only stereo is supported for now.")

    # Every AD track is conformed to the episode length: a longer one is
    # trimmed at the end, a shorter one padded with silence (see step 4).
    for p, a in zip(ad_paths, ad_info):
        note = ""
        if a["duration"] > dur + 0.05:
            note = f"; {a['duration'] - dur:.1f} s longer than the episode, end trimmed"
        elif a["duration"] < dur - 0.05:
            note = f"; {dur - a['duration']:.1f} s shorter, padded with silence"
        log(f"AD track {ad_inputs.track_label(p)}: {a['codec']}, {a['sample_rate']} Hz, "
            f"{a['channels']} ch, {a['duration']:.2f} s{note}")
    if len(ad_paths) > 1:
        log(f"{len(ad_paths)} AD tracks will be added together into one AD track.")
    cb(1.0)

    # 2. Decode original audio (float, native sample rate) -----------------
    cb = prog.stage("extract")
    orig_wav = os.path.join(work, "original.wav")
    run_ffmpeg(["-i", orig_path, "-map", "0:a:0", "-vn",
                "-c:a", "pcm_f32le", orig_wav], dur, cb)

    # 3. Measure original levels -------------------------------------------
    cb = prog.stage("measure_o")
    orig = measure_levels(orig_wav, dur, cb)
    if orig["I"] < -69:
        raise MixError("Episode audio appears to be silent; cannot measure its levels.")
    orig_grid = levels.centred_grid(orig["t"], orig["M"], dur)
    stats = levels.episode_stats(orig_grid, config.LEVEL_GATE_LUFS,
                                 config.CEILING_PERCENTILE, config.CEILING_BELOW_DB)
    if stats is None:
        raise MixError("Episode audio is too quiet to measure (everything below "
                       f"{config.LEVEL_GATE_LUFS} LUFS).")
    log(f"Episode: integrated {orig['I']:.1f} LUFS, true peak {orig['TP']:.1f} dBTP, "
        f"LRA {orig['LRA']:.1f} LU")
    log(f"Episode levels (momentary): P{config.CEILING_PERCENTILE} {stats['max_level']:.1f} LUFS, "
        f"median {stats['median']:.1f} LUFS")

    if config.LOUDNESS_TARGET == "probe":
        target_i = orig["I"]
    else:
        target_i = float(config.LOUDNESS_TARGET)
    target_i = max(-70.0, min(-5.0, target_i))

    # 4. Clean AD and combine its tracks into one --------------------------
    # Each track: resample, remove clicks, centre in stereo, pad. Then the
    # tracks are summed (amix without normalisation, i.e. a plain sum: they
    # don't overlap, so nothing is attenuated) and cut to the episode length.
    cb = prog.stage("conform")
    ad_wav = os.path.join(work, "ad.wav")
    inputs, chains, labels = [], [], []
    for n, (p, a) in enumerate(zip(ad_paths, ad_info)):
        if a["channels"] == 1:
            chan = "pan=stereo|c0=c0|c1=c0"          # mono AD -> centre, equal in L and R
        elif a["channels"] == 2:
            chan = "anull"
        else:
            chan = "pan=stereo|c0=FL|c1=FR"
            warnings.append(f"AD file {ad_inputs.track_label(p)} has {a['channels']} channels; "
                            f"only front L/R were used.")
        inputs += ["-i", p]
        # Declick before the mono->stereo pan (half the work) and before padding.
        chains.append(f"[{n}:a:0]aresample={sr},{_declick_filter()},{chan},apad[t{n}]")
        labels.append(f"[t{n}]")
    if len(ad_paths) == 1:
        graph = chains[0] + ";[t0]anull[ad]"
    else:
        graph = ";".join(chains) + f";{''.join(labels)}amix=inputs={len(ad_paths)}:duration=first:normalize=0[ad]"
    run_ffmpeg(inputs + ["-filter_complex", graph, "-map", "[ad]",
                         "-t", f"{dur:.6f}", "-c:a", "pcm_f32le", ad_wav], dur, cb)
    if config.DECLICK_ENABLED:
        log(f"AD declicked (adeclick threshold {config.DECLICK_THRESHOLD})")

    # 5. Set AD level to the episode's MEDIAN level, before mixing -----------
    # Integrated loudness gates out silence, so this measures the AD speech.
    cb = prog.stage("measure_a")
    ad = measure_levels(ad_wav, dur, cb)
    ad_target = stats["median"] + config.AD_LOUDNESS_OFFSET_LU
    if ad["I"] < -69:
        ad_gain_db = 0.0
        warnings.append("AD track appears to be silent; its level was not adjusted.")
    else:
        ad_gain_db = ad_target - ad["I"]
        log(f"AD loudness {ad['I']:.1f} LUFS -> {ad_target:.1f} LUFS "
            f"(episode median {stats['median']:.1f} {config.AD_LOUDNESS_OFFSET_LU:+.1f} LU; "
            f"gain {ad_gain_db:+.1f} dB)")

    # 6. Detect AD speech --------------------------------------------------
    cb = prog.stage("detect")
    silences = detect_silences(ad_wav, dur, config.VAD_THRESHOLD_DB,
                               config.VAD_MIN_SILENCE_MS / 1000.0, cb)
    speech = envelope.speech_from_silences(silences, dur, config.MIN_SPEECH_MS / 1000.0)
    log(f"AD speech segments detected: {len(speech)}")
    if not speech:
        warnings.append("No AD speech was detected; the episode audio was not ducked.")

    # 7. Ceiling-ducking curve + AD gate -------------------------------------
    cb = prog.stage("envelope")
    ducks = envelope.build_ducks(
        speech, dur,
        attack_s=config.ATTACK_MS / 1000.0, release_s=config.RELEASE_MS / 1000.0,
        pre_roll_s=config.PRE_ROLL_MS / 1000.0, post_roll_s=config.POST_ROLL_MS / 1000.0,
        merge_gap_s=config.MERGE_GAP_MS / 1000.0)
    # Background limit while AD plays: MIN_SEPARATION_DB below the AD voice.
    # Louder background is brought down to it; quieter background still gets
    # MIN_DUCK_DB so every AD line has an audible dip.
    duck_threshold = ad_target - config.MIN_SEPARATION_DB
    log(f"Background limit under AD: {duck_threshold:.1f} LUFS (AD level {ad_target:.1f} - "
        f"{config.MIN_SEPARATION_DB:.0f} dB); minimum dip {config.MIN_DUCK_DB:.0f} dB, "
        f"maximum {config.MAX_REDUCTION_DB:.0f} dB")
    gain_grid = levels.ceiling_gain_db(
        orig_grid, duck_threshold, config.LEVEL_GATE_LUFS, config.MAX_REDUCTION_DB,
        config.LOOKAHEAD_MS / 1000.0, config.GAIN_SMOOTH_MS / 1000.0, config.MIN_DUCK_DB)
    env, duck_stats = envelope.render_ceiling_envelope(
        ducks, dur, config.ENVELOPE_RATE_HZ, gain_grid, levels.FRAME_S, config.RAMP_CURVE)
    env_path = os.path.join(work, "envelope.f32")
    envelope.write_f32le(env, env_path)
    gate = (envelope.render_gate(speech, dur, config.AD_GATE_PAD_MS / 1000.0,
                                 config.AD_GATE_FADE_MS / 1000.0, config.ENVELOPE_RATE_HZ)
            if config.AD_GATE_ENABLED else array("f", [1.0]) * len(env))
    gate_path = os.path.join(work, "gate.f32")
    envelope.write_f32le(gate, gate_path)
    ducked_s = sum(d.up_end - d.down_start for d in ducks)
    log(f"Duck windows: {len(ducks)} ({ducked_s:.1f} s). Reduction while AD plays: "
        f"average {duck_stats['mean_reduction_db']:.1f} dB, "
        f"deepest {duck_stats['max_reduction_db']:.1f} dB (0 = unchanged)")
    cb(1.0)

    # 8. Duck + mix ----------------------------------------------------------
    cb = prog.stage("mix")
    mixed_wav = os.path.join(work, "mixed.wav")
    graph = (
        f"[2:a]aresample={sr},pan=stereo|c0=c0|c1=c0,apad[env];"
        f"[0:a][env]amultiply,asplit=2[duck][duckonly];"
        f"[3:a]aresample={sr},pan=stereo|c0=c0|c1=c0,apad[gate];"
        f"[1:a]volume={ad_gain_db:.4f}dB[adv];"
        f"[adv][gate]amultiply[ad];"
        f"[duck][ad]amerge=inputs=2,pan=stereo|c0=c0+c2|c1=c1+c3[out]"
    )
    ducked_wav = os.path.join(work, "ducked_original.wav")
    run_ffmpeg(["-i", orig_wav, "-i", ad_wav,
                "-f", "f32le", "-ar", str(config.ENVELOPE_RATE_HZ), "-ac", "1", "-i", env_path,
                "-f", "f32le", "-ar", str(config.ENVELOPE_RATE_HZ), "-ac", "1", "-i", gate_path,
                "-filter_complex", graph, "-map", "[out]",
                "-t", f"{dur:.6f}", "-c:a", "pcm_f32le", mixed_wav,
                "-map", "[duckonly]", "-t", f"{dur:.6f}", "-c:a", "pcm_f32le", ducked_wav], dur, cb)

    # 9. Measure mix ---------------------------------------------------------
    cb = prog.stage("measure_m")
    mix = measure_levels(mixed_wav, dur, cb)
    log(f"Mix before final trim: {mix['I']:.1f} LUFS, true peak {mix['TP']:.1f} dBTP")

    # 10. Final loudness trim -------------------------------------------------
    # Ducking loud passages lowers the mix's integrated loudness slightly.
    # Re-raising the whole mix would make the original louder everywhere
    # outside the AD lines, so the trim is only applied when the mix falls
    # outside the tolerance, and only by the minimum needed to get back in.
    # Preferred: one static gain (exact, keeps the mix's dynamics). If that
    # would push true peak over the limit, fall back to loudnorm (limits peaks).
    cb = prog.stage("normalise")
    codec = PCM_CODEC.get(config.OUTPUT_BIT_DEPTH, "pcm_s24le")
    stereo_name = f"{out_basename}_AD_mix_stereo.wav"
    stereo_path = os.path.join(out, stereo_name)
    off = target_i - mix["I"]
    tol = config.FINAL_TOLERANCE_LU
    gain_db = 0.0 if abs(off) <= tol else off - tol * (1 if off > 0 else -1)
    if gain_db > 0 and not config.FINAL_ALLOW_BOOST:
        # Raising the whole mix would make the episode louder than the original
        # everywhere outside the AD lines, undoing the ducking. Don't; warn.
        w = (f"The mix is {off:.1f} LU quieter than the original episode (ducking removed "
             f"loudness). It was not raised, so the episode outside AD lines stays identical to "
             f"the original. Set FINAL_ALLOW_BOOST = True in config.py to raise it.")
        warnings.append(w)
        log(w)
        gain_db = 0.0
    if mix["TP"] + gain_db <= config.TRUE_PEAK_DB:
        norm_type = "none (within tolerance)" if gain_db == 0 else "static gain"
        log(f"Mix is {-off:+.2f} LU from target (tolerance ±{tol}); final trim {gain_db:+.2f} dB")
        run_ffmpeg(["-i", mixed_wav, "-af", f"volume={gain_db:.4f}dB",
                    "-c:a", codec, stereo_path], dur, cb)
    else:
        ml = measure_loudness(mixed_wav, dur, None)
        lra = max(1.0, min(config.LRA_MAX, ml["input_lra"] + 1.0))
        ln = (f"loudnorm=I={mix['I'] + gain_db:.2f}:TP={config.TRUE_PEAK_DB}:LRA={lra:.1f}"
              f":measured_I={ml['input_i']}:measured_TP={ml['input_tp']}"
              f":measured_LRA={ml['input_lra']}:measured_thresh={ml['input_thresh']}"
              f":offset={ml['target_offset']}:linear=true:print_format=json")
        stderr = run_ffmpeg(["-i", mixed_wav, "-af", f"{ln},aresample={sr}",
                             "-ar", str(sr), "-c:a", codec, stereo_path], dur, cb)
        norm_type = "loudnorm " + parse_loudnorm_json(stderr).get("normalization_type", "")
        w = (f"Reaching {mix['I'] + gain_db:.1f} LUFS needed {gain_db:+.1f} dB of gain, which would push "
             f"true peak above {config.TRUE_PEAK_DB} dBTP, so peaks were limited ({norm_type}). "
             f"Final loudness may differ slightly from the target.")
        warnings.append(w)
        log(w)

    # Ducked original WITHOUT AD, for checking the ducking on its own.
    ducked_name = f"{out_basename}_ducked_original_no_AD.wav"
    ducked_path = os.path.join(out, ducked_name)
    # No final trim here: identical to the original everywhere except under AD.
    run_ffmpeg(["-i", ducked_wav, "-c:a", codec, ducked_path], dur, None)

    # 11. Verify + level graph -------------------------------------------------
    cb = prog.stage("verify")
    final = measure_levels(stereo_path, dur, lambda f: cb(f * 0.6))
    ducked = measure_levels(ducked_path, dur, lambda f: cb(0.6 + f * 0.4))
    ducked_grid = levels.centred_grid(ducked["t"], ducked["M"], dur)
    log(f"Final mix: {final['I']:.1f} LUFS, true peak {final['TP']:.1f} dBTP")
    # AD at its mixing level (measured AD + the gain applied), with gaps where
    # the AD is silent (more than 25 LU below its own integrated loudness).
    ad_raw = levels.centred_grid(ad["t"], ad["M"], dur)
    ad_floor = ad["I"] - 25.0
    ad_grid = [m + ad_gain_db if m > ad_floor else None for m in ad_raw]
    plot_name = f"{out_basename}_AD_mix_levels.svg"
    levelplot.write_svg(os.path.join(out, plot_name), dur, orig_grid, ducked_grid, ad_grid,
                        ad_target, duck_threshold, speech)
    viewer_name = f"{out_basename}_AD_mix_levels.html"
    levelviewer.write_html(os.path.join(out, viewer_name), out_basename, dur, orig_grid,
                           ducked_grid, ad_grid, ad_target, duck_threshold, speech,
                           levels.FRAME_S)

    # 12. Split into Left / Right mono files --------------------------------
    cb = prog.stage("split")
    left_name = f"{out_basename}_AD_mix_L.wav"
    right_name = f"{out_basename}_AD_mix_R.wav"
    run_ffmpeg(["-i", stereo_path,
                "-filter_complex", "channelsplit=channel_layout=stereo[L][R]",
                "-map", "[L]", "-c:a", codec, os.path.join(out, left_name),
                "-map", "[R]", "-c:a", codec, os.path.join(out, right_name)], dur, cb)

    # 13. Report + zip --------------------------------------------------------
    cb = prog.stage("package")
    report = {
        "sample_rate": sr,
        "bit_depth": config.OUTPUT_BIT_DEPTH,
        "duration_s": round(dur, 3),
        "original_lufs": round(orig["I"], 1),
        "original_true_peak": round(orig["TP"], 1),
        "episode_max_level": round(stats["max_level"], 1),
        "duck_threshold": round(duck_threshold, 1),
        "duck_threshold": round(duck_threshold, 1),
        "episode_median": round(stats["median"], 1),
        "target_lufs": round(target_i, 1),
        "final_lufs": round(final["I"], 1),
        "final_true_peak": round(final["TP"], 1),
        "final_trim_db": round(gain_db, 2),
        "normalization_type": norm_type,
        "ad_files": [ad_inputs.track_label(p) for p in ad_paths],
        "ad_original_lufs": round(ad["I"], 1),
        "ad_target_lufs": round(ad_target, 1),
        "ad_gain_db": round(ad_gain_db, 1),
        "ad_segments": len(speech),
        "ducks": len(ducks),
        "ducked_seconds": round(ducked_s, 1),
        "mean_reduction_db": round(duck_stats["mean_reduction_db"], 1),
        "max_reduction_db": round(duck_stats["max_reduction_db"], 1),
        "settings": {
            "max_reduction_db": config.MAX_REDUCTION_DB,
            "min_separation_db": config.MIN_SEPARATION_DB,
            "min_duck_db": config.MIN_DUCK_DB,
            "lookahead_ms": config.LOOKAHEAD_MS, "gain_smooth_ms": config.GAIN_SMOOTH_MS,
            "attack_ms": config.ATTACK_MS, "release_ms": config.RELEASE_MS,
            "pre_roll_ms": config.PRE_ROLL_MS, "post_roll_ms": config.POST_ROLL_MS,
            "merge_gap_ms": config.MERGE_GAP_MS,
            "ad_loudness_offset_lu": config.AD_LOUDNESS_OFFSET_LU,
            "declick": _declick_filter(), "ad_gate": config.AD_GATE_ENABLED,
            "true_peak_db": config.TRUE_PEAK_DB,
        },
        "warnings": warnings,
        "files": {"stereo": stereo_name, "left": left_name, "right": right_name,
                  "plot": plot_name, "viewer": viewer_name,
                  "ducked": ducked_name},
    }
    report_name = f"{out_basename}_AD_mix_report.json"
    with open(os.path.join(out, report_name), "w") as f:
        json.dump(report, f, indent=2)

    zip_name = f"{out_basename}_AD_mix.zip"
    with zipfile.ZipFile(os.path.join(out, zip_name), "w", zipfile.ZIP_STORED) as z:
        for name in (stereo_name, left_name, right_name, ducked_name, viewer_name, plot_name, report_name):
            z.write(os.path.join(out, name), name)
    report["files"]["zip"] = zip_name
    cb(1.0)

    # 14. Upload to Google Drive (never fails the job) -----------------------
    cb = prog.stage("drive")
    report["drive_link"] = None
    if config.DRIVE_ENABLED:
        link, err = drive_upload.upload_outputs(
            [os.path.join(out, n) for n in (stereo_name, left_name, right_name, ducked_name,
                                            viewer_name, plot_name, report_name)],
            job_name=out_basename, progress_cb=cb)
        if link:
            report["drive_link"] = link
            log(f"Uploaded to Google Drive: {link}")
        else:
            warnings.append(f"{err} The files can still be downloaded below.")
            log(err)
    cb(1.0)

    # Intermediates are large (float WAVs); remove them once done.
    for name in os.listdir(work):
        try:
            os.remove(os.path.join(work, name))
        except OSError:
            pass
    return report
