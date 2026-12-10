// Fits the download page to the visitor's computer. Without JavaScript the page still works:
// all three download buttons are in index.html.
const SYSTEMS = {
  windows: {
    name: "Windows",
    needs: "Windows 10 or 11",
    open: "Unzip it, open the UMJobHelper folder and double-click UMJobHelper.exe.",
  },
  macos: {
    name: "macOS",
    needs: "a Mac with Apple silicon (late 2020 or newer)",
    open: "Unzip it and open UMJobHelper.",
  },
  linux: {
    name: "Linux",
    needs: "64-bit Linux (Ubuntu 22.04 or newer)",
    open: "Extract it, open the UMJobHelper folder and run UMJobHelper.",
  },
};

// "windows", "macos", "linux", or null for phones and anything else.
function visitorSystem(userAgent) {
  const agent = userAgent.toLowerCase();
  if (/android|iphone|ipad|mobile/.test(agent)) return null;
  if (agent.includes("windows")) return "windows";
  if (agent.includes("macintosh") || agent.includes("mac os x")) return "macos";
  if (agent.includes("linux")) return "linux";
  return null;
}

const key = visitorSystem(navigator.userAgent);
const needs = document.getElementById("needs");

if (key) {
  const system = SYSTEMS[key];
  const buttons = document.querySelector(".downloads");
  buttons.prepend(buttons.querySelector(`[data-os="${key}"]`));
  // The visitor's own system gets the solid button.
  buttons.querySelectorAll(".btn").forEach((button) => button.classList.toggle("ghost", button.dataset.os !== key));
  needs.textContent = `Free download. For ${system.name} you need ${system.needs}.`;
  document.getElementById("open-it").textContent = system.open;
} else {
  needs.textContent = "Free download. This is an app for computers: open this page on Windows, a Mac or Linux.";
}

document.getElementById("year").textContent = new Date().getFullYear();
