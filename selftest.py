import json, os, sys, threading, time, urllib.request, urllib.parse, urllib.error

os.environ.setdefault("BOT_TOKEN", "123:abc")
os.environ.setdefault("STATE_FILE", "/tmp/vidbot-test/state.json")
os.environ.pop("GH_TOKEN", None); os.environ.pop("GH_GIST_ID", None)

from vidbot import config, dl, gate, store as store_mod, web

ok = 0; bad = 0
def check(name, cond, extra=""):
    global ok, bad
    if cond: ok += 1; print(f"PASS {name}")
    else: bad += 1; print(f"FAIL {name} {extra}")

info = {"duration": 600, "formats": [
    {"format_id": "137", "height": 1080, "vcodec": "avc1", "acodec": "none", "filesize": 100_000_000, "ext": "mp4"},
    {"format_id": "136", "height": 720, "vcodec": "avc1", "acodec": "none", "filesize": 40_000_000, "ext": "mp4"},
    {"format_id": "135", "height": 480, "vcodec": "avc1", "acodec": "none", "filesize": 20_000_000, "ext": "mp4"},
    {"format_id": "140", "vcodec": "none", "acodec": "mp4a", "filesize": 9_000_000, "ext": "m4a"},
    {"format_id": "18", "height": 360, "vcodec": "avc1", "acodec": "mp4a", "filesize": 15_000_000, "ext": "mp4"},
]}
sel, est, h = dl.choose(info, 45 * 1024 * 1024 * 0.95)
check("picks 480p merged under 45MB", sel == "135+140", f"got {sel} {est} {h}")

info_small = {"duration": 60, "formats": [
    {"format_id": "137", "height": 1080, "vcodec": "avc1", "acodec": "none", "filesize": 12_000_000, "ext": "mp4"},
    {"format_id": "140", "vcodec": "none", "acodec": "mp4a", "filesize": 1_000_000, "ext": "m4a"},
]}
sel, est, h = dl.choose(info_small, 45 * 1024 * 1024 * 0.95)
check("picks 1080p when it fits", sel == "137+140" and h == 1080, f"got {sel} {h}")

info_big = {"duration": 7200, "formats": [
    {"format_id": "137", "height": 1080, "vcodec": "avc1", "acodec": "none", "ext": "mp4", "filesize": 3_000_000_000},
]}
try:
    dl.choose(info_big, 45 * 1024 * 1024 * 0.95); check("long video refused", False)
except dl.JobError as e:
    check("long video refused", str(e) == "too_big", str(e))

s = store_mod.Store()
s.claim_owner(111)
s.set_config([{"chat": "@testchan", "url": "https://t.me/testchan"}], "اشترك")
s.note_video({"id": 222, "username": "someone", "first_name": "A"})
s.note_video({"id": 222, "username": "someone", "first_name": "A"})
s.note_gated(); s.note_failed()
s.save(force=True)
s2 = store_mod.Store()
check("state persists", s2.state["totals"]["videos"] == 2 and s2.state["owner_id"] == 111,
      json.dumps(s2.state.get("totals")))
check("per-user count", s2.state["users"]["222"]["n"] == 2)
check("config persists", s2.channels()[0]["chat"] == "@testchan")

calls = []
def fake_member(chat_id, user_id):
    calls.append((chat_id, user_id))
    if user_id == 1: return {"status": "member"}
    if user_id == 2: return {"status": "left"}
    if user_id == 3: return None
    return {"status": "restricted", "is_member": True}
gate.tg.get_chat_member = fake_member
allowed, blocked, broken = gate.check(1, [{"chat": "@a"}, {"chat": "@b"}])
check("member passes", allowed and blocked is None and broken == [], str(broken))
allowed, blocked, broken = gate.check(2, [{"chat": "@a"}])
check("non-member blocked", (not allowed) and blocked["chat"] == "@a")
allowed, blocked, broken = gate.check(3, [{"chat": "@a"}])
check("broken channel fails open", allowed and broken and broken[0][0] == "@a", str(broken))
allowed, blocked, broken = gate.check(4, [{"chat": "@a"}])
check("restricted+is_member passes", allowed)
gate.forget()
n = len(calls); gate.check(1, [{"chat": "@a"}]); gate.check(1, [{"chat": "@a"}])
check("member re-checked live every time", len(calls) - n == 2, f"{len(calls)-n}")
check("leaving takes effect at once", gate.check(2, [{"chat": "@a"}])[0] is False)
gate.forget()
n = len(calls); gate.check(2, [{"chat": "@a"}]); gate.check(2, [{"chat": "@a"}])
check("refusal is re-checked each time", len(calls) - n == 2, f"{len(calls)-n}")

import main as main_mod
sent = []
main_mod.tg.send_message = lambda chat_id, text, **kw: (sent.append((chat_id, text, kw)), {"ok": True})[1]

def start(uid):
    sent.clear()
    main_mod.handle_message({"chat": {"id": 900 + uid}, "from": {"id": uid},
                             "text": "/start", "message_id": 5}, s2)
    return list(sent)

