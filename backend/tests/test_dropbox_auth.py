"""Exercise the pinned SDK with an in-memory HTTP transport only."""

import json
import threading
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from fastapi.testclient import TestClient

from backend.app import dropbox_client, main
from backend.app.config import settings
from backend.app.dropbox_client import DropboxClient, DropboxRequestError

ACCESS = "test-static-access"
REFRESH = "test-refresh-grant"
KEY = "test-key"
SECRET = "test-secret"
PAGE = {"entries": [], "has_more": False, "cursor": "done"}


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("Unexpected network request")

    monkeypatch.setattr(requests.Session, "send", offline)
    monkeypatch.setattr(dropbox_client, "_worker", threading.local())
    for field in ("access_token", "refresh_token", "app_key", "app_secret"):
        monkeypatch.setattr(settings, "dropbox_" + field, None)
    monkeypatch.setattr(settings, "storage_mode", "dropbox")


def response(status, payload):
    result = requests.Response()
    result.status_code = status
    result.headers["content-type"] = "application/json"
    result._content = json.dumps(payload).encode()
    return result


@pytest.mark.parametrize("secret", [None, SECRET])
def test_sdk_refresh_and_retry_expired_token(monkeypatch, secret):
    settings.dropbox_access_token = ACCESS
    settings.dropbox_refresh_token = REFRESH
    settings.dropbox_app_key = KEY
    settings.dropbox_app_secret = secret
    grants, authorizations = [], []

    def send(session, request, **kwargs):
        if urlsplit(request.url).path == "/oauth2/token":
            grants.append(parse_qs(request.body))
            return response(200, {"access_token": f"issued-{len(grants)}", "expires_in": 14400})
        assert request.url.endswith("/files/list_folder")
        authorizations.append(request.headers["Authorization"])
        if len(authorizations) == 2:
            return response(401, {"error": {".tag": "expired_access_token"}})
        return response(200, PAGE)

    monkeypatch.setattr(requests.Session, "send", send)
    client = DropboxClient()
    assert not grants
    assert client.list_folder() == []
    assert DropboxClient().list_folder() == []
    assert client.list_folder() == []
    expected = {"grant_type": ["refresh_token"], "refresh_token": [REFRESH], "client_id": [KEY]}
    if secret:
        expected["client_secret"] = [secret]
    assert grants == [expected, expected]
    assert authorizations == ["Bearer issued-1", "Bearer issued-1", "Bearer issued-2", "Bearer issued-2"]


def test_sdk_refresh_before_expiration(monkeypatch):
    settings.dropbox_app_key = KEY
    settings.dropbox_refresh_token = REFRESH
    issued = []

    def send(session, request, **kwargs):
        if request.url.endswith("/oauth2/token"):
            issued.append(f"issued-{len(issued)}")
            return response(200, {"access_token": issued[-1], "expires_in": 1})
        assert request.headers["Authorization"] == "Bearer " + issued[-1]
        return response(200, PAGE)

    monkeypatch.setattr(requests.Session, "send", send)
    client = DropboxClient()
    assert client.list_folder() == []
    assert client.list_folder() == []
    assert len(issued) == 2


def test_static_and_explicit_tokens_never_request_refresh(monkeypatch):
    settings.dropbox_access_token = ACCESS
    headers = []

    def send(session, request, **kwargs):
        assert request.url.endswith("/files/list_folder")
        headers.append(request.headers["Authorization"])
        return response(200, PAGE)

    monkeypatch.setattr(requests.Session, "send", send)
    assert DropboxClient().list_folder() == []
    settings.dropbox_refresh_token = REFRESH
    assert DropboxClient("explicit").list_folder() == []
    assert headers == ["Bearer " + ACCESS, "Bearer explicit"]


