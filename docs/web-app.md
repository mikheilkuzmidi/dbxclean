# dbxclean web app

The web app scans Dropbox metadata or a local directory, shows exact duplicate groups, and lets you move reviewed files into recovery. Similar-image analysis is optional. The frontend is React and the backend is FastAPI with a SQLite cache.

## Start in local mode without Dropbox credentials

Use Python 3.12 for the pinned backend dependencies and Node.js 24 for Vite. Run these commands from the repository root.

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r backend/requirements.txt
npm --prefix frontend ci
```

Create `backend/.env` with a disposable directory you own.

```env
STORAGE_MODE=local
LOCAL_ROOT=/absolute/path/to/files
DATABASE_URL=sqlite:///./dbxclean.db
```

Start the backend and frontend in separate terminals.

```bash
. .venv/bin/activate
cd backend
python -m app.main
```

```bash
cd frontend
npm run dev
```

Open the URL printed by Vite, usually `http://localhost:3000`. Set `LOCAL_ROOT` before starting the backend. Local mode requires an explicit directory.

## Dropbox mode

Create an app in the [Dropbox App Console](https://www.dropbox.com/developers/apps) with access to the folders you intend to review. Enable `account_info.read` for the connection check, `files.metadata.read` for scans, `files.content.read` for image previews and `files.content.write` for moves and restores. Authorize the app after setting these permissions.

Use one of the configurations below in `backend/.env` and restart the backend. Keep tokens and app secrets out of source control, frontend settings, screenshots and logs. Use a separate SQLite database for each storage root or account so review and recovery records stay with that location.

### Single access token

Generate an access token in the app's OAuth 2 settings. Replace it when it expires. Leave `DROPBOX_REFRESH_TOKEN` unset.

```env
STORAGE_MODE=dropbox
DROPBOX_ACCESS_TOKEN=your_access_token
DATABASE_URL=sqlite:///./dropbox.db
```

### Automatic renewal

1. Obtain a refresh token once through an OAuth authorization code flow with `token_access_type="offline"`. A generated access token cannot be used as a refresh token. This initial authorization needs a live account.
2. For a local app, follow the [SDK's PKCE example](https://github.com/dropbox/dropbox-sdk-python/blob/v12.2.4/example/oauth/commandline-oauth-pkce.py). Use `DropboxOAuth2FlowNoRedirect(app_key, use_pkce=True, token_access_type="offline")`, open the URL from `flow.start()`, then exchange the approval code with `flow.finish(code)` on the same instance. Store the returned `refresh_token` privately. The example uses the token in memory.
3. Set the matching app key and refresh token. For an authorization flow using a client secret instead of PKCE, also set `DROPBOX_APP_SECRET` to the same app's secret.

```env
STORAGE_MODE=dropbox
DROPBOX_APP_KEY=your_app_key
DROPBOX_REFRESH_TOKEN=your_refresh_token
# DROPBOX_APP_SECRET=your_app_secret
DATABASE_URL=sqlite:///./dropbox.db
```

The [Dropbox SDK](https://github.com/dropbox/dropbox-sdk-python/blob/v12.2.4/dropbox/dropbox_client.py) obtains the first access token on demand and renews it as needed, including during pagination. Access tokens stay in memory. A configured refresh token takes precedence over a static token. If renewal fails, check the app key and grant, reauthorize revoked access and restart the backend. There is no fallback to another account. Local mode ignores Dropbox credentials.

From the repository root, `python backend/scripts/check_requirements.py` checks the file and required settings without authenticating. Only a live connection can establish whether the grant and permissions work.

### Scanning

The default scan follows Dropbox metadata pages and groups exact duplicates by Dropbox content hash. It does not download file contents. Turn on similar-image analysis to read images or thumbnails for perceptual comparison. Local mode reads file contents to hash them. Duplicate results load 100 groups at a time in the browser.

## Review and recovery

On the Dashboard, start a scan and wait until the job completes. Review the Duplicates or Similar Images page. A recommended file in each group is protected. Select at most 100 other files and confirm the move. The server checks the selection and current metadata before doing anything. Unknown, changed, and protected files are rejected.

The size of extra copies excludes one file per exact group. The selected size counts only checked files. Similar-image groups can contain exact copies, so their totals are separate. KiB, MiB and GiB use powers of 1024. These sizes describe file contents. The app does not measure disk space freed or changes in Dropbox quota.

The Recovery page lists moved files and can restore them to their original paths. In local mode, files stay in `.dbxclean-quarantine/web` and continue to use disk space. In Dropbox mode, files go to Dropbox Deleted files and can be restored only within the [account's retention period](https://help.dropbox.com/account-settings/data-retention-policy). Restoration refuses to replace an existing file. A failure is shown for each path.

The All Files page offers naming suggestions. A rename is checked against the scan, and an existing destination is never overwritten.

## API and verification

Relevant routes are `POST /api/scan`, `GET /api/jobs/{id}`, `GET /api/duplicates?limit=100&offset=0`, `GET /api/similar`, `POST /api/trash`, `GET /api/recovery`, `POST /api/restore`, and `POST /api/rename`. `POST /api/delete` is a compatibility alias for `/api/trash`. It does not perform an irreversible local delete. Move, restore, and rename requests require `confirm=true`.

Duplicate groups, duplicate statistics and scan jobs report `extra_copy_bytes`. Similar-image statistics report `other_image_bytes`, excluding each group's recommended image. These replace the former `space_can_save*` and `space_wasted_*` estimates. Update the frontend and backend together. Rescan to replace historical estimates that included similar images.

Follow [verification](../README.md#verification) to install pytest and run `./verify.sh` from the repository root. The tests use disposable files and a simulated Dropbox client. A separate 700,000-entry metadata scan is available with `PYTHONPATH=src python -m backend.tests.large_scan_check`. No live Dropbox-account result is claimed by these checks.
