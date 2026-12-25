"""WhatsApp messages.

- link(): opens WhatsApp with the message already typed. Works with no setup.
- send(): sends straight from the app through Meta's WhatsApp Cloud API, once the account
  is connected on the Messages page. alerts.py uses it for automatic overdue messages.
"""
import json
import sqlite3
import urllib.error
import urllib.request
from contextlib import closing
from urllib.parse import quote

def clean_phone(text, country_code="91"):
    """Digits with country code; '' if left empty; None if it is not a phone number."""
    text = text.strip()
    if not text:
        return ""
    digits = "".join(c for c in text if c.isdigit())
    if not text.startswith("+"):
        digits = digits.lstrip("0")
        if len(digits) == 10:
            digits = country_code + digits
    return digits if 11 <= len(digits) <= 15 else None


def link(phone, message):
    return f"https://wa.me/{phone}?text={quote(message)}"


def settings(db_path):
    """The connected Meta account, or None."""
    with closing(sqlite3.connect(db_path, timeout=15)) as con:
        row = con.execute("SELECT value FROM settings WHERE name='whatsapp'").fetchone()
    cfg = json.loads(row[0]) if row else {}
    return cfg if cfg.get("token") and cfg.get("phone_number_id") else None


def send(cfg, phone, values, template="task_overdue"):
    """Send an approved template; values fill {{1}}, {{2}} and so on."""
    body = {
        "messaging_product": "whatsapp", "to": phone, "type": "template",
        "template": {
            "name": template, "language": {"code": cfg.get("language", "en")},
            "components": [{"type": "body", "parameters": [
                # WhatsApp rejects line breaks and long gaps inside a value
                {"type": "text", "text": " ".join(str(v).split())} for v in values]}]}}
    base = cfg.get("api_url", "https://graph.facebook.com/v25.0")
    req = urllib.request.Request(
        f"{base}/{cfg['phone_number_id']}/messages", data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {cfg['token']}", "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=20).close()
    except urllib.error.HTTPError as e:
        try:
            reason = json.load(e)["error"]["message"]
        except Exception:
            reason = f"HTTP {e.code}"
        raise RuntimeError(reason) from None
