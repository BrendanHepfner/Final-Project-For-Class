"""Run the full refresh (`manage.py refresh_jobs`) as its own process.

Downloading and indexing 30,000 postings keeps Python busy. On a thread of the web server
it would slow every page down; in another process it doesn't. The process has a lower
priority, and stops when the server does.
"""
import os
import subprocess
import sys
import threading
import time

from django.conf import settings

PARENT_VARIABLE = "UMJOBHELPER_PARENT_PID"


def command():
    if getattr(sys, "frozen", False):  # the .exe runs itself (see launcher.py)
        return [sys.executable, "--refresh-jobs"]
    return [sys.executable, str(settings.BASE_DIR / "manage.py"), "refresh_jobs"]


def start():
    """Start the refresh. Returns the process (subprocess.Popen)."""
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": settings.SETTINGS_MODULE, PARENT_VARIABLE: str(os.getpid())}
    env.pop("RUN_MAIN", None)  # Django's "I'm the development server" mark
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    return subprocess.Popen(
        command(), cwd=settings.BASE_DIR, env=env, creationflags=flags,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        # Problems go to the server's console. The .exe has none; there the child opens the log file.
        stderr=subprocess.DEVNULL if getattr(sys, "frozen", False) else None,
    )


def exit_with_parent():
    """In the started process: quit as soon as the server does. Does nothing in a normal
    `manage.py refresh_jobs`."""
    parent = os.environ.get(PARENT_VARIABLE, "")
    if parent.isdigit():
        threading.Thread(target=_watch, args=(int(parent),), name="parent-watch", daemon=True).start()


def _watch(parent):
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(0x00100000, False, parent)  # SYNCHRONIZE
        if handle:
            kernel32.WaitForSingleObject(ctypes.c_void_p(handle), 0xFFFFFFFF)  # until it exits
    else:
        while os.getppid() == parent:
            time.sleep(1)
    os._exit(0)  # SQLite undoes a half-finished transaction
