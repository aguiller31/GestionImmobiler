// « Mise à jour »: once the service restarts, wait for it to go down and answer /health again,
// then reload the page.
(() => {
  let waiting = false;
  const wait = () => {
    if (waiting) return;
    waiting = true;
    const started = Date.now();
    let down = false;
    const poll = () => {
      fetch("/health", { cache: "no-store" })
        .then((response) => {
          if (!response.ok) throw new Error(String(response.status));
          // The old process may still answer for a moment: reload once it went away, or after 20 s.
          if (down || Date.now() - started > 20000) window.location.assign("/settings/updates?restarted=1");
          else setTimeout(poll, 1000);
        })
        .catch(() => {
          down = true;
          if (Date.now() - started < 180000) setTimeout(poll, 2000);
        });
    };
    setTimeout(poll, 1000);
  };
  const check = () => { if (document.querySelector("[data-restarting]")) wait(); };
  document.addEventListener("htmx:afterSwap", check);
  document.addEventListener("DOMContentLoaded", check);
})();
