#!/usr/bin/env bash
# Run from the project root with Python 3.12, build and twine.
set -euo pipefail

version=$(python -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')
if [[ -n "${1:-}" && ( "$1" != "v$version" || ! "$1" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ) ]]; then
    echo "Expected a stable version tag matching v$version" >&2
    exit 1
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
python -m build --outdir "$work/packages"
wheel="$work/packages/dbxclean-$version-py3-none-any.whl"
source_package="$work/packages/dbxclean-$version.tar.gz"
python -m twine check --strict "$wheel" "$source_package"

python -m venv "$work/env"
"$work/env/bin/python" -m pip install --no-index --no-deps "$wheel"
"$work/env/bin/python" -I -c '
from importlib.metadata import requires, version
import dbxclean
if dbxclean.__version__ != version("dbxclean"):
    raise SystemExit("CLI version does not match the installed package")
if requires("dbxclean"):
    raise SystemExit("The CLI must have no runtime dependencies")
'
"$work/env/bin/dbxclean" --help
"$work/env/bin/dbxclean" --restore "$work"

mkdir -p dist
cp "$wheel" "$source_package" dist/
