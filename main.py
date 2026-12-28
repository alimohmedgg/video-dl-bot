import logging
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from vidbot import config, dl, events, gate, status, store as store_mod, tg, web

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("main")

URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"']+", re.I)
BARE_RE = re.compile(r"\b((?:[a-z0-9-]+\.)+(?:com|net|org|be|me|tv|co|io|ly|gl|app|link|video|sh|to|fm|cc)"
                     r"(?:/[^\s<>\"']*)?)", re.I)


def find_urls(text):
    found = [u if u.lower().startswith(("http://", "https://")) else "https://" + u
             for u in URL_RE.findall(text or "")]
    if found:
        return found
    m = BARE_RE.search(text or "")
    return ["https://" + m.group(1)] if m else []
BOT_USERNAME = ""
LAST_POLL = {"ts": time.time()}
BUSY = set()
BUSY_LOCK = threading.Lock()
POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="job")


def _health():
    with BUSY_LOCK:
        busy = len(BUSY)
    return {"poll_age": int(time.time() - LAST_POLL["ts"]), "jobs": busy,
            "mode": "webhook" if config.PUBLIC_URL else "poll"}


def _fmt_dur(seconds):
    seconds = int(seconds or 0)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _channel_url(ch):
    url = (ch.get("url") or "").strip()
    if url.startswith("https://") or url.startswith("http://"):
        return url
    chat = str(ch.get("chat") or "").strip()
    if chat.startswith("@"):
        return "https://t.me/" + chat.lstrip("@")
    return ""


def _gate_keyboard(channels):
    rows = []
    for ch in channels:
        url = _channel_url(ch)
        if not url:
            continue
        label = ch.get("title") or str(ch.get("chat", "")).lstrip("@")
        rows.append([{"text": "اشترك: " + label, "url": url}])
    return rows or None


