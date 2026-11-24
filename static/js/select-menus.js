// Styled dropdowns for every <select> on the site (Thomas).
//
// Browsers draw a <select>'s open list themselves (the plain blue-highlight list),
// and CSS can't restyle it. So for each <select class="form-select"> this adds a
// Bootstrap dropdown button + menu in the site's style, and hides the real <select>.
//
// The real <select> stays in the page: the form still sends its value, and other
// scripts that read or change it (like static/js/match-sort.js) keep working.
// The menu is rebuilt from the <select>'s options every time it opens, and picking
// an item sets the <select> and fires its normal "change" event.
//
// Skipped: multi-selects, selects inside a hidden (.d-none) wrapper, and any select
// marked data-native (to keep the browser's own list).
(function () {
  let count = 0;

  document.querySelectorAll("select.form-select").forEach((select) => {
    if (select.multiple || select.hasAttribute("data-native") || select.closest(".d-none")) return;

    const id = select.id || "select-" + ++count;
    const wrap = document.createElement("div");
    wrap.className = "dropdown select-menu";

    const button = document.createElement("button");
    button.type = "button";
    button.id = id + "-menu-button";
    button.className = "select-menu-button";
    button.setAttribute("data-bs-toggle", "dropdown");
    button.setAttribute("aria-expanded", "false");
    if (select.classList.contains("form-select-sm")) button.classList.add("select-menu-sm");

    const menu = document.createElement("ul");
    menu.className = "dropdown-menu select-menu-list";
    menu.setAttribute("aria-labelledby", button.id);

    select.parentNode.insertBefore(wrap, select);
    wrap.append(button, menu, select);
    select.classList.add("select-menu-native");   // hidden by CSS, still submitted
    select.tabIndex = -1;

    // Clicking the field's <label> opens the menu instead of the hidden select.
    document.querySelectorAll('label[for="' + id + '"]').forEach((label) => label.setAttribute("for", button.id));

    function showCurrent() {
      const chosen = select.options[select.selectedIndex];
      button.textContent = chosen ? chosen.text : "";
    }
    function buildMenu() {
      menu.replaceChildren(...Array.from(select.options).map((option) => {
        const item = document.createElement("button");
        item.type = "button";
        item.className = "dropdown-item" + (option.value === select.value ? " active" : "");
        item.textContent = option.text;
        item.disabled = option.disabled;
        item.addEventListener("click", () => {
          select.value = option.value;
          select.dispatchEvent(new Event("change", { bubbles: true }));
        });
        const li = document.createElement("li");
        li.append(item);
        return li;
      }));
    }

    button.addEventListener("show.bs.dropdown", buildMenu);
    select.addEventListener("change", showCurrent);
    showCurrent();
  });
})();
