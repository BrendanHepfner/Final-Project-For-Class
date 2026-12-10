// Every page: save and remove jobs without reloading. Works on the bookmark buttons and the
// job page's Save button (forms with data-save). Without this script, or if a request fails,
// the form is simply submitted the normal way.
(function () {
  document.addEventListener("submit", async (event) => {
    const form = event.target;
    if (!form.matches || !form.matches("form[data-save]") || event.defaultPrevented) return;
    event.preventDefault();
    if (form.dataset.busy) return;
    form.dataset.busy = "1";

    // Show the result right away; the server's answer replaces it.
    const button = form.querySelector(".save-btn");
    if (button) {
      const icon = button.querySelector(".bi");
      const saved = button.classList.toggle("is-saved");
      icon.classList.toggle("bi-bookmark", !saved);
      icon.classList.toggle("bi-bookmark-fill", saved);
    }
    try {
      const response = await fetch(form.action, {
        method: "POST", body: new FormData(form), headers: { Accept: "application/json" },
      });
      // Redirected = the login page: the session has ended.
      if (!response.ok || response.redirected) throw new Error("not saved");
      const data = await response.json();
      const template = document.createElement("template");
      template.innerHTML = data.html.trim(); // made by our own template
      const fresh = [...template.content.children];
      const hadFocus = form.contains(document.activeElement);
      // The same job can have two bookmarks (its card and the search page's details panel).
      const twins = [...document.querySelectorAll("form[data-save]")].filter(
        (other) => other !== form && other.getAttribute("action") === form.getAttribute("action"));
      twins.forEach((twin) => twin.replaceWith(...fresh.map((el) => el.cloneNode(true))));
      form.replaceWith(...fresh);
      if (hadFocus) {
        const next = fresh.map((el) => (el.matches("a, button") ? el : el.querySelector("a, button"))).find(Boolean);
        if (next) next.focus();
      }
      for (const [label, count] of Object.entries(data.counts)) {
        document.querySelectorAll('[data-status-count="' + label + '"]').forEach((el) => { el.textContent = count; });
      }
      document.dispatchEvent(new Event("data:changed"));
    } catch (error) {
      form.submit(); // the normal way (this doesn't fire "submit" again)
    }
  });
})();
