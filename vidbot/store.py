import json
import logging
import os
import secrets
import threading
import time

import requests

from . import config

log = logging.getLogger("store")

GIST_API = "https://api.github.com/gists"


def _default_state():
    return {
        "channels": [],
        "gate_text": config.DEFAULT_GATE,
        "owner_id": None,
        "users": {},
        "totals": {"videos": 0, "gated": 0, "failed": 0},
        "broken": {},
        "dash_session": {},
        "diag_token": "",
        "auth": {},
        "alerts": {},
    }


class Store:
    """Config + usage counters. Lives in a private GitHub gist so it survives restarts."""

    def __init__(self):
        self._lock = threading.RLock()
        self._dirty = False
        self._last_save = 0.0
        self.state = _default_state()
        self._load()

    # ---------- persistence ----------

    def _load(self):
        if config.GH_TOKEN and config.GH_GIST_ID:
            try:
                r = requests.get(
                    f"{GIST_API}/{config.GH_GIST_ID}",
                    headers={"Authorization": f"Bearer {config.GH_TOKEN}",
                             "Accept": "application/vnd.github+json"},
                    timeout=20,
                )
                r.raise_for_status()
                files = r.json().get("files") or {}
                blob = files.get("state.json") or (next(iter(files.values())) if files else None)
                if blob and blob.get("content"):
                    loaded = json.loads(blob["content"])
                    with self._lock:
                        self.state.update(loaded)
                    log.info("state loaded from gist")
                    return
            except Exception as exc:
                log.warning("gist load failed: %s", exc)
        try:
            with open(config.STATE_FILE, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            with self._lock:
                self.state.update(loaded)
            log.info("state loaded from %s", config.STATE_FILE)
        except Exception:
            pass

    def reload_token(self):
        """Re-read just the bot token from the store, so a token fix needs no redeploy."""
        if not (config.GH_TOKEN and config.GH_GIST_ID):
            return None
        try:
            r = requests.get(
                f"{GIST_API}/{config.GH_GIST_ID}",
                headers={"Authorization": f"Bearer {config.GH_TOKEN}",
                         "Accept": "application/vnd.github+json"},
                timeout=20,
            )
            r.raise_for_status()
            files = r.json().get("files") or {}
            blob = files.get("state.json") or {}
            content = json.loads(blob.get("content") or "{}")
            tok = (content.get("bot_token") or "").strip()
            if tok:
                with self._lock:
                    self.state["bot_token"] = tok
                return tok
        except Exception as exc:
            log.warning("token reload failed: %s", exc)
        return None

    def _flush(self):
        with self._lock:
            if not self._dirty:
                return
            payload = json.dumps(self.state, ensure_ascii=False, indent=1)
            self._dirty = False
            self._last_save = time.time()
        try:
            os.makedirs(os.path.dirname(config.STATE_FILE), exist_ok=True)
            tmp = config.STATE_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp, config.STATE_FILE)
        except Exception as exc:
            log.warning("local state write failed: %s", exc)
        if config.GH_TOKEN and config.GH_GIST_ID:
            try:
                requests.patch(
                    f"{GIST_API}/{config.GH_GIST_ID}",
                    headers={"Authorization": f"Bearer {config.GH_TOKEN}",
                             "Accept": "application/vnd.github+json"},
                    json={"files": {"state.json": {"content": payload}}},
                    timeout=25,
                )
            except Exception as exc:
                log.warning("gist save failed: %s", exc)

    def save(self, force=False):
        with self._lock:
            self._dirty = True
            due = force or (time.time() - self._last_save) > 15
        if due:
            self._flush()

    def flush_loop(self):
        while True:
            time.sleep(15)
            try:
                self._flush()
            except Exception:
                log.exception("flush loop")

    # ---------- accessors ----------

    def channels(self):
        with self._lock:
            return [dict(c) for c in self.state.get("channels") or []]

    def gate_text(self):
        with self._lock:
            return self.state.get("gate_text") or config.DEFAULT_GATE

    def owner_id(self):
        with self._lock:
            return self.state.get("owner_id")

    def claim_owner(self, user_id):
        with self._lock:
            if config.OWNER_ID:
                if self.state.get("owner_id") != config.OWNER_ID:
                    self.state["owner_id"] = config.OWNER_ID
                    self._dirty = True
                    self._flush()
                return user_id == config.OWNER_ID
            if not self.state.get("owner_id"):
                self.state["owner_id"] = user_id
                self._dirty = True
                self._flush()
                return True
            return self.state.get("owner_id") == user_id

    def set_config(self, channels, gate_text):
        with self._lock:
            self.state["channels"] = channels
            self.state["gate_text"] = gate_text
            self._dirty = True
            self._flush()

    def should_alert(self, key, seconds=3600):
        """True at most once per window per key, for owner-facing warnings."""
        with self._lock:
            alerts = self.state.setdefault("alerts", {})
            now = time.time()
            last = alerts.get(key) or 0
            if now - last < seconds:
                return False
            alerts[key] = now
            self._dirty = True
        self.save()
        return True

    def mark_broken(self, chat, reason):
        with self._lock:
            broken = self.state.setdefault("broken", {})
            if reason:
                broken[chat] = reason
            else:
                broken.pop(chat, None)
            self._dirty = True

    def broken(self):
        with self._lock:
            return dict(self.state.get("broken") or {})

    def note_user(self, user):
        uid = str(user.get("id"))
        name = user.get("username") and ("@" + user["username"]) or " ".join(
            filter(None, [user.get("first_name"), user.get("last_name")])
        ) or uid
        with self._lock:
            users = self.state.setdefault("users", {})
            rec = users.get(uid) or {"n": 0, "first": _now(), "name": name}
            rec["name"] = name
            rec["last"] = _now()
            users[uid] = rec
            self._dirty = True

    def note_video(self, user):
        self.note_user(user)
        with self._lock:
            uid = str(user.get("id"))
            rec = self.state.setdefault("users", {}).setdefault(
                uid, {"n": 0, "first": _now(), "name": str(uid)})
            rec["n"] = int(rec.get("n") or 0) + 1
            rec["last"] = _now()
            totals = self.state.setdefault("totals", {})
            totals["videos"] = int(totals.get("videos") or 0) + 1
            self._dirty = True
        self.save()

    def note_gated(self):
        with self._lock:
            t = self.state.setdefault("totals", {})
            t["gated"] = int(t.get("gated") or 0) + 1
            self._dirty = True
        self.save()

    def note_failed(self):
        with self._lock:
            t = self.state.setdefault("totals", {})
            t["failed"] = int(t.get("failed") or 0) + 1
            self._dirty = True
        self.save()

    # ---------- dashboard access ----------
    # Username + password (salted PBKDF2 hash), one live session at a time.

    def _auth(self):
        return self.state.setdefault("auth", {})

    def refresh_auth(self):
        """Pull the auth block from the store so an out-of-band setup token is not lost."""
        if not (config.GH_TOKEN and config.GH_GIST_ID):
            return
        try:
            r = requests.get(
                f"{GIST_API}/{config.GH_GIST_ID}",
                headers={"Authorization": f"Bearer {config.GH_TOKEN}",
                         "Accept": "application/vnd.github+json"},
                timeout=20,
            )
            r.raise_for_status()
            files = r.json().get("files") or {}
            content = json.loads((files.get("state.json") or {}).get("content") or "{}")
            remote = content.get("auth") or {}
            with self._lock:
                cur = self.state.setdefault("auth", {})
                for k, v in remote.items():
                    if v:
                        cur[k] = v
        except Exception as exc:
            log.warning("auth refresh failed: %s", exc)

    def has_credentials(self):
        with self._lock:
            a = self._auth()
            return bool(a.get("user") and a.get("hash") and a.get("salt"))

    def set_credentials(self, user, password):
        self.refresh_auth()
        import hashlib
        import secrets
        salt = secrets.token_hex(16)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                     salt.encode("utf-8"), 200_000).hex()
        with self._lock:
            a = self._auth()
            a["user"] = user
            a["salt"] = salt
            a["hash"] = digest
            a["setup_used"] = True
            a.pop("setup_token", None)
            self.state["dash_session"] = {}
            self._dirty = True
        self.save(force=True)

    def verify_credentials(self, user, password):
        import hashlib
        with self._lock:
            a = dict(self._auth())
        if not (a.get("user") and a.get("hash") and a.get("salt")):
            return False
        if (user or "").strip() != a["user"]:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"),
                                     a["salt"].encode("utf-8"), 200_000).hex()
        return hmac_compare(digest, a["hash"])

    def setup_token(self):
        """One-time token that lets the operator set the dashboard password."""
        import secrets
        tok = secrets.token_urlsafe(24)
        with self._lock:
            a = self._auth()
            if a.get("setup_used"):
                return None
            a["setup_token"] = tok
            self._dirty = True
        self.save(force=True)
        return tok

    def check_setup_token(self, tok):
        if not tok:
            return False
        self.refresh_auth()
        with self._lock:
            a = self._auth()
            return bool(a.get("setup_token") and tok == a["setup_token"]
                        and not a.get("setup_used"))

    def new_session(self, days=30):
        import secrets
        sid = secrets.token_urlsafe(24)
        with self._lock:
            self.state["dash_session"] = {"id": sid, "exp": time.time() + days * 86400}
            self._dirty = True
        self.save(force=True)
        return sid

    def check_session(self, sid):
        if not sid:
            return False
        with self._lock:
            s = self.state.get("dash_session") or {}
            return bool(s.get("id") == sid and (s.get("exp") or 0) > time.time())

    def end_session(self):
        with self._lock:
            self.state["dash_session"] = {}
            self._dirty = True
        self.save(force=True)

    def webhook_secret(self):
        """Path secret for the Telegram webhook. Generated once, kept in the state store."""
        with self._lock:
            sec = (self.state.get("webhook_secret") or "").strip()
            if not sec:
                sec = secrets.token_hex(20)
                self.state["webhook_secret"] = sec
                self._dirty = True
                self.save(force=True)
            return sec

    def check_diag(self, tok):
        if not tok:
            return False
        with self._lock:
            stored = self.state.get("diag_token") or ""
        return bool(stored and tok == stored) or bool(config.DIAG_TOKEN and tok == config.DIAG_TOKEN)


def hmac_compare(a, b):
    import hmac
    return hmac.compare_digest(a or "", b or "")


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
