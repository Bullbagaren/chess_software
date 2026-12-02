// Tournament page: shows results as they come in (e.g. scanned from phones) without reloading.
// Every few seconds the round's results are fetched; new ones are filled in. A dropdown the
// arbiter has changed but not saved yet is left alone.
(() => {
  "use strict";

  const form = document.getElementById("round-results");
  if (!form || !form.dataset.liveUrl) return;
  const progress = document.getElementById("round-progress");
  const note = document.getElementById("live-note");

  const EVERY_MS = 5000;
  // Stored result -> value of the dropdown option
  const OPTION_VALUE = { "1-0": "1-0", "½-½": "1/2-1/2", "0-1": "0-1" };

  let timer = null;
  let inFlight = false;

  function rows() {
    return form.querySelectorAll("tr[data-game-id]");
  }

  /** The arbiter has picked something in this row that isn't saved yet. */
  function editedHere(row, select) {
    return select.value !== (OPTION_VALUE[row.dataset.result] || "");
  }

  // ---- Unsaved changes (arbiters): mark edited rows, count them next to Save, warn on leaving
  const saveButton = document.getElementById("save-results");
  const unsavedNote = document.getElementById("unsaved-note");
  let submitting = false;

  function editedCount() {
    let count = 0;
    for (const row of rows()) {
      const select = row.querySelector("select");
      const edited = Boolean(select) && editedHere(row, select);
      row.classList.toggle("is-edited", edited);
      if (edited) count += 1;
    }
    return count;
  }

  function showUnsaved() {
    if (!unsavedNote) return;
    const count = editedCount();
    unsavedNote.hidden = count === 0;
    unsavedNote.textContent = `${count} unsaved change${count !== 1 ? "s" : ""}`;
  }

  form.addEventListener("change", showUnsaved);
  form.addEventListener("submit", () => {
    submitting = true;
    if (saveButton) {
      saveButton.disabled = true; // no double saves
      saveButton.textContent = "Saving…";
    }
  });
  window.addEventListener("beforeunload", (event) => {
    if (!submitting && editedCount() > 0) {
      event.preventDefault(); // the browser asks "Leave site? Changes may not be saved"
      event.returnValue = "";
    }
  });

  function apply(row, game) {
    const select = row.querySelector("select");
    if (select) {
      if (editedHere(row, select)) return false; // don't overwrite unsaved work
      const value = OPTION_VALUE[game.result] || "";
      for (const option of select.options) {
        option.defaultSelected = option.value === value;
      }
      select.value = value;
    } else {
      const text = row.querySelector(".result-text");
      if (text) text.textContent = game.label || "—";
    }
    row.dataset.result = game.result || "";
    row.classList.toggle("is-missing", !game.result);
    row.classList.remove("just-updated");
    void row.offsetWidth; // restart the highlight animation
    row.classList.add("just-updated");
    return true;
  }

  function showProgress(missing) {
    if (!progress) return;
    progress.replaceChildren();
    const span = document.createElement("span");
    if (missing) {
      span.className = "pair-note";
      const dot = document.createElement("span");
      dot.className = "warn-dot";
      dot.setAttribute("aria-hidden", "true");
      span.append(dot, `${missing} result${missing !== 1 ? "s" : ""} missing`);
    } else {
      span.className = "ok-note";
      span.textContent = "✓ All results in";
    }
    progress.append(span);
  }

  /** The "N results missing" note next to the Pair round button (whole tournament). */
  function showTournamentMissing(missing) {
    const note = document.getElementById("pair-missing");
    if (!note) return;
    note.hidden = !missing;
    const text = note.querySelector(".pair-missing-text");
    if (text) text.textContent = `${missing} result${missing !== 1 ? "s" : ""} missing`;
  }

  async function poll() {
    clearTimeout(timer);
    if (document.hidden || inFlight) {
      schedule();
      return;
    }
    inFlight = true;
    try {
      const res = await fetch(form.dataset.liveUrl, {
        headers: { Accept: "application/json" },
        credentials: "same-origin",
        cache: "no-store",
      });
      if (res.ok) {
        const data = await res.json();
        let changed = false;
        for (const row of rows()) {
          const game = data.games[row.dataset.gameId];
          if (game && (game.result || "") !== row.dataset.result) {
            changed = apply(row, game) || changed;
          }
        }
        if (changed) {
          showProgress(data.missing);
          showTournamentMissing(data.tournament_missing);
          showUnsaved();
          if (note) note.hidden = false; // the standings below need a reload
        }
      }
    } catch {
      /* offline for a moment: try again next time */
    } finally {
      inFlight = false;
      schedule();
    }
  }

  function schedule() {
    timer = setTimeout(poll, EVERY_MS);
  }

  // Coming back to the tab (e.g. after scanning on the phone): check straight away
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) poll();
  });
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    // Restored from the back/forward cache: the Save button may still say "Saving…"
    submitting = false;
    if (saveButton) {
      saveButton.disabled = false;
      saveButton.textContent = "Save results";
    }
    showUnsaved();
    poll();
  });
  schedule();
})();
