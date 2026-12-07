// Progressive Web App glue: service worker registration and updates, install
// button (with an iOS hint), offline banners, app badge, file handling.
// Loaded as a module on every page.

const toast = document.querySelector("[data-pwa-toast]");
const toastText = toast && toast.querySelector("[data-pwa-toast-text]");
const toastAction = toast && toast.querySelector("[data-pwa-toast-action]");
const isStandalone = () =>
  matchMedia("(display-mode: standalone), (display-mode: window-controls-overlay), (display-mode: minimal-ui)").matches
  || navigator.standalone === true;

function showToast(text, actionLabel, onAction) {
  if (!toast) return;
  toastText.textContent = text;
  toastAction.hidden = !actionLabel;
  toastAction.disabled = false;
  if (actionLabel) {
    toastAction.textContent = actionLabel;
    toastAction.onclick = onAction;
  }
  toast.hidden = false;
}
if (toast) toast.querySelector("[data-pwa-toast-close]").addEventListener("click", () => { toast.hidden = true; });

// ------------------------------------------------------------ service worker

async function registerWorker() {
  if (!("serviceWorker" in navigator) || !window.isSecureContext) return null;
  const registration = await navigator.serviceWorker.register("/sw.js", { scope: "/", updateViaCache: "none" });
  const userId = document.body.dataset.userId || "";
  const tell = (worker) => worker && worker.postMessage({ type: "SET_USER", userId });
  tell(navigator.serviceWorker.controller || registration.active);

  const offerUpdate = () => {
    showToast("Une nouvelle version de l’application est disponible.", "Mettre à jour", async () => {
      toastAction.disabled = true;
      toastAction.textContent = "Mise à jour…";
      // The worker waiting now, not the one seen when the message appeared: a newer
      // version may have replaced it since.
      let waiting = registration.waiting;
      if (!waiting) {
        await registration.update().catch(() => {});
        waiting = registration.waiting || registration.installing;
      }
      if (waiting) waiting.postMessage({ type: "SKIP_WAITING" });
      // The page reloads when the new version takes over; reload anyway if that does not
      // happen quickly (no waiting worker, another tab holding the old one…).
      setTimeout(() => location.reload(), waiting ? 4000 : 0);
    });
  };
  if (registration.waiting && navigator.serviceWorker.controller) offerUpdate();
  registration.addEventListener("updatefound", () => {
    const worker = registration.installing;
    worker && worker.addEventListener("statechange", () => {
      if (worker.state === "installed" && navigator.serviceWorker.controller) offerUpdate();
    });
  });
  // A new version took over: reload to use it. Not on the first visit, when the very
  // first worker takes control of a page that is already up to date.
  let reloading = !navigator.serviceWorker.controller;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (reloading) { reloading = false; return; }
    reloading = true;
    location.reload();
  });
  // Installed apps stay open for days: look for updates when coming back.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") registration.update().catch(() => {});
  });
  return registration;
}

// Switching user: drop the pages kept offline for the previous one.
document.addEventListener("submit", (event) => {
  if (event.target.matches && event.target.matches(".user-selector") && navigator.serviceWorker?.controller) {
    navigator.serviceWorker.controller.postMessage({ type: "CLEAR_PAGES" });
  }
}, true);

// ------------------------------------------------------------ offline state

const offlineCopy = document.body.dataset.offlineCopy;
if (offlineCopy !== undefined) {
  const saved = offlineCopy ? new Date(offlineCopy) : null;
  const when = saved && !Number.isNaN(saved.valueOf())
    ? ` du ${saved.toLocaleDateString("fr-FR")} à ${saved.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" })}` : "";
  document.body.classList.add("is-offline-copy");
  showToast(`Hors connexion : vous consultez la copie enregistrée${when}. Les modifications ne sont pas possibles.`);
}
function connectionChanged() {
  document.documentElement.classList.toggle("is-offline", !navigator.onLine);
  if (!navigator.onLine) showToast("Connexion perdue : les pages déjà consultées restent lisibles.");
  else if (toast && !toast.hidden && offlineCopy === undefined) toast.hidden = true;
}
addEventListener("online", connectionChanged);
addEventListener("offline", connectionChanged);
if (!navigator.onLine) connectionChanged();

// ------------------------------------------------------------ install

const installButtons = document.querySelectorAll("[data-pwa-install]");
let deferredPrompt = null;
addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  deferredPrompt = event;
  installButtons.forEach((button) => { button.hidden = false; });
});
addEventListener("appinstalled", () => {
  deferredPrompt = null;
  installButtons.forEach((button) => { button.hidden = true; });
  showToast("Application installée : retrouvez-la sur votre écran d’accueil ou votre bureau.");
});
const isIos = /iphone|ipad|ipod/i.test(navigator.userAgent)
  || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
if (isIos && !isStandalone()) installButtons.forEach((button) => { button.hidden = false; });
installButtons.forEach((button) => button.addEventListener("click", async () => {
  if (deferredPrompt) {
    deferredPrompt.prompt();
    await deferredPrompt.userChoice;
    deferredPrompt = null;
    return;
  }
  if (isIos) {
    showToast("Sur iPhone ou iPad : touchez le bouton Partager (carré avec une flèche), puis « Sur l’écran d’accueil ».");
  }
}));

// ------------------------------------------------------------ app badge

async function refreshBadge() {
  if (!("setAppBadge" in navigator) || !isStandalone() || !document.body.dataset.userId) return;
  const last = Number(sessionStorage.getItem("pwa-badge-at") || 0);
  if (Date.now() - last < 10 * 60 * 1000) return;
  sessionStorage.setItem("pwa-badge-at", String(Date.now()));
  try {
    const response = await fetch("/pwa/badge", { credentials: "same-origin" });
    if (!response.ok) return;
    const { count } = await response.json();
    if (count > 0) await navigator.setAppBadge(count);
    else await navigator.clearAppBadge();
  } catch (_error) { /* offline: keep the previous badge */ }
}

// ------------------------------------------------------------ diagnostic (/status)

async function showStatus(registration) {
  const target = document.querySelector("[data-pwa-status]");
  if (!target) return;
  if (!window.isSecureContext) {
    target.textContent = "Non : la page n’est pas ouverte en HTTPS (ou le certificat n’est pas reconnu par cet appareil). "
      + "L’application fonctionne, mais sans installation ni mode hors connexion.";
  } else if (!("serviceWorker" in navigator)) {
    target.textContent = "Non : ce navigateur ne gère pas les applications installables.";
  } else if (!registration) {
    target.textContent = "Non : le service hors connexion n’a pas pu démarrer (certificat HTTPS non reconnu sur cet appareil ?).";
  } else if (isStandalone()) {
    target.textContent = "Oui, et elle est installée sur cet appareil. Mode hors connexion actif.";
  } else {
    target.textContent = "Oui. Mode hors connexion actif. Pour l’installer : menu Plus → Installer l’application "
      + "(sur iPhone : Partager → Sur l’écran d’accueil).";
  }
}

// ------------------------------------------------------------ start

registerWorker().catch(() => null).then(showStatus);
refreshBadge();
if (navigator.storage && navigator.storage.persist && isStandalone()) navigator.storage.persist().catch(() => {});
