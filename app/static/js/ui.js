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
    if (button && button.tagName === "BUTTON") {
      setTimeout(() => button.setAttribute("aria-busy", "true"), 0);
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

  // Filters that apply as soon as a value changes (no "Filtrer" click needed).
  document.addEventListener("change", (event) => {
    const form = event.target.closest && event.target.closest("form[data-autosubmit]");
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
