document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-counter]").forEach((field) => {
    const output = document.querySelector(`[data-for="${field.name}"]`);
    const update = () => {
      if (output) output.textContent = `${field.value.length}/${field.dataset.counter} caractères`;
    };
    field.addEventListener("input", update);
    update();
  });

  const photoList = document.querySelector("#selected-listing-photos");
  const picker = document.querySelector("#listing-photo-picker");
  const warning = document.querySelector("#listing-photo-limit-warning");
  const refreshPhotoLinks = () => {
    if (!photoList) return;
    photoList.querySelectorAll(".listing-photo-row").forEach((row, index, rows) => {
      row.querySelector("[data-photo-up]").disabled = index === 0;
      row.querySelector("[data-photo-down]").disabled = index === rows.length - 1;
    });
    const limit = Number(warning?.dataset.limit || 0);
    if (warning && limit) warning.hidden = photoList.children.length <= limit;
  };
  if (photoList && picker) {
    photoList.addEventListener("click", (event) => {
      const row = event.target.closest(".listing-photo-row");
      if (!row) return;
      if (event.target.closest("[data-photo-remove]")) {
        const option = picker.querySelector(`option[value="${row.dataset.photoId}"]`);
        if (option) option.disabled = false;
        row.remove();
      } else if (event.target.closest("[data-photo-up]") && row.previousElementSibling) {
        photoList.insertBefore(row, row.previousElementSibling);
      } else if (event.target.closest("[data-photo-down]") && row.nextElementSibling) {
        photoList.insertBefore(row.nextElementSibling, row);
      }
      refreshPhotoLinks();
    });
    picker.addEventListener("change", () => {
      const option = picker.selectedOptions[0];
      if (!option || !option.value) return;
      const row = document.createElement("div");
      row.className = "listing-photo-row";
      row.dataset.photoId = option.value;
      row.innerHTML = `<input type="hidden" name="photo_ids"><span></span><button type="button" class="secondary compact" data-photo-up>↑</button><button type="button" class="secondary compact" data-photo-down>↓</button><button type="button" class="secondary compact" data-photo-remove>Retirer</button>`;
      row.querySelector("input").value = option.value;
      row.querySelector("span").textContent = option.textContent;
      const image = document.createElement("img");
      image.alt = "";
      image.src = `/properties/${photoList.dataset.propertyId}/photos/${option.value}/thumbnail`;
      row.prepend(image);
      photoList.append(row);
      option.disabled = true;
      picker.value = "";
      refreshPhotoLinks();
    });
    refreshPhotoLinks();
  }

  document.querySelectorAll("[data-copy-target]").forEach((button) => {
    button.addEventListener("click", async () => {
      const target = document.getElementById(button.dataset.copyTarget);
      if (!target) return;
      const value = "value" in target ? target.value : target.textContent.trim();
      try {
        await navigator.clipboard.writeText(value);
      } catch {
        const fallback = document.createElement("textarea");
        fallback.value = value;
        fallback.setAttribute("readonly", "");
        document.body.append(fallback);
        fallback.select();
        document.execCommand("copy");
        fallback.remove();
      }
      const oldText = button.textContent;
      button.textContent = "Copié";
      window.setTimeout(() => { button.textContent = oldText; }, 1200);
    });
  });
});
