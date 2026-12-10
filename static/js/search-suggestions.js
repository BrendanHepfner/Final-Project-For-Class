// Search page: autofill for the job title and location boxes.
//
// Our own menu instead of a <datalist>: browsers don't redraw a datalist's dropdown when
// its options change after a keystroke, so suggestions fetched while typing showed up one
// key late (or not at all). This menu is redrawn as soon as each answer arrives.
//
// Suggestions come from /search/suggestions/ (jobfinder/views.py search_suggestions),
// fetched while typing so the page itself doesn't wait for them. Keyboard: Down/Up to
// move, Enter to pick (Enter with nothing picked searches as usual), Escape to close.
(function () {
  const form = document.getElementById("search-form");
  if (!form) return;
  const bar = form.querySelector(".search-bar");

  function attach(inputId, field, minChars) {
    const input = document.getElementById(inputId);
    if (!input || !bar) return;
    const box = input.closest(".search-field") || input;

    const menu = document.createElement("ul");
    menu.className = "dropdown-menu suggestion-menu";
    menu.id = inputId + "-suggestions";
    menu.setAttribute("role", "listbox");
    menu.setAttribute("aria-label", field === "title" ? "Job title suggestions" : "Location suggestions");
    bar.appendChild(menu);

    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-controls", menu.id);
    input.setAttribute("aria-expanded", "false");

    const answers = new Map(); // typed text -> results, so backspacing is instant
    let timer, request, items = [], active = -1;

    function close() {
      menu.classList.remove("show");
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
      active = -1;
    }

    function setActive(index) {
      items.forEach((item, i) => {
        item.classList.toggle("active", i === index);
        item.setAttribute("aria-selected", i === index ? "true" : "false");
      });
      active = index;
      if (index >= 0) {
        input.setAttribute("aria-activedescendant", items[index].id);
        items[index].scrollIntoView({ block: "nearest" });
      } else {
        input.removeAttribute("aria-activedescendant");
      }
    }

    function choose(index) {
      input.value = items[index].dataset.value;
      close();
      input.focus();
      input.dispatchEvent(new Event("change", { bubbles: true })); // updates the job count
    }

    // The suggestion's text with the typed words in bold (built from text nodes, never HTML).
    function highlighted(value, words) {
      const low = value.toLowerCase();
      const marks = new Array(value.length).fill(false);
      for (const word of words) {
        for (let at = low.indexOf(word); at !== -1; at = low.indexOf(word, at + 1)) {
          marks.fill(true, at, at + word.length);
        }
      }
      const parts = [];
      for (let i = 0; i < value.length;) {
        let j = i;
        while (j < value.length && marks[j] === marks[i]) j++;
        const text = document.createTextNode(value.slice(i, j));
        if (marks[i]) {
          const strong = document.createElement("strong");
          strong.appendChild(text);
          parts.push(strong);
        } else {
          parts.push(text);
        }
        i = j;
      }
      return parts;
    }

    function show(results, typed) {
      const words = typed.toLowerCase().split(/\s+/).filter(Boolean);
      items = results.map((value, i) => {
        const item = document.createElement("li");
        item.className = "dropdown-item";
        item.id = `${menu.id}-${i}`;
        item.setAttribute("role", "option");
        item.setAttribute("aria-selected", "false");
        item.dataset.value = value;
        item.append(...highlighted(value, words));
        // mousedown, not click: picking must not take the focus away from the box first.
        item.addEventListener("mousedown", event => {
          event.preventDefault();
          choose(i);
        });
        item.addEventListener("mousemove", () => { if (active !== i) setActive(i); });
        return item;
      });
      menu.replaceChildren(...items);
      active = -1;
      if (!items.length || document.activeElement !== input) {
        close();
        return;
      }
      // Line the menu up under this box (the boxes stack on narrow screens).
      menu.style.left = box.offsetLeft + "px";
      menu.style.top = box.offsetTop + box.offsetHeight + "px";
      menu.style.width = box.offsetWidth + "px";
      menu.classList.add("show");
      input.setAttribute("aria-expanded", "true");
    }

    input.addEventListener("input", () => {
      clearTimeout(timer);
      if (request) request.abort(); // an older answer must not replace a newer one
      const typed = input.value.trim().replace(/\s+/g, " ");
      if (typed.length < minChars) {
        items = [];
        menu.replaceChildren();
        close();
        return;
      }
      const key = typed.toLowerCase();
      if (answers.has(key)) {
        show(answers.get(key), typed);
        return;
      }
      timer = setTimeout(async () => {
        const current = request = new AbortController();
        const params = new URLSearchParams({ field, q: typed });
        try {
          const response = await fetch(form.dataset.suggestionsUrl + "?" + params, { signal: current.signal });
          if (!response.ok) return;
          const { results } = await response.json();
          if (current.signal.aborted) return;
          answers.set(key, results);
          show(results, typed);
        } catch (error) {
          // Aborted, or the server is unreachable: searching still works without suggestions.
        }
      }, 120);
    });

    input.addEventListener("keydown", event => {
      const open = menu.classList.contains("show");
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        if (!items.length) return;
        event.preventDefault();
        if (!open) {
          menu.classList.add("show");
          input.setAttribute("aria-expanded", "true");
        }
        const step = event.key === "ArrowDown" ? 1 : -1;
        setActive(active === -1 ? (step === 1 ? 0 : items.length - 1)
                                : (active + step + items.length) % items.length);
      } else if (event.key === "Enter" && open && active >= 0) {
        event.preventDefault(); // pick the suggestion; a second Enter searches
        choose(active);
      } else if (event.key === "Escape" && open) {
        event.preventDefault();
        close();
      } else if (event.key === "Tab") {
        close();
      }
    });

    input.addEventListener("blur", close);
  }

  attach("id_q", "title", 2);
  attach("id_location", "location", 3);
})();
