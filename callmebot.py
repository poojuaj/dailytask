"""Free WhatsApp reminders to one number (its owner's own) through callmebot.com."""
import os
import urllib.error
import urllib.request
from urllib.parse import urlencode

URL = os.environ.get("CALLMEBOT_URL", "https://api.callmebot.com/whatsapp.php")


def ready(cfg):
    return bool(cfg.get("phone") and cfg.get("key"))


def send(cfg, text):
    """Raises an error with the reason if the service refuses the message."""
    query = urlencode({"phone": "+" + cfg["phone"], "text": text, "apikey": cfg["key"]})
    req = urllib.request.Request(f"{URL}?{query}", headers={"User-Agent": "DailyTaskBoard/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as answer:
            page = answer.read().decode("utf-8", "replace").lower()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"CallMeBot refused it (error {e.code}). Check the number and API key") from None
    except urllib.error.URLError:  # never connected, so it is safe to keep trying
        raise ConnectionError("CallMeBot could not be reached") from None
    except OSError:
        raise RuntimeError("CallMeBot did not answer in time") from None
    if "queued" not in page and ("invalid" in page or "error" in page):
        raise RuntimeError("CallMeBot refused it. Check the number and API key")
