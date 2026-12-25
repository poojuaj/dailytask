"""Send an SMS through your own Android phone (SMSGate app) or through Fast2SMS."""
import base64
import json
import urllib.error
import urllib.request

PHONE_CLOUD = "https://api.sms-gate.app/3rdparty/v1"
FAST2SMS = "https://www.fast2sms.com/dev/bulkV2"


def ready(cfg):
    if cfg.get("provider") == "fast2sms":
        return bool(cfg.get("key"))
    return bool(cfg.get("server") and cfg.get("username") and cfg.get("password"))


def send(cfg, phone, text):
    """phone is digits with country code. Raises RuntimeError with the reason if refused."""
    if cfg["provider"] == "fast2sms":
        if not (phone.startswith("91") and len(phone) == 12):
            raise RuntimeError("Fast2SMS sends only to Indian numbers")
        reply = _post(cfg.get("url", FAST2SMS), cfg["key"],
                      {"route": "q", "message": text, "numbers": phone[2:]})
        if not reply.get("return"):
            raise RuntimeError(_reason(reply) or "Fast2SMS refused the message")
    else:
        login = base64.b64encode(f"{cfg['username']}:{cfg['password']}".encode()).decode()
        _post(cfg["server"].rstrip("/") + "/messages", f"Basic {login}",
              {"textMessage": {"text": text}, "phoneNumbers": [f"+{phone}"]})


def _reason(reply):
    message = reply.get("message", "") if isinstance(reply, dict) else ""
    return ", ".join(map(str, message)) if isinstance(message, list) else str(message)


def _post(url, authorization, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
        "Authorization": authorization, "Content-Type": "application/json",
        "User-Agent": "DailyTaskBoard/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as answer:
            raw = answer.read()
    except urllib.error.HTTPError as e:
        try:
            reason = _reason(json.load(e))
        except Exception:
            reason = ""
        if not reason:
            reason = "the username, password or key is wrong" if e.code in (401, 403) else f"error {e.code}"
        raise RuntimeError(reason) from None
    except urllib.error.URLError:  # never connected, so nothing was sent and it is safe to keep trying
        raise ConnectionError("the SMS service or phone could not be reached") from None
    except OSError:
        raise RuntimeError("the SMS service did not answer in time") from None
    try:
        return json.loads(raw)
    except ValueError:
        return {}