def _run_job(chat_id, message_id, url, user, store):
    key = chat_id
    with BUSY_LOCK:
        if key in BUSY:
            tg.send_message(chat_id, "استنى، لسه بحمّل الفيديو اللي قبله.", reply_to=message_id)
            return
        BUSY.add(key)
    workdir = os.path.join(config.WORKDIR, f"{chat_id}_{message_id}")
    status = tg.send_message(chat_id, "ثانية، بشوف اللينك...", reply_to=message_id)
    status_id = (status or {}).get("message_id")
    last = [0.0]

    uname = user.get("username") or user.get("first_name") or ""
    uid = user.get("id")

    def ev(kind, text):
        events.add(kind, text, uid, uname)

    def edit(text):
        if status_id:
            tg.edit_message(chat_id, status_id, text)

    def on_progress(d):
        if d.get("status") != "downloading":
            return
        now = time.time()
        if now - last[0] < 6:
            return
        last[0] = now
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        done = d.get("downloaded_bytes") or 0
        speed = d.get("speed") or 0
        if total:
            edit(f"بنزّل... {int(done * 100 / total)}%  ({dl.human(speed)}/ث)")
        else:
            edit(f"بنزّل... {dl.human(done)}")

    try:
        info = dl.probe(url)
        duration = float(info.get("duration") or 0)
        if duration and duration > config.MAX_DURATION_MIN * 60:
            edit(f"الفيديو طوله {_fmt_dur(duration)} وده أكبر من الحد ({config.MAX_DURATION_MIN} دقيقة).")
            ev("error", f"الفيديو طويل: {_fmt_dur(duration)} (الحد {config.MAX_DURATION_MIN} دقيقة)")
            store.note_failed()
            return
        selector, est, height = dl.choose(info, int(config.MAX_UPLOAD_BYTES * 0.95))
        edit(f"بنزّل بجودة {height}p...")
        path, _ = dl.download(url, selector, workdir, on_progress=on_progress)
        size = os.path.getsize(path)
        if size > config.MAX_UPLOAD_BYTES:
            dl.cleanup(workdir)
            selector, est, height = dl.choose(info, int(config.MAX_UPLOAD_BYTES * 0.55))
            edit(f"الحجم كبير، بنزّل بجودة أقل ({height}p)...")
            path, _ = dl.download(url, selector, workdir, on_progress=on_progress)
            size = os.path.getsize(path)
        if size > config.MAX_UPLOAD_BYTES:
            edit("مقدرتش أوصل لحجم يتبعت على تليجرام (الحد 45 ميجا). جرّب فيديو أقصر.")
            ev("error", "الحجم أكبر من حد تليجرام 45 ميجا")
            store.note_failed()
            return

        meta = dl.media_info(path)
        title = (info.get("title") or "فيديو").strip()
        site = (info.get("extractor_key") or "").strip()
        caption = f"{title[:180]}\n{_fmt_dur(meta['duration'] or duration)} · {dl.human(size)}"
        if site:
            caption += f" · {site}"

        edit("برفعه على تليجرام...")
        result, err = tg.send_video(chat_id, path, caption, meta["duration"] or duration,
                                    meta["width"], meta["height"], reply_to=message_id)
        if result is None:
            result, err = tg.send_document(chat_id, path, caption)
        if result is None:
            log.warning("upload failed: %s", err)
            edit("التحميل تم بس الرفع على تليجرام فشل. جرّب تاني.")
            ev("error", f"الرفع على تليجرام فشل: {err or 'خطأ غير معروف'}")
            store.note_failed()
            return
        if status_id:
            tg.call("deleteMessage", chat_id=chat_id, message_id=status_id)
        store.note_video(user)
        ev("video", f"الفيديو اتبعت ({dl.human(size)}{', ' + site if site else ''})")
    except dl.JobError as exc:
        reasons = {
            "live": "الفيديو ده بث مباشر، مش بينفع أحمّله.",
            "too_big": "الفيديو كبير أوي على حد تليجرام (45 ميجا). جرّب فيديو أقصر.",
            "playlist_empty": "اللينك فيه قايمة تشغيل فاضية.",
            "no_format": "مفيش صيغة مناسبة للفيديو ده.",
        }
        why = reasons.get(str(exc), "مقدرتش أحمّل من اللينك ده.")
        edit(why)
        ev("error", why)
        store.note_failed()
    except Exception as exc:
        log.exception("job failed")
        msg = str(exc).lower()
        if "sign in to confirm" in msg or "not a bot" in msg:
            why = "يوتيوب رافض التحميل من السيرفر (بيطلب تسجيل دخول)."
        elif "drm" in msg:
            why = "الموقع محمي بـ DRM، مش بينفع يتحمّل."
        elif "login" in msg or "cookies" in msg or "private" in msg:
            why = "الموقع طالب تسجيل دخول."
        elif "unsupported" in msg or "no video" in msg:
            why = "مفيش فيديو في اللينك ده."
        else:
            first = str(exc).strip().splitlines()[0][:140] if str(exc).strip() else "خطأ غير معروف"
            why = f"مشكلة أثناء التحميل: {first}"
        edit(why + " جرّب لينك تاني أو حاول بعد شوية.")
        ev("error", why)
        store.note_failed()
    finally:
        dl.cleanup(workdir)
        with BUSY_LOCK:
            BUSY.discard(key)


def _alert_owner(store, chat_name, reason):
    owner = store.owner_id()
    if owner:
        tg.send_message(
            owner,
            f"تنبيه: مش قادر أتأكد من الاشتراك في {chat_name}.\n"
            f"رسالة تليجرام: {reason}\n"
            "غالبًا البوت مش أدمن في القناة. لحد ما تتظبط، البوابة بتسمح بالمرور.",
        )


