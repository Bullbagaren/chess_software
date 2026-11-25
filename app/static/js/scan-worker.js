// Background QR reader for the result scanner: runs jsQR off the page's main thread, so the
// camera picture stays smooth while frames are being read. Used where the browser has no
// built-in QR reader (BarcodeDetector), e.g. desktop Chrome on Windows and Safari.
let ready = false;

self.onmessage = (event) => {
  const msg = event.data;
  if (msg.init) {
    importScripts(msg.init); // the jsQR library URL, passed in by scanner.js
    ready = true;
    return;
  }
  let text = null;
  if (ready) {
    const found = self.jsQR(new Uint8ClampedArray(msg.data), msg.width, msg.height, {
      inversionAttempts: "dontInvert",
    });
    text = found && found.data ? found.data.trim() : null;
  }
  self.postMessage({ id: msg.id, text });
};
