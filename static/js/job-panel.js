// Search page: clicking a job card opens that job's details beside the list and outlines the
// card. Clicking the same card again, the X, or Escape closes them and the cards go back to
// full width. On narrow screens there is no panel, so a card opens the job's own page.
(function () {
  const wide = window.matchMedia("(min-width: 992px)");
  const KEEP = "selectedJob"; // remembered across the reload after editing a skill
  let asked = 0; // number of the latest request; answers to older ones are dropped

  const cards = () => [...document.querySelectorAll("#results .job-card[data-panel-url]")];
  const selected = () => document.querySelector("#results .job-card.is-selected");

  function mark(card) {
    for (const other of cards()) {
      const on = other === card;
      other.classList.toggle("is-selected", on);
      const title = other.querySelector(".job-title");
      if (on) title.setAttribute("aria-current", "true");
      else title.removeAttribute("aria-current");
    }
  }

  // Opening or closing changes the cards' width: keep the clicked one where it was.
  function holding(card, change) {
    const before = card.getBoundingClientRect().top;
    change();
    scrollBy({ top: card.getBoundingClientRect().top - before, behavior: "instant" });
  }

  function close() {
    const panel = document.getElementById("job-panel");
    const card = selected();
    if (!panel || !card) return;
    asked++; // drop an answer that is still on its way
    holding(card, () => {
      panel.closest(".split").classList.remove("is-open");
      panel.replaceChildren();
      mark(null);
    });
  }

  async function select(card) {
    const panel = document.getElementById("job-panel");
    if (!panel) return;
    holding(card, () => {
      panel.closest(".split").classList.add("is-open");
      mark(card);
    });
    const mine = ++asked;
    panel.setAttribute("aria-busy", "true");
    try {
      const response = await fetch(card.dataset.panelUrl, { cache: "no-store" });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const html = await response.text();
      if (mine !== asked) return;
      panel.innerHTML = html; // made by our own template
      const fit = card.querySelector("template[data-fit]");
      const slot = panel.querySelector("[data-fit-slot]");
      if (fit && slot) slot.replaceChildren(fit.content.cloneNode(true));
      panel.scrollTop = 0;
    } catch (error) {
      if (mine === asked) location.assign(card.querySelector(".job-title").href);
    } finally {
      if (mine === asked) panel.removeAttribute("aria-busy");
    }
  }

  document.addEventListener("click", (event) => {
    const card = event.target.closest("#results .job-card[data-panel-url]");
    if (!card || !wide.matches || !document.getElementById("job-panel")) return;
    if (event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    // The bookmark keeps doing its own thing.
    if (event.target.closest("form, button, .save-btn")) return;
    event.preventDefault();
    if (card.classList.contains("is-selected")) close();
    else select(card);
  });

  document.addEventListener("click", (event) => {
    if (!event.target.closest("#job-panel .panel-close")) return;
    const card = selected();
    close();
    if (card) card.querySelector(".job-title").focus({ preventScroll: true });
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !event.defaultPrevented) close();
  });

  // "Update scores" (after editing a skill) reloads the page: come back to the same job.
  document.addEventListener("click", (event) => {
    const card = selected();
    if (card && event.target.closest(".skill-notice .btn")) {
      sessionStorage.setItem(KEEP, card.dataset.panelUrl);
    }
  }, true);

  const find = (url) => cards().find((card) => card.dataset.panelUrl === url);

  const remembered = sessionStorage.getItem(KEEP);
  sessionStorage.removeItem(KEEP);
  if (remembered && find(remembered)) select(find(remembered));

  document.addEventListener("results:replaced", () => { asked++; }); // a new search starts closed
  document.addEventListener("results:more", (event) => { // "Show more": keep the same job
    const card = find(event.detail);
    if (card) select(card);
  });
})();
