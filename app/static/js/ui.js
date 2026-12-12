// Small ergonomic helpers shared by every page. Without JavaScript the page
// stays fully usable: the mobile menu is simply always expanded.
(function () {
  "use strict";

  // Mobile menu: collapse the header navigation behind a "Menu" button.
  const header = document.querySelector(".site-header");
  const toggle = header && header.querySelector(".nav-toggle");
  if (toggle) {
    header.classList.add("nav-collapsible");
    toggle.hidden = false;
    toggle.addEventListener("click", () => {
      const open = header.classList.toggle("nav-open");
      toggle.setAttribute("aria-expanded", String(open));
    });
  }

  // Desktop sidebar: collapse to icons, remembered on this device.
  const root = document.documentElement;
  const sidebarToggle = document.querySelector("[data-sidebar-toggle]");
  const syncSidebar = () => {
    if (!sidebarToggle) return;
    const collapsed = root.dataset.sidebar === "collapsed";
    const label = collapsed ? "Déplier le menu" : "Réduire le menu";
    sidebarToggle.setAttribute("aria-expanded", String(!collapsed));
    sidebarToggle.setAttribute("aria-label", label);
    sidebarToggle.title = label;
  };
  // « Mes biens » in the sidebar unfolds to the list of properties; the choice is remembered.
  const navExpand = document.querySelector("[data-nav-expand]");
  if (navExpand) {
    const list = document.getElementById(navExpand.getAttribute("aria-controls"));
    const isOpen = () => root.dataset.navProperties === "open" || list.classList.contains("is-open");
    const sync = () => {
      const open = isOpen();
      navExpand.setAttribute("aria-expanded", String(open));
      navExpand.setAttribute("aria-label", open ? "Masquer mes biens dans le menu" : "Afficher mes biens dans le menu");
      navExpand.title = open ? "Masquer mes biens" : "Afficher mes biens";
    };
    sync();
    navExpand.addEventListener("click", () => {
      const open = !isOpen();
      list.classList.toggle("is-open", open);
      if (open) root.dataset.navProperties = "open"; else delete root.dataset.navProperties;
      try { localStorage.setItem("navProperties", open ? "open" : "closed"); } catch (e) { /* private mode */ }
      sync();
    });
  }
  if (sidebarToggle) {
    syncSidebar();
    sidebarToggle.addEventListener("click", () => {
      const collapsed = root.dataset.sidebar !== "collapsed";
      if (collapsed) root.dataset.sidebar = "collapsed"; else delete root.dataset.sidebar;
      try { localStorage.setItem("sidebar", collapsed ? "collapsed" : "open"); } catch (e) { /* private mode */ }
      syncSidebar();
    });
  }

  // With a Gmail mail account, e-mail links open Gmail's compose window (recipient, subject and
  // body filled in): a plain mailto: link does nothing when no mail program handles it.
  const gmail = document.body && document.body.dataset.gmail;
  if (gmail) {
    const composeUrl = (href) => {
      const url = new URL(href);
      const params = new URLSearchParams({ authuser: gmail, view: "cm", fs: "1", tf: "1" });
      const to = decodeURIComponent(url.pathname || "");
      if (to) params.set("to", to);
      for (const [key, target] of [["subject", "su"], ["body", "body"], ["cc", "cc"], ["bcc", "bcc"]]) {
        const value = url.searchParams.get(key);
        if (value) params.set(target, value);
      }
      return "https://mail.google.com/mail/?" + params.toString();
    };
    document.addEventListener("click", (event) => {
      const link = event.target.closest && event.target.closest('a[href^="mailto:"]');
      if (!link || event.defaultPrevented || event.button !== 0) return;
      event.preventDefault();
      window.open(composeUrl(link.href), "_blank", "noopener");
    });
    document.querySelectorAll('a[href^="mailto:"]').forEach((link) => {
      if (!link.title) link.title = "Ouvrir dans Gmail";
    });
  }

  // Theme: auto (follows the system) → sombre → clair. The head script applies it before paint.
  (function () {
    var root = document.documentElement;
    var labels = { auto: "Thème : automatique", dark: "Thème : sombre", light: "Thème : clair" };
    var media = window.matchMedia ? matchMedia("(prefers-color-scheme: dark)") : null;
    function stored() { try { return localStorage.getItem("theme") || "auto"; } catch (e) { return "auto"; } }
    function apply() {
      var choice = stored();
      if (!labels[choice]) choice = "auto";
      var dark = choice === "dark" || (choice === "auto" && media && media.matches);
      root.dataset.theme = dark ? "dark" : "light";
      var meta = document.querySelector('meta[name="theme-color"]');
      if (meta) meta.setAttribute("content", dark ? "#0f131b" : "#f3f4f7");
      document.querySelectorAll("[data-theme-label]").forEach(function (el) { el.textContent = labels[choice]; });
    }
    document.addEventListener("click", function (event) {
      if (!event.target.closest("[data-theme-toggle]")) return;
      var next = { auto: "dark", dark: "light", light: "auto" }[stored()] || "dark";
      try { localStorage.setItem("theme", next); } catch (e) {}
      apply();
    });
    if (media && media.addEventListener) media.addEventListener("change", apply);
    window.addEventListener("storage", function (event) { if (event.key === "theme") apply(); });
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", apply); else apply();
  })();

  // Quick search (Ctrl+K, or « / » outside a field): pages, properties, contacts, documents.
  // Arrows move through the results, Enter opens the chosen one; without a choice the form
  // falls back to the full search page.
  (function () {
    var palette = document.getElementById("palette");
    if (!palette || typeof palette.showModal !== "function") return;
    var input = palette.querySelector("input[name=query]");
    var results = palette.querySelector("#palette-results");
    function hits() { return Array.prototype.slice.call(results.querySelectorAll(".palette-hit")); }
    if (/Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent)) {
      document.querySelectorAll(".app-search-kbd, [data-kbd-mod]").forEach(function (el) { el.textContent = "⌘ K"; });
    }
    function choose(index) {
      var list = hits();
      list.forEach(function (hit, i) { hit.setAttribute("aria-selected", i === index ? "true" : "false"); });
      if (list[index]) list[index].scrollIntoView({ block: "nearest" });
      palette.dataset.active = String(index);
    }
    function open(text) {
      if (palette.open) { input.focus(); return; }
      document.querySelectorAll("[popover]:popover-open").forEach(function (el) { el.hidePopover(); });
      palette.showModal();
      input.value = text || "";
      input.focus();
      if (input.value && window.htmx) htmx.trigger(input, "search");
    }
    document.addEventListener("keydown", function (event) {
      var key = event.key;
      if ((event.ctrlKey || event.metaKey) && !event.altKey && (key === "k" || key === "K")) {
        event.preventDefault();
        open("");
        return;
      }
      if (key === "/" && !event.ctrlKey && !event.metaKey && !event.altKey) {
        var target = event.target;
        if (target.closest("input, textarea, select, [contenteditable=''], [contenteditable=true]")) return;
        event.preventDefault();
        open("");
      }
    });
    document.addEventListener("focusin", function (event) {
      var field = event.target.closest && event.target.closest("[data-palette-open]");
      if (!field) return;
      var text = field.value;
      field.blur();
      open(text);
    });
    input.addEventListener("keydown", function (event) {
      var list = hits();
      var current = Number(palette.dataset.active || -1);
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (!list.length) return;
        var step = event.key === "ArrowDown" ? 1 : -1;
        choose((current + step + list.length) % list.length);
      } else if (event.key === "Enter" && list[current]) {
        event.preventDefault();
        window.location.assign(list[current].href);
        palette.close();
      }
    });
    results.addEventListener("htmx:afterSwap", function () { choose(hits().length ? 0 : -1); });
    results.addEventListener("mousemove", function (event) {
      var hit = event.target.closest(".palette-hit");
      if (hit) choose(hits().indexOf(hit));
    });
    results.addEventListener("click", function (event) { if (event.target.closest(".palette-hit")) palette.close(); });
    palette.addEventListener("click", function (event) { if (event.target === palette) palette.close(); });
    palette.addEventListener("close", function () { input.value = ""; results.innerHTML = ""; palette.dataset.active = "-1"; });
  })();

  // Sticky elements (section bar) sit just below the sticky header.
  const setOffset = () => {
    const sticky = header && getComputedStyle(header).position === "sticky";
    const offset = sticky ? header.getBoundingClientRect().bottom + 4 : 0;
    document.documentElement.style.setProperty("--sticky-offset", offset + "px");
  };
  setOffset();
  window.addEventListener("resize", setOffset);

  // Dropdowns built on <details class="dropdown|nav-more">: close on outside
  // click, on Escape, and when another one opens.
  const selector = "details.nav-more, details.dropdown";
  document.addEventListener("click", (event) => {
    document.querySelectorAll(selector + "[open]").forEach((menu) => {
      if (!menu.contains(event.target)) menu.removeAttribute("open");
    });
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    document.querySelectorAll(selector + "[open]").forEach((menu) => {
      menu.removeAttribute("open");
      const summary = menu.querySelector("summary");
      if (summary) summary.focus();
    });
  });

  // ---------------------------------------------------------------- toasts
  // Short messages in a corner: errors of background (HTMX) actions used to
  // fail silently; now the user always sees what went wrong.
  const toastBox = document.createElement("div");
  toastBox.className = "toast-box";
  toastBox.setAttribute("role", "status");
  toastBox.setAttribute("aria-live", "polite");
  document.body.appendChild(toastBox);
  function toast(message, kind) {
    const item = document.createElement("div");
    item.className = "toast " + (kind || "info");
    item.textContent = message;
    const close = document.createElement("button");
    close.type = "button";
    close.className = "toast-close";
    close.setAttribute("aria-label", "Fermer le message");
    close.textContent = "×";
    close.addEventListener("click", () => item.remove());
    item.appendChild(close);
    toastBox.appendChild(item);
    setTimeout(() => item.remove(), kind === "error" ? 9000 : 4000);
  }
  window.appToast = toast;

  function errorText(xhr) {
    if (!xhr) return "Une erreur est survenue.";
    try {
      const data = JSON.parse(xhr.responseText);
      if (typeof data.detail === "string") return data.detail;
    } catch (_error) { /* not JSON */ }
    if (xhr.status === 404) return "Élément introuvable (il a peut-être été supprimé).";
    if (xhr.status === 413) return "Fichier trop volumineux.";
    if (xhr.status >= 500) return "Erreur du serveur. Réessayez dans un instant.";
    return "L’action n’a pas pu être effectuée (" + xhr.status + ").";
  }

  // ------------------------------------------------------ loading feedback
  const bar = document.createElement("div");
  bar.className = "loading-bar";
  bar.setAttribute("aria-hidden", "true");
  document.body.appendChild(bar);
  let pending = 0;
  const setLoading = (delta) => {
    pending = Math.max(0, pending + delta);
    document.documentElement.classList.toggle("is-loading", pending > 0);
  };

  document.addEventListener("htmx:beforeRequest", (event) => {
    setLoading(1);
    const form = event.target.closest && event.target.closest("form");
    if (form) form.querySelectorAll('button[type="submit"], button:not([type])').forEach((button) => button.setAttribute("aria-busy", "true"));
  });
  document.addEventListener("htmx:afterRequest", (event) => {
    setLoading(-1);
    const form = event.target.closest && event.target.closest("form");
    if (form) form.querySelectorAll('[aria-busy="true"]').forEach((button) => button.removeAttribute("aria-busy"));
    if (event.detail.failed && event.detail.xhr && event.detail.xhr.status >= 400) {
      toast(errorText(event.detail.xhr), "error");
    }
  });
  document.addEventListener("htmx:sendError", () => {
    toast("Impossible de joindre le serveur. Vérifiez votre connexion.", "error");
  });
  // Classic (full page) submissions: show the button is working, avoid double clicks.
  document.addEventListener("submit", (event) => {
    if (event.defaultPrevented || event.target.hasAttribute("hx-post") || event.target.hasAttribute("hx-get")) return;
    const button = event.submitter;
    // A submission into another tab (formtarget="_blank") leaves this page as it is.
    const target = (button && button.getAttribute("formtarget")) || event.target.getAttribute("target");
    if (button && button.tagName === "BUTTON" && target !== "_blank") {
      setTimeout(() => button.setAttribute("aria-busy", "true"), 0);
      // A download leaves the page in place: the button is free again once the file has come.
      if (button.hasAttribute("data-download")) setTimeout(() => button.removeAttribute("aria-busy"), 4000);
    }
  });
  window.addEventListener("pageshow", () => {
    document.querySelectorAll('[aria-busy="true"]').forEach((element) => element.removeAttribute("aria-busy"));
  });

  // --------------------------------------------------------- forms helpers
  // Mark required fields with a star next to their label text.
  function markRequired(root) {
    root.querySelectorAll("label").forEach((label) => {
      if (label.dataset.reqDone) return;
      const control = label.control || label.querySelector("input, select, textarea");
      if (!control || !control.required || control.type === "checkbox" || control.type === "radio") return;
      label.dataset.reqDone = "1";
      const star = document.createElement("abbr");
      star.className = "req";
      star.title = "obligatoire";
      star.textContent = "*";
      const textNode = Array.from(label.childNodes).find((node) => node.nodeType === 3 && node.textContent.trim());
      if (textNode) textNode.after(star);
    });
  }
  markRequired(document);

  // Document lists keep their search: a form posted from a list carries the list's address in
  // « next » (the server only follows a documents or invoices list), and the preview's
  // « Retour aux documents » goes back to the list as it was.
  const LIST_PATH = /^\/(properties\/\d+\/(documents|invoices)|documents)$/;
  if (LIST_PATH.test(location.pathname)) {
    try { sessionStorage.setItem("doc-list", location.pathname + location.search); } catch (_) { /* private mode */ }
    document.addEventListener("submit", (event) => {
      const form = event.target;
      if (!(form instanceof HTMLFormElement) || form.method.toLowerCase() !== "post") return;
      if (!/^\/properties\/\d+\/(documents|folders)\//.test(new URL(form.action, location.href).pathname)) return;
      let input = form.querySelector('input[name="next"]');
      if (!input) {
        input = document.createElement("input");
        input.type = "hidden";
        input.name = "next";
        form.appendChild(input);
      }
      input.value = location.pathname + location.search;
    }, true);
  }
  document.querySelectorAll("a[data-doc-back]").forEach((link) => {
    let saved = "";
    try { saved = sessionStorage.getItem("doc-list") || ""; } catch (_) { return; }
    const path = saved.split("?")[0];
    const property = link.getAttribute("href").replace(/\/documents$/, "");
    if (path === "/documents" || path === property + "/documents" || path === property + "/invoices") link.href = saved;
  });

  // Filters that apply as soon as a value changes (no "Filtrer" click needed).
  document.addEventListener("change", (event) => {
    // event.target.form: a filter in a table header belongs to its form through form="…".
    const form = event.target.form && event.target.form.matches("[data-autosubmit]") ? event.target.form : null;
    if (form && event.target.matches("select, input[type=checkbox], input[type=radio], input[type=date], input[type=month]")) {
      form.requestSubmit ? form.requestSubmit() : form.submit();
    }
  });

  // Bulk selection. Rows are checkboxes named like the panel's data-bulk-for;
  // a header checkbox [data-select-all=name] selects the visible rows, and a
  // banner [data-select-all-banner=name] then offers the matching rows of the
  // other pages (added as hidden inputs marked data-select-extra).
  const rowBoxes = (name) => document.querySelectorAll('input[type=checkbox][name="' + name + '"]');
  const extraInputs = (name) => document.querySelectorAll('input[type=hidden][data-select-extra="' + name + '"]');
  function clearExtra(name) {
    extraInputs(name).forEach((input) => input.remove());
  }
  function refreshBulk() {
    document.querySelectorAll("[data-select-all]").forEach((master) => {
      const boxes = Array.from(rowBoxes(master.dataset.selectAll));
      const checked = boxes.filter((box) => box.checked).length;
      master.checked = boxes.length > 0 && checked === boxes.length;
      master.indeterminate = checked > 0 && checked < boxes.length;
      master.disabled = boxes.length === 0;
    });
    document.querySelectorAll("[data-select-all-banner]").forEach((banner) => {
      const name = banner.dataset.selectAllBanner;
      const boxes = Array.from(rowBoxes(name));
      const allPage = boxes.length > 0 && boxes.every((box) => box.checked);
      if (!allPage) clearExtra(name);
      const extended = extraInputs(name).length > 0;
      banner.hidden = !allPage;
      banner.querySelector("[data-banner-page]").hidden = extended;
      banner.querySelector("[data-select-matching]").hidden = extended;
      banner.querySelector("[data-banner-all]").hidden = !extended;
      banner.querySelector("[data-clear-selection]").hidden = !extended;
    });
    document.querySelectorAll("[data-bulk-for]").forEach((panel) => {
      const name = panel.dataset.bulkFor;
      const count = document.querySelectorAll('input[type=checkbox][name="' + name + '"]:checked').length
        + extraInputs(name).length;
      panel.classList.toggle("bulk-idle", count === 0);
      const counter = panel.querySelector("[data-bulk-count]");
      if (counter) counter.textContent = count ? count + " sélectionné" + (count > 1 ? "s" : "") : "";
    });
  }
  document.addEventListener("change", (event) => {
    const target = event.target;
    if (!target.matches || !target.matches("input[type=checkbox]")) return;
    if (target.dataset.selectAll) {
      rowBoxes(target.dataset.selectAll).forEach((box) => { box.checked = target.checked; });
    }
    refreshBulk();
  });
  document.addEventListener("click", (event) => {
    const banner = event.target.closest && event.target.closest("[data-select-all-banner]");
    if (!banner) return;
    const name = banner.dataset.selectAllBanner;
    if (event.target.closest("[data-select-matching]")) {
      clearExtra(name);
      (banner.dataset.extraIds || "").split(",").filter(Boolean).forEach((id) => {
        const input = document.createElement("input");
        input.type = "hidden";
        input.name = name;
        input.value = id;
        input.dataset.selectExtra = name;
        input.setAttribute("form", banner.dataset.form);
        banner.appendChild(input);
      });
    } else if (event.target.closest("[data-clear-selection]")) {
      clearExtra(name);
      rowBoxes(name).forEach((box) => { box.checked = false; });
    } else {
      return;
    }
    refreshBulk();
  });
  refreshBulk();

  document.addEventListener("htmx:afterSettle", (event) => {
    markRequired(event.target);
    refreshBulk();
  });

  // ------------------------------------------------ keep the reader's place
  // After an action, stay on the element being worked on: same panels open,
  // same position on screen, same focused field. HTMX swaps of a block marked
  // data-keep-place are handled directly; classic form posts that come back
  // to the same page carry the place through sessionStorage.
  const FOCUSABLE = "input:not([type=hidden]), select, textarea, button, a[href], summary";
  const PLACE_KEY = "app-place";
  function capturePlace(origin) {
    const chain = [];
    for (let node = origin; node && node !== document.body; node = node.parentElement) {
      if (node.id) chain.push({ id: node.id, top: node.getBoundingClientRect().top });
    }
    const open = {};
    document.querySelectorAll("main details[id]").forEach((panel) => { open[panel.id] = panel.open; });
    const active = document.activeElement;
    let focus = null;
    if (active && active !== document.body && active.closest("main")) {
      if (active.id) {
        focus = { id: active.id };
      } else {
        const holder = active.parentElement && active.parentElement.closest("[id]");
        if (holder) focus = { holder: holder.id, index: Array.from(holder.querySelectorAll(FOCUSABLE)).indexOf(active) };
      }
    }
    return { chain, open, focus, scrollY: window.scrollY };
  }
  function restorePlace(place, highlight) {
    Object.keys(place.open || {}).forEach((id) => {
      const panel = document.getElementById(id);
      if (panel && panel.tagName === "DETAILS") panel.open = place.open[id];
    });
    let anchor = null;
    for (const entry of place.chain || []) {
      const element = document.getElementById(entry.id);
      if (element) { anchor = { entry, element }; break; }
    }
    // "instant": the page uses smooth scrolling, which would animate the jump.
    const top = anchor ? window.scrollY + anchor.element.getBoundingClientRect().top - anchor.entry.top : place.scrollY || 0;
    window.scrollTo({ top, behavior: "instant" });
    const focus = place.focus;
    let target = null;
    if (focus && focus.id) {
      target = document.getElementById(focus.id);
    } else if (focus && focus.holder) {
      const holder = document.getElementById(focus.holder);
      target = holder && holder.querySelectorAll(FOCUSABLE)[focus.index];
    }
    if (target && typeof target.focus === "function") target.focus({ preventScroll: true });
    // A short highlight shows which row the action applied to.
    const row = highlight && anchor && anchor.element.closest("tr, li, .card, details");
    if (row) {
      row.classList.remove("place-flash");
      void row.offsetWidth;
      row.classList.add("place-flash");
      setTimeout(() => row.classList.remove("place-flash"), 1600);
    }
  }
  let pendingPlace = null;
  document.addEventListener("htmx:beforeSwap", (event) => {
    const target = event.detail.target;
    pendingPlace = null;
    if (!event.detail.shouldSwap || !target || !target.closest("[data-keep-place]")) return;
    // The focused field or button if it is in the block, else the form that sent the request.
    const active = document.activeElement;
    const sender = event.detail.requestConfig && event.detail.requestConfig.elt;
    pendingPlace = capturePlace(active && active !== target && target.contains(active) ? active : sender || target);
  });
  document.addEventListener("htmx:afterSwap", () => {
    if (!pendingPlace) return;
    const place = pendingPlace;
    pendingPlace = null;
    restorePlace(place, true);
  });
  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (event.defaultPrevented || form.hasAttribute("hx-post") || form.hasAttribute("data-no-keep-place")) return;
    if ((form.getAttribute("method") || "get").toLowerCase() !== "post" || form.target === "_blank") return;
    try {
      sessionStorage.setItem(PLACE_KEY, JSON.stringify({
        path: location.pathname, at: Date.now(), place: capturePlace(event.submitter || form),
      }));
    } catch (_error) { /* storage unavailable: the page simply starts at the top */ }
  });
  try {
    const saved = JSON.parse(sessionStorage.getItem(PLACE_KEY) || "null");
    sessionStorage.removeItem(PLACE_KEY);
    if (saved && saved.path === location.pathname && !location.hash && Date.now() - saved.at < 15000) {
      restorePlace(saved.place, true);
    }
  } catch (_error) { /* ignore a broken entry */ }

  // Success messages sent by the server with an HTMX answer (HX-Trigger: app-toast).
  document.body.addEventListener("app-toast", (event) => {
    const message = event.detail && (event.detail.value || event.detail.message);
    if (message) toast(message, "success");
  });

  // Rent revision (IRL): show the new rent while the indices are typed.
  document.addEventListener("input", (event) => {
    const form = event.target.closest && event.target.closest("form[data-irl-form]");
    if (!form) return;
    const preview = form.querySelector(".irl-preview");
    const rent = Number(form.dataset.rentCents) / 100;
    const read = (name) => parseFloat(String(form.elements[name].value).replace(",", "."));
    const oldIndex = read("irl_old");
    const newIndex = read("irl_new");
    const fmt = (value) => value.toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    if (oldIndex > 0 && newIndex > 0) {
      const next = Math.round(rent * 100 * newIndex / oldIndex) / 100;
      const change = ((newIndex / oldIndex - 1) * 100).toLocaleString("fr-FR", { maximumFractionDigits: 2 });
      preview.textContent = "Nouveau loyer : " + fmt(next) + " € hors charges (actuel " + fmt(rent) + " €, " + (newIndex >= oldIndex ? "+" : "") + change + " %).";
    } else {
      preview.textContent = "Loyer actuel : " + fmt(rent) + " € hors charges.";
    }
  });

  // Horizontal tab rows (areas of a property): bring the current tab into view.
  document.querySelectorAll(".property-tabs [aria-current=page]").forEach((tab) => {
    const row = tab.parentElement;
    if (row.scrollWidth > row.clientWidth) row.scrollLeft = tab.offsetLeft - (row.clientWidth - tab.offsetWidth) / 2;
  });

  // In-page section navigation: highlight the section currently on screen.
  const sectionNav = document.querySelector(".section-nav");
  if (sectionNav && "IntersectionObserver" in window) {
    const links = new Map();
    sectionNav.querySelectorAll('a[href^="#"]').forEach((link) => {
      const target = document.getElementById(link.getAttribute("href").slice(1));
      if (target) links.set(target, link);
    });
    const observer = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        links.forEach((link) => link.removeAttribute("aria-current"));
        links.get(entry.target).setAttribute("aria-current", "true");
      });
    }, { rootMargin: "-20% 0px -70% 0px" });
    links.forEach((_link, target) => observer.observe(target));
  }

  // Expenses: picking a known company fills its address when it is empty.
  const companyData = document.getElementById("company-addresses");
  if (companyData) {
    let addresses = {};
    try { addresses = JSON.parse(companyData.textContent || "{}"); } catch (_error) { addresses = {}; }
    const key = (value) => (value || "").trim().toLocaleLowerCase("fr");
    const known = new Map(Object.entries(addresses).map(([name, address]) => [key(name), address]));
    document.addEventListener("change", (event) => {
      const input = event.target;
      if (!input.matches || !input.matches("[data-company]")) return;
      const form = input.closest("form");
      const target = form && form.querySelector("[data-company-address]");
      const address = known.get(key(input.value));
      if (target && address && !target.value.trim()) target.value = address;
    });
  }
})();

