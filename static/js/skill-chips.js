// Clickable skill chips (search results and job pages). A chip with a check mark is a skill
// the resume has: clicking it removes the skill. One with an X is missing: clicking adds it.
// The container (data-skill-url) names the resume's /documents/resume/<pk>/skill/ endpoint.
(() => {
  let root = null; // looked up at each click: search results get replaced (search-results.js)
  let notice = null;
  // Same Bootstrap classes the chips are rendered with (templates/jobfinder/_skill_chip.html).
  const LOOK = {
    have: ["text-bg-success-subtle", "text-success-emphasis", "border-success-subtle"],
    missing: ["text-bg-danger-subtle", "text-danger-emphasis", "border-danger-subtle"],
  };

  function label(chip) {
    const s = chip.dataset.skill;
    chip.title = chip.classList.contains("have")
      ? `On your resume. Click to remove “${s}” from your skills`
      : `Not on your resume. Click to add “${s}” to your skills`;
  }

  // Repaint every chip on the page from the resume's skills, since one change can affect
  // several postings (and skills a removed one implied, like PyTorch -> machine learning).
  function sync(skills) {
    const have = new Set(skills);
    const lists = {
      have: root.querySelector('[data-skill-list="have"]'),
      missing: root.querySelector('[data-skill-list="missing"]'),
    };
    root.querySelectorAll(".skill-chip").forEach((chip) => {
      const h = have.has(chip.dataset.skill);
      chip.classList.toggle("have", h);
      chip.classList.toggle("missing", !h);
      if (chip.classList.contains("badge")) { // the search panel's buttons style themselves
        chip.classList.remove(...LOOK[h ? "missing" : "have"]);
        chip.classList.add(...LOOK[h ? "have" : "missing"]);
      }
      chip.querySelector(".skill-mark").textContent = h ? "✓" : "✗";
      label(chip);
      // Move the chip under the "have" or "missing" heading, where the page has them.
      const list = lists[h ? "have" : "missing"];
      if (list && chip.parentElement !== list) list.append(chip);
    });
    Object.values(lists).forEach((list) => {
      const empty = list && list.querySelector(".skill-empty");
      if (empty) empty.hidden = !!list.querySelector(".skill-chip");
    });
    // "You have 5 of 9 skills this job asks for." (written the same way by match_fit.py)
    const sentence = root.querySelector("[data-skill-sentence]");
    if (sentence && lists.have && lists.missing) {
      const mine = lists.have.querySelectorAll(".skill-chip").length;
      const total = mine + lists.missing.querySelectorAll(".skill-chip").length;
      sentence.textContent = `You have ${mine} of ${total} skill${total === 1 ? "" : "s"} this job asks for.`;
    }
  }

  function show(text, ok) {
    if (!notice) {
      notice = document.createElement("div");
      notice.className = "skill-notice shadow";
      notice.setAttribute("role", "status");
      notice.setAttribute("aria-live", "polite");
      document.body.append(notice);
    }
    notice.classList.toggle("error", !ok);
    notice.replaceChildren(Object.assign(document.createElement("span"), { textContent: text }));
    if (ok && "skillReload" in root.dataset) {
      const update = Object.assign(document.createElement("button"), {
        type: "button", className: "btn btn-sm btn-light", textContent: "Update scores",
      });
      update.addEventListener("click", () => location.reload());
      notice.append(update);
    }
    const close = Object.assign(document.createElement("button"), {
      type: "button", className: "btn-close btn-close-white", ariaLabel: "Close",
    });
    close.addEventListener("click", () => notice.remove() || (notice = null));
    notice.append(close);
  }

  document.addEventListener("click", async (event) => {
    const chip = event.target.closest(".skill-chip");
    const owner = chip && chip.closest("[data-skill-url]");
    if (!owner || chip.disabled) return;
    root = owner;
    const action = chip.classList.contains("have") ? "remove" : "add";
    chip.disabled = true;
    try {
      const response = await fetch(root.dataset.skillUrl, {
        method: "POST",
        headers: { "X-CSRFToken": root.dataset.csrf, Accept: "application/json" },
        body: new URLSearchParams({ skill: chip.dataset.skill, action }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error);
      sync(data.skills);
      document.dispatchEvent(new Event("data:changed"));
      show(`${data.message} Click it again to undo.`, true);
    } catch (err) {
      show((err && err.message) || "Couldn't update your skills. Try again.", false);
    } finally {
      chip.disabled = false;
    }
  });
})();
