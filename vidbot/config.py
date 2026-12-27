import os


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


BOT_TOKEN = (os.environ.get("BOT_TOKEN") or "").strip()
MAX_UPLOAD_MB = _int("MAX_UPLOAD_MB", 45)
MAX_DURATION_MIN = _int("MAX_DURATION_MIN", 45)
PORT = _int("PORT", 8080)
WORKDIR = os.environ.get("WORKDIR", "/tmp/vidbot")
STATE_FILE = os.environ.get("STATE_FILE", os.path.join(WORKDIR, "state.json"))
PUBLIC_URL = (os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").rstrip("/")
GH_TOKEN = (os.environ.get("GH_TOKEN") or "").strip()
GH_GIST_ID = (os.environ.get("GH_GIST_ID") or "").strip()
COOKIES_FILE = (os.environ.get("COOKIES_FILE") or "").strip()
YT_CLIENTS = (os.environ.get("YT_CLIENTS") or "").strip()
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
OWNER_ID = _int("OWNER_ID", 0)
DIAG_TOKEN = (os.environ.get("DIAG_TOKEN") or "").strip()

DEFAULT_GATE = (
    "عذرًا، البوت بيبعت الفيديو للمشتركين بس.\n"
    "اشترك في القنوات اللي تحت وبعدين ابعت اللينك تاني."
)

WELCOME = (
    "ابعتلي لينك فيديو وأنا هنزّله وأبعتهولك هنا تقدر تحمّله.\n"
    "يوتيوب، تيك توك، إنستجرام، فيسبوك، إكس، ريديت، فيميو وغيرهم."
)

HELP = (
    "طريقة الاستخدام:\n"
    "• ابعت لينك الفيديو على طول.\n"
    "• الحد الأقصى لحجم الملف اللي بيتبعت 45 ميجا، فالفيديوهات الطويلة بتنزل بجودة أقل.\n"
    "• مش بينفع في نتفليكس وشاهد وديزني وأي حاجة مدفوعة أو خاصة.\n\n"
    "أوامر: /start /help /dashboard"
)