// Mobile: the topbar search button opens the menu sheet with the search
// field focused; the "Plus" button opens it without popping the keyboard.
(() => {
  const sheet = document.getElementById("nav-sheet");
  if (!sheet) return;
  let focusSearch = false;
  document.addEventListener("click", (event) => {
    if (event.target.closest("[popovertarget='nav-sheet']")) {
      focusSearch = Boolean(event.target.closest("[data-focus-search]"));
    }
  });
  sheet.addEventListener("toggle", (event) => {
    if (event.newState === "open" && focusSearch) {
      sheet.querySelector("input[type='search']")?.focus();
    }
  });
})();

// Parts of a property's overview ([data-tabs] panels, shown by the links [data-tab-link] of the
// property's tab bar): without script every part shows, one after the other. With it, one part at a
// time; the part is kept in the address (#tab-key) and a link to an element of another part
// (#sec-history, #tenant-3…) opens that part first.
(() => {
  document.querySelectorAll("[data-tabs]").forEach((root) => {
    const panels = [...root.querySelectorAll(":scope > [data-panel]")];
    const keys = panels.map((panel) => panel.dataset.panel);
    const links = [...document.querySelectorAll("a[data-tab-link]")];
    const more = document.querySelector("[data-property-more]");
    const select = (index, { remember = true } = {}) => {
      panels.forEach((panel, i) => { panel.hidden = i !== index; });
      links.forEach((link) => {
        if (link.hasAttribute("data-tile")) return; // a tile of « Accueil », not the tab bar
        if (link.dataset.tabLink === keys[index]) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
      });
      if (more) {
        // A part listed under « Autres » names the menu while it is shown.
        const inMenu = links.find((link) => more.contains(link) && link.dataset.tabLink === keys[index]);
        const summary = more.querySelector("summary");
        summary.textContent = inMenu ? inMenu.textContent.trim() : "Autres";
        summary.toggleAttribute("aria-current", Boolean(inMenu));
        more.open = false;
      }
      if (remember) history.replaceState(null, "", index ? `#tab-${keys[index]}` : location.pathname + location.search);
    };
    const fromHash = () => {
      const id = decodeURIComponent(location.hash.slice(1));
      if (!id) return -1;
      if (id.startsWith("tab-")) return keys.indexOf(id.slice(4));
      const target = document.getElementById(id);
      return target ? panels.findIndex((panel) => panel.contains(target)) : -1;
    };
    root.classList.add("tabs-ready");
    const start = fromHash();
    select(Math.max(start, 0), { remember: false });
    if (start >= 0 && !location.hash.startsWith("#tab-")) {
      document.getElementById(decodeURIComponent(location.hash.slice(1)))?.scrollIntoView();
    } else if (start > 0) {
      window.scrollTo(0, 0);
    }
    links.forEach((link) => link.addEventListener("click", (event) => {
      const index = keys.indexOf(link.dataset.tabLink);
      if (index < 0 || event.ctrlKey || event.metaKey || event.shiftKey) return;
      event.preventDefault();
      select(index);
      if (link.hasAttribute("data-tile")) window.scrollTo(0, 0);
    }));
    window.addEventListener("hashchange", () => {
      const index = fromHash();
      if (index >= 0) select(index, { remember: false });
    });
    document.addEventListener("click", (event) => {
      const link = event.target.closest("a[href^='#']");
      if (!link || link.hasAttribute("data-tab-link")) return;
      const target = document.getElementById(decodeURIComponent(link.hash.slice(1)));
      const index = target ? panels.findIndex((panel) => panel.contains(target)) : -1;
      if (index >= 0 && panels[index].hidden) select(index, { remember: false });
    });
  });
})();

