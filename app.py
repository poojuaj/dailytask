"""Daily Task Board - run with: streamlit run app.py"""
import hashlib
import hmac
import io
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import date, datetime, time as dtime, timedelta
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st
from PIL import Image, ImageOps

import alerts
import callmebot
import report
import robot
import sms
import whatsapp

TIMEZONE = "Asia/Kolkata"
DB_PATH = os.environ.get("TASKS_DB", str(Path(__file__).parent / "tasks.db"))
STATUSES = {"todo": "To do", "doing": "In progress", "done": "Completed"}
PRIORITIES = ["High", "Normal", "Low"]
MIN_PASSWORD = 4
RECENT_DAYS = 7
MESSAGES = False  # True brings back the WhatsApp and SMS parts (Messages page, buttons, mobile numbers)
STATIC = Path(__file__).parent / "static"
SNOW = {"auto": "In December only", "on": "Always", "off": "Never"}
CLARITY = {"Soft": 0.9, "Medium": 0.78, "Clear": 0.64}  # how solid the white panel over the picture is
OVERDUE_TEXT = ('Hello {name}, your task "{task}" is overdue by {late}. It was due {due}. '
                "Please update it in the task app.")


def now() -> datetime:
    return datetime.now(ZoneInfo(TIMEZONE)).replace(tzinfo=None, second=0, microsecond=0)


def today() -> date:
    return now().date()


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M")


# ---------------------------------------------------------------- database

@contextmanager
def db():
    con = sqlite3.connect(DB_PATH, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        with con:  # commits, or rolls back on error
            yield con
    finally:
        con.close()


def init_db():
    with db() as con:
        first_badges = not con.execute("SELECT 1 FROM sqlite_master WHERE name='badges'").fetchone()
        con.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            username TEXT NOT NULL UNIQUE,
            password TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
            active INTEGER NOT NULL DEFAULT 1,
            failed INTEGER NOT NULL DEFAULT 0,
            locked_until REAL NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY,
            title TEXT NOT NULL,
            details TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            assignee INTEGER NOT NULL REFERENCES users(id),
            created_by INTEGER NOT NULL REFERENCES users(id),
            priority TEXT NOT NULL DEFAULT 'Normal',
            status TEXT NOT NULL DEFAULT 'todo',
            due TEXT NOT NULL,
            done_on TEXT
        );
        CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS badges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER, user_id INTEGER NOT NULL REFERENCES users(id),
            kind TEXT NOT NULL CHECK (kind IN ('earned', 'lost')),
            title TEXT NOT NULL, at TEXT NOT NULL, shown INTEGER NOT NULL DEFAULT 0,
            UNIQUE (task_id, kind)
        );
        CREATE TABLE IF NOT EXISTS alerts (
            task_id INTEGER, due TEXT, phone TEXT, PRIMARY KEY (task_id, due, phone)
        );
        """)
        # Upgrade a database made by the first version of the app
        for table, column in [("users", "emp_id TEXT NOT NULL DEFAULT ''"),
                              ("users", "designation TEXT NOT NULL DEFAULT ''"),
                              ("users", "phone TEXT NOT NULL DEFAULT ''"),
                              ("tasks", "updated_at TEXT"), ("tasks", "expected TEXT"), ("tasks", "created_at TEXT")]:
            have = [row["name"] for row in con.execute(f"PRAGMA table_info({table})")]
            if column.split()[0] not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
        con.execute("UPDATE tasks SET due = due || 'T23:59' WHERE length(due) = 10")
        con.execute("UPDATE tasks SET done_on = done_on || 'T00:00' WHERE length(done_on) = 10")
        if first_badges:  # count past work, but do not show a pop-up for each old task
            sync_badges(con)
            con.execute("UPDATE badges SET shown=1")
        if not con.execute("SELECT 1 FROM users WHERE username='admin'").fetchone():
            con.execute("INSERT INTO users (name, username, password, role) VALUES (?,?,?,?)",
                        ("Admin", "admin", hash_password("admin"), "admin"))


def sync_badges(con=None):
    """One badge for each task finished before its due time; one lost for each task that went past it.

    Badges are written down once per task, so changing a due date later does not hide a lost badge.
    """
    if con is None:
        with db() as con:
            return sync_badges(con)
    con.execute("DELETE FROM badges WHERE kind='earned' AND task_id IN (SELECT id FROM tasks WHERE status != 'done')")
    con.execute("""INSERT OR IGNORE INTO badges (task_id, user_id, kind, title, at)
                   SELECT id, assignee, 'earned', title, done_on FROM tasks
                   WHERE status = 'done' AND done_on < due ORDER BY done_on""")
    con.execute("""INSERT OR IGNORE INTO badges (task_id, user_id, kind, title, at)
                   SELECT id, assignee, 'lost', title, due FROM tasks
                   WHERE due <= CASE WHEN status = 'done' THEN done_on ELSE ? END ORDER BY due""", (stamp(now()),))


def leaderboard():
    """Active employees, best first. Equal scores share a position."""
    rows = query("""SELECT u.id, u.name, u.emp_id, u.designation,
                      COALESCE(SUM(b.kind = 'earned'), 0) AS earned, COALESCE(SUM(b.kind = 'lost'), 0) AS lost,
                      COALESCE(SUM(b.kind = 'earned' AND substr(b.at, 1, 10) = ?), 0) AS today
                    FROM users u LEFT JOIN badges b ON b.user_id = u.id
                    WHERE u.active = 1 AND u.role = 'member' GROUP BY u.id""", (today().isoformat(),))
    best_today = max((p["today"] for p in rows), default=0)
    for p in rows:
        p["badges"] = max(p["earned"] - p["lost"], 0)
        p["star"] = best_today > 0 and p["today"] == best_today
    rows.sort(key=lambda p: (-p["badges"], -p["earned"], p["name"].lower()))
    for i, p in enumerate(rows):
        above = rows[i - 1] if i else None
        same = above and (above["badges"], above["earned"]) == (p["badges"], p["earned"])
        p["rank"] = above["rank"] if same else i + 1
    return rows


def delete_task(task_id, by_admin):
    with db() as con:
        sync_badges(con)
        if by_admin:  # the admin removing a task also cancels the badge it cost
            con.execute("DELETE FROM badges WHERE task_id=? AND kind='lost'", (task_id,))
        con.execute("UPDATE badges SET task_id=NULL WHERE task_id=?", (task_id,))
        con.execute("DELETE FROM alerts WHERE task_id=?", (task_id,))
        con.execute("DELETE FROM tasks WHERE id=?", (task_id,))


def query(sql, args=()):
    with db() as con:
        return [dict(r) for r in con.execute(sql, args)]


def run(sql, args=()):
    with db() as con:
        return con.execute(sql, args).rowcount


def get_setting(name, default):
    rows = query("SELECT value FROM settings WHERE name=?", (name,))
    return json.loads(rows[0]["value"]) if rows else default


def save_setting(name, value):
    run("INSERT INTO settings VALUES (?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",
        (name, json.dumps(value)))


# ---------------------------------------------------------------- accounts

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)
    return f"{salt.hex()}:{digest.hex()}"


def password_ok(password: str, stored: str) -> bool:
    salt, digest = stored.split(":")
    test = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000)
    return hmac.compare_digest(test.hex(), digest)


def create_user(username, password, role, phone):
    # The employee fills in their real name on the profile page
    run("INSERT INTO users (name, username, password, role, phone) VALUES (?,?,?,?,?)",
        (username, username, hash_password(password), role, phone))


def set_password(user_id, password):
    run("UPDATE users SET password=?, failed=0, locked_until=0 WHERE id=?",
        (hash_password(password), user_id))


def sign_in(username, password, role):
    """Returns (user, error message)."""
    wrong = "That username or password is not right. Check both and try again."
    rows = query("SELECT * FROM users WHERE username=? AND active=1", (username.strip().lower(),))
    if not rows:
        return None, wrong
    user = rows[0]
    if user["locked_until"] > time.time():
        return None, "Too many wrong tries. Wait 5 minutes, or ask your admin to reset your password."
    if not password_ok(password, user["password"]):
        run("""UPDATE users SET
                 locked_until = CASE WHEN failed >= 4 THEN ? ELSE 0 END,
                 failed = CASE WHEN failed >= 4 THEN 0 ELSE failed + 1 END
               WHERE id=?""", (time.time() + 300, user["id"]))
        return None, wrong
    run("UPDATE users SET failed=0, locked_until=0 WHERE id=?", (user["id"],))
    if user["role"] != role:
        return None, ("This is an admin login. Go back and choose Admin login." if role == "member"
                      else "This is an employee login. Go back and choose Employee login.")
    return user, None


def remember(user_id):
    user = query("SELECT * FROM users WHERE id=?", (user_id,))[0]
    st.session_state.user_id = user["id"]
    st.session_state.stamp = user["password"]


def current_user():
    """Re-read every run, so a password reset or removed access applies at once."""
    rows = query("SELECT * FROM users WHERE id=? AND active=1", (st.session_state.get("user_id"),))
    if rows and rows[0]["password"] == st.session_state.get("stamp"):
        return rows[0]
    return None


# ---------------------------------------------------------------- tasks

def get_tasks(assignee=None):
    sql = """SELECT t.*, u.name AS person, u.emp_id, u.phone, c.name AS creator
             FROM tasks t JOIN users u ON u.id = t.assignee JOIN users c ON c.id = t.created_by"""
    rows = query(sql + " WHERE t.assignee=?", (assignee,)) if assignee else query(sql)
    for t in rows:
        for field in ("due", "done_on", "updated_at", "expected", "created_at"):
            t[field] = datetime.fromisoformat(t[field]) if t[field] else None
        t["late"] = t["status"] != "done" and t["due"] <= now()
    rows.sort(key=board_order)
    return rows


def updated_today(t):
    return bool(t["updated_at"]) and t["updated_at"].date() == today()


def board_order(t):
    """New tasks first (latest on top), then tasks updated today, then the rest.

    The last two groups run High, Normal, Low, then by due date.
    """
    if t["status"] == "todo" and not t["updated_at"] and t["created_at"] and t["created_at"].date() == today():
        return (0, -t["id"])
    return (1 if updated_today(t) else 2, PRIORITIES.index(t["priority"]), t["due"], t["id"])


def may_touch(user, task):
    return user["role"] == "admin" or task["assignee"] == user["id"]


def may_edit(user, task):
    return user["role"] == "admin" or (
        task["assignee"] == user["id"] and task["created_by"] == user["id"])


def update_time(user, task):
    """Only the employee's own changes count as an update; admin changes keep the old time."""
    return stamp(now()) if task["assignee"] == user["id"] else task["updated_at"]