def _send_gate(store, chat_id, user, msg, blocked, channels):
    """Send the subscribe message and the join button, and nothing else."""
    store.note_gated()
    shown = [blocked] if blocked else channels
    kb = _gate_keyboard(shown)
    body = (store.gate_text() or "").strip() or config.DEFAULT_GATE
    links = [u for u in (_channel_url(c) for c in shown) if u]
    if links:
        body += "\n\n" + "\n".join(links)
    sent = tg.send_message(chat_id, body, keyboard=kb, reply_to=msg.get("message_id"))
    if sent is None:
        log.warning("gate message to %s failed, retrying without buttons", chat_id)
        tg.send_message(chat_id, body, reply_to=msg.get("message_id"))
    log.info("gate reply uid=%s blocked=%s", user.get("id"),
             [c.get("chat") for c in shown])


def handle_message(msg, store):
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    user = msg.get("from") or {}
    text = (msg.get("text") or msg.get("caption") or "").strip()
    if not chat_id or not user or user.get("is_bot"):
        return
    store.note_user(user)
    is_owner = store.claim_owner(user.get("id"))
    log.info("msg uid=%s owner=%s urls=%s text=%r", user.get("id"), is_owner,
             bool(find_urls(text)), text[:70])
    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    urls = find_urls(text)

    uname = user.get("username") or user.get("first_name") or ""
    uid = user.get("id")
    if cmd:
        events.add("message", f"أمر {cmd}", uid, uname)
    elif urls:
        events.add("message", f"لينك: {urls[0][:140]}", uid, uname)
    else:
        events.add("message", "رسالة من غير لينك: " + (text[:80] or "—"), uid, uname)

    # Membership is checked on every message, /start included: someone who is
    # not in the channel is asked to subscribe before anything else happens.
    allowed, blocked, channels, broken = gate.decide(
        store, user.get("id"), is_owner,
        alert=lambda name, reason: _alert_owner(store, name, reason))
    if is_owner:
        events.add("gate", "المالك — من غير اشتراك", uid, uname)
    elif not allowed:
        events.add("gate", f"مرفوض — لازم يشترك في {(blocked or {}).get('chat') or 'القنوات'}", uid, uname)
    elif channels:
        events.add("gate", "مسموح — مشترك", uid, uname)
    if not allowed:
        _send_gate(store, chat_id, user, msg, blocked, channels)
        return

    if cmd == "/start":
        extra = "\n\nانت المالك، فمش هيتوقف عليك اشتراك." if is_owner else ""
        tg.send_message(chat_id, config.WELCOME + extra, reply_to=msg.get("message_id"))
        return
    if cmd == "/help":
        tg.send_message(chat_id, config.HELP, reply_to=msg.get("message_id"))
        return
    if cmd == "/id":
        tg.send_message(chat_id, f"ID: {user.get('id')}", reply_to=msg.get("message_id"))
        return
    if cmd == "/dashboard":
        tg.send_message(chat_id, "غير متاح.", reply_to=msg.get("message_id"))
        return

    if not urls:
        tg.send_message(chat_id, "ابعت لينك فيديو وأنا هنزّله. /help للتفاصيل.",
                        reply_to=msg.get("message_id"))
        return

    POOL.submit(_run_job, chat_id, msg.get("message_id"), urls[0], user, store)


def handle_update(update, store):
    try:
        msg = update.get("message") or update.get("edited_message") or {}
        if msg:
            LAST_POLL["ts"] = time.time()
            handle_message(msg, store)
    except Exception:
        log.exception("handle_update")


def webhook_loop(store, public, secret):
    """Keep the webhook registered. Telegram pushes every update to it, so a
    sleeping instance is woken by the message itself."""
    url = f"{public}/tg/{secret}"
    while True:
        try:
            info = tg.get_webhook_info()
            status.note_webhook(info)
            current = info.get("url") or ""
            if current != url:
                res = tg.set_webhook(url, secret)
                events.add("system", "تم تسجيل الـ webhook" if res else "فشل تسجيل الـ webhook")
                info = tg.get_webhook_info()
                log.info("webhook registered set=%s was=%r now=%s pending=%s last_error=%s",
                         bool(res), current, info.get("url"),
                         info.get("pending_update_count"), info.get("last_error_message"))
            elif (info.get("pending_update_count") or 0) or info.get("last_error_message"):
                log.warning("webhook pending=%s last_error=%s",
                            info.get("pending_update_count"), info.get("last_error_message"))
        except Exception:
            log.exception("webhook registration")
        time.sleep(300)