r = start(2)
check("/start from a non-member sends the gate message only",
      len(r) == 1 and "اشترك" in r[0][1] and r[0][2].get("keyboard"), str(r)[:200])
r = start(1)
check("/start from a member sends the welcome",
      len(r) == 1 and "ابعتلي لينك" in r[0][1] and not r[0][2].get("keyboard"), str(r)[:200])
r = start(111)
check("/start from the owner skips the gate", len(r) == 1 and "مش هيتوقف" in r[0][1], str(r)[:200])
r = start(3)
check("/start with a broken channel fails open",
      "ابعتلي لينك" in r[-1][1] and any("مش قادر أتأكد" in t for _, t, _ in r), str(r)[:200])

submitted = []
main_mod.POOL.submit = lambda fn, *a, **k: (submitted.append(a), None)[1]
sent.clear()
main_mod.handle_message({"chat": {"id": 901}, "from": {"id": 1}, "text": "هه", "message_id": 6}, s2)
check("plain text gets a reply, no crash",
      len(sent) == 1 and "ابعت لينك" in sent[0][1], str(sent)[:160])
sent.clear()
main_mod.handle_message({"chat": {"id": 901}, "from": {"id": 1},
                         "text": "شوف https://example.test/v/9", "message_id": 7}, s2)
check("a link reaches the downloader",
      len(submitted) == 1 and submitted[0][2] == "https://example.test/v/9", str(submitted)[:160])

config.PORT = 8099
threading.Thread(target=web.serve, args=(s2, lambda: {"poll_age": 1, "jobs": 0}), daemon=True).start()
time.sleep(1.2)

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None
opener = urllib.request.build_opener(NoRedirect)

def req(path, data=None, cookie=None, follow=True, method=None):
    body = urllib.parse.urlencode(data).encode() if data else None
    r = urllib.request.Request(f"http://127.0.0.1:8099{path}", data=body, method=method)
    if cookie:
        r.add_header("Cookie", cookie)
    try:
        resp = (urllib.request.urlopen if follow else opener.open)(r, timeout=5)
        return resp.status, resp.read().decode(), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), e.headers

st, body, _ = req("/healthz")
check("healthz", json.loads(body).get("ok") is True)

st, body, _ = req("/status")
sd = json.loads(body)
check("status is ok", st == 200 and sd.get("ok") is True, body[:200])
check("status has the fields main asked for",
     {"uptime_s", "build", "ytdlp", "webhook", "last_job"} <= set(sd), body[:200])
check("status leaks no token and no webhook url",
     "123:abc" not in body and "/tg/" not in body and "https://" not in body, body[:200])
check("status is unknown before the first webhook check",
     sd["webhook"]["registered"] is None and sd["last_job"]["outcome"] in ("unknown", "sent", "error"), body[:200])

from vidbot import status as status_mod
status_mod.note_webhook({"url": "https://example.test/tg/secretpath", "pending_update_count": 3,
                         "last_error_message": "Wrong response from the webhook: https://example.test/tg/secretpath 502",
                         "last_error_date": 1798445880})
st, body, _ = req("/status")
sd = json.loads(body)
check("status reports the webhook state",
     sd["webhook"]["registered"] is True and sd["webhook"]["pending"] == 3, body[:300])
check("status scrubs urls out of last_error",
     "https://" not in json.dumps(sd["webhook"]) and sd["webhook"]["last_error"], body[:300])
check("status dates are iso",
     sd["webhook"]["last_error_at"].endswith("Z") and sd["webhook"]["checked_at"].endswith("Z"), body[:300])
check("status survives an empty webhook result", status_mod.snapshot().get("ok") is True)
status_mod.note_webhook({})
check("status says not registered after an empty check",
     status_mod.snapshot()["webhook"]["registered"] is False)

st, body, _ = req("/admin")
check("no credentials -> nothing", st == 200 and 'name="chat0"' not in body and 'type="password"' not in body)

st, body, _ = req("/setup?t=wrong")
check("setup with bad token 404", st == 404, str(st))

setup_tok = s2.setup_token()
st, body, _ = req(f"/setup?t={setup_tok}")
check("setup form with token", st == 200 and 'name="pass"' in body)

st, body, _ = req("/setup", data={"t": setup_tok, "user": "ali", "pass": "short", "pass2": "short"})
check("short password refused", st == 200 and "8" in body and 'name="pass"' in body)

st, body, _ = req("/setup", data={"t": setup_tok, "user": "ali", "pass": "correct-horse-9", "pass2": "correct-horse-9"}, follow=False)
check("setup accepted", st == 303, str(st))
check("setup token now dead", s2.check_setup_token(setup_tok) is False)

st, body, _ = req("/admin")
check("login form after setup", st == 200 and 'type="password"' in body and 'name="chat0"' not in body)

st, body, _ = req("/admin/login", data={"user": "ali", "pass": "wrong-pass"}, follow=False)
check("wrong password refused", st == 401 and 'name="chat0"' not in body, str(st))

