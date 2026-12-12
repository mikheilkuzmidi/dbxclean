# Setup

For the browser app, follow [web app setup](docs/web-app.md). It covers installation, local folders, Dropbox credentials, automatic token renewal, review and recovery.

## Standalone CLI

Use a macOS or Linux terminal with Python 3.10 or newer and Git. Choose one installation method.

```bash
pipx install 'git+https://github.com/mikheilkuzmidi/dbxclean.git'
```

Or use uv.

```bash
uv tool install 'git+https://github.com/mikheilkuzmidi/dbxclean.git'
```

To install a local checkout including uncommitted edits, run `pipx install .` or `uv tool install .` from its root. For an editable development install, activate a virtual environment and run `python -m pip install -e .`.

Check the command with `dbxclean --help` and launch it with `dbxclean`. After confirming a move, restore quarantined files from any working directory with the command below.

```bash
dbxclean --restore /path/to/chosen/directory
```

The [verification steps](README.md#verification) use disposable files and need no Dropbox credentials.