// Side panels (<dialog class="side-panel">): [data-dialog-open="id"] opens one as a modal drawer;
// the address keeps it (#id) so a form sent from it comes back to it; a click outside closes it.
(() => {
  const open = (dialog, remember = true) => {
    if (!dialog || dialog.open) return;
    dialog.showModal();
    if (remember) history.replaceState(null, "", `#${dialog.id}`);
  };
  document.addEventListener("click", (event) => {
    const trigger = event.target.closest("[data-dialog-open]");
    if (!trigger || event.ctrlKey || event.metaKey) return;
    const dialog = document.getElementById(trigger.dataset.dialogOpen);
    if (!(dialog instanceof HTMLDialogElement)) return;
    event.preventDefault();
    open(dialog);
  });
  document.querySelectorAll("dialog.side-panel").forEach((dialog) => {
    // Light dismiss where closedby="any" is not supported yet.
    dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
    dialog.addEventListener("close", () => {
      if (location.hash === `#${dialog.id}`) history.replaceState(null, "", location.pathname + location.search);
    });
  });
  const fromHash = document.getElementById(decodeURIComponent(location.hash.slice(1)));
  if (fromHash instanceof HTMLDialogElement && fromHash.classList.contains("side-panel")) open(fromHash, false);
})();

// Document suggestions in an edit form: « Appliquer » fills the field (saved with « Enregistrer »).
(() => {
  const fill = (button) => {
    const field = button.closest("form")?.elements[button.dataset.fill];
    if (!field) return;
    field.value = button.dataset.value;
    field.dispatchEvent(new Event("change", { bubbles: true }));
    button.replaceWith(Object.assign(document.createElement("span"), { className: "muted", textContent: "appliqué" }));
  };
  document.addEventListener("click", (event) => {
    const one = event.target.closest("[data-fill]");
    if (one) return fill(one);
    const all = event.target.closest("[data-fill-all]");
    if (all) {
      all.closest("[data-suggestions]").querySelectorAll("[data-fill]").forEach(fill);
      all.remove();
    }
  });
})();

