// Create-tournament form:
//  - add/remove player rows, keep numbering and counts up to date
//  - show the "rounds" field only where the organizer chooses it (data-manual-rounds on the radio)
//  - label the team column "Team" for team events (Schackfyran) and "Club" otherwise
//  - "Paste a list of players": one per line, name first, then team and/or rating
(function () {
  const form = document.getElementById("tournament-form");
  const list = document.getElementById("player-list");
  const addBtn = document.getElementById("add-player");
  const countEl = document.getElementById("player-count");
  const teamCountEl = document.getElementById("team-count");
  const hintEl = document.getElementById("players-hint");
  const roundsField = document.getElementById("rounds-field");
  const roundsAuto = document.getElementById("rounds-auto");
  const boardsField = document.getElementById("boards-field");
  const boardsInput = document.getElementById("boards_per_table");
  const boardsAdvice = document.getElementById("boards-advice");
  const roundsInput = document.getElementById("rounds");
  const pastePanel = document.getElementById("paste-panel");
  const pasteText = document.getElementById("paste-text");
  const pasteAdd = document.getElementById("paste-add");
  const pasteResult = document.getElementById("paste-result");
  if (!form || !list || !addBtn) return;

  const rows = () => Array.from(list.querySelectorAll(".player-row:not(.player-head)"));
  const input = (row, field) => row.querySelector(`[name="player_${field}"]`);
  const isEmpty = (row) => ["name", "team", "rating"].every((f) => !input(row, f).value.trim());
  const teamColLabel = document.getElementById("team-col-label");
  let teamLabel = teamColLabel ? teamColLabel.textContent.trim() : "Club";

  // ---------- Numbering & counts ----------
  function renumber() {
    rows().forEach((row, i) => {
      const n = i + 1;
      row.querySelector(".player-num").textContent = n;
      input(row, "name").setAttribute("aria-label", `Player ${n} name`);
      input(row, "team").setAttribute("aria-label", `Player ${n} ${teamLabel.toLowerCase()}`);
      input(row, "rating").setAttribute("aria-label", `Player ${n} rating`);
      row.querySelector(".remove-player").setAttribute("aria-label", `Remove player ${n}`);
    });
    updateCount();
  }

  function updateCount() {
    const filled = rows().filter((r) => input(r, "name").value.trim());
    if (countEl) countEl.textContent = filled.length;
    if (teamCountEl) {
      const teams = new Set(filled.map((r) => input(r, "team").value.trim().toLowerCase()).filter(Boolean));
      teamCountEl.textContent = `${teams.size} team${teams.size === 1 ? "" : "s"}`;
    }
    updateBoardsAdvice(filled.length);
  }

  // "20 players → 3 tables of 6–8 players (4 boards each)." Mirrors table_count_error() and
  // layout_sizes() in the services: every table is used, players spread evenly.
  const tablesInput = document.getElementById("table_count");
  function updateBoardsAdvice(playerCount) {
    if (!boardsAdvice || !tablesInput) return;
    const tables = parseInt(tablesInput.value, 10);
    const rounds = parseInt(roundsInput && roundsInput.value, 10);
    const pairs = Math.floor(playerCount / 2);
    if (!tables || tables < 1 || playerCount < 2) {
      boardsAdvice.textContent = "";
      return;
    }
    if (tables > pairs) {
      boardsAdvice.textContent = `${playerCount} players fill at most ${pairs} table${pairs === 1 ? "" : "s"}.`;
      return;
    }
    const boards = parseInt(boardsInput && boardsInput.value, 10) || Math.ceil(pairs / tables);
    const smallest = 2 * Math.floor(pairs / tables);
    const largest = 2 * Math.ceil(pairs / tables) + (playerCount % 2);
    const range = smallest === largest ? `${smallest}` : `${smallest}–${largest}`;
    let text = `${playerCount} players → ${tables} table${tables === 1 ? "" : "s"} of ${range} players ` +
      `(${boards} board${boards === 1 ? "" : "s"} each).`;
    if (rounds && smallest < rounds + 1) {
      text += ` Too many tables for ${rounds} rounds: every table needs at least ${rounds + 1} players.`;
    }
    boardsAdvice.textContent = text;
  }
  if (tablesInput) tablesInput.addEventListener("input", updateCount);
  if (boardsInput) boardsInput.addEventListener("input", updateCount);
  if (roundsInput) roundsInput.addEventListener("input", updateCount);

  // ---------- Rows ----------
  function newRow() {
    const row = rows()[0].cloneNode(true);
    row.querySelectorAll("input").forEach((i) => (i.value = ""));
    return row;
  }

  function addRow(focus) {
    const row = newRow();
    list.appendChild(row);
    renumber();
    if (focus) input(row, "name").focus();
    return row;
  }

  addBtn.addEventListener("click", () => addRow(true));

  list.addEventListener("click", (e) => {
    const btn = e.target.closest(".remove-player");
    if (!btn) return;
    const row = btn.closest(".player-row");
    if (rows().length > 1) row.remove();
    else row.querySelectorAll("input").forEach((i) => (i.value = "")); // keep at least one row
    renumber();
  });

  // Enter moves to the next row (or adds one) instead of submitting the form
  list.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || !e.target.matches("input")) return;
    e.preventDefault();
    const row = e.target.closest(".player-row");
    const all = rows();
    const next = all[all.indexOf(row) + 1];
    if (next) input(next, "name").focus();
    else if (input(row, "name").value.trim()) addRow(true);
  });

  list.addEventListener("input", updateCount);

  // ---------- Paste a list ----------
  // "Anna Berg, 4A Ekskolan, 1450" -> {name, team, rating}. A number is the rating, other text the team.
  function parseLine(line) {
    const parts = line.split(/\t|;|,/).map((p) => p.trim()).filter(Boolean);
    if (!parts.length) return null;
    const player = { name: parts[0], team: "", rating: "" };
    for (const part of parts.slice(1)) {
      if (/^\d{1,4}$/.test(part) && !player.rating) player.rating = part;
      else if (!player.team) player.team = part;
    }
    return player;
  }

  if (pasteAdd && pasteText) {
    pasteAdd.addEventListener("click", () => {
      const players = pasteText.value.split(/\r?\n/).map(parseLine).filter(Boolean);
      if (!players.length) {
        pasteResult.textContent = "Nothing to add.";
        return;
      }
      // Fill empty rows first, then append — built in a fragment so hundreds of rows stay fast
      const empty = rows().filter(isEmpty);
      const fragment = document.createDocumentFragment();
      players.forEach((p) => {
        const row = empty.shift() || fragment.appendChild(newRow());
        input(row, "name").value = p.name;
        input(row, "team").value = p.team;
        input(row, "rating").value = p.rating;
      });
      list.appendChild(fragment);
      renumber();

      pasteResult.textContent = `Added ${players.length} player${players.length === 1 ? "" : "s"}.`;
      pasteText.value = "";
    });
  }

  // ---------- Format-dependent fields ----------
  function syncFormat() {
    const fmt = form.querySelector('[name="format"]:checked');
    const manualRounds = !fmt || fmt.dataset.manualRounds === "true";
    roundsField.hidden = !manualRounds;
    roundsAuto.hidden = manualRounds;

    if (boardsField) boardsField.hidden = !(fmt && fmt.dataset.multiBoardTables === "true");

    // The same column is "Team" in team events (required) and "Club" otherwise (optional)
    const team = !!fmt && fmt.dataset.teamEvent === "true";
    teamLabel = (fmt && fmt.dataset.teamLabel) || "Club";
    if (teamColLabel) teamColLabel.textContent = teamLabel;
    document.querySelectorAll(".team-word").forEach((el) => (el.textContent = teamLabel.toLowerCase()));
    rows().forEach((row) => {
      input(row, "team").placeholder = team ? teamLabel : `${teamLabel} (optional)`;
    });
    renumber();
    if (teamCountEl) teamCountEl.hidden = !team;
    if (hintEl) {
      hintEl.textContent = (team ? "Every player needs a team. " : "Club is optional. ") +
        "Rating is optional — unrated players are seeded last.";
    }
  }
  form.querySelectorAll('[name="format"]').forEach((r) => r.addEventListener("change", syncFormat));

  // Remove trailing empty rows on submit so the server doesn't get hundreds of blanks
  form.addEventListener("submit", () => {
    const all = rows();
    for (let i = all.length - 1; i > 0 && isEmpty(all[i]); i--) all[i].remove();
  });

  syncFormat();
  updateCount();
})();
