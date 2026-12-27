import html
import json
import logging
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config, store as store_mod

log = logging.getLogger("web")

STATE = {"store": None, "health": lambda: {}}


def _cookie_token(handler):
    raw = handler.headers.get("Cookie") or ""
    for part in raw.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip() == "dash":
                return v.strip()
    return None


def _page(title, body, extra_head=""):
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
input[type=text],textarea{{width:100%;box-sizing:border-box;background:#0f1216;color:#e7ecf3;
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
code{{background:#0f1216;border:1px solid #2b3542;border-radius:6px;padding:1px 6px;font-size:12px}}
</style>{extra_head}</head><body><div class="wrap">{body}</div></body></html>"""


def _login_page(msg=""):
    body = f"""<h1>لوحة تحكم بوت التحميل</h1>
<div class="card"><p class="sub">{html.escape(msg) or "الدخول بلينك من البوت نفسه."}</p>
<p>الدخول من البوت نفسه بس.</p></div>"""
    return _page("لوحة التحكم", body)


def _dash_page(store):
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
        f"<td>{int(v.get('n') or 0)}</td><td>{html.escape(str(v.get('last') or ''))}</td></tr>"
        for k, v in users[:200]) or '<tr><td colspan="4">لسه محدش استخدم البوت</td></tr>'
    totals = st.get("totals") or {}
    broken = st.get("broken") or {}
    warn = ""
    if broken:
        items = "".join(f"<li><code>{html.escape(k)}</code> — {html.escape(v)}</li>" for k, v in broken.items())
        warn = f"""<div class="card warn"><b>قنوات مش شغالة</b>
<ul>{items}</ul><p class="sub">البوت مش قادر يتأكد من الاشتراك في القنوات دي، فبيسمح بالمرور.
التأكد إن البوت <b>أدمن</b> في القناة.</p></div>"""
    owner = st.get("owner_id") or "—"
    body = f"""<h1>لوحة تحكم بوت التحميل</h1>
<div class="sub">المالك: <code>{html.escape(str(owner))}</code> · البوت: <code>{html.escape(config.PUBLIC_URL or "local")}</code></div>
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
</div>"""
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
        for k, v in (headers or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _authed(self):
        store = STATE["store"]
        return store.check_session(_cookie_token(self))

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/healthz":
            payload = {"ok": True, "ts": int(time.time())}
            payload.update(STATE["health"]() or {})
            return self._send(200, json.dumps(payload), "application/json")
        if path == "/diag":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            tok = (qs.get("t") or [""])[0]
            if not STATE["store"].check_diag(tok):
                return self._send(403, "no", "text/plain; charset=utf-8")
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
        if path in ("/", "/admin"):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            tok = (qs.get("t") or [None])[0]
            store = STATE["store"]
            if tok:
                sid = store.consume_login_token(tok)
                if not sid:
                    return self._send(403, _login_page("اللينك ده استُخدم قبل كده أو انتهت صلاحيته."))
                return self._send(303, "", headers=[
                    ("Location", "/admin"),
                    ("Set-Cookie", f"dash={sid}; Path=/; Max-Age=604800; HttpOnly; Secure; SameSite=Lax"),
                ])
            if self._authed():
                return self._send(200, _dash_page(store))
            return self._send(200, _login_page())
        return self._send(404, "not found", "text/plain; charset=utf-8")

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path != "/admin/save":
            return self._send(404, "not found", "text/plain; charset=utf-8")
        if not self._authed():
            return self._send(403, _login_page("اللينك مش صالح، ابعت /dashboard للبوت تاني."))
        length = min(int(self.headers.get("Content-Length") or 0), 200000)
        raw = self.rfile.read(length).decode("utf-8", "replace")
        form = urllib.parse.parse_qs(raw)
        channels = []
        for i in range(3):
            chat = (form.get(f"chat{i}") or [""])[0].strip()
            url = (form.get(f"url{i}") or [""])[0].strip()
            if not chat:
                continue
            if not url:
                if chat.startswith("@"):
                    url = "https://t.me/" + chat.lstrip("@")
                elif chat.startswith("https://t.me/"):
                    url = chat
            if chat.startswith("https://t.me/"):
                chat = "@" + chat.rstrip("/").split("/")[-1]
            channels.append({"chat": chat, "url": url})
        gate = (form.get("gate_text") or [""])[0].strip() or config.DEFAULT_GATE
        STATE["store"].set_config(channels, gate)
        return self._send(303, "", headers=[("Location", "/admin")])


def serve(store, health):
    STATE["store"] = store
    STATE["health"] = health
    httpd = ThreadingHTTPServer(("0.0.0.0", config.PORT), Handler)
    httpd.daemon_threads = True
    log.info("dashboard on :%s", config.PORT)
    httpd.serve_forever()
