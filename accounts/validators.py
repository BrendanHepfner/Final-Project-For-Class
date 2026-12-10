"""The password rules, used when an account is made (see AUTH_PASSWORD_VALIDATORS in
settings.py) and shown as a checklist on the sign up page."""
import re

from django.core.exceptions import ValidationError

# (what the user reads, pattern the password must contain). The sign up page's checklist
# ticks each one off with the same patterns (static/js/password-rules.js).
PASSWORD_RULES = [
    ("At least 8 characters", r".{8,}"),
    ("One capital letter", r"[A-Z]"),
    ("One number", r"[0-9]"),
    ("One symbol, like ! or #", r"[^A-Za-z0-9]"),
]


class StrongPasswordValidator:
    def validate(self, password, user=None):
        missing = [rule for rule, pattern in PASSWORD_RULES if not re.search(pattern, password)]
        if missing:
            raise ValidationError(
                [ValidationError(f"Your password needs: {rule.lower()}.") for rule in missing])

    def get_help_text(self):
        return "Your password needs " + ", ".join(rule.lower() for rule, _ in PASSWORD_RULES) + "."