// A file chosen for a piece ticks it; « none » unticks it (data-ticks names the checkbox).
document.addEventListener("change", (event) => {
  const select = event.target.closest("select[data-ticks]");
  const box = select && select.form?.elements[select.dataset.ticks];
  if (box) box.checked = select.value !== "";
});

// Agenda lists (partials/checklist.html): keep the « 2/9 » count in step with the boxes.
document.addEventListener("change", (event) => {
  const form = event.target.closest(".checklist-form");
  const count = form?.closest(".checklist-box")?.querySelector("[data-checklist-count]");
  if (!count) return;
  const boxes = form.querySelectorAll('input[name="done"]');
  count.textContent = `${[...boxes].filter((box) => box.checked).length}/${boxes.length}`;
});

// Tiles of « Accueil » (partials/app_tiles.html): « ? » opens the help popover, placed under the
// tile (above when there is no room); with a mouse, resting on a tile shows it too.
(() => {
  const place = (tip) => {
    const tile = tip.closest("[data-app-tile]");
    if (!tile) return;
    const box = tile.getBoundingClientRect();
    const width = tip.offsetWidth;
    const height = tip.offsetHeight;
    const left = Math.min(Math.max(8, box.left), window.innerWidth - width - 8);
    const below = box.bottom + 6;
    const top = below + height > window.innerHeight - 8 ? Math.max(8, box.top - height - 6) : below;
    tip.style.left = `${left}px`;
    tip.style.top = `${top}px`;
  };
  document.addEventListener("toggle", (event) => {
    if (event.target.classList?.contains("app-tile-tip") && event.newState === "open") place(event.target);
  }, true);
  let timer = null;
  document.addEventListener("pointerover", (event) => {
    if (event.pointerType !== "mouse") return;
    const tile = event.target.closest?.("[data-app-tile]");
    if (!tile || tile.contains(event.relatedTarget)) return;
    const tip = tile.querySelector(".app-tile-tip");
    clearTimeout(timer);
    timer = setTimeout(() => {
      document.querySelectorAll(".app-tile-tip:popover-open").forEach((open) => { if (open !== tip) open.hidePopover(); });
      if (tip && !tip.matches(":popover-open")) tip.showPopover?.();
    }, 450);
  });
  document.addEventListener("pointerout", (event) => {
    if (event.pointerType !== "mouse") return;
    const tile = event.target.closest?.("[data-app-tile]");
    if (!tile || tile.contains(event.relatedTarget)) return;
    clearTimeout(timer);
    const tip = tile.querySelector(".app-tile-tip");
    if (tip?.matches(":popover-open")) tip.hidePopover();
  });
  window.addEventListener("scroll", () => {
    document.querySelectorAll(".app-tile-tip:popover-open").forEach((tip) => tip.hidePopover());
  }, { passive: true });
})();

