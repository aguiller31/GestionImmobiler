document.addEventListener("input", (event) => {
  const input = event.target;
  if (!(input instanceof HTMLInputElement) || !input.dataset.contactAutocomplete) return;
  const datalist = document.getElementById(input.dataset.contactAutocomplete);
  const idField = input.form?.querySelector("[data-contact-id-field]");
  if (!datalist || !idField) return;
  const option = Array.from(datalist.options).find((item) => item.value === input.value);
  idField.value = option?.dataset.contactId ?? "";
});
