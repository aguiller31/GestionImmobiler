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
})();
