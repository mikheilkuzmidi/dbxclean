# dbxclean

dbxclean finds exact duplicates and lets you review what to set aside. Use the keyboard-driven CLI for local files or the web app for local folders and Dropbox.

The **Extra copies** total excludes one file per exact duplicate group. Three identical 10 MiB files count as 20 MiB of extra copies. Moving them into local quarantine frees no disk space. Dropbox recovery follows the account's retention period. dbxclean does not measure changes in Dropbox quota.

## Command line interface

Use Python 3.10 or newer in a macOS or Linux terminal. The CLI has no third-party runtime dependencies. With Git installed, choose one of these commands to install directly from the repository.

With [pipx](https://pipx.pypa.io/)

```bash
pipx install 'git+https://github.com/mikheilkuzmidi/dbxclean.git'
```

With [uv](https://docs.astral.sh/uv/guides/tools/)

```bash
uv tool install 'git+https://github.com/mikheilkuzmidi/dbxclean.git'
```

Run `dbxclean` in a terminal. If your shell cannot find it, run `pipx ensurepath` or `uv tool update-shell` for the installer you used and reopen the terminal.

### Terminal controls

Use `dbxclean --help` (`-h`) for usage and `dbxclean --version` (`-v`) for the bare version number. Both work without opening a session or scanning files. The interactive display inherits the terminal background, with cyan for focus, green for success and yellow for warnings. Set `NO_COLOR=1` to turn off colour.

![Directory selection, duplicate review, quarantine, and restore](docs/dbxclean.gif)

The recording shows a real terminal and a disposable folder of 28 files in five duplicate groups.

Choose a directory with the arrow keys. Right opens a folder, Left goes up, and Enter on **Scan this folder** starts the scan. The CLI checks sizes before comparing SHA-256 hashes. Press Space to select groups or `a` to select every group, then Enter to review the move. Left and Right choose which copy of the highlighted group is kept. Esc goes back a step. Scanning and review leave every file in place.

By default each group keeps the copy whose name does not look like a duplicate, such as `photo copy.jpg`, `report (1).pdf` or `clip backup.mov`, then the shallowest path. The confirmation lists the files that will move. After confirmation, the CLI moves the selected extras into `.dbxclean-quarantine` under the chosen directory and logs each move.

```bash
dbxclean --restore /path/to/chosen/directory
```

With no directory argument, `--restore` uses the current directory. Restoration refuses to overwrite an occupied path.

## Web app

The React and FastAPI app scans a local folder without credentials or connects to Dropbox with a single access token or [automatic renewal](docs/web-app.md#automatic-renewal). The default Dropbox scan compares content hashes from paginated metadata without downloading file contents. Local scans read file contents. Optional similar-image analysis reads images or thumbnails. Similar images can overlap exact duplicates, so their sizes are reported separately.

**Duplicates** shows the recommended copy, file paths and the size of your selection. Review the selection before confirming a move. The server rejects stale, unrelated or protected files.

![Duplicates page with five groups, protected copies and four selected files totalling 5.36 MiB](docs/duplicates.png)

**Recovery** restores selected files to their original paths without overwriting existing files. Local files stay in `.dbxclean-quarantine/web`. Dropbox stores deleted files for a limited time and restores a recorded revision while available.

![Recovery page with two files selected for restoration](docs/recovery.png)

See [web setup](docs/web-app.md), [local mode](LOCAL_MODE.md) and [safety rules](SAFETY.md).

## Verification

Use Python 3.12 and Node.js 24 for the full suite. From the repository root, run the following in a virtual environment.

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r backend/requirements.txt pytest
npm --prefix frontend ci
./verify.sh
```

The script runs the CLI and backend tests, frontend lint, frontend tests and the production build. Run the separate 700,000-entry synthetic metadata scan with the same environment.

```bash
PYTHONPATH=src python -m backend.tests.large_scan_check
```

Tests use disposable files and simulated responses, including the Dropbox SDK's token exchange. They do not exercise a live Dropbox account.

## CI and releases

Branch pushes and pull requests run the full suite, the large scan, a Python 3.10 CLI check and package checks. A new stable version tag matching `pyproject.toml` runs the same checks before creating a GitHub Release with the CLI wheel and source distribution. See [release checks and procedure](docs/releases.md).

## License

MIT. See [LICENSE](LICENSE).