def poll_loop(store):
    offset = None
    backoff = 3
    while True:
        try:
            params = {"timeout": 50, "allowed_updates": ["message"]}
            if offset is not None:
                params["offset"] = offset
            r = requests.get(f"{tg.API}/getUpdates", params=params, timeout=70)
            LAST_POLL["ts"] = time.time()
            data = r.json()
            if not data.get("ok"):
                log.warning("getUpdates: %s", data.get("description"))
                if data.get("error_code") == 409:
                    # Never delete the webhook here: that is what webhook mode
                    # uses, and a polling instance must not tear it down.
                    log.warning("getUpdates conflict: another instance or a webhook is active")
                if data.get("error_code") == 401:
                    fresh = store.reload_token()
                    if fresh and fresh != config.BOT_TOKEN:
                        tg.set_token(fresh)
                        log.info("picked up a new bot token from the store")
                time.sleep(5)
                continue
            for upd in data.get("result") or []:
                offset = upd["update_id"] + 1
                msg = upd.get("message")
                if msg:
                    try:
                        handle_message(msg, store)
                    except Exception:
                        log.exception("handle_message")
            backoff = 3
        except Exception as exc:
            log.warning("poll error: %s", exc)
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)


def upgrade_loop():
    """Refresh yt-dlp in the background; restart once when a new version lands."""
    import subprocess
    while True:
        time.sleep(6 * 3600)
        try:
            import yt_dlp
            before = yt_dlp.version.__version__
            subprocess.run([sys.executable, "-m", "pip", "install", "--quiet",
                            "--disable-pip-version-check", "--upgrade", "yt-dlp"],
                           timeout=600, check=False)
            out = subprocess.run([sys.executable, "-c", "import yt_dlp;print(yt_dlp.version.__version__)"],
                                 capture_output=True, text=True, timeout=60)
            after = (out.stdout or "").strip()
            if after and after != before:
                log.info("yt-dlp %s -> %s, restarting", before, after)
                time.sleep(2)
                os._exit(3)
        except Exception:
            log.exception("upgrade loop")


def main():
    global BOT_USERNAME
    os.makedirs(config.WORKDIR, exist_ok=True)
    store = store_mod.Store()
    if not config.BOT_TOKEN or config.BOT_TOKEN == "PENDING":
        stored = (store.state.get("bot_token") or "").strip()
        if stored:
            tg.set_token(stored)
            log.info("bot token loaded from the state store")
    if not config.BOT_TOKEN or config.BOT_TOKEN == "PENDING":
        raise SystemExit("BOT_TOKEN is required")
    threading.Thread(target=store.flush_loop, daemon=True).start()
    threading.Thread(target=upgrade_loop, daemon=True).start()
    web.STATE["on_update"] = lambda update: handle_update(update, store)
    web.STATE["status"] = status.snapshot
    threading.Thread(target=web.serve, args=(store, _health), daemon=True).start()
    me = tg.get_me() or {}
    BOT_USERNAME = me.get("username") or ""
    log.info("bot: @%s", BOT_USERNAME)
    tg.set_commands()
    public = config.PUBLIC_URL
    if public:
        secret = store.webhook_secret()
        threading.Thread(target=webhook_loop, args=(store, public, secret), daemon=True).start()
        events.add("system", "البوت اشتغل — وضع webhook (تليجرام هو اللي بيصحّي الخدمة)")
        log.info("webhook mode on %s", public)
        while True:
            time.sleep(3600)
    events.add("system", "البوت اشتغل — وضع polling (مفيش PUBLIC_URL)")
    log.info("webhook mode off (no PUBLIC_URL), falling back to polling")
    tg.delete_webhook()
    poll_loop(store)


if __name__ == "__main__":
    main()
