"""Physical handle-overlap frame matcher for chained I2V shots (0 paid calls).

Chained I2V shots traditionally start ``C(n)`` from the *last* frame of
``C(n-1)`` and then hard-cut a fixed 2.5 s front preroll — which lands on
``C(n-1) last`` vs ``C(n) at +2.5 s`` (a 2.5 s time/space jump).  This module
implements the physical handle-overlap alternative:

1. **Seed rule** — ``C(n)``'s start frame is ``C(n-1)`` at
   ``cut_out_time - overlap_s`` (default ``overlap_s = 2.5 s``, inside the
   ``2.0–3.0 s`` preroll handle).  ``extract_overlap_seed`` writes that frame.
   The next clip then warms up for ``overlap_s`` and should land on
   ``C(n-1) cut_out`` around ``overlap_s``.
2. **Post-gen search** — ``match_overlap_frame`` scans ``next_clip`` raw
   frames inside ``[search_start_s, search_end_s]`` (default ``[1.8, 3.5] s``)
   and scores each candidate ``k`` on:
     * visual / position / pose overlap error (normalised MAE, 0..1)
     * structure / silhouette edge diff (relative grey-gradient magnitude map
       mismatch, 0..1: MAE / max(mean edge energy, 1))
     * background alignment shift (coarse outer-patch block matching ->
       ``bg_shift_px`` in source-resolution pixels, normalised by
       ``bg_shift_scale_px``)
     * motion-vector continuity: direction cosine between the incoming vector
       ``prev[cut-1] -> prev[cut]`` and the outgoing candidate vector
       ``next[k] -> next[k+1]`` (opposite velocity -> maximum penalty)
   The weighted sum is ``composite_error``; ``within_tolerance`` is
   ``composite_error <= tolerance_epsilon``.  The result returns
   ``best_frame_idx`` / ``best_time_s``, all component metrics,
   ``recommended_action`` (``hard_cut_at_match`` or
   ``angle_cut_or_whip_fallback``) and ``top_candidates`` for inspection.

Architecture follows ``motion_qa.py``: pure stdlib + ``ffmpeg``/``ffprobe``
CLI (frames decoded as downscaled rawvideo; NumPy is an optional fast path,
the pure-Python path gives the same measurements when NumPy is unavailable).

Every number is a **pixel proxy** (0 paid calls): a human still checks the
final cut frame.  CLI::

    python3 overlap_match.py seed --clip c01_raw.mp4 --cut-out-s 6.667 \
        --overlap-s 2.5 --out c02_seed.png
    python3 overlap_match.py match --prev-clip c01_raw.mp4 \
        --prev-cut-out-s 6.667 --next-clip c02_raw.mp4
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import statistics
import subprocess
from pathlib import Path

import ffmpeg_shared

__all__ = [
    "match_overlap_frame", "extract_overlap_seed", "composite_error_score",
    "motion_penalty_from_vectors", "extract_overlap_seed_plan",
    "OverlapMatchSkip", "SCHEMA", "SEED_SCHEMA", "TOOL",
    "DEFAULT_OVERLAP_S", "OVERLAP_MIN_S", "OVERLAP_MAX_S",
    "DEFAULT_SEARCH_START_S", "DEFAULT_SEARCH_END_S",
    "DEFAULT_TOLERANCE_EPSILON", "ACTION_HARD_CUT", "ACTION_FALLBACK",
    "WEIGHT_VISUAL", "WEIGHT_EDGE", "WEIGHT_BG", "WEIGHT_MOTION",
    "BG_SHIFT_SCALE_FRAC", "MOTION_MIN_MAG", "DEFAULT_WORK_WIDTH",
]

SCHEMA = "overlap-match/1"
SEED_SCHEMA = "overlap-seed/1"
TOOL = "film-pipeline"

ACTION_HARD_CUT = "hard_cut_at_match"
ACTION_FALLBACK = "angle_cut_or_whip_fallback"

# --- handle-overlap defaults (STYLE_LOCK / post-timing rule) -------------
DEFAULT_OVERLAP_S = 2.5
OVERLAP_MIN_S = 2.0
OVERLAP_MAX_S = 3.0
DEFAULT_SEARCH_START_S = 1.8
DEFAULT_SEARCH_END_S = 3.5
DEFAULT_STEP_FRAMES = 1
DEFAULT_TOP_N = 5
DEFAULT_WORK_WIDTH = 320

# --- composite error weights (sum = 1.0; renormalised if motion is absent)
WEIGHT_VISUAL = 0.40
WEIGHT_EDGE = 0.25
WEIGHT_BG = 0.15
WEIGHT_MOTION = 0.20
# tolerance epsilon: composite_error <= epsilon -> hard_cut_at_match
DEFAULT_TOLERANCE_EPSILON = 0.18

# background shift normalisation: shift >= 3 % of source width -> penalty 1
BG_SHIFT_SCALE_FRAC = 0.03

# block matching at work resolution
MOTION_MAX_SHIFT_FRAC = 0.03125   # 5 px at work width 160
BG_MAX_SHIFT_FRAC = 0.05          # 8 px at work width 160
BLOCK_SAMPLE_STEP = 2
MOTION_MIN_MAG = 0.05             # work px / frame below this = near-zero

_EDGE_CLIP = 255.0
_LIMIT = (
    "pixel proxy only (0 paid calls) — visual/edge/background-shift/motion "
    "vector matching on downscaled grey frames; confirm the winning frame "
    "and cut on the real footage before committing the edit"
)


class OverlapMatchSkip(Exception):
    """A measurement could not run (missing ffmpeg/ffprobe/stream/file)."""


# ---------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------

def _tool(name: str | None) -> str | None:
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


def _truthy(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "on")
    return bool(value)


def _load_numpy():
    """Return the numpy module when importable, else None (stdlib fallback)."""
    try:
        import numpy  # type: ignore
        return numpy
    except Exception:  # noqa: BLE001 - optional dependency
        return None


def _parse_rate(value) -> float | None:
    """'24/1' or '23.976' -> float fps."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    if "/" in s:
        num, _, den = s.partition("/")
        a, b = _float(num), _float(den)
        if a is None or b is None or b == 0:
            return None
        f = a / b
    else:
        f = _float(s)
    if f is None or f <= 0 or not math.isfinite(f):
        return None
    return f


def _clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else hi if value > hi else value


# ---------------------------------------------------------------------
# probing + decoding (ffmpeg / ffprobe shared single call)
# ---------------------------------------------------------------------