// « Avec ma signature »: each kind of signed document (data-signable="receipt", "lease"…) can
// be produced with or without the user's signature. A [data-sign-toggle] slot shows the box;
// the choice is remembered on the device per kind and sent as ?signature=0 (links, forms, HTMX
// requests). On a printable page ([data-sign-reload]) the page is shown again with the choice.
(() => {
  if (!document.body.hasAttribute("data-has-signature")) return;
  const key = (kind) => `signature:${kind}`;
  const wanted = (kind) => {
    try { return localStorage.getItem(key(kind)) !== "0"; } catch { return true; }
  };
  const withChoice = (url, on) => {
    const target = new URL(url, location.href);
    if (on) target.searchParams.delete("signature"); else target.searchParams.set("signature", "0");
    return target.origin === location.origin ? target.pathname + target.search + target.hash : target.href;
  };
  const apply = (root = document) => {
    root.querySelectorAll("a[data-signable]").forEach((link) => {
      link.setAttribute("href", withChoice(link.getAttribute("href"), wanted(link.dataset.signable)));
    });
    root.querySelectorAll("[data-sign-toggle]").forEach((slot) => {
      const kind = slot.dataset.signToggle;
      let box = slot.querySelector("input");
      if (!box) {
        const label = document.createElement("label");
        label.className = "sign-toggle-label";
        label.title = "Imprime « Lu et approuvé » et votre signature sur ce document";
        box = document.createElement("input");
        box.type = "checkbox";
        label.append(box, " Avec ma signature");
        slot.append(label);
      }
      box.checked = wanted(kind);
    });
  };
  // A printable page follows the choice remembered for its kind.
  const reload = document.querySelector("[data-sign-reload]");
  if (reload) {
    const on = wanted(reload.dataset.signToggle);
    const shown = new URLSearchParams(location.search).get("signature") !== "0";
    if (on !== shown) location.replace(withChoice(location.href, on));
  }
  document.addEventListener("change", (event) => {
    const slot = event.target.closest("[data-sign-toggle]");
    if (!slot) return;
    try { localStorage.setItem(key(slot.dataset.signToggle), event.target.checked ? "1" : "0"); } catch { /* private mode */ }
    apply();
    if (slot.hasAttribute("data-sign-reload")) location.replace(withChoice(location.href, event.target.checked));
  });
  document.addEventListener("submit", (event) => {
    const form = event.target;
    const kind = event.submitter?.dataset.signable || form.dataset.signable;
    if (!kind) return;
    const on = wanted(kind);
    const method = (event.submitter?.getAttribute("formmethod") || form.getAttribute("method") || "get").toLowerCase();
    if (method === "get") {
      let field = form.querySelector("input[name=signature]");
      if (!field) {
        field = Object.assign(document.createElement("input"), { type: "hidden", name: "signature" });
        form.append(field);
      }
      field.value = on ? "1" : "0";
    } else if (event.submitter?.hasAttribute("formaction")) {
      event.submitter.setAttribute("formaction", withChoice(event.submitter.getAttribute("formaction"), on));
    } else {
      form.setAttribute("action", withChoice(form.getAttribute("action") || location.href, on));
    }
  }, true);
  document.addEventListener("htmx:configRequest", (event) => {
    const element = event.detail.elt.closest?.("[data-signable]");
    if (element && !wanted(element.dataset.signable)) event.detail.path = withChoice(event.detail.path, false);
  });
  document.addEventListener("htmx:afterSettle", (event) => apply(event.target));
  apply();
})();
