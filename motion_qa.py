"""Motion QA metrics for a rendered video — pure stdlib + ffmpeg/ffprobe CLI.

Ported from **h3-combat-impact** (https://github.com/ayase0307/h3-combat-impact,
MIT License, Copyright (c) 2026 ayase0307):

* ``scripts/measure_motion.py`` — motion curve (``tblend`` frame difference +
  ``signalstats`` YAVG): opening 0.8 s / middle / last 2 s segment means,
  end-stall ratio (last 2 s / middle < 0.60), weak-opening ratio (opening /
  middle < 0.50), longest low-motion span (< 35 % of overall, flag > 0.8 s),
  motion peaks (> 1.8x overall; < 4 peaks advisory for action clips), 24 fps
  equivalent values, real fps + 2:3 pulldown detection, and the
  border-vs-centre ground-slide proxy (border >= 18.5 and border/core >= 1.35
  per 1 s bucket — a heuristic, not a pose measurement).
* ``scripts/seam_check.py`` — seam dead-spot check (boundary frame difference
  < 0.50 x median of the +-8 neighbouring frames = dead seam; < 0.70 weak).
* ``scripts/measure_sharpness.py`` — grey-frame Laplacian variance (median,
  p10) at 2 fps; OpenCV/NumPy replaced by an ffmpeg rawvideo pipe with a
  stdlib fallback (optional NumPy fast path when installed).

Changes for this repo: NumPy/OpenCV are not required.  Motion and sharpness
are decoded through ffmpeg rawvideo/metadata pipes and parsed with the
standard library; the Laplacian variance uses NumPy when it is importable
(native resolution, matches the upstream cv2 numbers) and otherwise a pure
Python 4-neighbour Laplacian on frames downscaled to
``STDLIB_SHARP_MAX_WIDTH`` (both values still comparable between clips of the
same resolution).

Everything here is a **pixel-change proxy** (0 paid calls): picture change,
not semantic subject motion.  The footplant / ground-slide detector is an
explicit heuristic — a human still checks pose, foot contact and meaning.
Seam check: boundary frame diff is compared with the median of +-8 frames
around it; clips must share resolution / pixel format / fps for the concat
filter.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import statistics
import subprocess
from pathlib import Path

import ffmpeg_shared  # one-decode pass + shared ffprobe (with video_audit)

__all__ = [
    "motion_qa", "check_seam", "analyse_curve", "analyse_seam_window",
    "seam_verdict", "measure_motion_curve", "measure_crop_curve",
    "detect_ground_slide", "measure_sharpness", "detect_fps",
    "normalise_to_24", "longest_low", "parse_curve_output",
    "laplacian_variances",
    "ATTRIBUTION", "SCHEMA", "SEAM_SCHEMA",
    "END_STALL_RATIO", "OPENING_WEAK_RATIO", "LOW_MOTION_MAX_S",
    "LOW_MOTION_FRACTION", "PEAK_FACTOR", "PEAK_COUNT_MIN",
    "OVERALL_STATIC_MIN", "FOOTPLANT_BORDER_MIN", "FOOTPLANT_RATIO_MIN",
    "FOOTPLANT_MIN_S", "SEAM_DEAD_RATIO", "SEAM_WEAK_RATIO",
    "SEAM_WINDOW_FRAMES", "SHARPNESS_FPS", "MotionQASkip",
]

SCHEMA = "motion-qa/1"
SEAM_SCHEMA = "motion-qa-seam/1"
TOOL = "film-pipeline"

# MIT attribution — h3-combat-impact (https://github.com/ayase0307/h3-combat-impact)
ATTRIBUTION: dict = {
    "source": "ayase0307/h3-combat-impact",
    "url": "https://github.com/ayase0307/h3-combat-impact",
    "license": "MIT",
    "copyright": "Copyright (c) 2026 ayase0307",
    "scripts": [
        "scripts/measure_motion.py",
        "scripts/seam_check.py",
        "scripts/measure_sharpness.py",
    ],
    "modifications": (
        "stdlib + ffmpeg/ffprobe pipes instead of NumPy/OpenCV; optional "
        "NumPy fast path for Laplacian variance; time-indexed seam boundary; "
        "short-clip and static-seam guards; structured JSON output"
    ),
}

_LIMIT = (
    "pixel-change proxy only (0 paid calls) — picture change, not subject "
    "motion; the footplant/ground-slide detector is a heuristic; a human "
    "still checks pose, foot contact and meaning"
)

# Motion thresholds (measure_motion.py).  Calibrated at native resolution —
# run the curve at source resolution, do not downscale.
OPENING_WINDOW_S = 0.8      # opening = [0, 0.8 s)
ENDING_WINDOW_S = 2.0       # ending = [dur - 2 s, dur)
END_STALL_RATIO = 0.60      # last 2 s / middle < 0.60 -> end_stall
OPENING_WEAK_RATIO = 0.50   # opening / middle < 0.50 -> opening_weak
LOW_MOTION_FRACTION = 0.35  # low motion = below 35 % of overall
LOW_MOTION_MAX_S = 0.80     # longest low-motion span > 0.8 s -> dead zone
PEAK_FACTOR = 1.80          # motion peak = above 1.8x overall
PEAK_COUNT_MIN = 4          # < 4 peaks -> advisory (action clips)
OVERALL_STATIC_MIN = 14.0   # overall 24fps-equivalent < 14 -> too static
# overall_too_static false-positive guard for continuous / low-cut I2V chains
# (2026-12-25): a hard cut jumps the frame diff, so a no-cut chained shot has a
# low overall value even while moving.  Suppressed only when ALL hold:
#   no cut-like spikes, not end_stall, low_motion_span_s == 0.0, peak_count >= 2
CUT_SPIKE_FACTOR = 2.5      # frame diff > 2.5x local median -> hard-cut-like spike
CUT_SPIKE_WINDOW = 4        # +-4 frame neighbourhood for the local median
STATIC_SUPPRESS_MIN_PEAKS = 2
CONTINUOUS_STATIC_NOTE = "continuous_shot_no_cut_jumps"
# opening_stall / 2026-12-25: leading low-motion warmup frames (scene/cut opening
# delay) -> hard-cut the head instead of speeding it up.
OPENING_STALL_FRACTION = 0.35   # below 35% of the clip's median frame motion
OPENING_STALL_CAP_S = 1.5       # sane cap for the recommended head trim
OPENING_STALL_MIN_FRAMES = 2    # 1 stray low frame is not a warmup stall
PULLDOWN_FRACTION = 0.15    # 2nd most common frame interval > 15 % -> pulldown
MIN_MID_WINDOW_S = 0.50     # shorter middle window -> segment ratios undefined
FRAME_TAIL_PAD_S = 1.0 / 24.0  # upstream tail pad (ts[-1] + 1/24)

# Footplant / ground-slide heuristic (detect_ground_slide in measure_motion.py)
FOOTPLANT_BORDER_MIN = 18.5
FOOTPLANT_RATIO_MIN = 1.35
FOOTPLANT_MIN_S = 1.0
FOOTPLANT_LEFT_CROP = "iw*0.18:ih*0.70:0:ih*0.15"
FOOTPLANT_RIGHT_CROP = "iw*0.18:ih*0.70:iw*0.82:ih*0.15"
FOOTPLANT_CENTRE_CROP = "iw*0.36:ih*0.52:iw*0.32:ih*0.36"

# Seam dead-spot check (seam_check.py)
SEAM_WINDOW_FRAMES = 8
SEAM_DEAD_RATIO = 0.50
SEAM_WEAK_RATIO = 0.70
# duplicate_head_frame: clip B's first frame repeats clip A's last frame -> the
# boundary diff dips below the weak-seam ratio AND below the first internal
# transitions inside B; the fix is to drop 1 frame from the head of B.
DUPLICATE_HEAD_VS_B_FACTOR = 0.85

# Sharpness proxy (measure_sharpness.py)
SHARPNESS_FPS = 2.0
STDLIB_SHARP_MAX_WIDTH = 320

_TS_RE = re.compile(r"pts_time:([-+0-9.eE]+)")
_YAVG_PREFIX = "lavfi.signalstats.YAVG="


class MotionQASkip(Exception):
    """A measurement could not run (missing ffmpeg/filter/stream)."""


# ---------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------

def _truthy(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "on")
    return bool(value)


def _tool(name: str) -> str | None:
    if not name:
        return None
    if "/" in name or Path(name).is_absolute():
        return name if Path(name).is_file() else None
    return shutil.which(name)


def _float(value):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _options(options) -> dict:
    if options is None:
        return {}
    if not isinstance(options, dict):
        raise TypeError("options must be a dict or None")
    return dict(options)


def _load_numpy():
    """Return the numpy module when importable, else None (stdlib fallback)."""
    try:
        import numpy  # type: ignore
        return numpy
    except Exception:  # noqa: BLE001 - optional dependency
        return None


# ---------------------------------------------------------------------
# ffmpeg / ffprobe primitives
# ---------------------------------------------------------------------

def parse_curve_output(text: str) -> tuple[list[float], list[float]]:
    """Parse ``metadata=print`` output -> (pts_time list, YAVG list).

    Same pairing rule as upstream: a YAVG line belongs to the most recent
    ``frame: ... pts_time:...`` line; malformed lines are skipped.
    """
    ts: list[float] = []
    ys: list[float] = []
    t = None
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if line.startswith("frame:"):
            m = _TS_RE.search(line)
            t = _float(m.group(1)) if m else None
        elif line.startswith(_YAVG_PREFIX) and t is not None:
            val = _float(line[len(_YAVG_PREFIX):])
            if val is not None:
                ys.append(val)
                ts.append(t)
    return ts, ys


def _run_curve(path, prefilter: str, ffmpeg: str = "ffmpeg",
               timeout_s: int = 600) -> tuple[list[float], list[float]]:
    exe = _tool(ffmpeg)
    if not exe:
        raise MotionQASkip("ffmpeg_unavailable")
    vf = (f"{prefilter}tblend=all_mode=difference,signalstats,"
          f"metadata=print:key=lavfi.signalstats.YAVG:file=-")
    argv = [exe, "-v", "error", "-nostdin", "-i", str(path), "-an",
            "-vf", vf, "-f", "null", "-"]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              errors="ignore", timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise MotionQASkip("ffmpeg_timeout") from exc
    if proc.returncode != 0:
        err = (proc.stderr or "").lower()
        if "no such filter" in err:
            raise MotionQASkip("tblend_unavailable")
        raise MotionQASkip(f"decode_failed (ffmpeg exit {proc.returncode})")
    ts, ys = parse_curve_output(proc.stdout or "")
    if not ys:
        raise MotionQASkip("no_diff_samples")
    return ts, ys


def measure_motion_curve(path, ffmpeg: str = "ffmpeg",
                         timeout_s: int = 600) -> dict:
    """Frame-difference motion curve (YAVG of ``tblend=difference``) at native fps."""
    ts, ys = _run_curve(path, "", ffmpeg=ffmpeg, timeout_s=timeout_s)
    return {"ts": ts, "values": ys, "frames": len(ys)}


def measure_crop_curve(path, crop_expr: str, ffmpeg: str = "ffmpeg",
                       timeout_s: int = 600) -> tuple[list[float], list[float]]:
    """Motion curve restricted to a ``crop=w:h:x:y`` region."""
    return _run_curve(path, f"crop={crop_expr},", ffmpeg=ffmpeg,
                      timeout_s=timeout_s)


def detect_fps(path, ffprobe: str = "ffprobe",
               timeout_s: int = 60) -> dict:
    """Real fps from video packet pts + 2:3 pulldown (alternating intervals).

    Uses the video packet pts of ``ffmpeg_shared.shared_probe`` (one cached
    ffprobe call shared with video_audit).
    """
    sp = ffmpeg_shared.shared_probe(path, ffprobe=ffprobe, timeout_s=timeout_s)
    if sp.get("available") is False:
        raise MotionQASkip("ffprobe_timeout" if sp.get("reason") == "ffprobe_timeout"
                           else "ffprobe_unavailable")
    ts: list[float] = list(sp.get("video_pts") or []) if sp.get("ok") else []
    if len(ts) < 8:
        return {"fps": 0.0, "pulldown": False, "packets": len(ts)}
    ts.sort()
    span = ts[-1] - ts[0]
    if span <= 0:
        return {"fps": 0.0, "pulldown": False, "packets": len(ts)}
    fps = len(ts) / span
    deltas = [round(ts[i] - ts[i - 1], 4) for i in range(1, len(ts))]
    counts: dict[float, int] = {}
    for d in deltas:
        counts[d] = counts.get(d, 0) + 1
    merged: dict[float, int] = {}
    for d, c in counts.items():
        key = min((k for k in merged if abs(k - d) < 0.002), default=d)
        merged[key] = merged.get(key, 0) + c
    top2 = sorted(merged.values(), reverse=True)[:2]
    pulldown = len(top2) == 2 and top2[1] > len(ts) * PULLDOWN_FRACTION
    return {"fps": round(fps, 3), "pulldown": bool(pulldown),
            "packets": len(ts), "span_s": round(span, 3)}


def normalise_to_24(value: float, fps: float) -> float:
    """Convert a per-frame mean difference to its 24 fps equivalent.

    Higher frame rates have smaller per-frame displacement, so the score is
    multiplied by fps / 24 (30 fps 24.52 -> 30.67; 30 fps 14.06 -> 17.59).
    """
    if fps <= 0 or abs(fps - 24.0) < 0.5:
        return value
    return value * (fps / 24.0)


# ---------------------------------------------------------------------
# motion curve analysis (pure functions)
# ---------------------------------------------------------------------

def _seg_mean(ts, ys, a: float, b: float) -> float:
    v = [y for t, y in zip(ts, ys) if a <= t < b]
    return statistics.fmean(v) if v else 0.0


def longest_low(ts, ys, thresh: float) -> dict:
    """Longest run of samples below ``thresh`` (span = last_t - first_t)."""
    best = 0.0
    best_at = 0.0
    start = None
    for t, y in zip(ts, ys):
        if y < thresh:
            if start is None:
                start = t
            cur = t - start
            if cur > best:
                best, best_at = cur, start
        else:
            start = None
    return {"span_s": best, "start_s": best_at}


def _cut_spike_indices(ys, factor: float = CUT_SPIKE_FACTOR,
                       window: int = CUT_SPIKE_WINDOW,
                       peak_factor: float = PEAK_FACTOR) -> list[int]:
    """Hard-cut-like frame-diff spikes: > factor x local median and > peak_factor x overall."""
    n = len(ys)
    if n < 3:
        return []
    overall = statistics.fmean(ys)
    spikes: list[int] = []
    for i, y in enumerate(ys):
        lo = max(0, i - window)
        hi = min(n, i + window + 1)
        neigh = [ys[j] for j in range(lo, hi) if j != i]
        if len(neigh) < 2:
            continue
        med = float(statistics.median(neigh))
        if med <= 1e-9:
            continue
        if y > factor * med and y > overall * peak_factor:
            spikes.append(i)
    return spikes


def detect_opening_stall(ts, ys, *, fps: float | None = None,
                         fraction: float = OPENING_STALL_FRACTION,
                         cap_s: float = OPENING_STALL_CAP_S) -> dict:
    """Leading low-motion warmup frames -> recommended hard-cut head trim (pure).

    A leading frame is a stall frame while its frame-to-frame motion stays
    below ``fraction`` x the clip's median motion (conservative).  The run is
    capped at ``cap_s`` seconds.  ``recommended_head_trim_s`` is how much an
    editor hard-cuts from the head so the shot opens mid-motion — never
    dragged or masked with fast-forward.
    """
    empty = {"opening_stall_frames": 0, "recommended_head_trim_s": 0.0,
             "opening_stall_threshold": None, "opening_stall_median": None,
             "opening_stall_capped": False}
    if not ys:
        return empty
    if fps is None or fps <= 0:
        span = (ts[-1] - ts[0]) if len(ts) > 1 else 0.0
        fps = (len(ts) - 1) / span if span > 0 else 0.0
    med = float(statistics.median(ys))
    threshold = fraction * med
    cap_frames = int(cap_s * fps) if fps > 0 else len(ys)
    frames = 0
    capped = False
    for i, y in enumerate(ys):
        if y >= threshold:
            break
        frames += 1
        if fps > 0 and frames >= cap_frames:
            capped = bool(i + 1 < len(ys) and ys[i + 1] < threshold)
            break
    return {"opening_stall_frames": int(frames),
            "recommended_head_trim_s": (round(frames / fps, 3)
                                        if fps > 0 else 0.0),
            "opening_stall_threshold": round(threshold, 3),
            "opening_stall_median": round(med, 3),
            "opening_stall_capped": capped}


def analyse_curve(ts, ys, *, fps: float | None = None, pulldown: bool = False,
                  include_curve: bool = True,
                  end_stall_ratio: float = END_STALL_RATIO,
                  opening_weak_ratio: float = OPENING_WEAK_RATIO,
                  low_motion_max_s: float = LOW_MOTION_MAX_S,
                  low_motion_fraction: float = LOW_MOTION_FRACTION,
                  peak_factor: float = PEAK_FACTOR,
                  peak_count_min: int = PEAK_COUNT_MIN,
                  overall_static_min: float = OVERALL_STATIC_MIN,
                  scene_cut_count: int | None = None,
                  opening_stall_fraction: float = OPENING_STALL_FRACTION,
                  opening_stall_cap_s: float = OPENING_STALL_CAP_S) -> dict:
    """Measure one motion curve (ts, YAVG values) -> motion metrics dict.

    Mirrors ``measure_motion.py analyse()``: opening [0, 0.8 s), middle
    [0.8 s, dur - 2 s), ending [dur - 2 s, dur), dur = ts[-1] + 1/24.
    Segment ratios are left None for clips whose middle window is shorter
    than ``MIN_MID_WINDOW_S`` (upstream would divide by an empty segment).
    """
    if len(ys) < 8 or len(ts) < 8:
        return {"ok": False, "reason": "too_few_samples", "frames": len(ys),
                "flags": []}
    ts = list(ts)
    ys = list(ys)
    if fps is None or fps <= 0:
        span = ts[-1] - ts[0]
        fps = (len(ts) - 1) / span if span > 0 else 0.0

    dur = ts[-1] + FRAME_TAIL_PAD_S
    overall = statistics.fmean(ys)
    opening = _seg_mean(ts, ys, 0.0, OPENING_WINDOW_S)
    mid_end = max(1.0, dur - ENDING_WINDOW_S)
    mid = _seg_mean(ts, ys, OPENING_WINDOW_S, mid_end)
    ending = _seg_mean(ts, ys, dur - ENDING_WINDOW_S, dur)

    mid_window_s = max(0.0, mid_end - OPENING_WINDOW_S)
    has_mid = any(OPENING_WINDOW_S <= t < mid_end for t in ts)
    short_clip = (mid_window_s < MIN_MID_WINDOW_S) or not has_mid

    opening_ratio = (opening / mid) if (mid and not short_clip) else None
    end_ratio = (ending / mid) if (mid and not short_clip) else None
    opening_weak = bool(opening_ratio is not None
                        and opening_ratio < opening_weak_ratio)
    end_stall = bool(end_ratio is not None and end_ratio < end_stall_ratio)

    low = longest_low(ts, ys, overall * low_motion_fraction)
    low_span = low["span_s"]
    low_motion_dead_zone = low_span > low_motion_max_s

    peaks = sum(1 for y in ys if y > overall * peak_factor)
    overall24 = normalise_to_24(overall, fps)
    opening24 = normalise_to_24(opening, fps)
    mid24 = normalise_to_24(mid, fps)
    ending24 = normalise_to_24(ending, fps)
    peaks24 = int(round(peaks * (24.0 / fps))) if fps > 0 else peaks
    few_motion_peaks = peaks24 < peak_count_min
    # --- overall_too_static + continuous-shot suppression (2026-12-25) ----
    cut_spikes = _cut_spike_indices(ys, peak_factor=peak_factor)
    cut_spike_count = len(cut_spikes)
    if scene_cut_count is not None:
        try:
            effective_cut_count = int(scene_cut_count)
        except (TypeError, ValueError):
            effective_cut_count = cut_spike_count
    else:
        effective_cut_count = cut_spike_count
    overall_too_static_raw = overall24 < overall_static_min
    overall_too_static_suppressed = bool(
        overall_too_static_raw and effective_cut_count == 0
        and not end_stall and low_span <= 0.0
        and peaks24 >= STATIC_SUPPRESS_MIN_PEAKS)
    overall_too_static = bool(overall_too_static_raw
                              and not overall_too_static_suppressed)

    # --- opening_stall: leading low-motion warmup -> hard-cut head trim ---
    stall = detect_opening_stall(ts, ys, fps=fps,
                                 fraction=opening_stall_fraction,
                                 cap_s=opening_stall_cap_s)
    opening_stall = stall["opening_stall_frames"] >= OPENING_STALL_MIN_FRAMES

    flags: list[str] = []
    if opening_weak:
        flags.append("opening_weak")
    if end_stall:
        flags.append("end_stall")
    if low_motion_dead_zone:
        flags.append("low_motion_dead_zone")
    if few_motion_peaks:
        flags.append("few_motion_peaks")
    if overall_too_static:
        flags.append("overall_too_static")
    if pulldown:
        flags.append("pulldown")
    if opening_stall:
        flags.append("opening_stall")

    out: dict = {
        "ok": True,
        "frames": len(ys),
        "fps": round(fps, 3),
        "pulldown": bool(pulldown),
        "duration_s": round(dur, 3),
        "overall": round(overall, 3),
        "opening": round(opening, 3),
        "mid": round(mid, 3),
        "ending": round(ending, 3),
        "overall_24fps": round(overall24, 3),
        "opening_24fps": round(opening24, 3),
        "mid_24fps": round(mid24, 3),
        "ending_24fps": round(ending24, 3),
        "opening_ratio": None if opening_ratio is None else round(opening_ratio, 4),
        "end_ratio": None if end_ratio is None else round(end_ratio, 4),
        "opening_weak": opening_weak,
        "end_stall": end_stall,
        "low_motion_span_s": round(low_span, 3),
        "low_motion_at_s": round(low["start_s"], 3),
        "low_motion_dead_zone": low_motion_dead_zone,
        "peak_count": int(peaks24),
        "peaks_raw": int(peaks),
        "few_motion_peaks": few_motion_peaks,
        "overall_too_static": overall_too_static,
        "overall_too_static_raw": overall_too_static_raw,
        "overall_too_static_suppressed": overall_too_static_suppressed,
        "overall_static_note": (CONTINUOUS_STATIC_NOTE
                                if overall_too_static_suppressed else None),
        "cut_spike_count": cut_spike_count,
        "scene_cut_count": (int(effective_cut_count)
                            if scene_cut_count is not None else None),
        "opening_stall": opening_stall,
        "opening_stall_frames": stall["opening_stall_frames"],
        "recommended_head_trim_s": stall["recommended_head_trim_s"],
        "opening_stall_threshold": stall["opening_stall_threshold"],
        "opening_stall_median": stall["opening_stall_median"],
        "opening_stall_capped": stall["opening_stall_capped"],
        "short_clip": bool(short_clip),
        "flags": flags,
        "thresholds": {
            "end_stall_ratio": end_stall_ratio,
            "opening_weak_ratio": opening_weak_ratio,
            "low_motion_max_s": low_motion_max_s,
            "low_motion_fraction": low_motion_fraction,
            "peak_factor": peak_factor,
            "peak_count_min": peak_count_min,
            "overall_static_min": overall_static_min,
            "opening_stall_fraction": opening_stall_fraction,
            "opening_stall_cap_s": opening_stall_cap_s,
        },
    }
    if include_curve:
        out["motion_curve_24fps"] = {
            "t_s": [round(t, 3) for t in ts],
            "motion": [round(normalise_to_24(y, fps), 3) for y in ys],
        }
    return out


# ---------------------------------------------------------------------
# footplant / ground-slide proxy (heuristic)
# ---------------------------------------------------------------------

def _merge_slide_spans(per_second: list[dict]) -> list[dict]:
    spans: list[dict] = []
    cur: list[dict] = []
    for row in per_second:
        if row["slide"]:
            cur.append(row)
        elif cur:
            spans.append(_span_from_rows(cur))
            cur = []
    if cur:
        spans.append(_span_from_rows(cur))
    return spans


def _span_from_rows(rows: list[dict]) -> dict:
    return {
        "start_s": rows[0]["start_s"],
        "end_s": rows[-1]["end_s"],
        "seconds": round(rows[-1]["end_s"] - rows[0]["start_s"], 3),
        "border": round(statistics.fmean(r["border"] for r in rows), 2),
        "centre": round(statistics.fmean(r["centre"] for r in rows), 2),
        "ratio": round(statistics.fmean(r["ratio"] for r in rows), 3),
    }


def _ground_slide_result(ts_c, y_l, y_r, y_c, border_min: float,
                         ratio_min: float) -> dict:
    """Border-vs-centre motion proxy from the three crop curves (pure)."""
    out = {
        "heuristic": True,
        "detected": False,
        "available": True,
        "spans": [],
        "slide_seconds": [],
        "per_second": [],
        "max_border": 0.0,
        "max_ratio": 0.0,
        "thresholds": {"border_min": border_min, "ratio_min": ratio_min,
                       "min_seconds": FOOTPLANT_MIN_S},
        "note": ("border vs centre frame-difference proxy — camera sweep, "
                 "background pan or VFX can trigger it; confirm foot contact "
                 "on frames"),
    }
    if not y_l or not y_r or not y_c:
        out.update({"available": False, "reason": "no_diff_samples"})
        return out
    n = min(len(y_l), len(y_r), len(y_c))
    dur = int(ts_c[n - 1]) + 1
    per_second: list[dict] = []
    for sec in range(dur):
        b_vals = [0.5 * (y_l[i] + y_r[i]) for i in range(n)
                  if sec <= ts_c[i] < sec + 1]
        c_vals = [y_c[i] for i in range(n) if sec <= ts_c[i] < sec + 1]
        if not b_vals or not c_vals:
            continue
        b_mean = statistics.fmean(b_vals)
        c_mean = max(0.5, statistics.fmean(c_vals))
        ratio = b_mean / c_mean
        hit = bool(b_mean >= border_min and ratio >= ratio_min)
        per_second.append({
            "start_s": sec, "end_s": sec + 1,
            "border": round(b_mean, 2), "centre": round(c_mean, 2),
            "ratio": round(ratio, 3), "slide": hit,
        })
        if b_mean > out["max_border"]:
            out["max_border"] = round(b_mean, 2)
        if ratio > out["max_ratio"]:
            out["max_ratio"] = round(ratio, 3)
    spans = _merge_slide_spans(per_second)
    out["per_second"] = per_second
    out["spans"] = spans
    out["slide_seconds"] = [f"{s['start_s']}-{s['end_s']}s({s['ratio']:.2f}x)"
                            for s in per_second if s["slide"]]
    out["detected"] = bool(spans)
    return out


def _disabled_foot() -> dict:
    return {"heuristic": True, "detected": False, "available": False,
            "reason": "disabled", "spans": [], "slide_seconds": [],
            "per_second": []}


def detect_ground_slide(path, ffmpeg: str = "ffmpeg",
                        border_min: float = FOOTPLANT_BORDER_MIN,
                        ratio_min: float = FOOTPLANT_RATIO_MIN,
                        timeout_s: int = 600) -> dict:
    """Border-vs-centre motion proxy for ground-sliding / ice-skating artifacts.

    Compares the outer background bands (left 18 % + right 18 %, vertical
    15-85 %) with the centre core (middle 36 % wide x middle 52 % high,
    y 36-88 %).  A 1 s bucket where border >= ``border_min`` (18.5) and
    border / max(0.5, centre) >= ``ratio_min`` (1.35) is a slide second;
    consecutive slide seconds merge into spans.  HEURISTIC — a camera sweep
    or a fast background pan can also score high; confirm on frames.
    """
    ts_l, y_l = measure_crop_curve(path, FOOTPLANT_LEFT_CROP, ffmpeg=ffmpeg,
                                   timeout_s=timeout_s)
    ts_r, y_r = measure_crop_curve(path, FOOTPLANT_RIGHT_CROP, ffmpeg=ffmpeg,
                                   timeout_s=timeout_s)
    ts_c, y_c = measure_crop_curve(path, FOOTPLANT_CENTRE_CROP, ffmpeg=ffmpeg,
                                   timeout_s=timeout_s)
    return _ground_slide_result(ts_c, y_l, y_r, y_c, border_min, ratio_min)


# ---------------------------------------------------------------------
# sharpness proxy (Laplacian variance)
# ---------------------------------------------------------------------

def laplacian_variances(raw: bytes, width: int, height: int,
                        use_numpy: bool | None = None) -> list[float]:
    """Grey 4-neighbour Laplacian variance per frame in a rawvideo buffer.

    4-neighbour kernel [[0,1,0],[1,-4,1],[0,1,0]] over the interior pixels
    (same statistic as cv2.Laplacian(gray, CV_64F).var(); border rows/cols
    excluded).  NumPy path when available, pure-Python fallback otherwise.
    """
    w, h = int(width), int(height)
    frame_bytes = w * h
    n = len(raw) // frame_bytes if frame_bytes > 0 else 0
    if n <= 0 or w < 3 or h < 3:
        return []
    np = _load_numpy() if use_numpy is not False else None
    if np is not None:
        arr = np.frombuffer(raw[: n * frame_bytes], dtype=np.uint8)
        arr = arr.reshape(n, h, w).astype(np.float64)
        lap = (4.0 * arr[:, 1:-1, 1:-1]
               - arr[:, :-2, 1:-1] - arr[:, 2:, 1:-1]
               - arr[:, 1:-1, :-2] - arr[:, 1:-1, 2:])
        return [float(v) for v in lap.var(axis=(1, 2))]
    out: list[float] = []
    for k in range(n):
        frame = raw[k * frame_bytes:(k + 1) * frame_bytes]
        total = 0.0
        total_sq = 0.0
        count = 0
        for y in range(1, h - 1):
            row = y * w
            row_prev = row - w
            row_next = row + w
            for x in range(1, w - 1):
                c = frame[row + x]
                lap = (4 * c - frame[row_prev + x] - frame[row_next + x]
                       - frame[row + x - 1] - frame[row + x + 1])
                total += lap
                total_sq += lap * lap
                count += 1
        if count:
            mean = total / count
            out.append(max(0.0, total_sq / count - mean * mean))
        else:
            out.append(0.0)
    return out


def _info_from_shared(sp: dict) -> dict:
    """motion_qa's stream info from ``ffmpeg_shared.shared_probe`` (raises)."""
    if sp.get("available") is False:
        raise MotionQASkip("ffprobe_timeout"
                           if sp.get("reason") == "ffprobe_timeout"
                           else "ffprobe_unavailable")
    if not sp.get("ok"):
        if sp.get("reason") == "ffprobe_bad_json":
            raise MotionQASkip("ffprobe_bad_json")
        raise MotionQASkip("ffprobe_failed")
    data = sp.get("data") or {}
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if v is None:
        raise MotionQASkip("video_stream_missing")
    return {
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
        "duration_s": _float(fmt.get("duration")),
        "fps": _float(v.get("avg_frame_rate") or v.get("r_frame_rate")),
        "codec": v.get("codec_name"),
    }


