/* 2048, at the arcade machine in the room.
 *
 * The game the Brick had before the screen moved into the browser (floating_2048.py, which
 * drew it with Pillow over the office). The rules below are that file's, line for line; the
 * drawing is the browser's now, so the tiles are elements that slide rather than a frame
 * redrawn four times a second.
 *
 * Nothing here goes to Muse: this is the Brick's own game. The board between sittings is
 * kept by brickd (/app/api/game -> hooks.game_save), in the same file the old one used, so
 * a game left half-played on the old screen is still here.
 *
 * A move is shown in two beats, as it always was: the tiles slide to where they end up
 * (SLIDE_MS), then the merged ones swell for a moment while the new tile grows in (POP_MS).
 */
const game2048 = (() => {

const T = brick.T, esc = brick.esc;

const SLIDE_MS = 150, POP_MS = 130;

/* The tiles' own colours, which are 2048's and not the office's. */
const COLOURS = {
  2: ["#eee4da", "#26282f"], 4: ["#ede0c8", "#26282f"], 8: ["#f2b179", "#f9f6f2"],
  16: ["#f59563", "#f9f6f2"], 32: ["#f67c5f", "#f9f6f2"], 64: ["#f65e3b", "#f9f6f2"],
  128: ["#edcf72", "#f9f6f2"], 256: ["#edcc61", "#f9f6f2"], 512: ["#edc850", "#f9f6f2"],
  1024: ["#edc53f", "#f9f6f2"], 2048: ["#edc22e", "#f9f6f2"],
};
const colour = value => COLOURS[value] || ["#3c3a32", "#f9f6f2"];

/* -- the rules ------------------------------------------------------------- */
/* No drawing, no keys, no saving: the same split the Python had. */

/* One row slid to the left; a tile merges at most once a move. Returns the new row, the
 * score gained and, for each tile, [from, to, value].
 * [2, 2, 4, 4] -> [4, 8, 0, 0], 12;  [4, 4, 4, 4] -> [8, 8, 0, 0], 16. */
function slideRow(row) {
  const tiles = [];
  row.forEach((v, i) => { if (v) tiles.push([i, v]); });
  const out = [], moves = [];
  let gained = 0, k = 0;
  while (k < tiles.length) {
    const [i, v] = tiles[k];
    moves.push([i, out.length, v]);
    if (k + 1 < tiles.length && tiles[k + 1][1] === v) {
      moves.push([tiles[k + 1][0], out.length, v]);
      out.push(v * 2);
      gained += v * 2;
      k += 2;
    } else {
      out.push(v);
      k += 1;
    }
  }
  while (out.length < 4) out.push(0);
  return [out, gained, moves];
}

class Game {
  constructor(saved) {
    this.best = 0;
    this.newGame();
    this.restore(saved || {});
  }

  restore(saved) {
    this.best = Math.max(0, Math.floor(saved.best) || 0);
    const board = saved.board;
    const whole = v => Number.isInteger(v) && v >= 0;
    if (Array.isArray(board) && board.length === 4
        && board.every(r => Array.isArray(r) && r.length === 4 && r.every(whole))
        && board.some(r => r.some(v => v))) {
      this.board = board.map(r => [...r]);
      this.score = Math.max(0, Math.floor(saved.score) || 0);
      this.keptGoing = !!saved.kept_going;
      this.spawned = null;
      this.moves = [];
      this.merged = new Set();
    }
  }

  saved() {
    return {board: this.board, score: this.score, best: this.best, kept_going: this.keptGoing};
  }

  newGame() {
    this.board = [[0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]];
    this.score = 0;
    this.keptGoing = false;
    this.spawned = null;
    this.moves = [];            /* the last move: [[r, c] from, [r, c] to, value] */
    this.merged = new Set();    /* "r,c" of the cells something merged into */
    this.spawn();
    this.spawn();
    this.spawned = null;
  }

  spawn() {
    const empty = [];
    for (let r = 0; r < 4; r++) for (let c = 0; c < 4; c++) if (!this.board[r][c]) empty.push([r, c]);
    if (!empty.length) { this.spawned = null; return false; }
    const [r, c] = empty[Math.floor(Math.random() * empty.length)];
    this.board[r][c] = Math.random() < 0.1 ? 4 : 2;
    this.spawned = [r, c];
    return true;
  }

  /* up, down, left or right. True when the board changed; only then does a new tile
   * appear, so pushing against a wall costs nothing. */
  slide(direction) {
    if (this.status() !== "playing") return false;
    if (!["up", "down", "left", "right"].includes(direction)) return false;
    const across = direction === "left" || direction === "right";
    const back = direction === "right" || direction === "down";
    const fresh = [[0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]];
    const moves = [], merged = new Set();
    let gained = 0;
    for (let n = 0; n < 4; n++) {
      /* place i along line n, counted from the wall slid towards */
      const cell = i => { const j = back ? 3 - i : i; return across ? [n, j] : [j, n]; };
      const line = [0, 1, 2, 3].map(i => { const [r, c] = cell(i); return this.board[r][c]; });
      const [slid, g, lineMoves] = slideRow(line);
      gained += g;
      slid.forEach((value, i) => { const [r, c] = cell(i); fresh[r][c] = value; });
      const seen = new Set();
      for (const [src, dst, value] of lineMoves) {
        moves.push([cell(src), cell(dst), value]);
        if (seen.has(dst)) merged.add(cell(dst).join(","));
        seen.add(dst);
      }
    }
    if (fresh.every((row, r) => row.every((v, c) => v === this.board[r][c]))) return false;
    this.board = fresh;
    this.moves = moves;
    this.merged = merged;
    this.score += gained;
    this.best = Math.max(this.best, this.score);
    this.spawn();
    return true;
  }

  canMove() {
    const b = this.board;
    for (let r = 0; r < 4; r++) for (let c = 0; c < 4; c++) {
      if (!b[r][c]) return true;
      if (c < 3 && b[r][c] === b[r][c + 1]) return true;
      if (r < 3 && b[r][c] === b[r + 1][c]) return true;
    }
    return false;
  }

  /* playing, won (2048 made, not yet chosen to go on) or over. */
  status() {
    if (!this.keptGoing && this.board.some(row => row.some(v => v >= 2048))) return "won";
    return this.canMove() ? "playing" : "over";
  }
}

/* -- the screen ------------------------------------------------------------ */

const HINTS = {
  playing: () => [["↑↓←→", T("移動")], ["X", T("重新開始")], ["B", T("關閉")]],
  won: () => [["A", T("繼續玩")], ["X", T("重新開始")], ["B", T("關閉")]],
  over: () => [["A", T("再玩一局")], ["B", T("關閉")]],
};

function screen() {
  return {
    where: "2048",
    hints: HINTS.playing(),

    async render(into) {
      const saved = await brick.get("game").catch(() => ({}));
      this.game = new Game(saved);
      this.box = null;             /* nothing to focus: every button is the game's */
      into.innerHTML = `<div class="game">
  <div class="board" id="g-board">
    <div class="cells" id="g-cells"></div>
    <div class="tiles" id="g-tiles"></div>
    <div class="over" id="g-over" hidden><p class="title" id="g-title"></p><p class="sub" id="g-sub"></p></div>
  </div>
  <div class="scores">
    <span class="name">2048</span>
    <span class="score"><b>${esc(T("最高"))}</b><i id="g-best">0</i></span>
    <span class="score"><b>${esc(T("分數"))}</b><i id="g-score">0</i></span>
  </div>
</div>`;
      /* The browser hands the page 620x465 on the Brick, so the board takes the biggest
       * square left beside the scores -- measured, not guessed at. */
      this.fit();
      this.onResize = () => { this.fit(); this.paint(); };
      addEventListener("resize", this.onResize);
      this.paint();
    },

    fit() {
      const board = document.getElementById("g-board");
      const room = board.parentElement;
      const scores = room.querySelector(".scores");
      const size = Math.max(160, Math.min(room.clientHeight,
                                          room.clientWidth - scores.offsetWidth - 18));
      this.size = size;
      this.gap = Math.max(5, Math.round(size * 0.0216));
      this.cell = (size - 5 * this.gap) / 4;
      board.style.width = board.style.height = size + "px";
      const cells = document.getElementById("g-cells");
      cells.innerHTML = "";
      for (let r = 0; r < 4; r++) for (let c = 0; c < 4; c++) {
        const hole = document.createElement("span");
        this.place(hole, r, c);
        cells.appendChild(hole);
      }
    },

    place(node, row, col) {
      node.style.width = node.style.height = this.cell + "px";
      node.style.transform = `translate(${this.gap + col * (this.cell + this.gap)}px,`
                           + `${this.gap + row * (this.cell + this.gap)}px)`;
    },

    tile(value, row, col) {
      const [fill, ink] = colour(value);
      const node = document.createElement("span");
      node.className = "tile";
      node.textContent = String(value);
      node.style.background = fill;
      node.style.color = ink;
      /* Four digits in the same box as one: the number is set to fit, not shrunk by the box. */
      const digits = String(value).length;
      node.style.fontSize = Math.round(this.cell * (digits > 3 ? 0.30 : digits > 2 ? 0.37 : 0.46)) + "px";
      this.place(node, row, col);
      return node;
    },

    /* The board as it stands. `moving` is the move just made, shown in its two beats. */
    paint(moving) {
      const tiles = document.getElementById("g-tiles");
      if (!tiles) return;
      const game = this.game;
      document.getElementById("g-best").textContent = game.best;
      document.getElementById("g-score").textContent = game.score;
      tiles.innerHTML = "";

      if (moving) {
        /* First beat: each tile starts where it was and is sent to where it ends up. The
         * value it carries is the one before the merge -- two 2s slide in as 2s. */
        for (const [[r0, c0], [r1, c1], value] of game.moves) {
          const node = this.tile(value, r0, c0);
          tiles.appendChild(node);
          /* laid out where it was, then moved: the transition needs both to have happened */
          void node.offsetWidth;
          node.classList.add("slide");
          this.place(node, r1, c1);
        }
        clearTimeout(this.beat);
        this.beat = setTimeout(() => this.paint(), SLIDE_MS);
        this.telling = true;         /* the end of a game is told once the tiles have landed */
        return;
      }

      const landed = this.telling;   /* this paint is the one right after a slide */
      this.telling = false;
      for (let r = 0; r < 4; r++) for (let c = 0; c < 4; c++) {
        const value = game.board[r][c];
        if (!value) continue;
        const node = this.tile(value, r, c);
        if (landed && game.spawned && game.spawned[0] === r && game.spawned[1] === c)
          node.classList.add("grow");
        else if (landed && game.merged.has(r + "," + c))
          node.classList.add("pop");
        tiles.appendChild(node);
      }
      this.tell();
    },

    /* What the board says when there is nothing left to do, or 2048 has been made. */
    tell() {
      const status = this.game.status();
      const over = document.getElementById("g-over");
      over.hidden = status === "playing";
      if (status !== "playing") {
        document.getElementById("g-title").textContent =
          status === "won" ? T("湊出 2048 了!") : T("沒有地方可以動了");
        document.getElementById("g-title").className = "title " + status;
        document.getElementById("g-sub").textContent = T("分數") + " " + this.game.score;
      }
      brick.paintHints(HINTS[status]());
    },

    /* The board is kept a moment after the last move, not on every one of them: a long run
     * of merges is one game to save, and the Brick's flash is not a scratchpad. */
    keep() {
      clearTimeout(this.saving);
      this.saving = setTimeout(() => this.flush(), 600);
    },

    flush() {
      clearTimeout(this.saving);
      brick.post("game", {saved: this.game.saved()}).catch(() => {});
    },

    key(name) {
      const status = this.game.status();
      if (name === "x" && status !== "over") { this.game.newGame(); this.paint(); this.keep(); return true; }
      if (name === "a") {
        if (status === "won") { this.game.keptGoing = true; this.paint(); this.keep(); return true; }
        if (status === "over") { this.game.newGame(); this.paint(); this.keep(); return true; }
        return true;             /* A is not a way out: B closes the game */
      }
      if (!["up", "down", "left", "right"].includes(name)) return false;
      if (this.game.slide(name)) { this.paint(true); this.keep(); }
      return true;
    },

    leave() {
      clearTimeout(this.beat);
      removeEventListener("resize", this.onResize);
      this.flush();              /* closing the game keeps it, however it was left */
    },
  };
}

return {screen, Game, slideRow};
})();
