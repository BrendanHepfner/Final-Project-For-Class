"""UM Job Helper as a desktop program (this is the entry point of UMJobHelper.exe).

Double-click the exe and:
  1. a window opens right away (UM Job Helper, with a loading screen);
  2. behind it the app starts: the database is set up and a real web server (waitress, not
     Django's development server) starts, listening only on this PC; the match index and the
     home page are loaded so the first pages are fast;
  3. the window switches to the app.
To fetch jobs, the program starts itself again with --refresh-jobs, as a second process with no
window (see jobfinder/scraper/worker.py). It stops when the program does.
Closing the window stops the server and quits the program. There is no console window.

Where things live (all next to the .exe): db.sqlite3, match_index.npz, media/, secret_key.txt, webview-data/
(the window's saved login), and UMJobHelper.log (errors - there is no console to print them).

Window: pywebview (Microsoft Edge's WebView2 engine) draws the app in its own native window.
If that isn't available, Microsoft Edge's app mode is used instead, with its own profile so
that closing the window ends the program. If neither exists, a message says so.

On a Mac and on Linux it works the same way, with the system's own web engine (Mac) or Qt
(Linux) drawing the window. On a Mac the files above are in
~/Library/Application Support/UMJobHelper instead.

Running with --check starts the server, loads a page and quits: the release build uses it to
make sure the program works (.github/workflows/release.yml).

Running from source for testing:  set UMJOBHELPER_APP_DIR=<some folder>  then  python launcher.py
"""
import ctypes
import hashlib
import os
import subprocess
import sys
import threading
import traceback
from pathlib import Path

from django_project.app_dir import app_dir

APP_NAME = "UM Job Helper"
PORT = 47821           # see listening_socket()
WARM_UP_SECONDS = 10   # longest the splash screen waits for the warm-up
FIRST_JOBS_SECONDS = 30  # first run only: longest it also waits for the first jobs to arrive
MAROON = "#70193D"     # the logo's maroon: title bar, navbar and banners all use it
FROZEN = getattr(sys, "frozen", False)
APP_DIR = app_dir(Path(__file__).resolve().parent)
LOG_FILE = APP_DIR / "UMJobHelper.log"

LOADING_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>UM Job Helper</title><style>
html,body{height:100%;margin:0}
body{display:grid;place-items:center;background:#70193D;color:#fff;font-family:"Segoe UI",system-ui,sans-serif;text-align:center}
.logo{width:84px;height:84px;margin:0 auto 1.25rem}
h1{font-size:1.4rem;font-weight:600;margin:0 0 .35rem}p{margin:0;color:rgba(255,255,255,.75)}
.spin{width:30px;height:30px;margin:1.5rem auto 0;border:3px solid rgba(255,255,255,.25);border-top-color:#fff;border-radius:50%;animation:s .8s linear infinite}
@keyframes s{to{transform:rotate(360deg)}}</style></head><body><div>
<svg class="logo" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#fff"/>
<path d="M24 20v-4a3 3 0 0 1 3-3h10a3 3 0 0 1 3 3v4" fill="none" stroke="#70193D" stroke-width="3.5" stroke-linecap="round"/>
<rect x="10" y="20" width="44" height="32" rx="5" fill="none" stroke="#70193D" stroke-width="3.5"/>
<polyline points="17,45 25,31 32,40 39,31 47,45" fill="none" stroke="#70193D" stroke-width="3.5" stroke-linejoin="round" stroke-linecap="round"/></svg>
<h1>UM Job Helper</h1><p>Starting up&hellip;</p><div class="spin"></div></div></body></html>"""

ERROR_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>UM Job Helper</title></head>
<body style="font-family:Segoe UI,system-ui,sans-serif;padding:2rem;color:#1F1A1C">
<h2 style="color:#70193D">UM Job Helper couldn't start</h2>
<p>Something went wrong while starting the app. Details were saved to <b>UMJobHelper.log</b>.
Close this window and try again.</p></body></html>"""

_server = None          # the running web server, so it can be stopped when the window closes
_mutex = None           # keeps the "already running" lock alive for as long as the program runs


def message_box(text, title=APP_NAME):
    """A plain Windows message box (the program has no console to print to). Elsewhere the
    message goes to the log."""
    if os.name != "nt":
        print(text, file=sys.stderr)
        return
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    except Exception:
        pass


def send_output_to_log():
    """With no console, print() and error messages have nowhere to go: put them in the log file."""
    APP_DIR.mkdir(parents=True, exist_ok=True)
    if LOG_FILE.exists() and LOG_FILE.stat().st_size > 1_000_000:
        LOG_FILE.write_text("", encoding="utf-8")           # keep the log from growing forever
    log = open(LOG_FILE, "a", buffering=1, encoding="utf-8")
    sys.stdout = sys.stderr = log


def top_windows():
    """Visible top-level windows as (handle, process id, class name, title)."""
    user32 = ctypes.windll.user32
    found = []

    def collect(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            cls, title = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(512)
            user32.GetClassNameW(hwnd, cls, 256)
            user32.GetWindowTextW(hwnd, title, 512)
            found.append((hwnd, pid.value, cls.value, title.value))
        return True

    user32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)(collect), 0)
    return found


def own_window():
    """This program's own window. Found by process, not by title, because other windows
    (such as the app installed from Edge or Chrome) can have the same title."""
    for hwnd, pid, cls, title in top_windows():
        if pid == os.getpid() and cls.startswith("WindowsForms") and title:
            return hwnd
    return 0


def already_running():
    """True if this program is already open from the SAME folder (it is then brought to the front).
    The lock is per folder because the folder holds the database: two windows on one database
    would clash, but a copy of the program in another folder has its own database and is fine."""
    global _mutex
    if os.name != "nt":
        return False
    folder_id = hashlib.sha1(str(APP_DIR).lower().encode("utf-8")).hexdigest()[:16]
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, f"UMJobHelper-{folder_id}")
    if ctypes.windll.kernel32.GetLastError() != 183:        # 183 = ERROR_ALREADY_EXISTS
        return False
    for hwnd, pid, cls, title in top_windows():             # the other copy's window (a WinForms window)
        if cls.startswith("WindowsForms") and title.endswith(APP_NAME):
            ctypes.windll.user32.ShowWindow(hwnd, 9)        # 9 = restore if minimized
            ctypes.windll.user32.SetForegroundWindow(hwnd)
            break
    return True


