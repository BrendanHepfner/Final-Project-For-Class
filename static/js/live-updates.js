// Search and job pages: add what background lookups find (see jobfinder/scraper/background.py).
// The page was sent without waiting for outside sites. This asks our own server until they
// have answered, less and less often, and gives up after two minutes.
(function () {
  const GIVE_UP_MS = 120000;

  // Calls check() until it returns true (finished).
  function poll(check, stopped) {
    const start = Date.now();
    let delay = 700;
    async function tick() {
      let done = false;
      try {
        done = await check();
      } catch (error) {
        // The server is unreachable: try again.
      }
      if (done) return;
      if (Date.now() - start > GIVE_UP_MS) {
        if (stopped) stopped();
        return;
      }
      delay = Math.min(delay * 1.4, 5000);
      setTimeout(tick, delay);
    }
    setTimeout(tick, delay);
  }

  async function getJson(url) {
    const response = await fetch(url, { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error("HTTP " + response.status);
    return response.json();
  }

  // Search page: ratings on the cards, and a link when new postings were found. The list
  // itself isn't changed, so it never moves while someone is reading it.
  const updates = document.querySelector("[data-updates-url]");
  if (updates) {
    const searching = updates.querySelector("[data-searching]");
    const added = updates.querySelector("[data-added]");
    poll(async () => {
      const data = await getJson(updates.dataset.updatesUrl);
      for (const [id, html] of Object.entries(data.ratings)) {
        document.querySelectorAll('[data-company-rating="' + id + '"]').forEach((slot) => {
          if (!slot.children.length) slot.innerHTML = html; // made by our own template
        });
      }
      searching.hidden = !data.searching;
      added.hidden = !data.added;
      return !data.running;
    }, () => { searching.hidden = true; });
  }

  // Job page: the company card.
  const card = document.querySelector("[data-company-card-url]");
  if (card) {
    poll(async () => {
      const data = await getJson(card.dataset.companyCardUrl);
      if (data.running) return false;
      card.innerHTML = data.html;
      return true;
    });
  }
})();
