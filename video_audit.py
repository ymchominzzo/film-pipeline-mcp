"""Post-generation render audit of a finished video — pure stdlib + ffmpeg/ffprobe CLI.

Where ``clip_gate.py`` is the *pre-generation* lint (clip cards, text/field
only), this is the *post-generation* render gate: it measures the encoded
file and returns a structured ``video-audit/1`` verdict (0 paid calls).

Adapted from **editvideo-agent** (https://github.com/lamtung0487-droid/editvideo-agent,
Apache License 2.0, Copyright 2026 the EditVideo Agent authors):

* ``editvideo/review.py`` — ``frozen_share`` (L2212), ``still_runs`` (L2246),
  ``black_cuts`` (L2122), ``_letterbox`` (L1654) and their thresholds.
* ``editvideo/shortform.py`` — cut detection (``cuts_of`` / ``visual_cuts``),
  ``flash_cut`` (< 9 frames), ``fast_pace`` (> 0.6 cuts/s after 3 s; band
  0.19-0.52 cuts/s), ``long_still`` (> 5.3 s), loudness band.
* ``editvideo/platforms.py`` — ``ADS_PX`` ad safe zones / ``ORGANIC_SAFE``
  at 1080x1920 (TikTok / Reels / Shorts) and the -14 LUFS / -1 dBTP targets.

Changes for this repo: numpy / OpenCV / Pillow are replaced by ffmpeg
rawvideo pipes decoded with the standard library only —

* frozen_share: 160x90 ``gray`` frames (top-5 % pixel change < 0.6,
  mean > 20, run >= 0.5 s);
* still_runs: 320x180 ``gray`` at 2 fps (3.0 s window, >= 92 % of pixels
  within +-6 levels, step 0.5 s);
* cuts: 64-px wide ``rgb24`` at 30 fps, colour frame diff + a 4x4x4 RGB
  histogram Bhattacharyya distance (OpenCV's HSV 24x16 histogram is
  approximated by 64 RGB bins — thresholds kept at 0.45 / 12 / 3x local);
* black_cuts: ffmpeg ``blackdetect`` at 320 px + luma of the frame 1.5
  frames before the run (``hard`` = luma > 25, a hard cut to black rather
  than a fade);
* letterbox: row-max <= 6 in every 2 fps sample, 0.8-15 % of the height,
  picture (> 8) in the rows right inside the bar;
* loudness: ffmpeg ``ebur128=peak=true`` summary (integrated LUFS, LRA,
  true peak).
* Ref 1+2 alignment diagnostics (non-fatal telemetry, never a finding):
  ``rhythm_grid_snap_ratio`` (shot durations within +-0.08 s of a 0.5 s
  grid), ``silence_vacuum_pairs`` (pre-peak 0.4-1.3 s and post-peak 0.25 s
  audio dips vs local peak / median RMS), ``palette_flip_events`` (sharp
  global B>R crossings and 2-7 frame monochrome impact flashes) and
  ``peak_highfreq_note`` (loudness peak time + zero-crossing / high-band
  hint: close high-frequency slash vs broad rumble).
* Motion QA diagnostics (non-fatal, opt-in, 2026-12-25): with
  ``options={'motion_qa': True}`` ``diagnostics.motion_qa`` carries the
  ``motion-qa/1`` report from ``motion_qa.py`` — ported from
  **h3-combat-impact** (https://github.com/ayase0307/h3-combat-impact, MIT
  License, Copyright (c) 2026 ayase0307): 24 fps-normalised motion curve,
  end_stall, opening_weak, low_motion_span_s, peak_count, footplant_slide
  heuristic and sharpness proxy.  Never changes passed/verdict (off by
  default: on a 15 s 720p clip the opt-in adds ~3 s).
* Single-decode passes (H-3, ``ffmpeg_shared``): every enabled measurement is
  a branch of ONE ffmpeg ``split`` filter graph (video decoded once); audio
  PCM + ``ebur128`` share one audio-only process; ffprobe runs once.  With
  ``motion_qa`` on, its branches ride the same decode.  A disabled check
  (``checks: {name: "off"}``) adds no branch and no measurement.

Per-shot logic of the source is collapsed to a whole-clip measurement.
A missing filter, missing ffmpeg or a missing audio stream is reported in
``skipped[]`` — never invented as a value.  Every finding is a warning by
default and overridable (``overrides`` / ``checks`` / ``severity`` /
``strict``), like ``clip_gate.py``.
"""
from __future__ import annotations

import math
import operator
import re
import shutil
import statistics
import subprocess
from collections import Counter
from pathlib import Path

import ffmpeg_shared  # one-decode pass + shared ffprobe (with motion_qa)
import motion_qa  # h3-combat-impact motion QA (MIT) — optional diagnostics

__all__ = [
    "audit_video", "check_video", "audit", "probe", "frozen_share_from_frames",
    "still_runs_from_frames", "analyze_cuts", "visual_cuts",
    "longest_still_from_diffs", "black_cuts", "letterbox_bars",
    "measure_loudness", "platform_zones_px", "safe_area_px",
    "rhythm_grid_snap", "audio_vacuum_pairs", "palette_flip_events",
    "peak_highfreq_note",
    "PLATFORM_AD_SAFE_PX", "PLATFORMS", "ORGANIC_SAFE", "CUT_RATE_BAND",
    "FLASH_CUT_FRAMES", "LONGEST_STILL_S", "LOUDNESS_TARGET_LUFS",
    "CHECK_NAMES", "RULES", "VideoAuditSkip",
]

SCHEMA = "video-audit/1"
TOOL = "film-pipeline"
_LIMIT = ("render measurement only (0 paid calls) — pixels/loudness on the "
          "encoded file; meaning, mood, intent and whether to regenerate are "
          "human review")

# ---------------------------------------------------------------------
# short-form platform tables (editvideo-agent platforms.py, Apache-2.0)
# ---------------------------------------------------------------------

W_PX, H_PX = 1080, 1920

# Published ad safe zones in px at 1080x1920 (TikTok template 720x1280:
# 160 top / 440 bottom / 80 sides; the right action rail ~180 px from
# y~840 was measured by a third party; Shorts read from Google's guide).
PLATFORM_AD_SAFE_PX: dict[str, dict] = {
    "tiktok": {"top": 240, "bottom": 660, "left": 120, "right": 120,
               "rail": (900, 840)},
    "reels": {"top": 269, "bottom": 672, "left": 65, "right": 65,
              "rail": None},
    "shorts": {"top": 288, "bottom": 672, "left": 48, "right": 192,
               "rail": None},
}
PLATFORMS = tuple(PLATFORM_AD_SAFE_PX)
# Common organic safe area (normalised x0, y0, x1, y1).
ORGANIC_SAFE = (0.08, 0.12, 0.82, 0.78)
PLATFORM_MAX_SECONDS = {"tiktok": 600, "reels": 180, "shorts": 180}

# Short-form rule bounds (shortform.py).
CUT_RATE_BAND = (0.19, 0.52)     # cuts/s after the first 3 s (50 top talkers, A)
CUT_RATE_FAST_MAX = 0.6          # > 0.6 cuts/s -> fast_pace
FLASH_CUT_FRAMES = 9             # cuts closer than 9 frames (0.3 s) -> flash_cut
LONGEST_STILL_S = 5.3            # still pair run longer than this -> long_still
LOUDNESS_TARGET_LUFS = -14.0     # YouTube norm; ± 1.5 LU band
LOUDNESS_TOLERANCE_LU = 1.5
TRUE_PEAK_MAX_DBTP = -1.0        # EBU R128: <= -1 dBTP
ANALYSIS_FPS = 30

# review.py thresholds.
FROZEN_SHARE_MAX = 0.05          # finding threshold on top of frozen_share
FROZEN_MIN_S = 0.5
FROZEN_PIXEL_DIFF_MAX = 0.6      # mean of the top-5 % pixel change
FROZEN_LUMA_MIN = 20.0
STILL_WINDOW_S = 3.0
STILL_DELTA = 6
STILL_STATIC_SHARE = 0.92
STILL_STEP_S = 0.5
BLACK_MIN_SECONDS = 0.15
BLACK_PIX_TH = 0.08
BLACK_HARD_LUMA = 25.0
LETTERBOX_MAX_ROW = 6
LETTERBOX_MIN_FRAC = 0.008
LETTERBOX_MAX_FRAC = 0.15
LETTERBOX_MIN_PICTURE = 8.0
LONG_STILL_DIFF = 0.35

# cut detection (shortform.py cuts_of / visual_cuts).
_HIST_CUT = 0.45
_DIFF_CUT = 12.0
_SPIKE_CUT = 3.0
_DIFF_VISUAL = 6.0
_SPIKE_VISUAL = 4.0

