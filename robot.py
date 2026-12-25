"""The robot at the top of the page: live countdown, overdue alert, sound and desktop notification."""
import streamlit as st

ROBOT = """<svg class="robot" viewBox="0 0 120 130" aria-hidden="true">
    <g class="arm"><rect x="100" y="66" width="11" height="32" rx="5.5" fill="#5B7FA8"/></g>
    <rect x="9" y="72" width="11" height="32" rx="5.5" fill="#5B7FA8"/>
    <rect x="40" y="108" width="13" height="16" rx="5" fill="#45526A"/>
    <rect x="67" y="108" width="13" height="16" rx="5" fill="#45526A"/>
    <rect x="26" y="70" width="68" height="42" rx="12" fill="#7FA3CC"/>
    <circle class="lamp" cx="60" cy="91" r="8"/>
    <rect x="18" y="26" width="84" height="48" rx="16" fill="#A9C4E2"/>
    <rect x="28" y="36" width="64" height="28" rx="11" fill="#1B2434"/>
    <circle class="eye" cx="46" cy="49" r="5.5"/><circle class="eye" cx="74" cy="49" r="5.5"/>
    <path class="mouth happy" d="M52 57 Q60 62 68 57"/><path class="mouth worried" d="M52 60 Q60 55 68 60"/>
    <g class="hat"><path d="M30 26 Q44 0 88 6 L92 20 Q84 12 78 13 Q88 18 90 26 Z" fill="#C62828"/>
      <rect x="24" y="21" width="72" height="10" rx="5" fill="#fff" stroke="#D9E0EA"/>
      <circle cx="92" cy="20" r="7" fill="#fff" stroke="#D9E0EA"/></g>
  </svg>"""

HTML = """
<div class="bot" hidden>
  ROBOT
  <div class="say" role="status">
    <div class="head"></div><ul class="list"></ul>
    <div class="next"><span class="label"></span> <b class="clock"></b></div>
    <button class="allow" type="button" hidden>Turn on desktop notifications</button>
  </div>
</div>
<div class="corner" hidden>
  <div class="pop" role="alert" hidden><b></b><p></p><div class="links"></div><button type="button">Close</button></div>
  <button class="badge late" type="button">ROBOT<span class="count"></span></button>
</div>
""".replace("ROBOT", ROBOT)

CSS = """
:host, * {box-sizing:border-box;}
[hidden] {display:none !important;}
.bot {display:flex; align-items:center; gap:16px; font-family:var(--st-font); color:#1B2434;}
.robot {width:92px; flex:none; overflow:visible;}
.eye {fill:#7DE3A8;} .lamp {fill:#7DE3A8;} .mouth {fill:none; stroke:#7DE3A8; stroke-width:2.5; stroke-linecap:round;}
.worried {display:none;}
.say {flex:1; min-width:0; background:#fff; border:1px solid #C9D6E6; border-radius:12px; padding:12px 16px; font-size:15px; line-height:1.45;}
.head {font-weight:700; font-size:17px; overflow-wrap:anywhere;}
.list {margin:4px 0; padding-left:20px;} .list li {overflow-wrap:anywhere;} .list:empty {display:none;}
.clock {font-variant-numeric:tabular-nums; white-space:nowrap;} .next {overflow-wrap:anywhere;}
button {font:inherit; font-size:14px; font-weight:600; margin-top:8px; padding:6px 12px; border-radius:8px;
  border:1px solid #9AA8BC; background:#fff; color:#1B2434; cursor:pointer;}
button:focus-visible {outline:3px solid #2563EB; outline-offset:2px;}
.late .say {background:#C62828; border-color:#C62828; color:#fff;}
.late .eye, .late .lamp {fill:#FF8A80;} .late .mouth {stroke:#FF8A80;}
.late .happy {display:none;} .late .worried {display:inline;}
.no-hat .hat {display:none;}
.corner {position:fixed; z-index:1000000; right:16px; bottom:16px; display:flex; align-items:flex-end; gap:10px;
  max-width:calc(100vw - 32px); font-family:var(--st-font); pointer-events:none;} .corner > * {pointer-events:auto;}
.badge {position:relative; flex:none; width:76px; height:76px; margin:0; padding:8px; border-radius:50%;
  background:#fff; border:3px solid #C62828; box-shadow:0 6px 20px rgba(27,36,52,.3);}
.badge .robot {width:48px; height:52px;}
.count {position:absolute; top:-8px; right:-6px; min-width:28px; height:28px; padding:0 7px; border-radius:14px;
  background:#C62828; color:#fff; border:2px solid #fff; font-size:14px; line-height:24px; font-weight:700; text-align:center;}
.pop {width:300px; min-width:0; background:#fff; color:#1B2434; border:2px solid #C62828;
  border-radius:14px 14px 2px 14px; padding:14px 16px; font-size:15px; line-height:1.45;
  box-shadow:0 10px 30px rgba(27,36,52,.28); overflow-wrap:anywhere;}
.pop b {color:#A61B1B; font-size:17px;}
.pop.good {border-color:#1B7A43;} .pop.good b {color:#1B7A43;}
.badge:not(.late) {border-color:#1B7A43;} .badge:not(.late) .count {background:#1B7A43;} .links {display:flex; flex-direction:column; gap:8px; margin-top:10px;} .links:empty {display:none;}
.links a {background:#1B7A43; color:#fff; font-weight:600; font-size:14px; text-decoration:none; padding:8px 12px; border-radius:8px;}
.links a:focus-visible {outline:3px solid #2563EB; outline-offset:2px;}
.pop p {margin:4px 0 0; white-space:pre-line;}
@media (prefers-reduced-motion: no-preference) {
  .late .robot {animation:hop 1.1s ease-in-out infinite;}
  .late .arm {animation:wave .55s ease-in-out infinite alternate; transform-origin:105px 70px;}
  .late .lamp {animation:blink .8s steps(2) infinite;}
}
@keyframes hop {0%,60%,100% {transform:none} 30% {transform:translateY(-7px)}}
@keyframes wave {from {transform:rotate(-150deg)} to {transform:rotate(-190deg)}}
@keyframes blink {50% {opacity:.25}}
@media (max-width:640px) {.robot {width:62px} .bot {gap:10px} .say {padding:10px 12px}}
"""

