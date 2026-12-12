/* Demo mode only: the guided tour bar.
   The tour page (/demo) holds the steps; starting the tour keeps them in localStorage, then every
   page shows where the visitor is, what to look at, and the previous / next steps. */
(function () {
  "use strict";
  var KEY = "demoTour";

  function load() {
    try {
      var tour = JSON.parse(localStorage.getItem(KEY) || "null");
      return tour && Array.isArray(tour.steps) && tour.steps.length ? tour : null;
    } catch (e) {
      return null;
    }
  }

  function save(tour) {
    try {
      if (tour) localStorage.setItem(KEY, JSON.stringify(tour));
      else localStorage.removeItem(KEY);
    } catch (e) { /* private browsing: the tour simply does not follow */ }
  }

  function here(href) {
    var url = new URL(href, location.origin);
    return url.pathname === location.pathname && (!url.search || url.search === location.search);
  }

  function start(steps, index) {
    save({ steps: steps, index: index });
    location.assign(steps[index].href);
  }

  function bindStartButtons() {
    var data = document.getElementById("demo-steps");
    if (!data) return;
    var steps = JSON.parse(data.textContent);
    document.querySelectorAll("[data-demo-start]").forEach(function (button) {
      button.addEventListener("click", function (event) {
        event.preventDefault();
        start(steps, Number(button.getAttribute("data-demo-start")) || 0);
      });
    });
  }

  function show(tour) {
    var bar = document.querySelector("[data-demo-tour]");
    if (!bar || location.pathname === "/demo") return;
    var saved = tour.steps[tour.index] ? tour.index : -1;
    // A page can be several steps (the overview of a property): the step the visitor came for wins.
    var index = saved >= 0 && here(tour.steps[saved].href) ? saved
      : tour.steps.findIndex(function (step) { return here(step.href); });
    var onStep = index >= 0;
    if (!onStep) index = Math.min(Math.max(tour.index || 0, 0), tour.steps.length - 1);
    else if (index !== tour.index) save({ steps: tour.steps, index: index });
    var step = tour.steps[index];
    var total = tour.steps.length;
    bar.querySelector("[data-demo-count]").textContent = "Étape " + (index + 1) + " sur " + total;
    bar.querySelector("[data-demo-title]").textContent = step.title;
    bar.querySelector("[data-demo-text]").textContent = onStep ? step.text
      : "Vous avez quitté le parcours : continuez à explorer, ou revenez à cette étape.";
    var prev = bar.querySelector("[data-demo-prev]");
    var next = bar.querySelector("[data-demo-next]");
    if (!onStep) {
      prev.hidden = true;
      next.textContent = "Revenir à l’étape";
      next.href = step.href;
    } else {
      prev.hidden = index === 0;
      if (index > 0) prev.href = tour.steps[index - 1].href;
      var last = index === total - 1;
      next.textContent = last ? "Terminer la visite" : "Suivant";
      next.href = last ? "/demo?fin=1" : tour.steps[index + 1].href;
      prev.addEventListener("click", function () { save({ steps: tour.steps, index: index - 1 }); });
      next.addEventListener("click", function () {
        save(last ? null : { steps: tour.steps, index: index + 1 });
      });
    }
    bar.querySelector("[data-demo-stop]").addEventListener("click", function () {
      save(null);
      bar.hidden = true;
    });
    bar.hidden = false;
  }

  function init() {
    bindStartButtons();
    var tour = load();
    if (tour) show(tour);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
