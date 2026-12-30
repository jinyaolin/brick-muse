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
  out.push({x0: -1, y0: -1, x1: plan.cols + 1, y1: 1});         /* the wall along the top */
  return out;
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
        `<b>X</b> ${brick.esc(T("按住說話"))} · <b>B</b> ${brick.esc(T("知道了"))} · ` +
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
        walk(dt, held, niki, solid, plan);
        const found = nearest(niki, plan);
        if (found !== near) {
          near = found;
          sayNothing();                   /* walking away ends what she was saying */
          setLine(near);
        }
        draw(paint, plan, niki, near);
        /* The seconds climb while she listens, and a notice has to stop being shown. */
        if (voice || said) setLine(near);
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
      /* Push to talk: let the button go and it is sent. A tap was a slip of the thumb. */
      if (voice && voice.push === name) endTalk(performance.now() - voice.at >= TAP_MS);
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

let voice = null;                   /* {started, push, at, purpose} while the mic is open */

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
  if (voice) return;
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
  if (first || message.role === "owner" || message.role === "me" || !message.text) return;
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

function walk(dt, held, niki, solid, plan) {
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
    const [rx, ry, rw, rh] = plan.rug;
    paint.fillStyle = "rgba(120,190,180,.45)";
    paint.fillRect(rx * t, ry * t, rw * t, rh * t);
    paint.strokeStyle = "rgba(80,150,140,.6)";
    paint.lineWidth = 3;
    paint.strokeRect(rx * t + 1.5, ry * t + 1.5, rw * t - 3, rh * t - 3);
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

  blit(paint, sprite(`niki-${niki.facing}-${niki.frame}-0`),
       Math.round(niki.x * t), Math.round(niki.y * t));

  /* While she listens she comes forward, large, as she does in a call. */
  if (voice) {
    const w = plan.cols * t, h = plan.rows * t;
    paint.fillStyle = "rgba(250, 248, 242, .82)";
    paint.fillRect(0, 0, w, h);
    const blink = Math.floor(Date.now() / 160) % 24 === 0;
    const face = sprite(`face-expecting-0-${blink ? "closed" : "wide"}-0`);
    if (face.complete && face.naturalWidth) {
      const scale = (h * 0.98) / face.naturalHeight;
      const fw = face.naturalWidth * scale, fh = face.naturalHeight * scale;
      paint.drawImage(face, Math.round((w - fw) / 2), Math.round(h - fh), Math.round(fw), Math.round(fh));
    }
  }
}

function blit(paint, image, x, y) {
  if (image.complete && image.naturalWidth) paint.drawImage(image, x, y);
}

/* -- what a thing offers --------------------------------------------------- */

function openStation(station) {
  brick.go({
    where: T(station.name),
    hints: [["A", T("選擇")], ["B", T("返回")]],
    async render(into) {
      into.innerHTML = "";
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