JS = """
// Kept outside the component so that page changes do not repeat an alert.
const memory = window.__taskRobot ??= {waiting: new Set(), badges: new Set(), sound: null};

function beep() {
  try {
    const ctx = memory.sound ??= new AudioContext();
    ctx.resume();
    [0, .22, .44].forEach((t, i) => {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = [660, 880, 1040][i];
      g.gain.setValueAtTime(.12, ctx.currentTime + t);
      g.gain.exponentialRampToValueAtTime(.001, ctx.currentTime + t + .2);
      o.connect(g).connect(ctx.destination);
      o.start(ctx.currentTime + t); o.stop(ctx.currentTime + t + .2);
    });
  } catch (e) { /* sound is optional */ }
}

function left(ms) {
  const s = Math.max(0, Math.ceil(ms / 1000)), two = n => String(n).padStart(2, "0");
  const h = Math.floor(s / 3600);
  return (h ? h + ":" : "") + two(Math.floor(s / 60) % 60) + ":" + two(s % 60);
}

export default function ({data, parentElement, setTriggerValue}) {
  const $ = q => parentElement.querySelector(q);
  const bot = $(".bot"), pop = $(".pop"), allow = $(".allow"), badge = $(".badge");
  const offset = data.now - Date.now();          // follow the server's clock
  const received = Date.now();
  const late = data.tasks.filter(t => t.late), waiting = data.tasks.filter(t => !t.late);
  const next = waiting[0];
  let asked = 0;

  bot.hidden = !late.length && !next;
  bot.className = "bot" + (late.length ? " late" : "") + (data.hat ? "" : " no-hat");
  $(".head").textContent = late.length
    ? (late.length === 1 ? "1 task is overdue!" : late.length + " tasks are overdue!")
    : "You are on time. Keep going!";
  if (!late.length && data.admin) $(".head").textContent = "No overdue tasks right now.";
  $(".list").replaceChildren(...late.slice(0, 3).map(t => {
    const li = document.createElement("li");
    li.textContent = t.text + " (" + t.by + " late)";
    return li;
  }));
  if (late.length > 3) {
    const li = document.createElement("li");
    li.textContent = "and " + (late.length - 3) + " more";
    $(".list").append(li);
  }
  $(".next").hidden = !next;
  if (next) $(".label").textContent = "Next: " + next.text + ". Time left:";

  // The little robot in the corner: red while anything is overdue, green when a badge was just earned
  const corner = $(".corner");
  const drawCorner = () => {
    corner.hidden = !late.length && pop.hidden;
    badge.classList.toggle("late", !!late.length);
    corner.classList.toggle("no-hat", !data.hat);
    $(".count").textContent = late.length || "\u2605";
    badge.setAttribute("aria-label", late.length ? late.length + " overdue. Show the list" : "Badges");
  };
  const closePop = () => { pop.hidden = true; drawCorner(); };
  const openPop = (title, lines, tasks, good) => {
    pop.querySelector("b").textContent = title;
    pop.querySelector("p").textContent = lines.join("\\n");
    pop.classList.toggle("good", !!good);
    $(".links").replaceChildren(...tasks.filter(t => t.link).slice(0, 5).map(t => {
      const a = document.createElement("a");
      a.href = t.link; a.target = "_blank"; a.rel = "noopener";
      a.textContent = "WhatsApp " + t.person + (tasks.length > 1 ? ": " + t.text : "");
      return a;
    }));
    pop.hidden = false;
    clearTimeout(memory.hide);
    drawCorner();
  };
  const few = (list, show) => list.slice(0, 5).map(show).concat(list.length > 5 ? ["and " + (list.length - 5) + " more"] : []);
  const lateLines = list => few(list, t => t.text + " (" + t.by + " late)");
  const count = n => n + (n === 1 ? " badge" : " badges");
  badge.onclick = () => pop.hidden && late.length ? openPop("Overdue now", lateLines(late), late) : closePop();
  pop.querySelector("button").onclick = closePop;
  drawCorner();

  // What is new: tasks whose time ran out while this browser was counting down, and badge changes
  const fresh = late.filter(t => memory.waiting.has(t.key));
  memory.waiting = new Set(waiting.map(t => t.key));
  const events = data.events.filter(e => !memory.badges.has(e.id));
  events.forEach(e => memory.badges.add(e.id));
  const won = events.filter(e => e.kind === "earned"), lost = events.filter(e => e.kind === "lost");
  if (fresh.length || events.length) {
    const lines = [], total = "You now have " + count(data.badges) + ".";
    if (fresh.length) lines.push(...lateLines(fresh));
    if (won.length) lines.push("+" + count(won.length) + " for finishing on time:", ...few(won, e => e.title));
    if (lost.length) lines.push("\u2212" + count(lost.length) + (fresh.length ? " for going past the due time." : " for going past the due time:"),
                                ...(fresh.length ? [] : few(lost, e => e.title)));
    if (events.length) lines.push(total);
    const title = fresh.length ? (fresh.length === 1 ? "Time is up!" : "Time is up for " + fresh.length + " tasks!")
      : !lost.length ? "Well done! Badge earned" : !won.length ? "Badge lost" : "Your badges changed";
    const linked = fresh.filter(t => t.link);
    openPop(title, lines, fresh, won.length && !lost.length && !fresh.length);
    // With a WhatsApp button the pop-up waits for the admin; otherwise it closes by itself
    if (!linked.length) memory.hide = setTimeout(closePop, 20000);
    beep();
    if (fresh.length) try {
      if (window.Notification?.permission === "granted") {
        const note = new Notification(title, {
          body: fresh.map(t => t.text).join(", ") + (lost.length ? "\\n1 badge lost. ".replace("1 badge", count(lost.length)) + total : "")
            + (linked.length === 1 ? "\\nClick to open WhatsApp" : ""),
          icon: "app/static/robot.png", tag: fresh.map(t => t.key).join(), requireInteraction: true});
        note.onclick = () => {
          window.focus();
          if (linked.length === 1) window.open(linked[0].link, "_blank", "noopener");
          note.close();
        };
      }
    } catch (e) { /* some phones do not allow this */ }
  }
  if (data.events.length) setTriggerValue("seen", Math.max(...data.events.map(e => e.id)));

  const canAsk = () => window.isSecureContext && window.Notification?.permission === "default";
  allow.hidden = !canAsk();
  allow.onclick = async () => { await Notification.requestPermission(); allow.hidden = !canAsk(); };

  function busy() {   // do not redraw the page while someone is filling something in
    const a = document.activeElement;
    return !!document.querySelector('[role="dialog"]') || (a && /INPUT|TEXTAREA/.test(a.tagName));
  }
  function tick() {
    const now = Date.now();
    if (next) $(".clock").textContent = left(next.due - now - offset);
    if (now - asked < 5000) return;
    if (data.stale && !busy()) { asked = now; setTriggerValue("refresh", now); }
    else if ((next && now + offset > next.due + 300) || now - received > 30000 && now - asked > 30000) {
      asked = now; setTriggerValue("check", now);
    }
  }
  clearInterval(parentElement.__timer);
  parentElement.__timer = setInterval(tick, 1000);
  tick();
  return () => clearInterval(parentElement.__timer);
}
"""

_robot = st.components.v2.component("task_robot", html=HTML, css=CSS, js=JS)


def show(data):
    """Draw the robot. Returns (redraw the page?, id of the newest badge change shown)."""
    result = _robot(data=data, key="task_robot", on_check_change=lambda: None,
                    on_refresh_change=lambda: None, on_seen_change=lambda: None)
    return bool(result.refresh), result.seen
