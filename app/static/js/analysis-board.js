// Analysis board
//  - draws positions from the FENs the server sent (no chess library in the browser)
//  - navigation: buttons, move list, arrow keys, scroll wheel
//  - moving pieces: drag and drop, or click a piece and then a square. Legal moves come from
//    the server (POST /analysis/legal, /analysis/move, checked by python-chess). A move that
//    differs from the game starts "your line", which branches off the game without changing it
//  - engine analysis of whatever position is shown (POST /analysis/engine)
//  - resizable board (drag the handle; the size is remembered in this browser)
(function () {
  // ---------- Loading a PGN file into the textarea ----------
  document.querySelectorAll(".pgn-file").forEach((input) => {
    input.addEventListener("change", () => {
      const file = input.files && input.files[0];
      if (!file) return;
      const form = input.closest("form");
      file.text().then((text) => {
        form.querySelector("textarea[name=pgn]").value = text;
        form.submit();
      });
    });
  });

  const dataEl = document.getElementById("game-data");
  const boardEl = document.getElementById("board");
  if (!dataEl || !boardEl) return;

  const game = JSON.parse(dataEl.textContent);
  const pieces = JSON.parse(document.getElementById("piece-data").textContent);
  const wrap = document.getElementById("board-wrap");
  const moveList = document.getElementById("move-list"); // absent when no game is loaded
  const counter = document.getElementById("move-counter");
  const announcer = document.getElementById("move-announcer");
  const moveButtons = Array.from(document.querySelectorAll(".move[data-ply]"));
  const navButtons = {};
  document.querySelectorAll("[data-nav]").forEach((b) => (navButtons[b.dataset.nav] = b));

  const FILES = "abcdefgh";
  const main = game.plies;

  // Where we are: on the game ("main", index = plies played) or on your own line
  // ("line", index = 1..line.plies.length). The line branches off the game at line.from.
  let cursor = { on: "main", index: main.length };
  let line = null; // { from: <main index>, plies: [...] }
  let flipped = false;
  let firstRender = true;

  // ---------- Position helpers ----------
  function currentPly() {
    if (cursor.on === "line") return line.plies[cursor.index - 1];
    return cursor.index ? main[cursor.index - 1] : null;
  }

  function currentFen() {
    const ply = currentPly();
    if (ply) return ply.fen;
    if (cursor.on === "line") return mainFen(line.from);
    return game.start_fen;
  }

  function mainFen(i) {
    return i === 0 ? game.start_fen : main[i - 1].fen;
  }

  function placement(fen) {
    // {"e4": "P", ...} from the first FEN field
    const result = {};
    fen.split(" ")[0].split("/").forEach((row, r) => {
      let file = 0;
      for (const ch of row) {
        if (/\d/.test(ch)) file += Number(ch);
        else result[FILES[file++] + (8 - r)] = ch;
      }
    });
    return result;
  }

  const sideToMove = (fen) => fen.split(" ")[1]; // "w" or "b"
  const isWhitePiece = (p) => p === p.toUpperCase();

  function describePly(p) {
    return p ? `${p.move_number}${p.color === "w" ? "." : "…"} ${p.san}` : "Start position";
  }

  // ---------- Drawing ----------
  function coord(cls, text) {
    const el = document.createElement("span");
    el.className = `coord ${cls}`;
    el.setAttribute("aria-hidden", "true");
    el.textContent = text;
    return el;
  }

  function render() {
    const fen = currentFen();
    const board = placement(fen);
    const move = currentPly();
    const lastFrom = move ? move.uci.slice(0, 2) : null;
    const lastTo = move ? move.uci.slice(2, 4) : null;
    const check = move ? move.check : game.start_check;

    const ranks = flipped ? [1, 2, 3, 4, 5, 6, 7, 8] : [8, 7, 6, 5, 4, 3, 2, 1];
    const files = flipped ? FILES.split("").reverse() : FILES.split("");
    const fragment = document.createDocumentFragment();
    ranks.forEach((rank, r) => {
      files.forEach((file, f) => {
        const name = file + rank;
        const sq = document.createElement("div");
        const light = (FILES.indexOf(file) + rank) % 2 === 0; // a1 dark, h1 light
        sq.className = "sq " + (light ? "sq-light" : "sq-dark");
        sq.dataset.square = name;
        if (name === lastFrom || name === lastTo) sq.classList.add("sq-last");
        if (name === check) sq.classList.add("sq-check");
        const piece = board[name];
        if (piece) {
          const el = document.createElement("span");
          el.className = "piece";
          el.innerHTML = pieces[piece];
          sq.appendChild(el);
        }
        if (f === 0) sq.appendChild(coord("coord-rank", rank)); // coordinates on the edges
        if (r === 7) sq.appendChild(coord("coord-file", file));
        fragment.appendChild(sq);
      });
    });
    boardEl.replaceChildren(fragment);
    boardEl.setAttribute("aria-label", `Board after ${describePly(move)}`);
    clearSelection();

    // Black at the top unless flipped (the eval bar follows: White's side at the bottom)
    const top = flipped ? "white" : "black";
    wrap.querySelectorAll(".player-bar").forEach((bar) => {
      bar.style.order = bar.dataset.color === top ? 0 : 2;
    });
    document.getElementById("board-row").style.order = 1;
    evalBar.classList.toggle("is-flipped", flipped);

    renderMoveList();
    renderLine();

    const atStart = cursor.on === "main" && cursor.index === 0;
    const atEnd = cursor.on === "main" ? cursor.index === main.length : cursor.index === line.plies.length;
    navButtons.first.disabled = navButtons.prev.disabled = atStart;
    navButtons.next.disabled = navButtons.last.disabled = atEnd;
    if (counter) {
      counter.textContent = cursor.on === "line"
        ? `${describePly(move)} · your line`
        : main.length ? `${describePly(move)} · move ${cursor.index} of ${main.length}` : "Start position";
    }
    announcer.textContent = describePly(move) + (move && move.game_over ? ` — ${move.game_over}` : "");
    firstRender = false;
    prefetchDests(fen);
    scheduleEngine();
  }

  function renderMoveList() {
    if (!moveList) return;
    const behavior = firstRender ? "auto" : "smooth";
    const activeIndex = cursor.on === "main" ? cursor.index : line.from;
    moveButtons.forEach((b) => {
      const n = Number(b.dataset.ply);
      const active = cursor.on === "main" && n === activeIndex;
      b.classList.toggle("is-current", active);
      b.classList.toggle("is-branch-point", cursor.on === "line" && n === activeIndex);
      b.setAttribute("aria-current", active ? "step" : "false");
      if (n === activeIndex) {
        const offset = b.offsetTop - moveList.offsetTop;
        if (offset < moveList.scrollTop || offset > moveList.scrollTop + moveList.clientHeight - 40) {
          moveList.scrollTo({ top: offset - moveList.clientHeight / 2, behavior });
        }
      }
    });
    if (activeIndex === 0) moveList.scrollTo({ top: 0, behavior });
  }

  // ---------- Your line ----------
  const linePanel = document.getElementById("line-panel");
  const lineMoves = document.getElementById("line-moves");
  const lineOrigin = document.getElementById("line-origin");

  function renderLine() {
    if (!line || !line.plies.length) {
      linePanel.hidden = true;
      return;
    }
    linePanel.hidden = false;
    lineOrigin.textContent = line.from === 0
      ? (main.length ? "from the start position" : "")
      : `after ${describePly(main[line.from - 1])}`;
    // One row per move number: White's move, then Black's reply (like the game's moves)
    const list = document.createElement("ol");
    list.className = "moves";
    let row = null;
    line.plies.forEach((p, i) => {
      if (!row || p.color === "w") {
        row = document.createElement("li");
        row.className = "move-row";
        const no = document.createElement("span");
        no.className = "move-no";
        no.textContent = `${p.move_number}.`;
        row.appendChild(no);
        if (p.color === "b") {  // the line starts with Black to move
          const gap = document.createElement("span");
          gap.className = "move move-empty";
          gap.setAttribute("aria-hidden", "true");
          gap.textContent = "…";
          row.appendChild(gap);
        }
        list.appendChild(row);
      }
      const b = document.createElement("button");
      b.type = "button";
      b.className = "move line-move";
      b.textContent = p.san;
      b.setAttribute("aria-label", `${p.move_number}${p.color === "w" ? "." : "…"} ${p.san}`);
      const current = cursor.on === "line" && cursor.index === i + 1;
      b.classList.toggle("is-current", current);
      b.setAttribute("aria-current", current ? "step" : "false");
      b.addEventListener("click", () => {
        cursor = { on: "line", index: i + 1 };
        render();
      });
      row.appendChild(b);
    });
    const fragment = document.createDocumentFragment();
    fragment.appendChild(list);
    const last = line.plies[line.plies.length - 1];
    if (last.game_over) {
      const end = document.createElement("p");
      end.className = "line-end subtle small";
      end.textContent = last.game_over;
      fragment.appendChild(end);
    }
    lineMoves.replaceChildren(fragment);
    // Keep the current move in view inside the list (without scrolling the page)
    const currentButton = lineMoves.querySelector(".is-current");
    if (currentButton) {
      const top = currentButton.offsetTop; // .line-moves is the offset parent
      if (top < lineMoves.scrollTop || top > lineMoves.scrollTop + lineMoves.clientHeight - 32) {
        lineMoves.scrollTop = top - lineMoves.clientHeight / 2;
      }
    }
  }

  document.getElementById("line-clear").addEventListener("click", () => {
    const from = line ? line.from : cursor.index;
    line = null;
    cursor = { on: "main", index: from };
    render();
  });

  // ---------- Navigation ----------
  function goMain(index) {
    cursor = { on: "main", index: Math.max(0, Math.min(main.length, index)) };
    render();
  }

  function step(delta) {
    if (cursor.on === "line") {
      const index = cursor.index + delta;
      if (index < 1) cursor = { on: "main", index: line.from };
      else cursor = { on: "line", index: Math.min(index, line.plies.length) };
      render();
    } else {
      goMain(cursor.index + delta);
    }
  }

  function toEnd() {
    if (cursor.on === "line") {
      cursor = { on: "line", index: line.plies.length };
      render();
    } else {
      goMain(main.length);
    }
  }

  navButtons.first.addEventListener("click", () => goMain(0));
  navButtons.prev.addEventListener("click", () => step(-1));
  navButtons.next.addEventListener("click", () => step(1));
  navButtons.last.addEventListener("click", toEnd);
  navButtons.flip.addEventListener("click", () => {
    flipped = !flipped;
    render();
  });
  moveButtons.forEach((b) => b.addEventListener("click", () => goMain(Number(b.dataset.ply))));

  document.addEventListener("keydown", (e) => {
    if (e.target.closest("input, textarea, select, .board-resizer") || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.key === "Escape" && !promotionEl.hidden) {
      closePromotion();
      return;
    }
    const actions = {
      ArrowLeft: () => step(-1),
      ArrowRight: () => step(1),
      ArrowUp: () => goMain(0),
      ArrowDown: toEnd,
      Home: () => goMain(0),
      End: toEnd,
      f: () => navButtons.flip.click(),
    };
    const action = actions[e.key];
    if (action) {
      e.preventDefault();
      action();
    }
  });

  boardEl.addEventListener("wheel", (e) => {
    if (!main.length && !line) return;
    e.preventDefault();
    step(e.deltaY > 0 ? 1 : -1);
  }, { passive: false });

  // ---------- Moving pieces ----------
  const destCache = new Map(); // fen -> {from: [to, ...]}
  let selected = null; // square name
  let drag = null; // {from, ghost, pointerId, moved}
  let busy = false;

  async function postJson(url, body) {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Something went wrong.");
    return data;
  }

  function prefetchDests(fen) {
    if (destCache.has(fen)) return;
    const pending = postJson("/analysis/legal", { fen })
      .then((data) => {
        destCache.set(fen, data.dests);
        return data.dests;
      })
      .catch(() => {
        destCache.delete(fen);
        return {};
      });
    destCache.set(fen, pending);
  }

  async function destsFor(fen) {
    prefetchDests(fen);
    return await destCache.get(fen);
  }

  function squareEl(name) {
    return boardEl.querySelector(`[data-square="${name}"]`);
  }

  function clearSelection() {
    selected = null;
    boardEl.querySelectorAll(".sq-selected, .sq-dest, .sq-dest-capture").forEach((sq) => {
      sq.classList.remove("sq-selected", "sq-dest", "sq-dest-capture");
    });
  }

  async function select(square) {
    clearSelection();
    const fen = currentFen();
    const dests = (await destsFor(fen))[square] || [];
    if (fen !== currentFen()) return; // position changed while waiting
    selected = square;
    squareEl(square)?.classList.add("sq-selected");
    const board = placement(fen);
    dests.forEach((to) => squareEl(to)?.classList.add(board[to] ? "sq-dest-capture" : "sq-dest"));
  }

  function ownPiece(square) {
    const fen = currentFen();
    const piece = placement(fen)[square];
    return piece && (isWhitePiece(piece) ? "w" : "b") === sideToMove(fen) ? piece : null;
  }

  async function tryMove(from, to) {
    const fen = currentFen();
    const dests = (await destsFor(fen))[from] || [];
    if (!dests.includes(to)) {
      clearSelection();
      return;
    }
    const piece = placement(fen)[from];
    const promotes = piece && piece.toLowerCase() === "p" && (to[1] === "8" || to[1] === "1");
    if (promotes) openPromotion(from, to, isWhitePiece(piece));
    else playMove(from + to);
  }

  async function playMove(uci) {
    if (busy) return;
    clearSelection();
    // The game's own next move: just step forward
    if (cursor.on === "main" && main[cursor.index] && main[cursor.index].uci === uci) {
      goMain(cursor.index + 1);
      return;
    }
    if (cursor.on === "line" && line.plies[cursor.index] && line.plies[cursor.index].uci === uci) {
      cursor = { on: "line", index: cursor.index + 1 };
      render();
      return;
    }
    busy = true;
    try {
      const ply = await postJson("/analysis/move", { fen: currentFen(), uci });
      if (cursor.on === "main") {
        line = { from: cursor.index, plies: [ply] }; // a new line from here (replaces the old one)
        cursor = { on: "line", index: 1 };
      } else {
        line.plies = line.plies.slice(0, cursor.index).concat(ply); // continue / rewrite the line
        cursor = { on: "line", index: cursor.index + 1 };
      }
      render();
    } catch (err) {
      announcer.textContent = err.message;
      render();
    } finally {
      busy = false;
    }
  }

  // Promotion picker: four pieces over the target square
  const promotionEl = document.getElementById("promotion");
  function openPromotion(from, to, white) {
    promotionEl.replaceChildren();
    ["q", "r", "b", "n"].forEach((p) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "promotion-choice";
      b.setAttribute("aria-label", { q: "Queen", r: "Rook", b: "Bishop", n: "Knight" }[p]);
      b.innerHTML = pieces[white ? p.toUpperCase() : p];
      b.addEventListener("click", () => {
        closePromotion();
        playMove(from + to + p);
      });
      promotionEl.appendChild(b);
    });
    const target = squareEl(to).getBoundingClientRect();
    const host = promotionEl.parentElement.getBoundingClientRect();
    promotionEl.style.left = `${target.left - host.left}px`;
    promotionEl.style.width = `${target.width}px`;
    promotionEl.style.top = `${target.top - host.top}px`;
    promotionEl.style.setProperty("--sq", `${target.height}px`); // opening upwards from the bottom row
    promotionEl.classList.toggle("is-up", target.top - host.top > host.height / 2);
    promotionEl.hidden = false;
    promotionEl.querySelector("button").focus();
  }
  function closePromotion() {
    promotionEl.hidden = true;
    clearSelection();
  }

  function squareAt(x, y) {
    const el = document.elementFromPoint(x, y);
    const sq = el && el.closest && el.closest(".sq");
    return sq && boardEl.contains(sq) ? sq.dataset.square : null;
  }

  boardEl.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || busy || !promotionEl.hidden) return;
    const square = squareAt(e.clientX, e.clientY);
    if (!square) return;
    // Second click of click-to-move
    if (selected && square !== selected && !ownPiece(square)) {
      tryMove(selected, square);
      return;
    }
    const piece = ownPiece(square);
    if (!piece) {
      clearSelection();
      return;
    }
    e.preventDefault();
    select(square);
    const pieceEl = squareEl(square).querySelector(".piece");
    const ghost = pieceEl.cloneNode(true);
    ghost.classList.add("piece-ghost");
    const size = squareEl(square).getBoundingClientRect().width;
    ghost.style.width = ghost.style.height = `${size}px`;
    drag = { from: square, ghost, pointerId: e.pointerId, moved: false, pieceEl, size };
    try { boardEl.setPointerCapture(e.pointerId); } catch (err) { /* not supported: still works */ }
  });

  boardEl.addEventListener("pointermove", (e) => {
    if (!drag || e.pointerId !== drag.pointerId) return;
    if (!drag.moved) {
      drag.moved = true;
      document.body.appendChild(drag.ghost);
      drag.pieceEl.classList.add("is-dragging");
    }
    drag.ghost.style.left = `${e.clientX - drag.size / 2}px`;
    drag.ghost.style.top = `${e.clientY - drag.size / 2}px`;
  });

  function endDrag(e, cancelled) {
    if (!drag || e.pointerId !== drag.pointerId) return;
    const { from, ghost, moved, pieceEl } = drag;
    drag = null;
    ghost.remove();
    pieceEl.classList.remove("is-dragging");
    if (cancelled || !moved) return; // a plain click keeps the piece selected
    const to = squareAt(e.clientX, e.clientY);
    if (to && to !== from) tryMove(from, to);
  }
  boardEl.addEventListener("pointerup", (e) => endDrag(e, false));
  boardEl.addEventListener("pointercancel", (e) => endDrag(e, true));

  // ---------- Engine ----------
  const engineToggle = document.getElementById("engine-toggle");
  const engineSelect = document.getElementById("engine-select");
  const engineTime = document.getElementById("engine-time");
  const engineLines = document.getElementById("engine-lines");
  const engineOutput = document.getElementById("engine-output");
  const evalBar = document.getElementById("eval-bar");
  const evalFill = document.getElementById("eval-fill");
  const evalLabel = document.getElementById("eval-label");
  let engineOn = false;
  let source = null; // EventSource of the running analysis
  let timer = null;

  function whiteShare(l) {
    // 0..100 = how much of the bar is White's (50 = equal)
    if (l.mate !== null) return l.mate > 0 ? 100 : 0;
    const cp = Math.max(-1500, Math.min(1500, l.score_cp));
    return 50 + 50 * (2 / (1 + Math.exp(-cp / 400)) - 1);
  }

  function formatLine(l) {
    // "12. Nf3 Nc6 13. d4" / "12… Nc6 13. d4 ..."
    let number = l.first_move_number;
    let white = l.white_to_move;
    const parts = [];
    l.pv_san.forEach((san, i) => {
      if (white) parts.push(`${number}. ${san}`);
      else parts.push(i === 0 ? `${number}… ${san}` : san);
      if (!white) number += 1;
      white = !white;
    });
    return parts.join(" ");
  }

  function showMessage(text, kind) {
    engineOutput.replaceChildren();
    const p = document.createElement("p");
    p.className = `engine-message small ${kind || "subtle"}`;
    p.textContent = text;
    engineOutput.appendChild(p);
  }

  // ---------- Eval bar (left of the board; White's share grows from White's side) ----------
  function setEval(l) {
    if (!l) { // no evaluation: an even, dimmed bar
      evalBar.classList.add("is-idle");
      evalFill.style.height = "50%";
      evalLabel.textContent = "";
      evalBar.title = "Evaluation: press Analyze";
      return;
    }
    const whiteBetter = l.mate !== null ? l.mate > 0 : l.score_cp >= 0;
    evalBar.classList.remove("is-idle");
    evalFill.style.height = `${whiteShare(l)}%`;
    // Short text that fits the bar: "0.3", "1.2", "M3" (the side is shown by where it sits)
    evalLabel.textContent = l.mate !== null ? `M${Math.abs(l.mate)}`
      : (Math.abs(l.score_cp) / 100).toFixed(Math.abs(l.score_cp) >= 1000 ? 0 : 1);
    evalLabel.classList.toggle("is-white", whiteBetter);
    evalLabel.classList.toggle("is-black", !whiteBetter);
    evalBar.title = `Evaluation ${l.score}`;
  }
  setEval(null);

  function showLines(data) {
    engineOutput.replaceChildren();
    if (!data.lines.length) {
      showMessage("The game is over in this position.");
      setEval(null);
      return;
    }
    data.lines.forEach((l) => {
      const row = document.createElement("div");
      row.className = "engine-line";
      const score = document.createElement("span");
      score.className = "engine-score " + (l.mate !== null ? (l.mate > 0 ? "is-white" : "is-black")
        : l.score_cp >= 0 ? "is-white" : "is-black");
      score.textContent = l.score;
      const pv = document.createElement("span");
      pv.className = "engine-pv";
      pv.textContent = formatLine(l);
      row.append(score, pv);
      engineOutput.appendChild(row);
    });
    const meta = document.createElement("p");
    meta.className = "engine-meta subtle small";
    meta.textContent = `${data.engine} · depth ${data.lines[0].depth}` + (data.done ? "" : " · thinking…");
    engineOutput.appendChild(meta);
    engineOutput.classList.toggle("is-live", !data.done);
    setEval(data.lines[0]);
  }

  function stopEngine() {
    clearTimeout(timer);
    if (source) source.close();
    source = null;
    engineOutput.classList.remove("is-thinking", "is-live");
  }

  // Live analysis: the server streams the lines while the engine thinks (server-sent
  // events). Closing the stream (another position, Stop) stops the engine on the server.
  function runEngine() {
    stopEngine();
    const params = new URLSearchParams({
      engine_id: engineSelect.value,
      fen: currentFen(),
      seconds: engineTime.value,
      lines: engineLines.value,
    });
    const stream = new EventSource(`/analysis/engine/stream?${params}`);
    source = stream;
    let received = false;
    engineOutput.classList.add("is-thinking");
    showMessage("Thinking…");
    stream.onmessage = (event) => {
      if (stream !== source) return; // an older position
      const data = JSON.parse(event.data);
      received = true;
      engineOutput.classList.remove("is-thinking");
      if (data.error) showMessage(data.error, "field-error");
      else showLines(data);
      if (data.done) {
        stream.close();
        source = null;
      }
    };
    stream.onerror = () => {
      if (stream !== source) return;
      stream.close(); // don't let the browser retry on its own
      source = null;
      engineOutput.classList.remove("is-thinking", "is-live");
      if (!received) showMessage("Could not reach the engine.", "field-error");
    };
  }

  function scheduleEngine() {
    if (!engineOn) return;
    clearTimeout(timer);
    timer = setTimeout(runEngine, 150); // stepping quickly only analyses where you stop
  }

  if (engineToggle) {
    const engineSettings = document.getElementById("engine-settings");
    // Remember the chosen engine, time and lines in this browser
    const SETTINGS_KEY = "analysis-engine-settings";
    const settingEls = { engine: engineSelect, time: engineTime, lines: engineLines };
    try {
      const saved = JSON.parse(localStorage.getItem(SETTINGS_KEY) || "{}");
      Object.entries(settingEls).forEach(([key, el]) => {
        if (saved[key] && Array.from(el.options).some((o) => o.value === saved[key])) el.value = saved[key];
      });
    } catch (e) { /* no storage: defaults */ }

    engineToggle.addEventListener("click", () => {
      engineOn = !engineOn;
      engineToggle.setAttribute("aria-pressed", String(engineOn));
      engineToggle.textContent = engineOn ? "Stop engine" : "Start engine";
      engineSettings.hidden = !engineOn; // settings only while the engine runs
      if (engineOn) {
        runEngine();
      } else {
        stopEngine();
        engineOutput.replaceChildren();
        setEval(null);
      }
    });
    Object.values(settingEls).forEach((el) => el.addEventListener("change", () => {
      try {
        localStorage.setItem(SETTINGS_KEY, JSON.stringify(
          Object.fromEntries(Object.entries(settingEls).map(([k, s]) => [k, s.value]))));
      } catch (e) { /* not saved: fine */ }
      scheduleEngine();
    }));
    window.addEventListener("pagehide", stopEngine);
  }

  // ---------- Resizable board ----------
  const analysisEl = document.querySelector(".analysis");
  const resizer = document.getElementById("board-resizer");
  const DEFAULT_SIZE = 620;
  const MIN_SIZE = 280;
  const PANEL_MIN = 300;

  function maxSize() {
    const gap = parseFloat(getComputedStyle(analysisEl).columnGap) || 24;
    return Math.max(MIN_SIZE, analysisEl.clientWidth - PANEL_MIN - gap);
  }

  function setSize(px, save) {
    const size = Math.round(Math.max(MIN_SIZE, Math.min(maxSize(), px)));
    analysisEl.style.setProperty("--board-size", `${size}px`);
    resizer.setAttribute("aria-valuenow", String(size));
    resizer.setAttribute("aria-valuemin", String(MIN_SIZE));
    resizer.setAttribute("aria-valuemax", String(Math.round(maxSize())));
    if (save) {
      try { localStorage.setItem("analysis-board-size", String(size)); } catch (e) {}
    }
  }

  function currentSize() {
    return document.querySelector(".board-column").getBoundingClientRect().width;
  }

  let saved = DEFAULT_SIZE;
  try { saved = Number(localStorage.getItem("analysis-board-size")) || DEFAULT_SIZE; } catch (e) {}
  setSize(saved, false);

  let resizing = null;
  resizer.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    resizing = { startX: e.clientX, startSize: currentSize(), pointerId: e.pointerId };
    try { resizer.setPointerCapture(e.pointerId); } catch (err) { /* not supported: still works */ }
    document.body.classList.add("is-resizing");
  });
  resizer.addEventListener("pointermove", (e) => {
    if (!resizing || e.pointerId !== resizing.pointerId) return;
    setSize(resizing.startSize + (e.clientX - resizing.startX), false);
  });
  function stopResize(e) {
    if (!resizing || e.pointerId !== resizing.pointerId) return;
    resizing = null;
    document.body.classList.remove("is-resizing");
    setSize(currentSize(), true);
  }
  resizer.addEventListener("pointerup", stopResize);
  resizer.addEventListener("pointercancel", stopResize);
  resizer.addEventListener("dblclick", () => setSize(DEFAULT_SIZE, true));
  resizer.addEventListener("keydown", (e) => {
    const stepPx = e.shiftKey ? 80 : 20;
    const keys = {
      ArrowLeft: () => setSize(currentSize() - stepPx, true),
      ArrowDown: () => setSize(currentSize() - stepPx, true),
      ArrowRight: () => setSize(currentSize() + stepPx, true),
      ArrowUp: () => setSize(currentSize() + stepPx, true),
      Home: () => setSize(MIN_SIZE, true),
      End: () => setSize(maxSize(), true),
    };
    if (keys[e.key]) {
      e.preventDefault();
      keys[e.key]();
    }
  });
  window.addEventListener("resize", () => setSize(currentSize(), false));

  render();
})();
