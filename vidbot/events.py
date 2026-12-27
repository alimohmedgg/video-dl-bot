"""Small in-memory event log for the dashboard: readable lines, newest first."""
import collections
import threading
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    CAIRO = ZoneInfo("Africa/Cairo")
except Exception:  # no tz database on the host: Egypt is UTC+2 in winter
    CAIRO = timezone(timedelta(hours=2))

KINDS = ("message", "gate", "video", "error", "system")
LABELS = {
    "message": "رسالة",
    "gate": "بوابة الاشتراك",
    "video": "فيديو",
    "error": "خطأ",
    "system": "النظام",
}

_lock = threading.Lock()
_items = collections.deque(maxlen=500)


def add(kind, text, uid=None, username=None):
    now = datetime.now(timezone.utc).astimezone(CAIRO)
    with _lock:
        _items.append({"ts": now, "kind": kind, "text": str(text)[:400],
                       "uid": uid, "username": username})


def recent(kind=None, limit=200):
    with _lock:
        items = list(_items)
    if kind:
        items = [i for i in items if i["kind"] == kind]
    return items[-limit:][::-1]


def fmt_stamp(value):
    """Turn a stored timestamp into Cairo HH:MM, or leave it alone."""
    if not value:
        return ""
    text = str(value)
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(CAIRO).strftime("%H:%M")
    except Exception:
        return text


def when(ts):
    return ts.strftime("%H:%M:%S")
