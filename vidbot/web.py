import html
import json
import logging
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config, events
from .store import hmac_compare

log = logging.getLogger("web")

STATE = {"store": None, "health": lambda: {}, "on_update": lambda update: None}
LAST_UPDATE = {"ts": 0.0}

FAILS = {}
FAIL_LOCK = threading.Lock()
MAX_FAILS = 6
LOCK_SECONDS = 300


def _cookie(handler, name):
    raw = handler.headers.get("Cookie") or ""
    for part in raw.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip() == name:
                return v.strip()
    return None


def _page(title, body):
    return f"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<style>
body{{font-family:system-ui,-apple-system,"Segoe UI",Tahoma,sans-serif;margin:0;background:#0f1216;color:#e7ecf3}}
.wrap{{max-width:860px;margin:0 auto;padding:22px 16px 60px}}
h1{{font-size:20px;margin:0 0 4px}}
h2{{font-size:15px;margin:26px 0 10px;color:#9fb0c6;font-weight:600}}
.sub{{color:#7d8ea3;font-size:13px;margin-bottom:18px}}
.card{{background:#171c23;border:1px solid #232c37;border-radius:12px;padding:16px;margin-bottom:14px}}
label{{display:block;font-size:13px;color:#9fb0c6;margin:10px 0 4px}}
input[type=text],input[type=password],textarea{{width:100%;box-sizing:border-box;background:#0f1216;color:#e7ecf3;
border:1px solid #2b3542;border-radius:8px;padding:9px 10px;font-size:14px;font-family:inherit}}
textarea{{min-height:90px;resize:vertical}}
.row{{display:flex;gap:8px;flex-wrap:wrap}}
.row>div{{flex:1 1 220px}}
button{{background:#2f6fed;color:#fff;border:0;border-radius:8px;padding:10px 16px;font-size:14px;cursor:pointer;margin-top:14px}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
th,td{{text-align:right;padding:7px 6px;border-bottom:1px solid #232c37}}
th{{color:#7d8ea3;font-weight:500}}
.kpi{{display:flex;gap:10px;flex-wrap:wrap}}
.kpi div{{flex:1 1 120px;background:#171c23;border:1px solid #232c37;border-radius:12px;padding:12px}}
.kpi b{{display:block;font-size:22px;margin-top:4px}}
.warn{{background:#2a1d12;border-color:#4a3320;color:#f0c390}}
.tabs{{display:flex;gap:6px;flex-wrap:wrap;margin:6px 0 12px}}
.tab{{background:#171c23;border:1px solid #232c37;border-radius:999px;padding:5px 12px;font-size:12px;color:#9fb0c6;text-decoration:none}}
.tab.on{{background:#2f6fed;border-color:#2f6fed;color:#fff}}
table.log td{{font-size:13px;vertical-align:top}}
table.log td.t{{white-space:nowrap;color:#9fb0c6;font-variant-numeric:tabular-nums}}
.kind{{font-size:11px;border-radius:6px;padding:2px 7px;white-space:nowrap}}
.k-message{{background:#16233a;color:#9cc0ff}}
.k-gate{{background:#2a2312;color:#f0c390}}
.k-video{{background:#122a1c;color:#8fe0ab}}
.k-error{{background:#2a1414;color:#f0a0a0}}
.k-system{{background:#1c1c26;color:#b9b9d6}}
code{{background:#0f1216;border:1px solid #2b3542;border-radius:6px;padding:1px 6px;font-size:12px}}
.err{{color:#f0a0a0;font-size:13px;margin-top:10px}}
</style></head><body><div class="wrap">{body}</div></body></html>"""


def _login_page(msg=""):
    body = f"""<h1>لوحة تحكم بوت التحميل</h1>
<div class="card">
<form method="post" action="/admin/login">
<label>اسم المستخدم</label>
<input type="text" name="user" autocomplete="username" required>
<label>كلمة السر</label>
<input type="password" name="pass" autocomplete="current-password" required>
<button type="submit">دخول</button>
</form>
{f'<p class="err">{html.escape(msg)}</p>' if msg else ''}
</div>"""
    return _page("لوحة التحكم", body)


def _setup_page(tok, msg="", user="ali"):
    body = f"""<h1>ضبط الدخول للوحة التحكم</h1>
<div class="card">
<p class="sub">مرة واحدة بس. بعد الحفظ الصفحة دي بتتقفل.</p>
<form method="post" action="/setup">
<input type="hidden" name="t" value="{html.escape(tok)}">
<label>اسم المستخدم</label>
<input type="text" name="user" value="{html.escape(user)}" required>
<label>كلمة السر</label>
<input type="password" name="pass" autocomplete="new-password" required>
<label>تأكيد كلمة السر</label>
<input type="password" name="pass2" autocomplete="new-password" required>
<button type="submit">حفظ</button>
</form>
{f'<p class="err">{html.escape(msg)}</p>' if msg else ''}
</div>"""
    return _page("ضبط الدخول", body)


def _log_card(kind=""):
    items = events.recent(kind=kind or None, limit=150)
    kinds = [("", "الكل")] + [(k, events.LABELS[k]) for k in events.KINDS]
    tabs = " ".join(
        f'<a class="tab{" on" if k == kind else ""}" href="/admin{("?log=" + k) if k else ""}">{html.escape(label)}</a>'
        for k, label in kinds)
    rows = []
    for e in items:
        who = ""
        if e.get("uid"):
            who = html.escape(str(e.get("username") or "")) + f' <code>{html.escape(str(e.get("uid")))}</code>'
        rows.append(
            f'<tr><td class="t">{events.when(e["ts"])}</td>'
            f'<td><span class="kind k-{e["kind"]}">{html.escape(events.LABELS.get(e["kind"], e["kind"]))}</span></td>'
            f'<td>{who or "—"}</td><td>{html.escape(e["text"])}</td></tr>')
    body = "".join(rows) or '<tr><td colspan="4">لسه مفيش أحداث في الذاكرة</td></tr>'
    return f"""<div class="card">
<h2>آخر الأحداث</h2>
<p class="sub">آخر 500 حدث في ذاكرة الخدمة، الأحدث فوق. بيتفضّى لما الخدمة تعيد التشغيل.</p>
<div class="tabs">{tabs}</div>
<table class="log"><tr><th>الوقت (القاهرة)</th><th>النوع</th><th>المستخدم</th><th>التفاصيل</th></tr>{body}</table>
</div>"""


def _dash_page(store, log_kind=""):
    st = store.state
    channels = st.get("channels") or []
    rows = []
    for i in range(3):
        ch = channels[i] if i < len(channels) else {}
        rows.append(f"""<div class="row">
  <div><label>قناة {i+1} (@يوزر أو -100...)</label>
  <input type="text" name="chat{i}" value="{html.escape(str(ch.get('chat','')))}" placeholder="@channel"></div>
  <div><label>لينك الانضمام (اختياري)</label>
  <input type="text" name="url{i}" value="{html.escape(str(ch.get('url','')))}" placeholder="https://t.me/+..."></div>
</div>""")
    gate = html.escape(st.get("gate_text") or config.DEFAULT_GATE)
    users = sorted((st.get("users") or {}).items(), key=lambda kv: -(kv[1].get("n") or 0))
    urows = "".join(
        f"<tr><td>{html.escape(str(v.get('name') or k))}</td><td>{html.escape(k)}</td>"
        f"<td>{int(v.get('n') or 0)}</td><td>{html.escape(events.fmt_stamp(v.get('last')))}</td></tr>"
        for k, v in users[:200]) or '<tr><td colspan="4">لسه محدش استخدم البوت</td></tr>'
    totals = st.get("totals") or {}
    broken = st.get("broken") or {}
    warn = ""
    if broken:
        items = "".join(f"<li><code>{html.escape(k)}</code> — {html.escape(v)}</li>" for k, v in broken.items())
        warn = f"""<div class="card warn"><b>قنوات مش شغالة</b>
<ul>{items}</ul><p class="sub">البوت مش قادر يتأكد من الاشتراك في القنوات دي، فبيسمح بالمرور.
اتأكد إن البوت <b>أدمن</b> في القناة.</p></div>"""
    owner = st.get("owner_id") or "—"
    body = f"""<h1>لوحة تحكم بوت التحميل</h1>
<div class="sub">المالك: <code>{html.escape(str(owner))}</code></div>
<div class="kpi">
  <div>فيديوهات اتبعتت<b>{int(totals.get('videos') or 0)}</b></div>
  <div>مرات اتوقف فيها للاشتراك<b>{int(totals.get('gated') or 0)}</b></div>
  <div>مرات فشل التحميل<b>{int(totals.get('failed') or 0)}</b></div>
  <div>مستخدمين<b>{len(st.get('users') or {})}</b></div>
</div>
{warn}
<form method="post" action="/admin/save">
<div class="card">
<h2>القنوات المطلوبة</h2>
<p class="sub">سيبها فاضية لو مش عايز بوابة اشتراك. البوت لازم يكون أدمن في كل قناة.</p>
{''.join(rows)}
<label>رسالة الاشتراك</label>
<textarea name="gate_text">{gate}</textarea>
<button type="submit">حفظ</button>
</div>
</form>
<div class="card">
<h2>مين استخدم البوت</h2>
<table><tr><th>الاسم</th><th>ID</th><th>عدد الفيديوهات</th><th>آخر استخدام</th></tr>{urows}</table>
</div>
{_log_card(log_kind)}
<form method="post" action="/admin/logout"><button type="submit">خروج</button></form>"""
    return _page("لوحة التحكم", body)


class Handler(BaseHTTPRequestHandler):
    server_version = "vidbot"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        log.debug("%s - %s", self.address_string(), fmt % args)

    def _send(self, code, body, ctype="text/html; charset=utf-8", headers=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (headers or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _authed(self):
        return STATE["store"].check_session(_cookie(self, "dash"))

    def _client(self):
        return self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[0].strip()

    def _locked(self):
        with FAIL_LOCK:
            rec = FAILS.get(self._client())
            return bool(rec and rec[1] > time.time() and rec[0] >= MAX_FAILS)

    def _fail(self):
        with FAIL_LOCK:
            ip = self._client()
            n, until = FAILS.get(ip, (0, 0))
            FAILS[ip] = (n + 1, until if until > time.time() else time.time() + LOCK_SECONDS)

    def _ok(self):
        with FAIL_LOCK:
            FAILS.pop(self._client(), None)

    def _form(self):
        length = min(int(self.headers.get("Content-Length") or 0), 200000)
        raw = self.rfile.read(length).decode("utf-8", "replace")
        return urllib.parse.parse_qs(raw)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        store = STATE["store"]

        if path == "/healthz":
            payload = {"ok": True, "ts": int(time.time())}
            payload.update(STATE["health"]() or {})
            return self._send(200, json.dumps(payload), "application/json")

        if path == "/status":
            try:
                from .status import snapshot
                body = snapshot()
            except Exception:
                body = {"ok": False, "error": "unknown"}
            return self._send(200, json.dumps(body, ensure_ascii=False), "application/json")

        if path == "/diag":
            if not store.check_diag((qs.get("t") or [""])[0]):
                return self._send(404, "not found", "text/plain; charset=utf-8")
            gate_uid = (qs.get("gate") or [""])[0]
            if gate_uid:
                try:
                    uid_int = int(gate_uid)
                except ValueError:
                    return self._send(400, "gate must be a user id", "text/plain; charset=utf-8")
                from . import gate as _gate
                store = STATE["store"]
                is_owner = (store.owner_id() == uid_int)
                allowed, blocked, channels, broken = _gate.decide(store, uid_int, is_owner)
                return self._send(200, json.dumps({
                    "uid": uid_int,
                    "owner": is_owner,
                    "channels": channels,
                    "allowed": allowed,
                    "blocked_by": (blocked or {}).get("chat"),
                    "broken": [b[0] for b in broken],
                    "on_start": "welcome" if allowed else "gate message + join button",
                }, ensure_ascii=False), "application/json")
            member_chat = (qs.get("member") or [""])[0]
            if member_chat:
                uid = (qs.get("uid") or [""])[0]
                try:
                    uid_int = int(uid)
                except ValueError:
                    return self._send(400, "uid required", "text/plain; charset=utf-8")
                import requests as _rq
                try:
                    resp = _rq.post(
                        f"https://api.telegram.org/bot{config.BOT_TOKEN}/getChatMember",
                        json={"chat_id": member_chat, "user_id": uid_int},
                        timeout=30,
                    ).json()
                except Exception as exc:
                    resp = {"ok": False, "description": str(exc)[:200]}
                return self._send(200, json.dumps({
                    "chat": member_chat, "uid": uid_int,
                    "ok": resp.get("ok"),
                    "status": (resp.get("result") or {}).get("status"),
                    "error": resp.get("description"),
                }), "application/json")
            url = (qs.get("url") or [""])[0]
            if not url:
                return self._send(400, "url required", "text/plain; charset=utf-8")
            try:
                from . import dl as _dl
                info = _dl.probe(url)
                out = {"ok": True, "extractor": info.get("extractor_key"),
                       "title": (info.get("title") or "")[:90],
                       "duration": info.get("duration"),
                       "formats": len(info.get("formats") or [])}
                try:
                    sel, est, h = _dl.choose(info, int(config.MAX_UPLOAD_BYTES * 0.95))
                    out["selector"] = sel
                    out["height"] = h
                except Exception as exc:
                    out["choose_error"] = str(exc)[:120]
                try:
                    from . import tg as _tg
                    me = _tg.get_me()
                    out["getme"] = bool(me)
                    out["bot"] = (me or {}).get("username")
                except Exception:
                    out["getme"] = False
                return self._send(200, json.dumps(out), "application/json")
            except Exception as exc:
                return self._send(200, json.dumps({"ok": False, "error": str(exc)[:300]}),
                                  "application/json")

        if path == "/setup":
            tok = (qs.get("t") or [""])[0]
            if not store.check_setup_token(tok):
                return self._send(404, "not found", "text/plain; charset=utf-8")
            return self._send(200, _setup_page(tok))

        if path in ("/", "/admin"):
            if self._authed():
                log_kind = (qs.get("log") or [""])[0]
                if log_kind not in events.KINDS:
                    log_kind = ""
                return self._send(200, _dash_page(store, log_kind))
            if not store.has_credentials():
                return self._send(200, _page("لوحة التحكم",
                                             '<div class="card"><p class="sub">لسه الدخول مش متظبط.</p></div>'))
            return self._send(200, _login_page())

        return self._send(404, "not found", "text/plain; charset=utf-8")

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/tg/"):
            return self._webhook(path)
        store = STATE["store"]

        if path == "/setup":
            form = self._form()
            tok = (form.get("t") or [""])[0]
            if not store.check_setup_token(tok):
                return self._send(404, "not found", "text/plain; charset=utf-8")
            user = (form.get("user") or [""])[0].strip()
            pw = (form.get("pass") or [""])[0]
            pw2 = (form.get("pass2") or [""])[0]
            if not user or len(pw) < 8 or pw != pw2:
                return self._send(200, _setup_page(tok, "الاسم مطلوب، وكلمة السر 8 حروف على الأقل ومتطابقة.", user))
            store.set_credentials(user, pw)
            return self._send(303, "", headers=[("Location", "/admin")])

        if path == "/admin/login":
            if self._locked():
                return self._send(429, _login_page("محاولات كتير، استنى 5 دقايق."))
            form = self._form()
            user = (form.get("user") or [""])[0]
            pw = (form.get("pass") or [""])[0]
            if not store.verify_credentials(user, pw):
                self._fail()
                return self._send(401, _login_page("الاسم أو كلمة السر غلط."))
            self._ok()
            sid = store.new_session()
            return self._send(303, "", headers=[
                ("Location", "/admin"),
                ("Set-Cookie", f"dash={sid}; Path=/; Max-Age=2592000; HttpOnly; Secure; SameSite=Lax"),
            ])

        if path == "/admin/logout":
            store.end_session()
            return self._send(303, "", headers=[
                ("Location", "/admin"),
                ("Set-Cookie", "dash=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax"),
            ])

        if path == "/admin/save":
            if not self._authed():
                return self._send(403, _login_page("مش مسموح."))
            form = self._form()
            channels = []
            for i in range(3):
                chat = (form.get(f"chat{i}") or [""])[0].strip()
                url = (form.get(f"url{i}") or [""])[0].strip()
                if not chat:
                    continue
                if chat.startswith("https://t.me/"):
                    chat = "@" + chat.rstrip("/").split("/")[-1]
                if not url and chat.startswith("@"):
                    url = "https://t.me/" + chat.lstrip("@")
                channels.append({"chat": chat, "url": url})
            gate = (form.get("gate_text") or [""])[0].strip() or config.DEFAULT_GATE
            store.set_config(channels, gate)
            return self._send(303, "", headers=[("Location", "/admin")])

        return self._send(404, "not found", "text/plain; charset=utf-8")


    def _webhook(self, path):
        """Telegram delivers updates here. Answer 200 fast; work happens off-thread."""
        store = STATE["store"]
        secret = store.webhook_secret() if store else ""
        given = path[len("/tg/"):]
        if not secret or not hmac_compare(given, secret):
            log.warning("webhook: bad path secret")
            return self._send(403, "no", "text/plain; charset=utf-8")
        header = self.headers.get("X-Telegram-Bot-Api-Secret-Token") or ""
        if not hmac_compare(header, secret):
            log.warning("webhook: bad secret header")
            return self._send(403, "no", "text/plain; charset=utf-8")
        length = min(int(self.headers.get("Content-Length") or 0), 2_000_000)
        raw = self.rfile.read(length)
        try:
            update = json.loads(raw or b"{}")
        except Exception:
            log.warning("webhook: bad json (%s bytes)", len(raw))
            return self._send(200, "ok", "text/plain; charset=utf-8")
        LAST_UPDATE["ts"] = time.time()
        log.info("webhook update id=%s", update.get("update_id"))
        threading.Thread(target=STATE["on_update"], args=(update,), daemon=True).start()
        return self._send(200, "ok", "text/plain; charset=utf-8")


def serve(store, health):
    STATE["store"] = store
    STATE["health"] = health
    httpd = ThreadingHTTPServer(("0.0.0.0", config.PORT), Handler)
    httpd.daemon_threads = True
    log.info("dashboard on :%s", config.PORT)
    httpd.serve_forever()
