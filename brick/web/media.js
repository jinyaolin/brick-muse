/* The jukebox, the songs and the TV.
 *
 * One thing to know before reading: while the page is up, the browser is holding the
 * display. The TV plays with mpv, which takes the screen the same way the browser does,
 * and two things cannot have it at once -- so a video started from here plays with its
 * sound only (brickd's `background`). Watching the picture means handing the display
 * over, which is the switch-over's business, not this screen's.
 *
 * The jukebox and the songs are sound to begin with, so they are all here.
 */
const media = (() => {

const T = brick.T, row = brick.row, list = brick.list, esc = brick.esc;

const clock = seconds => {
  const s = Math.max(0, Math.round(seconds || 0));
  return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
};

/* -- the jukebox ----------------------------------------------------------- */

function jukebox() {
  return {
    where: T("點唱機"),
    hints: [["A", T("播放")], ["X", T("停止播放")], ["Y", T("音量")]],
    async render(into) {
      const got = (await brick.get("media")).jukebox;
      into.innerHTML = "";
      const rows = [];
      if (got.playing) {
        rows.push(row({tint: "#3f7a52", name: got.title || T("播放中"), under: got.now || "",
                       side: T("停止播放"),
                       go: async () => { await brick.post("media", {action: "jukebox_stop"});
                                         brick.replace(jukebox()); }}));
      }
      for (const channel of got.channels || []) {
        rows.push(row({
          tint: channel.id === got.channel ? "#3f7a52" : "#8a4a6a",
          name: channel.title, under: (channel.genre || "").split("|").join(" · "),
          go: async () => { await brick.post("media", {action: "jukebox_play", channel});
                            brick.replace(jukebox()); },
        }));
      }
      this.box = list(into, rows);
    },
    async key(name) {
      if (name === "x") {
        await brick.post("media", {action: "jukebox_stop"});
        brick.replace(jukebox());
        return true;
      }
      if (name === "y") { brick.go(volume()); return true; }
      return false;
    },
  };
}

/* The one setting that is turned rather than chosen, so it gets a screen of its own. */
function volume() {
  return {
    where: T("音量"),
    hints: [["←→", T("調整")], ["B", T("返回")]],
    async render(into) {
      const got = (await brick.get("media")).jukebox;
      this.level = got.volume || 0;
      into.innerHTML = `<div class="dial"><p class="number" id="volume">${this.level}</p>`
        + `<div class="bar"><span id="volume-bar"></span></div></div>`;
      this.box = null;
      this.paint();
    },
    paint() {
      document.getElementById("volume").textContent = this.level;
      document.getElementById("volume-bar").style.width = this.level + "%";
    },
    async key(name) {
      const by = name === "left" ? -5 : name === "right" ? 5 : 0;
      if (!by) return false;
      this.level = Math.max(0, Math.min(100, this.level + by));
      this.paint();
      clearTimeout(this.soon);              /* one request when the turning stops */
      this.soon = setTimeout(() => brick.post("media", {action: "volume", volume: this.level}), 250);
      return true;
    },
    leave() { clearTimeout(this.soon); },
  };
}

/* -- the songs ------------------------------------------------------------- */

function songs() {
  return {
    where: T("YouTube 點歌"),
    hints: [["A", T("播放")], ["X", T("暫停")], ["←→", T("上一首 / 下一首")]],
    async render(into) {
      const got = (await brick.get("media")).music;
      into.innerHTML = "";
      const rows = [];
      if (got.loading) rows.push(row({tint: "#686c7a", name: T("載入中:{0}", got.loading)}));
      else if (got.song) rows.push(row({
        tint: "#3f7a52", name: got.song,
        under: `${clock(got.pos)} / ${clock(got.duration)}`,
        side: got.paused ? T("已暫停") : `${got.number}/${got.of}`,
      }));
      const queue = (got.queue || []).length ? got.queue : got.results || [];
      queue.forEach((song, index) => rows.push(row({
        tint: "#8a4a6a", name: song.title || song.id,
        under: song.channel || "", side: song.duration ? clock(song.duration) : "",
        go: async () => { await brick.post("media", {action: "music_play", index, songs: queue});
                          brick.replace(songs()); },
      })));
      if (!rows.length) {
        into.innerHTML = `<p class="empty">${esc(T("還沒有點過歌。到點唱機跟 NIKI 說想聽什麼。"))}</p>`;
        this.box = null;
        return;
      }
      listOpen = true;
      this.box = list(into, rows);
    },
    leave() { listOpen = false; },
    async key(name) {
      if (name === "x") {
        await brick.post("media", {action: "music_pause"});
        brick.replace(songs());
        return true;
      }
      if (name === "left" || name === "right") {
        await brick.post("media", {action: "music_step", by: name === "left" ? -1 : 1});
        brick.replace(songs());
        return true;
      }
      return false;
    },
  };
}

/* -- the TV ---------------------------------------------------------------- */

/* Three ways to watch, because the display can only belong to one thing at a time.
 *
 * A: YouTube's own page, here in the browser. Its player has its own full screen, and the
 *    browser has the GStreamer behind it (libav decodes H.264 and VP9) -- B comes back.
 *    Whether this machine is quick enough for it is a thing to find out, not to assume.
 * X: the sound only, with the page left where it is: mpv plays with no video output at
 *    all, so it never goes near the screen the browser is holding.
 * Y: the picture, on the Brick's own screen. The browser quits, the Muse screen opens and
 *    plays it the way it always has, and when it ends the screen comes back to the page.
 */
const youtube = video => "https://m.youtube.com/watch?v=" + encodeURIComponent(video.id)
  + (video.pos ? "&t=" + Math.floor(video.pos) : "");

async function listen(video, start) {
  await brick.post("media", {action: "tv_play", video, start: start || 0, background: true});
  brick.flash(T("只有聲音:畫面在瀏覽器手上。"));
}

async function watchHere(video, start) {
  brick.flash(T("把畫面交給影片,看完回到這裡。"), true);
  await brick.post("media", {action: "tv_play", video, start: start || 0, here: true});
}

function tvList(title, pick) {
  return {
    where: title,
    hints: [["A", T("看 YouTube")], ["X", T("只聽聲音")], ["Y", T("在機器螢幕上看")]],
    async render(into) {
      const got = (await brick.get("media")).tv;
      const videos = pick(got);
      into.innerHTML = "";
      if (!videos.length) {
        into.innerHTML = `<p class="empty">${esc(T("這裡還沒有東西。"))}</p>`;
        this.box = null;
        return;
      }
      this.videos = videos;
      listOpen = true;
      this.box = list(into, videos.map(video => row({
        tint: "#a4662f", name: video.title || video.id,
        under: video.channel || (video.pos ? T("看到 {0}", clock(video.pos)) : ""),
        side: video.duration ? clock(video.duration) : "",
        go: () => { location.href = youtube(video); },
      })));
    },
    leave() { listOpen = false; },
    async key(name) {
      if (name !== "x" && name !== "y") return false;
      const video = (this.videos || [])[[...this.box.children].findIndex(r => r.classList.contains("on"))];
      if (!video) return true;
      if (name === "x") await listen(video, video.pos || 0);
      else await watchHere(video, video.pos || 0);
      return true;
    },
  };
}

const results = () => tvList(T("搜尋結果"), tv => tv.results || []);
const history = () => tvList(T("看過的影片"), tv => tv.history || []);

/* When NIKI has looked something up, the list comes up by itself: the office opens a menu
 * over the room when a search lands, and this is that. What was already found when the
 * page opened is not news. */
let listOpen = false;       /* one of these lists is the screen: replace it, do not stack */

function watchForFinds() {
  let seenTv = (brick.state().tv || {}).found || 0;
  let seenSongs = (brick.state().music || {}).found || 0;
  let seenFiles = (brick.state().cabinet || {}).found || 0;
  brick.onState(now => {
    const tv = now.tv || {}, song = now.music || {}, files = now.cabinet || {};
    const freshTv = (tv.found || 0) > seenTv, freshSongs = (song.found || 0) > seenSongs;
    const freshFiles = (files.found || 0) > seenFiles;
    seenTv = Math.max(seenTv, tv.found || 0);
    seenSongs = Math.max(seenSongs, song.found || 0);
    seenFiles = Math.max(seenFiles, files.found || 0);
    const screen = freshTv && tv.results ? results()
                 : freshSongs && song.results ? songs()
                 : freshFiles && files.results ? picked() : null;
    if (screen) (listOpen ? brick.replace : brick.go)(screen);
  });
}

/* The few files Muse picked out of the cabinet for the owner (brick.cabinet show). */
function picked() {
  return {
    where: T("找到的檔案"),
    hints: [["A", T("打開")], ["B", T("返回")]],
    async render(into) {
      const got = await brick.get("cabinet");
      into.innerHTML = "";
      listOpen = true;
      const rows = (got.found || []).map(item => brick.row({
        tint: "#4a5c84", name: item.title, under: item.summary || "",
        go: () => screens.openCabinetItem(item),
      }));
      rows.push(brick.row({tint: "#9a9ead", name: T("返回"), go: () => brick.back()}));
      this.box = brick.list(into, rows);
    },
    leave() { listOpen = false; },
  };
}

return {jukebox, volume, songs, results, history, watchForFinds};
})();
