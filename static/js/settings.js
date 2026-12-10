// Settings page: the eye that shows a password, and keeping "Delete my account" switched
// off until a password has been typed. (The server checks the password either way.)
(function () {
  document.querySelectorAll("[data-show-password]").forEach((button) => {
    const input = document.getElementById(button.dataset.showPassword);
    button.addEventListener("click", () => {
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      button.setAttribute("aria-pressed", String(show));
      button.querySelector(".bi").className = "bi " + (show ? "bi-eye-slash" : "bi-eye");
    });
  });

  document.querySelectorAll("[data-needs]").forEach((button) => {
    const input = document.getElementById(button.dataset.needs);
    const check = () => { button.disabled = !input.value; };
    input.addEventListener("input", check);
    check();
  });
})();