@pytest.mark.parametrize("config", [
    {},
    {"access_token": "    "},
    {"access_token": "your_dropbox_access_token_here"},
    {"app_key": KEY, "app_secret": SECRET},
    {"refresh_token": REFRESH, "access_token": ACCESS},
    {"refresh_token": REFRESH, "app_key": "   "},
    {"refresh_token": REFRESH, "app_key": KEY, "app_secret": "bad secret"},
])
def test_bad_configuration_never_connects_or_discloses_values(config):
    for name, value in config.items():
        setattr(settings, "dropbox_" + name, value)
    result = TestClient(main.app).get("/api/connection")
    assert result.status_code == 400
    assert "DROPBOX_" in result.text
    for value in config.values():
        if value.strip():
            assert value not in result.text + repr(settings)


def test_local_mode_ignores_incomplete_dropbox_configuration(monkeypatch, tmp_path):
    settings.storage_mode = "local"
    settings.dropbox_refresh_token = REFRESH
    monkeypatch.setattr(settings, "local_root", str(tmp_path))
    result = TestClient(main.app).get("/api/connection")
    assert result.json()["account_id"] == "local"


@pytest.mark.parametrize("failure", ["invalid_grant", "invalid_client", "timeout", "malformed"])
def test_failed_renewal_is_safe_for_ui_and_background_scan(
    failure, monkeypatch, caplog, capsys, tmp_path
):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from backend.app import database
    from backend.app.models import Base, AnalysisJob

    settings.dropbox_access_token = ACCESS
    settings.dropbox_refresh_token = REFRESH
    settings.dropbox_app_key = KEY
    settings.dropbox_app_secret = SECRET
    sensitive = " ".join([ACCESS, REFRESH, KEY, SECRET])
    calls = []

    def send(session, request, **kwargs):
        calls.append(urlsplit(request.url).path)
        if failure == "timeout":
            raise requests.Timeout(sensitive)
        if failure == "malformed":
            return response(200, {"access_token": sensitive, "expires_in": sensitive})
        return response(400, {"error": failure, "error_description": sensitive})

    monkeypatch.setattr(requests.Session, "send", send)
    result = TestClient(main.app).get("/api/connection")
    assert result.json()["connected"] is False
    assert result.json()["error"]
    engine = create_engine(f"sqlite:///{tmp_path / 'scan.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(database, "SessionLocal", factory)
    with factory() as db:
        job = AnalysisJob(status="pending")
        db.add(job)
        db.commit()
        main.run_scan_job(job.id, "", True, False)
        db.refresh(job)
        assert job.status == "failed"
        assert job.error_message
        stored = job.error_message
    with pytest.raises(DropboxRequestError) as exc:
        DropboxClient().path_exists("/report.pdf")
    assert calls == ["/oauth2/token"] * 3
    captured = capsys.readouterr()
    for value in (ACCESS, REFRESH, KEY, SECRET):
        assert value not in result.text + stored + str(exc.value) + caplog.text + captured.out + captured.err


def test_sdk_download_arguments_and_thumbnail_response(monkeypatch):
    from unittest.mock import Mock

    sdk = Mock()
    sdk.files_download.return_value = (None, SimpleNamespace(content=b"part"))
    sdk.files_get_thumbnail_v2.return_value = (None, SimpleNamespace(content=b"thumb"))
    monkeypatch.setattr("dropbox.Dropbox", lambda **kwargs: sdk)
    client = DropboxClient(ACCESS)
    assert client.download_file_partial("/file", 10, 4) == b"part"
    sdk.files_download.assert_called_once_with("/file", extra_headers={"Range": "bytes=10-13"})
    assert client.get_thumbnail("/lake.jpg") == b"thumb"


def test_recovery_move_requires_reviewed_revision_on_the_wire(monkeypatch):
    requests_sent = []

    def send(session, request, **kwargs):
        requests_sent.append((urlsplit(request.url).path, json.loads(request.body)))
        return response(409, {"error": {".tag": "path_lookup", "path_lookup": {".tag": "not_found"}}})

    monkeypatch.setattr(requests.Session, "send", send)
    client = DropboxClient(ACCESS)
    with pytest.raises(ValueError, match="revision"):
        client.delete_file("/report.pdf", "")
    assert not requests_sent
    with pytest.raises(DropboxRequestError):
        client.delete_file("/report.pdf", "a123456789")
    assert requests_sent == [
        ("/2/files/delete_v2", {"path": "/report.pdf", "parent_rev": "a123456789"})
    ]
