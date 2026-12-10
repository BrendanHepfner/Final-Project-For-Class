"""Values every page needs: the stylesheet's address and the footer (used by templates/base.html)."""
import os

from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone

REPO_URL = "https://github.com/BrendanHepfner/Final-Project-For-Class"


def versioned(path):
    """The file's address plus when it was last changed, e.g. style.css?v=1765345845.

    Browsers keep a saved copy of stylesheets and scripts. A new address after every edit makes
    them download the new one, so nobody has to force-refresh to see changes.
    """
    url = static(path)
    found = finders.find(path)
    return f"{url}?v={int(os.path.getmtime(found))}" if found else url


def stylesheet(request):
    return {"style_url": versioned("css/style.css")}


def appearance(request):
    """The user's theme and text size, for the <html> tag. Logged out: follow the computer."""
    user = getattr(request, "user", None)
    signed_in = user is not None and user.is_authenticated
    return {
        "theme": user.theme if signed_in else "system",
        "text_size": user.text_size if signed_in else "normal",
    }


def site_footer(request):
    search = reverse("jobfinder:search_jobs")
    home = reverse("jobfinder:home")

    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        account = [
            ("Saved Jobs", reverse("jobfinder:tracker")),
            ("My Information", reverse("jobfinder:user_information")),
            ("Settings", reverse("settings")),
            ("Upload a resume", reverse("documents:resume_upload")),
        ]
    else:
        account = [("Log in", reverse("login")), ("Sign up", reverse("signup"))]

    # Each column is (heading, [(label, url), ...]).
    columns = [
        ("Find jobs", [
            ("Search jobs", search),
            ("Internships", f"{search}?job_type=internship"),
            ("Remote jobs", f"{search}?arrangement=remote"),
        ]),
        ("Your account", account),
        ("UM Job Helper", [("Home", home), ("FAQ", f"{home}#faq"), ("Contact us", reverse("jobfinder:contact"))]),
    ]
    return {
        "footer_columns": columns,
        "footer_year": timezone.localdate().year,
        "repo_url": REPO_URL,
    }