def move_task(task_id, status):
    user = current_user()
    rows = query("SELECT * FROM tasks WHERE id=?", (task_id,))
    if not user or not rows or not may_touch(user, rows[0]):
        st.toast("That task has changed or was removed.")
        return
    run("UPDATE tasks SET status=?, done_on=?, updated_at=? WHERE id=?",
        (status, stamp(now()) if status == "done" else None, update_time(user, rows[0]), task_id))
    sync_badges()
    st.toast(f"Moved to {STATUSES[status]}")


# ---------------------------------------------------------------- look

CSS = """
<style>
.block-container {max-width: 1180px; padding-top: 4.5rem;}
[class*="st-key-card_"] {background:#fff; border:1px solid #D9E0EA; border-left:5px solid #9AA8BC;
  border-radius:10px; padding:.8rem .9rem; gap:.6rem;}
[class*="st-key-card_overdue_"] {background:#FFF1F0; border-color:#F3B8B3; border-left-color:#C62828;}
[class*="st-key-card_today_"] {background:#FFF8E6; border-color:#EFD79A; border-left-color:#B87503;}
[class*="st-key-card_done_"] {border-left-color:#2E7D4F;}
@media (prefers-reduced-motion: no-preference) {
  [class*="st-key-card_overdue_"] {animation:glow 1.6s ease-in-out infinite;}
}
@keyframes glow {50% {box-shadow:0 0 0 5px rgba(198,40,40,.28);}}
.t-title {font-weight:650; font-size:1rem; line-height:1.35; overflow-wrap:anywhere;}
.t-text {font-size:.9rem; color:#45526A; margin-top:.25rem; white-space:pre-wrap; overflow-wrap:anywhere;}
.t-meta {font-size:.85rem; color:#526079; margin-top:.35rem;}
.tag {display:inline-block; font-size:.8rem; font-weight:650; border-radius:5px; padding:.1rem .45rem;
  margin:0 .3rem .35rem 0; background:#E8EDF4; color:#3A475C;}
.tag.overdue {background:#C62828; color:#fff;} .tag.today {background:#8A5700; color:#fff;}
.tag.done {background:#DDF1E4; color:#1D5E39;} .tag.high {background:#fff; color:#A61B1B; border:1px solid #E3A09B;}
.col-head {display:flex; justify-content:space-between; font-weight:700; font-size:1.05rem;
  border-bottom:3px solid #9AA8BC; padding-bottom:.35rem;}
.col-head.doing {border-color:#2563EB;} .col-head.done {border-color:#2E7D4F;}
.good {background:#DDF1E4; color:#1D5E39; border-radius:10px; padding:.85rem 1.1rem;}
.corner {float:right; font-size:.8rem; color:#526079; margin-left:.5rem; padding-top:.1rem;}
.last {text-align:right; font-size:.9rem; color:#526079;} .last b {color:#1B2434;}
.leaders {display:flex; flex-wrap:wrap; gap:8px; align-items:center;}
.leader {display:flex; align-items:center; gap:8px; background:#fff; border:1px solid #D9E0EA; border-radius:10px;
  padding:6px 12px 6px 8px; font-size:.92rem; color:#1B2434; max-width:100%;}
.leader .name {font-weight:650; overflow-wrap:anywhere;} .leader .sub {color:#526079; font-size:.85rem;}
.rank {flex:none; width:26px; height:26px; border-radius:50%; background:#E8EDF4; display:grid; place-items:center;
  font-weight:700; font-size:.85rem;}
.leader.first {background:#FFF3CC; border:2px solid #D9A400;} .leader.first .rank {background:#F2C230;}
.leader.me {box-shadow:0 0 0 2px #2563EB;}
.count {font-weight:700; white-space:nowrap;} .count i {color:#B87503; font-style:normal;}
.star {background:#1D5E39; color:#fff; border-radius:5px; padding:.1rem .45rem; font-size:.8rem; font-weight:650; white-space:nowrap;}
.board .leader {width:100%; padding:10px 14px; margin-bottom:8px;} .board .grow {flex:1; min-width:0;}
.empty {color:#526079; border:1px dashed #BAC5D4; border-radius:10px; padding:1rem; text-align:center; font-size:.92rem;}
</style>
"""


