// Schackfyran hall layout editor (see templates/tournaments/_table_layout.html):
// add / remove tables, quick-create N tables with the default boards, and a live summary
// of boards vs. players ("8 tables · 44 boards · seats 88 players — 3 boards short").
(function () {
  document.querySelectorAll("[data-table-layout]").forEach((editor) => {
    const rowsEl = editor.querySelector("[data-rows]");
    const template = editor.querySelector("[data-row-template]");
    const summary = editor.querySelector("[data-summary]");
    const defaultInput = document.getElementById(editor.dataset.defaultInput);
    const countInput = editor.querySelector("[data-generate-count]");

    const rows = () => Array.from(rowsEl.querySelectorAll("[data-row]"));
    const labelOf = (row) => row.querySelector('[name="table_label"]');
    const boardsOf = (row) => row.querySelector('[name="table_boards"]');

    // A, B, ..., Z, AA, AB, ... (same as table_label() on the server)
    function letterLabel(index) {
      let label = "";
      index += 1;
      while (index) {
        const rem = (index - 1) % 26;
        label = String.fromCharCode(65 + rem) + label;
        index = Math.floor((index - 1) / 26);
      }
      return label;
    }

    function nextLabel() {
      const used = rows().map((r) => labelOf(r).value.trim().toUpperCase()).filter(Boolean);
      if (used.length && used.every((l) => /^\d+$/.test(l))) {
        return String(Math.max(...used.map(Number)) + 1); // numbered tables: 1, 2, 3 ...
      }
      for (let i = 0; ; i++) {
        const candidate = letterLabel(i);
        if (!used.includes(candidate)) return candidate;
      }
    }

    function defaultBoards() {
      const value = parseInt(defaultInput && defaultInput.value, 10);
      return value > 0 ? value : "";
    }

    function addRow(label, boards) {
      const row = template.content.firstElementChild.cloneNode(true);
      labelOf(row).value = label;
      boardsOf(row).value = boards;
      rowsEl.appendChild(row);
      return row;
    }

    function players() {
      if (editor.dataset.players !== undefined) return parseInt(editor.dataset.players, 10) || 0;
      const el = document.getElementById(editor.dataset.playersFrom);
      return el ? parseInt(el.textContent, 10) || 0 : 0;
    }

    function updateSummary() {
      const all = rows();
      all.forEach((row) => {
        const label = labelOf(row).value.trim().toUpperCase() || "?";
        boardsOf(row).setAttribute("aria-label", `Boards at table ${label}`);
        row.querySelector("[data-remove]").setAttribute("aria-label", `Remove table ${label}`);
      });
      if (!all.length) {
        summary.textContent = "No tables listed — equal tables will be made from the default.";
        summary.classList.remove("is-short");
        return;
      }
      const boards = all.reduce((sum, row) => sum + (parseInt(boardsOf(row).value, 10) || 0), 0);
      const n = players();
      let text = `${all.length} table${all.length === 1 ? "" : "s"} · ${boards} boards · seats ${2 * boards} players`;
      const needed = Math.floor(n / 2);
      const short = n && needed > boards;
      if (n) text += short ? ` — ${n} players need ${needed} boards (${needed - boards} short)` : ` — ${n} players fit`;
      summary.textContent = text;
      summary.classList.toggle("is-short", Boolean(short));
    }

    editor.querySelector("[data-add]").addEventListener("click", () => {
      const row = addRow(nextLabel(), defaultBoards());
      boardsOf(row).focus();
      updateSummary();
    });

    editor.querySelector("[data-generate]").addEventListener("click", () => {
      const count = Math.min(parseInt(countInput.value, 10) || 0, 200);
      if (!count) {
        countInput.focus();
        return;
      }
      rows().forEach((r) => r.remove());
      for (let i = 0; i < count; i++) addRow(letterLabel(i), defaultBoards());
      updateSummary();
    });

    rowsEl.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-remove]");
      if (!btn) return;
      btn.closest("[data-row]").remove();
      updateSummary();
    });

    // Enter in a row adds the next table instead of submitting the form
    rowsEl.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || !e.target.matches("input")) return;
      e.preventDefault();
      const row = addRow(nextLabel(), defaultBoards());
      labelOf(row).select();
      updateSummary();
    });

    rowsEl.addEventListener("input", updateSummary);
    // The player count on the create form changes as players are typed or pasted
    const playersEl = editor.dataset.playersFrom && document.getElementById(editor.dataset.playersFrom);
    if (playersEl) new MutationObserver(updateSummary).observe(playersEl, { childList: true });
    updateSummary();
  });
})();