def _probe_video(path, ffprobe: str = "ffprobe", timeout_s: int = 60) -> dict:
    sp = ffmpeg_shared.shared_probe(path, ffprobe=ffprobe, timeout_s=timeout_s)
    if sp.get("available") is False:
        raise OverlapMatchSkip("ffprobe_timeout"
                               if sp.get("reason") == "ffprobe_timeout"
                               else "ffprobe_unavailable")
    if not sp.get("ok"):
        if sp.get("reason") == "ffprobe_bad_json":
            raise OverlapMatchSkip("ffprobe_bad_json")
        raise OverlapMatchSkip("ffprobe_failed")
    data = sp.get("data") or {}
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if v is None:
        raise OverlapMatchSkip("video_stream_missing")
    fps = _parse_rate(v.get("avg_frame_rate")) or _parse_rate(v.get("r_frame_rate"))
    pts = list(sp.get("video_pts") or [])
    if (fps is None or fps <= 0) and len(pts) >= 2:
        span = max(pts) - min(pts)
        if span > 0:
            fps = (len(pts) - 1) / span
    duration = _float(fmt.get("duration"))
    if duration is None:
        duration = _float(v.get("duration"))
    n_frames = len(pts)
    if n_frames <= 0:
        try:
            n_frames = int(v.get("nb_frames") or 0)
        except (TypeError, ValueError):
            n_frames = 0
    if n_frames <= 0 and duration and fps:
        n_frames = int(round(duration * fps))
    return {
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
        "fps": float(fps) if fps else 0.0,
        "duration_s": duration,
        "frame_count": int(n_frames),
        "codec": v.get("codec_name"),
    }


