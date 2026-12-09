// Built-in help. The « ? » button (or the ? key) opens a side panel with the help of the page
// (GET /help?path=…) and shows a small « ? » next to every element marked data-help="…": hover,
// focus or touch it to read the text in a bubble. The panel stays open from page to page until
// it is closed (remembered on the device).
(() => {
  const root = document.documentElement;
  const panel = document.getElementById("help-panel");
  const body = document.getElementById("help-body");
  const tip = document.getElementById("help-tip");
  if (!panel || !body || !tip) return;
  const STORE = "help";
  let loaded = null;
  let tipFor = null;

  const remember = (open) => {
    try { open ? localStorage.setItem(STORE, "open") : localStorage.removeItem(STORE); } catch {}
  };

  async function load() {
    if (loaded === location.pathname) return;
    loaded = location.pathname;
    body.innerHTML = '<p class="muted">Chargement de l’aide…</p>';
    try {
      const response = await fetch("/help?path=" + encodeURIComponent(location.pathname), {
        headers: { "HX-Request": "true" },
      });
      if (!response.ok) throw new Error(String(response.status));
      body.innerHTML = await response.text();
      if (window.htmx) window.htmx.process(body);
    } catch {
      loaded = null;
      body.innerHTML = '<p class="muted">L’aide n’a pas pu être chargée. Réessayez dans un instant.</p>';
    }
  }

  // Where the « ? » goes: after the text of a label or a heading (not after its field), at the
  // end of a summary, a legend or a table header, otherwise right after the element.
  function place(element, marker) {
    if (element.matches("label")) {
      const text = Array.from(element.childNodes).find((node) => node.nodeType === 3 && node.textContent.trim());
      if (text) return text.after(marker);
    }
    if (element.matches("h1, h2, h3, h4, legend, th, summary, label, .help-inline")) return element.append(marker);
    element.after(marker);
  }

  function addMarkers(scope) {
    (scope || document).querySelectorAll("[data-help]").forEach((element) => {
      if (element.helpMarker && element.helpMarker.isConnected) return;
      if (element.closest("#help-panel, template")) return;
      const marker = document.createElement("button");
      marker.type = "button";
      marker.className = "help-marker";
      marker.textContent = "?";
      marker.dataset.tip = element.dataset.help;
      marker.setAttribute("aria-label", "Aide : " + element.dataset.help);
      element.helpMarker = marker;
      place(element, marker);
    });
  }

  function removeMarkers() {
    document.querySelectorAll(".help-marker").forEach((marker) => marker.remove());
    document.querySelectorAll("[data-help]").forEach((element) => { element.helpMarker = null; });
  }

  function showTip(marker) {
    tipFor = marker;
    tip.textContent = marker.dataset.tip;
    tip.hidden = false;
    const box = marker.getBoundingClientRect();
    const width = tip.offsetWidth;
    const height = tip.offsetHeight;
    const left = Math.min(Math.max(8, box.left + box.width / 2 - width / 2), window.innerWidth - width - 8);
    const below = box.bottom + 8 + height < window.innerHeight;
    tip.style.left = `${left}px`;
    tip.style.top = `${below ? box.bottom + 8 : box.top - height - 8}px`;
    tip.dataset.side = below ? "below" : "above";
    marker.setAttribute("aria-describedby", "help-tip");
  }

  function hideTip() {
    if (tipFor) tipFor.removeAttribute("aria-describedby");
    tipFor = null;
    tip.hidden = true;
  }

  function setToggles(open) {
    document.querySelectorAll("[data-help-toggle]").forEach((button) => {
      button.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }

  function open({ focus = true } = {}) {
    panel.hidden = false;
    root.dataset.helpOpen = "true";
    setToggles(true);
    remember(true);
    addMarkers();
    load();
    if (focus) panel.querySelector("[data-help-close]")?.focus();
  }

  function close() {
    panel.hidden = true;
    delete root.dataset.helpOpen;
    setToggles(false);
    remember(false);
    removeMarkers();
    hideTip();
  }

  const isOpen = () => !panel.hidden;

  document.addEventListener("click", (event) => {
    const toggle = event.target.closest("[data-help-toggle]");
    if (toggle) {
      isOpen() ? close() : open();
      return;
    }
    if (event.target.closest("[data-help-close]")) {
      close();
      document.querySelector(".help-toggle")?.focus();
      return;
    }
    const marker = event.target.closest(".help-marker");
    if (marker) {
      // A marker inside a label or a summary must not focus the field or fold the panel.
      event.preventDefault();
      event.stopPropagation();
      tipFor === marker && !tip.hidden ? hideTip() : showTip(marker);
      return;
    }
    if (!tip.hidden && !event.target.closest("#help-tip")) hideTip();
  }, true);

  document.addEventListener("mouseover", (event) => {
    const marker = event.target.closest && event.target.closest(".help-marker");
    if (marker && marker !== tipFor) showTip(marker);
  });
  document.addEventListener("mouseout", (event) => {
    const marker = event.target.closest && event.target.closest(".help-marker");
    if (marker && !marker.contains(event.relatedTarget)) hideTip();
  });
  document.addEventListener("focusin", (event) => {
    if (event.target.classList && event.target.classList.contains("help-marker")) showTip(event.target);
  });
  document.addEventListener("focusout", (event) => {
    if (event.target.classList && event.target.classList.contains("help-marker")) hideTip();
  });
  window.addEventListener("scroll", hideTip, { passive: true, capture: true });
  window.addEventListener("resize", hideTip);

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      if (!tip.hidden) { hideTip(); return; }
      if (isOpen() && !document.querySelector("dialog[open]")) close();
      return;
    }
    if (event.key !== "?" || event.ctrlKey || event.metaKey || event.altKey) return;
    const target = event.target;
    if (target.closest && target.closest("input, textarea, select, [contenteditable=true], [contenteditable='']")) return;
    event.preventDefault();
    isOpen() ? close() : open();
  });

  // New content (HTMX swaps) gets its markers while the help is open.
  document.addEventListener("htmx:load", (event) => { if (isOpen()) addMarkers(event.detail.elt.parentElement || document); });

  // Still open from the previous page (wide screens only: on a phone it would hide the page).
  let wasOpen = false;
  try { wasOpen = localStorage.getItem(STORE) === "open"; } catch {}
  const start = () => {
    if (wasOpen && matchMedia("(min-width: 75rem)").matches) open({ focus: false });
    else delete root.dataset.helpOpen;
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
