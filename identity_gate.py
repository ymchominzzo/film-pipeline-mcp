"""#0.1 CHARACTER_ID_LOCK — fail-closed identity gate (0 paid calls).

The user's field complaint on the 《경계》 v5 full run::

    "등장인물1,2,3,4의 개념이 없어서 흔들리네. 등장인물1이 고정이면 그사람의
     화풍이랑 얼굴은 안바뀌어야하는데 시트는 끝없이흔들리고 비교나 게이트가없어?"

A cut plan had **no cast IDs**, no canonical cast manifest, and no gate that
compares a generated cut against a cast's anchor sheet — so overlap seeds
compounded drift for 9 cuts in a row and a character could be replaced by a
different person between frames.  This module is the **hard-blocking** gate
for that.  It is fail-closed: missing registration, a too-deep overlap chain,
or a measured identity/style drop below threshold is an ``error`` (verdict
``fail``), never an advisory warning.

Three checks (all return the ``identity-gate/1`` JSON shape):

1. **``check_overlap_chain_depth(cuts, max_chain=2)``** — an overlap seed
   (``overlap:<prev>`` / ``seed: ["overlap", ...]``) carries the previous
   frame's identity/style forward; more than ``max_chain`` (default **2**)
   *consecutive* overlap-seeded cuts without resetting to a canonical cast
   anchor (``still:`` / ``anchor:`` / ``cast_id`` / ``cast:``) is a hard
   ``overlap_chain_too_deep`` error.  Everything after the limit is drift
   snowballing.
2. **``check_cast_id_registration(cuts, manifest)``** — every cut that has a
   character must declare its ``cast_id`` (``cast_id`` / ``cast_ids`` /
   ``characters``) and that id must be registered in the **canonical cast
   manifest** (``cast-manifest/1``: ``cast_1`` … ``cast_4`` with
   ``anchor_path``, ``hair_color_hint``, ``eye_color_hint``,
   ``outfit_lock``, ``style_ref`` and an optional precomputed
   ``anchor_signature``).  Hard errors: ``missing_cast_id`` /
   ``unregistered_cast_id``.
3. **``compare_cut_identity(cut_image_or_clip, cast_id, manifest)``** —
   samples the cut (image, or clip frames at ``in_s`` / mid / tail) and
   compares each sample against the canonical cast anchor signature:
   * ``palette_similarity``  — 4×4×4 RGB histogram cosine (0..1)
   * ``hue_similarity``      — 12-bin saturated-pixel hue histogram cosine
   * ``style_similarity``    — edge/line-density ratio (art-style drift)
   * ``skin_tone_shift_deg`` — dominant skin-tone hue shift (deg)
   * ``skin_coverage_ratio`` — skin-coverage ratio (character-count /
     extra-or-missing-character proxy)
   * **internal drift** (start ↔ mid ↔ tail of the same clip):
     ``internal_palette_similarity`` / ``internal_style_similarity`` /
     ``internal_skin_luma_shift`` / ``internal_skin_hue_shift_deg`` /
     ``internal_skin_coverage_ratio`` — catches a character morphing or
     being replaced *inside* one clip (e.g. the v5 ``c24`` man→woman
     transform, which trips palette 0.60 / style 0.34 / skin-luma 27.6).
   Below-threshold results are hard errors ``identity_drift_blocked`` and
   ``style_drift_blocked``.

Honest limit: these are **pixel proxies** (colour histogram, edge density,
skin-tone statistics).  They catch gross drift (palette collapse, art-style
swap, intra-clip morph, character add/replace that changes skin coverage)
but **cannot prove two faces are the same person** — that needs a face
embedding model.  The gate says so in ``limit`` and keeps the pass verdict
honest ("passed pixel proxies — human review still checks the face").

Architecture follows ``overlap_match.py``: pure stdlib + ``ffmpeg``/
``ffprobe`` CLI (frames decoded as downscaled raw RGB24; NumPy is an
optional fast path and the pure-Python path returns the same measurements
when NumPy is unavailable).

CLI::

    python3 identity_gate.py sign    --image anchors_v5/lead_v5.png
    python3 identity_gate.py chain   --cuts full_v5/cut_plan.json
    python3 identity_gate.py manifest --manifest cast_manifest.json \
        --cuts full_v5/cut_plan.json
    python3 identity_gate.py compare --clip clips/c01_raw.mp4 \
        --cast-id cast_1 --manifest cast_manifest.json --in-s 2.5 --out-s 5.0
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
from pathlib import Path

import ffmpeg_shared

__all__ = [
    "SCHEMA", "MANIFEST_SCHEMA", "SIGNATURE_SCHEMA", "TOOL",
    "IdentityGateSkip", "DEFAULT_MAX_CHAIN", "DEFAULT_WORK_WIDTH",
    "build_anchor_signature", "compare_cut_identity", "compare_signatures",
    "check_overlap_chain_depth", "check_cast_id_registration",
    "check_identity_gate", "normalize_manifest", "load_manifest",
    "seed_kind", "cut_cast_ids",
    "DEFAULT_MIN_PALETTE_SIMILARITY", "DEFAULT_MIN_HUE_SIMILARITY",
    "DEFAULT_MIN_STYLE_SIMILARITY", "DEFAULT_MAX_SKIN_TONE_SHIFT_DEG",
    "DEFAULT_MIN_SKIN_COVERAGE_RATIO",
    "DEFAULT_MIN_INTERNAL_PALETTE_SIMILARITY",
    "DEFAULT_MIN_INTERNAL_STYLE_SIMILARITY",
    "DEFAULT_MIN_INTERNAL_SKIN_COVERAGE_RATIO",
    "DEFAULT_MAX_INTERNAL_SKIN_LUMA_SHIFT",
    "DEFAULT_MAX_INTERNAL_SKIN_TONE_SHIFT_DEG",
    "DEFAULT_SAMPLE_TAIL_FRAC",
    "STATUS_PASS", "STATUS_FAIL",
]

SCHEMA = "identity-gate/1"
MANIFEST_SCHEMA = "cast-manifest/1"
SIGNATURE_SCHEMA = "identity-signature/1"
TOOL = "film-pipeline"

STATUS_PASS = "pass"
STATUS_FAIL = "fail"

# --- #0.1 CHARACTER_ID_LOCK defaults --------------------------------------
DEFAULT_MAX_CHAIN = 2
DEFAULT_WORK_WIDTH = 160
DEFAULT_SAMPLE_TAIL_FRAC = 0.95

# anchor ↔ cut similarity thresholds (tunable via options)
DEFAULT_MIN_PALETTE_SIMILARITY = 0.75
DEFAULT_MIN_HUE_SIMILARITY = 0.0      # 0 = diagnostic only (lighting-dependent)
DEFAULT_MIN_STYLE_SIMILARITY = 0.65   # median over samples (robust to wide/transition samples)
DEFAULT_MAX_SKIN_TONE_SHIFT_DEG = 30.0
DEFAULT_MIN_SKIN_COVERAGE_RATIO = 0.20

# intra-clip (start ↔ mid ↔ tail) drift thresholds
DEFAULT_MIN_INTERNAL_PALETTE_SIMILARITY = 0.78
DEFAULT_MIN_INTERNAL_STYLE_SIMILARITY = 0.60
DEFAULT_MIN_INTERNAL_SKIN_COVERAGE_RATIO = 0.30
DEFAULT_MAX_INTERNAL_SKIN_LUMA_SHIFT = 35.0
DEFAULT_MAX_INTERNAL_SKIN_TONE_SHIFT_DEG = 30.0

# signature geometry constants
_HUE_BINS = 12
_PALETTE_BITS = 2                     # 4 levels per channel -> 64 bins
_PALETTE_BINS = 1 << (3 * _PALETTE_BITS)
_SAT_MIN = 0.18
_SKIN_SAT_MIN = 0.12
_DARK_LUMA = 85.0
_EDGE_THRESHOLD = 40.0
_EDGE_CLIP = 255.0

_LIMIT = (
    "pixel proxies only (0 paid calls): 4x4x4 RGB palette cosine, hue "
    "histogram cosine, edge/line-density style ratio and skin-tone / "
    "skin-coverage statistics. They catch gross identity/style drift "
    "(palette collapse, art-style swap, intra-clip morph) but cannot prove "
    "two faces are the same person — a face-embedding model is stronger for "
    "fine facial identity; human review still checks the face."
)

_FIX_OVERLAP = (
    "reset to a canonical cast_id anchor — seed the next cut from a still or "
    "the cast anchor (seed_source 'still:<cut>' / 'anchor:<cast_id>') at "
    "least every 2 overlap cuts (max_chain=2)"
)
_FIX_MISSING_CAST = (
    "declare cast_id / cast_ids on the cut from the canonical cast manifest "
    "(cast_1..cast_N) — never describe characters only in prose"
)
_FIX_UNREGISTERED_CAST = (
    "register the cast_id in the cast-manifest/1 (anchor_path + "
    "hair_color_hint + eye_color_hint + outfit_lock + style_ref) before "
    "generating"
)
_FIX_IDENTITY = (
    "regenerate the cut from the canonical cast_id anchor (stillgen "
    "start_frame + character_refs), reset the overlap chain to the anchor "
    "and keep the anchor's palette/style — do not chain another overlap seed"
)
_FIX_STYLE = (
    "art style drifted from the cast style_ref — re-anchor the start frame on "
    "the cast anchor sheet and restate the style_ref block in the prompt"
)


class IdentityGateSkip(Exception):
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


def _truthy(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "on")
    return bool(value)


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


def _resolve_numpy(options: dict, np=None):
    if options.get("use_numpy") is False:
        return None
    if np is not None:
        return np
    return _load_numpy()


def _clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else hi if value > hi else value


def _round3(x):
    return None if x is None else round(float(x), 3)


def _vision_work_geometry(src_w: int, src_h: int, work_width: int) -> tuple[int, int]:
    src_w = int(src_w or 0)
    src_h = int(src_h or 0)
    if src_w <= 0 or src_h <= 0:
        raise IdentityGateSkip("media_stream_missing")
    w = max(16, min(int(work_width), src_w))
    h = max(4, int(round(src_h * w / src_w / 2.0)) * 2)
    return w, h


# ---------------------------------------------------------------------
# decoding (ffmpeg CLI, one frame per call)
# ---------------------------------------------------------------------

def _probe_media(path, ffprobe: str = "ffprobe", timeout_s: int = 60) -> dict:
    """ffprobe summary; distinguishes still images from timed clips."""
    p = Path(str(path))
    if not p.is_file():
        raise IdentityGateSkip("file_missing")
    sp = ffmpeg_shared.shared_probe(path, ffprobe=ffprobe, timeout_s=timeout_s)
    if sp.get("available") is False:
        # ffprobe missing: an image can still be decoded by ffmpeg; a clip
        # cannot be timed — caller decides (kind='image').
        return {"exists": True, "probe_available": False,
                "is_clip": None, "duration_s": None,
                "width": 0, "height": 0}
    if not sp.get("ok"):
        raise IdentityGateSkip(str(sp.get("reason") or "ffprobe_failed"))
    data = sp.get("data") or {}
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if v is None:
        raise IdentityGateSkip("video_stream_missing")
    fmt_names = str(fmt.get("format_name") or "")
    duration = _float(fmt.get("duration"))
    if duration is None:
        duration = _float(v.get("duration"))
    try:
        nb = int(v.get("nb_frames") or 0)
    except (TypeError, ValueError):
        nb = 0
    n_pts = len(sp.get("video_pts") or [])
    is_image = bool(
        "image2" in fmt_names or "png_pipe" in fmt_names
        or "jpeg_pipe" in fmt_names or "webp_pipe" in fmt_names
        or "bmp_pipe" in fmt_names or "ppm_pipe" in fmt_names
        or (not duration and n_pts <= 1 and nb <= 1))
    return {
        "exists": True, "probe_available": True,
        "is_clip": not is_image,
        "format": fmt_names,
        "duration_s": duration,
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
        "frame_count": nb or n_pts,
        "codec": v.get("codec_name"),
    }


def _decode_rgb_frame(path, w: int, h: int, *, t: float | None = None,
                      ffmpeg: str = "ffmpeg", timeout_s: int = 120) -> bytes:
    """Decode ONE frame (image, or clip at ``t`` seconds) as raw RGB24 bytes."""
    exe = _tool(ffmpeg)
    if not exe:
        raise IdentityGateSkip("ffmpeg_unavailable")
    argv = [exe, "-hide_banner", "-nostats", "-v", "error", "-nostdin"]
    if t is not None:
        argv += ["-ss", f"{max(0.0, float(t)):.3f}"]
    argv += ["-i", str(path), "-frames:v", "1",
             "-vf", f"scale={int(w)}:{int(h)}:flags=area",
             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise IdentityGateSkip("ffmpeg_timeout") from exc
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", "ignore")[:200]
        raise IdentityGateSkip(f"decode_failed: {err}")
    raw = proc.stdout or b""
    need = int(w) * int(h) * 3
    if len(raw) < need:
        raise IdentityGateSkip("decode_short_frame")
    return raw[:need]


# ---------------------------------------------------------------------
# signature extraction (numpy fast path + pure-Python fallback)
# ---------------------------------------------------------------------

def _stats_numpy(np, raw: bytes, w: int, h: int) -> dict:
    img = np.frombuffer(raw, dtype=np.uint8).reshape(h, w, 3).astype(np.float32)
    r, g, b = img[..., 0], img[..., 1], img[..., 2]
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    mx = img.max(axis=-1) / 255.0
    mn = img.min(axis=-1) / 255.0
    delta = mx - mn
    sat = np.where(mx > 1e-6, delta / np.maximum(mx, 1e-6), 0.0)
    # hue in degrees
    rn, gn, bn = r / 255.0, g / 255.0, b / 255.0
    hue = np.zeros_like(mx)
    m = delta > 1e-6
    rr = (mx == rn) & m
    gg = (mx == gn) & ~rr & m
    bb = (mx == bn) & ~rr & ~gg & m
    hue[rr] = ((gn - bn)[rr] / delta[rr]) % 6
    hue[gg] = ((bn - rn)[gg] / delta[gg]) + 2
    hue[bb] = ((rn - gn)[bb] / delta[bb]) + 4
    hue = (hue / 6.0 * 360.0) % 360.0

    # palette histogram 4x4x4
    q = (img.astype(np.int32) >> (8 - _PALETTE_BITS)).clip(0, (1 << _PALETTE_BITS) - 1)
    idx = (q[..., 0] << (2 * _PALETTE_BITS)) | (q[..., 1] << _PALETTE_BITS) | q[..., 2]
    hist = np.bincount(idx.ravel(), minlength=_PALETTE_BINS).astype(np.float32)
    total = float(hist.sum()) or 1.0
    palette_hist = [float(x) / total for x in hist]

    # hue histogram over saturated pixels
    mask_sat = sat >= _SAT_MIN
    sat_frac = float(mask_sat.mean())
    if mask_sat.any():
        hidx = (hue[mask_sat] / 360.0 * _HUE_BINS).astype(np.int32) % _HUE_BINS
        hh = np.bincount(hidx, minlength=_HUE_BINS).astype(np.float32)
        hh = hh / max(float(hh.sum()), 1.0)
        hue_hist = [float(x) for x in hh]
    else:
        hue_hist = [1.0 / _HUE_BINS] * _HUE_BINS

    # edge / line density (interior, aligned gradients)
    gx = np.abs(luma[1:-1, 2:] - luma[1:-1, :-2])
    gy = np.abs(luma[2:, 1:-1] - luma[:-2, 1:-1])
    mag = np.minimum(gx + gy, _EDGE_CLIP)
    edge_density = float(mag.mean() / 255.0)
    line_density = float((mag > _EDGE_THRESHOLD).mean())

    # subject statistics (skin via YCbCr, dark hair/cloth via luma)
    cb = 128.0 - 0.168736 * r - 0.331264 * g + 0.5 * b
    cr = 128.0 + 0.5 * r - 0.418688 * g - 0.081312 * b
    skin = (cb >= 77.0) & (cb <= 127.0) & (cr >= 133.0) & (cr <= 173.0) \
        & (luma > 60.0) & (sat > _SKIN_SAT_MIN)
    dark = (luma < _DARK_LUMA) & (sat > _SKIN_SAT_MIN)
    subject = {
        "skin_frac": float(skin.mean()),
        "dark_frac": float(dark.mean()),
        "luma_mean": float(luma.mean()),
        "sat_mean": float(sat.mean()),
    }
    if int(skin.sum()) >= 20:
        wts = sat[skin]
        subject["skin_hue"] = float(np.average(hue[skin], weights=wts))
        subject["skin_luma"] = float(luma[skin].mean())
        subject["skin_sat"] = float(sat[skin].mean())
    if int(dark.sum()) >= 20:
        wts = sat[dark]
        subject["dark_hue"] = float(np.average(hue[dark], weights=wts))
        subject["dark_luma"] = float(luma[dark].mean())
        subject["dark_sat"] = float(sat[dark].mean())
    return {
        "palette_hist": palette_hist, "hue_hist": hue_hist,
        "hue_sat_frac": sat_frac,
        "edge_density": edge_density, "line_density": line_density,
        "subject": subject,
    }


def _stats_pure(raw: bytes, w: int, h: int) -> dict:
    n = w * h
    palette_counts = [0] * _PALETTE_BINS
    hue_counts = [0.0] * _HUE_BINS
    sat_count = 0
    skin_n = 0
    dark_n = 0
    skin_w = skin_h = skin_l = skin_s = 0.0
    dark_w = dark_h = dark_l = dark_s = 0.0
    luma_sum = sat_sum = 0.0
    # luma buffer for edges (float list)
    lumas = [0.0] * n
    # quantize helpers
    shift = 8 - _PALETTE_BITS
    mask_q = (1 << _PALETTE_BITS) - 1
    for i in range(n):
        o = i * 3
        r = raw[o]
        g = raw[o + 1]
        b = raw[o + 2]
        luma = 0.299 * r + 0.587 * g + 0.114 * b
        lumas[i] = luma
        luma_sum += luma
        mx = r if r >= g and r >= b else (g if g >= b else b)
        mn = r if r <= g and r <= b else (g if g <= b else b)
        mxf = mx / 255.0
        delta = (mx - mn) / 255.0
        sat = (delta / mxf) if mxf > 1e-6 else 0.0
        sat_sum += sat
        if delta > 1e-6:
            d = mx - mn
            if mx == r:
                hh = (((g - b) / d) % 6.0)
            elif mx == g:
                hh = ((b - r) / d) + 2.0
            else:
                hh = ((r - g) / d) + 4.0
            hue = (hh / 6.0 * 360.0) % 360.0
        else:
            hue = 0.0
        qr = (r >> shift) & mask_q
        qg = (g >> shift) & mask_q
        qb = (b >> shift) & mask_q
        palette_counts[(qr << (2 * _PALETTE_BITS)) | (qg << _PALETTE_BITS) | qb] += 1
        if sat >= _SAT_MIN:
            sat_count += 1
            hue_counts[int(hue / 360.0 * _HUE_BINS) % _HUE_BINS] += 1.0
        # skin (YCbCr)
        cb = 128.0 - 0.168736 * r - 0.331264 * g + 0.5 * b
        cr = 128.0 + 0.5 * r - 0.418688 * g - 0.081312 * b
        if (77.0 <= cb <= 127.0 and 133.0 <= cr <= 173.0
                and luma > 60.0 and sat > _SKIN_SAT_MIN):
            skin_n += 1
            skin_w += sat
            skin_h += hue * sat
            skin_l += luma
            skin_s += sat
        if luma < _DARK_LUMA and sat > _SKIN_SAT_MIN:
            dark_n += 1
            dark_w += sat
            dark_h += hue * sat
            dark_l += luma
            dark_s += sat

    palette_hist = [c / float(n) for c in palette_counts]
    if sat_count:
        hue_hist = [c / float(sat_count) for c in hue_counts]
    else:
        hue_hist = [1.0 / _HUE_BINS] * _HUE_BINS

    # edge / line density interior
    total_mag = 0.0
    line_count = 0
    edge_n = (w - 2) * (h - 2)
    for y in range(1, h - 1):
        base = y * w
        up = base - w
        dn = base + w
        for x in range(1, w - 1):
            gx = lumas[base + x + 1] - lumas[base + x - 1]
            gy = lumas[dn + x] - lumas[up + x]
            if gx < 0:
                gx = -gx
            if gy < 0:
                gy = -gy
            v = gx + gy
            if v > _EDGE_CLIP:
                v = _EDGE_CLIP
            total_mag += v
            if v > _EDGE_THRESHOLD:
                line_count += 1
    edge_density = (total_mag / edge_n / 255.0) if edge_n else 0.0
    line_density = (line_count / edge_n) if edge_n else 0.0

    subject = {"skin_frac": skin_n / float(n), "dark_frac": dark_n / float(n),
               "luma_mean": luma_sum / n, "sat_mean": sat_sum / n}
    if skin_n >= 20:
        subject["skin_hue"] = skin_h / skin_w if skin_w else 0.0
        subject["skin_luma"] = skin_l / skin_n
        subject["skin_sat"] = skin_s / skin_n
    if dark_n >= 20:
        subject["dark_hue"] = dark_h / dark_w if dark_w else 0.0
        subject["dark_luma"] = dark_l / dark_n
        subject["dark_sat"] = dark_s / dark_n
    return {
        "palette_hist": palette_hist, "hue_hist": hue_hist,
        "hue_sat_frac": sat_count / float(n),
        "edge_density": edge_density, "line_density": line_density,
        "subject": subject,
    }


def signature_from_rgb(raw: bytes, w: int, h: int, *, use_numpy=None,
                       source: str | None = None) -> dict:
    """Raw RGB24 frame -> ``identity-signature/1`` dict (JSON-serialisable)."""
    np = _load_numpy() if use_numpy is None or use_numpy else None
    stats = (_stats_numpy(np, raw, w, h) if np is not None
             else _stats_pure(raw, w, h))
    subj = stats["subject"]
    out = {
        "schema": SIGNATURE_SCHEMA,
        "width": int(w), "height": int(h),
        "palette_hist": [round(x, 6) for x in stats["palette_hist"]],
        "hue_hist": [round(x, 6) for x in stats["hue_hist"]],
        "hue_sat_frac": round(stats["hue_sat_frac"], 4),
        "edge_density": round(stats["edge_density"], 5),
        "line_density": round(stats["line_density"], 5),
        "subject": {k: round(float(v), 5) for k, v in subj.items()},
    }
    if source:
        out["source"] = str(source)
    return out


def _signature_from_path(path, *, options: dict | None = None,
                         ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe",
                         t: float | None = None) -> dict:
    opts = _options(options)
    probe = _probe_media(path, ffprobe=ffprobe)
    src_w, src_h = probe.get("width") or 0, probe.get("height") or 0
    if not src_w or not src_h:
        raise IdentityGateSkip("media_dimensions_missing")
    w, h = _vision_work_geometry(src_w, src_h, opts.get("work_width", DEFAULT_WORK_WIDTH))
    raw = _decode_rgb_frame(path, w, h, t=t, ffmpeg=ffmpeg)
    return signature_from_rgb(raw, w, h, use_numpy=opts.get("use_numpy"),
                              source=str(path))


def build_anchor_signature(anchor, *, options: dict | None = None,
                           ffmpeg: str = "ffmpeg",
                           ffprobe: str = "ffprobe") -> dict:
    """Build the canonical ``anchor_signature`` for a cast entry.

    ``anchor`` is an image path (anchor sheet PNG/JPEG) or a cast-manifest
    entry dict with ``anchor_path``.  Only the anchor sheet itself is
    measured (not a generated cut).
    """
    if isinstance(anchor, dict):
        path = anchor.get("anchor_path")
        if not path and anchor.get("anchor"):
            path = anchor.get("anchor")
        if not path:
            raise ValueError("cast entry needs anchor_path")
    else:
        path = anchor
    if not path:
        raise ValueError("build_anchor_signature needs an anchor path")
    sig = _signature_from_path(path, options=options, ffmpeg=ffmpeg,
                               ffprobe=ffprobe)
    sig["cast_id"] = (anchor.get("cast_id") if isinstance(anchor, dict) else None)
    return sig


# ---------------------------------------------------------------------
# signature comparison (pure functions)
# ---------------------------------------------------------------------

def _cosine(a: list, b: list) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na <= 0 or nb <= 0:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))


def _ratio(a, b) -> float | None:
    if a is None or b is None:
        return None
    a = float(a)
    b = float(b)
    hi = max(a, b, 1e-9)
    return max(0.0, min(1.0, min(a, b) / hi))


def _circular_deg_delta(a, b) -> float | None:
    if a is None or b is None:
        return None
    d = abs(float(a) - float(b)) % 360.0
    return min(d, 360.0 - d)


def compare_signatures(a: dict, b: dict) -> dict:
    """Compare two ``identity-signature/1`` dicts -> component metrics.

    Every component is a transparent 0..1 similarity or a raw shift:
    ``palette_similarity`` (RGB histogram cosine), ``hue_similarity`` (hue
    histogram cosine), ``style_similarity`` (min of edge & line-density
    ratios), ``skin_tone_shift_deg`` / ``skin_luma_shift`` (dominant skin
    tone), ``skin_coverage_ratio`` (character add/replace proxy) and
    ``dark_coverage_ratio`` (hair/outfit mass proxy).
    """
    sa = a.get("subject") or {}
    sb = b.get("subject") or {}
    palette = _cosine(a.get("palette_hist") or [], b.get("palette_hist") or [])
    hue = _cosine(a.get("hue_hist") or [], b.get("hue_hist") or [])
    edge_ratio = _ratio(a.get("edge_density"), b.get("edge_density"))
    line_ratio = _ratio(a.get("line_density"), b.get("line_density"))
    style_parts = [x for x in (edge_ratio, line_ratio) if x is not None]
    style = min(style_parts) if style_parts else 0.0
    out = {
        "palette_similarity": round(palette, 4),
        "hue_similarity": round(hue, 4),
        "edge_density_ratio": _round3(edge_ratio),
        "line_density_ratio": _round3(line_ratio),
        "style_similarity": round(style, 4),
        "edge_density": [round(float(a.get("edge_density") or 0.0), 5),
                         round(float(b.get("edge_density") or 0.0), 5)],
        "line_density": [round(float(a.get("line_density") or 0.0), 5),
                         round(float(b.get("line_density") or 0.0), 5)],
        "skin_coverage_ratio": _round3(_ratio(sa.get("skin_frac"), sb.get("skin_frac"))),
        "dark_coverage_ratio": _round3(_ratio(sa.get("dark_frac"), sb.get("dark_frac"))),
        "skin_frac": [round(float(sa.get("skin_frac") or 0.0), 4),
                      round(float(sb.get("skin_frac") or 0.0), 4)],
    }
    hue_delta = _circular_deg_delta(sa.get("skin_hue"), sb.get("skin_hue"))
    out["skin_tone_shift_deg"] = _round3(hue_delta)
    if "skin_luma" in sa and "skin_luma" in sb:
        out["skin_luma_shift"] = round(abs(float(sa["skin_luma"]) - float(sb["skin_luma"])), 2)
    else:
        out["skin_luma_shift"] = None
    if "skin_sat" in sa and "skin_sat" in sb:
        out["skin_sat_shift"] = round(abs(float(sa["skin_sat"]) - float(sb["skin_sat"])), 4)
    else:
        out["skin_sat_shift"] = None
    return out


def _worst(nums):
    nums = [n for n in nums if n is not None]
    return min(nums) if nums else None


def _worst_max(nums):
    nums = [n for n in nums if n is not None]
    return max(nums) if nums else None


# ---------------------------------------------------------------------
# cast manifest (cast-manifest/1)
# ---------------------------------------------------------------------

def _manifest_dir(manifest) -> Path | None:
    if isinstance(manifest, (str, Path)):
        return Path(str(manifest)).resolve().parent
    if isinstance(manifest, dict) and manifest.get("_dir"):
        return Path(manifest["_dir"])
    return None


def _abs_anchor(path, base_dir: Path | None) -> str | None:
    if not path or not isinstance(path, str):
        return None
    p = Path(path)
    if not p.is_absolute() and base_dir is not None:
        p = (base_dir / p)
    return str(p)


def normalize_manifest(manifest) -> dict:
    """Load/normalise a ``cast-manifest/1`` (dict or JSON path).

    Returns ``{"schema": "cast-manifest/1", "cast": [entries...], "_dir": ...,
    "source": ...}``.  Each entry keeps its fields and gets a resolved
    ``anchor_path`` (relative paths are resolved from the manifest file's
    directory).  Malformed entries raise ``ValueError``.
    """
    base_dir = None
    source = None
    data = manifest
    if isinstance(manifest, (str, Path)):
        p = Path(str(manifest))
        if not p.is_file():
            raise ValueError(f"manifest not found: {manifest}")
        source = str(p)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ValueError(f"manifest is not valid JSON: {exc}") from exc
        base_dir = p.resolve().parent
    if not isinstance(data, dict):
        raise ValueError("cast manifest must be a JSON object (cast-manifest/1)")
    raw_cast = data.get("cast", data.get("casts", data.get("members")))
    if not isinstance(raw_cast, list) or not raw_cast:
        raise ValueError("cast manifest needs a non-empty 'cast' list")
    if isinstance(manifest, dict) and manifest.get("_dir"):
        base_dir = Path(manifest["_dir"])
    cast = []
    seen = set()
    for i, item in enumerate(raw_cast):
        if not isinstance(item, dict):
            raise ValueError(f"cast[{i}] must be an object")
        cid = item.get("cast_id") or item.get("id")
        if not isinstance(cid, str) or not cid.strip():
            raise ValueError(f"cast[{i}] needs a non-empty cast_id")
        cid = cid.strip()
        if cid in seen:
            raise ValueError(f"duplicate cast_id: {cid}")
        seen.add(cid)
        entry = dict(item)
        entry["cast_id"] = cid
        anchor_path = item.get("anchor_path") or item.get("anchor")
        if anchor_path:
            entry["anchor_path"] = _abs_anchor(str(anchor_path), base_dir)
        cast.append(entry)
    out = {
        "schema": MANIFEST_SCHEMA,
        "cast": cast,
        "_dir": str(base_dir) if base_dir else None,
    }
    if source:
        out["source"] = source
    return out


def load_manifest(manifest) -> dict:
    """Alias of ``normalize_manifest`` (reads a manifest path or dict)."""
    return normalize_manifest(manifest)


def _cast_by_id(manifest: dict) -> dict:
    return {c["cast_id"]: c for c in manifest.get("cast") or []}


# ---------------------------------------------------------------------
# seed provenance (overlap chain)
# ---------------------------------------------------------------------

_OVERLAP_KINDS = ("overlap", "overlap_seed", "overlap-frame", "overlap_frame")
_ANCHOR_KINDS = ("still", "anchor", "cast", "cast_id", "cast-anchor",
                 "cast_anchor", "anchor_cast")
_REUSED_KINDS = ("reused", "reuse", "pilot", "external")


def _seed_kind_of_value(value) -> str | None:
    if isinstance(value, (list, tuple)) and value:
        return _seed_kind_of_value(value[0])
    if isinstance(value, dict):
        for key in ("kind", "type", "seed_kind", "seed_type", "source"):
            if value.get(key):
                return _seed_kind_of_value(value[key])
        return None
    if not isinstance(value, str):
        return None
    s = value.strip().lower()
    if not s:
        return None
    head = s.split(":", 1)[0].split("/", 1)[0].strip()
    if head in _OVERLAP_KINDS:
        return "overlap"
    if head in _ANCHOR_KINDS:
        return "anchor"
    if head in _REUSED_KINDS:
        return "reused"
    if "overlap" in head:
        return "overlap"
    if head in ("prev_end", "prev_end_frame", "prev"):
        return "overlap"
    return "other"


def seed_kind(cut: dict) -> str | None:
    """Provenance of a cut's I2V seed: ``overlap`` | ``anchor`` | ``reused``
    | ``other`` | ``None`` (no seed declared).

    Reads ``seed_source`` (``"overlap:c01@f106"`` / ``"still:c04"`` /
    ``"anchor:lead_v5.png"``), ``seed`` (``["overlap", "c01"]``),
    ``seed_type`` / ``seed_kind`` / ``seed_from`` and the explicit boolean
    ``seed_overlap`` / ``overlap_seed`` / ``overlap_from``.
    """
    if not isinstance(cut, dict):
        return None
    for key in ("seed_source", "seed_type", "seed_kind", "seed_from",
                "seed_anchor", "seed"):
        if cut.get(key) not in (None, "", []):
            kind = _seed_kind_of_value(cut.get(key))
            if kind:
                return kind
    for key in ("seed_overlap", "overlap_seed", "is_overlap_seed"):
        if _truthy(cut.get(key)):
            return "overlap"
    if cut.get("overlap_from"):
        return "overlap"
    if cut.get("cast_seed") or cut.get("seed_cast_id"):
        return "anchor"
    return None


def _as_cut_list(cuts) -> list:
    if isinstance(cuts, (str, Path)):
        p = Path(str(cuts))
        if not p.is_file():
            raise ValueError(f"cuts file not found: {cuts}")
        data = json.loads(p.read_text(encoding="utf-8"))
        return _as_cut_list(data)
    if isinstance(cuts, dict):
        for key in ("cuts", "cards", "cut_plan", "clips", "shots"):
            if isinstance(cuts.get(key), list):
                return cuts[key]
        raise ValueError("cuts dict needs a list under cuts/cards/cut_plan")
    if isinstance(cuts, (list, tuple)):
        return list(cuts)
    raise TypeError("cuts must be a list of cut dicts, a dict, or a JSON path")


def _cut_label(cut: dict, idx: int) -> str:
    for key in ("id", "cut_id", "clip_id", "shot_id"):
        if cut.get(key) not in (None, ""):
            return str(cut[key])
    return f"index_{idx}"


# ---------------------------------------------------------------------
# gate 1a — overlap chain depth
# ---------------------------------------------------------------------

def _gate_result(mode: str, errors: list, *, checks: dict | None = None,
                 metrics: dict | None = None, fix: str | None = None,
                 extra: dict | None = None) -> dict:
    passed = not errors
    out: dict = {
        "schema": SCHEMA,
        "tool": TOOL,
        "mode": mode,
        "passed": passed,
        "verdict": STATUS_PASS if passed else STATUS_FAIL,
        "counts": {"errors": len(errors), "warnings": 0},
    }
    if checks is not None:
        out["checks"] = checks
    if errors:
        out["errors"] = errors
    if metrics is not None:
        out["metrics"] = metrics
    out["fix"] = fix if not passed else None
    if extra:
        out.update(extra)
    out["limit"] = _LIMIT
    return out


def check_overlap_chain_depth(cuts, max_chain: int = DEFAULT_MAX_CHAIN,
                              options: dict | None = None) -> dict:
    """Hard gate: > ``max_chain`` consecutive overlap-seeded cuts -> error.

    An overlap seed (``overlap:<prev>``) starts from the previous cut's
    frame at ``cut_out - overlap_s``; each link compounds any identity/style
    drift.  The chain must reset to a canonical cast anchor (``still:`` /
    ``anchor:`` / ``cast_id``) at least every ``max_chain`` (default 2)
    overlap cuts.  Every cut beyond the limit emits a hard **error**
    (``overlap_chain_too_deep``).
    """
    opts = _options(options)
    if opts.get("max_chain") is not None:
        max_chain = opts["max_chain"]
    max_chain = int(max_chain)
    if max_chain < 1:
        raise ValueError("max_chain must be >= 1")
    cut_list = _as_cut_list(cuts)
    depth = 0
    chain: list[str] = []
    errors: list[dict] = []
    chains: list[dict] = []
    depths: dict[str, int] = {}
    unknown_seeds: list[str] = []
    cur_chain: dict | None = None
    last_anchor_label: str | None = None

    def close_chain():
        nonlocal cur_chain
        if cur_chain is not None and cur_chain.get("overlap_cuts"):
            chains.append(cur_chain)
        cur_chain = None

    for idx, cut in enumerate(cut_list):
        if not isinstance(cut, dict):
            raise TypeError(f"cuts[{idx}] must be a dict")
        label = _cut_label(cut, idx)
        kind = seed_kind(cut)
        if kind == "overlap":
            depth += 1
            chain.append(label)
            depths[label] = depth
            if cur_chain is None:
                cur_chain = {"anchor_cut": last_anchor_label,
                             "start_index": idx, "overlap_cuts": [],
                             "max_depth": 0}
            cur_chain["overlap_cuts"].append(label)
            cur_chain["end_index"] = idx
            cur_chain["max_depth"] = max(cur_chain["max_depth"], depth)
            if depth > max_chain:
                errors.append({
                    "rule": "overlap_chain_too_deep",
                    "severity": "error",
                    "cut_id": label,
                    "card_index": idx,
                    "chain_depth": depth,
                    "max_chain": max_chain,
                    "chain": list(chain),
                    "detail": (
                        f"cut {label} is overlap seed #{depth} in a row "
                        f"({ ' -> '.join(chain) }) — more than max_chain="
                        f"{max_chain} consecutive overlap seeds without "
                        "resetting to a canonical cast_id anchor"),
                    "fix": _FIX_OVERLAP,
                })
        elif kind == "anchor":
            close_chain()
            depth = 0
            chain = []
            last_anchor_label = label
        elif kind == "reused":
            unknown_seeds.append(label)
            close_chain()
            depth = 0
            chain = []
            last_anchor_label = None
        else:
            if kind == "other":
                unknown_seeds.append(label)
            close_chain()
            depth = 0
            chain = []
            last_anchor_label = None
    close_chain()

    max_seen = max(depths.values()) if depths else 0
    metrics = {
        "max_chain": max_chain,
        "cuts_checked": len(cut_list),
        "overlap_seed_cuts": sum(1 for d in depths.values() if d >= 1),
        "max_chain_depth_seen": max_seen,
        "chains": chains,
        "cut_depths": depths,
        "unknown_or_reused_seed_cuts": unknown_seeds,
        "thresholds": {"max_chain": max_chain},
    }
    checks = {"overlap_chain_depth": STATUS_PASS if not errors else STATUS_FAIL}
    return _gate_result("overlap_chain", errors, checks=checks,
                        metrics=metrics, fix=_FIX_OVERLAP if errors else None)


# ---------------------------------------------------------------------
# gate 1b — cast_id registration
# ---------------------------------------------------------------------

_CAST_ID_LIST_KEYS = ("cast_ids", "character_ids", "character_cast_ids",
                      "characters", "casts", "cast")
_CHAR_TEXT_KEYS = ("char", "character", "character_desc", "character_sheet",
                   "characters_text", "cast_text")


def cut_cast_ids(cut: dict) -> list[str]:
    """Declared cast ids on one cut (list of strings, possibly empty).

    Reads ``cast_id`` / ``cast_ids`` / ``character_ids`` / ``characters``
    (strings or ``{"cast_id": ...}`` dicts) / ``cast``.  ``characters`` as
    a list of prose descriptions (no cast_id) returns ``[]`` so the caller
    can flag ``missing_cast_id``.
    """
    if not isinstance(cut, dict):
        return []
    ids: list[str] = []

    def add(v):
        if v is None:
            return
        if isinstance(v, str):
            s = v.strip()
            if s:
                ids.append(s)
        elif isinstance(v, dict):
            for key in ("cast_id", "id", "castId"):
                if v.get(key) not in (None, ""):
                    add(v[key])
                    return
        elif isinstance(v, (list, tuple)):
            for item in v:
                add(item)

    if cut.get("cast_id") not in (None, "", []):
        add(cut.get("cast_id"))
    for key in ("cast_ids", "character_ids", "character_cast_ids", "cast"):
        if key in cut and isinstance(cut.get(key), (list, tuple, str)):
            add(cut.get(key))
    if isinstance(cut.get("characters"), list):
        for item in cut["characters"]:
            if isinstance(item, dict):
                add(item)
            elif isinstance(item, str):
                # a plain name/description string is not a registered id
                # unless it looks like an id token (cast_1 / cast1)
                tok = item.strip()
                if tok.lower().startswith("cast") and len(tok) <= 24 \
                        and " " not in tok:
                    add(tok)
    # de-dup, keep order
    out: list[str] = []
    for cid in ids:
        if cid not in out:
            out.append(cid)
    return out


def _cut_has_character(cut: dict) -> bool:
    if not isinstance(cut, dict):
        return False
    if _truthy(cut.get("has_character")) or _truthy(cut.get("character_present")):
        return True
    if _truthy(cut.get("no_character")) or _truthy(cut.get("environment_only")):
        return False
    for key in ("cast_id", "cast_ids", "character_ids", "character_cast_ids"):
        if cut.get(key) not in (None, "", []):
            return True
    for key in ("characters", "cast"):
        val = cut.get(key)
        if isinstance(val, list) and val:
            return True
        if isinstance(val, str) and val.strip():
            return True
    for key in _CHAR_TEXT_KEYS:
        val = cut.get(key)
        if isinstance(val, str) and val.strip():
            return True
    return False


def check_cast_id_registration(cuts, manifest,
                               options: dict | None = None) -> dict:
    """Hard gate: every character-bearing cut declares a registered cast_id.

    ``manifest`` is a ``cast-manifest/1`` dict or JSON path.  Hard errors:
    ``missing_cast_id`` (the cut has a character but no cast_id) and
    ``unregistered_cast_id`` (the id is not in the manifest).
    """
    _options(options)
    cut_list = _as_cut_list(cuts)
    man = normalize_manifest(manifest)
    registered = _cast_by_id(man)
    errors: list[dict] = []
    missing: list[str] = []
    unregistered: list[str] = []
    with_id = 0
    no_char = 0

    for idx, cut in enumerate(cut_list):
        if not isinstance(cut, dict):
            raise TypeError(f"cuts[{idx}] must be a dict")
        label = _cut_label(cut, idx)
        ids = cut_cast_ids(cut)
        has_char = _cut_has_character(cut)
        if not ids:
            if has_char:
                missing.append(label)
                errors.append({
                    "rule": "missing_cast_id",
                    "severity": "error",
                    "cut_id": label,
                    "card_index": idx,
                    "detail": (
                        f"cut {label} has a character but no cast_id — "
                        "characters must be registered against the canonical "
                        "cast manifest (cast_1..cast_N), not described in "
                        "prose only"),
                    "fix": _FIX_MISSING_CAST,
                })
            else:
                no_char += 1
            continue
        with_id += 1
        bad = [cid for cid in ids if cid not in registered]
        if bad:
            unregistered.append(label)
            errors.append({
                "rule": "unregistered_cast_id",
                "severity": "error",
                "cut_id": label,
                "card_index": idx,
                "cast_ids": bad,
                "detail": (
                    f"cut {label} declares cast_id {bad} not registered in "
                    f"the cast manifest (registered: {sorted(registered)})"),
                "fix": _FIX_UNREGISTERED_CAST,
            })

    metrics = {
        "cuts_checked": len(cut_list),
        "cuts_with_cast_id": with_id,
        "cuts_without_character": no_char,
        "missing_cast_id_cuts": missing,
        "unregistered_cast_id_cuts": unregistered,
        "registered_cast_ids": sorted(registered),
        "manifest_schema": man.get("schema"),
    }
    checks = {"cast_id_registration": STATUS_PASS if not errors else STATUS_FAIL}
    return _gate_result("cast_registration", errors, checks=checks,
                        metrics=metrics,
                        fix=(_FIX_MISSING_CAST if missing else
                             _FIX_UNREGISTERED_CAST if unregistered else None))


# ---------------------------------------------------------------------
# gate 1c — anchor ↔ cut identity comparison
# ---------------------------------------------------------------------

def _thresholds(options: dict) -> dict:
    return {
        "min_palette_similarity": float(options.get(
            "min_palette_similarity", DEFAULT_MIN_PALETTE_SIMILARITY)),
        "min_hue_similarity": float(options.get(
            "min_hue_similarity", DEFAULT_MIN_HUE_SIMILARITY)),
        "min_style_similarity": float(options.get(
            "min_style_similarity", DEFAULT_MIN_STYLE_SIMILARITY)),
        "max_skin_tone_shift_deg": float(options.get(
            "max_skin_tone_shift_deg", DEFAULT_MAX_SKIN_TONE_SHIFT_DEG)),
        "min_skin_coverage_ratio": float(options.get(
            "min_skin_coverage_ratio", DEFAULT_MIN_SKIN_COVERAGE_RATIO)),
        "min_internal_palette_similarity": float(options.get(
            "min_internal_palette_similarity",
            DEFAULT_MIN_INTERNAL_PALETTE_SIMILARITY)),
        "min_internal_style_similarity": float(options.get(
            "min_internal_style_similarity",
            DEFAULT_MIN_INTERNAL_STYLE_SIMILARITY)),
        "min_internal_skin_coverage_ratio": float(options.get(
            "min_internal_skin_coverage_ratio",
            DEFAULT_MIN_INTERNAL_SKIN_COVERAGE_RATIO)),
        "max_internal_skin_luma_shift": float(options.get(
            "max_internal_skin_luma_shift",
            DEFAULT_MAX_INTERNAL_SKIN_LUMA_SHIFT)),
        "max_internal_skin_tone_shift_deg": float(options.get(
            "max_internal_skin_tone_shift_deg",
            DEFAULT_MAX_INTERNAL_SKIN_TONE_SHIFT_DEG)),
    }


def _sample_times(probe: dict, options: dict) -> list[float]:
    duration = _float(probe.get("duration_s"))
    if duration is None or duration <= 0:
        return [0.0]
    in_s = _float(options.get("in_s")) or 0.0
    out_s = _float(options.get("out_s"))
    in_s = _clamp(in_s, 0.0, max(0.0, duration - 0.02))
    if out_s is None:
        out_s = duration
    out_s = _clamp(out_s, min(duration, in_s + 0.02), duration)
    times = options.get("times")
    if isinstance(times, (list, tuple)) and times:
        vals = [round(_clamp(float(t), 0.0, max(0.0, duration - 0.02)), 3)
                for t in times if _float(t) is not None]
        if vals:
            return vals
    tail_frac = float(options.get("sample_tail_frac", DEFAULT_SAMPLE_TAIL_FRAC))
    span = out_s - in_s
    mid = in_s + span / 2.0
    tail = in_s + tail_frac * span
    vals = []
    for t in (in_s, mid, tail):
        t = round(_clamp(t, 0.0, max(0.0, duration - 0.02)), 3)
        if t not in vals:
            vals.append(t)
    return vals


def _internal_drift(sigs: list[dict]) -> dict | None:
    if len(sigs) < 2:
        return None
    pal = []
    style = []
    luma = []
    hue = []
    cover = []
    dark_cover = []
    for i in range(len(sigs)):
        for j in range(i + 1, len(sigs)):
            m = compare_signatures(sigs[i], sigs[j])
            pal.append(m["palette_similarity"])
            style.append(m["style_similarity"])
            if m["skin_luma_shift"] is not None:
                luma.append(m["skin_luma_shift"])
            if m["skin_tone_shift_deg"] is not None:
                hue.append(m["skin_tone_shift_deg"])
            if m["skin_coverage_ratio"] is not None:
                cover.append(m["skin_coverage_ratio"])
            if m["dark_coverage_ratio"] is not None:
                dark_cover.append(m["dark_coverage_ratio"])
    return {
        "pairs": len(pal),
        "palette_similarity": round(_worst(pal) or 0.0, 4),
        "style_similarity": round(_worst(style) or 0.0, 4),
        "skin_luma_shift": _round3(_worst_max(luma)),
        "skin_tone_shift_deg": _round3(_worst_max(hue)),
        "skin_coverage_ratio": _round3(_worst(cover)),
        "dark_coverage_ratio": _round3(_worst(dark_cover)),
    }


def _resolve_anchor(entry: dict, options: dict, ffmpeg: str,
                    ffprobe: str) -> dict:
    sig = entry.get("anchor_signature")
    if isinstance(sig, dict) and sig.get("palette_hist") \
            and sig.get("hue_hist"):
        out = dict(sig)
        out.setdefault("schema", SIGNATURE_SCHEMA)
        return out
    anchor_path = entry.get("anchor_path")
    if not anchor_path:
        raise IdentityGateSkip("anchor_path_missing")
    return build_anchor_signature(entry, options=options, ffmpeg=ffmpeg,
                                  ffprobe=ffprobe)


def compare_cut_identity(cut_image_or_clip, cast_id: str, manifest, *,
                         options: dict | None = None,
                         ffmpeg: str = "ffmpeg",
                         ffprobe: str = "ffprobe") -> dict:
    """Hard gate: compare a cut image/clip against its canonical cast anchor.

    ``cut_image_or_clip`` — a still (PNG/JPG) or a clip (MP4).  A clip is
    sampled at ``in_s`` / mid / tail (``options['in_s']``, ``out_s``,
    ``times``); ``in_s`` is the post-preroll start of the effective beat.

    Returns ``identity-gate/1`` (``passed``, ``verdict``, ``errors[]`` with
    ``identity_drift_blocked`` / ``style_drift_blocked``, ``metrics`` with
    every measured score, ``fix``).  Thresholds are tunable via options
    (see ``_thresholds``).
    """
    opts = _options(options)
    cut = str(cut_image_or_clip or "")
    if not cut.strip():
        raise ValueError("compare_cut_identity needs a cut image or clip path")
    errors: list[dict] = []
    metrics: dict = {"thresholds": _thresholds(opts)}
    checks = {"identity_drift": STATUS_PASS, "style_drift": STATUS_PASS}
    if not str(cast_id or "").strip():
        raise ValueError("compare_cut_identity needs a cast_id")

    # manifest -> entry
    try:
        man = normalize_manifest(manifest)
    except ValueError as exc:
        errors.append({
            "rule": "invalid_cast_manifest", "severity": "error",
            "detail": str(exc), "fix": _FIX_UNREGISTERED_CAST})
        return _gate_result("compare_identity", errors, checks=checks,
                            metrics=metrics, fix=_FIX_UNREGISTERED_CAST,
                            extra={"cast_id": cast_id, "cut": cut})
    entry = _cast_by_id(man).get(str(cast_id).strip())
    if entry is None:
        errors.append({
            "rule": "unregistered_cast_id", "severity": "error",
            "cast_id": cast_id,
            "detail": (f"cast_id {cast_id!r} is not in the cast manifest "
                       f"(registered: {sorted(_cast_by_id(man))})"),
            "fix": _FIX_UNREGISTERED_CAST})
        return _gate_result("compare_identity", errors, checks=checks,
                            metrics=metrics, fix=_FIX_UNREGISTERED_CAST,
                            extra={"cast_id": cast_id, "cut": cut})

    # anchor signature
    try:
        anchor_sig = _resolve_anchor(entry, opts, ffmpeg, ffprobe)
    except IdentityGateSkip as exc:
        errors.append({
            "rule": "anchor_unavailable", "severity": "error",
            "cast_id": cast_id,
            "detail": f"cannot measure cast anchor: {exc}",
            "fix": "provide a readable anchor_path or precomputed anchor_signature for this cast_id"})
        return _gate_result("compare_identity", errors, checks=checks,
                            metrics=metrics, fix=_FIX_UNREGISTERED_CAST,
                            extra={"cast_id": cast_id, "cut": cut})

    # cut samples
    try:
        probe = _probe_media(cut, ffprobe=ffprobe)
    except IdentityGateSkip as exc:
        errors.append({
            "rule": "cut_unreadable", "severity": "error",
            "detail": f"cannot read cut {cut}: {exc}",
            "fix": "check the cut path / file format"})
        return _gate_result("compare_identity", errors, checks=checks,
                            metrics=metrics, fix=None,
                            extra={"cast_id": cast_id, "cut": cut})
    is_clip = probe.get("is_clip")
    if is_clip is None:
        # ffprobe unavailable: treat as image unless times/out_s given
        is_clip = bool(opts.get("times") or opts.get("in_s") or opts.get("out_s"))
    if is_clip:
        times = _sample_times(probe, opts)
    else:
        times = [None]
    try:
        sigs = [_signature_from_path(cut, options=opts, ffmpeg=ffmpeg,
                                     ffprobe=ffprobe, t=t) for t in times]
    except IdentityGateSkip as exc:
        errors.append({
            "rule": "cut_unreadable", "severity": "error",
            "detail": f"cannot decode cut {cut}: {exc}",
            "fix": "check the cut path / file format"})
        return _gate_result("compare_identity", errors, checks=checks,
                            metrics=metrics, fix=None,
                            extra={"cast_id": cast_id, "cut": cut})

    samples = []
    for t, sig in zip(times, sigs):
        m = compare_signatures(anchor_sig, sig)
        m["t"] = t
        samples.append(m)

    def worst(key, mode="min"):
        vals = [s.get(key) for s in samples if s.get(key) is not None]
        if not vals:
            return None
        return min(vals) if mode == "min" else max(vals)

    def median(key):
        vals = sorted(s.get(key) for s in samples if s.get(key) is not None)
        if not vals:
            return None
        mid = len(vals) // 2
        if len(vals) % 2:
            return vals[mid]
        return round((vals[mid - 1] + vals[mid]) / 2.0, 4)

    worst_metrics = {
        "palette_similarity": worst("palette_similarity"),
        "hue_similarity": worst("hue_similarity"),
        "style_similarity": worst("style_similarity"),
        "skin_tone_shift_deg": worst("skin_tone_shift_deg", "max"),
        "skin_luma_shift": worst("skin_luma_shift", "max"),
        "skin_coverage_ratio": worst("skin_coverage_ratio"),
        "dark_coverage_ratio": worst("dark_coverage_ratio"),
        "edge_density_ratio": worst("edge_density_ratio"),
        "line_density_ratio": worst("line_density_ratio"),
    }
    median_metrics = {
        "palette_similarity": median("palette_similarity"),
        "hue_similarity": median("hue_similarity"),
        "style_similarity": median("style_similarity"),
        "skin_tone_shift_deg": median("skin_tone_shift_deg"),
        "skin_luma_shift": median("skin_luma_shift"),
        "skin_coverage_ratio": median("skin_coverage_ratio"),
    }
    internal = _internal_drift(sigs)
    th = metrics["thresholds"]
    anchor_kind = str(entry.get("anchor_kind") or "scene").strip().lower()
    skip_anchor = bool(opts.get("skip_anchor_metrics")) or anchor_kind in (
        "turnaround_sheet", "character_sheet", "turnaround")
    metrics.update({
        "samples": samples,
        "worst": worst_metrics,
        "median": median_metrics,
        "internal_drift": internal,
        "anchor_kind": anchor_kind,
        "anchor_metrics_applied": not skip_anchor,
        "anchor": {
            "cast_id": entry.get("cast_id"),
            "name": entry.get("name"),
            "anchor_path": entry.get("anchor_path"),
            "hair_color_hint": entry.get("hair_color_hint"),
            "eye_color_hint": entry.get("eye_color_hint"),
            "outfit_lock": entry.get("outfit_lock"),
            "style_ref": entry.get("style_ref"),
            "signature_from_precomputed": isinstance(
                entry.get("anchor_signature"), dict)
            and bool(entry["anchor_signature"].get("palette_hist")),
        },
        "sample_times_s": times,
        "is_clip": bool(is_clip),
    })

    # ---- threshold evaluation (fail-closed) ----
    w = worst_metrics
    if skip_anchor:
        checks["anchor_comparison"] = "skipped"
    else:
        checks["anchor_comparison"] = STATUS_PASS
        if w["palette_similarity"] is not None \
                and w["palette_similarity"] < th["min_palette_similarity"]:
            errors.append({
                "rule": "identity_drift_blocked", "severity": "error",
                "basis": "anchor_palette", "value": w["palette_similarity"],
                "threshold": th["min_palette_similarity"],
                "detail": (
                    f"palette_similarity {w['palette_similarity']:.3f} < "
                    f"{th['min_palette_similarity']:.3f} vs cast {cast_id} anchor "
                    f"({entry.get('name') or entry.get('anchor_path')})"),
                "fix": _FIX_IDENTITY})
        if th["min_hue_similarity"] > 0 and w["hue_similarity"] is not None \
                and w["hue_similarity"] < th["min_hue_similarity"]:
            errors.append({
                "rule": "identity_drift_blocked", "severity": "error",
                "basis": "anchor_hue", "value": w["hue_similarity"],
                "threshold": th["min_hue_similarity"],
                "detail": (
                    f"hue_similarity {w['hue_similarity']:.3f} < "
                    f"{th['min_hue_similarity']:.3f} vs cast {cast_id} anchor"),
                "fix": _FIX_IDENTITY})
        if w["skin_tone_shift_deg"] is not None \
                and w["skin_tone_shift_deg"] > th["max_skin_tone_shift_deg"]:
            errors.append({
                "rule": "identity_drift_blocked", "severity": "error",
                "basis": "anchor_skin_tone", "value": w["skin_tone_shift_deg"],
                "threshold": th["max_skin_tone_shift_deg"],
                "detail": (
                    f"skin_tone_shift_deg {w['skin_tone_shift_deg']:.1f} > "
                    f"{th['max_skin_tone_shift_deg']:.1f} vs cast {cast_id} anchor"),
                "fix": _FIX_IDENTITY})
        if w["skin_coverage_ratio"] is not None \
                and w["skin_coverage_ratio"] < th["min_skin_coverage_ratio"]:
            errors.append({
                "rule": "identity_drift_blocked", "severity": "error",
                "basis": "anchor_skin_coverage", "value": w["skin_coverage_ratio"],
                "threshold": th["min_skin_coverage_ratio"],
                "detail": (
                    f"skin_coverage_ratio {w['skin_coverage_ratio']:.3f} < "
                    f"{th['min_skin_coverage_ratio']:.3f} vs cast {cast_id} anchor "
                    "(character-count / replacement proxy)"),
                "fix": _FIX_IDENTITY})
        style_median = median_metrics["style_similarity"]
        if style_median is not None \
                and style_median < th["min_style_similarity"]:
            errors.append({
                "rule": "style_drift_blocked", "severity": "error",
                "basis": "anchor_style", "value": style_median,
                "threshold": th["min_style_similarity"],
                "detail": (
                    f"style_similarity (median) {style_median:.3f} < "
                    f"{th['min_style_similarity']:.3f} (edge/line density ratio "
                    f"vs cast {cast_id} anchor)"),
                "fix": _FIX_STYLE})
        if errors:
            checks["anchor_comparison"] = STATUS_FAIL

    if internal is not None:
        if internal["palette_similarity"] < th["min_internal_palette_similarity"]:
            errors.append({
                "rule": "identity_drift_blocked", "severity": "error",
                "basis": "internal_palette",
                "value": internal["palette_similarity"],
                "threshold": th["min_internal_palette_similarity"],
                "detail": (
                    f"internal_palette_similarity {internal['palette_similarity']:.3f} "
                    f"< {th['min_internal_palette_similarity']:.3f} — the cut "
                    "changes palette/identity between its own start and tail "
                    "frames"),
                "fix": _FIX_IDENTITY})
        if internal["style_similarity"] < th["min_internal_style_similarity"]:
            errors.append({
                "rule": "style_drift_blocked", "severity": "error",
                "basis": "internal_style",
                "value": internal["style_similarity"],
                "threshold": th["min_internal_style_similarity"],
                "detail": (
                    f"internal_style_similarity {internal['style_similarity']:.3f} "
                    f"< {th['min_internal_style_similarity']:.3f} — the art "
                    "style changes inside the clip (start vs tail)"),
                "fix": _FIX_STYLE})
        if internal["skin_luma_shift"] is not None \
                and internal["skin_luma_shift"] > th["max_internal_skin_luma_shift"]:
            errors.append({
                "rule": "identity_drift_blocked", "severity": "error",
                "basis": "internal_skin_luma",
                "value": internal["skin_luma_shift"],
                "threshold": th["max_internal_skin_luma_shift"],
                "detail": (
                    f"internal_skin_luma_shift {internal['skin_luma_shift']:.1f} "
                    f"> {th['max_internal_skin_luma_shift']:.1f} — dominant "
                    "skin tone shifts inside the clip (character morph proxy)"),
                "fix": _FIX_IDENTITY})
        if internal["skin_tone_shift_deg"] is not None \
                and internal["skin_tone_shift_deg"] > th["max_internal_skin_tone_shift_deg"]:
            errors.append({
                "rule": "identity_drift_blocked", "severity": "error",
                "basis": "internal_skin_hue",
                "value": internal["skin_tone_shift_deg"],
                "threshold": th["max_internal_skin_tone_shift_deg"],
                "detail": (
                    f"internal_skin_tone_shift_deg "
                    f"{internal['skin_tone_shift_deg']:.1f} > "
                    f"{th['max_internal_skin_tone_shift_deg']:.1f}"),
                "fix": _FIX_IDENTITY})
        if internal["skin_coverage_ratio"] is not None \
                and internal["skin_coverage_ratio"] < th["min_internal_skin_coverage_ratio"]:
            errors.append({
                "rule": "identity_drift_blocked", "severity": "error",
                "basis": "internal_skin_coverage",
                "value": internal["skin_coverage_ratio"],
                "threshold": th["min_internal_skin_coverage_ratio"],
                "detail": (
                    f"internal_skin_coverage_ratio "
                    f"{internal['skin_coverage_ratio']:.3f} < "
                    f"{th['min_internal_skin_coverage_ratio']:.3f} — skin "
                    "coverage collapses inside the clip (character add/replace proxy)"),
                "fix": _FIX_IDENTITY})

    for e in errors:
        if e["rule"] == "identity_drift_blocked":
            checks["identity_drift"] = STATUS_FAIL
        elif e["rule"] == "style_drift_blocked":
            checks["style_drift"] = STATUS_FAIL

    return _gate_result(
        "compare_identity", errors, checks=checks, metrics=metrics,
        fix=(_FIX_STYLE if any(e["rule"] == "style_drift_blocked" for e in errors)
             else _FIX_IDENTITY if errors else None),
        extra={"cast_id": cast_id, "cut": cut,
               "name": entry.get("name")})


# ---------------------------------------------------------------------
# combined gate (MCP tool entry point)
# ---------------------------------------------------------------------

def check_identity_gate(cuts=None, manifest=None, clip=None, cast_id=None, *,
                        options: dict | None = None,
                        max_chain: int | None = None,
                        ffmpeg: str = "ffmpeg",
                        ffprobe: str = "ffprobe") -> dict:
    """Combined #0.1 CHARACTER_ID_LOCK gate.

    * ``clip`` + ``cast_id`` (+ ``manifest``) -> ``compare_cut_identity``
    * ``cuts`` -> ``check_overlap_chain_depth`` (+ ``check_cast_id_registration``
      when a manifest is supplied); both must pass (fail-closed, errors merge)
    * ``manifest`` alone -> manifest validity report
    """
    opts = _options(options)
    if clip is not None and str(clip).strip():
        if not cast_id:
            raise ValueError("identity gate with clip needs cast_id")
        if manifest is None:
            raise ValueError("identity gate with clip needs manifest")
        return compare_cut_identity(clip, cast_id, manifest, options=opts,
                                    ffmpeg=ffmpeg, ffprobe=ffprobe)
    if cuts is not None:
        mc = max_chain if max_chain is not None else opts.get(
            "max_chain", DEFAULT_MAX_CHAIN)
        chain_res = check_overlap_chain_depth(cuts, max_chain=mc, options=opts)
        if manifest is None:
            return chain_res
        reg_res = check_cast_id_registration(cuts, manifest, options=opts)
        errors = (chain_res.get("errors") or []) + (reg_res.get("errors") or [])
        checks = {}
        checks.update(chain_res.get("checks") or {})
        checks.update(reg_res.get("checks") or {})
        metrics = {
            "overlap_chain": chain_res.get("metrics"),
            "cast_registration": reg_res.get("metrics"),
        }
        fix = chain_res.get("fix") or reg_res.get("fix")
        return _gate_result("plan", errors, checks=checks, metrics=metrics,
                            fix=fix,
                            extra={"counts": {"errors": len(errors),
                                              "warnings": 0}})
    if manifest is not None:
        try:
            man = normalize_manifest(manifest)
        except ValueError as exc:
            errors = [{"rule": "invalid_cast_manifest", "severity": "error",
                       "detail": str(exc), "fix": _FIX_UNREGISTERED_CAST}]
            return _gate_result("manifest", errors, fix=_FIX_UNREGISTERED_CAST)
        errors = []
        for entry in man["cast"]:
            if not entry.get("anchor_path") and not entry.get("anchor_signature"):
                errors.append({
                    "rule": "cast_anchor_missing", "severity": "error",
                    "cast_id": entry["cast_id"],
                    "detail": (f"cast {entry['cast_id']} has neither anchor_path "
                               "nor anchor_signature"),
                    "fix": "add anchor_path (canonical reference image) to the cast entry",
                })
        metrics = {"cast_count": len(man["cast"]),
                   "cast_ids": [c["cast_id"] for c in man["cast"]],
                   "with_anchor": sum(1 for c in man["cast"]
                                      if c.get("anchor_path") or c.get("anchor_signature")),
                   "with_precomputed_signature": sum(
                       1 for c in man["cast"]
                       if isinstance(c.get("anchor_signature"), dict))}
        return _gate_result("manifest", errors, checks={"manifest":
                            STATUS_PASS if not errors else STATUS_FAIL},
                            metrics=metrics)
    raise ValueError("identity gate needs cuts, or clip+cast_id+manifest, or manifest")


# ---------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------

def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="#0.1 CHARACTER_ID_LOCK identity gate (0 paid calls)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sign = sub.add_parser("sign", help="anchor image -> identity-signature/1")
    p_sign.add_argument("--image", required=True)
    p_sign.add_argument("--work-width", type=int, default=DEFAULT_WORK_WIDTH)

    p_chain = sub.add_parser("chain", help="overlap chain depth gate")
    p_chain.add_argument("--cuts", required=True)
    p_chain.add_argument("--max-chain", type=int, default=DEFAULT_MAX_CHAIN)

    p_man = sub.add_parser("manifest", help="cast_id registration gate")
    p_man.add_argument("--manifest", required=True)
    p_man.add_argument("--cuts")
    p_man.add_argument("--max-chain", type=int, default=DEFAULT_MAX_CHAIN)

    p_cmp = sub.add_parser("compare", help="cut vs cast anchor comparison")
    p_cmp.add_argument("--clip", required=True)
    p_cmp.add_argument("--cast-id", required=True)
    p_cmp.add_argument("--manifest", required=True)
    p_cmp.add_argument("--in-s", type=float, default=None)
    p_cmp.add_argument("--out-s", type=float, default=None)
    p_cmp.add_argument("--times", default=None,
                       help="comma separated sample times (overrides in/out)")
    p_cmp.add_argument("--min-palette-similarity", type=float, default=None)
    p_cmp.add_argument("--min-style-similarity", type=float, default=None)
    p_cmp.add_argument("--max-skin-tone-shift-deg", type=float, default=None)

    args = parser.parse_args(argv)
    if args.cmd == "sign":
        sig = build_anchor_signature(args.image,
                                     options={"work_width": args.work_width})
        _print(sig)
        return 0
    if args.cmd == "chain":
        res = check_overlap_chain_depth(args.cuts, max_chain=args.max_chain)
        _print(res)
        return 0 if res["passed"] else 1
    if args.cmd == "manifest":
        if args.cuts:
            res = check_identity_gate(cuts=args.cuts, manifest=args.manifest,
                                      max_chain=args.max_chain)
        else:
            res = check_identity_gate(manifest=args.manifest)
        _print(res)
        return 0 if res["passed"] else 1
    if args.cmd == "compare":
        opts: dict = {}
        if args.in_s is not None:
            opts["in_s"] = args.in_s
        if args.out_s is not None:
            opts["out_s"] = args.out_s
        if args.times:
            opts["times"] = [float(x) for x in args.times.split(",") if x.strip()]
        if args.min_palette_similarity is not None:
            opts["min_palette_similarity"] = args.min_palette_similarity
        if args.min_style_similarity is not None:
            opts["min_style_similarity"] = args.min_style_similarity
        if args.max_skin_tone_shift_deg is not None:
            opts["max_skin_tone_shift_deg"] = args.max_skin_tone_shift_deg
        res = compare_cut_identity(args.clip, args.cast_id, args.manifest,
                                   options=opts)
        _print(res)
        return 0 if res["passed"] else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