def style_window():
    """Give the window the app's look: a maroon title bar with white text, and a maroon border,
    matching the navbar. This uses Windows 11's own title-bar colors (the window keeps its real
    title bar, buttons, resizing and snapping). On older Windows these settings are ignored and
    the title bar just stays its normal color."""
    import time
    if os.name != "nt":
        return
    hwnd = 0
    for _ in range(50):                                   # wait up to 5 s for the window to exist
        hwnd = own_window()
        if hwnd:
            break
        time.sleep(0.1)
    if not hwnd:
        return

    def set_attribute(attribute, value):
        value = ctypes.c_uint(value)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))

    red, green, blue = (int(MAROON[i:i + 2], 16) for i in (1, 3, 5))
    maroon = (blue << 16) | (green << 8) | red     # Windows wants colors as blue-green-red
    set_attribute(20, 1)       # DWMWA_USE_IMMERSIVE_DARK_MODE: light window buttons on a dark bar
    set_attribute(34, maroon)  # DWMWA_BORDER_COLOR
    set_attribute(35, maroon)  # DWMWA_CAPTION_COLOR: the title bar
    set_attribute(36, 0x00FFFFFF)  # DWMWA_TEXT_COLOR: the title text


def logo_file():
    """The logo for the window (inside the bundle when running as the built program)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "static" / "icons" / ("app.ico" if os.name == "nt" else "apple-touch-icon.png")


def listening_socket():
    """A socket on PORT, or on any free port if something else on this PC is using it.

    The same port every run keeps the same address, so the window's saved copies of the CSS,
    JavaScript and fonts are still good the next time the program opens.
    """
    import socket
    for port in (PORT, 0):                                  # 0 = the system picks a free port
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name == "nt":                             # never share a port with another program
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", port))
            return sock
        except OSError:
            sock.close()
            if port == 0:
                raise


def start_server(warm=True):
    """Set up the database and start the web server. Returns the address to open."""
    global _server
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "django_project.settings_exe")
    import django
    from django.core.management import call_command
    from django.core.wsgi import get_wsgi_application
    from waitress import create_server

    django.setup()
    call_command("migrate", interactive=False, verbosity=0)     # creates db.sqlite3 on first run
    _server = create_server(get_wsgi_application(), sockets=[listening_socket()], threads=8)
    threading.Thread(target=_server.run, name="web-server", daemon=True).start()
    url = f"http://127.0.0.1:{_server.effective_port}/"
    if warm:
        warm_up(url)
    return url


def warm_up(url):
    """Behind the splash screen: load what the first pages need. Gives up waiting after a while;
    the loading then goes on in the background."""
    from urllib.request import urlopen

    from jobfinder import warmup

    warmup.start().join(WARM_UP_SECONDS)
    wait_for_first_jobs()
    try:
        with urlopen(url, timeout=WARM_UP_SECONDS) as response:     # the home page, for its code and data
            response.read()
    except Exception:
        traceback.print_exc()


def wait_for_first_jobs():
    """On the very first run, keep the splash screen up until some jobs have been saved, so
    the search page isn't empty. Gives up after FIRST_JOBS_SECONDS (no internet, say)."""
    import time

    try:
        from jobfinder import scraper
        from jobfinder.models import JobPosting

        if not scraper.start_first_download():
            return
        deadline = time.monotonic() + FIRST_JOBS_SECONDS
        while time.monotonic() < deadline and scraper.is_refreshing() and not JobPosting.objects.exists():
            time.sleep(0.5)
    except Exception:
        traceback.print_exc()


