(() => {
  const fileInput = document.querySelector("#photo-files");
  const dropZone = document.querySelector("#photo-drop-zone");
  const selectionCount = document.querySelector("#photo-selection-count");
  if (fileInput && dropZone && selectionCount) {
    const updateSelection = () => {
      const count = fileInput.files.length;
      selectionCount.textContent = count
        ? `${count} photo(s) sélectionnée(s). Le traitement sera fait une par une.`
        : "";
    };
    fileInput.addEventListener("change", updateSelection);
    for (const eventName of ["dragenter", "dragover"]) {
      dropZone.addEventListener(eventName, (event) => {
        event.preventDefault();
        dropZone.classList.add("drag-over");
      });
    }
    for (const eventName of ["dragleave", "drop"]) {
      dropZone.addEventListener(eventName, (event) => {
        event.preventDefault();
        dropZone.classList.remove("drag-over");
      });
    }
    dropZone.addEventListener("drop", (event) => {
      const files = Array.from(event.dataTransfer.files).filter((file) =>
        file.type.startsWith("image/"),
      );
      const transfer = new DataTransfer();
      for (const file of files) transfer.items.add(file);
      fileInput.files = transfer.files;
      updateSelection();
    });
  }

  const dialog = document.querySelector("#photo-viewer");
  if (!dialog) return;
  let photos = Array.from(document.querySelectorAll(".photo-open"));
  const image = dialog.querySelector(".photo-viewer-image");
  const room = dialog.querySelector("#viewer-room");
  const caption = dialog.querySelector("#viewer-caption");
  const date = dialog.querySelector(".photo-viewer-date");
  const editForm = dialog.querySelector(".photo-edit-form");
  const deleteForm = dialog.querySelector(".viewer-delete");
  const propertySelect = dialog.querySelector("#viewer-property");
  const initialProperty = propertySelect ? propertySelect.value : null;
  const download = dialog.querySelector(".photo-download");
  let currentIndex = 0;

  const showPhoto = (index) => {
    currentIndex = (index + photos.length) % photos.length;
    const photo = photos[currentIndex];
    image.src = photo.dataset.display;
    image.alt = photo.dataset.caption || "Photo du bien";
    if (room && caption) {
      if (![...room.options].some((option) => option.value === photo.dataset.room)) {
        const option = document.createElement("option");
        option.value = photo.dataset.room;
        option.textContent = photo.dataset.room;
        room.append(option);
      }
      room.value = photo.dataset.room;
      caption.value = photo.dataset.caption;
    }
    if (date) date.textContent = photo.dataset.taken
      ? `Prise le ${photo.dataset.taken}`
      : "Date de prise de vue non renseignée";
    // Explicit URLs: deriving them from location.pathname broke after an upload
    // (the page is then served from /photos/upload).
    if (editForm && photo.dataset.editUrl) editForm.action = photo.dataset.editUrl;
    if (deleteForm && photo.dataset.deleteUrl) deleteForm.action = photo.dataset.deleteUrl;
    if (propertySelect) propertySelect.value = initialProperty;
    if (download) download.href = photo.dataset.download;
  };

  document.addEventListener("click", (event) => {
    const photo = event.target.closest(".photo-open");
    if (!photo) return;
    photos = Array.from(document.querySelectorAll(".photo-open"));
    currentIndex = photos.indexOf(photo);
    showPhoto(currentIndex);
    dialog.showModal();
  });
  dialog.querySelector(".photo-viewer-close").addEventListener("click", () => dialog.close());
  dialog.querySelector(".photo-previous").addEventListener("click", () => showPhoto(currentIndex - 1));
  dialog.querySelector(".photo-next").addEventListener("click", () => showPhoto(currentIndex + 1));
  dialog.addEventListener("keydown", (event) => {
    if (event.key === "ArrowLeft") showPhoto(currentIndex - 1);
    if (event.key === "ArrowRight") showPhoto(currentIndex + 1);
  });
  document.addEventListener("submit", (event) => {
    if (event.target.matches(".photo-delete-form") && !confirm("Supprimer cette photo ?")) {
      event.preventDefault();
    }
  });
})();
