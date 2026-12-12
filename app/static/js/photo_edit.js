// Zoom, crop and freehand drawing on an inventory photo (partials/inventory_photo_editor.html).
// Everything is kept in fractions of the photo and sent as a small JSON: the image itself is
// never re-encoded (see app/services/photo_edits.py).
(() => {
  "use strict";
  const SVG = "http://www.w3.org/2000/svg";
  const ZOOMS = [0.5, 0.75, 1, 1.5, 2, 3, 4];
  const FIT = ZOOMS.indexOf(1); // 100 % = the whole photo fits the window

  function init(form) {
    if (form.dataset.ready) return;
    form.dataset.ready = "1";
    const image = form.querySelector("[data-image]");
    const overlay = form.querySelector("[data-overlay]");
    const canvas = form.querySelector("[data-canvas]");
    const stage = form.querySelector("[data-stage]");
    const field = form.querySelector("[data-edits]");
    const zoomLevel = form.querySelector("[data-zoom-level]");
    let state = { crop: null, strokes: [] };
    try {
      const saved = JSON.parse(field.value || "{}");
      state = { crop: saved.crop || null, strokes: saved.strokes || [] };
    } catch (_error) { /* start from the plain photo */ }
    let ratio = 1;
    let zoom = FIT;
    let mode = "view";
    let current = null; // stroke or crop being dragged

    const mode_ = () => form.querySelector("input[name=mode]:checked").value;
    const color = () => form.querySelector("input[name=color]:checked").value;
    const width = () => Number(form.elements.width.value);
    const round = (value) => Math.round(Math.min(1, Math.max(0, value)) * 10000) / 10000;

    function point(event) {
      const box = overlay.getBoundingClientRect();
      return [round((event.clientX - box.left) / box.width), round((event.clientY - box.top) / box.height)];
    }

    function el(name, attributes) {
      const node = document.createElementNS(SVG, name);
      for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
      return node;
    }

    function draw() {
      overlay.replaceChildren();
      for (const stroke of state.strokes) {
        overlay.append(el("polyline", {
          points: stroke.points.map(([x, y]) => `${x * ratio},${y}`).join(" "),
          fill: "none", stroke: stroke.color, "stroke-width": stroke.width,
          "stroke-linecap": "round", "stroke-linejoin": "round",
        }));
      }
      const crop = state.crop;
      if (crop) {
        const [x, y, w, h] = crop;
        // Darken what the crop leaves out; the kept part stays clear with a dashed border.
        overlay.append(el("path", {
          d: `M0 0H${ratio}V1H0Z M${x * ratio} ${y}v${h}h${w * ratio}v${-h}Z`,
          "fill-rule": "evenodd", fill: "rgba(0,0,0,.55)",
        }));
        overlay.append(el("rect", {
          x: x * ratio, y, width: w * ratio, height: h, fill: "none", stroke: "#fff",
          "stroke-width": 0.004, "stroke-dasharray": "0.015 0.01",
        }));
      }
      const edits = { ratio: Math.round(ratio * 10000) / 10000 };
      if (crop && crop[2] >= 0.02 && crop[3] >= 0.02) edits.crop = crop;
      if (state.strokes.length) edits.strokes = state.strokes;
      field.value = edits.crop || edits.strokes ? JSON.stringify(edits) : "";
    }

    function fitWidth() {
      // The widest the photo can be while showing all of it, in height too.
      const style = getComputedStyle(stage);
      const padX = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight);
      const padY = parseFloat(style.paddingTop) + parseFloat(style.paddingBottom);
      const width = stage.clientWidth - padX;
      const maxHeight = (parseFloat(style.maxHeight) || window.innerHeight * 0.6) - padY;
      return Math.max(80, Math.min(width, maxHeight * ratio));
    }

    function applyZoom() {
      const factor = ZOOMS[zoom];
      canvas.style.width = `${Math.round(fitWidth() * factor)}px`;
      zoomLevel.value = `${Math.round(factor * 100)} %`;
    }

    function setMode() {
      mode = mode_();
      form.querySelector("[data-draw-tools]").hidden = mode !== "draw";
      form.querySelector("[data-crop-tools]").hidden = mode !== "crop";
      stage.dataset.mode = mode;
    }

    function ready() {
      ratio = image.naturalWidth / image.naturalHeight || 1;
      overlay.setAttribute("viewBox", `0 0 ${ratio} 1`);
      applyZoom();
      draw();
    }

    overlay.addEventListener("pointerdown", (event) => {
      if (mode === "view") return;
      event.preventDefault();
      overlay.setPointerCapture(event.pointerId);
      const start = point(event);
      if (mode === "draw") {
        current = { color: color(), width: width(), points: [start] };
        state.strokes.push(current);
      } else {
        current = { start };
        state.crop = [start[0], start[1], 0, 0];
      }
      draw();
    });
    overlay.addEventListener("pointermove", (event) => {
      if (!current) return;
      const [x, y] = point(event);
      if (mode === "draw") {
        const last = current.points[current.points.length - 1];
        if (Math.hypot(x - last[0], y - last[1]) < 0.003 || current.points.length >= 2000) return;
        current.points.push([x, y]);
      } else {
        const [sx, sy] = current.start;
        state.crop = [Math.min(sx, x), Math.min(sy, y), round(Math.abs(x - sx)), round(Math.abs(y - sy))];
      }
      draw();
    });
    const end = () => {
      if (current && mode === "crop" && state.crop && (state.crop[2] < 0.02 || state.crop[3] < 0.02)) {
        state.crop = null; // a click, not a drag
      }
      current = null;
      draw();
    };
    overlay.addEventListener("pointerup", end);
    overlay.addEventListener("pointercancel", end);

    form.addEventListener("change", (event) => {
      if (event.target.name === "mode") setMode();
    });
    form.addEventListener("click", (event) => {
      const button = event.target.closest("button");
      if (!button) return;
      if (button.dataset.zoom !== undefined) {
        const step = Number(button.dataset.zoom);
        zoom = step === 0 ? FIT : Math.min(ZOOMS.length - 1, Math.max(0, zoom + step));
        applyZoom();
      } else if (button.hasAttribute("data-undo")) {
        state.strokes.pop();
        draw();
      } else if (button.hasAttribute("data-clear")) {
        state.strokes = [];
        draw();
      } else if (button.hasAttribute("data-crop-reset")) {
        state.crop = null;
        draw();
      }
    });

    if (image.complete && image.naturalWidth) ready();
    else image.addEventListener("load", ready, { once: true });
    setMode();
    applyZoom();
    window.addEventListener("resize", () => form.isConnected && applyZoom());
  }

  // Camera button of an inventory row (or « Nouvelle photo » in the gallery dialog): the photos
  // taken show at once in the row, greyed with a spinner, while they are sent; the server then
  // sends back the row alone (routes/inventory.py). From the dialog, the dialog closes at once.
  document.addEventListener("change", (event) => {
    const input = event.target.closest && event.target.closest("input[data-instant-photos]");
    if (!input || !input.files.length) return;
    const form = input.form;
    const anchor = (input.dataset.chipsBefore && document.querySelector(input.dataset.chipsBefore)) || form;
    const into = input.dataset.chipsInto && document.querySelector(input.dataset.chipsInto);
    for (const file of Array.from(input.files).slice(0, 6)) {
      const chip = document.createElement("span");
      chip.className = "inventory-photo-chip is-pending";
      chip.title = "Envoi en cours…";
      chip.dataset.pendingFor = form.id || "";
      const image = new Image();
      image.alt = "";
      image.decoding = "async";
      image.src = URL.createObjectURL(file);
      image.addEventListener("load", () => URL.revokeObjectURL(image.src), { once: true });
      chip.append(image);
      if (into) into.append(chip);
      else anchor.before(chip);
    }
    form.requestSubmit();
    const dialog = input.closest("dialog");
    if (dialog) dialog.close();
  });
  document.addEventListener("htmx:afterRequest", (event) => {
    if (event.detail.successful) {
      // Item panel: « Enregistrer », move, duplicate, delete close it once done.
      const form = event.detail.elt.closest && event.detail.elt.closest("[data-close-dialog]");
      const dialog = form && form.closest("dialog");
      if (dialog && dialog.open) dialog.close();
      return;
    }
    const elt = event.detail.elt;
    const row = elt.closest && elt.closest("tr");
    if (row) row.querySelectorAll(".is-pending").forEach((chip) => chip.remove());
    if (elt.id) document.querySelectorAll(`.is-pending[data-pending-for="${CSS.escape(elt.id)}"]`).forEach((chip) => chip.remove());
  });

  // Inventory rows: a button with data-dialog opens, in the dialog, the path it names under the
  // row's data-item-url (the item's panel, a photo's editor, the gallery). One listener for the
  // whole page instead of HTMX attributes on every button of every row.
  document.addEventListener("click", (event) => {
    const button = event.target.closest && event.target.closest("[data-dialog]");
    if (!button || !window.htmx) return;
    const row = button.closest("[data-item-url]");
    if (!row) return;
    event.preventDefault();
    const holder = button.closest("[data-dialog-target]");
    htmx.ajax("GET", `${row.dataset.itemUrl}/${button.dataset.dialog}`, {
      source: button, target: holder ? holder.dataset.dialogTarget : "#inventory-photo-dialog", swap: "innerHTML",
    });
  });

  // Report element panel: a tap on a photo shows it large above the list, without leaving.
  document.addEventListener("click", (event) => {
    const opener = event.target.closest && event.target.closest("[data-preview]");
    const closer = event.target.closest && event.target.closest("[data-preview-close]");
    const panel = (opener || closer) && (opener || closer).closest(".photo-dialog-body");
    const box = panel && panel.querySelector("[data-preview-target]");
    if (!box) return;
    event.preventDefault();
    if (closer) { box.hidden = true; return; }
    box.querySelector("img").src = opener.dataset.preview;
    box.hidden = false;
    box.scrollIntoView({ block: "nearest", behavior: "smooth" });
  });

  // Gallery dialog: filter the photos by name or caption as you type.
  document.addEventListener("input", (event) => {
    const field = event.target.closest && event.target.closest("[data-photo-search]");
    if (!field) return;
    const picker = field.closest("[data-photo-picker]");
    const words = field.value.trim().toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").split(/\s+/).filter(Boolean);
    let shown = 0;
    picker.querySelectorAll("[data-photo-name]").forEach((tile) => {
      const name = tile.dataset.photoName.normalize("NFD").replace(/[\u0300-\u036f]/g, "");
      const match = words.every((word) => name.includes(word));
      tile.hidden = !match;
      if (match) shown += 1;
    });
    picker.querySelectorAll(".photo-dialog-body > section").forEach((section) => {
      section.hidden = !section.querySelector("[data-photo-name]:not([hidden])");
    });
    const none = picker.querySelector(".photo-picker-none");
    if (none) none.hidden = shown > 0;
  });

  const scan = (root) => root.querySelectorAll?.("[data-photo-editor]").forEach(init);
  document.addEventListener("htmx:load", (event) => scan(event.detail.elt.parentNode || document));
  scan(document);
})();
