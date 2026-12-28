"""Secret-free status for GET /status.

Read-only by design: it never calls Telegram, yt-dlp or the store, so asking
for it can never make the bot do work. Every value is guarded, so a failure
shows up as "unknown" instead of an error page.
"""
import os
import re
import time
from datetime import datetime, timezone

START = time.time()
_URL_RE = re.compile(r"https?://\S+")

_WEBHOOK = {
    "registered": None,
    "pending": None,
    "last_error": None,
    "last_error_at": None,
    "checked_at": None,
}


def _iso(epoch):
    try:
        if epoch in (None, ""):
            return None
        return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return None


def _scrub(text):
    try:
        if not text:
            return None
        return _URL_RE.sub("<url>", str(text))[:200] or None
    except Exception:
        return None


def note_webhook(info):
    """Called from the webhook loop with Telegram's getWebhookInfo result."""
    try:
        info = info or {}
        _WEBHOOK["registered"] = bool(info.get("url"))
        pending = info.get("pending_update_count")
        _WEBHOOK["pending"] = pending if isinstance(pending, int) else None
        _WEBHOOK["last_error"] = _scrub(info.get("last_error_message"))
        _WEBHOOK["last_error_at"] = _iso(info.get("last_error_date"))
        _WEBHOOK["checked_at"] = _iso(time.time())
    except Exception:
        pass


def _ytdlp():
    try:
        import yt_dlp
        return getattr(getattr(yt_dlp, "version", None), "__version__", None) or "unknown"
    except Exception:
        return "unknown"


def _build():
    try:
        commit = (os.environ.get("RENDER_GIT_COMMIT") or "").strip()
        return commit[:12] if commit else "unknown"
    except Exception:
        return "unknown"


def _mode():
    try:
        from . import config
        return "webhook" if config.PUBLIC_URL else "poll"
    except Exception:
        return "unknown"


def _last_job():
    try:
        from . import events
        for item in events.recent(limit=500):
            if item.get("kind") in ("video", "error"):
                stamp = item.get("ts")
                return {
                    "outcome": "sent" if item["kind"] == "video" else "error",
                    "at": stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if stamp else None,
                }
    except Exception:
        pass
    return {"outcome": "unknown", "at": None}


def snapshot():
    """The /status body. Never raises."""
    try:
        return {
            "ok": True,
            "mode": _mode(),
            "uptime_s": int(time.time() - START),
            "build": _build(),
            "ytdlp": _ytdlp(),
            "webhook": dict(_WEBHOOK),
            "last_job": _last_job(),
        }
    except Exception:
        return {"ok": False, "error": "unknown"}