CUT_WIDTH = 64   # small rgb24 analysis width for cut detection

# Ref 1+2 alignment diagnostic telemetry (reported, never a warning)
RHYTHM_GRID_S = 0.5
RHYTHM_GRID_TOL_S = 0.08
VACUUM_PRE_WINDOW_S = (0.4, 1.3)
VACUUM_POST_WINDOW_S = 0.25
VACUUM_PRE_DIP_DB = 6.0
VACUUM_POST_DIP_DB = 3.0
PALETTE_FLASH_MIN_FRAMES = 2
PALETTE_FLASH_MAX_FRAMES = 7
PALETTE_SAT_LOW = 12.0
DIAG_RMS_WIN_S = 0.05

# ---------------------------------------------------------------------
# rules / checks
# ---------------------------------------------------------------------

CHECK_NAMES = ("delivery", "frozen_share", "still_runs", "black_cuts",
               "letterbox", "cut_rate", "long_still", "loudness")

# rule -> (check, default severity, fix line)
RULES: dict[str, tuple[str, str, str]] = {
    "video_not_vertical": (
        "delivery", "warning",
        "deliver 9:16 at 1080x1920 (>= 720 wide) with the picture filling "
        "the frame — 9:16 without bars performed best in platform data",
    ),
    "video_too_long": (
        "delivery", "warning",
        "check the platform's length limit / trim the clip",
    ),
    "video_frozen_share": (
        "frozen_share", "warning",
        "the picture stops changing for over half a second — keep something "
        "moving (subject, camera or particles) instead of a held frame",
    ),
    "video_still_runs": (
        "still_runs", "warning",
        "a card/window where >= 92 % of pixels hold still for 3 s reads as "
        "a slide — add motion, cut shorter, or reveal something",
    ),
    "video_hard_black_cut": (
        "black_cuts", "warning",
        "a hard cut into black reads as the film breaking — fade through "
        "the transition or cut straight to the next picture",
    ),
    "video_letterbox": (
        "letterbox", "warning",
        "black bars waste the phone screen — fill 9:16 (reframe or cover)",
    ),
    "video_flash_cut": (
        "cut_rate", "warning",
        "a picture held under 0.3 s between two cuts reads as a glitch — "
        "merge the shots or move a cut",
    ),
    "video_fast_pace": (
        "cut_rate", "warning",
        "faster than the top short-form band (0.19-0.52 cuts/s): cut on "
        "meaning, not on every beat",
    ),
    "video_long_still": (
        "long_still", "warning",
        "the picture does not change for over 5 s — move, cut or reveal "
        "(a reading hold is fine if intended)",
    ),
    "video_loudness": (
        "loudness", "warning",
        "deliver about -14 LUFS integrated (± 1.5 LU) — mobile feeds play "
        "loud and platforms normalise",
    ),
    "video_true_peak": (
        "loudness", "warning",
        "peaks above -1 dBTP distort after the platform's re-encode — "
        "lower the limiter ceiling",
    ),
}

# Evidence grade behind each rule (platforms.py EVIDENCE): S standard/spec,
# PR peer-reviewed, P platform research (correlational), A academic
# not peer-reviewed, H heuristic.
EVIDENCE: dict[str, str] = {
    "video_not_vertical": "P — TikTok ads: 9:16 without bars +91%, >=720p +312%",
    "video_too_long": "S — published upload limits",
    "video_frozen_share": "H — review.py frozen_share (round 13 overuse finding)",
    "video_still_runs": "H — review.py still_runs (cards read as slides)",
    "video_hard_black_cut": "H — review.py black_cuts (hard cut to black)",
    "video_letterbox": "P — TikTok ads: 9:16 without bars +91%",
    "video_flash_cut": "A — cut-rate study (50 top talking-head TikToks)",
    "video_fast_pace": "A — 0.19-0.52 cuts/s; faster pacing lowered completion",
    "video_long_still": "H — low-pace percentile of the same 50 videos",
    "video_loudness": "H — -14 LUFS measured YouTube norm",
    "video_true_peak": "S — EBU R128 family: <= -1 dBTP",
}

_STATE_RANK = {"pass": 0, "skipped": 0, "override": 1, "warning": 2,
               "error": 3}


class VideoAuditSkip(Exception):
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
    if "/" in name or (Path(name).is_absolute()):
        return name if Path(name).is_file() else None
    return shutil.which(name)


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fps(rate) -> float | None:
    if not isinstance(rate, str) or "/" not in rate:
        return _float(rate)
    num, _, den = rate.partition("/")
    num_f, den_f = _float(num), _float(den)
    if num_f is None or not den_f:
        return None
    return round(num_f / den_f, 3)


def _add_state(states: dict, check: str, state: str) -> None:
    cur = states.get(check, "pass")
    if _STATE_RANK.get(state, 0) >= _STATE_RANK.get(cur, 0):
        states[check] = state


def _run_frames(path, vf: str, frame_bytes: int, pix_fmt: str,
                ffmpeg: str = "ffmpeg", timeout_s: int = 900):
    """Yield raw decoded frames (bytes) from an ffmpeg rawvideo pipe."""
    exe = _tool(ffmpeg)
    if not exe:
        raise VideoAuditSkip("ffmpeg_unavailable")
    argv = [exe, "-v", "error", "-nostdin", "-i", str(path), "-an",
            "-vf", vf, "-pix_fmt", pix_fmt, "-f", "rawvideo", "-"]
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL,
                            stdin=subprocess.DEVNULL)
    rc = None
    try:
        while True:
            buf = proc.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            yield buf
    finally:
        try:
            proc.stdout.close()
        except OSError:
            pass
        try:
            rc = proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = -9
    if rc not in (0, None):
        raise VideoAuditSkip(f"decode_failed (ffmpeg exit {rc})")


# ---------------------------------------------------------------------
# platform tables
# ---------------------------------------------------------------------

def platform_zones_px(platform: str = "tiktok") -> dict:
    """Ad-zone rectangles in px at 1080x1920 (reference: platforms.py zones)."""
    if platform not in PLATFORM_AD_SAFE_PX:
        raise ValueError("platform must be one of " + ", ".join(PLATFORMS))
    p = PLATFORM_AD_SAFE_PX[platform]
    out = {
        "top": {"x0": 0, "y0": 0, "x1": W_PX, "y1": p["top"]},
        "bottom": {"x0": 0, "y0": H_PX - p["bottom"], "x1": W_PX,
                   "y1": H_PX},
        "left": {"x0": 0, "y0": 0, "x1": p["left"], "y1": H_PX},
        "right": {"x0": W_PX - p["right"], "y0": 0, "x1": W_PX,
                  "y1": H_PX},
    }
    if p["rail"]:
        out["right_rail"] = {"x0": p["rail"][0], "y0": p["rail"][1],
                             "x1": W_PX, "y1": H_PX - p["bottom"]}
    return out


def safe_area_px(platform: str = "all") -> dict:
    """Rectangle (px, 1080x1920) clear of the ad UI.

    platform "all" = clear on TikTok, Reels and Shorts at once
    (platforms.py safe_area, kind="ads").
    """
    if platform != "all" and platform not in PLATFORM_AD_SAFE_PX:
        raise ValueError("platform must be all, " + ", ".join(PLATFORMS))
    names = PLATFORMS if platform == "all" else (platform,)
    x0 = max(PLATFORM_AD_SAFE_PX[n]["left"] for n in names) / W_PX
    x1 = 1 - max(PLATFORM_AD_SAFE_PX[n]["right"] for n in names) / W_PX
    for n in names:
        rail = PLATFORM_AD_SAFE_PX[n]["rail"]
        if rail:
            x1 = min(x1, rail[0] / W_PX)
    y0 = max(PLATFORM_AD_SAFE_PX[n]["top"] for n in names) / H_PX
    y1 = 1 - max(PLATFORM_AD_SAFE_PX[n]["bottom"] for n in names) / H_PX
    return {
        "platform": platform,
        "panel": f"{W_PX}x{H_PX}",
        "left_px": round(x0 * W_PX), "top_px": round(y0 * H_PX),
        "right_px": round(x1 * W_PX), "bottom_px": round(y1 * H_PX),
        "width_px": round((x1 - x0) * W_PX),
        "height_px": round((y1 - y0) * H_PX),
        "organic_safe": list(ORGANIC_SAFE),
    }


# ---------------------------------------------------------------------
# pure measurements (unit-testable without ffmpeg)
# ---------------------------------------------------------------------

