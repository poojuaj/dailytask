"""Background check: when a task's time is up, message the employee and any admin with a saved number."""
import json
import os
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime

import callmebot
import sms
import whatsapp

CHECK_EVERY = float(os.environ.get("ALERT_CHECK_SECONDS", 15))
MAX_TRIES = 3  # so a problem cannot send, or charge for, the same message again and again
SMS_TEXT = 'Hello {name}, time is up for your task "{task}". It was due {due}. Please update it in the task app.'
ONE_TEXT = 'Reminder: time is up for "{task}" ({name}). It was due {due}.'
errors = {"sms": "", "whatsapp": "", "one": ""}
_tries = {}


def reset(channel):
    """Forget old problems after the connection is changed."""
    errors[channel] = ""
    for key in [k for k in _tries if k[0] == channel]:
        del _tries[key]


def setting(con, name, default):
    row = con.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
    return json.loads(row[0]) if row else default


def fill(text, values):
    for word, value in values.items():
        text = text.replace("{" + word + "}", value)
    return text


def check_once(db_path, zone):
    now = datetime.now(zone).strftime("%Y-%m-%dT%H:%M")
    with closing(sqlite3.connect(db_path, timeout=15, isolation_level=None)) as con:
        sms_cfg = setting(con, "sms", {})
        wording = setting(con, "sms_text", SMS_TEXT)
        wa_cfg = whatsapp.settings(db_path)
        channels = []
        if sms_cfg.get("on") and sms.ready(sms_cfg):
            channels.append(("sms", "sms:", sms_cfg.get("since", ""), lambda phone, who, task, due: sms.send(
                sms_cfg, phone, fill(wording, {"name": who, "task": task, "due": due}))))
        if wa_cfg:
            channels.append(("whatsapp", "", "", lambda phone, *values: whatsapp.send(wa_cfg, phone, values)))
        one_cfg = setting(con, "one_number", {})
        if one_cfg.get("on") and callmebot.ready(one_cfg):
            channels.append(("one", "one:", one_cfg.get("since", ""), lambda phone, who, task, due: callmebot.send(
                one_cfg, fill(ONE_TEXT, {"name": who, "task": task, "due": due}))))
        if not channels:
            return
        rows = con.execute("""
            SELECT t.id, t.title, t.due, p.name, r.phone
            FROM tasks t JOIN users p ON p.id = t.assignee AND p.active = 1
            JOIN users r ON r.active = 1 AND r.phone != '' AND (r.id = p.id OR r.role = 'admin')
            WHERE t.status != 'done' AND t.due <= ?""", (now,)).fetchall()
        for channel, prefix, since, send in channels:
            wanted = rows
            if channel == "one":  # one message per task, always to the same number
                wanted = [(*task, one_cfg["phone"]) for task in con.execute("""
                    SELECT t.id, t.title, t.due, p.name FROM tasks t
                    JOIN users p ON p.id = t.assignee AND p.active = 1
                    WHERE t.status != 'done' AND t.due <= ? ORDER BY t.due""", (now,)).fetchall()]
            for task_id, title, due, person, phone in wanted:
                key = (task_id, due, prefix + phone)
                tries = (channel, *key)
                if due < since or _tries.get(tries, 0) >= MAX_TRIES:
                    continue
                if not con.execute("INSERT OR IGNORE INTO alerts VALUES (?,?,?)", key).rowcount:
                    continue  # already sent
                try:
                    send(phone, person, title, f"{datetime.fromisoformat(due):%d %b %Y, %I:%M %p}")
                    errors[channel] = ""
                except Exception as e:
                    con.execute("DELETE FROM alerts WHERE task_id=? AND due=? AND phone=?", key)
                    if not isinstance(e, ConnectionError):  # offline: keep trying until it is back
                        _tries[tries] = _tries.get(tries, 0) + 1
                    errors[channel] = str(e)


def start(db_path, zone):
    def loop():
        while True:
            try:
                check_once(db_path, zone)
            except Exception as e:  # keep checking whatever happens
                print("Alert check failed:", e)
            time.sleep(CHECK_EVERY)
    threading.Thread(target=loop, daemon=True, name="task-alerts").start()
