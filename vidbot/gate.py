import logging
import time

from . import tg

log = logging.getLogger("gate")

CACHE_TTL = 600
_cache = {}
PASS = {"creator", "administrator", "member"}


def _one(chat, user_id):
    key = (chat, user_id)
    now = time.time()
    hit = _cache.get(key)
    # Only a positive answer is cached: a user who subscribes after being
    # refused must be let in on the next attempt, not ten minutes later.
    if hit and now - hit[0] < CACHE_TTL:
        return True, None
    res = tg.get_chat_member(chat, user_id)
    if res is None:
        return None, (tg.LAST_ERROR or "check_failed")
    status = res.get("status")
    ok = status in PASS or (status == "restricted" and res.get("is_member"))
    if ok:
        _cache[key] = (now, True)
    else:
        _cache.pop(key, None)
    return ok, None


def check(user_id, channels):
    """Returns (allowed, blocked_channel, broken_channels).

    A channel we cannot verify is reported as broken and skipped, so a
    misconfiguration never blocks every user.
    """
    broken = []
    for ch in channels:
        chat = ch.get("chat")
        if not chat:
            continue
        ok, err = _one(chat, user_id)
        if err:
            broken.append((chat, err))
            continue
        if not ok:
            return False, ch, broken
    return True, None, broken


def forget(user_id=None):
    for key in [k for k in _cache if user_id is None or k[1] == user_id]:
        _cache.pop(key, None)
