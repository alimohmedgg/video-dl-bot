import json, os, sys, threading, time, urllib.request, urllib.parse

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
tok = s2.new_dash_token()
check("dash token valid", s2.check_dash_token(tok) and not s2.check_dash_token("nope"))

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
check("membership cached", len(calls) - n == 1, f"{len(calls)-n}")

config.PORT = 8099
threading.Thread(target=web.serve, args=(s2, lambda: {"poll_age": 1, "jobs": 0}), daemon=True).start()
time.sleep(1.2)
def get(path):
    return urllib.request.urlopen(f"http://127.0.0.1:8099{path}", timeout=5).read().decode()
health = json.loads(get("/healthz"))
check("healthz", health.get("ok") is True and health.get("poll_age") == 1, str(health))
login = get("/admin")
check("login page without token", "لوحة تحكم" in login and 'name="chat0"' not in login)
dash = get(f"/admin?t={tok}")
check("dashboard with token", 'name="chat0"' in dash and "@testchan" in dash and "someone" in dash)
body = urllib.parse.urlencode({"chat0": "@newchan", "url0": "", "chat1": "-1001234567890",
                               "url1": "https://t.me/+abc", "gate_text": "جديد"}).encode()
req = urllib.request.Request("http://127.0.0.1:8099/admin/save", data=body, method="POST")
req.add_header("Cookie", f"dash={tok}")
r = urllib.request.urlopen(req, timeout=5)
check("save accepted", r.status == 200)
saved = s2.channels()
check("channels saved", saved[0]["chat"] == "@newchan" and saved[0]["url"] == "https://t.me/newchan"
      and saved[1]["chat"] == "-1001234567890" and saved[1]["url"] == "https://t.me/+abc",
      json.dumps(saved, ensure_ascii=False))
check("gate text saved", s2.gate_text() == "جديد")
check("human size", dl.human(45 * 1024 * 1024) == "45.0 MB", dl.human(45*1024*1024))

print(f"\n{ok} passed, {bad} failed")
sys.exit(1 if bad else 0)