# Two layers of flakes that slide down by exactly one tile, so the loop has no visible jump
CHRISTMAS_CSS = """
<style>
.stApp {isolation:isolate; background:linear-gradient(#BCD3EB, #D3E2F2);}
.stApp > header, [data-testid="stHeader"] {background:rgba(200,219,238,.96);}
.stApp::before, .stApp::after {content:""; position:fixed; left:0; right:0; top:-480px; bottom:0; z-index:-1;
  pointer-events:none; background-size:420px 480px; will-change:transform;}
.stApp::before {background-image:
  radial-gradient(circle 4px at 60px 50px, #fff 85%, transparent), radial-gradient(circle 3px at 210px 140px, #fff 80%, transparent),
  radial-gradient(circle 5px at 340px 260px, #fff 85%, transparent), radial-gradient(circle 3px at 120px 330px, #fff 80%, transparent),
  radial-gradient(circle 4px at 270px 430px, #fff 85%, transparent);}
.stApp::after {opacity:.85; background-size:310px 480px; background-image:
  radial-gradient(circle 2px at 30px 90px, #fff 80%, transparent), radial-gradient(circle 2px at 150px 30px, #fff 80%, transparent),
  radial-gradient(circle 2.5px at 250px 190px, #fff 80%, transparent), radial-gradient(circle 2px at 90px 250px, #fff 80%, transparent),
  radial-gradient(circle 2px at 200px 340px, #fff 80%, transparent), radial-gradient(circle 2.5px at 40px 420px, #fff 80%, transparent);}
@media (prefers-reduced-motion: no-preference) {
  .stApp::before {animation:snow 16s linear infinite;} .stApp::after {animation:snow 27s linear infinite;}
}
@keyframes snow {to {transform:translateY(480px);}}
[data-testid="stCaptionContainer"], .last {color:#3A475C; opacity:1;}
[data-testid="stCaptionContainer"] * {color:#3A475C; opacity:1;}
[data-testid="stForm"], [data-testid="stMetric"], .empty {background:rgba(255,255,255,.82);}
</style>
"""


def is_christmas():
    choice = get_setting("snow", "auto")
    d = today()
    return choice == "on" or (choice == "auto" and (d.month == 12 or (d.month == 1 and d.day <= 6)))


def theme_css():
    theme = get_setting("theme", None)
    if not theme or not (STATIC / theme["file"]).exists():
        return ""
    panel = f"rgba(255,255,255,{CLARITY[theme['clarity']]})"
    return f"""<style>
.stApp {{isolation:isolate; background:#D3E2F2 url("app/static/{theme['file']}") center / cover no-repeat fixed;}}
.stApp > header, [data-testid="stHeader"] {{background:rgba(255,255,255,.88);}}
.block-container {{background:{panel}; border-radius:16px; padding:1.5rem 1.75rem 2.5rem; margin:5rem auto 7rem;
  width:calc(100% - 2rem);}}
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] *, .last {{color:#1B2434; opacity:1;}}
[data-testid="stForm"], [data-testid="stMetric"], .empty {{background:rgba(255,255,255,.85);}}
</style>"""


def save_theme_picture(upload, clarity):
    """Shrink the picture so pages stay fast. Raises an error if it is not a usable image."""
    picture = ImageOps.exif_transpose(Image.open(upload))
    picture.thumbnail((1920, 1920))
    if picture.mode in ("RGBA", "LA", "P"):  # put transparent pictures on white
        picture = picture.convert("RGBA")
        picture = Image.alpha_composite(Image.new("RGBA", picture.size, "white"), picture)
    data = io.BytesIO()
    picture.convert("RGB").save(data, "JPEG", quality=82)
    STATIC.mkdir(exist_ok=True)
    name = f"theme-{secrets.token_hex(6)}.jpg"
    (STATIC / name).write_bytes(data.getvalue())
    save_setting("theme", {"file": name, "clarity": clarity})
    remove_theme_files(keep=name)


def remove_theme_files(keep=None):
    for old in STATIC.glob("theme-*.jpg"):
        if old.name != keep:
            old.unlink(missing_ok=True)


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def nice_date(d):
    gap = (d - today()).days
    return {0: "Today", 1: "Tomorrow", -1: "Yesterday"}.get(gap, f"{d.day} {d:%b %Y}")


def clock(moment):
    return f"{moment:%I:%M %p}".lstrip("0")


def nice_time(moment):
    return f"{nice_date(moment.date())}, {clock(moment)}"


