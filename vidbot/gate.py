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


def decide(store, user_id, is_owner, alert=None):
    """Live membership decision for one incoming message.

    Runs before anything is sent: a non-owner who is not a member is told to
    subscribe even when the message is /start. Logs the answer every time.
    Returns (allowed, blocked_channel, channels, broken).
    """
    channels = store.channels()
    if is_owner:
        log.info("gate uid=%s owner=True skip", user_id)
        return True, None, channels, []
    if not channels:
        return True, None, channels, []
    allowed, blocked, broken = check(user_id, channels)
    for name, reason in broken:
        store.mark_broken(name, reason)
        if alert and store.should_alert("broken:" + str(name), 3600):
            alert(name, reason)
    log.info("gate uid=%s allowed=%s blocked=%s broken=%s",
             user_id, allowed, (blocked or {}).get("chat"), broken)
    return allowed, blocked, channels, broken


def forget(user_id=None):
    """Kept for callers that used to drop a cached answer. Nothing to drop."""
    return None