def _probe_video(path, ffprobe: str = "ffprobe", timeout_s: int = 60) -> dict:
    """Stream info via the shared (cached) single ffprobe call."""
    return _info_from_shared(
        ffmpeg_shared.shared_probe(path, ffprobe=ffprobe, timeout_s=timeout_s))


def _sharpness_geometry(src_w, src_h, *, fps=SHARPNESS_FPS,
                        scale_width=None, use_numpy=None) -> dict | None:
    """Output size + filter chain for the sharpness proxy (pure)."""
    src_w, src_h = int(src_w or 0), int(src_h or 0)
    if src_w <= 0 or src_h <= 0:
        return None
    np = _load_numpy() if use_numpy is not False else None
    w, h = src_w, src_h
    downscaled = False
    cap = scale_width
    if cap is None and np is None:
        cap = STDLIB_SHARP_MAX_WIDTH
    vf = [f"fps={float(fps):g}"]
    if cap and int(cap) < w:
        w = int(cap)
        h = max(2, int(round(src_h * w / src_w / 2.0)) * 2)
        vf.append(f"scale={w}:{h}")
        downscaled = True
    vf.append("format=gray")
    return {
        "src_w": src_w, "src_h": src_h, "w": w, "h": h, "fps": float(fps),
        "downscaled": downscaled,
        "implementation": "numpy" if np is not None else "stdlib",
        "use_numpy": use_numpy, "vf": ",".join(vf),
    }


