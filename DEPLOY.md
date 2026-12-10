# Releasing the app and putting the download website online

There are two parts, both in this repository:

| Part | What it is | Files |
|---|---|---|
| Desktop app | The job helper itself, for Windows, macOS and Linux | `launcher.py`, `build_app.py`, `.github/workflows/release.yml` |
| Download website | One public page with the download buttons (HTML, CSS, JavaScript) | `site/`, `.github/workflows/pages.yml` |

GitHub builds the app, and GitHub Pages hosts the website. The website's buttons point at the newest
GitHub release, so a new release needs no change to the website.

## First time

1. **Get the code onto `main`.** Commit, push your branch and merge a pull request.
2. **Try the builds.** On GitHub: Actions tab, **Release**, **Run workflow**. All three should
   turn green (about 15 minutes). This publishes nothing.
3. **Make the repository public** (its owner does this): Settings, General, Danger Zone,
   Change visibility. Everything in the repository, including its history, becomes visible.
4. **Publish the first release:**

   ```
   git checkout main
   git pull
   git tag v1.0.0
   git push origin v1.0.0
   ```

   When the Actions run finishes, the three downloads are on the repository's Releases page.
5. **Put the website online** (the repository's owner does this once): Settings, Pages, under
   **Source** choose **GitHub Actions**. Then open the Actions tab, **Website**, **Run workflow**.
   The site appears at https://brendanhepfner.github.io/Final-Project-For-Class/

## Later releases

Merge your changes into `main`, then tag a new number (`v1.0.1`, `v1.1.0`, ...) and push the
tag. The website updates itself whenever `main` changes.

## Try it on your computer

The website: open `site/index.html` in a browser.

The Windows app (makes `UMJobHelper-windows.zip`):

```
.venv\Scripts\python.exe -m pip install -r requirements-exe.txt
.\build_exe.bat
```

## Good to know

- The apps aren't signed with a paid certificate, so Windows and macOS ask the user to confirm
  the first time. The website explains how.
- The macOS build is for Apple silicon Macs (late 2020 or newer).
- GitHub Pages is free for public repositories.
