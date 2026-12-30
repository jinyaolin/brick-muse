/* The screens. None of them reads a key: brick.js owns the d-pad and calls in.
 *
 * Each screen is {where, render(into), hints, key?}. render fills the view and leaves the
 * list it wants focused in `this.box`.
 */
const screens = (() => {

const T = brick.T, row = brick.row, list = brick.list, esc = brick.esc;

/* -- Markdown, enough for what Muse writes --------------------------------- */
/* The Brick used to set documents itself (doctext.py, Pillow). Here the browser does it, so
 * this only has to turn Markdown into HTML and let the stylesheet do the rest. */

function markdown(text) {
  const lines = String(text || "").replace(/\r\n?/g, "\n").split("\n");
  const out = [];
  let para = [], listOpen = null, inCode = false, code = [], table = [];

  const flushPara = () => { if (para.length) { out.push(`<p>${inline(para.join(" "))}</p>`); para = []; } };
  const flushList = () => { if (listOpen) { out.push(`</${listOpen}>`); listOpen = null; } };
  const flushTable = () => {
    if (!table.length) return;
    const cells = r => r.replace(/^\||\|$/g, "").split("|").map(c => c.trim());
    const head = cells(table[0]);
    const body = table.slice(table[1] && /^[\s|:-]+$/.test(table[1]) ? 2 : 1);
    out.push("<table><thead><tr>" + head.map(c => `<th>${inline(c)}</th>`).join("") + "</tr></thead><tbody>"
      + body.map(r => "<tr>" + cells(r).map(c => `<td>${inline(c)}</td>`).join("") + "</tr>").join("")
      + "</tbody></table>");
    table = [];
  };
  const flushAll = () => { flushPara(); flushList(); flushTable(); };

  for (const raw of lines) {
    const line = raw.replace(/\t/g, "    ");
    if (/^\s*(```|~~~)/.test(line)) {
      if (inCode) { out.push(`<pre><code>${esc(code.join("\n"))}</code></pre>`); code = []; }
      else flushAll();
      inCode = !inCode;
      continue;
    }
    if (inCode) { code.push(line); continue; }

    if (/^\s*\|.*\|\s*$/.test(line)) { flushPara(); flushList(); table.push(line.trim()); continue; }
    flushTable();

    if (!line.trim()) { flushPara(); flushList(); continue; }

    let m;
    if ((m = /^(#{1,6})\s+(.*)$/.exec(line))) {
      flushAll();
      const level = Math.min(m[1].length, 3);
      out.push(`<h${level}>${inline(m[2])}</h${level}>`);
    } else if (/^\s*([-*_])\s*\1\s*\1[\s-*_]*$/.test(line)) {
      flushAll(); out.push("<hr>");
    } else if ((m = /^\s*[-*+]\s+(.*)$/.exec(line))) {
      flushPara();
      if (listOpen !== "ul") { flushList(); out.push("<ul>"); listOpen = "ul"; }
      out.push(`<li>${inline(m[1])}</li>`);
    } else if ((m = /^\s*\d+[.)]\s+(.*)$/.exec(line))) {
      flushPara();
      if (listOpen !== "ol") { flushList(); out.push("<ol>"); listOpen = "ol"; }
      out.push(`<li>${inline(m[1])}</li>`);
    } else if ((m = /^\s*>\s?(.*)$/.exec(line))) {
      flushPara(); flushList();
      out.push(`<blockquote>${inline(m[1])}</blockquote>`);
    } else {
      flushList();
      para.push(line.trim());
    }
  }
  if (inCode && code.length) out.push(`<pre><code>${esc(code.join("\n"))}</code></pre>`);
  flushAll();
  return out.join("\n");
}

function inline(text) {
  return esc(text)
    .replace(/`([^`]+)`/g, (_, c) => `<code>${c}</code>`)
    .replace(/!\[([^\]]*)\]\(([^)]+)\)/g, (_, alt) => esc(T("(圖:{0})", alt || "")))
    .replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, t, u) => `<a href="${esc(u)}">${t}</a>`)
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/(^|\W)\*([^*]+)\*/g, "$1<i>$2</i>");
}

/* -- home ------------------------------------------------------------------ */

/* The plain list of places: START reaches it from the room, for anyone who would rather
 * not walk. */
function index() {
  return {
    where: "Brick",
    hints: [["A", T("打開")]],
    async render(into) {
      into.innerHTML = "";
      const s = brick.state();
      const places = [
        {tint: "#4a5c84", name: T("訊息"), under: T(s.busy) || T("跟 NIKI 說話"),
         badge: s.unread ? String(s.unread) : "", go: () => brick.go(messages())},
        {tint: "#7a6a3f", name: T("檔案櫃"), under: T("專案、筆記與成果"), go: () => brick.go(cabinet())},
        {tint: "#3f7a52", name: T("任務"), under: T(s.progress || ""), go: () => brick.go(tasks())},
        {tint: "#8a4a6a", name: T("行事曆"), go: () => brick.go(simple("calendar", T("行事曆")))},
        {tint: "#a4662f", name: T("看板"), go: () => brick.go(simple("board", T("看板")))},
        {tint: "#686c7a", name: T("設定"), under: T(s.link || ""), go: () => brick.go(settings())},
      ];
      this.box = list(into, places.map(p => row(p)));
      // The unread count and what Niki is doing change while this is open, so the two rows
      // that say so are repainted from the stream rather than left stale.
      this.stop && this.stop();
      this.stop = brick.onState(now => {
        const rows = [...this.box.children];
        const badge = rows[0].querySelector(".badge");
        if (now.unread && !badge) rows[0].insertBefore(
          Object.assign(document.createElement("span"), {className: "badge", textContent: now.unread}),
          rows[0].lastElementChild);
        else if (badge) badge.textContent = now.unread || (badge.remove(), "");
        rows[0].querySelector(".under").textContent = T(now.busy) || T("跟 NIKI 說話");
        rows[2].querySelector(".under").textContent = T(now.progress || "");
      });
    },
  };
}

/* -- messages -------------------------------------------------------------- */

function messages() {
  return {
    where: T("訊息"),
    hints: [["↑↓", T("捲動")], ["A", T("回到最新")], ["X", T("說話")]],
    async render(into) {
      const got = await brick.get("messages", {limit: 60});
      into.innerHTML = "";
      if (!got.messages.length) {
        into.innerHTML = `<p class="empty">${esc(T("還沒有訊息。"))}</p>`;
        this.box = null;
        return;
      }
      for (const m of got.messages) {
        const mine = m.role === "owner" || m.role === "me";
        const node = document.createElement("div");
        node.className = "msg " + (mine ? "me" : "them");
        node.innerHTML = `<div class="who">${esc(m.title || (mine ? T("我") : "NIKI"))} · ${esc(brick.when(m.time))}</div>`
          + `<div class="text">${esc(m.text || "")}</div>`;
        if (m.document) node.onclick = () => openDocument(m.title || T("文件"), m.document);
        into.appendChild(node);
      }
      into.scrollTop = into.scrollHeight;
      this.box = null;                     /* the list scrolls; nothing here is chosen */
    },
    key(name) {
      const view = document.getElementById("view");
      if (name === "up") { view.scrollTop -= 220; return true; }
      if (name === "down") { view.scrollTop += 220; return true; }
      if (name === "a") { view.scrollTop = view.scrollHeight; return true; }
      if (name === "x") { brick.go(talk()); return true; }
      return false;
    },
  };
}

/* -- answering ------------------------------------------------------------- */

/* The owner answers by speaking. The Brick's on-screen keyboard draws its letters from
 * the browser's XKB layouts, so it can write English and not a word of Chinese; the
 * microphone has no such limit, and it is how the office has always taken an answer.
 * brickd records -- A sends what was said, B throws it away. */
function talk(purpose, target) {
  return {
    where: T("跟 NIKI 說話"),
    hints: [["A", T("送出")], ["B", T("取消")]],
    async render(into) {
      into.innerHTML = `<div class="talk"><p class="big" id="talk-line">${esc(T("聆聽中…"))}</p>`
        + `<p class="clock" id="talk-clock">0:00</p>`
        + `<p class="quiet">${esc(T("說完按 A 送出,按 B 取消。"))}</p></div>`;
      this.box = null;
      this.sent = false;
      const line = document.getElementById("talk-line");
      try {
        const got = await brick.post("say", {action: "listen", purpose: purpose || "", target});
        this.started = (got.started || 0) * 1000;
      } catch (err) {
        this.failed = true;
        line.textContent = T("麥克風打不開。");
        document.getElementById("talk-clock").textContent = "";
        return;
      }
      const clock = document.getElementById("talk-clock");
      this.tick = setInterval(() => {
        const s = Math.max(0, Math.round((Date.now() - this.started) / 1000));
        clock.textContent = Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
      }, 250);
      // Brickd stops a note at its length cap on its own; follow it rather than count here.
      this.stop = brick.onState(now => {
        if (!this.sent && now.voice && !now.voice.recording) this.done(T("送出了。"));
      });
    },

    /* The screen behind this one is drawn first and the word comes after: the room writes
     * its own line as it is drawn, and would wipe anything put there before. */
    async done(text) {
      this.sent = true;
      clearInterval(this.tick);
      this.stop && this.stop();
      await brick.back();
      brick.flash(text);
    },

    leave() { clearInterval(this.tick); this.stop && this.stop(); },

    async key(name) {
      if (this.failed) return false;         /* nothing is running: B goes back as usual */
      if (name === "a") {
        this.sent = true;                    /* before the await, so the stream does not race */
        await brick.post("say", {action: "send"});
        await this.done(T("送出了。"));
        return true;
      }
      if (name === "b") {
        this.sent = true;
        await brick.post("say", {action: "cancel"});
        await this.done(T("取消了。"));
        return true;
      }
      return true;                           /* while it listens, nothing else happens */
    },
  };
}

/* -- the filing cabinet ---------------------------------------------------- */

const projectOf = item => (item.group || "").split("/").filter(Boolean).pop() || T("其他");
const isNote = item => String(item.key || "").toLowerCase().endsWith(".md");

function cabinet() {
  return {
    where: T("檔案櫃"),
    hints: [["A", T("打開")], ["X", T("跟 NIKI 對檔案")]],
    async render(into) {
      const got = await brick.get("cabinet");
      into.innerHTML = "";
      const byProject = new Map();
      for (const item of got.items) {
        const name = projectOf(item);
        if (!byProject.has(name)) byProject.set(name, []);
        byProject.get(name).push(item);
      }
      if (!byProject.size) {
        into.innerHTML = `<p class="empty">${esc(T("檔案櫃還是空的。"))}</p>`;
        this.box = null;
        return;
      }
      const rows = [...byProject].map(([name, items]) => row({
        tint: "#7a6a3f", name, under: T("{0} 件", String(items.length)),
        go: () => brick.go(project(name, items)),
      }));
      this.box = list(into, rows);
    },
    async key(name) {
      if (name !== "x") return false;
      await brick.post("cabinet", {action: "sync"});
      return true;
    },
  };
}

function project(name, items) {
  const PARTS = {"summary.md": T("摘要"), "quest.md": T("任務"),
                 "research.md": T("研究"), "log.md": T("紀錄")};
  const partOf = item => String(item.key || "").split("/").pop().toLowerCase();
  const order = Object.keys(PARTS);
  const sorted = [...items].sort((a, b) => {
    const ai = order.indexOf(partOf(a)), bi = order.indexOf(partOf(b));
    return (ai < 0 ? 99 : ai) - (bi < 0 ? 99 : bi) || String(a.key).localeCompare(String(b.key));
  });
  return {
    where: name,
    hints: [["A", T("打開")]],
    async render(into) {
      into.innerHTML = "";
      this.box = list(into, sorted.map(item => {
        const part = PARTS[partOf(item)];
        return row({
          tint: isNote(item) ? "#3f7a52" : "#686c7a",
          name: part || item.title,
          under: part ? item.title : (item.summary || ""),
          side: isNote(item) ? "" : T("需要網路"),
          go: () => isNote(item) ? openNote(item) : brick.go(file(item)),
        });
      }));
    },
  };
}

/* A note is already on the Brick, so it opens the moment the button is pressed. */
async function openNote(item) {
  const {text} = await brick.post("cabinet", {action: "text", item});
  if (text) brick.go(document_(item.title, text));
  else brick.go(file(item));
}

function file(item) {
  return {
    where: item.title,
    hints: [["A", T("打開")]],
    async render(into) {
      into.innerHTML = item.summary ? `<p class="lead">${esc(item.summary)}</p>` : "";
      const rows = [];
      if (item.url) rows.push(row({
        tint: "#4a5c84", name: T("用瀏覽器開"), under: item.url,
        go: () => brick.post("browse", {url: item.url}),
      }));
      rows.push(row({tint: "#9a9ead", name: T("返回"), go: () => brick.back()}));
      this.box = list(into, rows);
    },
  };
}

function document_(title, text) {
  return {
    where: title,
    hints: [["↑↓", T("捲動")], ["A", T("下一頁")], ["B", T("關閉")]],
    async render(into) {
      // The title heads the document, but only when the words do not already open with one:
      // a note written by Muse usually starts with its own "# ...", and two titles in a row
      // read like a mistake. (brickd's keep_page does the same for the same reason.)
      const own = /^\s*#\s/.test(text || "");
      into.innerHTML = `<article class="doc">${own ? "" : `<h1>${esc(title)}</h1>`}${markdown(text)}</article>`;
      into.scrollTop = 0;
      this.box = null;
    },
    key(name) {
      const view = document.getElementById("view");
      if (name === "up") { view.scrollTop -= 240; return true; }
      if (name === "down") { view.scrollTop += 240; return true; }
      if (name === "a") { view.scrollTop += view.clientHeight - 70; return true; }
      return false;
    },
  };
}

async function openDocument(title, path) {
  /* a document Muse sent with brick.page, kept on the Brick under state/pages/ */
  const got = await brick.get("document", {path}).catch(() => ({text: ""}));
  if (got.text) brick.go(document_(title, got.text));
}

/* -- tasks ----------------------------------------------------------------- */

function tasks() {
  const STATUS = {working: T("進行中"), done: T("完成"), new: T("待辦")};
  return {
    where: T("任務"),
    hints: [["A", T("打開")]],
    async render(into) {
      const got = await brick.get("tasks");
      into.innerHTML = "";
      if (!got.tasks.length) {
        into.innerHTML = `<p class="empty">${esc(T("目前沒有任務。"))}</p>`;
        this.box = null;
        return;
      }
      this.box = list(into, got.tasks.map(t => row({
        tint: t.status === "done" ? "#3f7a52" : t.status === "working" ? "#a4662f" : "#9a9ead",
        name: t.title,
        under: t.result || t.body || "",
        side: STATUS[t.status] || t.status,
        go: () => brick.go(document_(t.title, t.result || t.body || "")),
      })));
    },
  };
}

/* -- calendar and board, which are both just lists ------------------------- */

function simple(name, title) {
  return {
    where: title,
    hints: [["X", T("更新")]],
    async render(into) {
      const got = await brick.get(name);
      into.innerHTML = "";
      const items = got.items || [];
      if (!items.length) {
        into.innerHTML = `<p class="empty">${esc(T("這裡還沒有東西。"))}</p>`;
        this.box = null;
        return;
      }
      this.box = list(into, items.map(i => row({
        tint: "#9a9ead",
        name: i.title || i.text || i.summary || JSON.stringify(i).slice(0, 60),
        under: i.when || i.date || i.note || "",
        side: i.done ? T("完成") : "",
      })));
    },
    async key(k) {
      if (k !== "x") return false;
      await brick.post(name, {action: "sync"});
      return true;
    },
  };
}

/* -- settings -------------------------------------------------------------- */

function settings() {
  return {
    where: T("設定"),
    hints: [["A", T("選擇")]],
    async render(into) {
      const got = await brick.get("settings");
      into.innerHTML = "";
      const rows = [];
      const languages = got.languages || {};
      rows.push(row({
        tint: "#4a5c84", name: T("語言"), under: languages[got.language] || got.language,
        go: () => brick.go(languageList(got)),
      }));
      rows.push(row({
        tint: "#686c7a", name: T("開機自動啟動"), side: got.autostart ? T("開") : T("關"),
        go: async () => { await brick.post("settings", {action: "autostart", on: !got.autostart});
                          brick.replace(settings()); },
      }));
      rows.push(row({
        tint: "#3f7a52", name: got.paired ? T("已配對") : T("尚未配對"),
        under: T(brick.state().link || ""),
        go: () => brick.post("settings", {action: "link_check"}),
      }));
      this.box = list(into, rows);
    },
  };
}

function languageList(got) {
  return {
    where: T("語言"),
    hints: [["A", T("選擇")]],
    async render(into) {
      into.innerHTML = "";
      this.box = list(into, Object.entries(got.languages || {}).map(([code, name]) => row({
        mark: code === got.language ? "●" : "○", name, under: code,
        go: async () => { await brick.post("settings", {action: "language", code}); location.reload(); },
      })));
    },
  };
}

return {index, messages, talk, cabinet, tasks, settings, simple, document: document_, markdown};
})();
