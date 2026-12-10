// Search and job pages: add what background lookups find (see jobfinder/scraper/background.py).
// The page was sent without waiting for outside sites. This asks our own server until they
// have answered, less and less often, and gives up after two minutes (fifteen while the job
// boards are downloading: a first download takes several minutes).
(function () {
  const GIVE_UP_MS = 120000;
  const REFRESH_GIVE_UP_MS = 900000;

  // Calls check(url) until it returns true (finished). The first time, the address asks the
  // server to start the lookups.
  function poll(url, check, stopped, giveUpMs = GIVE_UP_MS) {
    const start = Date.now();
    let delay = 700;
    let first = true;
    async function tick() {
      let done = false;
      try {
        done = await check(first ? url + (url.includes("?") ? "&" : "?") + "start=1" : url);
        first = false;
      } catch (error) {
        // The server is unreachable: try again.
      }
      if (done) return;
      if (Date.now() - start > giveUpMs) {
        if (stopped) stopped();
        return;
      }
      delay = Math.min(delay * 1.4, 5000);
      setTimeout(tick, delay);
    }
    tick();
  }

  async function getJson(url) {
    const response = await fetch(url, { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error("HTTP " + response.status);
    return response.json();
  }

  // Search page: ratings on the cards, and a link when new postings were found. The list
  // itself isn't changed, so it never moves while someone is reading it.
  function watchResults() {
    const updates = document.querySelector("[data-updates-url]");
    if (!updates) return;
    const searching = updates.querySelector("[data-searching]");
    const added = updates.querySelector("[data-added]");
    const refreshing = updates.querySelector("[data-refreshing]");
    const refreshed = updates.querySelector("[data-refreshed]");
    const count = updates.querySelector("[data-refresh-count]");
    poll(updates.dataset.updatesUrl, async (url) => {
      if (!updates.isConnected) return true; // other results have replaced these
      const data = await getJson(url);
      for (const [id, html] of Object.entries(data.ratings)) {
        document.querySelectorAll('[data-company-rating="' + id + '"]').forEach((slot) => {
          if (!slot.children.length) slot.innerHTML = html; // made by our own template
        });
      }
      searching.hidden = !data.searching;
      added.hidden = !data.added;
      if (refreshing && "refreshing" in data) {
        if (count && data.postings) count.textContent = ` (${data.postings.toLocaleString()} open so far)`;
        refreshing.hidden = !data.refreshing;
        refreshed.hidden = !data.refreshed;
        // An empty page has nothing to lose: show the new postings straight away.
        if (data.refreshed && refreshed.hasAttribute("data-auto-show")) refreshed.querySelector("a").click();
      }
      return !data.running;
    }, () => {
      searching.hidden = true;
      if (refreshing) refreshing.hidden = true;
    }, refreshing ? REFRESH_GIVE_UP_MS : GIVE_UP_MS);
  }

  watchResults();
  document.addEventListener("results:replaced", watchResults); // search-results.js

  // Job page: the company card.
  const card = document.querySelector("[data-company-card-url]");
  if (card) {
    poll(card.dataset.companyCardUrl, async (url) => {
      const data = await getJson(url);
      if (data.running) return false;
      card.innerHTML = data.html;
      return true;
    });
  }
})();