def _sharpness_result(raw: bytes, geo: dict) -> dict:
    """Sharpness report from raw grey frames + ``_sharpness_geometry``."""
    w, h = geo["w"], geo["h"]
    vals = sorted(laplacian_variances(raw, w, h,
                                      use_numpy=geo.get("use_numpy")))
    if not vals:
        return {"available": False, "reason": "no_frames", "frames": 0,
                "n": 0}
    return {
        "available": True,
        "fps": float(geo["fps"]),
        "frames": len(vals),
        "n": len(vals),
        "width": w,
        "height": h,
        "source_width": geo["src_w"],
        "source_height": geo["src_h"],
        "downscaled": bool(geo["downscaled"]),
        "implementation": geo["implementation"],
        "laplacian": "4-neighbour grey Laplacian variance (interior pixels)",
        "median": round(statistics.median(vals), 1),
        "p10": round(vals[len(vals) // 10], 1),
    }


def measure_sharpness(path, ffmpeg: str = "ffmpeg",
                      ffprobe: str = "ffprobe", fps: float = SHARPNESS_FPS,
                      scale_width: int | None = None,
                      use_numpy: bool | None = None,
                      timeout_s: int = 300) -> dict:
    """Sharpness proxy — Laplacian variance of grey frames at ``fps`` samples.

    Returns median and p10 (upstream index ``sorted[len // 10]``).
    NumPy path decodes at native resolution (matches the upstream cv2
    numbers); the stdlib fallback decodes at
    ``STDLIB_SHARP_MAX_WIDTH`` and says so (``downscaled: true``).
    """
    exe = _tool(ffmpeg)
    if not exe:
        raise MotionQASkip("ffmpeg_unavailable")
    info = _probe_video(path, ffprobe=ffprobe)
    src_w, src_h = info["width"], info["height"]
    if src_w <= 0 or src_h <= 0:
        raise MotionQASkip("video_stream_missing")
    geo = _sharpness_geometry(src_w, src_h, fps=fps,
                              scale_width=scale_width, use_numpy=use_numpy)
    argv = [exe, "-v", "error", "-nostdin", "-i", str(path), "-an",
            "-vf", geo["vf"], "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise MotionQASkip("ffmpeg_timeout") from exc
    if proc.returncode != 0:
        raise MotionQASkip(f"decode_failed (ffmpeg exit {proc.returncode})")
    return _sharpness_result(proc.stdout or b"", geo)


# ---------------------------------------------------------------------
# one-decode pass plan (shared with video_audit)
# ---------------------------------------------------------------------

_CURVE_TAIL = ("tblend=all_mode=difference,signalstats,"
               "metadata=print:key=lavfi.signalstats.YAVG:file={out}")


def plan_pass(info: dict, options: dict | None = None) -> dict:
    """Branch specs for the motion pass (run inside ffmpeg_shared).

    ``info`` is the stream info dict (``width`` / ``height``).  Branches:
    the full-frame motion curve (always), the three footplant crop curves
    (when ``footplant`` is on) and the sharpness grey-frame stream (when
    ``sharpness`` is on).  Disabled sub-passes add NO branch, so their work
    is really skipped.  Returns ``{"branches": [...], "meta": {...}}``.
    """
    opts = _options(options)
    want_foot = _truthy(opts.get("footplant", True))
    want_sharp = _truthy(opts.get("sharpness", True))
    meta: dict = {"footplant": want_foot, "sharpness": want_sharp}
    branches: list[dict] = [{
        "name": "curve_full", "filter": _CURVE_TAIL, "kind": "text"}]
    if want_foot:
        for name, crop in (("foot_l", FOOTPLANT_LEFT_CROP),
                           ("foot_r", FOOTPLANT_RIGHT_CROP),
                           ("foot_c", FOOTPLANT_CENTRE_CROP)):
            branches.append({
                "name": name,
                "filter": f"crop={crop},{_CURVE_TAIL}",
                "kind": "text"})
    else:
        meta["footplant"] = False
    if want_sharp:
        geo = _sharpness_geometry(
            info.get("width"), info.get("height"),
            fps=float(opts.get("sharpness_fps", SHARPNESS_FPS)),
            scale_width=opts.get("sharpness_width"),
            use_numpy=opts.get("use_numpy"))
        if geo is not None:
            branches.append({"name": "sharp", "filter": geo["vf"],
                             "kind": "raw", "frame_bytes": geo["w"] * geo["h"],
                             "pix_fmt": "gray"})
            meta["sharp"] = geo
        else:
            meta["sharpness"] = False
    return {"branches": branches, "meta": meta}


def _foot_from_pass(res: dict, options: dict | None = None) -> dict:
    opts = _options(options)
    texts = res.get("text") or {}
    _ts_l, y_l = parse_curve_output(texts.get("foot_l", ""))
    _ts_r, y_r = parse_curve_output(texts.get("foot_r", ""))
    ts_c, y_c = parse_curve_output(texts.get("foot_c", ""))
    return _ground_slide_result(
        ts_c, y_l, y_r, y_c,
        float(opts.get("footplant_border_min", FOOTPLANT_BORDER_MIN)),
        float(opts.get("footplant_ratio_min", FOOTPLANT_RATIO_MIN)))


def _sharp_from_pass(res: dict, plan: dict) -> dict:
    geo = (plan.get("meta") or {}).get("sharp")
    if not geo:
        return {"available": False, "reason": "no_frames", "frames": 0,
                "n": 0}
    raw = (res.get("raw") or {}).get("sharp", b"")
    return _sharpness_result(raw, geo)


def _pass_error(res: dict) -> str:
    stderr = (res.get("stderr") or "").lower()
    if "no such filter" in stderr:
        return "tblend_unavailable"
    if res.get("stderr") == "ffmpeg_timeout":
        return "ffmpeg_timeout"
    return f"decode_failed (ffmpeg exit {res.get('rc')})"


# ---------------------------------------------------------------------
# seam dead-spot check
# ---------------------------------------------------------------------

def seam_verdict(ratio: float | None,
                 dead_below: float = SEAM_DEAD_RATIO,
                 weak_below: float = SEAM_WEAK_RATIO) -> str:
    """'dead' < 0.50, 'weak' < 0.70, 'pass' otherwise, 'undefined' if ratio None."""
    if ratio is None:
        return "undefined"
    if ratio < dead_below:
        return "dead"
    if ratio < weak_below:
        return "weak"
    return "pass"


def analyse_seam_window(ys, seam_idx: int,
                        window: int = SEAM_WINDOW_FRAMES,
                        dead_below: float = SEAM_DEAD_RATIO,
                        weak_below: float = SEAM_WEAK_RATIO) -> dict:
    """Compare ys[seam_idx] with the median of +-window neighbours (pure)."""
    if seam_idx < 0 or seam_idx >= len(ys):
        return {"ok": False, "reason": "seam_out_of_range",
                "samples": len(ys), "verdict": "undefined"}
    lo = max(0, seam_idx - window)
    hi = min(len(ys), seam_idx + window + 1)
    neigh = list(ys[lo:seam_idx]) + list(ys[seam_idx + 1:hi])
    val = float(ys[seam_idx])
    med = float(statistics.median(neigh)) if neigh else 0.0
    if med <= 1e-9:
        # no surrounding motion to compare against (upstream would divide
        # to 0.0 and flag every static clip) — leave the verdict undefined
        return {"ok": True, "seam_index": seam_idx, "seam_diff": round(val, 3),
                "neighbour_median": 0.0, "ratio": None, "window": [lo, hi],
                "n_neighbours": len(neigh), "verdict": "undefined",
                "dead_seam": False, "weak_seam": False,
                "reason": "no_surrounding_motion", "flags": []}
    ratio = val / med
    verdict = seam_verdict(ratio, dead_below=dead_below, weak_below=weak_below)
    flags = []
    if verdict == "dead":
        flags.append("dead_seam")
    elif verdict == "weak":
        flags.append("weak_seam")
    dup = detect_duplicate_head(ys, seam_idx, window=window,
                                weak_below=weak_below)
    if dup["duplicate_head_frame"]:
        flags.append("duplicate_head_frame")
    return {
        "ok": True, "seam_index": seam_idx, "seam_diff": round(val, 3),
        "neighbour_median": round(med, 3), "ratio": round(ratio, 4),
        "window": [lo, hi], "n_neighbours": len(neigh), "verdict": verdict,
        "dead_seam": verdict == "dead", "weak_seam": verdict == "weak",
        "duplicate_head_frame": dup["duplicate_head_frame"],
        "recommended_drop_frames": dup["recommended_drop_frames"],
        "duplicate_head_evidence": dup["evidence"],
        "flags": flags,
    }


def detect_duplicate_head(ys, seam_idx: int,
                          window: int = SEAM_WINDOW_FRAMES,
                          weak_below: float = SEAM_WEAK_RATIO,
                          factor: float = DUPLICATE_HEAD_VS_B_FACTOR) -> dict:
    """Detect clip B's first frame duplicating clip A's last frame (pure).

    Boundary diff dips below the weak-seam ratio AND below the first internal
    transitions inside clip B (a repeated head frame makes the join change
    smaller than B's own motion right after it).  Returns
    ``recommended_drop_frames`` = 1 (drop B's first frame) when duplicated.
    """
    none = {"duplicate_head_frame": False, "recommended_drop_frames": 0,
            "evidence": {"seam_to_b_head_ratio": None,
                         "seam_ratio": None, "b_head_median": None}}
    if not ys or seam_idx is None or seam_idx < 0 or seam_idx >= len(ys):
        return none
    seam = float(ys[seam_idx])
    after = [float(v) for v in ys[seam_idx + 1: seam_idx + 1 + window]]
    before = [float(v) for v in ys[max(0, seam_idx - window): seam_idx]]
    neigh = before + after
    if not after or not neigh:
        return none
    med = float(statistics.median(neigh))
    b_med = float(statistics.median(after))
    if med <= 1e-9 or b_med <= 1e-9:
        return none
    seam_ratio = seam / med
    head_ratio = seam / b_med
    is_dup = bool(seam_ratio < weak_below and seam < factor * b_med)
    return {
        "duplicate_head_frame": is_dup,
        "recommended_drop_frames": 1 if is_dup else 0,
        "evidence": {"seam_to_b_head_ratio": round(head_ratio, 4),
                     "seam_ratio": round(seam_ratio, 4),
                     "b_head_median": round(b_med, 3)},
    }


def _video_frame_count(path, ffprobe: str = "ffprobe",
                       timeout_s: int = 120) -> int:
    exe = _tool(ffprobe)
    if not exe:
        raise MotionQASkip("ffprobe_unavailable")
    base = [exe, "-v", "error", "-select_streams", "v:0"]
    try:
        out = subprocess.run(
            base + ["-show_entries", "stream=nb_frames", "-of", "csv=p=0",
                    str(path)],
            capture_output=True, text=True, errors="ignore",
            timeout=timeout_s).stdout.strip().rstrip(",")
        try:
            n = int(out.split(",")[0])
            if n > 0:
                return n
        except (ValueError, IndexError):
            pass
        out2 = subprocess.run(
            base + ["-count_packets", "-show_entries",
                    "stream=nb_read_packets", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, errors="ignore",
            timeout=timeout_s).stdout.strip().rstrip(",")
        try:
            return int(out2.split(",")[0])
        except (ValueError, IndexError):
            return 0
    except subprocess.TimeoutExpired as exc:
        raise MotionQASkip("ffprobe_timeout") from exc


def _measure_seam_curve(clip_a, clip_b, ffmpeg: str = "ffmpeg",
                        timeout_s: int = 600) -> tuple[list[float], list[float]]:
    exe = _tool(ffmpeg)
    if not exe:
        raise MotionQASkip("ffmpeg_unavailable")
    fc = ("[0:v][1:v]concat=n=2:v=1:a=0,tblend=all_mode=difference,"
          "signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-")
    argv = [exe, "-v", "error", "-nostdin", "-i", str(clip_a),
            "-i", str(clip_b), "-filter_complex", fc, "-an", "-f", "null", "-"]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              errors="ignore", timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise MotionQASkip("ffmpeg_timeout") from exc
    if proc.returncode != 0:
        err = (proc.stderr or "").lower()
        if "no such filter" in err:
            raise MotionQASkip("tblend_unavailable")
        if "concat" in err or "matching stream" in err or "parameters" in err:
            raise MotionQASkip("concat_incompatible (clips must share "
                               "resolution/pix_fmt/fps)")
        raise MotionQASkip(f"decode_failed (ffmpeg exit {proc.returncode})")
    ts, ys = parse_curve_output(proc.stdout or "")
    if not ys:
        raise MotionQASkip("no_diff_samples")
    return ts, ys


def check_seam(clip_a, clip_b, options: dict | None = None, *,
               ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe",
               timeout_s: int = 600) -> dict:
    """Seam dead-spot check for two clips joined back to back -> motion-qa-seam/1.

    Concatenates ``clip_a`` + ``clip_b`` and measures the frame-difference
    curve across the join.  The boundary transition (first frame of B) is
    compared with the median of +-8 neighbouring transitions: < 0.50 is a
    dead seam (pose/camera/light jump reads as a stall), < 0.70 weak.
    """
    opts = _options(options)
    dead_below = float(opts.get("seam_dead_ratio", SEAM_DEAD_RATIO))
    weak_below = float(opts.get("seam_weak_ratio", SEAM_WEAK_RATIO))
    window = int(opts.get("seam_window_frames", SEAM_WINDOW_FRAMES))
    base: dict = {
        "schema": SEAM_SCHEMA, "tool": TOOL, "clip_a": str(clip_a),
        "clip_b": str(clip_b), "paid_calls": 0,
        "attribution": dict(ATTRIBUTION), "limit": _LIMIT,
    }
    for p in (clip_a, clip_b):
        if not Path(str(p)).is_file():
            return {**base, "exists": False, "error": "clip_missing",
                    "detail": f"clip not found: {p}", "passed": False,
                    "verdict": "error", "flags": []}
    try:
        n_a = _video_frame_count(clip_a, ffprobe=ffprobe)
        n_b = _video_frame_count(clip_b, ffprobe=ffprobe)
        ts, ys = _measure_seam_curve(clip_a, clip_b, ffmpeg=ffmpeg,
                                     timeout_s=timeout_s)
        dur_a = _float(_probe_video(clip_a, ffprobe=ffprobe).get("duration_s"))
    except MotionQASkip as exc:
        return {**base, "exists": True, "ok": False, "error": str(exc),
                "passed": False, "verdict": "error", "flags": []}
    total = n_a + n_b
    seam_idx: int | None = None
    if n_a > 0 and total > 0 and len(ys) in (total, total - 1):
        # tblend emits N or N-1 samples depending on the ffmpeg build: when
        # the first frame has no predecessor the boundary is sample n_a - 1
        seam_idx = n_a if len(ys) == total else n_a - 1
    elif dur_a is not None:
        eps = 1e-3
        seam_idx = next((i for i, t in enumerate(ts) if t >= dur_a - eps), None)
    if seam_idx is None or not (0 <= seam_idx < len(ys)):
        return {**base, "exists": True, "ok": False,
                "error": "seam_out_of_range", "frames_a": n_a,
                "frames_b": n_b, "samples": len(ys), "passed": False,
                "verdict": "error", "flags": []}
    res = analyse_seam_window(ys, seam_idx, window=window,
                              dead_below=dead_below, weak_below=weak_below)
    verdict = res.get("verdict", "undefined")
    out = {
        **base,
        "exists": True,
        "ok": bool(res.get("ok")),
        "frames_a": n_a,
        "frames_b": n_b,
        "samples": len(ys),
        "seam_index": res.get("seam_index"),
        "seam_time_s": round(ts[seam_idx], 3),
        "seam_diff": res.get("seam_diff"),
        "neighbour_median": res.get("neighbour_median"),
        "ratio": res.get("ratio"),
        "window": res.get("window"),
        "n_neighbours": res.get("n_neighbours"),
        "dead_seam": bool(res.get("dead_seam")),
        "weak_seam": bool(res.get("weak_seam")),
        "duplicate_head_frame": bool(res.get("duplicate_head_frame")),
        "recommended_drop_frames": int(res.get("recommended_drop_frames") or 0),
        "duplicate_head_evidence": res.get("duplicate_head_evidence"),
        "verdict": verdict,
        "passed": verdict in ("pass", "weak", "undefined"),
        "flags": list(res.get("flags") or []),
        "thresholds": {"dead_below": dead_below, "weak_below": weak_below,
                       "window_frames": window,
                       "duplicate_head_vs_b_factor": DUPLICATE_HEAD_VS_B_FACTOR},
    }
    if res.get("reason"):
        out["reason"] = res["reason"]
    if out["duplicate_head_frame"]:
        out["fix"] = ("clip B's first frame duplicates clip A's last frame — "
                      "drop 1 frame from B's head (recommended_drop_frames=1) "
                      "so the seam opens on B's first real motion frame")
    elif verdict == "dead":
        out["fix"] = ("seam is a dead frame — end clip A mid-motion and break "
                      "clip B's first shot within 0.5 s (actual end frame as "
                      "start_frame_ref)")
    elif verdict == "weak":
        out["fix"] = "seam is weak — a small stall may read to the viewer"
    return out


# ---------------------------------------------------------------------
# main report
# ---------------------------------------------------------------------

def _thresholds(opts: dict) -> dict:
    th = {
        "end_stall_ratio": float(opts.get("end_stall_ratio", END_STALL_RATIO)),
        "opening_weak_ratio": float(opts.get("opening_weak_ratio",
                                             OPENING_WEAK_RATIO)),
        "low_motion_max_s": float(opts.get("low_motion_max_s",
                                           LOW_MOTION_MAX_S)),
        "low_motion_fraction": float(opts.get("low_motion_fraction",
                                              LOW_MOTION_FRACTION)),
        "peak_factor": float(opts.get("peak_factor", PEAK_FACTOR)),
        "peak_count_min": int(opts.get("peak_count_min", PEAK_COUNT_MIN)),
        "overall_static_min": float(opts.get("overall_static_min",
                                             OVERALL_STATIC_MIN)),
        "opening_stall_fraction": float(opts.get("opening_stall_fraction",
                                                OPENING_STALL_FRACTION)),
        "opening_stall_cap_s": float(opts.get("opening_stall_cap_s",
                                           OPENING_STALL_CAP_S)),
    }
    if opts.get("scene_cut_count") is not None:
        th["scene_cut_count"] = opts.get("scene_cut_count")
    return th


def _base(video) -> dict:
    return {"schema": SCHEMA, "tool": TOOL, "path": str(video), "paid_calls": 0,
            "attribution": dict(ATTRIBUTION), "limit": _LIMIT}


def _acquire_motion(p: Path, opts: dict, *, ffmpeg: str, ffprobe: str,
                    timeout_s: int, probe: dict):
    """(info, ts, ys, foot, sharp) from ONE video decode.

    Fast path: one ffmpeg process (``ffmpeg_shared.run_video_pass``) carries
    the motion curve + footplant crop curves + sharpness frames.  If that
    pass fails for any reason, fall back to the legacy per-pass functions so
    error reasons and outputs stay identical to the separate-pass code.
    """
    try:
        info = _info_from_shared(probe)
        plan = plan_pass(info, opts)
        res = ffmpeg_shared.run_video_pass(p, plan["branches"], ffmpeg=ffmpeg,
                                           timeout_s=timeout_s)
        if not res.get("ok"):
            raise MotionQASkip(_pass_error(res))
        ts, ys = parse_curve_output((res.get("text") or {}).get("curve_full", ""))
        if not ys:
            raise MotionQASkip("no_diff_samples")
        meta = plan["meta"]
        foot = (_foot_from_pass(res, opts) if meta.get("footplant")
                else _disabled_foot())
        if not _truthy(opts.get("sharpness", True)):
            sharp = {"available": False, "reason": "disabled"}
        elif meta.get("sharp"):
            sharp = _sharp_from_pass(res, plan)
        else:
            sharp = {"available": False, "reason": "video_stream_missing"}
        return info, ts, ys, foot, sharp
    except (MotionQASkip, ffmpeg_shared.PassUnavailable, KeyError, TypeError):
        pass
    # --- legacy per-pass fallback -----------------------------------------
    info = _probe_video(p, ffprobe=ffprobe)
    ts, ys = _run_curve(p, "", ffmpeg=ffmpeg, timeout_s=timeout_s)
    if _truthy(opts.get("footplant", True)):
        try:
            foot = detect_ground_slide(
                p, ffmpeg=ffmpeg,
                border_min=float(opts.get("footplant_border_min",
                                          FOOTPLANT_BORDER_MIN)),
                ratio_min=float(opts.get("footplant_ratio_min",
                                         FOOTPLANT_RATIO_MIN)),
                timeout_s=timeout_s)
        except MotionQASkip as exc:
            foot = {"heuristic": True, "detected": False, "available": False,
                    "reason": str(exc), "spans": [], "slide_seconds": [],
                    "per_second": []}
    else:
        foot = _disabled_foot()
    if _truthy(opts.get("sharpness", True)):
        try:
            sharp = measure_sharpness(
                p, ffmpeg=ffmpeg, ffprobe=ffprobe,
                fps=float(opts.get("sharpness_fps", SHARPNESS_FPS)),
                scale_width=opts.get("sharpness_width"),
                use_numpy=opts.get("use_numpy"), timeout_s=timeout_s)
        except MotionQASkip as exc:
            sharp = {"available": False, "reason": str(exc)}
    else:
        sharp = {"available": False, "reason": "disabled"}
    return info, ts, ys, foot, sharp


def _report(base: dict, thresholds: dict, p: Path, opts: dict, info: dict,
            ts, ys, foot: dict, sharp: dict, *, ffprobe: str) -> dict:
    """Build the motion-qa/1 report from the measured curves and sub-reports."""
    if len(ys) < 8:
        return {**base, "exists": True, "ok": False,
                "error": "too_few_samples", "frames": len(ys),
                "flags": [], "advisories": []}
    try:
        fps_info = detect_fps(p, ffprobe=ffprobe)
    except MotionQASkip as exc:
        fps_info = {"fps": 0.0, "pulldown": False, "packets": 0,
                    "error": str(exc)}
    fps = fps_info.get("fps") or info.get("fps") or 0.0
    core = analyse_curve(
        ts, ys, fps=float(fps), pulldown=bool(fps_info.get("pulldown")),
        include_curve=_truthy(opts.get("include_curve", True)),
        **thresholds)
    if not core.get("ok"):
        return {**base, "exists": True, "ok": False,
                "error": core.get("reason", "analyse_failed"),
                "flags": [], "advisories": []}

    advisories: list[dict] = []
    if core["end_stall"]:
        advisories.append({
            "code": "end_stall",
            "detail": (f"last 2 s motion is {core['end_ratio']:.0%} of the "
                       f"middle (< {thresholds['end_stall_ratio']:.0%}) — the "
                       "clip stalls at the end"),
            "value": core["end_ratio"],
            "threshold": thresholds["end_stall_ratio"],
        })
    if core["opening_weak"]:
        advisories.append({
            "code": "opening_weak",
            "detail": (f"opening 0.8 s motion is {core['opening_ratio']:.0%} "
                       f"of the middle (< {thresholds['opening_weak_ratio']:.0%})"
                       " — weak opening"),
            "value": core["opening_ratio"],
            "threshold": thresholds["opening_weak_ratio"],
        })
    if core["low_motion_dead_zone"]:
        advisories.append({
            "code": "low_motion_dead_zone",
            "detail": (f"longest low-motion span {core['low_motion_span_s']:.2f}"
                       f" s (> {thresholds['low_motion_max_s']:g} s under "
                       f"{thresholds['low_motion_fraction']:.0%} of overall) "
                       f"starts at {core['low_motion_at_s']:.2f} s"),
            "value": core["low_motion_span_s"],
            "threshold": thresholds["low_motion_max_s"],
        })
    if core["few_motion_peaks"]:
        advisories.append({
            "code": "few_motion_peaks",
            "detail": (f"{core['peak_count']} 24fps-equivalent motion peaks "
                       f"(> {thresholds['peak_factor']:g}x overall) < "
                       f"{thresholds['peak_count_min']} — advisory for action "
                       "clips; ignore for calm/dialogue shots"),
            "value": core["peak_count"],
            "threshold": thresholds["peak_count_min"],
        })
    if core["overall_too_static"]:
        advisories.append({
            "code": "overall_too_static",
            "detail": (f"overall {core['overall_24fps']:.2f} (24fps eq.) < "
                       f"{thresholds['overall_static_min']:g} — very still; "
                       "ratios may be distorted"),
            "value": core["overall_24fps"],
            "threshold": thresholds["overall_static_min"],
        })
    elif core.get("overall_too_static_suppressed"):
        advisories.append({
            "code": "overall_too_static_suppressed",
            "note": core.get("overall_static_note"),
            "detail": (f"overall {core['overall_24fps']:.2f} (24fps eq.) < "
                       f"{thresholds['overall_static_min']:g} but this is a "
                       "continuous shot with no cut jumps (0 cut spikes, "
                       "end_stall false, low_motion_span_s 0, "
                       f"{core['peak_count']} motion peaks) — overall_too_static "
                       "suppressed: continuous_shot_no_cut_jumps"),
            "value": core["overall_24fps"],
            "threshold": thresholds["overall_static_min"],
        })
    if core["pulldown"]:
        advisories.append({
            "code": "pulldown",
            "detail": ("alternating frame intervals (2:3 pulldown) — real "
                       f"fps {core['fps']:g} over {fps_info.get('packets', 0)}"
                       " packets"),
        })
    if core.get("opening_stall"):
        advisories.append({
            "code": "opening_stall",
            "detail": (f"first {core['opening_stall_frames']} frame(s) "
                       f"(~{core['recommended_head_trim_s']:.2f} s) are low-motion "
                       f"warmup (< {thresholds['opening_stall_fraction']:.0%} of "
                       "median frame motion) — hard-cut "
                       "recommended_head_trim_s from the head so the shot opens "
                       "mid-motion instead of dragging or fast-forwarding it"),
            "value": core["recommended_head_trim_s"],
            "frames": core["opening_stall_frames"],
            "threshold_s": thresholds["opening_stall_cap_s"],
        })
    if foot.get("detected"):
        advisories.append({
            "code": "footplant_slide",
            "heuristic": True,
            "detail": ("border-vs-centre motion proxy: " +
                       ", ".join(foot.get("slide_seconds", [])[:8]) +
                       " — heuristic, confirm foot contact on frames"),
            "spans": foot.get("spans", []),
            "thresholds": foot.get("thresholds"),
        })

    out = {
        **base,
        "exists": True,
        "ok": True,
        "info": {
            "width": info.get("width"), "height": info.get("height"),
            "duration_s": info.get("duration_s"), "codec": info.get("codec"),
            "container_fps": info.get("fps"),
        },
        **{k: v for k, v in core.items() if k != "ok"},
        "footplant_slide": foot,
        "sharpness": sharp,
        "advisories": advisories,
    }
    json.dumps(out)  # sanity: always JSON-serialisable
    return out


def motion_qa(video, options: dict | None = None, *,
              ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe",
              timeout_s: int = 600, shared: dict | None = None) -> dict:
    """Motion QA of one rendered video -> structured ``motion-qa/1`` JSON.

    Metrics (all 0 paid calls, read-only): 24 fps-normalised motion curve,
    opening_ratio / opening_weak, end_ratio / end_stall, low_motion_span_s /
    low_motion_dead_zone, peak_count / few_motion_peaks, overall_too_static,
    real fps + 2:3 pulldown, footplant_slide (heuristic), sharpness
    (Laplacian variance median / p10).  options: include_curve (True),
    footplant (True), sharpness (True), use_numpy (None=auto), sharpness_fps,
    sharpness_width, and threshold overrides (end_stall_ratio,
    opening_weak_ratio, low_motion_max_s, low_motion_fraction, peak_factor,
    peak_count_min, overall_static_min, footplant_border_min,
    footplant_ratio_min).

    One ffmpeg decode carries the curve + the enabled sub-passes (footplant
    crops, sharpness frames); a disabled sub-pass adds no branch.  ffprobe
    runs once (``ffmpeg_shared.shared_probe``, shared with video_audit).
    """
    opts = _options(options)
    p = Path(str(video))
    base = _base(video)
    if not p.is_file():
        return {**base, "exists": False, "ok": False,
                "error": "video_file_missing",
                "detail": f"video not found: {video}",
                "flags": [], "advisories": []}
    thresholds = _thresholds(opts)
    probe = (shared if shared is not None
             else ffmpeg_shared.shared_probe(p, ffprobe=ffprobe))
    try:
        info, ts, ys, foot, sharp = _acquire_motion(
            p, opts, ffmpeg=ffmpeg, ffprobe=ffprobe, timeout_s=timeout_s,
            probe=probe)
    except MotionQASkip as exc:
        return {**base, "exists": True, "ok": False, "error": str(exc),
                "flags": [], "advisories": []}
    return _report(base, thresholds, p, opts, info, ts, ys, foot, sharp,
                   ffprobe=ffprobe)


def motion_qa_from_pass(video, options: dict | None = None, *,
                        probe: dict | None = None,
                        pass_result: dict | None = None,
                        plan: dict | None = None, ffmpeg: str = "ffmpeg",
                        ffprobe: str = "ffprobe", timeout_s: int = 600) -> dict:
    """``motion-qa/1`` built from a shared one-decode pass (video_audit).

    ``video_audit`` runs one split-graph decode for all its checks; when
    ``options={'motion_qa': True}`` it adds the motion branches from
    ``plan_pass`` and hands the pass result here, so the motion report costs
    no extra ffmpeg decode.  Falls back to ``motion_qa()`` (own single pass
    or legacy passes) when the shared pass is missing or carried no curve.
    """
    opts = _options(options)
    p = Path(str(video))
    base = _base(video)
    if not p.is_file():
        return {**base, "exists": False, "ok": False,
                "error": "video_file_missing",
                "detail": f"video not found: {video}",
                "flags": [], "advisories": []}
    if probe is None:
        probe = ffmpeg_shared.shared_probe(p, ffprobe=ffprobe)
    if pass_result is not None and pass_result.get("ok") and plan is not None:
        try:
            info = _info_from_shared(probe)
            texts = pass_result.get("text") or {}
            ts, ys = parse_curve_output(texts.get("curve_full", ""))
            if ys:
                meta = plan.get("meta") or {}
                foot = (_foot_from_pass(pass_result, opts)
                        if meta.get("footplant") else _disabled_foot())
                if not _truthy(opts.get("sharpness", True)):
                    sharp = {"available": False, "reason": "disabled"}
                elif meta.get("sharp"):
                    sharp = _sharp_from_pass(pass_result, plan)
                else:
                    sharp = {"available": False,
                             "reason": "video_stream_missing"}
                return _report(base, _thresholds(opts), p, opts, info, ts, ys,
                               foot, sharp, ffprobe=ffprobe)
        except (MotionQASkip, KeyError, TypeError):
            pass
    return motion_qa(video, options, ffmpeg=ffmpeg, ffprobe=ffprobe,
                     timeout_s=timeout_s, shared=probe)


motion_qa_report = motion_qa
