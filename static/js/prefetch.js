// Every page: when the mouse rests on a link to a job, load that job into the browser's cache,
// so the click opens it at once. The server lets only these answers be cached, and only for
// 30 seconds (views._page_caching). Loading ahead is safe: job pages only read, and outside
// lookups start when a page is really shown (live-updates.js).
(function () {
  const REST_MS = 60; // ignore links the mouse only passes over
  const KEEP_MS = 25000; // a little less than the server allows
  const loaded = new Map(); // address -> when
  let timer;

  function load(url) {
    const now = Date.now();
    if (now - (loaded.get(url) || 0) < KEEP_MS) return;
    loaded.set(url, now);
    fetch(url, { headers: { "X-Purpose": "prefetch" }, priority: "low" })
      .then((response) => response.text()) // read it all, or it isn't cached
      .catch(() => loaded.delete(url));
  }

  const jobLink = (event) => event.target.closest && event.target.closest('a.job-title[href^="/jobs/"]');

  document.addEventListener("pointerover", (event) => {
    clearTimeout(timer);
    const link = jobLink(event);
    if (!link) return;
    if (event.pointerType === "touch") return; // scrolling a list touches many links
    timer = setTimeout(() => load(link.href), REST_MS);
  });
  document.addEventListener("focusin", (event) => {
    const link = jobLink(event);
    if (link) load(link.href);
  });

  // ---- After something changes (a saved job, a skill), pages from before it are out of date.
  let shownAt = Date.now();

  document.addEventListener("data:changed", () => {
    // Replace what was loaded ahead. (The plain answer may not be cached, so it clears the old one.)
    if (location.pathname.startsWith("/jobs/")) loaded.set(location.href, Date.now()); // it may be cached itself
    for (const [url, time] of loaded) {
      if (Date.now() - time < 30000) fetch(url, { cache: "reload" }).catch(() => {});
    }
    loaded.clear();
    shownAt = Date.now(); // this page shows the change itself
    try {
      sessionStorage.setItem("dataChangedAt", String(shownAt));
    } catch (error) {
      // No storage: Back may show an old bookmark until the next reload.
    }
  });

  // Back to a page the browser kept in memory: reload it if something changed meanwhile.
  addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    let changedAt = 0;
    try {
      changedAt = Number(sessionStorage.getItem("dataChangedAt"));
    } catch (error) {
      // See above.
    }
    if (changedAt > shownAt) location.reload();
  });
})();
