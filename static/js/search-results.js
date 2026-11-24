// Search page: searching, filtering, sorting and paging replace only the results, not the page.
// The server still sends whole pages; this takes the results out of them. Addresses, Back and
// Forward work as usual, and if anything goes wrong the browser just opens the address.
(function () {
  const form = document.getElementById("search-form");
  const results = document.getElementById("results");
  if (!form || !results || !window.history.pushState) return;

  const KEEP_MS = 20000; // how long a page loaded ahead of time may be used
  const ahead = new Map(); // address -> {time, page}
  let newest = 0; // number of the latest request; answers to older ones are dropped
  let syncing = false;

  const status = document.createElement("div");
  status.className = "visually-hidden";
  status.setAttribute("role", "status");
  results.before(status);

  async function fetchPage(url) {
    const response = await fetch(url, { headers: { Accept: "text/html" }, cache: "no-store" });
    if (!response.ok || response.redirected) throw new Error("unexpected answer");
    return response.text();
  }

  function loadAhead(url) {
    const known = ahead.get(url);
    if (known && Date.now() - known.time < KEEP_MS) return;
    const page = fetchPage(url);
    page.catch(() => ahead.delete(url));
    ahead.set(url, { time: Date.now(), page });
  }

  function take(url) {
    const known = ahead.get(url);
    ahead.delete(url);
    return known && Date.now() - known.time < KEEP_MS ? known.page : fetchPage(url);
  }

  // Make the search form show what the new page's form shows (Back, Clear all...).
  function syncForm(page, keepTyping) {
    const order = [...form.elements].filter((el) => el.id && el.name);
    // "Match against" first: it decides whether Sort by has "Best match" (match-sort.js).
    order.sort((a, b) => (b.name === "resume") - (a.name === "resume"));
    syncing = true;
    try {
      for (const el of order) {
        const other = page.getElementById(el.id);
        if (!other) continue;
        if (el.type === "checkbox" || el.type === "radio") el.checked = other.checked;
        else if (el.tagName === "SELECT") {
          el.value = other.value;
          el.dispatchEvent(new Event("change", { bubbles: true })); // updates the styled menus
        } else if (!(keepTyping && el === document.activeElement)) el.value = other.value;
      }
    } finally {
      syncing = false;
    }
    const filters = form.querySelector('[data-bs-target="#filterPanel"]');
    const newFilters = page.querySelector('#search-form [data-bs-target="#filterPanel"]');
    if (filters && newFilters) filters.innerHTML = newFilters.innerHTML;
  }

  // how: "push" a new address, "replace" the current one, or "back" (it is already there)
  async function show(url, { how = "push", toTop = false, y = null } = {}) {
    const mine = ++newest;
    results.setAttribute("aria-busy", "true");
    // Only worth mentioning when it isn't instant.
    const slow = setTimeout(() => document.body.classList.add("is-searching"), 350);
    try {
      const html = await take(url);
      if (mine !== newest) return;
      const page = new DOMParser().parseFromString(html, "text/html");
      const fresh = page.getElementById("results");
      if (!fresh) throw new Error("no results in the page");
      if (how === "push" && url !== location.href) {
        history.replaceState({ results: true, y: scrollY }, "");
        history.pushState({ results: true }, "", url);
      }
      results.replaceChildren(...document.importNode(fresh, true).childNodes);
      syncForm(page, how !== "back");
      ahead.clear();
      const heading = results.querySelector("h2");
      status.textContent = heading ? heading.textContent.replace(/\s+/g, " ").trim() : "";
      if (toTop) {
        scrollTo({ top: 0, behavior: "instant" });
        if (heading) {
          heading.tabIndex = -1;
          heading.focus({ preventScroll: true });
        }
      } else if (y !== null) scrollTo({ top: y, behavior: "instant" });
      document.dispatchEvent(new Event("results:replaced"));
    } catch (error) {
      if (mine === newest) {
        if (how === "back") location.reload();
        else location.assign(url);
      }
    } finally {
      clearTimeout(slow);
      if (mine === newest) {
        results.removeAttribute("aria-busy");
        document.body.classList.remove("is-searching");
      }
    }
  }

  function formAddress(source) {
    const params = new URLSearchParams();
    for (const [name, value] of new FormData(source)) if (value !== "") params.append(name, value);
    const query = params.toString();
    return location.origin + location.pathname + (query ? "?" + query : "");
  }

  // Capture: runs before the base page's handler that shows the loading message.
  document.addEventListener("submit", (event) => {
    const source = event.target;
    const jump = source.matches(".page-jump");
    if (source !== form && !jump) return;
    event.preventDefault();
    event.stopPropagation();
    if (!syncing) show(formAddress(source), { toTop: jump });
  }, true);

  const LINKS = "#results .pagination a, a[data-results-link]";

  document.addEventListener("click", (event) => {
    const link = event.target.closest(LINKS);
    if (!link || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    show(link.href, { toTop: link.matches(".pagination a") });
  });

  for (const type of ["pointerover", "focusin"]) {
    document.addEventListener(type, (event) => {
      const link = event.target.closest && event.target.closest("#results .pagination a");
      if (link) loadAhead(link.href);
    });
  }

  addEventListener("popstate", (event) => {
    if (event.state && event.state.results) show(location.href, { how: "back", y: event.state.y || 0 });
  });
  document.addEventListener("data:changed", () => ahead.clear());
  history.replaceState({ ...history.state, results: true }, "");
})();
