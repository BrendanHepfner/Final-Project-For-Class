from django.test import SimpleTestCase, modify_settings, override_settings

from django_project import settings_site

from .views import PLATFORMS, visitor_platform

AGENTS = {
    "windows": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "macos": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15",
    "linux": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
    None: "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148",
}


@modify_settings(INSTALLED_APPS={"append": "downloadsite"})
@override_settings(ROOT_URLCONF=settings_site.ROOT_URLCONF, TEMPLATES=settings_site.TEMPLATES,
                   MIDDLEWARE=settings_site.MIDDLEWARE, DOWNLOAD_REPO="someone/project")
class DownloadPageTests(SimpleTestCase):
    def test_every_system_has_a_download(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        for platform in PLATFORMS:
            self.assertContains(
                r, f"https://github.com/someone/project/releases/latest/download/{platform['file']}")

    def test_visitors_own_system_comes_first(self):
        for key, agent in AGENTS.items():
            self.assertEqual(visitor_platform(agent), key)
        r = self.client.get("/", HTTP_USER_AGENT=AGENTS["macos"])
        html = r.content.decode()
        self.assertLess(html.index("Download for macOS"), html.index("Download for Windows"))

    def test_phones_are_told_it_is_for_computers(self):
        self.assertContains(self.client.get("/", HTTP_USER_AGENT=AGENTS[None]), "app for computers")
