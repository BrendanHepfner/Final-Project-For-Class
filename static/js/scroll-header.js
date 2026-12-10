// Every page with a maroon header: as you scroll, the header fades up into the navbar and the
// page's name rises into the navbar, in place of "UM Job Helper". Scrolling back undoes it.
//
// The name is the header's data-nav-title, or else its heading.
(function () {
  const header = document.querySelector(".page-banner, .search-band");
  const label = document.querySelector(".site-nav .brand-name");
  const content = header && header.querySelector(".container");
  if (!content || !label) return;
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

  const heading = header.querySelector("h1:not(.visually-hidden)");
  const title = header.dataset.navTitle || (heading ? heading.textContent.trim() : "");
  if (!title) return;

  // "UM Job Helper" with the page's name stacked on top of it, invisible until you scroll.
  const swap = document.createElement("span");
  swap.className = label.className + " brand-swap";
  const siteName = document.createElement("span");
  siteName.textContent = label.textContent;
  const pageName = document.createElement("span");
  pageName.className = "page-name";
  pageName.textContent = title;
  pageName.setAttribute("aria-hidden", "true");
  swap.append(siteName, pageName);
  label.replaceWith(swap);

  const clamp = (value) => Math.min(1, Math.max(0, value));
  let waiting = false;

  function update() {
    waiting = false;
    const height = header.offsetHeight;
    const y = Math.min(Math.max(0, window.scrollY), height);
    const progress = clamp(y / (height * 0.85)); // 0 = top of the page, 1 = header gone

    if (!progress) { // at the top, leave the header exactly as it was
      content.style.transform = content.style.opacity = content.style.visibility = "";
    } else {
      const opacity = clamp(1 - progress * 1.5);
      content.style.transformOrigin = "50% 0";
      content.style.transform = `translateY(${y * 0.15}px) scale(${1 - 0.1 * progress})`;
      content.style.opacity = opacity;
      content.style.visibility = opacity ? "" : "hidden"; // faded out: not clickable either
    }

    const arrived = clamp((progress - 0.45) * 2.2); // how far the name has moved in
    // One name is gone before the other appears, so they are never on top of each other.
    siteName.style.opacity = clamp(1 - arrived * 2);
    siteName.style.transform = `translateY(${-10 * arrived}px)`;
    pageName.style.opacity = clamp(arrived * 2 - 1);
    pageName.style.transform = `translateY(${12 * (1 - arrived)}px)`;
  }

  // A long job title is cut off with "..." before it reaches the menu.
  function fit() {
    const menu = document.querySelector(".site-nav nav");
    if (menu) pageName.style.maxWidth = `${menu.getBoundingClientRect().left - swap.getBoundingClientRect().left - 12}px`;
    update();
  }

  window.addEventListener("scroll", () => {
    if (!waiting) {
      waiting = true;
      window.requestAnimationFrame(update);
    }
  }, { passive: true });
  window.addEventListener("resize", fit);
  fit();
})();
