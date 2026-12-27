import logging
import os

import requests

from . import config

log = logging.getLogger("tg")

API = f"https://api.telegram.org/bot{config.BOT_TOKEN}"


def set_token(token):
    """Late-bind the token when it comes from the state store instead of the environment."""
    global API
    config.BOT_TOKEN = token
    API = f"https://api.telegram.org/bot{token}"


def call(method, timeout=60, **params):
    try:
        r = requests.post(f"{API}/{method}", json=params, timeout=timeout)
        data = r.json()
    except Exception as exc:
        log.warning("tg %s transport error: %s", method, exc)
        return None
    if not data.get("ok"):
        log.warning("tg %s error: %s", method, data.get("description"))
        return None
    return data.get("result")


def get_me():
    return call("getMe")


def delete_webhook():
    return call("deleteWebhook", drop_pending_updates=False)


def set_commands():
    return call("setMyCommands", commands=[
        {"command": "start", "description": "ابدأ"},
        {"command": "help", "description": "طريقة الاستخدام"},
        {"command": "dashboard", "description": "لينك لوحة التحكم"},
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
    try:
        with open(path, "rb") as fh:
            files = {field: (filename, fh, mime)}
            r = requests.post(f"{API}/{method}", data=data, files=files, timeout=timeout)
            payload = r.json()
    except Exception as exc:
        log.warning("tg %s upload error: %s", method, exc)
        return None, str(exc)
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
