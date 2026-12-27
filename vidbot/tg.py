import logging
import os
import time

import requests

from . import config

log = logging.getLogger("tg")

API = f"https://api.telegram.org/bot{config.BOT_TOKEN}"
LAST_ERROR = ""


def set_token(token):
    """Late-bind the token when it comes from the state store instead of the environment."""
    global API
    config.BOT_TOKEN = token
    API = f"https://api.telegram.org/bot{token}"


def call(method, timeout=60, attempts=3, **params):
    """Retry transport failures: a cold-started instance drops connections mid-request."""
    last = None
    for i in range(attempts):
        try:
            r = requests.post(f"{API}/{method}", json=params, timeout=timeout)
            data = r.json()
        except Exception as exc:
            last = exc
            log.warning("tg %s transport error (attempt %s/%s): %s", method, i + 1, attempts, exc)
            time.sleep(1.5 * (i + 1))
            continue
        if not data.get("ok"):
            globals()["LAST_ERROR"] = data.get("description") or ""
            code = data.get("error_code")
            if code == 429:
                wait = min(int((data.get("parameters") or {}).get("retry_after") or 3), 30)
                time.sleep(wait)
                continue
            log.warning("tg %s error: %s", method, data.get("description"))
            return None
        globals()["LAST_ERROR"] = ""
        return data.get("result")
    log.warning("tg %s gave up after %s attempts: %s", method, attempts, last)
    return None


def get_me():
    return call("getMe")


def set_webhook(url, secret=""):
    params = {"url": url, "allowed_updates": ["message"], "max_connections": 40}
    if secret:
        params["secret_token"] = secret
    return call("setWebhook", **params)


def get_webhook_info():
    return call("getWebhookInfo") or {}


def delete_webhook():
    return call("deleteWebhook", drop_pending_updates=False)


def set_commands():
    return call("setMyCommands", commands=[
        {"command": "start", "description": "ابدأ"},
        {"command": "help", "description": "طريقة الاستخدام"},
    ])


def send_message(chat_id, text, keyboard=None, reply_to=None):
    params = {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True}
    if keyboard:
        params["reply_markup"] = {"inline_keyboard": keyboard}
    if reply_to:
        params["reply_to_message_id"] = reply_to
        params["allow_sending_without_reply"] = True
    return call("sendMessage", **params)


def edit_message(chat_id, message_id, text):
    return call("editMessageText", chat_id=chat_id, message_id=message_id,
                text=text[:4000], disable_web_page_preview=True)


def get_chat_member(chat_id, user_id):
    return call("getChatMember", chat_id=chat_id, user_id=user_id)


def _post_file(method, field, chat_id, path, filename, mime, data, timeout=900):
    payload = None
    exc_text = None
    for i in range(2):
        try:
            with open(path, "rb") as fh:
                files = {field: (filename, fh, mime)}
                r = requests.post(f"{API}/{method}", data=data, files=files, timeout=timeout)
                payload = r.json()
            break
        except Exception as exc:
            exc_text = str(exc)
            log.warning("tg %s upload error (attempt %s/2): %s", method, i + 1, exc)
            time.sleep(2)
    if payload is None:
        return None, exc_text or "upload failed"
    if not payload.get("ok"):
        return None, payload.get("description") or "unknown error"
    return payload.get("result"), None


def send_video(chat_id, path, caption="", duration=0, width=0, height=0, reply_to=None):
    data = {
        "chat_id": str(chat_id),
        "caption": (caption or "")[:1024],
        "supports_streaming": "true",
        "duration": str(int(duration or 0)),
        "width": str(int(width or 0)),
        "height": str(int(height or 0)),
    }
    if reply_to:
        data["reply_to_message_id"] = str(reply_to)
        data["allow_sending_without_reply"] = "true"
    return _post_file("sendVideo", "video", chat_id, path,
                      os.path.basename(path) or "video.mp4", "video/mp4", data)


def send_document(chat_id, path, caption=""):
    data = {"chat_id": str(chat_id), "caption": (caption or "")[:1024]}
    return _post_file("sendDocument", "document", chat_id, path,
                      os.path.basename(path) or "video.mp4", "application/octet-stream", data)
