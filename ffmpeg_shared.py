"""Single-decode ffmpeg pass helpers shared by video_audit.py and motion_qa.py.

Both modules measure the same encoded file with the ffmpeg/ffprobe CLI
(stdlib only, 0 paid calls).  Instead of one full decode per measurement, a
single ffmpeg process decodes the file once and fans the frames out through a
``split`` filter graph: every measurement branch adds its own filter chain
(``fps`` / ``scale`` / ``crop`` / ``tblend`` / ``blackdetect`` ...) and writes
its result to a temp file — rawvideo frames, a ``metadata=print`` text file,
or a null sink whose stderr carries ``blackdetect`` logs.  Audio is decoded
once as well: PCM samples (diagnostics) and ``ebur128`` loudness share one
audio-only process.

``shared_probe`` fetches the ffprobe summary (format + streams + video packet
pts) in ONE call and caches it per (path, ffprobe, size, mtime_ns), so
video_audit and motion_qa never probe the same file twice.

Callers keep their legacy per-pass functions as the fallback: when the
combined process fails (missing filter, odd container ...), they fall back to
the individual passes and report the same skip/error reasons as before.

Nothing here edits the input; all outputs go to a temporary directory.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
import threading
from array import array
from pathlib import Path
import sys

__all__ = [
    "PassUnavailable", "tool", "shared_probe", "probe_cache_clear",
    "run_video_pass", "run_audio_pass", "split_frames", "pcm_samples",
]


class PassUnavailable(Exception):
    """ffmpeg/ffprobe binary is missing — callers use their legacy skip path."""


def tool(name: str | None) -> str | None:
    """Resolve an ffmpeg/ffprobe binary (name on PATH or an existing file)."""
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


# ---------------------------------------------------------------------
# ffprobe (one call, cached)
# ---------------------------------------------------------------------

_PROBE_LOCK = threading.RLock()
_PROBE_CACHE: dict[tuple, dict] = {}


def probe_cache_clear() -> None:
    """Drop the ffprobe cache (tests / long-lived processes)."""
    with _PROBE_LOCK:
        _PROBE_CACHE.clear()


def shared_probe(path, ffprobe: str = "ffprobe", timeout_s: int = 60) -> dict:
    """One ffprobe call: format + streams + video packet pts (cached).

    Returns a dict with ``path``, ``exists`` and (when the file exists)
    ``bytes``, ``available`` (bool | None), ``ok`` (bool | None), ``reason``
    (``ffprobe_unavailable`` / ``ffprobe_timeout`` / ``ffprobe_failed`` /
    ``ffprobe_bad_json``), ``error`` / ``detail`` / ``note``, ``data`` (the
    raw JSON: format, streams, packets) and ``video_pts`` (packet pts_time of
    the first video stream, in file order).
    """
    p = Path(str(path))
    out: dict = {"path": str(path), "exists": p.is_file()}
    if not out["exists"]:
        return out
    try:
        st = p.stat()
        out["bytes"] = st.st_size
        key = (str(p.resolve()), str(ffprobe), st.st_size, st.st_mtime_ns)
    except OSError:
        key = None
    if key is not None:
        with _PROBE_LOCK:
            cached = _PROBE_CACHE.get(key)
        if cached is not None:
            return cached

    exe = tool(ffprobe)
    if not exe:
        out.update({"available": False, "ok": None, "reason": "ffprobe_unavailable",
                    "note": "ffprobe not found; video checks skipped",
                    "data": None, "video_pts": []})
    else:
        proc = None
        try:
            proc = subprocess.run(
                [exe, "-v", "error", "-print_format", "json",
                 "-show_format", "-show_streams", "-show_entries",
                 "format:stream:packet=pts_time,stream_index", str(p)],
                capture_output=True, text=True, errors="replace",
                timeout=timeout_s)
        except subprocess.TimeoutExpired:
            out.update({"available": False, "ok": None, "reason": "ffprobe_timeout",
                        "note": "ffprobe timed out; video checks skipped",
                        "data": None, "video_pts": []})
        except Exception as exc:  # noqa: BLE001 - report, never invent
            out.update({"available": False, "ok": None, "reason": "ffprobe_failed",
                        "note": f"ffprobe failed: {str(exc)[:120]}",
                        "data": None, "video_pts": []})
        if proc is not None:
            if proc.returncode != 0:
                out.update({"available": True, "ok": False,
                            "error": "file_unreadable", "reason": "ffprobe_failed",
                            "detail": (proc.stderr or "").strip()[:200],
                            "data": None, "video_pts": []})
            else:
                try:
                    data = json.loads(proc.stdout or "{}")
                except ValueError:
                    out.update({"available": True, "ok": False,
                                "error": "file_unreadable",
                                "reason": "ffprobe_bad_json",
                                "data": None, "video_pts": []})
                else:
                    streams = data.get("streams") or []
                    v = next((s for s in streams
                              if s.get("codec_type") == "video"), None)
                    v_idx = v.get("index") if v is not None else None
                    pts: list[float] = []
                    if v_idx is not None:
                        for pkt in data.get("packets") or []:
                            if pkt.get("stream_index") != v_idx:
                                continue
                            val = _float(pkt.get("pts_time"))
                            if val is not None:
                                pts.append(val)
                    out.update({"available": True, "ok": True,
                                "data": data, "video_pts": pts})

    if key is not None:
        with _PROBE_LOCK:
            _PROBE_CACHE[key] = out
    return out


# ---------------------------------------------------------------------
# one-decode video pass
# ---------------------------------------------------------------------

def split_frames(raw: bytes, frame_bytes: int) -> list[bytes]:
    """Split a rawvideo byte blob into fixed-size frames."""
    if not raw or frame_bytes <= 0:
        return []
    return [raw[i:i + frame_bytes]
            for i in range(0, len(raw) - frame_bytes + 1, frame_bytes)]


def run_video_pass(path, branches: list[dict], *, ffmpeg: str = "ffmpeg",
                   timeout_s: int = 900, loglevel: str = "error") -> dict:
    """Decode ``path`` ONCE and fan the frames out to every branch.

    ``branches`` — list of dicts::

        {"name": "frozen", "filter": "fps=30,scale=160:90,format=gray",
         "kind": "raw", "frame_bytes": 14400, "pix_fmt": "gray"}
        {"name": "curve_full",
         "filter": "tblend=...,metadata=print:key=...:file={out}",
         "kind": "text"}
        {"name": "black_cuts", "filter": "scale=320:-2,blackdetect=...",
         "kind": "null"}

    ``{out}`` in a filter is replaced by a temp file path (for
    ``metadata=print:file=``); ``kind="text"`` reads that file back.  A
    ``null`` branch maps its output to a null sink (stderr is captured, so
    ``blackdetect`` log lines are in ``stderr``).

    Returns ``{"ok", "rc", "stderr", "raw": {name: bytes},
    "text": {name: str}}``.  Raises ``PassUnavailable`` when ffmpeg is
    missing; any ffmpeg failure is returned with ``ok=False`` so callers can
    fall back to their legacy per-pass functions.
    """
    exe = tool(ffmpeg)
    if not exe:
        raise PassUnavailable("ffmpeg_unavailable")
    branches = list(branches or [])
    if not branches:
        return {"ok": True, "rc": 0, "stderr": "", "raw": {}, "text": {}}
    n = len(branches)
    with tempfile.TemporaryDirectory(prefix="film_vpass_") as td:
        graph: list[str] = []
        if n == 1:
            flt = branches[0]["filter"].replace(
                "{out}", os.path.join(td, "0.txt"))
            graph.append(f"[0:v]{flt}[o0]")
        else:
            graph.append("[0:v]split=%d%s" % (
                n, "".join(f"[s{i}]" for i in range(n))))
            for i, b in enumerate(branches):
                flt = b["filter"].replace("{out}", os.path.join(td, f"{i}.txt"))
                graph.append(f"[s{i}]{flt}[o{i}]")
        argv = [exe, "-hide_banner", "-nostats", "-nostdin", "-v", loglevel,
                "-i", str(path), "-an", "-filter_complex", ";".join(graph)]
        outs: list[tuple[str, str, str]] = []
        for i, b in enumerate(branches):
            kind = b.get("kind", "null")
            if kind == "raw":
                dest = os.path.join(td, f"{i}.raw")
                argv += ["-map", f"[o{i}]", "-f", "rawvideo",
                         "-pix_fmt", b.get("pix_fmt", "gray"), dest]
            elif kind == "text":
                dest = os.path.join(td, f"{i}.txt")
                argv += ["-map", f"[o{i}]", "-f", "null", dest + ".null"]
            else:
                kind = "null"
                dest = os.path.join(td, f"{i}.null")
                argv += ["-map", f"[o{i}]", "-f", "null", dest]
            outs.append((b["name"], kind, dest))
        try:
            proc = subprocess.run(argv, capture_output=True, text=True,
                                  errors="replace", timeout=timeout_s)
        except subprocess.TimeoutExpired:
            return {"ok": False, "rc": -9, "stderr": "ffmpeg_timeout",
                    "raw": {}, "text": {}}
        except OSError as exc:
            return {"ok": False, "rc": -1, "stderr": str(exc),
                    "raw": {}, "text": {}}
        res: dict = {"ok": proc.returncode == 0, "rc": proc.returncode,
                     "stderr": proc.stderr or "", "raw": {}, "text": {}}
        if not res["ok"]:
            return res
        try:
            for name, kind, dest in outs:
                if kind == "raw":
                    with open(dest, "rb") as fh:
                        res["raw"][name] = fh.read()
                elif kind == "text":
                    try:
                        res["text"][name] = Path(dest).read_text(
                            encoding="utf-8", errors="replace")
                    except OSError:
                        res["text"][name] = ""
        except OSError as exc:
            return {"ok": False, "rc": -1, "stderr": str(exc),
                    "raw": {}, "text": {}}
        return res


# ---------------------------------------------------------------------
# one-decode audio pass (PCM samples + ebur128 loudness)
# ---------------------------------------------------------------------

def pcm_samples(raw: bytes) -> array:
    """Signed 16-bit little-endian mono PCM bytes -> array('h')."""
    samples = array("h")
    samples.frombytes(raw[: len(raw) // 2 * 2])
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


def run_audio_pass(path, *, ffmpeg: str = "ffmpeg", timeout_s: int = 900,
                   rate: int = 16000) -> dict:
    """Decode audio ONCE: 16 kHz mono s16le PCM + ``ebur128=peak=true``.

    The ebur128 summary goes to stderr at info level (the loudness numbers
    are identical to the standalone ``-filter_complex ebur128=peak=true``
    run; the video stream is not decoded at all — ``-vn``).

    Returns ``{"ok", "rc", "stderr", "pcm": bytes, "has_summary": bool}``.
    Raises ``PassUnavailable`` when ffmpeg is missing.
    """
    exe = tool(ffmpeg)
    if not exe:
        raise PassUnavailable("ffmpeg_unavailable")
    with tempfile.TemporaryDirectory(prefix="film_apass_") as td:
        pcm_path = os.path.join(td, "pcm.raw")
        null_path = os.path.join(td, "eb.null")
        fc = ("[0:a]asplit=2[ap][ae];[ap]anull[pcm];"
              "[ae]ebur128=peak=true[eb]")
        argv = [exe, "-hide_banner", "-nostats", "-nostdin", "-v", "info",
                "-i", str(path), "-filter_complex", fc,
                "-map", "[pcm]", "-vn", "-ac", "1", "-ar", str(rate),
                "-f", "s16le", pcm_path,
                "-map", "[eb]", "-vn", "-f", "null", null_path]
        try:
            proc = subprocess.run(argv, capture_output=True, text=True,
                                  errors="replace", timeout=timeout_s)
        except subprocess.TimeoutExpired:
            return {"ok": False, "rc": -9, "stderr": "ffmpeg_timeout",
                    "pcm": b"", "has_summary": False}
        except OSError as exc:
            return {"ok": False, "rc": -1, "stderr": str(exc),
                    "pcm": b"", "has_summary": False}
        pcm = b""
        try:
            with open(pcm_path, "rb") as fh:
                pcm = fh.read()
        except OSError:
            pcm = b""
        stderr = proc.stderr or ""
        return {"ok": proc.returncode == 0, "rc": proc.returncode,
                "stderr": stderr, "pcm": pcm,
                "has_summary": "Summary:" in stderr}
