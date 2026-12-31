/* The core of the Muse screen: talking to brickd, the owner's words, and the d-pad.
 *
 * There is no pointer in the browser's app mode, so the whole interface is one focused thing
 * at a time. A screen declares what can be focused; the router below moves between them and
 * decides what each button means. Screens themselves (screens.js) never read a key.
 *
 * Buttons, as the browser's app mode delivers them (measured on the device, keys.html):
 *   d-pad ArrowUp/Down/Left/Right   A Enter   B Escape
 *   X F13   Y F14   L F15   R F16   SELECT F17   START F18
 */
const brick = (() => {

const API = "/app/api/";

/* -- talking to brickd ----------------------------------------------------- */

async function get(name, params) {
  const query = params ? "?" + new URLSearchParams(params) : "";
  const answer = await fetch(API + name + query);
  if (!answer.ok) throw new Error((await answer.json().catch(() => ({}))).error || answer.status);
  return answer.json();
}

async function post(name, body) {
  const answer = await fetch(API + name, {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body || {}),
  });
  if (!answer.ok) throw new Error((await answer.json().catch(() => ({}))).error || answer.status);
  return answer.json();
}

/* -- the owner's words ----------------------------------------------------- */
/* The same tables the rest of the Brick reads (brick/lang/*.json), with i18n.py's rules:
 * an exact match, else a {0} template, else the source text itself. */

let words = {}, templates = [], muse = "", standIn = "Niki";
/* dates and times follow the owner's language too, not the browser's idea of it */
let locale = "zh-TW";

/* The texts call the Muse by a stand-in name; the owner's own goes in last, the way
 * i18n.named() does it on the Brick's side. */
function named(text) {
  if (!muse || muse === standIn || !/iki/i.test(text)) return text;
  return text.split(standIn.toUpperCase()).join(muse.toUpperCase()).split(standIn).join(muse);
}

function T(text, ...args) {
  let out = words[text];
  if (out === undefined) {
    for (const [pattern, into] of templates) {
      const m = pattern.exec(text);
      if (m) { out = into.replace(/\{(\d+)\}/g, (_, i) => m[+i + 1]); break; }
    }
  }
  if (out === undefined) out = text;
  return named(out.replace(/\{(\d+)\}/g, (_, i) => args[+i] ?? ""));
}

async function loadWords() {
  const got = await get("language").catch(() => null);
  if (!got) return;
  locale = got.language || "zh-TW";
  muse = got.muse || "";
  standIn = got.stand_in || "Niki";
  if (got.language === got.source) { words = {}; templates = []; return; }
  words = got.words || {};
  templates = [];
  for (const [from, into] of Object.entries(words)) {
    if (!from.includes("{0}")) continue;
    const pattern = "^" + from.split(/\{\d+\}/).map(escapeRe).join("(.*)") + "$";
    templates.push([new RegExp(pattern), into]);
  }
}

const escapeRe = s => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/* -- what is going on right now -------------------------------------------- */

let state = {};
const watchers = new Set();

function onState(fn) { watchers.add(fn); return () => watchers.delete(fn); }

function listen() {
  const events = new EventSource(API + "events");
  events.addEventListener("state", e => {
    state = JSON.parse(e.data);
    paintBar();
    paintAsk();
    for (const fn of watchers) { try { fn(state); } catch (err) { console.error(err); } }
  });
  events.onerror = () => { el("link").textContent = T("連線中斷"); el("link").className = "chip bad"; };
}

/* -- the bar across the top ------------------------------------------------ */

const el = id => document.getElementById(id);

function paintBar() {
  const link = el("link");
  if (!state.paired) { link.textContent = T("尚未配對"); link.className = "chip bad"; }
  else if (state.link) { link.textContent = T(state.link); link.className = "chip"; }
  else { link.textContent = T("已連線"); link.className = "chip good"; }

  const b = state.battery || {};
  const battery = el("battery");
  /* no ⚡: neither the device's font nor the browser's has it, and an empty box reads as a fault */
  battery.textContent = (b.percent ?? "—") + "%" + (b.usb_power ? " " + T("充電中") : "");
  battery.className = "chip" + (!b.usb_power && b.percent <= 15 ? " bad" : "");

  el("clock").textContent = new Date().toLocaleTimeString(locale, {hour: "2-digit", minute: "2-digit"});
}

/* -- a question from Muse, which comes before anything else ---------------- */

let askOpen = false;

function paintAsk() {
  const ask = state.ask;
  if (!ask) {
    if (askOpen) { askOpen = false; el("ask").hidden = true; current && current.focusAgain(); }
    return;
  }
  if (askOpen) return;
  askOpen = true;
  el("ask").hidden = false;
  el("askq").textContent = ask.question;
  const box = el("asko");
  box.innerHTML = "";
  ask.options.forEach((option, i) => {
    const row = document.createElement("div");
    row.className = "row";
    row.innerHTML = `<span class="mark">${i + 1}</span><span class="title">${esc(option)}</span>`;
    row.onclick = () => post("say", {action: "answer", index: i});
    box.appendChild(row);
  });
  focusIn(box, 0);
}

/* -- focus: the one thing the d-pad is on ---------------------------------- */

let focusBox = null, focusAt = 0;

function focusables(box) { return [...box.querySelectorAll(".row")]; }

function focusIn(box, at) {
  focusBox = box;
  move(at - focusAt || 0, at);
}

function move(by, to) {
  if (!focusBox) return;
  const rows = focusables(focusBox);
  if (!rows.length) return;
  rows.forEach(r => r.classList.remove("on"));
  focusAt = to !== undefined ? to : Math.max(0, Math.min(rows.length - 1, focusAt + by));
  focusAt = Math.max(0, Math.min(rows.length - 1, focusAt));
  const row = rows[focusAt];
  row.classList.add("on");
  row.scrollIntoView({block: "nearest"});
}

function chosen() {
  if (!focusBox) return;
  const row = focusables(focusBox)[focusAt];
  if (row && row.onclick) row.onclick();
}

/* -- screens: a stack, because B goes back --------------------------------- */

const stack = [];
let current = null;

async function go(screen) {
  stack.push(screen);
  await show(screen);
}

async function back() {
  if (stack.length <= 1) return false;
  stack.pop();
  await show(stack[stack.length - 1], true);
  return true;
}

async function replace(screen) {
  stack.pop();
  stack.push(screen);
  await show(screen);
}

async function show(screen, returning) {
  if (current && current.leave) current.leave();   // a screen that runs (the room) stops here
  current = screen;
  // The room draws its own clock and its own line along the bottom, so the page's bar and
  // hints step aside for it.
  document.body.classList.toggle("bare", !!screen.bare);
  el("where").textContent = screen.where || "Brick";
  el("view").innerHTML = '<p class="loading">…</p>';
  el("hint").innerHTML = "";
  focusBox = null;
  if (!returning) screen.at = 0;
  await screen.render(el("view"));
  screen.focusAgain = () => { if (screen.box) focusIn(screen.box, screen.at || 0); };
  screen.focusAgain();
  paintHint(screen);
  here({showing: screen.bare ? "room" : (screen.where || "")});
}

/* What the owner is looking at, told to brickd so that Muse can be told in turn ("Niki is
 * standing by the TV"). The room is drawn here now, so nobody else knows. Sent when it
 * settles rather than on every step: walking past three desks is not three things to say. */
let hereIs = {station: "", name: "", showing: ""}, hereOut = 0;

function here(part) {
  const next = {...hereIs, ...part};
  if (next.station === hereIs.station && next.showing === hereIs.showing) return;
  hereIs = next;
  clearTimeout(hereOut);
  hereOut = setTimeout(() => post("here", hereIs).catch(() => {}), 400);
}

/* A screen whose buttons change while it is open (2048: what A does depends on the board)
 * says so with brick.paintHints, rather than being shown again from the top. */
function paintHint(screen) {
  const hints = screen.hints || [];
  el("hint").innerHTML = hints.map(([key, what]) => `<span><b>${esc(key)}</b> ${esc(what)}</span>`).join("")
    + '<span class="spacer"></span>'
    + `<span>${esc(T("SELECT+START 離開"))}</span>`;
}

/* -- the keys -------------------------------------------------------------- */

const KEYS = {
  ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right",
  Enter: "a", Escape: "b", F13: "x", F14: "y", F15: "l", F16: "r",
  F17: "select", F18: "start",
};

async function key(name) {
  if (askOpen) {                           // a waiting question takes every button
    if (name === "up") move(-1);
    else if (name === "down") move(1);
    else if (name === "a") chosen();
    return;
  }
  const screen = current;
  if (screen && screen.key && await screen.key(name)) return;
  if (name === "up") move(-1);
  else if (name === "down") move(1);
  else if (name === "a") chosen();
  else if (name === "b") await back();
}

addEventListener("keydown", e => {
  const name = KEYS[e.key];
  if (!name) return;
  e.preventDefault();
  key(name).catch(err => console.error(err));
});

/* A screen that cares how long a button is held (the room, walking) reads the release.
 * The browser's app mode sends a real press and a real release for the d-pad, so holding
 * is holding -- nothing here has to wait for the key to start repeating. */
addEventListener("keyup", e => {
  const name = KEYS[e.key];
  if (!name) return;
  e.preventDefault();
  if (current && current.keyUp) current.keyUp(name);
});

/* -- small helpers screens use --------------------------------------------- */

const esc = s => String(s ?? "").replace(/[&<>"]/g, c =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));

/* A row of a list: the one shape nearly every screen is made of. */
function row(opts) {
  const node = document.createElement("div");
  node.className = "row";
  node.innerHTML =
    (opts.tint ? `<span class="tint" style="background:${esc(opts.tint)}"></span>` : "") +
    (opts.mark ? `<span class="mark">${esc(opts.mark)}</span>` : "") +
    `<span class="title"><span class="name">${esc(opts.name)}</span>` +
    (opts.under ? `<span class="under">${esc(opts.under)}</span>` : "") + "</span>" +
    (opts.badge ? `<span class="badge">${esc(opts.badge)}</span>` : "") +
    (opts.side ? `<span class="side">${esc(opts.side)}</span>` : "");
  if (opts.go) node.onclick = opts.go;
  return node;
}

function list(into, rows) {
  const box = document.createElement("div");
  box.className = "list";
  rows.forEach(r => box.appendChild(r));
  into.appendChild(box);
  return box;
}

/* A line that says what just happened and then gets out of the way. A screen that has
 * somewhere of its own to put it says so with onLine (the room has NIKI's dialogue box,
 * which is where she speaks); anywhere else it is a strip along the bottom. */
let liner = null;
function onLine(fn) { liner = fn; }

let flashOut = 0;
/* `keep` marks an answer the owner asked to hear, which should wait to be read; without
   it this is a notice about what just happened, and it goes away by itself. */
function flash(text, keep) {
  if (liner && liner(text, keep)) return;
  let node = document.getElementById("flash");
  if (!node) {
    node = Object.assign(document.createElement("div"), {id: "flash"});
    document.body.appendChild(node);
  }
  node.textContent = text;
  node.classList.add("on");
  clearTimeout(flashOut);
  flashOut = setTimeout(() => node.classList.remove("on"), keep ? 8000 : 2400);
}

function when(seconds) {
  if (!seconds) return "";
  const then = new Date(seconds * 1000), now = new Date();
  const sameDay = then.toDateString() === now.toDateString();
  return sameDay ? then.toLocaleTimeString(locale, {hour: "2-digit", minute: "2-digit"})
                 : then.toLocaleDateString(locale, {month: "numeric", day: "numeric"});
}

/* -- start ----------------------------------------------------------------- */

async function start() {
  // What the browser actually gave the page, into brickd's log: the room's box is cut to
  // fit this, and guessing at it from the screen's size has been wrong before.
  post("size", {width: innerWidth, height: innerHeight, ratio: devicePixelRatio}).catch(() => {});
  await loadWords();
  state = await get("state").catch(() => ({}));   // the first screen should not start blank
  paintBar();
  listen();
  setInterval(paintBar, 20000);
  media.watchForFinds();        // a search landing puts its list up, as the office does
  await go(room.office());
}

return {get, post, T, onState, state: () => state, go, back, replace, show,
        row, list, esc, when, flash, onLine, start, focusIn, move, here,
        paintHints: hints => paintHint({hints})};
})();
