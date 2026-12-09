// Searchable picker: a <select data-searchable> becomes a text field that filters its options as
// you type (accents and case ignored), with the keyboard (↑ ↓ Entrée Échap) or the mouse. The
// <select> stays in the form and holds the value, so forms and servers are unchanged. With
// data-search-url, the choices come from the server (?q=…), for lists too long to send whole.
(() => {
  const fold = (text) => (text || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  const LIMIT = 60;
  let counter = 0;

  function enhance(select) {
    if (select.dataset.pickerReady || select.multiple) return;
    select.dataset.pickerReady = "1";
    const id = `picker-${++counter}`;
    const wrap = document.createElement("div");
    wrap.className = "picker";
    const input = document.createElement("input");
    input.type = "text";
    input.autocomplete = "off";
    input.spellcheck = false;
    input.className = "picker-input";
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-expanded", "false");
    input.setAttribute("aria-controls", `${id}-list`);
    input.placeholder = select.dataset.placeholder || "Rechercher…";
    input.disabled = select.disabled;  // « required » stays on the <select>, which the browser checks
    const label = select.getAttribute("aria-label");
    if (label) input.setAttribute("aria-label", label);
    if (select.id) {  // a <label for> keeps pointing at what the user types in
      input.id = select.id;
      select.id = `${select.id}-native`;
    }
    const list = document.createElement("ul");
    list.className = "picker-list";
    list.id = `${id}-list`;
    list.setAttribute("role", "listbox");
    list.hidden = true;
    select.before(wrap);
    wrap.append(input, list, select);
    select.tabIndex = -1;
    select.setAttribute("aria-hidden", "true");
    select.classList.add("picker-native");

    const remote = select.dataset.searchUrl;
    let items = [];
    let active = -1;
    let timer = null;

    // A required field offers no « none » line: choosing it would only fail the form.
    const offersNone = () => !select.required && select.querySelector('option[value=""]');
    const firstMatch = (query) => (query && items[0]?.value === "" && items.length > 1 ? 1 : 0);
    const current = () => select.options[select.selectedIndex];
    const show = () => {
      const option = current();
      input.value = option && option.value !== "" ? option.text.trim() : "";
    };
    const local = (query) => {
      const words = fold(query).split(/\s+/).filter(Boolean);
      const found = [];
      for (const option of select.options) {
        if (option.disabled && option.value !== "") continue;
        const text = `${option.text} ${option.dataset.hint || ""}`;
        if (option.value === "" && !offersNone()) continue;
        if (option.value === "" || words.every((word) => fold(text).includes(word))) {
          found.push({ value: option.value, label: option.text.trim(), hint: option.dataset.hint || "" });
          if (found.length > LIMIT) break;
        }
      }
      return found;
    };
    const render = () => {
      list.replaceChildren();
      if (!items.length) {
        const none = document.createElement("li");
        none.className = "picker-empty";
        none.textContent = "Aucun résultat";
        list.append(none);
      }
      items.forEach((item, index) => {
        const li = document.createElement("li");
        li.id = `${id}-${index}`;
        li.setAttribute("role", "option");
        li.dataset.index = index;
        li.textContent = item.label || "—";
        if (item.value === "") li.classList.add("picker-none");
        if (item.hint) {
          const small = document.createElement("small");
          small.textContent = item.hint;
          li.append(small);
        }
        li.setAttribute("aria-selected", index === active ? "true" : "false");
        list.append(li);
      });
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
      if (active >= 0) {
        input.setAttribute("aria-activedescendant", `${id}-${active}`);
        list.children[active]?.scrollIntoView({ block: "nearest" });
      } else {
        input.removeAttribute("aria-activedescendant");
      }
    };
    const close = () => {
      list.hidden = true;
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
      active = -1;
    };
    const search = (query) => {
      if (!remote) {
        items = local(query);
        active = firstMatch(query);  // the first match, not « none »
        return render();
      }
      clearTimeout(timer);
      timer = setTimeout(async () => {
        try {
          const url = new URL(remote, location.href);
          url.searchParams.set("q", query);
          const response = await fetch(url, { headers: { Accept: "application/json" } });
          const found = response.ok ? await response.json() : [];
          const none = offersNone();
          items = (none ? [{ value: "", label: none.text.trim(), hint: "" }] : []).concat(found);
          active = firstMatch(query);
          render();
        } catch {
          items = [];
          render();
        }
      }, 180);
    };
    const choose = (item) => {
      if (!item) return;
      let option = [...select.options].find((each) => each.value === String(item.value));
      if (!option) {
        option = new Option(item.label, item.value);
        select.add(option);
      }
      select.value = option.value;
      select.dispatchEvent(new Event("change", { bubbles: true }));
      show();
      close();
    };

    input.addEventListener("focus", () => { input.select(); search(""); });
    input.addEventListener("input", () => search(input.value));
    input.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (list.hidden) return search(input.value);
        const step = event.key === "ArrowDown" ? 1 : -1;
        active = Math.max(0, Math.min(items.length - 1, active + step));
        render();
      } else if (event.key === "Enter") {
        if (!list.hidden && items[active]) {
          event.preventDefault();
          choose(items[active]);
        }
      } else if (event.key === "Escape") {
        if (!list.hidden) {
          event.preventDefault();
          show();
          close();
        }
      }
    });
    input.addEventListener("blur", () => setTimeout(() => { show(); close(); }, 150));
    list.addEventListener("mousedown", (event) => {
      const li = event.target.closest("li[role=option]");
      if (!li) return;
      event.preventDefault();  // keep the focus in the field
      choose(items[Number(li.dataset.index)]);
    });
    select.addEventListener("change", show);
    show();
  }

  const scan = (root) => root.querySelectorAll?.("select[data-searchable]").forEach(enhance);
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => scan(document));
  } else {
    scan(document);
  }
  document.addEventListener("htmx:load", (event) => scan(event.detail.elt));
})();
