import json
import logging
import os
import shutil
import subprocess

import yt_dlp

from . import config

log = logging.getLogger("dl")

HEIGHTS = [1080, 720, 480, 360, 240, 144]
BITRATE = {1080: 4_200_000, 720: 2_300_000, 480: 1_150_000, 360: 720_000, 240: 420_000, 144: 260_000}
AUDIO_BPS = 128_000


class JobError(Exception):
    pass


def _fs(f):
    return f.get("filesize") or f.get("filesize_approx") or 0


def _estimate(height, duration):
    bps = BITRATE.get(height, 720_000) + AUDIO_BPS
    return int(bps * duration / 8)


def _base_opts():
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "socket_timeout": 30,
        "retries": 3,
        "fragment_retries": 3,
        "concurrent_fragment_downloads": 3,
        "geo_bypass": True,
        "cachedir": False,
        "merge_output_format": "mp4",
        "trim_file_name": 90,
        "overwrites": True,
        "http_headers": {
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"),
        },
    }
    if config.COOKIES_FILE and os.path.exists(config.COOKIES_FILE):
        opts["cookiefile"] = config.COOKIES_FILE
    if config.YT_CLIENTS:
        opts["extractor_args"] = {"youtube": {"player_client": config.YT_CLIENTS.split(",")}}
    return opts


def probe(url):
    """Metadata only. Returns the info dict of a single video."""
    opts = _base_opts()
    opts["skip_download"] = True
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise JobError("empty")
    if info.get("_type") == "playlist":
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            raise JobError("playlist_empty")
        info = entries[0]
    if info.get("is_live") or info.get("live_status") == "is_live":
        raise JobError("live")
    return info


def choose(info, max_bytes):
    """Pick the best format whose estimated size fits. Returns (selector, est_bytes, height)."""
    duration = float(info.get("duration") or 0)
    fmts = [f for f in (info.get("formats") or []) if f.get("format_id")]
    if not fmts:
        # Direct file link (generic extractor): one stream, no format list.
        size = _fs(info) or (_estimate(info.get("height") or 720, duration) if duration else 0)
        return "best", size, info.get("height") or 0

    if len(fmts) == 1:
        f = fmts[0]
        size = _fs(f) or (_estimate(f.get("height") or 720, duration) if duration else 0)
        if size and size > max_bytes:
            raise JobError("too_big")
        return f["format_id"], size, f.get("height") or 0

    audios = [f for f in fmts if f.get("acodec") not in (None, "none")
              and f.get("vcodec") in (None, "none")]
    audios.sort(key=lambda f: (0 if f.get("ext") == "m4a" else 1, _fs(f) or 0))
    audio = audios[0] if audios else None

    videos = [f for f in fmts if f.get("vcodec") not in (None, "none") and (f.get("height") or 0)]

    for h in HEIGHTS:
        cands = [f for f in videos if (f.get("height") or 0) <= h]
        if not cands:
            continue
        cands.sort(key=lambda f: ((f.get("height") or 0), (f.get("tbr") or 0),
                                  1 if f.get("ext") == "mp4" else 0), reverse=True)
        v = cands[0]
        size = _fs(v) + (_fs(audio) if audio else 0)
        if not size and duration:
            size = _estimate(v.get("height") or h, duration)
        if size and size <= max_bytes:
            selector = f"{v['format_id']}+{audio['format_id']}" if audio else v["format_id"]
            return selector, size, v.get("height") or h

    progressive = [f for f in fmts if f.get("vcodec") not in (None, "none")
                   and f.get("acodec") not in (None, "none")]
    progressive.sort(key=lambda f: ((f.get("height") or 0), (f.get("tbr") or 0)), reverse=True)
    for f in progressive:
        size = _fs(f) or (_estimate(f.get("height") or 360, duration) if duration else 0)
        if size and size <= max_bytes:
            return f["format_id"], size, f.get("height") or 0

    if duration and _estimate(144, duration) > max_bytes:
        raise JobError("too_big")
    if videos:
        videos.sort(key=lambda f: ((f.get("height") or 0), (f.get("tbr") or 0)))
        v = videos[0]
        selector = f"{v['format_id']}+{audio['format_id']}" if audio else v["format_id"]
        return selector, 0, v.get("height") or 0
    if fmts:
        f = max(fmts, key=_fs)
        return f["format_id"], _fs(f), f.get("height") or 0
    raise JobError("no_format")


def download(url, selector, dest_dir, on_progress=None):
    os.makedirs(dest_dir, exist_ok=True)
    opts = _base_opts()
    opts["format"] = selector
    opts["paths"] = {"home": dest_dir}
    opts["outtmpl"] = {"default": "%(title).80B.%(ext)s"}
    if on_progress:
        opts["progress_hooks"] = [on_progress]
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)

    files = [os.path.join(dest_dir, f) for f in os.listdir(dest_dir)]
    files = [f for f in files if os.path.isfile(f) and not f.endswith((".part", ".ytdl"))]
    if not files:
        raise JobError("no_file")
    path = max(files, key=os.path.getsize)
    return path, info


def media_info(path):
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height:format=duration",
             "-of", "json", path],
            capture_output=True, text=True, timeout=30,
        )
        data = json.loads(out.stdout or "{}")
        stream = (data.get("streams") or [{}])[0]
        dur = float((data.get("format") or {}).get("duration") or 0)
        return {"width": int(stream.get("width") or 0),
                "height": int(stream.get("height") or 0),
                "duration": int(dur)}
    except Exception as exc:
        log.warning("ffprobe failed: %s", exc)
        return {"width": 0, "height": 0, "duration": 0}


def cleanup(dest_dir):
    shutil.rmtree(dest_dir, ignore_errors=True)


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
