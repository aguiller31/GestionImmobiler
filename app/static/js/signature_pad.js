// Signature drawn with a finger, a stylus or the mouse (check-in/out report: on the landlord's
// device on the day, or from the tenant's signing link). Each [data-signature-pad] form holds a
// canvas, a « Effacer » button and a hidden field that receives the drawing as a PNG data URL when
// the form is sent; the server crops and stores it (services/signature.normalize).
(() => {
  "use strict";

  function init(form) {
    if (form.dataset.padReady) return;
    form.dataset.padReady = "1";
    const canvas = form.querySelector("canvas");
    const field = form.querySelector("input[name=image]");
    const context = canvas.getContext("2d");
    let drawing = false;
    let inked = false;
    let last = null;

    function size() {
      // Draw at the screen's density so the line stays sharp; keeps what was drawn.
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      const box = canvas.getBoundingClientRect();
      const old = inked ? canvas.toDataURL() : null;
      canvas.width = Math.round(box.width * ratio);
      canvas.height = Math.round(box.height * ratio);
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.fillStyle = "#fff";
      context.fillRect(0, 0, box.width, box.height);
      context.lineWidth = 2.4;
      context.lineCap = "round";
      context.lineJoin = "round";
      context.strokeStyle = "#111";
      if (old) {
        const image = new Image();
        image.onload = () => context.drawImage(image, 0, 0, box.width, box.height);
        image.src = old;
      }
    }

    function point(event) {
      const box = canvas.getBoundingClientRect();
      return [event.clientX - box.left, event.clientY - box.top];
    }

    canvas.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      canvas.setPointerCapture(event.pointerId);
      drawing = true;
      last = point(event);
      context.beginPath();
      context.arc(last[0], last[1], 1.2, 0, Math.PI * 2);
      context.fillStyle = "#111";
      context.fill();
      inked = true;
      form.classList.add("has-ink");
    });
    canvas.addEventListener("pointermove", (event) => {
      if (!drawing) return;
      const next = point(event);
      context.beginPath();
      context.moveTo(last[0], last[1]);
      context.lineTo(next[0], next[1]);
      context.stroke();
      last = next;
    });
    const stop = () => { drawing = false; };
    canvas.addEventListener("pointerup", stop);
    canvas.addEventListener("pointercancel", stop);

    form.querySelector("[data-signature-clear]")?.addEventListener("click", () => {
      inked = false;
      form.classList.remove("has-ink");
      size();
    });
    form.addEventListener("submit", (event) => {
      const saved = form.querySelector("input[name=use_saved]:checked");
      if (saved) { field.value = ""; return; }
      if (!inked) {
        event.preventDefault();
        const hint = form.querySelector("[data-signature-hint]");
        if (hint) { hint.hidden = false; hint.focus?.(); }
        canvas.focus();
        return;
      }
      field.value = canvas.toDataURL("image/png");
    });
    size();
    window.addEventListener("resize", () => form.isConnected && size());
  }

  const scan = () => document.querySelectorAll("form[data-signature-pad]").forEach(init);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", scan);
  else scan();
})();
