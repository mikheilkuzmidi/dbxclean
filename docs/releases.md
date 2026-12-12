# CLI releases

[CI](../.github/workflows/ci.yml) runs on branch pushes and pull requests. It runs the full verification suite with the 700,000-entry metadata scan, tests the installed CLI on Python 3.10, and checks the wheel and source distribution. The web app uses Python 3.12 and Node.js 24 in CI.

## Check locally

After [installing the test dependencies](../README.md#verification), run these commands in the repository root with the virtual environment active.

```bash
DBXCLEAN_LARGE_SCAN=1 ./verify.sh
python -m pip install build twine
./scripts/check-package.sh
```

The packaging script builds a source distribution and a wheel from it, checks both with Twine, installs the wheel without dependencies in a temporary environment and runs `dbxclean --help` and an empty restore. The checked files are copied to `dist/`. Pass the intended tag as the first argument to check the version without creating a tag.

```bash
version=$(python -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')
./scripts/check-package.sh "v$version"
actionlint .github/workflows/*.yml
```

Install [actionlint](https://github.com/rhysd/actionlint) separately for workflow validation. Dependency installs and isolated builds may fetch packages. These local checks do not contact Dropbox, run hosted Actions, create a Git tag or publish anything.

## Publish a reviewed version

1. Choose a new stable `MAJOR.MINOR.PATCH` version in `pyproject.toml` and `src/dbxclean/__init__.py`. Merge the reviewed change and wait for CI on that commit.
2. When ready to publish, create and push a single new tag named `vMAJOR.MINOR.PATCH` on that commit. Pushing the tag requests publication.
3. The [release workflow](../.github/workflows/release.yml) calls CI on the tagged code. A version mismatch or a failed job blocks publication. Only the final job has write access. It checks that the remote tag still resolves to the tested commit and attaches the checked packages to a GitHub Release with generated notes.
4. Check the release notes and both attachments on GitHub. The workflow does not upload to PyPI or deploy the web app.

If a job fails, inspect its logs before retrying. For a code change, use a new version and tag. Do not move a published tag.
