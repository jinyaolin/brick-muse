/* The office, as a room you walk around in.
 *
 * The same room the Brick has always drawn: the layout comes from /app/api/office (the one
 * definition, with Muse's own menu items already merged in) and every piece of art from
 * /app/sprite/… , which is office.py's own drawing rendered to a PNG. So this is not a
 * second office — it is the office, on a canvas, with the walking and the menus here.
 */
const room = (() => {

const T = brick.T;

const SPEED = 5.2;          /* tiles a second */
const STEP_S = 0.18;        /* how often the walking frame turns over */
const REACH = 0.35;        /* how close her drawing has to come for a thing to offer itself */

let plan = null;            /* the room, as /app/api/office gives it */
const art = new Map();      /* sprite name -> Image */

function sprite(name) {
  let image = art.get(name);
  if (!image) {
    image = new Image();
    image.src = "/app/sprite/" + name + ".png";
    art.set(name, image);
  }
  return image;
}

const rgb = c => `rgb(${c[0]},${c[1]},${c[2]})`;

/* What is solid, as rectangles in tiles. Not whole tiles: brickd measures what each piece
 * of the art actually covers (`box`, in pixels of its own image), so she walks around the
 * drawing. A tile grid would stop her a plant's worth of empty space short on one side and
 * let her stand inside the desk on the other. */
function solids(plan) {
  const t = plan.tile, out = [];
  const add = (tx, ty, box) => out.push({
    x0: tx + box[0] / t, y0: ty + box[1] / t,
    x1: tx + box[2] / t, y1: ty + box[3] / t,
  });
  const whole = [0, 0, t, t];
  for (const s of plan.stations) add(s.tiles[0][0], s.tiles[0][1], s.box || whole);
  for (const d of plan.decor || []) add(d.tile[0], d.tile[1], d.box || whole);
  /* The work desks, all but the office's own, which is a station already. */
  for (const d of (plan.desks || []).slice(1)) add(d.tile[0], d.tile[1], d.box || whole);
  out.push({x0: -1, y0: -1, x1: plan.cols + 1, y1: 1});         /* the wall along the top */
  return out;
}

/* One of her other selves is as solid as the furniture while she is standing there -- the
 * office closes her tile the same way. She comes and goes, so this is asked for per frame. */
function cloneSolids(plan) {
  const t = plan.tile, box = plan.niki_box || [0, 0, t, t];
  return (brick.state().clones || []).map(c => ({
    x0: c.tile[0] + box[0] / t, y0: c.tile[1] + box[1] / t,
    x1: c.tile[0] + box[2] / t, y1: c.tile[1] + box[3] / t,
  }));
}

const overlaps = (a, b) => a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;

/* How far apart two rectangles are, 0 when they touch. */
function gap(a, b) {
  const dx = Math.max(b.x0 - a.x1, a.x0 - b.x1, 0);
  const dy = Math.max(b.y0 - a.y1, a.y0 - b.y1, 0);
  return Math.hypot(dx, dy);
}

/* Where she is, as the rectangle her drawing covers. */
function bodyAt(x, y, plan) {
  const t = plan.tile, box = plan.niki_box || [0, 0, t, t];
  return {x0: x + box[0] / t, y0: y + box[1] / t, x1: x + box[2] / t, y1: y + box[3] / t};
}

/* -- the screen ------------------------------------------------------------ */

function office() {
  let niki = null;            /* where she stands: kept across a trip into a menu */
  let held = null, raf = 0, near = null, stop = null;

  return {
    where: "",
    bare: true,                       /* the room draws its own bar and its own line */

    async render(into) {
      plan = plan || await brick.get("office");
      niki = niki || {x: plan.start[0], y: plan.start[1], facing: "down", frame: 0, stepAt: 0};
      into.innerHTML =
        `<div class="room"><canvas id="room" width="${plan.cols * plan.tile}" height="${plan.rows * plan.tile}"></canvas></div>` +
        /* The buttons are out of the way until they are asked for: hold R and they are
         * there. One line of small print under what NIKI is saying, rather than a wall of
         * it wrapping onto a second line every time. */
        `<div class="say"><p class="line" id="line"></p><span class="more" id="more"></span>` +
        `<p class="keys" id="keys">${brick.esc(T("方向鍵 移動"))} · <b>A</b> ${brick.esc(T("互動"))} · ` +
        `<b>X</b> ${brick.esc(T("按住說話"))} · <b>Y</b>×2 ${brick.esc(T("通話"))} · ` +
        `<b>B</b> ${brick.esc(T("知道了"))} · ` +
        `<b>SELECT</b> ${brick.esc(T("訊息"))} · <b>START</b> ${brick.esc(T("選單"))}</p>` +
        `<p class="keys hint" id="keys-hint"><b>R</b> ${brick.esc(T("顯示按鍵"))}</p></div>`;
      this.box = null;
      showKeys(false);
      setLine(near);            /* back from a menu: the prompt goes up again at once */
      const canvas = document.getElementById("room");
      const paint = canvas.getContext("2d");
      paint.imageSmoothingEnabled = false;        /* pixel art stays pixel art */

      const solid = solids(plan);
      let last = performance.now();

      const frame = now => {
        const dt = Math.min((now - last) / 1000, 0.1);
        last = now;
        /* Whoever is standing in the room right now counts as solid too -- unless one of
         * them appeared on the very tile she is on, in which case she walks out of her. */
        const others = cloneSolids(plan);
        const body = bodyAt(niki.x, niki.y, plan);
        const blocking = others.some(o => overlaps(body, o)) ? solid : solid.concat(others);
        errand(niki, plan, blocking);     /* Muse may have sent her somewhere */
        walk(dt, held, niki, blocking, plan);
        const found = nearest(niki, plan);
        if (found !== near) {
          near = found;
          sayNothing();                   /* walking away ends what she was saying */
          setLine(near);
          /* Muse is told where she is standing, as it always was. */
          brick.here({station: (near && near.id) || "", name: (near && T(near.name)) || ""});
        }
        draw(paint, plan, niki, near);
        /* The seconds climb while she listens or talks, and a notice has to stop being shown. */
        if (voice || said || calling()) setLine(near);
        raf = requestAnimationFrame(frame);
      };
      raf = requestAnimationFrame(frame);

      this.leave = () => { cancelAnimationFrame(raf); stop && stop(); brick.onLine(null); };
      stop = brick.onState(now => { heardFromMuse(now.message); setLine(near); });
      heardFromMuse(brick.state().message);      /* what is already there is not news */
      /* Anything the rest of the page would have flashed along the bottom is said here
       * instead: this is where NIKI speaks. */
      brick.onLine((text, keep) => {
        if (!document.getElementById("line")) return false;
        say(text, keep);
        setLine(near);
        return true;
      });
    },

    key(name) {
      /* A call is a mode of its own, as it is on the Brick's own screen: she is forward and
       * large, the room is behind her, and the only thing to do is Y twice more to hang up
       * (counted on the release, below -- a press by itself is not yet a tap). */
      if (calling()) { if (name !== "y") return true; held = null; return true; }
      /* While she is listening the whole room is that: A sends what was said, B drops it,
       * and nothing else happens meanwhile. A note held open by a button ends on the
       * release instead (keyUp below). */
      if (voice) {
        if (voice.push) return true;
        if (name === "a") { endTalk(true); return true; }
        if (name === "b") { endTalk(false); return true; }
        return true;
      }
      if (DIRS[name]) { held = name; holdFor(name, () => { if (held === name) held = null; }); return true; }
      /* A turns the page of something long before it opens anything. */
      if (name === "a") { if (!turnPage() && near) openStation(near); return true; }
      if (TALK_KEYS[name]) { held = null; startTalk("", null, name); return true; }
      if (name === "r") { showKeys(true); return true; }
      if (name === "select") { brick.go(screens.messages()); return true; }
      if (name === "start") { brick.go(screens.index()); return true; }
      /* The room is the bottom of the stack, so B has nowhere to go back to: it puts
       * away what she is saying, which is how you are done reading it. */
      if (name === "b") { if (said) { sayNothing(); setLine(near); } return true; }
      return false;
    },

    keyUp(name) {
      if (held === name) held = null;
      if (name === "r") showKeys(false);
      /* Push to talk: let the button go and it is sent. A tap was a slip of the thumb --
       * unless a second one follows it, which is how a call is made and hung up. */
      const tap = voice && voice.push === name && performance.now() - voice.at < TAP_MS;
      /* The dropped note is let go of first: while its microphone is still open brickd will
       * not place a call, and the two taps would be refused by their own first half. */
      const done = voice && voice.push === name ? endTalk(!tap) : Promise.resolve();
      if (name === "y" && (tap || calling())) done.then(doubleTap);
    },
  };
}

const DIRS = {up: 1, down: 1, left: 1, right: 1};

function showKeys(on) {
  const keys = document.getElementById("keys"), hint = document.getElementById("keys-hint");
  if (!keys) return;
  keys.classList.toggle("on", !!on);
  hint.classList.toggle("on", !on);
}

/* -- speaking -------------------------------------------------------------- */
/* An answer is spoken, not typed: the Brick's on-screen keyboard draws its letters from
 * the browser's XKB layouts, so it writes English and not a word of Chinese.
 *
 * Two ways in, the two the office has always had. Hold X or Y and talk -- let go and it
 * is sent, a tap was a slip of the thumb. Or a menu item that asks for something spoken
 * opens the microphone and stays open: A sends, B drops it. Either way she comes forward,
 * large, so it is plain that now is the time to speak. */

const TALK_KEYS = {x: 1, y: 1};
const TAP_MS = 300;                 /* shorter than this and nothing was said */
const DOUBLE_MS = 600;              /* two taps this close together are one gesture */

let voice = null;                   /* {started, push, at, purpose} while the mic is open */
let lastTap = 0;                    /* when Y was last tapped, for the double-tap below */

/* -- a call ---------------------------------------------------------------- */
/* Tap Y twice and the call starts; twice more and it ends. One gesture for both, the one
 * the office has had from the beginning, so there is no second thing to remember. */

const CALL_LABELS = {connecting: "接通中…", listening: "聆聽中,請說話", speaking: "Muse 說話中"};

function callState() { return (brick.state().call || {}).state || "idle"; }
function calling() { return callState() !== "idle"; }

function doubleTap() {
  const now = performance.now();
  if (now - lastTap >= DOUBLE_MS) { lastTap = now; return; }
  lastTap = 0;
  const hanging = calling();
  brick.post("say", {action: "call"})
    .then(() => { if (!hanging) { say(T("接通中…")); warmFaces(); } })
    /* The one way this is refused: a voice note is being recorded, so her ear is taken. */
    .catch(() => { say(T("現在不能通話。")); setLine(); });
}

/* The faces a call will want, fetched while it is still being connected -- each one is drawn
 * by brickd the first time it is asked for, and a mouth that waits for that is a mouth that
 * misses the word. One at a time: thirty at once would be thirty drawings at once. */
function warmFaces() {
  const want = ["connecting-0-closed-0", "connecting-0-closed-1"];
  for (const mouth of [0, 1, 2, 3])
    for (const eyes of ["open", "closed", "happy"])
      for (const lift of [0, 1]) want.push(`speaking-${mouth}-${eyes}-${lift}`);
  for (const eyes of ["open", "closed"])
    for (const lift of [0, 1]) want.push(`listening-0-${eyes}-${lift}`);
  const next = () => {
    const name = want.shift();
    if (!name) return;
    const image = sprite("face-" + name);
    if (image.complete) next();
    else { image.onload = next; image.onerror = next; }
  };
  next();
}

/* What she says while she listens: the same lines the office shows, by what was asked for. */
const LISTEN_LINES = {
  tv: "聆聽中… 說出想看什麼(A 送出,B 取消)",
  mail: "聆聽中… 寫給誰、要說什麼(A 送出,B 取消)",
  music: "聆聽中… 說出想聽的歌或歌手(A 送出,B 取消)",
  calendar: "聆聽中… 說出要登記的事和時間(A 送出,B 取消)",
  goal: "聆聽中… 說出目標要怎麼改(A 送出,B 取消)",
  find: "聆聽中… 說出要找的檔案(A 送出,B 取消)",
  rework: "聆聽中… 說出要怎麼修改(A 送出,B 取消)",
  add: "聆聽中… 說出要追加的指示(A 送出,B 取消)",
  redo: "聆聽中… 說出哪裡要改(A 送出,B 取消)",
  task: "聆聽中… 說出要交辦的事(A 送出,B 取消)",
};

function startTalk(purpose, target, push) {
  if (voice || calling()) return;   /* her ear is already on the line */
  const mine = {started: Date.now(), push: push || null, at: performance.now(),
                purpose: purpose || ""};
  voice = mine;
  sayNothing();
  setLine();
  /* A tap can end this before brickd has even answered, so the ending waits on the start:
   * a cancel that overtook its own listen would leave the microphone open. */
  mine.ready = brick.post("say", {action: "listen", purpose: purpose || "", target})
    .then(got => { if (voice === mine) mine.started = (got.started || 0) * 1000 || mine.started; },
          () => {
            if (voice === mine) { voice = null; say(T("麥克風打不開。")); setLine(); }
            throw new Error("no microphone");
          });
  mine.ready.catch(() => {});                 /* its failure is handled above */
}

async function endTalk(send) {
  const mine = voice;
  if (!mine) return;
  voice = null;
  try {
    await mine.ready;
  } catch (err) {
    return;                                   /* it never started: the line already says so */
  }
  await brick.post("say", {action: send ? "send" : "cancel"}).catch(() => {});
  say(send ? T("送出了。") : "");
  setLine();
}

function clock(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
}

/* -- the dialogue box ------------------------------------------------------ */
/* One writer, so nothing wipes anything else. The microphone comes first, then what NIKI
 * is saying, then what is within reach, and failing that whatever she is busy with.
 *
 * Two kinds of thing get said. A notice is a word about what just happened ("sent") and
 * goes away by itself. A message from NIKI is hers, and stays until it has been read --
 * which is the point of her saying it here rather than only in the messages. */

const NOTICE_S = 3;

let said = "";              /* what she is saying */
let saidUntil = 0;          /* when a notice gives up the box; 0 for a message, which waits */
let pages = [], page = 0;   /* a long message, cut to what the box holds; A turns it */

function say(text, keep) {
  said = text || "";
  saidUntil = said && !keep ? Date.now() + NOTICE_S * 1000 : 0;
  pages = [];               /* cut afresh: it needs the box, which only drawing has */
  page = 0;
}

function sayNothing() { said = ""; saidUntil = 0; pages = []; page = 0; }

/* Cut what she is saying into what the box can hold at a time. The box is a fixed height,
 * so this asks it: fill it, and if it has more in it than it shows, take less. */
function cutToPages(line, text) {
  const out = [], fits = () => line.scrollHeight <= line.clientHeight;
  let rest = text;
  line.textContent = text;
  if (fits()) return [text];
  while (rest) {
    let low = 1, high = rest.length, best = 1;
    while (low <= high) {                     /* the most that still fits */
      const middle = (low + high) >> 1;
      line.textContent = rest.slice(0, middle);
      if (fits()) { best = middle; low = middle + 1; } else high = middle - 1;
    }
    /* Break at a space where there is one, so a word is not cut in half. Chinese has
     * none, and is fine broken anywhere. */
    const space = rest.lastIndexOf(" ", best);
    const cut = space > best * 0.6 ? space + 1 : best;
    out.push(rest.slice(0, cut).trim());
    rest = rest.slice(cut);
  }
  return out;
}

/* A is the next page while there is one; the last page it puts away, as B does. */
function turnPage() {
  if (pages.length < 2) return false;
  if (page + 1 < pages.length) page += 1;
  else sayNothing();
  setLineNow();
  return true;
}

let lineNear = null;        /* what was within reach when the line was last written */
const setLineNow = () => setLine(lineNear);

function setLine(near) {
  lineNear = near;
  const line = document.getElementById("line");
  if (!line) return;
  if (said && saidUntil && Date.now() > saidUntil) sayNothing();
  const more = document.getElementById("more");
  if (calling()) {
    const call = brick.state().call || {};
    line.textContent = T(CALL_LABELS[call.state] || "接通中…")
      + "  " + clock((call.seconds || 0) * 1000) + "    " + T("連按兩次 Y 掛斷");
    more.classList.remove("on");
    return;
  }
  if (voice) {
    const asked = LISTEN_LINES[voice.purpose];
    line.textContent = (asked ? T(asked) : T("聆聽中… 放開 {0} 送出", (voice.push || "X").toUpperCase()))
      + "  " + clock(Date.now() - voice.started);
    more.classList.remove("on");
    return;
  }
  if (said) {
    if (!pages.length) pages = cutToPages(line, said);
    line.textContent = pages[Math.min(page, pages.length - 1)];
    more.classList.toggle("on", page + 1 < pages.length);
    return;
  }
  more.classList.remove("on");
  line.textContent = near ? T("{0}:按 A", T(near.name))
                          : (brick.state().busy ? T(brick.state().busy) : "");
}

/* What NIKI has just said, from the stream. Her words are kept; the owner's own are not
 * worth reading back, and neither is a message that was already there when the room opened. */
let heard = 0;
function heardFromMuse(message) {
  if (!message || !message.time || message.time <= heard) return;
  const first = !heard;
  heard = message.time;
  if (first || message.role === "owner" || message.role === "me") return;
  /* A document (brick.page) or a picture (brick.image) opens where it stands, the way it
   * did on the Brick's own screen -- its title alone, said in the room, would only be a
   * cue to go and look for it. Its words are said too, for when it is closed again. */
  if (message.document || message.image) {
    say(T(message.text || message.title || ""), true);
    screens.openMessage(message);
    return;
  }
  if (!message.text) return;
  say(message.text, true);
}

/* She walks while the button is down and stops when it comes up, so the release above is
 * what ends a step. This is only the safety net for a release that never arrives (a button
 * let go while another screen was in front, say): the browser repeats a held key, so each
 * repeat renews the window and holding stays holding. */
const holding = new Map();
function holdFor(name, release) {
  clearTimeout(holding.get(name));
  holding.set(name, setTimeout(release, 900));
}

/* -- an errand from Muse (brick.niki) --------------------------------------- */
/* Muse can walk her over to something and give her a word to say over her head. She takes
 * herself there: the owner's own button always wins, so a route is dropped the moment they
 * take over -- it is her going somewhere, not the controls being taken away. */

const EMOTE_S = 5;

let route = [];             /* tiles still to walk through */
let errandAt = 0;           /* the errand already taken, by its stamp */
let emote = "", emoteUntil = 0;

function errand(niki, plan, solid) {
  const told = brick.state().niki;
  if (!told || !told.at || told.at <= errandAt) return;
  errandAt = told.at;
  if (told.emote) { emote = told.emote; emoteUntil = Date.now() + EMOTE_S * 1000; }
  route = [];
  if (!told.go) return;
  const station = plan.stations.find(s => s.id === told.go);
  if (station) route = routeTo(niki, station, plan, solid);
}

/* The way there, as whole tiles. The room is 16x8, so the plainest search finds it: a step
 * at a time outwards from where she is, keeping only tiles her own drawing fits on. */
function routeTo(niki, station, plan, solid) {
  const free = (x, y) => {
    if (x < 0 || y < 1 || x >= plan.cols || y >= plan.rows) return false;
    const body = bodyAt(x, y, plan);
    return !solid.some(thing => overlaps(body, thing));
  };
  const goal = new Set();
  for (const [sx, sy] of station.tiles)
    for (const [dx, dy] of [[0, 1], [0, -1], [-1, 0], [1, 0]])
      if (free(sx + dx, sy + dy)) goal.add((sx + dx) + "," + (sy + dy));
  if (!goal.size) return [];
  const from = Math.round(niki.x) + "," + Math.round(niki.y);
  const back = new Map([[from, null]]);
  const queue = [from];
  while (queue.length) {
    const here = queue.shift();
    if (goal.has(here)) {
      const path = [];
      for (let at = here; at; at = back.get(at))
        path.unshift(at.split(",").map(Number));
      return path.slice(1);
    }
    const [x, y] = here.split(",").map(Number);
    for (const [dx, dy] of [[0, 1], [0, -1], [-1, 0], [1, 0]]) {
      const next = (x + dx) + "," + (y + dy);
      if (back.has(next) || !free(x + dx, y + dy)) continue;
      back.set(next, here);
      queue.push(next);
    }
  }
  return [];
}

/* One step of a route: she walks to the next tile and takes the one after it. */
function walkRoute(dt, niki, plan) {
  const [tx, ty] = route[0];
  const step = SPEED * dt;
  const dx = tx - niki.x, dy = ty - niki.y;
  if (Math.hypot(dx, dy) <= step) {
    niki.x = tx;
    niki.y = ty;
    route.shift();
  } else {
    niki.facing = Math.abs(dx) >= Math.abs(dy) ? (dx < 0 ? "left" : "right")
                                               : (dy < 0 ? "up" : "down");
    niki.x += (dx / Math.hypot(dx, dy)) * step;
    niki.y += (dy / Math.hypot(dx, dy)) * step;
  }
  const now = performance.now() / 1000;
  if (now - niki.stepAt > STEP_S) { niki.frame ^= 1; niki.stepAt = now; }
}

function walk(dt, held, niki, solid, plan) {
  if (held) route = [];             /* the owner took over: she stops being sent */
  if (!held && route.length) { walkRoute(dt, niki, plan); return; }
  if (!held) { niki.frame = 0; return; }
  const by = {up: [0, -1], down: [0, 1], left: [-1, 0], right: [1, 0]}[held];
  niki.facing = held;
  const step = SPEED * dt;
  /* One axis at a time, so a side that is blocked stops only that side: she slides along
   * a desk instead of sticking to its corner. */
  slide(niki, by[0] * step, 0, solid, plan);
  slide(niki, 0, by[1] * step, solid, plan);
  const now = performance.now() / 1000;
  if (now - niki.stepAt > STEP_S) { niki.frame ^= 1; niki.stepAt = now; }
}

function slide(niki, dx, dy, solid, plan) {
  if (!dx && !dy) return;
  const x = niki.x + dx, y = niki.y + dy;
  const body = bodyAt(x, y, plan);
  if (body.x0 < 0 || body.y0 < 0 || body.x1 > plan.cols || body.y1 > plan.rows) return;
  for (const thing of solid) if (overlaps(body, thing)) return;
  niki.x = x;
  niki.y = y;
}

/* One of her other selves, as something to walk up to and press A on. Kept by her question,
 * so that standing beside her is one thing and not a new one on every frame: the room reacts
 * to what is within reach changing, and a fresh object each time would be a change each time. */
const asStations = new Map();

function asStation(clone) {
  const mark = clone.key + "\n" + clone.question;
  if (!asStations.has(mark)) {
    asStations.clear();                 /* only the one she is beside matters */
    asStations.set(mark, {
      id: "", name: clone.label || T("分身"), tiles: [clone.tile], asking: clone,
      question: clone.question,
      menu: clone.options.map((option, i) => ({label: option, answer: i})),
    });
  }
  const station = asStations.get(mark);
  station.tiles = [clone.tile];
  station.asking = clone;
  return station;
}

/* What she could reach out and touch: the thing her own drawing is nearly against. */
function nearest(niki, plan) {
  const body = bodyAt(niki.x, niki.y, plan), t = plan.tile, whole = [0, 0, t, t];
  let best = null, bestAway = REACH;
  for (const s of plan.stations) {
    const box = s.box || whole, [tx, ty] = s.tiles[0];
    const away = gap(body, {x0: tx + box[0] / t, y0: ty + box[1] / t,
                            x1: tx + box[2] / t, y1: ty + box[3] / t});
    if (away < bestAway) { bestAway = away; best = s; }
  }
  /* One of her other selves with a question for the owner is something to walk up to as
   * well: the question waits with the task rather than cutting into what is on screen. */
  for (const clone of brick.state().clones || []) {
    if (!clone.question) continue;
    const [cx, cy] = clone.tile;
    const away = gap(body, bodyAt(cx, cy, plan));
    if (away < bestAway) { bestAway = away; best = asStation(clone); }
  }
  return best;
}

/* -- drawing --------------------------------------------------------------- */

function draw(paint, plan, niki, near) {
  const t = plan.tile;
  const [floorA, floorB] = plan.floor;

  for (let y = 1; y < plan.rows; y++)
    for (let x = 0; x < plan.cols; x++) {
      paint.fillStyle = rgb((x + y) % 2 ? floorB : floorA);
      paint.fillRect(x * t, y * t, t, t);
    }

  if (plan.rug) {
    /* left, top, right, bottom -- in tiles, and the last two are on the rug, not past it. */
    const [left, top, right, bottom] = plan.rug;
    const rw = (right - left + 1) * t, rh = (bottom - top + 1) * t;
    paint.fillStyle = "rgba(120,190,180,.45)";
    paint.fillRect(left * t, top * t, rw, rh);
    paint.strokeStyle = "rgba(80,150,140,.6)";
    paint.lineWidth = 3;
    paint.strokeRect(left * t + 1.5, top * t + 1.5, rw - 3, rh - 3);
  }

  paint.fillStyle = rgb(plan.wall);
  paint.fillRect(0, 0, plan.cols * t, t);
  paint.fillStyle = rgb(plan.wall_trim);
  paint.fillRect(0, t - 6, plan.cols * t, 6);

  for (const d of plan.decor || []) blit(paint, sprite("f-" + d.kind + "-1"), d.tile[0] * t, d.tile[1] * t);

  const order = [...plan.stations].sort((a, b) => a.tiles[0][1] - b.tiles[0][1]);
  for (const s of order) {
    const [x, y] = s.tiles[0];
    blit(paint, sprite("f-" + s.kind + "-" + s.tiles.length), x * t, y * t);
    if (s === near) {
      paint.strokeStyle = "rgba(250, 210, 120, .95)";
      paint.lineWidth = 4;
      paint.strokeRect(x * t + 2, y * t + 2, s.tiles.length * t - 4, t - 4);
    }
  }

  /* The work desks a task gets when it starts. The office's own is a station already. */
  for (const desk of (plan.desks || []).slice(1))
    blit(paint, sprite("f-desk-3"), desk.tile[0] * t, desk.tile[1] * t);

  /* Her other selves, each in her own colour: a task at its desk, a helper beside the thing
   * she is working at. Where they stand comes from brickd, which seats them the way the
   * Brick's own screen does. They walk on the spot, and say what they are up to. */
  const clones = brick.state().clones || [];
  const beat = Math.floor(Date.now() / 420) % 2, fast = Math.floor(Date.now() / 250);
  for (const clone of clones) {
    const [cx, cy] = clone.tile;
    blit(paint, sprite(`clone-${clone.look}-${clone.facing}-${beat}`), cx * t, cy * t);
    /* A question for the owner blinks instead of a stage: it is not something to read past. */
    bubble(paint, plan, cx * t, cy * t,
           clone.asking ? (fast % 4 < 3 ? "?" : "") : T(clone.label || ""));
  }

  blit(paint, sprite(`niki-${niki.facing}-${niki.frame}-0`),
       Math.round(niki.x * t), Math.round(niki.y * t));
  /* A word Muse gave her to say over her head (brick.niki), for a few seconds. */
  if (emote && Date.now() < emoteUntil)
    bubble(paint, plan, Math.round(niki.x * t), Math.round(niki.y * t), emote);

  /* While she listens, and all through a call, she comes forward, large. */
  if (voice || calling()) {
    const w = plan.cols * t, h = plan.rows * t;
    paint.fillStyle = "rgba(250, 248, 242, .82)";
    paint.fillRect(0, 0, w, h);
    /* Each face is its own drawing, fetched the first time it is wanted. Until it is here
     * the one before it stays up, so a mouth that has not arrived yet is not a blank. */
    let face = sprite("face-" + faceNow());
    if (face.complete && face.naturalWidth) lastFace = face; else face = lastFace || face;
    if (face && face.complete && face.naturalWidth) {
      const scale = (h * 0.98) / face.naturalHeight;
      const fw = face.naturalWidth * scale, fh = face.naturalHeight * scale;
      paint.drawImage(face, Math.round((w - fw) / 2), Math.round(h - fh), Math.round(fw), Math.round(fh));
    }
  }
}

/* Her face for this moment, by the same rules the Brick's own screen draws it by: her mouth
 * follows her voice, she nods along while the owner talks, and she blinks now and then. The
 * loudness arrives four times a second, so it is smoothed here into something that moves. */
let mouthAt = 0, nodAt = 0, lastFace = null;

function faceNow() {
  const call = brick.state().call || {};
  const [out, mic] = call.levels || [0, 0];
  mouthAt += ((out || 0) - mouthAt) * (out > mouthAt ? 0.4 : 0.25);
  nodAt += ((mic || 0) - nodAt) * 0.15;
  const clk = Date.now() / 1000;
  const blink = (clk % 3.7) < 0.13 || (1.9 < (clk % 7.3) && (clk % 7.3) < 2.02);
  /* Listening to a note being dictated is the office's "expecting": all ears, leaning in. */
  if (voice) return `expecting-1-${blink ? "closed" : "wide"}-${Math.floor(clk * 2.5) % 2}`;
  const state = call.state || "connecting";
  if (state === "connecting") return `connecting-0-closed-${Math.floor(clk * 2) % 2}`;
  if (state === "speaking") {
    const mouth = mouthAt > 0.30 ? 3 : mouthAt > 0.10 ? 2 : mouthAt > 0.02 ? 1 : 0;
    const eyes = blink ? "closed" : mouthAt > 0.42 ? "happy" : "open";
    return `speaking-${mouth}-${eyes}-${mouthAt > 0.10 ? 1 : 0}`;
  }
  return `${state}-0-${blink ? "closed" : "open"}-${nodAt > 0.05 ? Math.floor(clk * 3) % 2 : 0}`;
}

function blit(paint, image, x, y) {
  if (image.complete && image.naturalWidth) paint.drawImage(image, x, y);
}

/* The small label over one of her selves, the same one the Brick's own screen draws: what
 * she is doing, on paper, over her head. Cut rather than wrapped -- there is one line. */
const BUBBLE_W = 230;               /* as wide as the office lets a stage get */

function bubble(paint, plan, nx, ny, text) {
  if (!text) return;
  paint.font = "20px system-ui, sans-serif";
  paint.textBaseline = "top";
  while (text.length > 2 && paint.measureText(text).width > BUBBLE_W)
    text = text.slice(0, -2) + "…";
  const t = plan.tile, wide = Math.max(30, paint.measureText(text).width + 20);
  const left = Math.min(Math.max(4, nx + t / 2 - wide / 2), plan.cols * t - wide - 4);
  const top = Math.max(2, ny - 26);
  paint.fillStyle = "rgb(250, 248, 242)";       /* the office's own paper and ink */
  paint.strokeStyle = "rgb(38, 40, 48)";
  paint.lineWidth = 2;
  if (paint.roundRect) {
    paint.beginPath();
    paint.roundRect(left, top, wide, 28, 9);
    paint.fill();
    paint.stroke();
  } else {                                      /* an older WebKit: a square label will do */
    paint.fillRect(left, top, wide, 28);
    paint.strokeRect(left, top, wide, 28);
  }
  paint.fillStyle = "rgb(38, 40, 48)";
  paint.fillText(text, left + (wide - paint.measureText(text).width) / 2, top + 4);
}

/* -- what a thing offers --------------------------------------------------- */

function openStation(station) {
  brick.go({
    where: T(station.name),
    hints: [["A", T("選擇")], ["B", T("返回")]],
    async render(into) {
      /* One of her selves holding a question says it here, over her own answers. */
      into.innerHTML = station.question ? `<p class="lead">${brick.esc(station.question)}</p>` : "";
      const rows = (station.menu || []).map(item => brick.row({
        tint: "#4a5c84", name: T(item.label),
        go: () => chooseMenu(station, item),
      }));
      rows.push(brick.row({tint: "#9a9ead", name: T("返回"), go: () => brick.back()}));
      this.box = brick.list(into, rows);
    },
  });
}

/* The actions the room's menus name. One that has a screen of its own opens it; one that
 * is only a sentence returns that sentence, and the menu closes so NIKI says it in the
 * room, the way she always has. Anything not here says so rather than doing nothing. */
const ACTIONS = {
  cabinet: () => brick.go(screens.cabinet()),
  board: () => brick.go(screens.simple("board", T("看板"))),
  calendar_view: () => brick.go(screens.simple("calendar", T("行事曆"))),
  config: () => brick.go(screens.settings()),
  computer: () => brick.go(screens.tasks()),
  /* The arcade machine's own game, played here on the Brick and not through Muse. */
  game_2048: () => brick.go(game2048.screen()),
  /* Dictated, the way the office takes a new errand: the menu closes and she listens. */
  new_task: async () => { await brick.back(); startTalk("task"); },
  progress: () => brick.state().progress || T("現在沒有在跑的工作。"),

  /* The jukebox, the songs and the TV. What is chosen by speaking is dictated here too. */
  jukebox: () => brick.go(media.jukebox()),
  jukebox_volume: () => brick.go(media.volume()),
  jukebox_stop: async () => {
    await brick.post("media", {action: "jukebox_stop"});
    return T("好,停了。");
  },
  jukebox_now: () => {
    const on = brick.state().jukebox || {};
    return on.playing ? [on.title, on.now].filter(Boolean).join(" — ") : T("現在沒有在播。");
  },
  music: async () => { await brick.back(); startTalk("music"); },
  tv_search: async () => { await brick.back(); startTalk("tv"); },
  tv_results: () => brick.go(media.results()),
  tv_history: () => brick.go(media.history()),
  mail_tidy: async () => {
    await brick.post("say", {action: "tidy_mail"});
    return T("好,我去整理。");
  },
  mail_report: async () => (await brick.get("mail")).report || T("還沒有整理過。"),
};

async function chooseMenu(station, item) {
  /* Walking over to the one of her who has a question: the menu is its own answers. */
  if (station.asking) {
    await brick.post("say", {action: "answer", worker: station.asking.key, index: item.answer})
      .catch(() => {});
    await sayInRoom(T("好。"));
    return;
  }
  if (item.prompt) {
    await brick.post("say", {action: "ask", prompt: item.prompt, label: T(item.label)});
    await sayInRoom(T("好,我想一下。"));
    return;
  }
  const act = ACTIONS[item.action];
  const line = act ? await act() : T("這個還沒有搬到新畫面。");
  if (line) await sayInRoom(line);
}

/* Close the menu and put the words in the room's dialogue box. They stay up until NIKI
 * walks somewhere else. */
async function sayInRoom(text) {
  await brick.back();
  brick.flash(text, true);          /* an answer that was asked for waits to be read */
}

return {office, openStation};
})();
