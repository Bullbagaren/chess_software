// Result scanner: reads the QR codes on printed pairing slips with the webcam or phone camera
// and saves the result right away (POST /scan). Decoding is done with jsQR, in the browser.
//
// A slip has three codes side by side, so only the middle of the picture is decoded (the
// aiming square): a neighbouring code that is only partly inside can't be read by mistake.
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const video = $("scan-video");
  const viewport = $("scan-viewport");
  const aim = $("scan-aim");
  const idle = $("scan-idle");
  const idleText = $("scan-idle-text");
  const insecure = $("scan-insecure");
  const startBtn = $("scan-start");
  const webcamBtn = $("scan-webcam");
  const stopBtn = $("scan-stop");
  const cameraSelect = $("scan-switch");
  const photoInput = $("scan-photo");
  const photoLabel = $("scan-photo-label");
  const statusBox = $("scan-status");
  const log = $("scan-log");
  const logEmpty = $("scan-log-empty");
  const flashBox = $("scan-flash");

  const layout = $("scan-layout");

  const LIVE_AIM = 0.5; // aiming square: half of the picture's shorter side
  const PHOTO_AIM = 0.6; // photos: a little more forgiving
  const LIVE_SIZE = 360; // pixels read per frame: plenty for a code that fills the square
  const SAME_CODE_PAUSE_MS = 4000; // holding the camera over a code saves it once
  const PAUSE_AFTER_SAVE_MS = 1000; // time to move on without reading a neighbouring code
  const SAVED_FLASH_MS = 1100;
  const WORKER_TIMEOUT_MS = 1000;
  const CAMERA_KEY = "scan-camera";

  // Phones and tablets get the back camera; computers the webcam
  const isPhone = navigator.userAgentData
    ? navigator.userAgentData.mobile
    : /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent);

  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d", { willReadFrequently: true });

  let stream = null;
  let running = false;
  let loopRun = 0; // each camera start gets its own reading loop; old ones stop
  let busy = false;
  let flashTimer = null;
  let pausedUntil = 0;
  let waitingForChoice = false; // a conflict is on screen: don't scan until it's answered
  let lastCode = "";
  let lastAt = 0;
  let audio = null;

  // ------------------------------------------------------------------ decoding

  /** Copy the centre square of an image/video frame onto the canvas; returns its size. */
  function grabCentre(source, width, height, fraction, maxSize) {
    const side = Math.min(width, height) * fraction;
    const size = Math.max(64, Math.min(Math.round(side), maxSize));
    if (canvas.width !== size) {
      canvas.width = size;
      canvas.height = size;
    }
    ctx.drawImage(source, (width - side) / 2, (height - side) / 2, side, side, 0, 0, size, size);
    return size;
  }

  /** Decode a QR code in the centre square of a picture (photos), or return null. */
  function decodeCentre(source, width, height, fraction, maxSize) {
    if (typeof window.jsQR !== "function" || !width || !height) return null;
    const size = grabCentre(source, width, height, fraction, maxSize);
    const pixels = ctx.getImageData(0, 0, size, size);
    const found = window.jsQR(pixels.data, size, size, { inversionAttempts: "dontInvert" });
    return found && found.data ? found.data.trim() : null;
  }

  // Live video is read as fast as possible: with the browser's own QR reader where there is
  // one (Chrome on Android — fast and good with blurry frames), otherwise with jsQR in a
  // background worker, so the camera picture never stutters while a frame is being read.
  let nativeReader = null;
  let worker = null;
  let workerJobs = new Map();
  let jobId = 0;

  async function setUpReaders() {
    if (!nativeReader && "BarcodeDetector" in window) {
      try {
        const formats = await window.BarcodeDetector.getSupportedFormats();
        if (formats.includes("qr_code")) nativeReader = new window.BarcodeDetector({ formats: ["qr_code"] });
      } catch { nativeReader = null; }
    }
    if (!nativeReader && !worker && window.Worker) {
      try {
        worker = new Worker(layout.dataset.workerUrl);
        worker.postMessage({ init: layout.dataset.jsqrUrl });
        worker.onmessage = (event) => {
          const done = workerJobs.get(event.data.id);
          workerJobs.delete(event.data.id);
          if (done) done(event.data.text);
        };
        worker.onerror = () => dropWorker();
      } catch { worker = null; }
    }
  }

  function dropWorker() {
    if (worker) worker.terminate();
    worker = null;
    workerJobs.forEach((done) => done(null));
    workerJobs = new Map();
  }

  function inWorker(pixels, size) {
    return new Promise((resolve) => {
      const id = ++jobId;
      const timeout = setTimeout(() => { workerJobs.delete(id); resolve(null); }, WORKER_TIMEOUT_MS);
      workerJobs.set(id, (text) => { clearTimeout(timeout); resolve(text); });
      worker.postMessage({ id, width: size, height: size, data: pixels.data.buffer }, [pixels.data.buffer]);
    });
  }

  /** Read the code in the aiming square of the current video frame, or null. */
  async function decodeLive() {
    const size = grabCentre(video, video.videoWidth, video.videoHeight, LIVE_AIM, LIVE_SIZE);
    if (nativeReader) {
      try {
        const codes = await nativeReader.detect(canvas);
        // Two codes inside the square would be ambiguous: wait for a clearer view
        return codes.length === 1 ? codes[0].rawValue.trim() : null;
      } catch {
        nativeReader = null; // fall back to jsQR from the next frame on
        await setUpReaders();
        return null;
      }
    }
    const pixels = ctx.getImageData(0, 0, size, size);
    if (worker) return inWorker(pixels, size);
    if (typeof window.jsQR !== "function") return null;
    const found = window.jsQR(pixels.data, size, size, { inversionAttempts: "dontInvert" });
    return found && found.data ? found.data.trim() : null;
  }

  /** Resolves when the camera has a new frame (or after a short wait). */
  function nextFrame() {
    return new Promise((resolve) => {
      const fallback = setTimeout(resolve, 100);
      if (video.requestVideoFrameCallback) {
        video.requestVideoFrameCallback(() => { clearTimeout(fallback); resolve(); });
      }
    });
  }

  async function readLoop() {
    const run = ++loopRun;
    while (running && run === loopRun) {
      const paused = busy || waitingForChoice || Date.now() < pausedUntil;
      if (!paused && video.readyState >= 2 && video.videoWidth) {
        const code = await decodeLive();
        if (code && running && run === loopRun) found(code);
      }
      await nextFrame();
    }
  }

  // ------------------------------------------------------------------ live camera

  function cameraError(err) {
    const what = isPhone ? "camera" : "webcam";
    switch (err && err.name) {
      case "NotAllowedError":
      case "SecurityError":
        return `The browser was not allowed to use the ${what}. Allow camera access for this site and try again.`;
      case "NotFoundError":
      case "OverconstrainedError":
        return isPhone ? "No camera was found on this device." : "No webcam was found. Plug one in and try again.";
      case "NotReadableError":
        return `The ${what} is busy — close other apps or tabs that use it (video calls) and try again.`;
      default:
        return `The ${what} could not be started` + (err && err.message ? `: ${err.message}` : ".");
    }
  }

  function savedCamera() {
    try { return localStorage.getItem(CAMERA_KEY) || ""; } catch { return ""; }
  }

  function rememberCamera(id) {
    try { localStorage.setItem(CAMERA_KEY, id); } catch { /* private mode: fine */ }
  }

  function liveCameraPossible() {
    return window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia;
  }

  async function start(deviceId) {
    if (!liveCameraPossible()) {
      insecure.hidden = false;
      return;
    }
    stop();
    unlockSound();
    let wanted;
    if (deviceId) wanted = { deviceId: { exact: deviceId } };
    else if (isPhone) wanted = { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } };
    else wanted = { width: { ideal: 1280 }, height: { ideal: 720 } };
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: wanted });
    } catch (err) {
      if (deviceId) return start(""); // the saved camera is gone: use the default one
      idleText.textContent = cameraError(err);
      return;
    }
    video.srcObject = stream;
    // A webcam facing you is easier to aim with when it shows a mirror image; the back
    // camera of a phone is not mirrored. Only the preview is flipped, not what is decoded.
    const track = stream.getVideoTracks()[0];
    const facing = track && track.getSettings ? track.getSettings().facingMode : "";
    video.classList.toggle("mirrored", facing === "user" || (!isPhone && facing !== "environment"));
    keepFocusing(track);
    try { await video.play(); } catch { /* autoplay rules: muted + playsinline make this rare */ }
    viewport.hidden = false;
    idle.hidden = true;
    startBtn.hidden = true;
    webcamBtn.hidden = true;
    stopBtn.hidden = false;
    lastCode = ""; // a fresh start may scan the same code again
    await setUpReaders();
    running = true;
    sizeAim();
    readLoop();
    listCameras();
  }

  /** Ask for continuous autofocus where the camera can (many phones start at a fixed focus). */
  async function keepFocusing(track) {
    try {
      const can = track && track.getCapabilities ? track.getCapabilities() : {};
      if (can.focusMode && can.focusMode.includes("continuous")) {
        await track.applyConstraints({ advanced: [{ focusMode: "continuous" }] });
      }
    } catch { /* not supported: the camera's own default */ }
  }

  function stop() {
    running = false;
    if (stream) stream.getTracks().forEach((t) => t.stop());
    stream = null;
    video.srcObject = null;
    viewport.hidden = true;
    idle.hidden = false;
    idleText.textContent = isPhone ? "The camera is off." : "The webcam is off.";
    (isPhone ? startBtn : webcamBtn).hidden = false;
    stopBtn.hidden = true;
  }

  async function listCameras() {
    if (!navigator.mediaDevices.enumerateDevices) return;
    const cameras = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "videoinput");
    const current = stream && stream.getVideoTracks()[0];
    const currentId = current && current.getSettings ? current.getSettings().deviceId : "";
    cameraSelect.replaceChildren(
      ...cameras.map((cam, i) => {
        const option = new Option(cam.label || `Camera ${i + 1}`, cam.deviceId);
        option.selected = cam.deviceId === currentId;
        return option;
      })
    );
    cameraSelect.hidden = cameras.length < 2;
  }

  function sizeAim() {
    const box = video.getBoundingClientRect();
    const side = Math.min(box.width, box.height) * LIVE_AIM;
    aim.style.width = `${side}px`;
    aim.style.height = `${side}px`;
  }

  function found(code) {
    const now = Date.now();
    const repeat = code === lastCode && now - lastAt < SAME_CODE_PAUSE_MS;
    lastCode = code;
    lastAt = now;
    if (repeat) return;
    aim.classList.add("hit");
    setTimeout(() => aim.classList.remove("hit"), 400);
    submit(code, false);
  }

  // ------------------------------------------------------------------ photo fallback

  async function fromPhoto(file) {
    let image;
    try {
      image = await createImageBitmap(file);
    } catch {
      showError("That picture could not be opened.");
      return;
    }
    const code = decodeCentre(image, image.width, image.height, PHOTO_AIM, 900);
    if (code) {
      lastCode = code;
      lastAt = Date.now();
      submit(code, false);
    } else {
      showError("No code found in the middle of the picture. Try again with one code in the centre, close up.");
    }
  }

  // ------------------------------------------------------------------ talking to the server

  async function post(url, body) {
    let res;
    try {
      res = await fetch(url, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(body),
      });
    } catch {
      return { error: "Couldn't reach the server — check the connection. Nothing was saved." };
    }
    if (res.status === 401) return { error: "You have been logged out. Log in again, then reopen this page." };
    try {
      const data = await res.json();
      return res.ok || data.error ? data : { error: `Server error (${res.status}).` };
    } catch {
      return { error: `Server error (${res.status}). Nothing was saved.` };
    }
  }

  async function submit(code, replace) {
    busy = true;
    try {
      const data = await post("/scan", { code, replace });
      if (data.error) showError(data.error);
      else showOutcome(data, code);
    } finally {
      busy = false;
    }
  }

  async function undo(data, logItem) {
    const res = await post("/scan/undo", {
      game_id: data.game.id, result: data.result, previous: data.previous,
    });
    if (res.error) {
      showError(res.error);
      return;
    }
    // The undone code stays blocked while the camera is still on it (it was probably the wrong
    // code); point away and back, or restart the camera, to scan it again.
    lastAt = Date.now();
    if (logItem) {
      logItem.classList.add("is-undone");
      const btn = logItem.querySelector("button");
      if (btn) btn.remove();
    }
    const back = data.previous_label ? `back to ${data.previous_label}` : "no result again";
    const reopened = res.tournament_change === "reopened" ? " The tournament is ongoing again." : "";
    show("is-unchanged", "Undone", null, data, `${playersText(data)} — ${back}.${reopened}`);
    flash("is-unchanged", "↶", "Undone", null, `${playersText(data)} — ${back}.${reopened}`,
      { ms: reopened ? 2500 : 1500 });
  }

  // ------------------------------------------------------------------ showing outcomes

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function button(text, style, onClick) {
    const b = el("button", `btn ${style}`, text);
    b.type = "button";
    b.addEventListener("click", (event) => {
      event.stopPropagation();
      onClick();
    });
    return b;
  }

  function playersText(data) {
    return `${data.game.white} – ${data.game.black}`;
  }

  function metaText(data) {
    const g = data.game;
    return `${g.seat} · Round ${g.round} · ${g.tournament}`;
  }

  /** The status card next to (or below) the camera, which stays until the next scan. */
  function show(kind, headline, bigText, data, extra, actions) {
    statusBox.className = `scan-status card ${kind}`;
    const parts = [el("p", "scan-headline", headline)];
    if (bigText) parts.push(el("p", "scan-result", bigText));
    if (data) {
      parts.push(el("p", "scan-players", playersText(data)));
      parts.push(el("p", "scan-meta subtle small", metaText(data)));
    }
    if (extra) parts.push(el("p", "scan-meta", extra));
    if (actions && actions.length) {
      const row = el("div", "scan-actions");
      row.append(...actions);
      parts.push(row);
    }
    statusBox.replaceChildren(...parts);
  }

  /**
   * The big coloured confirmation over the camera (the whole screen on phones).
   * Disappears after `ms`, or stays until a button is pressed when `ms` is 0. Tap to close.
   */
  function flash(kind, icon, headline, bigText, text, { ms = 1800, actions = [], hint = "" } = {}) {
    clearTimeout(flashTimer);
    flashBox.className = `scan-flash ${kind}`;
    $("scan-flash-icon").textContent = icon;
    $("scan-flash-headline").textContent = headline;
    $("scan-flash-result").textContent = bigText || "";
    $("scan-flash-text").textContent = text || "";
    $("scan-flash-actions").replaceChildren(...actions);
    $("scan-flash-hint").textContent = hint || (ms ? "Tap to close" : "");
    flashBox.hidden = false;
    flashBox.setAttribute("aria-hidden", "false");
    if (ms) flashTimer = setTimeout(hideFlash, ms);
  }

  function hideFlash() {
    clearTimeout(flashTimer);
    flashBox.hidden = true;
    flashBox.setAttribute("aria-hidden", "true");
    waitingForChoice = false;
  }

  function showError(message) {
    show("is-error", "Not saved", null, null, message);
    flash("is-error", "✕", "Not saved", null, message, { ms: 3500 });
    signal("error");
  }

  function showOutcome(data, code) {
    const who = `${playersText(data)}\n${data.game.seat} · Round ${data.game.round}`;
    if (data.status === "saved") {
      const item = addToLog(data);
      const replaced = data.previous_label ? `Replaced ${data.previous_label}.` : null;
      const finished = data.tournament_change === "finished";
      const finishedText = "The tournament is now finished.";
      show("is-saved", "Saved", data.result_label, data,
        [replaced, finished ? finishedText : null].filter(Boolean).join(" ") || null, [
          button("Undo", "btn-ghost btn-sm", () => undo(data, item)),
        ]);
      flash("is-saved", "✓", replaced ? `Saved — replaced ${data.previous_label}` : "Saved",
        data.result_label, finished ? `${who}

🏁 ${finishedText}` : who,
        { ms: finished ? 3500 : SAVED_FLASH_MS });
      pausedUntil = Date.now() + PAUSE_AFTER_SAVE_MS;
      signal("ok");
    } else if (data.status === "unchanged") {
      show("is-unchanged", "Already saved", data.result_label, data, "This result was already in. Nothing changed.");
      flash("is-unchanged", "✓", "Already saved", data.result_label, who, { ms: SAVED_FLASH_MS });
      pausedUntil = Date.now() + PAUSE_AFTER_SAVE_MS;
      signal("ok");
    } else if (data.status === "conflict") {
      const replace = () => { hideFlash(); submit(code, true); };
      const keep = () => {
        hideFlash();
        show("is-unchanged", "Kept", data.previous_label, data, "Nothing changed.");
        lastAt = Date.now(); // don't ask again straight away for the same code
      };
      show("is-conflict", "A different result is already saved", `${data.previous_label} → ${data.result_label}?`,
        data, `Saved: ${data.previous_label}. You scanned: ${data.result_label}.`, [
          button(`Replace with ${data.result_label}`, "btn-warning", replace),
          button(`Keep ${data.previous_label}`, "btn-ghost", keep),
        ]);
      waitingForChoice = true;
      flash("is-conflict", "!", "A different result is already saved",
        `${data.previous_label} → ${data.result_label}`, who, {
          ms: 0,
          actions: [
            button(`Replace with ${data.result_label}`, "btn-primary", replace),
            button(`Keep ${data.previous_label}`, "btn-ghost", keep),
          ],
        });
      signal("error");
    }
  }

  function addToLog(data) {
    logEmpty.hidden = true;
    const item = el("li");
    item.append(
      el("span", "scan-log-result", data.result_label),
      el("span", "scan-log-text", `${playersText(data)} · ${data.game.seat} · R${data.game.round}`),
      button("Undo", "btn-ghost btn-sm", () => undo(data, item))
    );
    log.prepend(item);
    return item;
  }

  // ------------------------------------------------------------------ feedback: vibrate + beep

  function unlockSound() {
    if (audio || !(window.AudioContext || window.webkitAudioContext)) return;
    try { audio = new (window.AudioContext || window.webkitAudioContext)(); } catch { audio = null; }
  }

  function beep(freq, ms, delay = 0) {
    if (!audio) return;
    const osc = audio.createOscillator();
    const gain = audio.createGain();
    osc.frequency.value = freq;
    gain.gain.value = 0.12;
    osc.connect(gain).connect(audio.destination);
    const at = audio.currentTime + delay / 1000;
    osc.start(at);
    osc.stop(at + ms / 1000);
  }

  function signal(kind) {
    if (kind === "ok") {
      if (navigator.vibrate) navigator.vibrate(150);
      beep(880, 90);
      beep(1320, 120, 100); // rising two-tone: saved
    } else {
      if (navigator.vibrate) navigator.vibrate([120, 80, 120, 80, 120]);
      beep(300, 350);
    }
  }

  // ------------------------------------------------------------------ wiring

  startBtn.addEventListener("click", () => start(savedCamera()));
  webcamBtn.addEventListener("click", () => start(savedCamera()));
  stopBtn.addEventListener("click", stop);
  cameraSelect.addEventListener("change", () => {
    rememberCamera(cameraSelect.value);
    start(cameraSelect.value);
  });
  photoInput.addEventListener("change", () => {
    unlockSound();
    const file = photoInput.files && photoInput.files[0];
    photoInput.value = "";
    if (file) fromPhoto(file);
  });
  flashBox.addEventListener("click", () => {
    if (!waitingForChoice) hideFlash(); // a conflict must be answered with a button
  });
  video.addEventListener("loadedmetadata", sizeAim);
  window.addEventListener("resize", sizeAim);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && running) stop(); // don't keep the camera on in a background tab
  });

  // Phones: "Start camera" (back camera) and "Take a photo".
  // Computers: "Start webcam" and "Open a picture" (a file, e.g. from a phone).
  startBtn.hidden = !isPhone;
  webcamBtn.hidden = isPhone;
  idleText.textContent = isPhone
    ? "Press Start camera, then hold one code inside the square."
    : "Press Start webcam, then hold the slip up so one code is inside the square.";
  if (!isPhone) {
    photoLabel.textContent = "Open a picture";
    photoInput.removeAttribute("capture");
  }
  if (!liveCameraPossible()) {
    insecure.hidden = false;
    startBtn.disabled = true;
    webcamBtn.disabled = true;
  }
})();
