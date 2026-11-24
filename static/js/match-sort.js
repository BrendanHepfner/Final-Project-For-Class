// Search page: hide "Best match" in Sort by while "Match against" is set to None.
// Runs in the browser only (no request). The server still accepts sort=match with
// resume=none and falls back to Newest, so old or bookmarked links keep working.
(function () {
  const resume = document.getElementById("id_resume");
  const sort = document.getElementById("id_sort");
  const match = sort && sort.querySelector('option[value="match"]');
  if (!resume || !match) return;

  function update() {
    const off = resume.value === "none";
    if (off && match.parentNode) {
      // Removed, not hidden: Safari on iOS ignores `hidden` on <option>.
      if (sort.value === "match") sort.value = "newest";
      match.remove();
    } else if (!off && !match.parentNode) {
      sort.prepend(match); // back at the top, where it started
    }
  }

  resume.addEventListener("change", update);
  update(); // the page may already have None selected
})();
