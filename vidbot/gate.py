import logging

from . import tg

log = logging.getLogger("gate")

PASS = {"creator", "administrator", "member"}


def _one(chat, user_id):
    """One live lookup, never cached.

    A user who leaves must be refused on the very next link, and a user who
    subscribes must be let in at once. One lookup per channel per message.
    """
    res = tg.get_chat_member(chat, user_id)
    if res is None:
        log.info("gate check chat=%s uid=%s status=none error=%s",
                 chat, user_id, tg.LAST_ERROR)
        return None, (tg.LAST_ERROR or "check_failed")
    status = res.get("status")
    ok = status in PASS or (status == "restricted" and res.get("is_member"))
    log.info("gate check chat=%s uid=%s status=%s allowed=%s",
             chat, user_id, status, ok)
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
    """Kept for callers that used to drop a cached answer. Nothing to drop."""
    return None
