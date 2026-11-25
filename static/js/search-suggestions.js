// Search page: autofill for the job title and location boxes.
// Suggestions are fetched while typing, so the page itself doesn't wait for them.
(function () {
  const form = document.getElementById("search-form");
  if (!form) return;

  function attach(inputId, listId, field, minChars) {
    const input = document.getElementById(inputId);
    const list = document.getElementById(listId);
    if (!input || !list) return;
    let timer, request;

    input.addEventListener("input", () => {
      clearTimeout(timer);
      if (request) request.abort(); // an older answer must not replace a newer one
      const typed = input.value.trim();
      if (typed.length < minChars) {
        list.replaceChildren();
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
          list.replaceChildren(...results.map(value => {
            const option = document.createElement("option");
            option.value = value;
            return option;
          }));
        } catch (error) {
          // Aborted, or the server is unreachable: searching still works without suggestions.
        }
      }, 120);
    });
  }

  attach("id_q", "job-title-options", "title", 2);
  attach("id_location", "location-options", "location", 3);
})();