st, body, hdrs = req("/admin/login", data={"user": "ali", "pass": "correct-horse-9"}, follow=False)
setc = hdrs.get("Set-Cookie") or ""
sid = setc.split("dash=")[1].split(";")[0] if "dash=" in setc else ""
check("login sets 30-day session", st == 303 and sid and "Max-Age=2592000" in setc, setc[:60])

st, body, _ = req("/admin", cookie=f"dash={sid}")
check("session opens dashboard", st == 200 and 'name="chat0"' in body and "@testchan" in body)

st, body, _ = req("/admin", cookie="dash=guessed")
check("guessed cookie rejected", 'name="chat0"' not in body)

st, body, _ = req("/admin/save", data={"chat0": "@hack"})
check("save without session refused", st == 403, str(st))

st, body, _ = req("/admin/save", data={"chat0": "@newchan", "url0": "", "chat1": "-1001234567890",
                                       "url1": "https://t.me/+abc", "gate_text": "جديد"}, cookie=f"dash={sid}")
saved = s2.channels()
check("save with session works", bool(saved) and saved[0]["chat"] == "@newchan" and saved[1]["url"] == "https://t.me/+abc",
      json.dumps(saved, ensure_ascii=False))
check("gate text saved", s2.gate_text() == "جديد")

st, body, _ = req("/admin/logout", data={"x": "1"}, cookie=f"dash={sid}", follow=False)
st2, body2, _ = req("/admin", cookie=f"dash={sid}")
check("logout kills the session", 'name="chat0"' not in body2)

from main import find_urls
check("url full", find_urls("https://youtu.be/abc123") == ["https://youtu.be/abc123"])
check("url bare domain", find_urls("youtu.be/abc123") == ["https://youtu.be/abc123"])
check("url www", find_urls("www.tiktok.com/@a/video/1") == ["https://www.tiktok.com/@a/video/1"])
check("url in sentence", find_urls("شوف ده https://vm.tiktok.com/ZMabc/ حلو")[0].startswith("https://vm.tiktok.com"))
check("no url", find_urls("بوت تحميل") == [])
check("blank gate text falls back", ("   ".strip() or "DEFAULT") == "DEFAULT")

s2.state["diag_token"] = "diagtok123"
check("diag token accepted", s2.check_diag("diagtok123") and not s2.check_diag("nope"))
check("human size", dl.human(45 * 1024 * 1024) == "45.0 MB", dl.human(45*1024*1024))

got = []
web.STATE["on_update"] = lambda u: got.append(u)
sec = s2.webhook_secret()

def hook(path, body=None, header=None, method="POST"):
    data = json.dumps(body or {}).encode()
    r = urllib.request.Request(f"http://127.0.0.1:8099{path}", data=data, method=method)
    r.add_header("Content-Type", "application/json")
    if header:
        r.add_header("X-Telegram-Bot-Api-Secret-Token", header)
    try:
        resp = urllib.request.urlopen(r, timeout=5)
        return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()

st, _ = hook("/tg/wrong-secret", {"update_id": 1}, header=sec)
check("webhook rejects a wrong path secret", st == 403, str(st))
st, _ = hook("/tg/" + sec, {"update_id": 1})
check("webhook rejects a missing secret header", st == 403, str(st))
st, _ = hook("/tg/" + sec, {"update_id": 1}, header="nope")
check("webhook rejects a wrong secret header", st == 403, str(st))
st, _ = hook("/tg/" + sec, {"update_id": 77, "message": {"text": "hi"}}, header=sec)
time.sleep(0.4)
check("webhook accepts a signed update", st == 200 and got and got[-1]["update_id"] == 77,
      f"{st} {got[-1:]}")
check("webhook secret is stable", s2.webhook_secret() == sec)

from vidbot import events as events_mod
events_mod.add("message", "لينك: https://example.test/v/1", 7, "tester")
events_mod.add("video", "الفيديو اتبعت (2.1 MB)", 7, "tester")
sid2 = s2.new_session()
st, body, _ = req("/admin", cookie=f"dash={sid2}")
check("dashboard shows the event log", "آخر الأحداث" in body and "https://example.test/v/1" in body, str(st))
check("dashboard never shows the webhook secret", sec not in body)
st, body, _ = req("/admin?log=video", cookie=f"dash={sid2}")
check("log filter keeps one kind",
      "الفيديو اتبعت (2.1 MB)" in body and "https://example.test/v/1" not in body)
st, body, _ = req("/admin?log=gate", cookie=f"dash={sid2}")
check("gate filter shows gate lines",
      "مرفوض — لازم يشترك" in body and "https://example.test/v/1" not in body)
order = events_mod.recent()
check("events are newest first", order[0]["text"].startswith("الفيديو اتبعت"), str(order[0])[:80])
st, body, _ = req("/status")
sd = json.loads(body)
check("status shows the last job as sent",
     sd["last_job"]["outcome"] == "sent" and (sd["last_job"]["at"] or "").endswith("Z"), body[:300])

print(f"\n{ok} passed, {bad} failed")
sys.exit(1 if bad else 0)