def how_late(t):
    minutes = int((now() - t["due"]).total_seconds() // 60)
    if minutes >= 1440:
        return plural(minutes // 1440, "day")
    if minutes >= 60:
        return plural(minutes // 60, "hour")
    return plural(minutes, "minute") if minutes else "less than a minute"


def overdue_message(items):
    """The admin's wording, filled in for one person's overdue tasks (oldest first)."""
    items = sorted(items, key=lambda t: t["due"])
    return alerts.fill(get_setting("overdue_text", OVERDUE_TEXT), {
        "name": items[0]["person"], "task": ", ".join(t["title"] for t in items),
        "late": how_late(items[0]), "due": nice_time(items[0]["due"])})


def task_kind(t):
    if t["status"] == "done":
        return "done"
    if t["late"]:
        return "overdue"
    return "today" if t["due"].date() == today() else "normal"


def show_card(t, user, show_person):
    kind = task_kind(t)
    tags = {
        "overdue": f'<span class="tag overdue">Overdue by {how_late(t)}</span>',
        "today": '<span class="tag today">Due today</span>',
        "done": '<span class="tag done">Completed</span>',
        "normal": "",
    }[kind]
    if kind == "done" and t["done_on"] and t["done_on"] >= t["due"]:
        tags += '<span class="tag">Finished late</span>'
    if t["priority"] == "High" and kind != "done":
        tags += '<span class="tag high">High priority</span>'
    if t["status"] == "todo" and not t["updated_at"]:
        tags += '<span class="tag">New</span>'
    if t["updated_at"]:
        when = clock(t["updated_at"]) if updated_today(t) else nice_time(t["updated_at"])
        tags = f'<span class="corner">Updated {when}</span>' + tags
    meta = f'Completed: {nice_time(t["done_on"])}' if kind == "done" else f'Due: {nice_time(t["due"])}'
    if show_person:
        people = f'Assigned to <b>{escape(t["person"])}</b> by <b>{escape(t["creator"])}</b>'
    else:
        people = "Added by you" if t["created_by"] == user["id"] else f'Assigned by <b>{escape(t["creator"])}</b>'
    body = f'{tags}<div class="t-title" style="clear:both">{escape(t["title"])}</div>'
    if t["details"]:
        body += f'<div class="t-text">{escape(t["details"])}</div>'
    if t["note"]:
        body += f'<div class="t-text"><b>Update:</b> {escape(t["note"])}</div>'
    if t["expected"] and kind != "done":
        # Midnight means a date was picked without a time
        when = nice_time(t["expected"]) if t["expected"].time() != dtime(0) else nice_date(t["expected"].date())
        body += f'<div class="t-text"><b>Expected finish:</b> {when}</div>'
    body += f'<div class="t-meta">{people}</div><div class="t-meta">{meta}</div>'

    with st.container(key=f"card_{kind}_{t['id']}"):
        st.html(body)
        with st.container(horizontal=True, gap="small"):
            def button(label, status, main=False):
                st.button(label, key=f"{status}_{t['id']}", on_click=move_task, args=(t["id"], status),
                          type="primary" if main else "secondary")
            if t["status"] == "todo":
                button("Start", "doing", True)
                button("Complete", "done")
            elif t["status"] == "doing":
                button("Complete", "done", True)
                button("Back", "todo")
            else:
                button("Reopen", "doing")
            if st.button("Edit" if may_edit(user, t) else "Update", key=f"edit_{t['id']}"):
                edit_dialog(t["id"])
            if MESSAGES and show_person and kind == "overdue" and t["phone"]:
                st.link_button("WhatsApp", whatsapp.link(t["phone"], overdue_message([t])))


def show_board(tasks, user, show_person, show_all=False):
    cutoff = now() - timedelta(days=RECENT_DAYS)
    for col, (status, label) in zip(st.columns(3, gap="medium"), STATUSES.items()):
        items = [t for t in tasks if t["status"] == status]
        older = []
        if status == "done":
            items.sort(key=lambda t: (t["done_on"], t["id"]), reverse=True)
            if not show_all:
                older = [t for t in items if t["done_on"] < cutoff]
                items = [t for t in items if t["done_on"] >= cutoff]
        with col:
            st.html(f'<div class="col-head {status}"><span>{label}</span><span>{len(items)}</span></div>')
            if not items:
                st.html('<div class="empty">' + {
                    "todo": "Nothing waiting to start.",
                    "doing": "Press Start on a task to move it here.",
                    "done": f"Tasks completed in the last {RECENT_DAYS} days show here."}[status] + "</div>")
            for t in items:
                show_card(t, user, show_person)
            if older:
                with st.expander(f"Older completed tasks ({len(older)})"):
                    st.dataframe(pd.DataFrame([{"Task": t["title"], "Person": t["person"],
                                                "Completed": nice_time(t["done_on"])} for t in older]),
                                 hide_index=True)


# ---------------------------------------------------------------- dialogs

def people_choices(include=None):
    return {u["id"]: u["name"] + f" ({u['username']})" for u in query(
        "SELECT * FROM users WHERE active=1 OR id=? ORDER BY name COLLATE NOCASE", (include,))}


@st.dialog("Add task")
def add_dialog():
    user = current_user()
    if not user:
        st.rerun()
    with st.form("add_task", border=False):
        title = st.text_input("What needs to be done?", max_chars=150)
        assignee = user["id"]
        if user["role"] == "admin":
            people = people_choices()
            assignee = st.selectbox("Who will do it?", list(people), format_func=people.get,
                                    index=None, placeholder="Choose a person")
        a, b = st.columns([3, 2])
        due = a.datetime_input("Due date and time", datetime.combine(today(), dtime(18)),
                               min_value=datetime.combine(today(), dtime(0)), format="DD/MM/YYYY")
        priority = b.selectbox("Priority", PRIORITIES, index=1)
        details = st.text_area("Details (optional)", max_chars=1000)
        if st.form_submit_button("Add task", type="primary", width="stretch"):
            if not title.strip():
                st.error("Write what needs to be done.")
            elif not due:
                st.error("Pick the due date and time.")
            elif not assignee:
                st.error("Choose who will do it.")
            else:
                run("""INSERT INTO tasks (title, details, assignee, created_by, priority, due, created_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (title.strip(), details.strip(), assignee, user["id"], priority, stamp(due), stamp(now())))
                st.session_state.flash = "Task added"
                st.rerun()


@st.dialog("Task")
def edit_dialog(task_id):
    user = current_user()
    rows = query("SELECT * FROM tasks WHERE id=?", (task_id,))
    if not user or not rows or not may_touch(user, rows[0]):
        st.warning("This task was removed or given to someone else.")
        return
    t = rows[0]
    full = may_edit(user, t)
    with st.form("edit_task", border=False):
        title, details, assignee, priority, due = (
            t["title"], t["details"], t["assignee"], t["priority"], datetime.fromisoformat(t["due"]))
        expected = datetime.fromisoformat(t["expected"]) if t["expected"] else None
        if full:
            title = st.text_input("Task", title, max_chars=150)
            if user["role"] == "admin":
                people = people_choices(assignee)
                assignee = st.selectbox("Who will do it?", list(people), format_func=people.get,
                                        index=list(people).index(assignee))
            a, b = st.columns([3, 2])
            due = a.datetime_input("Due date and time", due, format="DD/MM/YYYY")
            priority = b.selectbox("Priority", PRIORITIES, index=PRIORITIES.index(priority))
            details = st.text_area("Details", details, max_chars=1000)
        else:
            st.text(title)
            st.caption(f"Due: {nice_time(due)}")
        status = st.segmented_control("Status", list(STATUSES), format_func=STATUSES.get,
                                      default=t["status"], required=True)
        expected = st.datetime_input("When will it be finished? (optional)", expected, format="DD/MM/YYYY",
                                     help="Pick the date and time. This does not change the due date.")
        note = st.text_area("Progress update", t["note"], max_chars=500,
                            placeholder="For example: waiting for the client's reply")
        if st.form_submit_button("Save", type="primary", width="stretch"):
            if not title.strip():
                st.error("The task needs a name.")
            elif not due:
                st.error("Pick the due date and time.")
            else:
                done_on = (t["done_on"] or stamp(now())) if status == "done" else None
                run("""UPDATE tasks SET title=?, details=?, assignee=?, priority=?, due=?, note=?,
                       status=?, done_on=?, expected=?, updated_at=? WHERE id=?""",
                    (title.strip(), details.strip(), assignee, priority, stamp(due), note.strip(),
                     status, done_on, stamp(expected) if expected else None,
                     update_time(user, t), task_id))
                if user["role"] == "admin" and stamp(due) != t["due"] and due > now():
                    # More time given by the admin gives the lost badge back
                    run("DELETE FROM badges WHERE task_id=? AND kind='lost'", (task_id,))
                sync_badges()
                st.session_state.flash = "Saved"
                st.rerun()
    if full:
        with st.expander("Delete this task"):
            st.write("This removes it for everyone and cannot be undone.")
            if st.button("Delete task", key="delete_task"):
                delete_task(task_id, user["role"] == "admin")
                st.session_state.flash = "Task deleted"
                st.rerun()


# ---------------------------------------------------------------- pages

def heading(text, sub, add_button=True):
    a, b = st.columns([4, 1], vertical_alignment="center")
    a.title(text, anchor=False)
    a.caption(sub)
    if add_button and b.button("Add task", type="primary", icon=":material/add:", width="stretch"):
        add_dialog()


def epoch_ms(moment):
    return int(moment.replace(tzinfo=ZoneInfo(TIMEZONE)).timestamp() * 1000)


@st.fragment
def show_robot():
    """Runs on its own every 30 seconds and when a countdown ends, without disturbing the page."""
    user = current_user()
    if not user:
        st.rerun()
    is_admin = user["role"] == "admin"
    sync_badges()
    people = leaderboard()
    tasks = get_tasks(None if is_admin else user["id"])
    seen = str([(t["id"], t["title"], t["status"], t["late"], t["due"], t["updated_at"], t["note"]) for t in tasks])
    seen += str((get_setting("theme", None), is_christmas(), people))
    if st.session_state.pop("page_run", False):
        st.session_state.seen = seen
    waiting = [t for t in tasks if t["status"] != "done"]
    waiting.sort(key=lambda t: t["due"])
    redraw, seen_badge = robot.show({
        "now": int(time.time() * 1000), "admin": is_admin, "hat": is_christmas(),
        "badges": next((p["badges"] for p in people if p["id"] == user["id"]), 0),
        "events": [] if is_admin else query(
            "SELECT id, kind, title FROM badges WHERE user_id=? AND shown=0 ORDER BY id", (user["id"],)),
        "stale": st.session_state.get("seen") != seen,
        "tasks": [{"key": f"{t['id']}-{stamp(t['due'])}", "late": t["late"], "due": epoch_ms(t["due"]),
                   "by": how_late(t) if t["late"] else "", "person": t["person"],
                   "link": whatsapp.link(t["phone"], overdue_message([t]))
                   if MESSAGES and is_admin and t["late"] and t["phone"] else "",
                   "text": f"{t['title']} ({t['person']})" if is_admin else t["title"]}
                  for t in waiting if t["late"] or t["due"] - now() < timedelta(hours=24)]})
    if seen_badge:
        run("UPDATE badges SET shown=1 WHERE user_id=? AND id<=?", (user["id"], int(seen_badge)))
    if redraw:
        st.rerun()


def leader_chip(p, me_id, full=False):
    classes = "leader" + (" first" if p["rank"] == 1 and p["badges"] else "") + (" me" if p["id"] == me_id else "")
    name = escape(p["name"]) + (" (you)" if p["id"] == me_id else "")
    star = '<span class="star">Star of today</span>' if p["star"] else ""
    count = f'<span class="count"><i>★</i> {plural(p["badges"], "badge")}</span>'
    if not full:
        return (f'<div class="{classes}"><span class="rank">{p["rank"]}</span><span class="name">{name}</span>'
                f'{count}{star}</div>')
    sub = f'{p["earned"]} earned, {p["lost"]} lost, {p["today"]} earned today'
    return (f'<div class="{classes}"><span class="rank">{p["rank"]}</span><div class="grow">'
            f'<div class="name">{name}</div><div class="sub">{sub}</div></div>{star}{count}</div>')


def leader_strip(me_id=None):
    """Top three in one short row, plus the signed-in employee if they are lower down."""
    people = leaderboard()
    if not any(p["badges"] for p in people):
        st.html('<div class="leaders"><div class="leader"><span class="count"><i>★</i></span>'
                "No badges yet. Finish a task before its due time to win the first one.</div></div>")
        return
    show = people[:3] + [p for p in people[3:] if p["id"] == me_id]
    st.html('<div class="leaders">' + "".join(leader_chip(p, me_id) for p in show) + "</div>")


def leaderboard_page():
    user = current_user()
    heading("Leaderboard", "Finish before the due time: 1 badge earned. Go past the due time: 1 badge lost.",
            add_button=False)
    people = leaderboard()
    if people:
        st.html('<div class="board">' + "".join(leader_chip(p, user["id"], full=True) for p in people) + "</div>")
    else:
        st.info("Add employees on the Team page to start the leaderboard.")


def report_button(tasks, name, label="Download report"):
    def result(t):
        if t["status"] == "done":
            return "Late" if t["done_on"] >= t["due"] else "On time"
        return f"Overdue by {how_late(t)}" if t["late"] else "Pending"
    rows = [{"Task": t["title"], "Details": t["details"], "Assigned to": t["person"], "Emp ID": t["emp_id"],
             "Assigned by": t["creator"], "Priority": t["priority"], "Status": STATUSES[t["status"]],
             "Result": result(t), "Added": t["created_at"], "Due": t["due"], "Last update": t["updated_at"],
             "Expected finish": t["expected"], "Completed": t["done_on"], "Update note": t["note"]}
            for t in sorted(tasks, key=lambda t: (t["due"], t["id"]))]
    people = []
    for p in leaderboard():
        mine = [t for t in tasks if t["assignee"] == p["id"]]
        people.append({"Rank": p["rank"], "Name": p["name"], "Emp ID": p["emp_id"], "Designation": p["designation"],
                       "Badges": p["badges"], "Earned": p["earned"], "Lost": p["lost"],
                       **{label: sum(t["status"] == s for t in mine) for s, label in STATUSES.items()},
                       "Overdue": sum(t["late"] for t in mine),
                       "Last update": max((t["updated_at"] for t in mine if t["updated_at"]), default=None)})
    st.download_button(label, report.build(rows, people), f"{name}.xlsx", icon=":material/download:",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       on_click="ignore", disabled=not rows)


def last_update_line(tasks):
    times = [t["updated_at"] for t in tasks if t["updated_at"]]
    text = f"Last update: <b>{nice_time(max(times))}</b>" if times else "No updates yet"
    st.html(f'<div class="last">{text}</div>')


def pick_day():
    """Due date filter. Returns the chosen day, or None for all days."""
    with st.container(horizontal=True, vertical_alignment="bottom"):
        due = st.segmented_control("Due date", ["All", "Today", "Tomorrow", "Pick a date"],
                                   default="All", required=True, width="content")
        if due == "Pick a date":
            return st.date_input("Show tasks due on", today(), format="DD/MM/YYYY", width=180) or today()
    return {"Today": today(), "Tomorrow": today() + timedelta(days=1)}.get(due)


def my_tasks_page():
    user = current_user()
    tasks = get_tasks(user["id"])
    day = today()
    heading(f"Hello, {user['name'].split()[0]}", f"{day:%A}, {day.day} {day:%B %Y}")
    a, b = st.columns([3, 1], vertical_alignment="center")
    with a:
        leader_strip(user["id"])
    with b:
        last_update_line(tasks)
    a, b = st.columns([2, 3], vertical_alignment="bottom")
    text = a.text_input("Search by name", placeholder="Task name or who assigned it").strip().lower()
    with b:
        day = pick_day()
    shown = [t for t in tasks if (text in t["title"].lower() or text in t["creator"].lower())
             and (day is None or t["due"].date() == day)]
    if text or day:
        st.caption(f"Showing {len(shown)} of {plural(len(tasks), 'task')}"
                   + (f", due {nice_date(day)}" if day else "") + ".")
    show_board(shown, user, show_person=False, show_all=bool(text or day))


def all_tasks_page():
    user = current_user()
    heading("Tasks", "Everyone's work in one place")
    tasks = get_tasks()
    a, b, c = st.columns([2, 2, 1.3], vertical_alignment="bottom")
    people = people_choices()
    people.update({t["assignee"]: people.get(t["assignee"], t["person"] + " (removed)") for t in tasks})
    day = pick_day()
    who = a.selectbox("Person", [None, *people], format_func=lambda i: people.get(i, "Everyone"))
    text = b.text_input("Search", placeholder="Search task names")
    late_only = c.toggle("Overdue only")
    tasks = [t for t in tasks if (who is None or t["assignee"] == who)
             and text.strip().lower() in t["title"].lower() and (not late_only or t["late"])
             and (day is None or t["due"].date() == day)]
    a, b = st.columns([2, 1], vertical_alignment="center")
    with a.container(horizontal=True, vertical_alignment="center"):
        report_button(tasks, f"task-report-{day or today()}", f"Download these {plural(len(tasks), 'task')}")
        if day:
            st.write(f"{plural(len(tasks), 'task')} due {nice_date(day)}, "
                     f"{sum(t['status'] == 'done' for t in tasks)} completed")
    with b:
        last_update_line(tasks)
    show_board(tasks, user, show_person=True, show_all=day is not None)


def overview_page():
    heading("Overview", "How the team is doing today")
    tasks = get_tasks()
    open_tasks = [t for t in tasks if t["status"] != "done"]
    late = [t for t in tasks if t["late"]]
    cards = st.columns(4)
    cards[0].metric("Overdue", len(late), border=True)
    cards[1].metric("Due today", sum(task_kind(t) == "today" for t in tasks), border=True)
    cards[2].metric("In progress", sum(t["status"] == "doing" for t in tasks), border=True)
    cards[3].metric("Completed today", sum(bool(t["done_on"]) and t["done_on"].date() == today() for t in tasks), border=True)

    if late:
        st.subheader("Needs attention", anchor=False)
        groups = {}
        for t in late:
            groups.setdefault(t["assignee"], []).append(t)
        for person_id, items in sorted(groups.items(), key=lambda g: -len(g[1])):
            with st.container(key=f"card_overdue_person_{person_id}"):
                lines = "".join(
                    f'<div class="t-text">{escape(t["title"])} — {how_late(t)} late, '
                    f'{STATUSES[t["status"]].lower()}'
                    + (f'<br><b>Update:</b> {escape(t["note"])}' if t["note"] else "") + "</div>"
                    for t in items)
                st.html(f'<span class="tag overdue">{len(items)} overdue</span>'
                        f'<div class="t-title">{escape(items[0]["person"])}</div>{lines}')
                if not MESSAGES:
                    continue
                if items[0]["phone"]:
                    st.link_button("Send WhatsApp reminder", whatsapp.link(items[0]["phone"], overdue_message(items)))
                else:
                    st.caption("Add a mobile number on the Team page to send a reminder.")
    elif open_tasks:
        st.html('<div class="good">No overdue work. Everyone is on track.</div>')

    st.subheader("Leaders", anchor=False)
    leader_strip()
    a, b = st.columns([3, 1], vertical_alignment="bottom")
    a.subheader("Work by person", anchor=False)
    with b.container(horizontal=True, horizontal_alignment="right"):
        report_button(tasks, f"full-task-report-{today()}", "Download full report")
    badges = {p["id"]: p["badges"] for p in leaderboard()}
    rows = []
    for u in query("SELECT * FROM users WHERE active=1 ORDER BY name COLLATE NOCASE"):
        mine = [t for t in tasks if t["assignee"] == u["id"]]
        if u["role"] == "admin" and not mine:
            continue
        times = [t["updated_at"] for t in mine if t["updated_at"]]
        rows.append({"Person": u["name"], "Emp ID": u["emp_id"], "Badges": badges.get(u["id"]),
                     "Overdue": sum(t["late"] for t in mine),
                     **{label: sum(t["status"] == s for t in mine) for s, label in STATUSES.items()},
                     "Last update": nice_time(max(times)) if times else "No updates yet"})
    if rows:
        table = pd.DataFrame(rows).sort_values("Overdue", ascending=False)
        st.dataframe(table.style.map(
            lambda v: "background-color:#FFE1DE; color:#A61B1B; font-weight:700" if v else "",
            subset=["Overdue"]), hide_index=True, width="stretch")
    else:
        st.info("Add your first person on the Team page, then give them a task.")


def check_login(username, password, phone):
    """Returns an error message, or None if the new login is fine."""
    if not username:
        return "Enter a username."
    if not all(ch.isalnum() or ch in "._-" for ch in username):
        return "Use only letters, numbers, dot, dash or underscore in the username."
    if len(password) < MIN_PASSWORD:
        return f"The password needs at least {MIN_PASSWORD} characters."
    if phone is None:
        return "Check the mobile number. Enter 10 digits, or + and the country code."
    return None


def set_active(user_id, active):
    run("UPDATE users SET active=? WHERE id=?", (active, user_id))


def team_page():
    me = current_user()
    heading("Team", "Create employee logins and manage them", add_button=False)
    if login := st.session_state.get("new_login"):
        with st.container(border=True):
            st.subheader("Login ready to share", anchor=False)
            st.write("Send this to the employee. They sign in with Employee login and fill in their own profile.")
            st.code(f"Username: {login[0]}\nPassword: {login[1]}", language=None)
            if st.button("Done", type="primary"):
                del st.session_state.new_login
                st.rerun()
    else:
        add_person_form()

    st.subheader("People", anchor=False)
    for u in query("SELECT * FROM users ORDER BY active DESC, name COLLATE NOCASE"):
        person_row(u, me)


def add_person_form():
    with st.container(border=True), st.form("add_person", border=False):
        st.subheader("Create a login", anchor=False)
        a, b = st.columns(2)
        username = a.text_input("Username", max_chars=40).strip().lower()
        password = b.text_input("Password", max_chars=60, help="You decide this and share it with them")
        phone = a.text_input("Mobile number (optional)", max_chars=20,
                             placeholder="98765 43210") if MESSAGES else ""
        role = b.selectbox("Access", ["member", "admin"], format_func={
            "member": "Employee", "admin": "Admin (sees everything)"}.get)
        if st.form_submit_button("Create login", type="primary"):
            number = whatsapp.clean_phone(phone)
            if error := check_login(username, password, number):
                st.error(error)
                return
            try:
                create_user(username, password, role, number)
            except sqlite3.IntegrityError:
                st.error(f"The username {username} is already taken. Try another one.")
            else:
                st.session_state.new_login = (username, password)
                st.rerun()


def person_row(u, me):
    with st.container(border=True):
        a, b = st.columns([3, 2], vertical_alignment="center")
        facts = [u["username"], "Admin" if u["role"] == "admin" else u["designation"] or "Profile not filled in yet"]
        if u["emp_id"]:
            facts.append(f"Emp ID {u['emp_id']}")
        if MESSAGES and u["phone"]:
            facts.append(f"+{u['phone']}")
        if not u["active"]:
            facts.append("Access removed")
        a.html(f'<div class="t-title">{escape(u["name"])}</div>'
               f'<div class="t-meta">{escape(" · ".join(facts))}</div>')
        if u["id"] == me["id"]:
            b.caption("This is you")
            return
        with b.container(horizontal=True, horizontal_alignment="right"):
            if not u["active"]:
                st.button("Give access back", key=f"on_{u['id']}", on_click=set_active, args=(u["id"], 1))
                return
            with st.popover("Change login"), st.form(f"login_{u['id']}", border=False):
                password = st.text_input("New password", placeholder="Leave empty to keep it")
                phone = f"+{u['phone']}" if u["phone"] else ""
                if MESSAGES:
                    phone = st.text_input("Mobile number", phone)
                if st.form_submit_button("Save", type="primary"):
                    number = whatsapp.clean_phone(phone)
                    if error := check_login(u["username"], password or "unchanged", number):
                        st.error(error)
                    else:
                        run("UPDATE users SET phone=? WHERE id=?", (number, u["id"]))
                        if password:
                            set_password(u["id"], password)
                        st.session_state.flash = "Login saved"
                        st.rerun()
            with st.popover("Remove access"):
                st.write("They will not be able to sign in. Their tasks are kept.")
                st.button("Yes, remove access", key=f"off_{u['id']}", on_click=set_active, args=(u["id"], 0))


def profile_form(user):
    with st.form("profile"):
        name = st.text_input("Name", "" if user["name"] == user["username"] else user["name"], max_chars=60)
        emp_id = st.text_input("Employee ID", user["emp_id"], max_chars=30)
        designation = st.text_input("Designation", user["designation"], max_chars=60,
                                    placeholder="For example: Sales Executive")
        phone = f"+{user['phone']}" if user["phone"] else ""
        if MESSAGES:
            phone = st.text_input("Mobile number (optional)", phone, max_chars=20, placeholder="98765 43210",
                                  help="Used for SMS and WhatsApp messages about your tasks")
        if st.form_submit_button("Save profile", type="primary", width="stretch"):
            name, emp_id, designation = name.strip(), emp_id.strip(), designation.strip()
            number = whatsapp.clean_phone(phone)
            if not name or not emp_id or not designation:
                st.error("Fill in your name, employee ID and designation.")
            elif number is None:
                st.error("Check the mobile number. Enter 10 digits, or + and the country code.")
            elif query("SELECT 1 FROM users WHERE lower(emp_id)=lower(?) AND id!=?", (emp_id, user["id"])):
                st.error("Another person already uses this employee ID. Check it, or ask your admin.")
            else:
                run("UPDATE users SET name=?, emp_id=?, designation=?, phone=? WHERE id=?",
                    (name, emp_id, designation, number, user["id"]))
                st.session_state.flash = "Profile saved"
                st.rerun()


def sign_out_button():
    if st.button("Sign out", icon=":material/logout:"):
        st.session_state.clear()
        st.rerun()


def profile_page():
    user = current_user()
    heading("My profile", f"Username: {user['username']}", add_button=False)
    box, _ = st.columns([1, 1])
    with box:
        profile_form(user)
        st.caption("To change your password, ask your admin.")
        sign_out_button()


def theme_settings():
    st.subheader("Theme", anchor=False)
    st.write("Upload a picture to use as the background for everyone, on every page.")
    theme = get_setting("theme", None)
    with st.form("theme", clear_on_submit=True):
        upload = st.file_uploader("Theme picture", type=["png", "jpg", "jpeg", "webp"])
        clarity = st.segmented_control("How clearly the picture shows", list(CLARITY), required=True,
                                       default=theme["clarity"] if theme else "Medium")
        snow = st.segmented_control("Christmas snow", list(SNOW), format_func=SNOW.get, required=True,
                                    default=get_setting("snow", "auto"))
        if st.form_submit_button("Save theme", type="primary"):
            try:
                if upload:
                    save_theme_picture(upload, clarity)
                elif theme:
                    save_setting("theme", theme | {"clarity": clarity})
            except (OSError, ValueError, Image.DecompressionBombError):
                st.error("This picture could not be used. Try a different JPG or PNG file.")
            else:
                save_setting("snow", snow)
                st.session_state.flash = "Theme saved for everyone"
                st.rerun()
    if theme and st.button("Remove picture"):
        save_setting("theme", None)
        remove_theme_files()
        st.session_state.flash = "Picture removed"
        st.rerun()


def one_number_settings():
    st.subheader("WhatsApp reminder to one number", anchor=False)
    cfg = get_setting("one_number", {})
    connected = callmebot.ready(cfg)
    if not connected:
        st.info("Free and automatic. When any task's time is up, this one number gets a WhatsApp message.")
    elif not cfg["on"]:
        st.warning("Reminders are off.")
    elif alerts.errors["one"]:
        st.error(f"The last reminder was not sent: {alerts.errors['one']}.")
    else:
        st.success(f"Reminders are on. When any task's time is up, +{cfg['phone']} gets a WhatsApp message.")
    if connected:
        with st.container(horizontal=True):
            if st.button("Turn off reminders" if cfg["on"] else "Turn on reminders"):
                save_setting("one_number", cfg | {"on": not cfg["on"], "since": stamp(now())})
                st.rerun()
            if st.button("Send a test reminder"):
                try:
                    callmebot.send(cfg, "Test from Daily Task Board. Reminders are working.")
                    st.success("The test was accepted. Check WhatsApp on that phone.")
                except Exception as e:
                    st.error(f"Not sent: {e}.")
    with st.expander("Change the number" if connected else "Set the number", expanded=not connected):
        st.markdown("On the phone that should get the reminders:\n"
                    "1. Save **+34 610 06 85 06** (CallMeBot) as a contact.\n"
                    "2. Send it this WhatsApp message: **I allow callmebot to send me messages**\n"
                    "3. It replies with an API key. Enter that key here with the phone's own number.")
        with st.form("one_number"):
            phone = st.text_input("WhatsApp number for reminders", f"+{cfg['phone']}" if connected else "",
                                  placeholder="98765 43210")
            key = st.text_input("CallMeBot API key", type="password",
                                placeholder="Leave empty to keep the saved one" if connected else "")
            st.caption("CallMeBot is a separate free service for personal use. It will see the reminder text: "
                       "task name, employee name and due time.")
            if st.form_submit_button("Save number", type="primary"):
                number = whatsapp.clean_phone(phone)
                key = key.strip() or (cfg.get("key", "") if number == cfg.get("phone") else "")
                if not number:
                    st.error("Enter 10 digits, or + and the country code.")
                elif not key:
                    st.error("Enter the API key that CallMeBot sent to this number.")
                else:
                    save_setting("one_number", {"phone": number, "key": key, "on": True, "since": stamp(now())})
                    alerts.reset("one")
                    st.session_state.flash = "Reminder number saved"
                    st.rerun()


SMS_ROUTES = {"phone": "My Android phone (free app)", "fast2sms": "Fast2SMS (paid)"}


def sms_settings(me):
    st.subheader("Automatic SMS", anchor=False)
    cfg = get_setting("sms", {})
    connected = sms.ready(cfg)
    if not connected:
        st.info("Connect a sender below. Then an SMS goes out by itself when a task's due time ends.")
    elif not cfg["on"]:
        st.warning("Automatic SMS is off.")
    elif alerts.errors["sms"]:
        st.error(f"The last SMS was not sent: {alerts.errors['sms']}. Check the connection and send a test.")
    else:
        st.success("Automatic SMS is on. When a task's due time ends, the employee gets one SMS.")
    if connected:
        with st.container(horizontal=True):
            if st.button("Turn off SMS" if cfg["on"] else "Turn on SMS"):
                save_setting("sms", cfg | {"on": not cfg["on"], "since": stamp(now())})
                st.rerun()
            if st.button("Send a test SMS to me"):
                if not me["phone"]:
                    st.error("Save your own number on the Settings page first.")
                else:
                    try:
                        sms.send(cfg, me["phone"], "Test from Daily Task Board. SMS is working.")
                        st.success("The test was accepted. Check your phone.")
                    except Exception as e:
                        st.error(f"Not sent: {e}.")

    with st.expander("Change SMS connection" if connected else "Connect SMS", expanded=False):
        route = st.segmented_control("Send SMS using", list(SMS_ROUTES), format_func=SMS_ROUTES.get,
                                     default=cfg.get("provider", "phone"), required=True)
        saved = cfg if cfg.get("provider") == route else {}
        keep = "Leave empty to keep the saved one" if saved else ""
        with st.form(f"sms_{route}"):
            new = {"provider": route, "on": True, "since": stamp(now())}
            if route == "phone":
                st.write("Install the SMSGate app on an Android phone with a SIM, turn on Cloud Server, "
                         "and copy the username and password it shows.")
                new["server"] = st.text_input("Server address", saved.get("server", sms.PHONE_CLOUD)).strip()
                new["username"] = st.text_input("SMSGate username", saved.get("username", "")).strip()
                new["password"] = st.text_input("SMSGate password", type="password", placeholder=keep) \
                    or saved.get("password", "")
            else:
                st.write("In your Fast2SMS account, turn on Quick API Access and copy the API key.")
                new["key"] = st.text_input("API key", type="password", placeholder=keep).strip() \
                    or saved.get("key", "")
            if st.form_submit_button("Save SMS connection", type="primary"):
                if not sms.ready(new):
                    st.error("Fill in every box.")
                elif route == "phone" and not new["server"].startswith(("http://", "https://")):
                    st.error("The server address must start with http:// or https://")
                else:
                    save_setting("sms", new)
                    alerts.reset("sms")
                    st.session_state.flash = "SMS connected"
                    st.rerun()

    with st.expander("Change the SMS wording"), st.form("sms_text"):
        wording = st.text_area("SMS sent when time is up", get_setting("sms_text", alerts.SMS_TEXT), max_chars=300)
        st.caption("These words are filled in for you: {name}, {task}, {due}. Over 160 characters counts as 2 SMS.")
        if st.form_submit_button("Save SMS wording"):
            save_setting("sms_text", wording.strip() or alerts.SMS_TEXT)
            st.session_state.flash = "SMS wording saved"
            st.rerun()


def messages_page():
    me = current_user()
    heading("Messages", "SMS and WhatsApp for your team", add_button=False)
    account = whatsapp.settings(DB_PATH)
    people = query("SELECT * FROM users WHERE active=1 AND role='member' ORDER BY name COLLATE NOCASE")
    reachable = {u["id"]: u for u in people if u["phone"]}

    one_number_settings()
    st.subheader("Send a WhatsApp message", anchor=False)
    missing = [u["name"] for u in people if not u["phone"]]
    if missing:
        st.caption("No mobile number saved for: " + ", ".join(missing) + ". Add it on the Team page.")
    if reachable:
        who = st.multiselect("Send to", list(reachable), format_func=lambda i: reachable[i]["name"],
                             placeholder="Everyone")
        text = st.text_area("Message", max_chars=700, key="message_text",
                            placeholder="Good morning {name}, please update your tasks before 10 AM.",
                            help="{name} is replaced with each person's name")
        chosen = [reachable[i] for i in who or reachable]
        if not text.strip():
            st.caption("Write a message to see the send buttons.")
        elif account:
            if st.button(f"Send now to {plural(len(chosen), 'person') if len(chosen) == 1 else f'{len(chosen)} people'}",
                         type="primary"):
                failed = []
                for u in chosen:
                    try:
                        whatsapp.send(account, u["phone"], (u["name"], alerts.fill(text, {"name": u["name"]})), "task_message")
                    except Exception as e:
                        failed.append(f"{u['name']}: {e}")
                if failed:
                    st.error("Not sent to " + "; ".join(failed))
                if len(failed) < len(chosen):
                    st.success(f"Handed to WhatsApp for {len(chosen) - len(failed)} of {len(chosen)}.")
        else:
            st.write("Press each name. WhatsApp opens with the message typed, and you press send.")
            with st.container(horizontal=True):
                for u in chosen:
                    st.link_button(u["name"], whatsapp.link(u["phone"], alerts.fill(text, {"name": u["name"]})),
                                   icon=":material/send:")

    st.subheader("WhatsApp reminder wording", anchor=False)
    with st.form("overdue_text"):
        wording = st.text_area("Message used by the WhatsApp buttons on overdue tasks",
                               get_setting("overdue_text", OVERDUE_TEXT), max_chars=700)
        st.caption("These words are filled in for you: {name}, {task}, {late}, {due}")
        if st.form_submit_button("Save wording"):
            save_setting("overdue_text", wording.strip() or OVERDUE_TEXT)
            st.session_state.flash = "Wording saved"
            st.rerun()

    st.subheader("Automatic WhatsApp", anchor=False)
    if not account:
        st.info("Not connected. Connect a Meta WhatsApp Business account to send without pressing anything. "
                "The README has the steps.")
    elif alerts.errors["whatsapp"]:
        st.error(f"The last overdue message was not sent. WhatsApp said: {alerts.errors['whatsapp']}")
    else:
        st.success("Connected. Each overdue task is messaged once, within about 30 seconds.")
    with st.expander("Change the connection" if account else "Connect WhatsApp"):
        with st.form("whatsapp_account"):
            number_id = st.text_input("Phone number ID", account["phone_number_id"] if account else "")
            token = st.text_input("Access token", type="password",
                                  placeholder="Leave empty to keep the saved one" if account else "")
            if st.form_submit_button("Save connection", type="primary"):
                token = token.strip() or (account or {}).get("token", "")
                if not number_id.strip().isdigit() or not token:
                    st.error("Fill in both. The phone number ID has only digits.")
                else:
                    save_setting("whatsapp", (account or {}) | {
                        "phone_number_id": number_id.strip(), "token": token})
                    alerts.reset("whatsapp")
                    st.session_state.flash = "WhatsApp connected"
                    st.rerun()
        if account:
            with st.container(horizontal=True):
                if st.button("Send a test to my number"):
                    if not me["phone"]:
                        st.error("Save your own number on the Settings page first.")
                    else:
                        try:
                            whatsapp.send(account, me["phone"], (me["name"], "Test task", nice_time(now())))
                            st.success("WhatsApp accepted the test. Check your phone.")
                        except Exception as e:
                            st.error(f"Not sent. WhatsApp said: {e}")
                if st.button("Disconnect"):
                    save_setting("whatsapp", {})
                    st.rerun()
    sms_settings(me)


def my_number_form(user):
    st.subheader("Your mobile number", anchor=False)
    with st.form("my_phone"):
        phone = st.text_input("Number", f"+{user['phone']}" if user["phone"] else "",
                              help="Once SMS or WhatsApp is connected on the Messages page, you also get a message for every overdue task")
        if st.form_submit_button("Save number"):
            number = whatsapp.clean_phone(phone)
            if number is None:
                st.error("Enter 10 digits, or + and the country code.")
            else:
                run("UPDATE users SET phone=? WHERE id=?", (number, user["id"]))
                st.session_state.flash = "Number saved"
                st.rerun()


def account_page():
    user = current_user()
    heading("Settings", f"Signed in as {user['username']}", add_button=False)
    box, _ = st.columns([1.3, 1])
    with box:
        sign_out_button()
        theme_settings()
        if MESSAGES:
            my_number_form(user)
        st.subheader("Change password", anchor=False)
        with st.form("change_password"):
            old = st.text_input("Current password", type="password")
            new = st.text_input(f"New password (at least {MIN_PASSWORD} characters)", type="password")
            if st.form_submit_button("Save password"):
                if not password_ok(old, user["password"]):
                    st.error("The current password is not right.")
                elif len(new) < MIN_PASSWORD:
                    st.error(f"Use at least {MIN_PASSWORD} characters.")
                else:
                    set_password(user["id"], new)
                    remember(user["id"])
                    st.session_state.flash = "Password saved"
                    st.rerun()


def choose(role):
    st.session_state.login_as = role


def login_screen():
    role = st.session_state.get("login_as")
    if not role:
        st.title("Daily Task Board", anchor=False)
        st.write("Choose how you want to sign in.")
        a, b = st.columns(2)
        a.button("Admin login", icon=":material/shield_person:", width="stretch",
                 on_click=choose, args=("admin",))
        b.button("Employee login", icon=":material/person:", width="stretch", type="primary",
                 on_click=choose, args=("member",))
        return
    st.button("Back", icon=":material/arrow_back:", on_click=choose, args=(None,))
    st.title("Admin login" if role == "admin" else "Employee login", anchor=False)
    with st.form(f"login_{role}"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in", type="primary", width="stretch"):
            user, error = sign_in(username, password, role)
            if error:
                st.error(error)
            else:
                remember(user["id"])
                st.rerun()
    if role == "member":
        st.caption("No login, or forgot your password? Ask your admin.")


# ---------------------------------------------------------------- start

@st.cache_resource(show_spinner=False)
def start_alerts():
    alerts.start(DB_PATH, ZoneInfo(TIMEZONE))
    return True


def main():
    st.set_page_config("Daily Task Board", ":material/task_alt:", layout="wide")
    init_db()
    if MESSAGES:
        start_alerts()
    st.html(CSS)
    if is_christmas():
        st.html(CHRISTMAS_CSS)
    if css := theme_css():
        st.html(css)
    if message := st.session_state.pop("flash", None):
        st.toast(message)

    user = current_user()
    if not user or (user["role"] == "member" and not user["emp_id"]):
        _, middle, _ = st.columns([1, 1.3, 1])
        with middle:
            if user:
                st.title("Welcome", anchor=False)
                st.write("Fill in your profile once to open your tasks.")
                profile_form(user)
            else:
                login_screen()
        return

    account = st.Page(account_page, title="Settings", icon=":material/settings:", url_path="settings")
    if user["role"] == "admin":
        pages = [
            st.Page(overview_page, title="Overview", icon=":material/dashboard:", default=True),
            st.Page(all_tasks_page, title="Tasks", icon=":material/view_kanban:", url_path="tasks"),
            st.Page(leaderboard_page, title="Leaderboard", icon=":material/trophy:", url_path="leaderboard"),
            st.Page(team_page, title="Team", icon=":material/group:", url_path="team"),
            *([st.Page(messages_page, title="Messages", icon=":material/chat:", url_path="messages")]
              if MESSAGES else []),
            account]
    else:
        pages = [st.Page(my_tasks_page, title="My tasks", icon=":material/view_kanban:", default=True),
                 st.Page(leaderboard_page, title="Leaderboard", icon=":material/trophy:", url_path="leaderboard"),
                 st.Page(profile_page, title="My profile", icon=":material/person:", url_path="profile")]
    page = st.navigation(pages, position="top")
    st.session_state.page_run = True
    show_robot()
    page.run()


main()
