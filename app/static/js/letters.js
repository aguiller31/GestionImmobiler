// Courriers: options shown only for some values of another option (data-show="reason=sale,reprise").
(() => {
  function update(form) {
    form.querySelectorAll("[data-show]").forEach((element) => {
      const [name, list] = element.dataset.show.split("=");
      const wanted = list.split(",");
      const current = [];
      form.querySelectorAll(`[name="${name}"]`).forEach((input) => {
        if (input.type === "radio") { if (input.checked) current.push(input.value); }
        else if (input.type === "checkbox") current.push(input.checked ? "1" : "");
        else current.push(input.value);
      });
      element.hidden = !current.some((value) => wanted.includes(value));
    });
  }
  document.addEventListener("change", (event) => {
    const form = event.target.closest && event.target.closest("form[data-letter-form]");
    if (form) update(form);
  });
  document.querySelectorAll("form[data-letter-form]").forEach(update);
})();