def refresh_jobs():
    """What the program does when started with --refresh-jobs: fetch jobs, with no window."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "django_project.settings_exe")
    import django
    from django.core.management import call_command

    django.setup()
    call_command("refresh_jobs", stdout=open(os.devnull, "w"))


def stop_server():
    if _server is not None:
        try:
            _server.close()
        except Exception:
            traceback.print_exc()


def window_engine():
    if os.name == "nt":
        return "edgechromium"
    return None if sys.platform == "darwin" else "qt"


def check():
    """For the release build (--check): can the program start and show a page? Also loads the
    window library, without opening a window. Returns 0 if so."""
    import importlib
    from urllib.request import urlopen

    try:
        engine = {"nt": "edgechromium"}.get(os.name) or ("cocoa" if sys.platform == "darwin" else "qt")
        importlib.import_module(f"webview.platforms.{engine}")
        url = start_server(warm=False)
        for page in ("", "accounts/login/", "static/css/style.css"):
            with urlopen(url + page, timeout=60) as response:
                response.read()
            print(f"OK /{page}")
        return 0
    except Exception:
        traceback.print_exc()
        return 1


def run_in_native_window():
    """Show the app in its own window. Returns when the window is closed."""
    # Draw page colors exactly as written. By default the embedded browser shifts them to fit the
    # monitor's color profile, which made the navbar a slightly different maroon from the title bar.
    os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "--force-color-profile=srgb")
    import webview

    window = webview.create_window(APP_NAME, html=LOADING_HTML, width=1280, height=860, min_size=(360, 560),
                                   background_color=MAROON)   # maroon, so there is no white flash

    def boot():
        try:
            style_window()
            window.load_url(start_server())
            for delay in (0.5, 2.0):                  # again once the app has loaded
                threading.Timer(delay, style_window).start()
        except Exception:
            traceback.print_exc()
            window.load_html(ERROR_HTML)

    # On Windows "edgechromium": never fall back to the old Internet Explorer engine.
    # Linux uses Qt (it is packed with the program); a Mac has only one choice.
    # private_mode=False + storage_path: the window remembers your login between runs.
    webview.start(boot, gui=window_engine(), private_mode=False, storage_path=str(APP_DIR / "webview-data"),
                  icon=str(logo_file()))   # the logo in the window's title bar and the taskbar


def find_edge():
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if base:
            path = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if path.exists():
                return str(path)
    return None


def run_in_edge_app():
    """Fallback window: Edge in app mode (no tabs or address bar). A private profile folder makes
    it a separate Edge process, so waiting for it to exit means waiting for the window to close."""
    edge = find_edge()
    if not edge:
        return False
    url = start_server() if _server is None else f"http://127.0.0.1:{_server.effective_port}/"
    subprocess.Popen([
        edge, f"--app={url}", f"--user-data-dir={APP_DIR / 'edge-profile'}",
        "--no-first-run", "--no-default-browser-check", "--window-size=1280,860",
    ]).wait()
    return True


def main():
    if FROZEN:
        send_output_to_log()
    if "--refresh-jobs" in sys.argv:
        try:
            refresh_jobs()
        except Exception:
            traceback.print_exc()
        return
    if "--check" in sys.argv:
        result = check()
        sys.stdout.flush()
        os._exit(result)
    if os.name == "nt":
        # Its own identity for the taskbar, so it shows the logo (and groups its windows) as UM Job Helper.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("UMJobHelper.App")
    if already_running():
        return
    try:
        run_in_native_window()
    except Exception:
        traceback.print_exc()
        try:
            if os.name != "nt":
                message_box(f"UM Job Helper couldn't open its window. Details are in {LOG_FILE}")
            elif not run_in_edge_app():
                message_box("UM Job Helper needs Microsoft Edge's WebView2 (included with Windows 11 and "
                            "current Windows 10) or Microsoft Edge. Please install Microsoft Edge and try again.")
        except Exception:
            traceback.print_exc()
            message_box(f"UM Job Helper couldn't start. Details are in {LOG_FILE}")
    finally:
        stop_server()
        sys.stdout and sys.stdout.flush()
        os._exit(0)     # make sure nothing keeps the server (or the program) alive after the window closes


if __name__ == "__main__":
    main()
