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

Per-shot logic of the source is collapsed to a whole-clip measurement.
A missing filter, missing ffmpeg or a missing audio stream is reported in
``skipped[]`` — never invented as a value.  Every finding is a warning by
default and overridable (``overrides`` / ``checks`` / ``severity`` /
``strict``), like ``clip_gate.py``.
"""
from __future__ import annotations

import json
import math
import operator
import re
import shutil
import statistics
import subprocess
from collections import Counter
from pathlib import Path

__all__ = [
    "audit_video", "check_video", "audit", "probe", "frozen_share_from_frames",
    "still_runs_from_frames", "analyze_cuts", "visual_cuts",
    "longest_still_from_diffs", "black_cuts", "letterbox_bars",
    "measure_loudness", "platform_zones_px", "safe_area_px",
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
# ffmpeg / ffprobe measurements
# ---------------------------------------------------------------------

def probe(path, ffprobe: str = "ffprobe") -> dict:
    """ffprobe JSON summary (stdlib).  Missing ffprobe -> available False."""
    p = Path(str(path))
    out: dict = {"path": str(path), "exists": p.is_file()}
    if not out["exists"]:
        return out
    out["bytes"] = p.stat().st_size
    exe = _tool(ffprobe)
    if not exe:
        out.update({"available": False, "ok": None,
                    "note": "ffprobe not found; video checks skipped"})
        return out
    try:
        proc = subprocess.run(
            [exe, "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", str(p)],
            capture_output=True, text=True, timeout=60)
    except Exception as exc:  # noqa: BLE001 - report, never invent
        out.update({"available": False, "ok": None,
                    "note": f"ffprobe failed: {str(exc)[:120]}"})
        return out
    if proc.returncode != 0:
        out.update({"available": True, "ok": False,
                    "error": "file_unreadable",
                    "detail": (proc.stderr or "").strip()[:200]})
        return out
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError:
        out.update({"available": True, "ok": False,
                    "error": "file_unreadable"})
        return out
    out["available"] = True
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
    found = []
    for a_s, b_s in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)",
                               log):
        a, b = float(a_s), float(b_s)
        l1 = _frame_luma(path, a - 1.5 / fps, exe)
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
    tail = log.split("Summary:")[-1]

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

    # --- delivery -------------------------------------------------------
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
            skip(name, "ffmpeg_unavailable")
        if info.get("has_audio"):
            skip("loudness", "ffmpeg_unavailable")
        else:
            skip("loudness", "no audio stream")
        return _finish(base, states, errors, warnings, overrides, skipped, m)

    # --- frozen_share (160x90 gray, native fps resampled to 30) ---------
    try:
        fs = frozen_share_from_frames(
            _run_frames(path, f"fps={ANALYSIS_FPS},scale=160:90,format=gray",
                        160 * 90, "gray", exe),
            fps=float(ANALYSIS_FPS),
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
    try:
        step = float(opts.get("still_step_s", STILL_STEP_S))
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
    try:
        ch = max(2, int(round(CUT_WIDTH * h / w / 2) * 2))
        rgb_frames = list(_run_frames(
            path, f"fps={ANALYSIS_FPS},scale={CUT_WIDTH}:{ch}:flags=area",
            CUT_WIDTH * ch * 3, "rgb24", exe))
        cut_res = analyze_cuts(rgb_frames, fps=float(ANALYSIS_FPS))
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
            skip(name, str(exc))

    # --- black_cuts (hard cut to black) ----------------------------------
    try:
        blacks = black_cuts(path,
                            min_seconds=float(opts.get("black_min_seconds",
                                                       BLACK_MIN_SECONDS)),
                            ffmpeg=exe)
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
    try:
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
    if not info.get("has_audio"):
        skip("loudness", "no audio stream")
    else:
        try:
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

    return _finish(base, states, errors, warnings, overrides, skipped, m)


def _finish(base: dict, states: dict, errors: list, warnings: list,
            overrides: list, skipped: list, measurements: dict) -> dict:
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
    out["limit"] = _LIMIT
    return out


def check_video(path, platform: str = "tiktok", options: dict | None = None,
                *, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe") -> dict:
    """Alias of ``audit_video`` (gate naming used by other tools)."""
    return audit_video(path, platform=platform, options=options,
                       ffmpeg=ffmpeg, ffprobe=ffprobe)


audit = audit_video