def frozen_share_from_frames(frames, fps: float = float(ANALYSIS_FPS),
                             min_s: float = FROZEN_MIN_S) -> dict:
    """Share of runtime on a frozen picture (review.py frozen_share).

    ``frames``: 160x90 gray bytes.  A frame is still when the mean of the
    top-5 % pixel change is < 0.6 and the frame is not black (mean > 20);
    runs of >= ``min_s`` seconds count.
    """
    prev = None
    run = 0
    runs = 0
    secs = 0
    n = 0
    for f in frames:
        n += 1
        if prev is not None:
            d = bytes(map(abs, map(operator.sub, f, prev)))
            k = len(d) // 20
            top = sum(sorted(d)[-k:]) / k if k else 0.0
            mean = sum(f) / len(f)
            if top < FROZEN_PIXEL_DIFF_MAX and mean > FROZEN_LUMA_MIN:
                run += 1
            else:
                if run + 1 >= min_s * fps:
                    runs += 1
                    secs += run + 1
                run = 0
        prev = f
    if prev is not None and run + 1 >= min_s * fps:
        runs += 1
        secs += run + 1
    duration = n / fps if fps else 0.0
    return {
        "share": round(secs / n, 4) if n else 0.0,
        "seconds": round(secs / fps, 2) if fps else 0.0,
        "runs": runs,
        "frames": n,
        "duration_s": round(duration, 2),
    }