def _decode_gray_frames(path, w: int, h: int, *, start_frame: int | None = None,
                        end_frame: int | None = None,
                        ffmpeg: str = "ffmpeg",
                        timeout_s: int = 600) -> tuple[bytes, int]:
    """Decode frames as downscaled grey rawvideo (one ffmpeg call).

    ``start_frame`` / ``end_frame`` trim by frame index (ffmpeg ``trim``
    filter); the returned frames are indexed from the trimmed start.
    """
    exe = _tool(ffmpeg)
    if not exe:
        raise OverlapMatchSkip("ffmpeg_unavailable")
    vf: list[str] = []
    if start_frame is not None or end_frame is not None:
        parts = []
        if start_frame is not None:
            parts.append(f"start_frame={int(start_frame)}")
        if end_frame is not None:
            parts.append(f"end_frame={int(end_frame)}")
        vf.append("trim=" + ":".join(parts) + ",setpts=PTS-STARTPTS")
    vf.append(f"scale={int(w)}:{int(h)}:flags=area")
    vf.append("format=gray")
    argv = [exe, "-v", "error", "-nostdin", "-i", str(path), "-an",
            "-vf", ",".join(vf), "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise OverlapMatchSkip("ffmpeg_timeout") from exc
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", "ignore").lower()
        if "no such filter" in err:
            raise OverlapMatchSkip("trim_unavailable")
        raise OverlapMatchSkip(f"decode_failed (ffmpeg exit {proc.returncode})")
    raw = proc.stdout or b""
    fb = int(w) * int(h)
    n = len(raw) // fb if fb > 0 else 0
    return raw[: n * fb], n


def _work_geometry(src_w: int, src_h: int, work_width: int) -> tuple[int, int]:
    src_w = int(src_w or 0)
    src_h = int(src_h or 0)
    if src_w <= 0 or src_h <= 0:
        raise OverlapMatchSkip("video_stream_missing")
    w = max(16, min(int(work_width), src_w))
    h = max(4, int(round(src_h * w / src_w / 2.0)) * 2)
    return w, h


class _FrameStore:
    """Frames decoded as raw grey bytes; optional NumPy float32 view."""

    def __init__(self, raw: bytes, n: int, w: int, h: int, np):
        self.raw = raw
        self.n = int(n)
        self.w = int(w)
        self.h = int(h)
        self.np = np
        if np is not None and n > 0:
            self.arr = (np.frombuffer(raw, dtype=np.uint8)
                        .reshape(n, self.h, self.w).astype(np.float32))
        else:
            self.arr = None

    def frame(self, i: int):
        if self.arr is not None:
            return self.arr[i]
        fb = self.w * self.h
        return self.raw[i * fb:(i + 1) * fb]


# ---------------------------------------------------------------------
# pixel measurements (numpy fast path + pure-Python fallback)
# ---------------------------------------------------------------------

def _frame_mae(a, b, np, npx: int | None = None) -> float:
    """Normalised mean absolute luma difference, 0..1."""
    if np is not None:
        return float(np.mean(np.abs(a - b))) / 255.0
    total = 0
    for x, y in zip(a, b):
        d = x - y
        total += d if d >= 0 else -d
    n = npx if npx else len(a)
    return total / (n * 255.0) if n else 0.0


def _edge_map(frame, w: int, h: int, np):
    """Grey-gradient edge magnitude (interior pixels, clipped to 255)."""
    if np is not None:
        arr = frame
        mag = (np.abs(arr[1:-1, 2:] - arr[1:-1, :-2])
               + np.abs(arr[2:, 1:-1] - arr[:-2, 1:-1]))
        return np.minimum(mag, _EDGE_CLIP)
    ew, eh = w - 2, h - 2
    out = [0] * (ew * eh)
    k = 0
    f = frame
    for y in range(1, h - 1):
        base = y * w
        up = base - w
        dn = base + w
        for x in range(1, w - 1):
            gx = f[base + x + 1] - f[base + x - 1]
            gy = f[dn + x] - f[up + x]
            if gx < 0:
                gx = -gx
            if gy < 0:
                gy = -gy
            v = gx + gy
            out[k] = 255 if v > 255 else v
            k += 1
    return out


def _edge_relative_diff(ea, eb, np) -> tuple[float, float, float, float]:
    """Relative edge-structure mismatch (0..1) + raw MAE and mean energies.

    ``edge_diff = mean|ea - eb| / max(mean(ea), mean(eb), 1.0)`` clipped to 1
    — scale-invariant, so a different scene with similar overall edge amount
    still scores high while an exact/near-exact silhouette scores near 0.
    """
    if np is not None:
        mae = float(np.mean(np.abs(ea - eb)))
        ma = float(np.mean(ea))
        mb = float(np.mean(eb))
    else:
        total = 0
        sa = 0
        sb = 0
        for x, y in zip(ea, eb):
            d = x - y
            total += d if d >= 0 else -d
            sa += x
            sb += y
        n = len(ea) or 1
        mae = total / n
        ma = sa / n
        mb = sb / n
    denom = max(ma, mb, 1.0)
    rel = min(1.0, mae / denom) if denom > 0 else 0.0
    return rel, mae, ma, mb


def _shift_grid(max_shift: int) -> list[tuple[int, int]]:
    """Shift search order: smallest displacement first (ties prefer 0,0)."""
    shifts = [(dx, dy)
              for dy in range(-max_shift, max_shift + 1)
              for dx in range(-max_shift, max_shift + 1)]
    shifts.sort(key=lambda s: (max(abs(s[0]), abs(s[1])),
                               abs(s[0]) + abs(s[1]), s[1], s[0]))
    return shifts


def _coarse_shift_grid(max_shift: int, coarse_step: int = 2) -> list[tuple[int, int]]:
    """Coarse shift grid (step 2, boundary included) for coarse-to-fine SAD."""
    if max_shift <= 2:
        return _shift_grid(max_shift)
    vals = list(range(-max_shift, max_shift + 1, coarse_step))
    if vals and vals[-1] != max_shift:
        vals.append(max_shift)
    if vals and vals[0] != -max_shift:
        vals.insert(0, -max_shift)
    shifts = [(dx, dy) for dy in vals for dx in vals]
    shifts.sort(key=lambda s: (max(abs(s[0]), abs(s[1])),
                               abs(s[0]) + abs(s[1]), s[1], s[0]))
    return shifts


def _eval_sads(a, b, w: int, h: int, block: tuple[int, int, int, int],
               shifts: list[tuple[int, int]], step: int, np) -> list[tuple]:
    """SAD for each shift: list of (sad, dx, dy, zero_sad_or_None)."""
    x0, y0, bw, bh = block
    out: list[tuple] = []
    if np is not None:
        for dx, dy in shifts:
            ax0 = max(x0, -dx)
            ax1 = min(x0 + bw, w - dx)
            ay0 = max(y0, -dy)
            ay1 = min(y0 + bh, h - dy)
            if ax1 <= ax0 or ay1 <= ay0:
                continue
            a_sub = a[ay0:ay1:step, ax0:ax1:step]
            b_sub = b[ay0 + dy:ay1 + dy:step, ax0 + dx:ax1 + dx:step]
            sad = float(np.mean(np.abs(a_sub - b_sub)))
            out.append((sad, dx, dy, sad if (dx == 0 and dy == 0) else None))
        return out
    for dx, dy in shifts:
        ax0 = max(x0, -dx)
        ax1 = min(x0 + bw, w - dx)
        ay0 = max(y0, -dy)
        ay1 = min(y0 + bh, h - dy)
        if ax1 <= ax0 or ay1 <= ay0:
            continue
        total = 0
        cnt = 0
        for yy in range(ay0, ay1, step):
            abase = yy * w
            bbase = (yy + dy) * w + dx
            for xx in range(ax0, ax1, step):
                d = a[abase + xx] - b[bbase + xx]
                total += d if d >= 0 else -d
                cnt += 1
        sad = total / cnt if cnt else 0.0
        out.append((sad, dx, dy, sad if (dx == 0 and dy == 0) else None))
    return out


def _block_shift(a, b, w: int, h: int, block: tuple[int, int, int, int],
                 max_shift: int, step: int, np,
                 shifts: list[tuple[int, int]] | None = None,
                 coarse_step: int = 2) -> dict:
    """Best integer shift (dx,dy) mapping block of ``a`` into ``b`` (SAD).

    Finds ``(dx,dy)`` so that ``b[x+dx, y+dy] ~= a[x, y]`` for the block
    (overlap region only).  ``zero_sad`` is the SAD at (0,0) — motion energy.
    Coarse-to-fine: coarse grid (step 2) then a +-1 refinement around the
    coarse optimum (exact full grid for ``max_shift <= 2``).
    """
    coarse = shifts if shifts is not None else _coarse_shift_grid(max_shift, coarse_step)
    evals = _eval_sads(a, b, w, h, block, coarse, step, np)
    if not evals:
        return {"dx": 0, "dy": 0, "sad": 255.0, "zero_sad": 255.0}
    best = min(evals, key=lambda e: e[0])
    zero_sad = next((e[3] for e in evals if e[3] is not None), None)
    if max_shift > 2:
        tried = {(e[1], e[2]) for e in evals}
        bx, by = best[1], best[2]
        fine = []
        for ddy in (-1, 0, 1):
            for ddx in (-1, 0, 1):
                nx, ny = bx + ddx, by + ddy
                if (nx, ny) in tried:
                    continue
                if abs(nx) > max_shift or abs(ny) > max_shift:
                    continue
                fine.append((nx, ny))
        if fine:
            fine_evals = _eval_sads(a, b, w, h, block, fine, step, np)
            for e in fine_evals:
                if e[3] is not None and zero_sad is None:
                    zero_sad = e[3]
                if e[0] < best[0] - 1e-9:
                    best = e
    return {"dx": best[1], "dy": best[2], "sad": best[0],
            "zero_sad": zero_sad if zero_sad is not None else best[0]}


def _outer_blocks(w: int, h: int) -> list[tuple[int, int, int, int]]:
    """Four outer/corner patches for background alignment."""
    bw = max(8, w // 5)
    bh = max(8, h // 4)
    m = max(1, w // 40)
    return [(m, m, bw, bh), (w - bw - m, m, bw, bh),
            (m, h - bh - m, bw, bh), (w - bw - m, h - bh - m, bw, bh)]


def _motion_blocks(w: int, h: int) -> list[tuple[int, int, int, int]]:
    """3 x 2 interior grid of blocks for the global motion vector."""
    cols, rows = 3, 2
    cw, ch = w / cols, h / rows
    bw = max(8, int(cw * 0.6))
    bh = max(6, int(ch * 0.6))
    out = []
    for r in range(rows):
        for c in range(cols):
            x0 = int(c * cw + (cw - bw) / 2.0)
            y0 = int(r * ch + (ch - bh) / 2.0)
            out.append((x0, y0, bw, bh))
    return out


def _motion_vector(a, b, w: int, h: int, np,
                   blocks: list[tuple[int, int, int, int]] | None = None,
                   step: int = BLOCK_SAMPLE_STEP) -> dict:
    """Sub-pixel frame-diff motion vector via blockwise Lucas-Kanade (pure).

    Solves the global translation ``(u, v)`` per block on the interior
    gradient constraints ``Ix*u + Iy*v + (b - a) = 0`` and averages the block
    vectors weighted by gradient energy, so a moving subject and/or camera
    dominates the direction.  Units: work-resolution pixels per frame
    (sub-pixel; unlike integer block matching it resolves slow motion).
    """
    blocks = blocks or _motion_blocks(w, h)
    max_vec = max(4.0, float(w) * 0.05)
    if np is not None:
        it = b - a
        gx = np.zeros_like(a)
        gy = np.zeros_like(a)
        gx[:, 1:-1] = (a[:, 2:] - a[:, :-2]) * 0.5
        gy[1:-1, :] = (a[2:, :] - a[:-2, :]) * 0.5
        sx = sy = sw = 0.0
        used = 0
        for x0, y0, bw, bh in blocks:
            x0 = max(1, x0)
            x1 = min(w - 1, x0 + bw)
            y0 = max(1, y0)
            y1 = min(h - 1, y0 + bh)
            if x1 <= x0 or y1 <= y0:
                continue
            gxs = gx[y0:y1:step, x0:x1:step]
            gys = gy[y0:y1:step, x0:x1:step]
            its = it[y0:y1:step, x0:x1:step]
            A = float((gxs * gxs).sum())
            B = float((gxs * gys).sum())
            C = float((gys * gys).sum())
            D = float((gxs * its).sum())
            E = float((gys * its).sum())
            energy = A + C
            det = A * C - B * B
            if energy < 1e-3 or det <= 1e-6 * energy * energy:
                continue
            u = (-C * D + B * E) / det
            v = (B * D - A * E) / det
            mag = math.hypot(u, v)
            if mag > max_vec:
                u *= max_vec / mag
                v *= max_vec / mag
            sx += energy * u
            sy += energy * v
            sw += energy
            used += 1
    else:
        sx = sy = sw = 0.0
        used = 0
        for x0, y0, bw, bh in blocks:
            x0 = max(1, x0)
            x1 = min(w - 1, x0 + bw)
            y0 = max(1, y0)
            y1 = min(h - 1, y0 + bh)
            if x1 <= x0 or y1 <= y0:
                continue
            A = B = C = D = E = 0.0
            for yy in range(y0, y1, step):
                base = yy * w
                up = base - w
                dn = base + w
                for xx in range(x0, x1, step):
                    ix = (a[base + xx + 1] - a[base + xx - 1]) * 0.5
                    iy = (a[dn + xx] - a[up + xx]) * 0.5
                    it_v = b[base + xx] - a[base + xx]
                    A += ix * ix
                    B += ix * iy
                    C += iy * iy
                    D += ix * it_v
                    E += iy * it_v
            energy = A + C
            det = A * C - B * B
            if energy < 1e-3 or det <= 1e-6 * energy * energy:
                continue
            u = (-C * D + B * E) / det
            v = (B * D - A * E) / det
            mag = math.hypot(u, v)
            if mag > max_vec:
                u *= max_vec / mag
                v *= max_vec / mag
            sx += energy * u
            sy += energy * v
            sw += energy
            used += 1
    if sw <= 0:
        return {"dx": 0.0, "dy": 0.0, "magnitude": 0.0, "active_blocks": 0,
                "blocks": len(blocks), "method": "lucas_kanade"}
    dx, dy = sx / sw, sy / sw
    return {"dx": dx, "dy": dy, "magnitude": math.hypot(dx, dy),
            "active_blocks": used, "blocks": len(blocks),
            "method": "lucas_kanade"}


def _bg_shift(a, b, w: int, h: int, src_w: int, src_h: int, max_shift: int,
              step: int, np,
              blocks: list[tuple[int, int, int, int]] | None = None,
              shifts: list[tuple[int, int]] | None = None) -> dict:
    """Coarse background alignment shift from outer patches (source px)."""
    blocks = blocks or _outer_blocks(w, h)
    shifts = shifts or _coarse_shift_grid(max_shift)
    results = [_block_shift(a, b, w, h, blk, max_shift, step, np, shifts)
               for blk in blocks]
    dxs = sorted(r["dx"] for r in results)
    dys = sorted(r["dy"] for r in results)
    dx_work = statistics.median(dxs)
    dy_work = statistics.median(dys)
    sx = float(src_w) / float(w) if w > 0 else 1.0
    sy = float(src_h) / float(h) if h > 0 else 1.0
    dx_px = dx_work * sx
    dy_px = dy_work * sy
    return {
        "dx_work_px": dx_work,
        "dy_work_px": dy_work,
        "dx_px": dx_px,
        "dy_px": dy_px,
        "bg_shift_px": math.hypot(dx_px, dy_px),
        "outer_blocks": len(results),
        "mean_best_sad": statistics.fmean(r["sad"] for r in results)
        if results else 255.0,
    }


# ---------------------------------------------------------------------
# pure scoring helpers
# ---------------------------------------------------------------------

def motion_penalty_from_vectors(prev_vec, cand_vec, *,
                                min_mag: float = MOTION_MIN_MAG) -> dict:
    """Direction continuity between incoming and outgoing motion vectors (pure).

    ``prev_vec`` is ``(dx, dy)`` leading INTO the cut, ``cand_vec`` the
    outgoing vector from candidate frame ``k -> k+1``.  Opposite velocity
    gives cosine -1 -> penalty 1.0; same direction -> 0.0.  A zero/near-zero
    vector on one side only is a magnitude mismatch -> penalty 0.5.  With no
    usable motion on either side the motion term is unavailable (``None``)
    and the composite score is renormalised over the other terms.
    """
    out = {"motion_cosine": None, "motion_dir_delta_deg": None,
           "motion_penalty": None, "prev_magnitude": None,
           "cand_magnitude": None, "note": None}
    if prev_vec is None:
        out["note"] = "no_prev_motion"
        return out
    px, py = float(prev_vec[0]), float(prev_vec[1])
    cx, cy = (float(cand_vec[0]), float(cand_vec[1])) if cand_vec else (0.0, 0.0)
    pm = math.hypot(px, py)
    cm = math.hypot(cx, cy)
    out["prev_magnitude"] = round(pm, 4)
    out["cand_magnitude"] = round(cm, 4)
    if pm < min_mag and cm < min_mag:
        out["note"] = "both_static"
        return out
    if pm < min_mag or cm < min_mag:
        out.update({"motion_cosine": 0.0, "motion_dir_delta_deg": None,
                    "motion_penalty": 0.5, "note": "magnitude_mismatch"})
        return out
    cos = (px * cx + py * cy) / (pm * cm)
    cos = _clamp(cos, -1.0, 1.0)
    deg = math.degrees(math.acos(cos))
    out.update({"motion_cosine": round(cos, 4),
                "motion_dir_delta_deg": round(deg, 2),
                "motion_penalty": (1.0 - cos) / 2.0,
                "note": "ok"})
    return out


def composite_error_score(visual_diff: float, edge_diff: float,
                          bg_shift_px: float, bg_shift_scale_px: float,
                          motion_penalty: float | None, *,
                          weights: dict | None = None) -> dict:
    """Weighted composite overlap error (pure).

    Terms: visual MAE, edge MAE, background shift (clipped at 1 when shift >=
    ``bg_shift_scale_px``) and motion continuity penalty.  If the motion term
    is unavailable (``None``) the remaining weights are renormalised.
    """
    w = {"visual": WEIGHT_VISUAL, "edge": WEIGHT_EDGE, "bg": WEIGHT_BG,
         "motion": WEIGHT_MOTION}
    if weights:
        for k in w:
            if k in weights:
                val = _float(weights[k])
                if val is not None and val >= 0:
                    w[k] = val
    bg_penalty = (min(1.0, bg_shift_px / bg_shift_scale_px)
                  if bg_shift_scale_px and bg_shift_scale_px > 0 else 0.0)
    terms = [("visual", visual_diff, w["visual"]),
             ("edge", edge_diff, w["edge"]),
             ("bg", bg_penalty, w["bg"])]
    if motion_penalty is not None:
        terms.append(("motion", float(motion_penalty), w["motion"]))
    total_w = sum(tw for _, _, tw in terms)
    if total_w <= 0:
        return {"composite_error": 1.0, "bg_penalty": bg_penalty,
                "terms": {}, "weights_used": w, "motion_included": False}
    score = sum(val * tw for _, val, tw in terms) / total_w
    return {
        "composite_error": score,
        "bg_penalty": bg_penalty,
        "terms": {name: round(val, 4) for name, val, _ in terms},
        "weights_used": {name: round(tw / total_w, 4) for name, _, tw in terms},
        "motion_included": motion_penalty is not None,
    }


# ---------------------------------------------------------------------
# extract_overlap_seed
# ---------------------------------------------------------------------

def extract_overlap_seed_plan(cut_out_s: float, overlap_s: float = DEFAULT_OVERLAP_S,
                              *, fps: float | None = None,
                              duration_s: float | None = None,
                              frame_count: int | None = None,
                              out_path: str | None = None,
                              clip_stem: str = "clip") -> dict:
    """Pure plan for the overlap seed frame (no I/O).

    seed_time = cut_out - overlap; must be >= 0 (and < clip duration).
    The default 2.5 s stays inside the 2.0–3.0 s preroll handle rule.
    """
    cut_out_s = float(cut_out_s)
    overlap_s = float(overlap_s)
    seed_time = cut_out_s - overlap_s
    out = {
        "cut_out_s": round(cut_out_s, 4),
        "overlap_s": round(overlap_s, 4),
        "overlap_within_rule": bool(OVERLAP_MIN_S <= overlap_s <= OVERLAP_MAX_S),
        "seed_time_s": round(seed_time, 3),
        "seed_frame_index": None,
        "fps": None,
        "out_path": out_path,
        "ok": True,
        "error": None,
    }
    if overlap_s <= 0:
        out.update({"ok": False, "error": "overlap_s_must_be_positive"})
        return out
    if seed_time < -1e-6:
        out.update({"ok": False, "error": "seed_before_clip_start",
                    "detail": (f"cut_out {cut_out_s:.3f}s - overlap "
                               f"{overlap_s:.3f}s < 0")})
        return out
    seed_time = max(0.0, seed_time)
    out["seed_time_s"] = round(seed_time, 3)
    if fps and fps > 0:
        out["fps"] = round(float(fps), 3)
        idx = int(round(seed_time * float(fps)))
        if frame_count and frame_count > 0:
            idx = min(idx, int(frame_count) - 1)
        out["seed_frame_index"] = idx
        out["seed_time_s"] = round(idx / float(fps), 4)
    if duration_s is not None and duration_s > 0 and seed_time > duration_s + 1e-3:
        out.update({"ok": False, "error": "seed_after_clip_end",
                    "detail": f"seed {seed_time:.3f}s > duration {duration_s:.3f}s"})
        return out
    if frame_count and frame_count > 0 and out["seed_frame_index"] is not None:
        if out["seed_frame_index"] >= int(frame_count):
            out.update({"ok": False, "error": "seed_frame_out_of_range"})
            return out
    if out["out_path"] is None:
        out["out_path"] = f"{clip_stem}_overlap_seed_{seed_time:.3f}s.png"
    return out


def extract_overlap_seed(clip_path, cut_out_s: float,
                         overlap_s: float = DEFAULT_OVERLAP_S,
                         out_path: str | None = None, *,
                         ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe",
                         timeout_s: int = 120) -> dict:
    """Extract ``C(n-1)`` at ``cut_out_s - overlap_s`` as the ``C(n)`` seed PNG.

    Writes ``out_path`` (default: ``<clip stem>_overlap_seed_<t>s.png`` next
    to the clip).  Use the written image as the start frame of the next I2V
    shot, then run ``match_overlap_frame`` after generation to pick the
    physical landing frame near ``overlap_s``.
    """
    p = Path(str(clip_path))
    base = {"schema": SEED_SCHEMA, "tool": TOOL, "paid_calls": 0,
            "clip": str(clip_path), "limit": _LIMIT}
    if not p.is_file():
        return {**base, "exists": False, "ok": False,
                "error": "clip_missing", "detail": f"clip not found: {clip_path}"}
    try:
        info = _probe_video(p, ffprobe=ffprobe, timeout_s=min(timeout_s, 60))
    except OverlapMatchSkip as exc:
        return {**base, "exists": True, "ok": False, "error": str(exc)}
    plan = extract_overlap_seed_plan(
        cut_out_s, overlap_s, fps=info.get("fps"),
        duration_s=info.get("duration_s"),
        frame_count=info.get("frame_count"),
        out_path=str(out_path) if out_path else None,
        clip_stem=p.stem)
    if not plan.get("ok"):
        return {**base, "exists": True, **plan}
    dest = Path(str(plan["out_path"]))
    exe = _tool(ffmpeg)
    if not exe:
        return {**base, "exists": True, "ok": False,
                "error": "ffmpeg_unavailable", **plan}
    idx = plan["seed_frame_index"]
    if idx is None:
        return {**base, "exists": True, "ok": False,
                "error": "fps_unknown", **plan}
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {**base, "exists": True, "ok": False,
                "error": "out_dir_failed", "detail": str(exc)[:200], **plan}
    vf = (f"trim=start_frame={int(idx)}:end_frame={int(idx) + 1},"
          "setpts=PTS-STARTPTS")
    argv = [exe, "-v", "error", "-nostdin", "-y", "-i", str(p),
            "-vf", vf, "-frames:v", "1", str(dest)]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              errors="replace", timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return {**base, "exists": True, "ok": False,
                "error": "ffmpeg_timeout", **plan}
    if proc.returncode != 0 or not dest.is_file() or dest.stat().st_size <= 0:
        return {**base, "exists": True, "ok": False,
                "error": f"extract_failed (ffmpeg exit {proc.returncode})",
                "detail": (proc.stderr or "").strip()[:200], **plan}
    return {
        **base,
        "exists": True,
        "ok": True,
        **plan,
        "written": True,
        "out_bytes": dest.stat().st_size,
        "source_width": info.get("width"),
        "source_height": info.get("height"),
        "note": ("use as C(n) start_frame: the next clip warms up for "
                 f"{overlap_s:g}s and should land on C(n-1) cut_out near "
                 f"{overlap_s:g}s — verify with match_overlap_frame"),
    }


# ---------------------------------------------------------------------
# match_overlap_frame
# ---------------------------------------------------------------------

def _match_config(opts: dict) -> dict:
    search_start = float(opts.get("search_start_s", DEFAULT_SEARCH_START_S))
    search_end = float(opts.get("search_end_s", DEFAULT_SEARCH_END_S))
    if search_end <= search_start:
        raise ValueError("search_end_s must be greater than search_start_s")
    epsilon = float(opts.get("tolerance_epsilon", DEFAULT_TOLERANCE_EPSILON))
    if epsilon <= 0:
        raise ValueError("tolerance_epsilon must be positive")
    step_frames = max(1, int(opts.get("step_frames", DEFAULT_STEP_FRAMES)))
    top_n = max(1, int(opts.get("top_n", DEFAULT_TOP_N)))
    work_width = max(32, int(opts.get("work_width", DEFAULT_WORK_WIDTH)))
    overlap_s = float(opts.get("overlap_s", DEFAULT_OVERLAP_S))
    weights = opts.get("weights") if isinstance(opts.get("weights"), dict) else None
    return {
        "search_start_s": search_start,
        "search_end_s": search_end,
        "tolerance_epsilon": epsilon,
        "step_frames": step_frames,
        "top_n": top_n,
        "work_width": work_width,
        "overlap_s": overlap_s,
        "weights": weights,
        "motion_max_shift": opts.get("motion_max_shift_px"),
        "bg_max_shift": opts.get("bg_max_shift_px"),
        "bg_shift_scale_px": opts.get("bg_shift_scale_px"),
        "min_motion_mag": float(opts.get("min_motion_mag", MOTION_MIN_MAG)),
        "prev_motion_frames": max(1, int(opts.get("prev_motion_frames", 1))),
        "use_numpy": opts.get("use_numpy"),
        "include_all_scores": _truthy(opts.get("include_all_scores", False)),
    }


def match_overlap_frame(prev_clip=None, next_clip=None, prev_cut_out_s=None,
                        options: dict | None = None, *,
                        prev_frame=None, prev_motion_vec=None,
                        ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe",
                        timeout_s: int = 600) -> dict:
    """Find the physical handle-overlap landing frame in ``next_clip``.

    Reference is ``prev_clip`` at ``prev_cut_out_s`` (with the incoming
    motion vector from the previous frame), or a still ``prev_frame`` plus an
    optional ``prev_motion_vec`` ``[dx, dy]`` in source pixels per frame.

    Scans candidate frames of ``next_clip`` within
    ``[search_start_s, search_end_s]`` (default ``[1.8, 3.5] s``) and scores
    visual MAE, edge-structure MAE, background alignment shift and motion
    direction continuity.  Returns ``overlap-match/1`` with
    ``best_frame_idx`` / ``best_time_s``, ``composite_error``,
    ``within_tolerance``, ``recommended_action`` and ``top_candidates``.
    """
    opts = _options(options)
    cfg = _match_config(opts)
    np = _load_numpy() if cfg["use_numpy"] is not False else None
    base = {
        "schema": SCHEMA, "tool": TOOL, "paid_calls": 0,
        "prev_clip": str(prev_clip) if prev_clip else None,
        "prev_cut_out_s": (_float(prev_cut_out_s)
                           if prev_cut_out_s is not None else None),
        "prev_frame": str(prev_frame) if prev_frame else None,
        "next_clip": str(next_clip) if next_clip else None,
        "implementation": "numpy" if np is not None else "stdlib",
        "limit": _LIMIT,
        "thresholds": {
            "tolerance_epsilon": cfg["tolerance_epsilon"],
            "search_start_s": cfg["search_start_s"],
            "search_end_s": cfg["search_end_s"],
            "step_frames": cfg["step_frames"],
            "overlap_s": cfg["overlap_s"],
            "weights": {
                "visual": (cfg["weights"] or {}).get("visual", WEIGHT_VISUAL),
                "edge": (cfg["weights"] or {}).get("edge", WEIGHT_EDGE),
                "bg": (cfg["weights"] or {}).get("bg", WEIGHT_BG),
                "motion": (cfg["weights"] or {}).get("motion", WEIGHT_MOTION),
            },
            "min_motion_mag": cfg["min_motion_mag"],
        },
    }

    # --- input validation ------------------------------------------------
    if not next_clip or not str(next_clip).strip():
        return {**base, "ok": False, "error": "next_clip_required"}
    next_path = Path(str(next_clip))
    if not next_path.is_file():
        return {**base, "ok": False, "error": "next_clip_missing",
                "detail": f"next_clip not found: {next_clip}"}
    use_prev_clip = bool(prev_clip and str(prev_clip).strip())
    use_prev_frame = bool(prev_frame and str(prev_frame).strip())
    if not use_prev_clip and not use_prev_frame:
        return {**base, "ok": False, "error": "prev_reference_required",
                "detail": "give prev_clip + prev_cut_out_s, or prev_frame"}
    if use_prev_clip:
        if _float(prev_cut_out_s) is None:
            return {**base, "ok": False,
                    "error": "prev_cut_out_s_required",
                    "detail": "prev_clip needs numeric prev_cut_out_s"}
        if not Path(str(prev_clip)).is_file():
            return {**base, "ok": False, "error": "prev_clip_missing",
                    "detail": f"prev_clip not found: {prev_clip}"}
    if use_prev_frame and not Path(str(prev_frame)).is_file():
        return {**base, "ok": False, "error": "prev_frame_missing",
                "detail": f"prev_frame not found: {prev_frame}"}

    try:
        next_info = _probe_video(next_path, ffprobe=ffprobe)
        src_w, src_h = next_info["width"], next_info["height"]
        fps = _float(opts.get("fps")) or next_info["fps"]
        if not fps or fps <= 0:
            raise OverlapMatchSkip("fps_unknown")
        w, h = _work_geometry(src_w, src_h, cfg["work_width"])

        # --- prev reference + incoming motion vector ---------------------
        prev_motion_work = None
        prev_ref_motion_note = None
        if use_prev_clip:
            prev_info = _probe_video(prev_clip, ffprobe=ffprobe)
            prev_fps = prev_info["fps"] or fps
            cut_idx = int(round(float(prev_cut_out_s) * prev_fps))
            n_prev = prev_info.get("frame_count") or 0
            if n_prev > 0:
                cut_idx = max(0, min(cut_idx, n_prev - 1))
            else:
                cut_idx = max(0, cut_idx)
            lookback = cfg["prev_motion_frames"]
            start_idx = max(0, cut_idx - lookback)
            end_idx = cut_idx + 1
            raw_prev, n_dec = _decode_gray_frames(
                prev_clip, w, h, start_frame=start_idx, end_frame=end_idx,
                ffmpeg=ffmpeg, timeout_s=timeout_s)
            if n_dec <= 0:
                raise OverlapMatchSkip("prev_decode_empty")
            prev_store = _FrameStore(raw_prev, n_dec, w, h, np)
            ref_local = min(cut_idx - start_idx, n_dec - 1)
            prev_ref = prev_store.frame(ref_local)
            if ref_local >= 1:
                mv_a = prev_store.frame(ref_local - 1)
                mv = _motion_vector(mv_a, prev_ref, w, h, np,
                                    blocks=_motion_blocks(w, h),
                                    step=BLOCK_SAMPLE_STEP)
                prev_motion_work = (mv["dx"], mv["dy"])
                base["prev_motion_vector"] = {
                    "dx_work_px": round(mv["dx"], 4),
                    "dy_work_px": round(mv["dy"], 4),
                    "magnitude_work_px": round(mv["magnitude"], 4),
                    "active_blocks": mv["active_blocks"],
                    "source": "prev_clip_tail",
                }
            else:
                prev_ref_motion_note = "cut_out_at_first_frame"
        else:
            raw_img, n_img = _decode_image_gray(
                prev_frame, w, h, ffmpeg=ffmpeg, timeout_s=timeout_s)
            if n_img <= 0:
                raise OverlapMatchSkip("prev_frame_decode_empty")
            prev_store = _FrameStore(raw_img, 1, w, h, np)
            prev_ref = prev_store.frame(0)
            if prev_motion_vec is not None:
                try:
                    vx, vy = float(prev_motion_vec[0]), float(prev_motion_vec[1])
                except (TypeError, ValueError, IndexError):
                    raise ValueError("prev_motion_vec must be [dx, dy]")
                # provided vector is in source pixels per frame -> work px
                scale_x = float(w) / float(src_w)
                scale_y = float(h) / float(src_h)
                prev_motion_work = (vx * scale_x, vy * scale_y)
                base["prev_motion_vector"] = {
                    "dx_work_px": round(prev_motion_work[0], 4),
                    "dy_work_px": round(prev_motion_work[1], 4),
                    "magnitude_work_px": round(
                        math.hypot(*prev_motion_work), 4),
                    "source": "provided_source_px",
                }

        if prev_ref_motion_note:
            base["prev_motion_note"] = prev_ref_motion_note

        # --- next clip frames (decode only up to search end + 2 frames) --
        n_next = next_info.get("frame_count") or 0
        want_end = int(math.ceil(cfg["search_end_s"] * fps)) + 2
        if n_next > 0:
            want_end = min(want_end, n_next)
        raw_next, n_dec_next = _decode_gray_frames(
            next_clip, w, h, start_frame=0, end_frame=want_end,
            ffmpeg=ffmpeg, timeout_s=timeout_s)
        if n_dec_next <= 0:
            raise OverlapMatchSkip("next_decode_empty")
        next_store = _FrameStore(raw_next, n_dec_next, w, h, np)
        avail_last = n_dec_next - 1
        k_start = max(0, int(math.ceil(cfg["search_start_s"] * fps - 1e-6)))
        k_end = min(avail_last, int(math.floor(cfg["search_end_s"] * fps + 1e-6)))
        if k_start > k_end:
            return {**base, "ok": False, "error": "search_window_empty",
                    "detail": (f"no candidate frames in "
                               f"[{cfg['search_start_s']:g}, "
                               f"{cfg['search_end_s']:g}] s (decoded "
                               f"{n_dec_next} frames @ {fps:g} fps)"),
                    "fps": round(fps, 3), "decoded_next_frames": n_dec_next}
        candidates = list(range(k_start, k_end + 1, cfg["step_frames"]))

        # --- shared block geometry / shift grids ------------------------
        motion_blocks = _motion_blocks(w, h)
        outer_blocks = _outer_blocks(w, h)
        bg_max_shift = _shift_limit(cfg["bg_max_shift"], w, BG_MAX_SHIFT_FRAC)
        bg_shifts = _coarse_shift_grid(bg_max_shift)
        bg_scale_px = (float(cfg["bg_shift_scale_px"])
                       if cfg["bg_shift_scale_px"] is not None
                       else BG_SHIFT_SCALE_FRAC * float(src_w))
        if bg_scale_px <= 0:
            bg_scale_px = max(1.0, BG_SHIFT_SCALE_FRAC * float(src_w))

        prev_edge = _edge_map(prev_ref, w, h, np)

        scores: list[dict] = []
        for k in candidates:
            cand = next_store.frame(k)
            visual_diff = _frame_mae(prev_ref, cand, np, npx=w * h)
            cand_edge = _edge_map(cand, w, h, np)
            edge_diff, edge_mae_255, edge_a, edge_b = _edge_relative_diff(
                prev_edge, cand_edge, np)
            bg = _bg_shift(prev_ref, cand, w, h, src_w, src_h,
                           bg_max_shift, BLOCK_SAMPLE_STEP, np,
                           blocks=outer_blocks, shifts=bg_shifts)
            cand_vec = None
            if k + 1 <= avail_last:
                mv = _motion_vector(next_store.frame(k), next_store.frame(k + 1),
                                    w, h, np, blocks=motion_blocks,
                                    step=BLOCK_SAMPLE_STEP)
                cand_vec = (mv["dx"], mv["dy"])
            if prev_motion_work is not None:
                mp = motion_penalty_from_vectors(
                    prev_motion_work, cand_vec, min_mag=cfg["min_motion_mag"])
            else:
                mp = motion_penalty_from_vectors(
                    None, cand_vec, min_mag=cfg["min_motion_mag"])
            comp = composite_error_score(
                visual_diff, edge_diff, bg["bg_shift_px"], bg_scale_px,
                mp["motion_penalty"], weights=cfg["weights"])
            row = {
                "frame_idx": int(k),
                "time_s": round(k / fps, 3),
                "composite_error": round(comp["composite_error"], 5),
                "visual_diff": round(visual_diff, 5),
                "visual_diff_255": round(visual_diff * 255.0, 3),
                "edge_diff": round(edge_diff, 5),
                "edge_mae_255": round(edge_mae_255, 3),
                "edge_energy_prev": round(edge_a, 2),
                "edge_energy_candidate": round(edge_b, 2),
                "bg_shift_px": round(bg["bg_shift_px"], 2),
                "bg_shift_dx_px": round(bg["dx_px"], 2),
                "bg_shift_dy_px": round(bg["dy_px"], 2),
                "bg_penalty": round(comp["bg_penalty"], 4),
                "motion_cosine": mp["motion_cosine"],
                "motion_dir_delta_deg": mp["motion_dir_delta_deg"],
                "motion_penalty": (None if mp["motion_penalty"] is None
                                   else round(mp["motion_penalty"], 4)),
                "motion_note": mp["note"],
                "motion_included": comp["motion_included"],
                "terms": comp["terms"],
            }
            scores.append(row)

        if not scores:
            return {**base, "ok": False, "error": "no_scored_candidates",
                    "fps": round(fps, 3)}
        scores.sort(key=lambda r: (r["composite_error"],
                                   abs(r["time_s"] - cfg["overlap_s"]),
                                   r["frame_idx"]))
        best = scores[0]
        within = bool(best["composite_error"] <= cfg["tolerance_epsilon"])
        action = ACTION_HARD_CUT if within else ACTION_FALLBACK
        top = scores[: cfg["top_n"]]
        out = {
            **base,
            "ok": True,
            "fps": round(fps, 3),
            "work_width": w,
            "work_height": h,
            "source_width": src_w,
            "source_height": src_h,
            "search_start_s": cfg["search_start_s"],
            "search_end_s": cfg["search_end_s"],
            "search_window_s": [cfg["search_start_s"], cfg["search_end_s"]],
            "frames_scanned": len(scores),
            "decoded_next_frames": n_dec_next,
            "best_frame_idx": best["frame_idx"],
            "best_time_s": best["time_s"],
            "composite_error": best["composite_error"],
            "visual_diff": best["visual_diff"],
            "visual_diff_255": best["visual_diff_255"],
            "edge_diff": best["edge_diff"],
            "edge_mae_255": best["edge_mae_255"],
            "edge_energy_prev": best["edge_energy_prev"],
            "edge_energy_candidate": best["edge_energy_candidate"],
            "bg_shift_px": best["bg_shift_px"],
            "bg_shift_dx_px": best["bg_shift_dx_px"],
            "bg_shift_dy_px": best["bg_shift_dy_px"],
            "bg_shift_scale_px": round(bg_scale_px, 2),
            "bg_penalty": best["bg_penalty"],
            "motion_cosine": best["motion_cosine"],
            "motion_dir_delta_deg": best["motion_dir_delta_deg"],
            "motion_penalty": best["motion_penalty"],
            "motion_note": best["motion_note"],
            "motion_included": best["motion_included"],
            "terms": best["terms"],
            "tolerance_epsilon": cfg["tolerance_epsilon"],
            "within_tolerance": within,
            "recommended_action": action,
            "recommended_cut_time_s": best["time_s"],
            "top_candidates": top,
            "seed_recommendation": {
                "overlap_s": cfg["overlap_s"],
                "seed_time_s": (round(float(prev_cut_out_s) - cfg["overlap_s"], 3)
                                if use_prev_clip and _float(prev_cut_out_s)
                                is not None else None),
                "landing_offset_from_overlap_s": round(
                    best["time_s"] - cfg["overlap_s"], 3),
            },
        }
        if cfg["include_all_scores"]:
            out["all_candidates"] = scores
        if within:
            out["fix"] = (
                f"hard-cut next_clip at frame {best['frame_idx']} "
                f"({best['time_s']:.3f}s): composite_error "
                f"{best['composite_error']:.4f} <= epsilon "
                f"{cfg['tolerance_epsilon']:.4f} — the handle-overlap lands "
                "on the previous cut-out within the physical tolerance")
        else:
            out["fix"] = (
                f"no frame within epsilon {cfg['tolerance_epsilon']:.2f} "
                f"(best {best['composite_error']:.4f} at "
                f"{best['time_s']:.3f}s) — do NOT force the join: use the "
                "30-degree angle cut / whip-blur fallback instead of a "
                "hard cut at match")
        json.dumps(out)  # sanity: always JSON-serialisable
        return out
    except (OverlapMatchSkip, ValueError, TypeError) as exc:
        return {**base, "ok": False, "error": str(exc)}


def _shift_limit(option_value, work_w: int, frac: float) -> int:
    if option_value is not None:
        try:
            return max(1, int(option_value))
        except (TypeError, ValueError):
            pass
    return max(2, int(round(work_w * frac)))


def _decode_image_gray(image_path, w: int, h: int, *, ffmpeg: str = "ffmpeg",
                       timeout_s: int = 120) -> tuple[bytes, int]:
    exe = _tool(ffmpeg)
    if not exe:
        raise OverlapMatchSkip("ffmpeg_unavailable")
    vf = f"scale={int(w)}:{int(h)}:flags=area,format=gray"
    argv = [exe, "-v", "error", "-nostdin", "-i", str(image_path), "-vf", vf,
            "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise OverlapMatchSkip("ffmpeg_timeout") from exc
    if proc.returncode != 0:
        raise OverlapMatchSkip(f"decode_failed (ffmpeg exit {proc.returncode})")
    raw = proc.stdout or b""
    fb = int(w) * int(h)
    return raw[:fb], (1 if len(raw) >= fb else 0)


# ---------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------

def _cli_match(args) -> int:
    options = {}
    if args.search_start is not None:
        options["search_start_s"] = args.search_start
    if args.search_end is not None:
        options["search_end_s"] = args.search_end
    if args.epsilon is not None:
        options["tolerance_epsilon"] = args.epsilon
    if args.work_width is not None:
        options["work_width"] = args.work_width
    if args.step_frames is not None:
        options["step_frames"] = args.step_frames
    if args.top_n is not None:
        options["top_n"] = args.top_n
    if args.overlap_s is not None:
        options["overlap_s"] = args.overlap_s
    if args.stdlib:
        options["use_numpy"] = False
    if args.all_scores:
        options["include_all_scores"] = True
    res = match_overlap_frame(
        prev_clip=args.prev_clip, next_clip=args.next_clip,
        prev_cut_out_s=args.prev_cut_out_s, prev_frame=args.prev_frame,
        prev_motion_vec=(args.prev_motion_vec.split(",")
                         if args.prev_motion_vec else None),
        options=options, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
    text = json.dumps(res, ensure_ascii=False, indent=2)
    if args.json_out:
        Path(args.json_out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if res.get("ok") else 1


def _cli_seed(args) -> int:
    res = extract_overlap_seed(
        args.clip, args.cut_out_s, overlap_s=args.overlap_s,
        out_path=args.out, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Physical handle-overlap frame matcher (0 paid calls)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_seed = sub.add_parser("seed", help="extract C(n-1) at cut_out - overlap_s")
    p_seed.add_argument("--clip", required=True)
    p_seed.add_argument("--cut-out-s", type=float, required=True)
    p_seed.add_argument("--overlap-s", type=float, default=DEFAULT_OVERLAP_S)
    p_seed.add_argument("--out", default=None)
    p_seed.add_argument("--ffmpeg", default="ffmpeg")
    p_seed.add_argument("--ffprobe", default="ffprobe")
    p_seed.set_defaults(func=_cli_seed)

    p_match = sub.add_parser("match", help="scan next_clip for the landing frame")
    p_match.add_argument("--prev-clip", default=None)
    p_match.add_argument("--prev-cut-out-s", type=float, default=None)
    p_match.add_argument("--prev-frame", default=None)
    p_match.add_argument("--prev-motion-vec", default=None,
                         help="dx,dy in source px per frame (with --prev-frame)")
    p_match.add_argument("--next-clip", required=True)
    p_match.add_argument("--search-start", type=float, default=None)
    p_match.add_argument("--search-end", type=float, default=None)
    p_match.add_argument("--epsilon", type=float, default=None)
    p_match.add_argument("--work-width", type=int, default=None)
    p_match.add_argument("--step-frames", type=int, default=None)
    p_match.add_argument("--top-n", type=int, default=None)
    p_match.add_argument("--overlap-s", type=float, default=None)
    p_match.add_argument("--stdlib", action="store_true",
                         help="force the pure-Python fallback")
    p_match.add_argument("--all-scores", action="store_true")
    p_match.add_argument("--json-out", default=None)
    p_match.add_argument("--ffmpeg", default="ffmpeg")
    p_match.add_argument("--ffprobe", default="ffprobe")
    p_match.set_defaults(func=_cli_match)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
