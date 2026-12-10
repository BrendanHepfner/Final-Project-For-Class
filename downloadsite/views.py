from django.conf import settings
from django.shortcuts import render
from django.utils import timezone

# One entry per file that .github/workflows/release.yml builds. The file names must match.
PLATFORMS = [
    {
        "key": "windows", "name": "Windows", "icon": "bi-windows",
        "file": "UMJobHelper-windows.zip", "needs": "Windows 10 or 11",
        "open": "Unzip it, open the UMJobHelper folder and double-click UMJobHelper.exe.",
        "warning": "If Windows says it protected your PC, click More info, then Run anyway.",
    },
    {
        "key": "macos", "name": "macOS", "icon": "bi-apple",
        "file": "UMJobHelper-macos.zip", "needs": "a Mac with Apple silicon (late 2020 or newer)",
        "open": "Unzip it and open UMJobHelper.",
        "warning": "If macOS blocks it, open System Settings, then Privacy & Security, and click Open Anyway.",
    },
    {
        "key": "linux", "name": "Linux", "icon": "bi-ubuntu",
        "file": "UMJobHelper-linux.tar.gz", "needs": "64-bit Linux (Ubuntu 22.04 or newer)",
        "open": "Extract it, open the UMJobHelper folder and run UMJobHelper.",
        "warning": "",
    },
]

# The sample jobs in the picture of the app: (color, icon, title, company)
SAMPLE_JOBS = [
    ("#1F5F8B", "bi-mortarboard", "Software Engineering Intern", "Northwind Labs"),
    ("#2E7D5B", "bi-briefcase", "Data Analyst", "Bitterroot Health"),
    ("#A85B16", "bi-clock", "Front Desk Assistant", "Clark Fork Library"),
]


def visitor_platform(user_agent):
    """Which download suits the visitor's computer: "windows", "macos", "linux", or None
    for phones and anything else."""
    agent = (user_agent or "").lower()
    if any(word in agent for word in ("android", "iphone", "ipad", "mobile")):
        return None
    if "windows" in agent:
        return "windows"
    if "macintosh" in agent or "mac os x" in agent:
        return "macos"
    if "linux" in agent:
        return "linux"
    return None


def home(request):
    detected = visitor_platform(request.META.get("HTTP_USER_AGENT"))
    releases = f"https://github.com/{settings.DOWNLOAD_REPO}/releases"
    platforms = [{**p, "url": f"{releases}/latest/download/{p['file']}"} for p in PLATFORMS]
    # The visitor's own system comes first and gets the solid button.
    platforms.sort(key=lambda p: p["key"] != (detected or "windows"))
    response = render(request, "downloadsite/home.html", {
        "platforms": platforms,
        "yours": platforms[0],
        "detected": detected,
        "sample_jobs": SAMPLE_JOBS,
        "repo_url": f"https://github.com/{settings.DOWNLOAD_REPO}",
        "releases_url": releases,
        "year": timezone.now().year,
    })
    response["Vary"] = "User-Agent"
    return response
