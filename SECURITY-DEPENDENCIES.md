# Dependency security maintenance

The backend requirements include the complete Python 3.12 dependency resolution, including transitive security updates. Maintain direct dependencies in `backend/requirements.in`, then regenerate `backend/requirements.txt` with:

```sh
uv pip compile --no-build --python-version 3.12 --universal backend/requirements.in --output-file backend/requirements.txt
```

Validation on 2026-10-26: 19 passed: CLI safety plus simulated Dropbox pagination, local image analysis, quarantine/restore API flows. zero findings in complete 45-package universal resolution.

Source references: [uv resolution](https://docs.astral.sh/uv/pip/compile/), [OSV database](https://osv.dev/), [Pillow security releases](https://pillow.readthedocs.io/en/stable/releasenotes/).

Removed the unused `python-jose` dependency. The supported Dropbox SDK and Stone releases no longer need the vulnerable `pkg_resources`/old setuptools compatibility constraint.

## Deprecations on Python 3.12

FastAPI re-exports [Starlette's test client](https://github.com/Kludex/starlette/blob/1.10.0/starlette/testclient.py#L22-L41). Use the pinned `httpx2` transport to avoid its deprecated `httpx` fallback. This affects in-process API tests. The Dropbox SDK uses Requests.

The offline renewal tests exercise two calls to [`datetime.utcnow()`, deprecated in Python 3.12](https://docs.python.org/3.12/library/datetime.html#datetime.datetime.utcnow). Dropbox SDK 12.2.4 uses it to [check the expiration window](https://github.com/dropbox/dropbox-sdk-python/blob/v12.2.4/dropbox/dropbox_client.py#L406-L419) and [set the new expiration](https://github.com/dropbox/dropbox-sdk-python/blob/v12.2.4/dropbox/dropbox_client.py#L473-L477). These calls also run during real token renewal.

Version [12.2.5](https://github.com/dropbox/dropbox-sdk-python/blob/v12.2.5/dropbox/dropbox_client.py#L444-L518) still uses both calls. Keep the SDK responsible for token expiry, retries and refresh. When a stable fix is available, update the pin and rerun the offline tests with deprecations treated as errors.

```sh
DATABASE_URL=sqlite:// PYTHONPATH=src python -m pytest -q -W error backend/tests/test_dropbox_auth.py
```
