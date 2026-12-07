// Passkeys: buttons with data-passkey-login or data-passkey-add (login and security pages).

const toBytes = (text) => {
  const base64 = text.replace(/-/g, "+").replace(/_/g, "/");
  return Uint8Array.from(atob(base64 + "=".repeat((4 - (base64.length % 4)) % 4)), (c) => c.charCodeAt(0));
};
const toText = (buffer) =>
  btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

async function post(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: "same-origin",
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || data.detail || "Erreur du serveur.");
  return data;
}

function show(button, message) {
  const output = document.querySelector(button.dataset.output || "[data-passkey-message]");
  if (output) {
    output.textContent = message;
    output.hidden = !message;
  }
}

function explain(error) {
  if (error && error.name === "NotAllowedError") return "Opération annulée ou délai dépassé.";
  if (error && error.name === "InvalidStateError") return "Cette clé d’accès est déjà enregistrée sur cet appareil.";
  return (error && error.message) || "La clé d’accès n’a pas fonctionné.";
}

async function signIn(button) {
  const options = await post("/login/passkey/options");
  const credential = await navigator.credentials.get({
    publicKey: { ...options, challenge: toBytes(options.challenge) },
  });
  const result = await post("/login/passkey", {
    id: credential.id,
    clientDataJSON: toText(credential.response.clientDataJSON),
    authenticatorData: toText(credential.response.authenticatorData),
    signature: toText(credential.response.signature),
    next: button.dataset.next || "/",
  });
  location.assign(result.redirect);
}

async function add(button) {
  const options = await post("/settings/security/passkeys/options");
  const credential = await navigator.credentials.create({
    publicKey: {
      ...options,
      challenge: toBytes(options.challenge),
      user: { ...options.user, id: toBytes(options.user.id) },
      excludeCredentials: options.excludeCredentials.map((item) => ({ ...item, id: toBytes(item.id) })),
    },
  });
  const nameField = document.querySelector("#passkey-name");
  const result = await post("/settings/security/passkeys", {
    clientDataJSON: toText(credential.response.clientDataJSON),
    attestationObject: toText(credential.response.attestationObject),
    name: nameField ? nameField.value : "",
  });
  location.assign(result.redirect);
}

const supported = window.isSecureContext && "PublicKeyCredential" in window;
for (const button of document.querySelectorAll("[data-passkey-login], [data-passkey-add]")) {
  if (!supported) {
    button.disabled = true;
    show(button, "Les clés d’accès demandent une adresse en https (voir le README).");
    continue;
  }
  button.addEventListener("click", async () => {
    button.disabled = true;
    show(button, "");
    try {
      await ("passkeyLogin" in button.dataset ? signIn(button) : add(button));
    } catch (error) {
      show(button, explain(error));
      button.disabled = false;
    }
  });
}
