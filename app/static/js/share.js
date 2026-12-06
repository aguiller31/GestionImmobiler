// /share page: files come from the Web Share Target (kept by the service
// worker in the "share-target" cache), from the File Handling API
// (launchQueue, "Open with" on desktop), from drag and drop or the picker.

const form = document.getElementById("share-form");
const input = form.querySelector("[data-share-input]");
const list = form.querySelector("[data-share-list]");
const summary = form.querySelector("[data-share-summary]");
const submit = form.querySelector("[data-share-submit]");
const errorBox = form.querySelector("[data-share-error]");
const propertySelect = form.querySelector("[data-share-property]");
const folderSelect = form.querySelector("[data-share-folder]");
const drop = form.querySelector("[data-share-drop]");
const folders = JSON.parse(document.getElementById("share-folders").textContent || "{}");
const maxFiles = Number(form.dataset.maxFiles || 20);
const maxBytes = Number(form.dataset.maxSizeMb || 100) * 1024 * 1024;
let files = [];

const sizeLabel = (bytes) => bytes >= 1024 * 1024
  ? `${(bytes / 1024 / 1024).toFixed(1).replace(".", ",")} Mo` : `${Math.max(1, Math.round(bytes / 1024))} Ko`;

function render() {
  list.replaceChildren(...files.map((file, index) => {
    const item = document.createElement("li");
    const name = document.createElement("span");
    name.textContent = `${file.name} · ${sizeLabel(file.size)}`;
    if (file.size > maxBytes) name.classList.add("late");
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "compact secondary outline";
    remove.textContent = "Retirer";
    remove.setAttribute("aria-label", `Retirer ${file.name}`);
    remove.addEventListener("click", () => { files.splice(index, 1); render(); });
    item.append(name, remove);
    return item;
  }));
  summary.textContent = files.length
    ? `${files.length} fichier${files.length > 1 ? "s" : ""} à ranger` : "Aucun fichier choisi";
  submit.disabled = files.length === 0;
}

function addFiles(newFiles) {
  for (const file of newFiles) {
    if (files.length >= maxFiles) break;
    if (!files.some((known) => known.name === file.name && known.size === file.size)) files.push(file);
  }
  render();
}

function fillFolders() {
  const choices = folders[propertySelect.value] || [];
  const options = [new Option("À classer", "")];
  for (const folder of choices) options.push(new Option(folder.path, String(folder.id)));
  folderSelect.replaceChildren(...options);
  folderSelect.disabled = !propertySelect.value;
  localStorage.setItem("share-property", propertySelect.value);
}

function showError(text) {
  errorBox.textContent = text;
  errorBox.hidden = !text;
}

// Remember the last property used.
const lastProperty = localStorage.getItem("share-property");
if (lastProperty && [...propertySelect.options].some((option) => option.value === lastProperty)) {
  propertySelect.value = lastProperty;
}
propertySelect.addEventListener("change", fillFolders);
fillFolders();

input.addEventListener("change", () => { addFiles(input.files); input.value = ""; });
drop.addEventListener("dragover", (event) => { event.preventDefault(); drop.classList.add("is-over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("is-over"));
drop.addEventListener("drop", (event) => {
  event.preventDefault();
  drop.classList.remove("is-over");
  addFiles(event.dataTransfer.files);
});

// Files shared from another app (kept by the service worker).
const params = new URLSearchParams(location.search);
if (params.has("shared") && "caches" in window) {
  const cache = await caches.open("share-target");
  const received = [];
  for (const request of await cache.keys()) {
    const response = await cache.match(request);
    const blob = await response.blob();
    const name = decodeURIComponent(response.headers.get("x-file-name") || "fichier");
    const lastModified = Number(response.headers.get("x-file-modified")) || Date.now();
    received.push(new File([blob], name, { type: blob.type, lastModified }));
  }
  await caches.delete("share-target");
  addFiles(received);
  const note = params.get("note");
  const noteBox = form.querySelector("[data-share-note]");
  if (note) { noteBox.textContent = `Partagé : ${note}`; noteBox.hidden = false; }
  if (!received.length) showError("Aucun fichier n’a été reçu : seuls les fichiers (PDF, images, documents) peuvent être rangés.");
  history.replaceState(null, "", "/share");
}

// Files opened with the app (desktop "Open with").
if ("launchQueue" in window) {
  window.launchQueue.setConsumer(async (launchParams) => {
    if (!launchParams.files || !launchParams.files.length) return;
    addFiles(await Promise.all(launchParams.files.map((handle) => handle.getFile())));
  });
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  if (!propertySelect.value) { showError("Choisissez le bien."); propertySelect.focus(); return; }
  const tooBig = files.filter((file) => file.size > maxBytes);
  if (tooBig.length) { showError(`Trop volumineux : ${tooBig.map((file) => file.name).join(", ")}.`); return; }
  const data = new FormData();
  data.set("property_id", propertySelect.value);
  data.set("folder_id", folderSelect.value);
  for (const file of files) data.append("files", file, file.name);
  submit.disabled = true;
  submit.setAttribute("aria-busy", "true");
  try {
    const response = await fetch("/share/upload", { method: "POST", body: data, credentials: "same-origin" });
    const result = await response.json().catch(() => ({ ok: false, errors: ["Réponse inattendue du serveur."] }));
    if (result.added > 0 && result.ok) { location.href = result.redirect; return; }
    showError((result.errors || []).join(" ") || "L’envoi a échoué.");
    if (result.added > 0) {
      showError(`${result.added} fichier(s) rangé(s). ${(result.errors || []).join(" ")}`);
      files = [];
      render();
    }
  } catch (_error) {
    showError("Pas de connexion au serveur : les fichiers n’ont pas été envoyés. Réessayez quand la connexion sera revenue.");
  } finally {
    submit.removeAttribute("aria-busy");
    submit.disabled = files.length === 0;
  }
});

render();
