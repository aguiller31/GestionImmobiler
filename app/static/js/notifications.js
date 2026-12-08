// « Notifications sur cet appareil » (Mes réglages): subscribe or unsubscribe this browser.

const box = document.querySelector("[data-push]");
const status = box && box.querySelector("[data-push-status]");
const toBytes = (text) => {
  const base64 = text.replace(/-/g, "+").replace(/_/g, "/");
  return Uint8Array.from(atob(base64 + "=".repeat((4 - (base64.length % 4)) % 4)), (c) => c.charCodeAt(0));
};

async function send(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    credentials: "same-origin",
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || data.detail || "Erreur du serveur.");
  return data;
}

async function refresh() {
  const registration = await navigator.serviceWorker.ready;
  const subscription = await registration.pushManager.getSubscription();
  box.querySelector("[data-push-on]").hidden = Boolean(subscription);
  box.querySelector("[data-push-off]").hidden = !subscription;
  box.querySelector("[data-push-test]").hidden = !subscription;
  status.textContent = subscription
    ? "Activées sur cet appareil."
    : Notification.permission === "denied"
      ? "Bloquées par le navigateur : autorisez les notifications pour ce site dans ses réglages."
      : "Désactivées sur cet appareil.";
}

async function turnOn() {
  if ((await Notification.requestPermission()) !== "granted") return refresh();
  const registration = await navigator.serviceWorker.ready;
  const subscription = await registration.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: toBytes(box.dataset.key),
  });
  await send("/settings/notifications/subscribe", subscription.toJSON());
}

async function turnOff() {
  const registration = await navigator.serviceWorker.ready;
  const subscription = await registration.pushManager.getSubscription();
  if (subscription) {
    await send("/settings/notifications/unsubscribe", { endpoint: subscription.endpoint });
    await subscription.unsubscribe();
  }
}

if (box) {
  if (!window.isSecureContext || !("serviceWorker" in navigator) || !("PushManager" in window)) {
    status.textContent = "Notifications indisponibles ici : il faut l’adresse en https (et, sur iPhone, l’application installée sur l’écran d’accueil).";
    for (const button of box.querySelectorAll("button")) button.hidden = true;
  } else {
    const run = (action) => async (event) => {
      event.target.disabled = true;
      try { await action(); } catch (error) { status.textContent = error.message || "Échec."; }
      event.target.disabled = false;
      await refresh().catch(() => {});
    };
    box.querySelector("[data-push-on]").addEventListener("click", run(turnOn));
    box.querySelector("[data-push-off]").addEventListener("click", run(turnOff));
    box.querySelector("[data-push-test]").addEventListener("click", run(async () => {
      const result = await send("/settings/notifications/test", {});
      status.textContent = result.message;
    }));
    refresh().catch(() => {});
  }
}
