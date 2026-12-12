// « Mes modèles »: insert a variable where the cursor is, start the own message from the
// application's text.
(() => {
  let last = null;
  document.addEventListener("focusin", (event) => {
    if (event.target.matches && event.target.matches("[data-tpl-text]")) last = event.target;
  });

  function insert(field, text) {
    const start = field.selectionStart ?? field.value.length;
    const end = field.selectionEnd ?? start;
    field.value = field.value.slice(0, start) + text + field.value.slice(end);
    // Inside « {si }…», put the cursor where the condition is typed.
    const caret = text.startsWith("{si }") ? start + 4 : start + text.length;
    field.focus();
    field.setSelectionRange(caret, caret);
    field.dispatchEvent(new Event("input", { bubbles: true }));
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest && event.target.closest("[data-insert], [data-tpl-starter]");
    if (!button) return;
    const form = button.closest("form[data-tpl-form]");
    if (!form) return;
    event.preventDefault();
    const body = form.querySelector("[data-tpl-body]");
    if (button.dataset.tplStarter !== undefined) {
      if (body.value.trim() && !confirm("Remplacer votre message par le texte de l’application ?")) return;
      body.value = button.dataset.tplStarter;
      const on = form.querySelector('[name="text_on"]');
      if (on) on.checked = true;
      body.focus();
      return;
    }
    const field = last && form.contains(last) ? last : body;
    insert(field, button.dataset.insert);
  });
})();