def still_runs_from_frames(frames, step: float = STILL_STEP_S,
                           window: float = STILL_WINDOW_S,
                           delta: int = STILL_DELTA,
                           static: float = STILL_STATIC_SHARE,
                           luma_min: float = 20.0) -> dict:
    """Rolling static windows (review.py still_runs).

    ``frames``: 320x180 gray at ``step`` seconds.  For every ``window``-second
    window: share of pixels that never move by more than ``delta`` levels; a
    run is where that share stays >= ``static`` on a picture not black.
    """
    k = max(1, int(round(window / step)))
    flags: list[float | None] = []
    for i in range(0, max(0, len(frames) - k)):
        chunk = frames[i:i + k + 1]
        mid = chunk[len(chunk) // 2]
        if sum(mid) / len(mid) <= luma_min:
            flags.append(None)
            continue
        hi = list(map(max, *chunk))
        lo = list(map(min, *chunk))
        share = sum(1 for a, b in zip(hi, lo) if a - b <= delta) / len(hi)
        flags.append(share)
    runs: list[dict] = []
    cur = None
    for i, s in enumerate(flags + [None]):
        if s is not None and s >= static:
            if cur is None:
                cur = {"i": i, "shares": []}
            cur["shares"].append(s)
        elif cur is not None:
            shares = cur["shares"]
            n = len(shares)
            runs.append({
                "start_s": round(cur["i"] * step, 2),
                "seconds": round((n - 1) * step + window, 2),
                "static_share": round(statistics.median(shares), 3),
            })
            cur = None
    secs = sum(r["seconds"] for r in runs)
    total = len(frames) * step
    return {
        "runs": runs,
        "seconds": round(secs, 2),
        "share": round(secs / max(total, 1e-6), 4) if total else 0.0,
        "sampled_frames": len(frames),
    }


def _coarse_hist(rgb: bytes) -> list[float]:
    """4x4x4 RGB histogram, normalised (stand-in for cv2 HSV 24x16)."""
    n = len(rgb) // 3
    counts = [0] * 64
    r, g, b = rgb[0::3], rgb[1::3], rgb[2::3]
    for key, c in Counter(zip(r, g, b)).items():
        idx = ((key[0] >> 6) << 4) | ((key[1] >> 6) << 2) | (key[2] >> 6)
        counts[idx] += c
    return [c / n for c in counts] if n else counts


def _bhattacharyya(p: list[float], q: list[float]) -> float:
    """OpenCV HISTCMP_BHATTACHARYYA: sqrt(1 - sum(sqrt(p*q)))."""
    bc = sum(math.sqrt(a * b) for a, b in zip(p, q))
    return math.sqrt(max(0.0, 1.0 - bc))


def visual_cuts(diffs: list[float], cuts: list[int]) -> list[int]:
    """Hard cuts + framing cuts (one-frame spikes of change; shortform.py)."""
    out = set(cuts)
    n = len(diffs)
    for i in range(1, n):
        local = statistics.median(diffs[max(1, i - 6):i + 7]) if n > 2 else 0.0
        if diffs[i] > _DIFF_VISUAL and diffs[i] > _SPIKE_VISUAL * local \
                and diffs[i] >= diffs[max(1, i - 1)] \
                and diffs[i] >= diffs[min(n - 1, i + 1)]:
            out.add(i)
    return sorted(out)


def analyze_cuts(frames, fps: float = float(ANALYSIS_FPS)) -> dict:
    """Hard cuts / visual cuts / per-frame colour diff over small rgb24 frames."""
    n = len(frames)
    diffs: list[float] = [0.0]
    hists: list[list[float]] = []
    for i, f in enumerate(frames):
        hists.append(_coarse_hist(f))
        if i:
            d = bytes(map(abs, map(operator.sub, f, frames[i - 1])))
            diffs.append(sum(d) / len(d) if d else 0.0)
    cuts: list[int] = []
    for i in range(1, n):
        local = statistics.median(diffs[max(1, i - 6):i + 7]) if n > 2 else 0.0
        if _bhattacharyya(hists[i - 1], hists[i]) > _HIST_CUT \
                and diffs[i] > _DIFF_CUT and diffs[i] > _SPIKE_CUT * local:
            cuts.append(i)
    vis = visual_cuts(diffs, cuts)
    return {"frames": n, "diffs": diffs, "cuts": cuts, "visual_cuts": vis}


def longest_still_from_diffs(diffs, fps: float = float(ANALYSIS_FPS),
                             threshold: float = LONG_STILL_DIFF) -> dict:
    """Longest run of frame pairs with change < 0.35 (shortform.py long_still)."""
    run = best = best_at = 0
    for i in range(1, len(diffs)):
        if diffs[i] < threshold:
            run += 1
            if run > best:
                best, best_at = run, i - run
        else:
            run = 0
    return {
        "longest_still_s": round(best / fps, 2),
        "start_s": round((best_at + 1) / fps, 2) if best else None,
    }


# ---------------------------------------------------------------------
# Ref 1+2 alignment diagnostics — non-fatal telemetry, no findings
# ---------------------------------------------------------------------
# Measured on the two 2026-12-24 reference studies: shot lengths snap to a
# 0.5 s grid (74 segments, 55 within +-0.07 s); loud peaks are bracketed by
# a pre-peak silence dip (0.4-1.3 s) and a 0.25 s post-peak vacuum; palette
# flips (B>R) and 2-7 frame monochrome impact flashes mark the transitions;
# the threat peak is a close high-frequency slash, not a broad rumble.

def rhythm_grid_snap(cut_frames, fps: float = float(ANALYSIS_FPS),
                     total_frames: int | None = None,
                     grid: float = RHYTHM_GRID_S,
                     tol: float = RHYTHM_GRID_TOL_S) -> dict:
    """Fraction of shot durations within +-tol of a ``grid`` multiple."""
    cuts = sorted(int(c) for c in cut_frames if int(c) > 0)
    if total_frames is None:
        total_frames = (cuts[-1] if cuts else 0)
    end = int(total_frames)
    bounds = [0] + [c for c in cuts if c < end] + [end]
    durations = [round((b - a) / fps, 3)
                 for a, b in zip(bounds, bounds[1:]) if b > a]

    def _snapped(d: float) -> bool:
        k = round(d / grid)
        return k >= 1 and abs(d - k * grid) <= tol

    snapped = sum(1 for d in durations if _snapped(d))
    n = len(durations)
    return {
        "shots": n,
        "snapped": snapped,
        "grid_s": grid,
        "tol_s": tol,
        "ratio": round(snapped / n, 3) if n else None,
        "off_grid_s": [d for d in durations if not _snapped(d)][:8],
    }


def _decode_pcm(path, ffmpeg: str = "ffmpeg", rate: int = 16000,
                timeout_s: int = 900):
    """Decode the audio stream to mono signed 16-bit samples at ``rate`` Hz."""
    exe = _tool(ffmpeg)
    if not exe:
        raise VideoAuditSkip("ffmpeg_unavailable")
    argv = [exe, "-v", "error", "-nostdin", "-i", str(path), "-vn",
            "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"]
    proc = subprocess.run(argv, capture_output=True, timeout=timeout_s)
    if proc.returncode != 0 or not proc.stdout:
        raise VideoAuditSkip("audio_decode_failed")
    return ffmpeg_shared.pcm_samples(proc.stdout), rate


def _rms_blocks(samples, rate: int, win_s: float = DIAG_RMS_WIN_S) -> list[float]:
    step = max(1, int(round(rate * win_s)))
    out: list[float] = []
    for i in range(0, len(samples) - step + 1, step):
        chunk = samples[i:i + step]
        energy = sum(map(operator.mul, chunk, chunk)) / step
        rms = math.sqrt(energy) / 32768.0
        out.append(round(20 * math.log10(rms), 2) if rms > 1e-9 else -120.0)
    return out


def audio_vacuum_pairs(samples, rate: int = 16000,
                       win_s: float = DIAG_RMS_WIN_S,
                       pre_window: tuple[float, float] = VACUUM_PRE_WINDOW_S,
                       post_window_s: float = VACUUM_POST_WINDOW_S,
                       pre_dip_db: float = VACUUM_PRE_DIP_DB,
                       post_dip_db: float = VACUUM_POST_DIP_DB,
                       max_pairs: int = 6) -> dict:
    """Pre-peak (0.4-1.3 s) and post-peak (0.25 s) dips around loud peaks."""
    blocks = _rms_blocks(samples, rate, win_s)
    n = len(blocks)
    if n < 4:
        return {"pairs": [], "count": 0, "vacuum_pairs": 0, "blocks": n,
                "median_db": None, "max_db": None, "max_time_s": None}
    audible = [b for b in blocks if b > -90.0]
    median_db = round(statistics.median(audible), 2) if audible else -120.0
    max_db = max(blocks)
    max_i = blocks.index(max_db)
    radius = max(1, int(round(0.25 / win_s)))
    sep = max(1, int(round(0.5 / win_s)))
    peaks: list[int] = []
    for i in range(n):
        lo, hi = max(0, i - radius), min(n, i + radius + 1)
        if blocks[i] < max(blocks[lo:hi]) or blocks[i] < max_db - 12.0 \
                or blocks[i] <= median_db + 1.0:
            continue
        if not peaks or i - peaks[-1] >= sep:
            peaks.append(i)
        elif blocks[i] > blocks[peaks[-1]]:
            peaks[-1] = i
    if not peaks:
        peaks = [max_i]
    peaks.sort(key=lambda i: (-blocks[i], i))
    pairs: list[dict] = []
    vac = 0
    for i in sorted(peaks[:max_pairs]):
        peak_db = blocks[i]
        pre_hi = max(0, i - int(round(pre_window[0] / win_s)))
        pre_lo = max(0, i - int(round(pre_window[1] / win_s)))
        pre_slice = blocks[pre_lo:pre_hi] or [peak_db]
        post_lo = min(n, i + 1)
        post_hi = min(n, i + 1 + max(1, int(round(post_window_s / win_s))))
        post_slice = blocks[post_lo:post_hi] or [peak_db]
        pre_min = min(pre_slice)
        post_min = min(post_slice)
        d_pre = round(peak_db - pre_min, 2)
        d_post = round(peak_db - post_min, 2)
        is_vac = d_pre >= pre_dip_db and d_post >= post_dip_db
        vac += int(is_vac)
        pairs.append({
            "time_s": round(i * win_s + win_s / 2, 2),
            "peak_db": peak_db,
            "pre_min_db": pre_min,
            "post_min_db": post_min,
            "pre_dip_db": d_pre,
            "post_dip_db": d_post,
            "pre_vs_median_db": round(pre_min - median_db, 2),
            "post_vs_median_db": round(post_min - median_db, 2),
            "vacuum_pair": is_vac,
        })
    return {
        "pairs": pairs,
        "count": len(pairs),
        "vacuum_pairs": vac,
        "blocks": n,
        "median_db": median_db,
        "max_db": max_db,
        "max_time_s": round(max_i * win_s + win_s / 2, 2),
        "pre_window_s": list(pre_window),
        "post_window_s": post_window_s,
        "pre_dip_threshold_db": pre_dip_db,
        "post_dip_threshold_db": post_dip_db,
    }


def _frame_rgb_stats(rgb: bytes, stride: int = 4):
    r = rgb[0::3][::stride]
    g = rgb[1::3][::stride]
    b = rgb[2::3][::stride]
    n = max(1, len(r))
    mr, mg, mb = sum(r) / n, sum(g) / n, sum(b) / n
    chroma = (sum(abs(x - y) for x, y in zip(r, g))
              + sum(abs(y - z) for y, z in zip(g, b))
              + sum(abs(z - x) for z, x in zip(b, r))) / (3 * n)
    luma = 0.299 * mr + 0.587 * mg + 0.114 * mb
    return mr, mg, mb, chroma, luma


def palette_flip_events(rgb_frames, fps: float = float(ANALYSIS_FPS),
                        blue_margin: float = 2.0,
                        sat_low: float = PALETTE_SAT_LOW,
                        min_flash: int = PALETTE_FLASH_MIN_FRAMES,
                        max_flash: int = PALETTE_FLASH_MAX_FRAMES,
                        max_events: int = 12) -> dict:
    """Sharp global B>R crossings + 2-7 frame monochrome impact flashes."""
    stats = [_frame_rgb_stats(f) for f in rgb_frames]
    n = len(stats)
    if not n:
        return {"count": 0, "b_over_r_count": 0, "b_over_r_events": [],
                "monochrome_flash_count": 0, "monochrome_flashes": [],
                "frame_count": 0, "mean_rgb": None,
                "sat_low": sat_low, "blue_margin": blue_margin}
    blue_events: list[dict] = []
    in_run = False
    start = 0
    peak = 0.0
    peak_rgb = (0, 0, 0)
    blue_frames = 0
    blue_from_start = bool(stats) and (stats[0][2] - stats[0][0] > blue_margin)
    for i, (r, g, b, _c, _l) in enumerate(stats):
        is_blue = b - r > blue_margin
        if is_blue:
            blue_frames += 1
        was_blue = i > 0 and (stats[i - 1][2] - stats[i - 1][0] > blue_margin)
        if is_blue and not was_blue:
            in_run, start, peak, peak_rgb = True, i, b - r, (r, g, b)
        elif is_blue and in_run:
            if b - r > peak:
                peak, peak_rgb = b - r, (r, g, b)
        elif in_run and not is_blue:
            if start > 0:  # a crossing into B>R, not a clip that starts blue
                blue_events.append({"start_s": round(start / fps, 2),
                                    "frames": i - start,
                                    "seconds": round((i - start) / fps, 3),
                                    "peak_b_minus_r": round(peak, 1),
                                    "peak_rgb": [round(v, 1)
                                                 for v in peak_rgb]})
            in_run = False
    if in_run and start > 0:
        blue_events.append({"start_s": round(start / fps, 2),
                            "frames": n - start,
                            "seconds": round((n - start) / fps, 3),
                            "peak_b_minus_r": round(peak, 1),
                            "peak_rgb": [round(v, 1) for v in peak_rgb]})
    low = [s[3] <= sat_low for s in stats]
    flashes: list[dict] = []
    i = 0
    while i < n:
        if not low[i]:
            i += 1
            continue
        j = i
        while j < n and low[j]:
            j += 1
        length = j - i
        # isolated run: bounded by non-low frames (clip edges count as ok)
        bounded = (i == 0 or not low[i - 1]) and (j == n or not low[j])
        if bounded and min_flash <= length <= max_flash:
            luma = round(sum(s[4] for s in stats[i:j]) / length, 1)
            flashes.append({"start_s": round(i / fps, 2),
                            "frames": length,
                            "seconds": round(length / fps, 3),
                            "mean_luma": luma,
                            "bright_flash": luma >= 128.0})
        i = j
    total_events = len(blue_events) + len(flashes)
    return {
        "count": total_events,
        "b_over_r_count": len(blue_events),
        "b_over_r_events": blue_events[:max_events],
        "monochrome_flash_count": len(flashes),
        "monochrome_flashes": flashes[:max_events],
        "frame_count": n,
        "blue_frame_share": round(blue_frames / n, 3),
        "blue_from_start": blue_from_start,
        "desat_frame_share": round(sum(1 for x in low if x) / n, 3),
        "mean_rgb": [round(sum(s[k] for s in stats) / n, 1)
                     for k in range(3)],
        "sat_low": sat_low,
        "blue_margin": blue_margin,
        "min_flash_frames": min_flash,
        "max_flash_frames": max_flash,
    }


def peak_highfreq_note(samples, rate: int = 16000,
                       win_s: float = DIAG_RMS_WIN_S,
                       bright_zcr_hz: float = 1500.0,
                       bright_diff_ratio: float = 0.5) -> dict:
    """Loudness peak time + spectral hint (close high-freq slash vs rumble)."""
    blocks = _rms_blocks(samples, rate, win_s)
    if not blocks:
        return {"peak_time_s": None, "peak_dbfs": None, "zcr_hz": None,
                "diff_energy_ratio": None, "band_hint": None,
                "note": "no audio samples"}
    peak_db = max(blocks)
    i = blocks.index(peak_db)
    step = max(1, int(round(rate * win_s)))
    c0 = i * step
    window = samples[c0:c0 + step]
    if len(window) < 8:
        return {"peak_time_s": round(i * win_s + win_s / 2, 2),
                "peak_dbfs": peak_db, "zcr_hz": None,
                "diff_energy_ratio": None, "band_hint": None,
                "note": "peak window too short"}
    zc = 0
    prev = window[0]
    for x in window[1:]:
        if (x >= 0) != (prev >= 0):
            zc += 1
        prev = x
    zcr_hz = zc / 2.0 / (len(window) / rate)
    energy = sum(map(operator.mul, window, window))
    diff = [window[k] - window[k - 1] for k in range(1, len(window))]
    diff_energy = sum(map(operator.mul, diff, diff))
    ratio = round(diff_energy / energy, 3) if energy else 0.0
    bright = zcr_hz >= bright_zcr_hz or ratio >= bright_diff_ratio
    return {
        "peak_time_s": round(i * win_s + win_s / 2, 2),
        "peak_dbfs": peak_db,
        "zcr_hz": round(zcr_hz, 1),
        "diff_energy_ratio": ratio,
        "band_hint": ("high_freq_proximity" if bright
                      else "broad_low_rumble"),
        "note": ("bright high-frequency peak — reads as a close-proximity "
                 "slash / sharp impact" if bright else
                 "low / broad-rumble peak — reads as a heavy, distant hit"),
    }


# ---------------------------------------------------------------------
# ffmpeg / ffprobe measurements
# ---------------------------------------------------------------------

def probe(path, ffprobe: str = "ffprobe") -> dict:
    """ffprobe JSON summary (stdlib).  Missing ffprobe -> available False.

    The actual ffprobe call is ``ffmpeg_shared.shared_probe`` (one call also
    fetches video packet pts for motion_qa and is cached per file state).
    """
    p = Path(str(path))
    sp = ffmpeg_shared.shared_probe(path, ffprobe=ffprobe)
    out: dict = {"path": str(path), "exists": bool(sp.get("exists"))}
    if not out["exists"]:
        return out
    out["bytes"] = sp.get("bytes")
    if sp.get("available") is False:
        out.update({"available": False, "ok": None,
                    "note": sp.get("note") or "ffprobe not found; video checks skipped"})
        return out
    if not sp.get("ok"):
        out.update({"available": True, "ok": False,
                    "error": "file_unreadable"})
        if "detail" in sp:
            out["detail"] = sp.get("detail")
        return out
    out["available"] = True
    data = sp.get("data") or {}
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    out["duration_s"] = _float(fmt.get("duration"))
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    out["has_video"] = v is not None
    out["has_audio"] = a is not None
    if v is not None:
        out["width"] = v.get("width")
        out["height"] = v.get("height")
        out["fps"] = _fps(v.get("avg_frame_rate") or v.get("r_frame_rate"))
        out["video_codec"] = v.get("codec_name")
        out["pix_fmt"] = v.get("pix_fmt")
    if a is not None:
        out["audio_codec"] = a.get("codec_name")
        out["sample_rate"] = a.get("sample_rate")
        out["channels"] = a.get("channels")
    out["ok"] = True
    return out


def _frame_luma(path, sec: float, ffmpeg: str) -> float:
    exe = _tool(ffmpeg)
    if not exe:
        raise VideoAuditSkip("ffmpeg_unavailable")
    raw = subprocess.run(
        [exe, "-v", "error", "-nostdin", "-ss", f"{max(0.0, sec):.3f}",
         "-i", str(path), "-frames:v", "1", "-vf", "scale=160:90,format=gray",
         "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True, timeout=120).stdout
    return float(sum(raw) / len(raw)) if raw else 0.0


def black_cuts(path, min_seconds: float = BLACK_MIN_SECONDS,
               pix_th: float = BLACK_PIX_TH, ffmpeg: str = "ffmpeg",
               fps: float = float(ANALYSIS_FPS)) -> list[dict]:
    """Black runs in the render and how each was entered (review.py black_cuts).

    Returns [{"start_s", "seconds", "hard", "luma_before"}].  ``hard`` is True
    when the frame 1.5 frames before the run was still bright (luma > 25):
    a hard cut to black rather than a fade.
    """
    exe = _tool(ffmpeg)
    if not exe:
        raise VideoAuditSkip("ffmpeg_unavailable")
    argv = [exe, "-hide_banner", "-nostdin", "-v", "info", "-i", str(path),
            "-an", "-vf", f"scale=320:-2,blackdetect=d={min_seconds}:"
            f"pix_th={pix_th}", "-f", "null", "-"]
    proc = subprocess.run(argv, capture_output=True, text=True,
                          errors="replace", timeout=900)
    log = proc.stderr or ""
    if proc.returncode != 0 or "No such filter" in log \
            or "Error parsing filterchain" in log:
        raise VideoAuditSkip("blackdetect_unavailable")
    return _black_cuts_from_log(log, path, exe, fps=fps)


def _black_cuts_from_log(log: str, path, ffmpeg: str,
                         fps: float = float(ANALYSIS_FPS)) -> list[dict]:
    """Parse blackdetect log lines -> runs (luma of frame 1.5 before each)."""
    found = []
    for a_s, b_s in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)",
                               log or ""):
        a, b = float(a_s), float(b_s)
        l1 = _frame_luma(path, a - 1.5 / fps, ffmpeg)
        found.append({
            "start_s": round(a, 2),
            "seconds": round(b - a, 2),
            "hard": bool(a > 0.1 and l1 > BLACK_HARD_LUMA),
            "luma_before": round(l1, 1),
        })
    return found


def letterbox_bars(path, size: tuple[int, int], width: int = 320,
                   fps: float = 2.0, ffmpeg: str = "ffmpeg") -> list[dict]:
    """Bars baked into the picture (review.py _letterbox, whole-clip sample).

    Leading / trailing rows that stay digital black (max <= 6) in every
    sampled frame, 0.8-15 % of the height, with picture (> 8) in the rows
    right inside them.
    """
    exe = _tool(ffmpeg)
    if not exe:
        raise VideoAuditSkip("ffmpeg_unavailable")
    vw, vh = int(size[0]), int(size[1])
    if vw <= 0 or vh <= 0:
        return []
    h = max(2, int(round(width * vh / vw / 2) * 2))
    frames = list(_run_frames(path, f"fps={fps:g},scale={width}:{h}:flags=area,"
                                    "format=gray", width * h, "gray", exe))
    return _letterbox_from_frames(frames, size, width=width)


def _letterbox_from_frames(frames, size: tuple[int, int],
                           width: int = 320) -> list[dict]:
    """Baked black bars from decoded 2 fps gray frames (pure calculation)."""
    vw, vh = int(size[0]), int(size[1])
    if vw <= 0 or vh <= 0:
        return []
    h = max(2, int(round(width * vh / vw / 2) * 2))
    if not frames:
        return []
    row_max = [0] * h
    row_mean = [0.0] * h
    for f in frames:
        for r in range(h):
            row = f[r * width:(r + 1) * width]
            m = max(row)
            if m > row_max[r]:
                row_max[r] = m
            row_mean[r] += sum(row) / width
    row_mean = [v / len(frames) for v in row_mean]

    def bar(rows_max: list[int], rows_mean: list[float]) -> int:
        n = 0
        while n < len(rows_max) and rows_max[n] <= LETTERBOX_MAX_ROW:
            n += 1
        ok = (LETTERBOX_MIN_FRAC * h <= n <= LETTERBOX_MAX_FRAC * h
              and n + 2 < len(rows_mean)
              and (sum(rows_mean[n + 1:n + 3]) / 2) > LETTERBOX_MIN_PICTURE)
        return n if ok else 0

    top = bar(row_max, row_mean)
    bottom = bar(row_max[::-1], row_mean[::-1])
    if not (top or bottom):
        return []
    k = vh / h
    return [{"top_px": round(top * k), "bottom_px": round(bottom * k),
             "sample_frames": len(frames), "scale_row_px": round(k, 2)}]


def measure_loudness(path, ffmpeg: str = "ffmpeg") -> dict:
    """Integrated loudness, LRA, true peak via ffmpeg ebur128=peak=true."""
    exe = _tool(ffmpeg)
    if not exe:
        raise VideoAuditSkip("ffmpeg_unavailable")
    argv = [exe, "-hide_banner", "-nostats", "-nostdin", "-i", str(path),
            "-filter_complex", "ebur128=peak=true", "-f", "null", "-"]
    proc = subprocess.run(argv, capture_output=True, text=True,
                          errors="replace", timeout=900)
    log = proc.stderr or ""
    if proc.returncode != 0 or "No such filter" in log \
            or "Summary:" not in log:
        raise VideoAuditSkip("ebur128_unavailable")
    return _loudness_from_log(log)


def _loudness_from_log(log: str) -> dict:
    """Parse the ebur128 Summary block -> integrated / LRA / true peak."""
    tail = (log or "").split("Summary:")[-1]

    def grab(key: str):
        m = re.search(key + r":\s*(-?[\d.]+|-inf)", tail)
        if not m:
            return None
        if m.group(1) == "-inf":
            return None
        return float(m.group(1))

    return {"integrated_lufs": grab("I"), "lra_lu": grab("LRA"),
            "true_peak_dbtp": grab("Peak")}


# ---------------------------------------------------------------------
# options / overrides policy (mirror of clip_gate._policy, card-free)
# ---------------------------------------------------------------------

def _policy(options: dict | None) -> dict:
    opts: dict = {} if options is None else options
    if not isinstance(opts, dict):
        raise TypeError("options must be a dict or None")
    disabled: set[str] = set()
    severity: dict[str, str] = {}
    overrides: dict[str, str] = {}

    def add_overrides(spec) -> None:
        if spec is None or isinstance(spec, str):
            return
        if isinstance(spec, dict):
            if any(k in spec for k in ("rule", "check", "rule_or_check")) \
                    and ("reason" in spec or "override_reason" in spec):
                key = spec.get("rule") or spec.get("check") \
                    or spec.get("rule_or_check")
                reason = spec.get("reason", spec.get("override_reason"))
                if key is not None and isinstance(reason, str) and reason.strip():
                    overrides[str(key)] = reason.strip()
                return
            for key, reason in spec.items():
                if isinstance(reason, str) and reason.strip():
                    overrides[str(key)] = reason.strip()
            return
        if isinstance(spec, (list, tuple)):
            for item in spec:
                add_overrides(item)

    add_overrides(opts.get("overrides"))
    add_overrides(opts.get("waivers"))

    def add_disabled(names) -> None:
        if isinstance(names, str):
            names = [names]
        for name in names or []:
            disabled.add(str(name))

    for key in ("disabled", "disable", "skip", "skip_checks"):
        if key in opts:
            add_disabled(opts.get(key))

    def apply_severity_map(mapping) -> None:
        if not isinstance(mapping, dict):
            return
        for name, sv in mapping.items():
            name = str(name)
            if sv is False or (isinstance(sv, str) and sv.strip().lower() in
                               ("off", "disabled", "skip", "false", "none")):
                disabled.add(name)
            elif sv is True or sv is None:
                continue
            elif isinstance(sv, str) and sv.strip().lower() in ("error",
                                                                 "warning"):
                severity[name] = sv.strip().lower()

    apply_severity_map(opts.get("severity"))
    apply_severity_map(opts.get("checks"))
    return {
        "options": opts,
        "disabled": disabled,
        "severity": severity,
        "overrides": overrides,
        "strict": _truthy(opts.get("strict", False)),
    }


def _rule_severity(rule: str, policy: dict) -> str:
    check, default_sev, _fix = RULES[rule]
    if rule in policy["disabled"] or check in policy["disabled"]:
        return "off"
    sev = policy["severity"].get(rule, policy["severity"].get(check))
    if sev is None:
        sev = default_sev
        if policy["strict"] and sev == "warning":
            sev = "error"
    return sev


def _override_reason(rule: str, policy: dict) -> str | None:
    check = RULES[rule][0]
    for key in (rule, check):
        if key in policy["overrides"]:
            return policy["overrides"][key]
    return None


def _issue(rule: str, severity: str, detail: str, **extra) -> dict:
    out: dict = {"rule": rule, "severity": severity, "detail": detail,
                 "fix": RULES[rule][2]}
    ev = EVIDENCE.get(rule)
    if ev:
        out["evidence"] = ev
    for key, value in extra.items():
        if value is not None:
            out[key] = value
    return out


# ---------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------

def audit_video(path, platform: str = "tiktok", options: dict | None = None,
                *, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe") -> dict:
    """Audit one rendered video file -> structured ``video-audit/1`` JSON.

    Checks: delivery (9:16, width, platform length), frozen_share, still_runs,
    black_cuts (hard cut to black), letterbox, cut_rate (flash cut, fast
    pace), long_still, loudness (-14 LUFS ± 1.5, true peak <= -1 dBTP).
    Warnings are non-blocking by default; override with options
    ``overrides`` / ``checks`` / ``severity`` / ``strict`` / thresholds.

    Single-decode passes: every enabled video measurement shares ONE ffmpeg
    decode (``ffmpeg_shared.run_video_pass`` split graph — with
    ``options={'motion_qa': True}`` the motion_qa branches ride the same
    decode); audio PCM + ebur128 loudness share one audio-only process;
    ffprobe runs once (cached).  A disabled check
    (``checks: {name: "off"}``) really skips its branch, and
    ``motion_qa_footplant`` / ``motion_qa_sharpness`` skip theirs.  If the
    combined pass fails (missing filter etc.) each measurement falls back to
    its legacy per-pass ffmpeg call with the same skip reasons.
    """
    if platform not in PLATFORMS:
        raise ValueError("platform must be one of " + ", ".join(PLATFORMS))
    policy = _policy(options)
    opts = policy["options"]
    states: dict[str, str] = {}
    errors: list[dict] = []
    warnings: list[dict] = []
    overrides: list[dict] = []
    skipped: list[dict] = []
    m: dict = {}

    def emit(rule: str, detail: str, **extra) -> None:
        check = RULES[rule][0]
        severity = _rule_severity(rule, policy)
        if severity == "off":
            _add_state(states, check, "off")
            return
        reason = _override_reason(rule, policy)
        if reason:
            overrides.append({"rule": rule, "check": check, "reason": reason,
                              "detail": detail})
            _add_state(states, check, "override")
            return
        item = _issue(rule, severity, detail, **extra)
        if severity == "error":
            errors.append(item)
            _add_state(states, check, "error")
        else:
            warnings.append(item)
            _add_state(states, check, "warning")

    def skip(check: str, reason: str) -> None:
        skipped.append({"check": check, "reason": reason})
        _add_state(states, check, "skipped")

    base = {
        "schema": SCHEMA, "tool": TOOL, "path": str(path),
        "platform": platform, "paid_calls": 0,
        "safe_area_px": safe_area_px(platform),
        "safe_area_all_px": safe_area_px("all"),
    }

    info = probe(path, ffprobe=ffprobe)
    if not info.get("exists"):
        errors.append({"rule": "video_file_missing", "severity": "error",
                       "detail": f"video not found: {path}",
                       "fix": "pass the rendered mp4 path"})
        for name in CHECK_NAMES:
            states.setdefault(name, "skipped")
        return _finish(base, states, errors, warnings, overrides, skipped, m)
    if info.get("available") is False:
        for name in CHECK_NAMES:
            skip(name, info.get("note") or "ffprobe_unavailable")
        return _finish(base, states, errors, warnings, overrides, skipped, m)
    if not info.get("ok"):
        errors.append({"rule": info.get("error") or "video_unreadable",
                       "severity": "error",
                       "detail": info.get("detail") or f"{path}: unreadable",
                       "fix": "check the file / re-encode it"})
        for name in CHECK_NAMES:
            states.setdefault(name, "skipped")
        return _finish(base, states, errors, warnings, overrides, skipped, m)

    w, h = info.get("width"), info.get("height")
    dur = info.get("duration_s") or 0.0
    m.update({
        "duration_s": round(dur, 3), "size": [w, h], "fps": info.get("fps"),
        "video": {"codec": info.get("video_codec"),
                  "pix_fmt": info.get("pix_fmt")},
        "has_audio": bool(info.get("has_audio")),
        "analysis_fps": ANALYSIS_FPS,
        "cuts_band": list(CUT_RATE_BAND),
        "flash_cut_frames": int(opts.get("flash_cut_frames",
                                         FLASH_CUT_FRAMES)),
        "longest_still_max_s": float(opts.get("max_longest_still_s",
                                              LONGEST_STILL_S)),
    })
    if not info.get("has_video") or not w or not h:
        errors.append({"rule": "video_stream_missing", "severity": "error",
                       "detail": f"{Path(str(path)).name}: no video stream",
                       "fix": "pass a video file"})
        return _finish(base, states, errors, warnings, overrides, skipped, m)

    exe = _tool(ffmpeg)

    # --- which checks run (a disabled check skips its pass completely) ---
    enabled: dict[str, bool] = {}
    for name in CHECK_NAMES:
        rules = [r for r, (chk, _sev, _fix) in RULES.items() if chk == name]
        enabled[name] = any(_rule_severity(r, policy) != "off" for r in rules)
        if not enabled[name]:
            states[name] = "off"

    # --- delivery -------------------------------------------------------
    if enabled["delivery"]:
        if _truthy(opts.get("require_vertical", True)):
            aspect_ok = abs(w / h - 9 / 16) <= 0.01
            min_w = int(opts.get("min_width_px", 720))
            if not aspect_ok or w < min_w:
                emit("video_not_vertical",
                     f"{w}x{h} (aspect {w / h:.3f}) — short-form delivery is "
                     "9:16 at 1080x1920 (>=720 wide)")
        max_s = opts.get("max_seconds") or PLATFORM_MAX_SECONDS.get(platform)
        if max_s and dur > float(max_s):
            emit("video_too_long",
                 f"duration {dur:.2f} s > {platform} limit {max_s} s")

    if not exe:
        for name in ("frozen_share", "still_runs", "black_cuts", "letterbox",
                     "cut_rate", "long_still"):
            if enabled[name]:
                skip(name, "ffmpeg_unavailable")
        if enabled["loudness"]:
            if info.get("has_audio"):
                skip("loudness", "ffmpeg_unavailable")
            else:
                skip("loudness", "no audio stream")
        return _finish(base, states, errors, warnings, overrides, skipped, m)

    # --- one-decode plan: all enabled video branches in one ffmpeg ------
    want_cuts = enabled["cut_rate"] or enabled["long_still"]
    want_loudness = enabled["loudness"] and bool(info.get("has_audio"))
    want_motion = _truthy(opts.get("motion_qa", False))
    mq_opts = {
        "include_curve": _truthy(opts.get("motion_qa_curve", False)),
        "footplant": _truthy(opts.get("motion_qa_footplant", True)),
        "sharpness": _truthy(opts.get("motion_qa_sharpness", True)),
        "use_numpy": opts.get("motion_qa_use_numpy"),
    }
    step = float(opts.get("still_step_s", STILL_STEP_S))
    ch = max(2, int(round(CUT_WIDTH * h / w / 2) * 2))
    lb_w = 320
    lb_h = max(2, int(round(lb_w * h / w / 2) * 2))
    black_min = float(opts.get("black_min_seconds", BLACK_MIN_SECONDS))

    branches: list[dict] = []
    if enabled["frozen_share"]:
        branches.append({"name": "frozen",
                         "filter": f"fps={ANALYSIS_FPS},scale=160:90,format=gray",
                         "kind": "raw", "frame_bytes": 160 * 90})
    if enabled["still_runs"]:
        branches.append({"name": "still",
                         "filter": f"fps={1 / step:g},scale=320:180,format=gray",
                         "kind": "raw", "frame_bytes": 320 * 180})
    if enabled["letterbox"]:
        branches.append({"name": "letterbox",
                         "filter": f"fps=2,scale={lb_w}:{lb_h}:flags=area,"
                                   "format=gray",
                         "kind": "raw", "frame_bytes": lb_w * lb_h})
    if want_cuts:
        branches.append({"name": "cuts",
                         "filter": f"fps={ANALYSIS_FPS},"
                                   f"scale={CUT_WIDTH}:{ch}:flags=area,format=rgb24",
                         "kind": "raw", "frame_bytes": CUT_WIDTH * ch * 3,
                         "pix_fmt": "rgb24"})
    if enabled["black_cuts"]:
        branches.append({"name": "black_cuts",
                         "filter": f"scale=320:-2,blackdetect=d={black_min}:"
                                   f"pix_th={BLACK_PIX_TH}",
                         "kind": "null"})
    mq_plan = None
    if want_motion:
        try:
            mq_plan = motion_qa.plan_pass(info, mq_opts)
            branches.extend(mq_plan["branches"])
        except Exception:  # planning never fails the audit
            mq_plan = None

    pass_res = None
    if branches:
        try:
            res = ffmpeg_shared.run_video_pass(
                path, branches, ffmpeg=exe, timeout_s=900,
                loglevel=("info" if enabled["black_cuts"] else "error"))
            if res.get("ok"):
                pass_res = res
        except Exception:  # fall back to the legacy per-pass calls
            pass_res = None

    # --- frozen_share (160x90 gray, native fps resampled to 30) ---------
    if enabled["frozen_share"]:
        try:
            if pass_res is not None:
                frames = ffmpeg_shared.split_frames(
                    pass_res["raw"].get("frozen", b""), 160 * 90)
            else:
                frames = _run_frames(
                    path, f"fps={ANALYSIS_FPS},scale=160:90,format=gray",
                    160 * 90, "gray", exe)
            fs = frozen_share_from_frames(
                frames, fps=float(ANALYSIS_FPS),
                min_s=float(opts.get("min_frozen_run_s", FROZEN_MIN_S)))
            m["frozen_share"] = fs
            max_fs = float(opts.get("max_frozen_share", FROZEN_SHARE_MAX))
            if fs["share"] > max_fs:
                emit("video_frozen_share",
                     f"frozen picture {fs['share']:.1%} of runtime "
                     f"({fs['seconds']:.1f} s in {fs['runs']} runs; threshold "
                     f"{max_fs:.0%}) — top-5% pixel change < 0.6 at 160x90 gray",
                     frozen_share=fs["share"], seconds=fs["seconds"])
        except VideoAuditSkip as exc:
            skip("frozen_share", str(exc))

    # --- still_runs (320x180 gray at 2 fps, 3 s window) ------------------
    if enabled["still_runs"]:
        try:
            if pass_res is not None:
                still_frames = ffmpeg_shared.split_frames(
                    pass_res["raw"].get("still", b""), 320 * 180)
            else:
                still_frames = list(_run_frames(
                    path, f"fps={1 / step:g},scale=320:180,format=gray", 320 * 180,
                    "gray", exe))
            sr = still_runs_from_frames(
                still_frames, step=step,
                window=float(opts.get("still_window_s", STILL_WINDOW_S)),
                delta=int(opts.get("still_delta", STILL_DELTA)),
                static=float(opts.get("still_static_share", STILL_STATIC_SHARE)))
            m["still_runs"] = sr
            if sr["runs"]:
                emit("video_still_runs",
                     f"{len(sr['runs'])} rolling static window(s) "
                     f"({sr['seconds']:.1f} s): a "
                     f"{float(opts.get('still_window_s', STILL_WINDOW_S)):g} s "
                     "window where >= "
                     f"{float(opts.get('still_static_share', STILL_STATIC_SHARE)):.0%}"
                     " of pixels change by <= "
                     f"{int(opts.get('still_delta', STILL_DELTA))} levels",
                     runs=sr["runs"][:6], still_seconds=sr["seconds"])
        except VideoAuditSkip as exc:
            skip("still_runs", str(exc))

    # --- cuts / flash / fast pace / longest still (small rgb at 30 fps) --
    rgb_cache = None
    n_frames_cache = 0
    vis_cache: list[int] = []
    if want_cuts:
        try:
            if pass_res is not None:
                rgb_frames = ffmpeg_shared.split_frames(
                    pass_res["raw"].get("cuts", b""), CUT_WIDTH * ch * 3)
            else:
                rgb_frames = list(_run_frames(
                    path, f"fps={ANALYSIS_FPS},scale={CUT_WIDTH}:{ch}:flags=area",
                    CUT_WIDTH * ch * 3, "rgb24", exe))
            cut_res = analyze_cuts(rgb_frames, fps=float(ANALYSIS_FPS))
            rgb_cache, vis_cache = rgb_frames, list(cut_res["visual_cuts"])
            n_frames_cache = cut_res["frames"]
            diffs = cut_res["diffs"]
            vis = cut_res["visual_cuts"]
            n_frames = cut_res["frames"]
            body = [c for c in vis if c >= 3 * ANALYSIS_FPS]
            body_s = max(1e-6, n_frames / ANALYSIS_FPS - 3.0)
            cps = len(body) / body_s
            flash_limit = int(opts.get("flash_cut_frames", FLASH_CUT_FRAMES))
            flashes = [(a, b) for a, b in zip(vis, vis[1:]) if b - a < flash_limit]
            fast_max = float(opts.get("fast_pace_cuts_per_s", CUT_RATE_FAST_MAX))
            m["cuts"] = {
                "scene_cuts": len(cut_res["cuts"]),
                "visual_cuts": len(vis),
                "cuts_per_s_after_3s": round(cps, 3),
                "body_cuts": len(body),
                "flash_spans_frames": [list(f) for f in flashes[:6]],
                "frame_count": n_frames,
            }
            if want_motion:
                # motion_qa overall_too_static suppression reads the real cut
                # count: a continuous / low-cut shot has no cut jumps to lift
                # the frame-diff average (2026-12-25)
                mq_opts["scene_cut_count"] = int(len(vis))
            if flashes:
                emit("video_flash_cut",
                     f"{len(flashes)} picture(s) held under {flash_limit} frames "
                     f"(0.3 s) between cuts: spans {[list(f) for f in flashes[:6]]}",
                     spans_frames=[list(f) for f in flashes[:6]])
            if cps > fast_max:
                emit("video_fast_pace",
                     f"{cps:.2f} cuts/s after 3 s > {fast_max:g} (top band "
                     f"{CUT_RATE_BAND[0]}-{CUT_RATE_BAND[1]} cuts/s)",
                     cuts_per_s=round(cps, 3))
            ls = longest_still_from_diffs(diffs, fps=float(ANALYSIS_FPS))
            m["long_still"] = ls
            max_still = float(opts.get("max_longest_still_s", LONGEST_STILL_S))
            if ls["longest_still_s"] > max_still:
                emit("video_long_still",
                     f"longest still {ls['longest_still_s']:.2f} s > {max_still:g}"
                     f" s (frame diff < {LONG_STILL_DIFF}, starts "
                     f"{ls['start_s']} s)",
                     longest_still_s=ls["longest_still_s"],
                     start_s=ls["start_s"])
        except VideoAuditSkip as exc:
            for name in ("cut_rate", "long_still"):
                if enabled[name]:
                    skip(name, str(exc))

    # --- audio: PCM (diagnostics) + ebur128 loudness in ONE audio decode -
    audio_res = None
    if want_loudness:
        try:
            ares = ffmpeg_shared.run_audio_pass(path, ffmpeg=exe, timeout_s=900)
            if ares.get("ok") and ares.get("has_summary") \
                    and "No such filter" not in (ares.get("stderr") or ""):
                audio_res = ares
        except Exception:  # fall back to the legacy audio calls
            audio_res = None

    # --- Ref 1+2 alignment diagnostics (non-fatal telemetry, no findings) -
    diag: dict = {
        "note": "diagnostic telemetry only — never changes passed/verdict",
        "rhythm_grid_snap_ratio": None,
        "rhythm_grid": None,
        "silence_vacuum_pairs": None,
        "palette_flip_events": None,
        "peak_highfreq_note": None,
    }
    if rgb_cache:
        try:
            fs = rhythm_grid_snap(vis_cache, fps=float(ANALYSIS_FPS),
                                  total_frames=n_frames_cache)
            diag["rhythm_grid"] = fs
            diag["rhythm_grid_snap_ratio"] = fs["ratio"]
            diag["palette_flip_events"] = palette_flip_events(
                rgb_cache, fps=float(ANALYSIS_FPS))
        except Exception as exc:  # telemetry never fails the audit
            diag["video_diagnostics_error"] = f"{type(exc).__name__}: {exc}"
    else:
        diag["video_diagnostics_error"] = (
            "no frames decoded" if want_cuts
            else "video analysis pass skipped (cut checks off)")
    if not info.get("has_audio"):
        diag["audio_diagnostics_error"] = "no audio stream"
    elif not enabled["loudness"]:
        diag["audio_diagnostics_error"] = (
            "audio analysis pass skipped (loudness off)")
    else:
        try:
            if audio_res is not None and audio_res.get("pcm"):
                pcm = ffmpeg_shared.pcm_samples(audio_res["pcm"])
                rate = 16000
            else:
                pcm, rate = _decode_pcm(path, ffmpeg=exe)
            diag["silence_vacuum_pairs"] = audio_vacuum_pairs(pcm, rate=rate)
            diag["peak_highfreq_note"] = peak_highfreq_note(pcm, rate=rate)
        except Exception as exc:  # telemetry never fails the audit
            diag["audio_diagnostics_error"] = f"{type(exc).__name__}: {exc}"

    # --- black_cuts (hard cut to black) ----------------------------------
    if enabled["black_cuts"]:
        try:
            if pass_res is not None:
                blacks = _black_cuts_from_log(pass_res.get("stderr", ""),
                                              path, exe)
            else:
                blacks = black_cuts(path, min_seconds=black_min, ffmpeg=exe)
            m["black_cuts"] = blacks
            hard = [b for b in blacks if b["hard"]]
            if hard:
                emit("video_hard_black_cut",
                     f"{len(hard)} hard cut(s) to black (luma before > 25): "
                     + ", ".join(f"{b['start_s']} s / {b['seconds']} s"
                                 for b in hard[:6]),
                     runs=hard[:6])
        except VideoAuditSkip as exc:
            skip("black_cuts", str(exc))

    # --- letterbox -------------------------------------------------------
    if enabled["letterbox"]:
        try:
            if pass_res is not None:
                bars = _letterbox_from_frames(
                    ffmpeg_shared.split_frames(
                        pass_res["raw"].get("letterbox", b""), lb_w * lb_h),
                    (w, h), width=lb_w)
            else:
                bars = letterbox_bars(path, (w, h), width=320, fps=2.0, ffmpeg=exe)
            m["letterbox"] = bars
            if bars:
                emit("video_letterbox",
                     "baked black bars: "
                     + ", ".join(f"top {b['top_px']} px / bottom {b['bottom_px']} px"
                                 for b in bars), bars=bars)
        except VideoAuditSkip as exc:
            skip("letterbox", str(exc))

    # --- loudness --------------------------------------------------------
    if enabled["loudness"]:
        if not info.get("has_audio"):
            skip("loudness", "no audio stream")
        else:
            try:
                if audio_res is not None:
                    ld = _loudness_from_log(audio_res.get("stderr", ""))
                else:
                    ld = measure_loudness(path, ffmpeg=exe)
                m["loudness"] = ld
                target = float(opts.get("loudness_target_lufs",
                                        LOUDNESS_TARGET_LUFS))
                tol = float(opts.get("loudness_tolerance_lu",
                                     LOUDNESS_TOLERANCE_LU))
                il = ld.get("integrated_lufs")
                if il is None:
                    emit("video_loudness",
                         "audio track is silent / ebur128 returned no integrated "
                         f"loudness (target {target:g} LUFS)")
                elif abs(il - target) > tol:
                    emit("video_loudness",
                         f"integrated {il:g} LUFS vs target {target:g} ± "
                         f"{tol:g} LUFS", integrated_lufs=il)
                tp = ld.get("true_peak_dbtp")
                tp_max = float(opts.get("true_peak_max_dbtp", TRUE_PEAK_MAX_DBTP))
                if tp is not None and tp > tp_max:
                    emit("video_true_peak",
                         f"true peak {tp:g} dBTP > {tp_max:g} dBTP",
                         true_peak_dbtp=tp)
            except VideoAuditSkip as exc:
                skip("loudness", str(exc))

    # --- motion QA diagnostics (h3-combat-impact, MIT) — non-fatal, opt-in -
    # Never touches passed or verdict.  Its branches (motion curve, footplant
    # crops, sharpness frames) normally ride the same single decode above;
    # when that pass did not run, motion_qa falls back to its own pass.
    if want_motion:
        try:
            sp = ffmpeg_shared.shared_probe(path, ffprobe=ffprobe)
            diag["motion_qa"] = motion_qa.motion_qa_from_pass(
                path, mq_opts, probe=sp, pass_result=pass_res, plan=mq_plan,
                ffmpeg=exe, ffprobe=ffprobe)
        except Exception as exc:  # telemetry never fails the audit
            diag["motion_qa"] = {"error": f"{type(exc).__name__}: {exc}"}

    return _finish(base, states, errors, warnings, overrides, skipped, m,
                   diagnostics=diag)


def _finish(base: dict, states: dict, errors: list, warnings: list,
            overrides: list, skipped: list, measurements: dict,
            diagnostics: dict | None = None) -> dict:
    out = dict(base)
    out["passed"] = not errors
    if errors:
        out["verdict"] = "fail"
    elif warnings:
        out["verdict"] = "warn"
    elif len(skipped) >= len(CHECK_NAMES):
        out["verdict"] = "skipped"
    else:
        out["verdict"] = "pass"
    out["counts"] = {"errors": len(errors), "warnings": len(warnings),
                     "overrides": len(overrides), "skipped": len(skipped)}
    out["checks"] = {name: states.get(name, "pass") for name in CHECK_NAMES}
    if errors:
        out["errors"] = errors
    if warnings:
        out["warnings"] = warnings
    if overrides:
        out["overrides"] = overrides
    if skipped:
        out["skipped"] = skipped
    out["measurements"] = measurements
    if diagnostics is not None:
        out["diagnostics"] = diagnostics
    out["limit"] = _LIMIT
    return out


def check_video(path, platform: str = "tiktok", options: dict | None = None,
                *, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe") -> dict:
    """Alias of ``audit_video`` (gate naming used by other tools)."""
    return audit_video(path, platform=platform, options=options,
                       ffmpeg=ffmpeg, ffprobe=ffprobe)


audit = audit_video
