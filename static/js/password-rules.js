// Sign up page: tick off each password rule as the password is typed. The rules come from
// accounts/validators.py (the server checks them again when the form is sent).
(function () {
  const list = document.querySelector("[data-password-rules]");
  const input = list && document.getElementById(list.dataset.passwordRules);
  if (!input) return;

  function check() {
    for (const rule of list.querySelectorAll("[data-pattern]")) {
      const met = new RegExp(rule.dataset.pattern).test(input.value);
      rule.classList.toggle("met", met);
      rule.querySelector(".bi").className = "bi " + (met ? "bi-check-circle-fill" : "bi-circle");
      rule.querySelector("[data-state]").textContent = met ? " (done)" : " (not yet)";
    }
  }

  input.addEventListener("input", check);
  check();
})();
