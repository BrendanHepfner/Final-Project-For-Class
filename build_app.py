"""Builds the desktop app for whichever system you run it on, then packs it into one file:

    Windows   UMJobHelper-windows.zip
    macOS     UMJobHelper-macos.zip
    Linux     UMJobHelper-linux.tar.gz

    python build_app.py            (after pip install -r requirements.txt -r requirements-exe.txt)

GitHub Actions runs this on all three (.github/workflows/release.yml). A program can only be
built on the system it is for.
"""
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
APP = DIST / "UMJobHelper"
MAC_APP = DIST / "UMJobHelper.app"
# Your own data, which must never be shared. Removed from the build before it is packed.
PRIVATE = ["db.sqlite3", "db.sqlite3-wal", "db.sqlite3-shm", "match_index.npz", "secret_key.txt",
           "UMJobHelper.log", "media", "models", "webview-data", "edge-profile"]


def pyinstaller_arguments():
    args = [
        "launcher.py", "--name", "UMJobHelper", "--noconfirm", "--clean",
        "--windowed",  # no black command window (the program prints to UMJobHelper.log instead)
        # the templates and static files (CSS, JS, icons) go inside the program
        "--add-data", f"templates{os.pathsep}templates",
        "--add-data", f"static{os.pathsep}static",
    ]
    # Parts PyInstaller can't find on its own: our apps (Django loads them by name),
    # WhiteNoise (named in settings_exe.py) and huggingface_hub (downloads the matching model).
    for name in ("accounts", "jobfinder", "documents", "django_project", "whitenoise", "huggingface_hub"):
        args += ["--collect-submodules", name]
    for name in ("accounts", "jobfinder", "documents"):  # their non-Python files, like companies.json
        args += ["--collect-data", name]
    # The window library, and the semantic matching model's code. The model itself is not
    # bundled: refresh_jobs downloads it.
    for name in ("webview", "model2vec", "model2vec_rs", "tokenizers"):
        args += ["--collect-all", name]
    for name in ("model2vec", "huggingface_hub"):
        args += ["--copy-metadata", name]

    if sys.platform == "win32":
        args += ["--icon", "static/icons/app.ico"]
    elif sys.platform == "darwin":
        args += ["--icon", "static/icons/apple-touch-icon.png",  # Pillow turns it into a Mac icon
                 "--osx-bundle-identifier", "edu.umt.umjobhelper"]
    else:  # Linux draws the window with Qt
        args += ["--collect-all", "qtpy", "--hidden-import", "PyQt6.QtWebEngineWidgets",
                 "--hidden-import", "PyQt6.QtWebChannel"]
    return args


def remove_private_files():
    for folder in (APP, APP / "_internal", MAC_APP / "Contents" / "MacOS",
                   MAC_APP / "Contents" / "Resources", MAC_APP / "Contents" / "Frameworks"):
        for name in PRIVATE:
            path = folder / name
            if path.is_dir() and name in ("media", "webview-data", "edge-profile"):
                shutil.rmtree(path)
            elif path.is_file():
                path.unlink()
    # The model2vec package has its own "models" folder, so only the one next to the program goes.
    if (APP / "models").is_dir():
        shutil.rmtree(APP / "models")


def pack():
    if sys.platform == "win32":
        return Path(shutil.make_archive(str(ROOT / "UMJobHelper-windows"), "zip", DIST, "UMJobHelper"))
    if sys.platform == "darwin":
        target = ROOT / "UMJobHelper-macos.zip"
        target.unlink(missing_ok=True)
        # ditto keeps the links and permissions inside a Mac app; a plain zip breaks it.
        subprocess.run(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(MAC_APP), str(target)],
                       check=True)
        return target
    target = ROOT / "UMJobHelper-linux.tar.gz"
    with tarfile.open(target, "w:gz") as archive:  # keeps "this file can be run"
        archive.add(APP, arcname="UMJobHelper")
    return target


def main():
    os.chdir(ROOT)
    subprocess.run([sys.executable, "-m", "PyInstaller", *pyinstaller_arguments()], check=True)
    remove_private_files()
    print(f"\nDone: {pack().name}")


if __name__ == "__main__":
    main()
