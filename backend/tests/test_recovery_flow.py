"""Credential-free end-to-end checks through the running API."""

from io import BytesIO

import httpx2
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app import database, main
from backend.app.local_client import LocalClient
from backend.app.models import Base, RecoveryRecord


@pytest.fixture
def app_client(monkeypatch, tmp_path):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(main.settings, "storage_mode", "local")
    monkeypatch.setattr(main.settings, "local_root", str(tmp_path))

    def get_db():
        with factory() as session:
            yield session

    main.app.dependency_overrides[main.get_db] = get_db
    main.app.dependency_overrides[main.get_dropbox_client] = lambda: LocalClient(str(tmp_path))
    with TestClient(main.app) as client:
        yield client, tmp_path
    main.app.dependency_overrides.clear()


def scan(client, images=False):
    result = client.post("/api/scan", json={"analyze_images": images})
    assert result.status_code == 200, result.text
    job = client.get(f"/api/jobs/{result.json()['job_id']}").json()
    assert job["status"] == "completed", job
    return job


def test_httpx2_client_handles_a_scan_after_a_rejected_request(app_client):
    client, root = app_client
    (root / "notes.txt").write_text("local file")

    with client.stream("POST", "/api/scan", json={"path": []}) as rejected:
        assert isinstance(rejected, httpx2.Response)
        assert rejected.status_code == 422

    assert rejected.is_closed
    assert scan(client)["processed_files"] == 1


def test_local_scan_review_quarantine_and_restore(app_client):
    client, root = app_client
    (root / "one.txt").write_bytes(b"matching payload")
    (root / "two.txt").write_bytes(b"matching payload")
    (root / "other.txt").write_bytes(b"unrelated")
    scan(client)
    groups = client.get("/api/duplicates").json()["groups"]
    assert len(groups) == 1
    keeper = groups[0]["recommended_keep"]
    removable = next(file["path"] for file in groups[0]["files"] if not file["is_recommended"])
    assert client.post("/api/trash", json={"paths": [keeper], "confirm": True}).status_code == 409
    assert client.post("/api/trash", json={"paths": ["/other.txt"], "confirm": True}).status_code == 409
    assert client.post("/api/trash", json={"paths": [removable, removable], "confirm": True}).status_code == 400
    assert client.post("/api/trash", json={"paths": [removable]}).json()["preview"]
    assert (root / removable.lstrip("/")).exists()

    keeper_file = root / keeper.lstrip("/")
    keeper_file.write_bytes(b"changed keeper")
    assert client.post("/api/trash", json={"paths": [removable], "confirm": True}).status_code == 409
    keeper_file.write_bytes(b"matching payload")

    (root / removable.lstrip("/")).write_bytes(b"changed content")
    assert client.post("/api/trash", json={"paths": [removable], "confirm": True}).status_code == 409
    (root / removable.lstrip("/")).write_bytes(b"matching payload")
    result = client.post("/api/delete", json={"paths": [removable], "confirm": True})
    assert result.status_code == 200, result.text
    assert result.json()["trashed_count"] == 1
    assert not (root / removable.lstrip("/")).exists()
    assert (root / keeper.lstrip("/")).read_bytes() == b"matching payload"
    recovery = client.get("/api/recovery").json()["files"]
    assert len(recovery) == 1
    record_id = recovery[0]["id"]

    destination = root / removable.lstrip("/")
    destination.write_bytes(b"new unrelated data")
    refused = client.post("/api/restore", json={"ids": [record_id], "confirm": True})
    assert refused.json()["failed_count"] == 1
    assert destination.read_bytes() == b"new unrelated data"
    destination.unlink()
    restored = client.post("/api/restore", json={"ids": [record_id], "confirm": True})
    assert restored.json()["restored_count"] == 1, restored.text
    assert destination.read_bytes() == b"matching payload"
    assert client.get("/api/recovery").json()["files"] == []
    assert len(client.get("/api/duplicates").json()["groups"]) == 1


def test_interrupted_local_move_remains_recoverable(app_client):
    client, root = app_client
    (root / "one.txt").write_bytes(b"same")
    (root / "two.txt").write_bytes(b"same")
    scan(client)
    group = client.get("/api/duplicates").json()["groups"][0]
    candidate = next(f["path"] for f in group["files"] if not f["is_recommended"])
    local = LocalClient(str(root))
    with database.SessionLocal() as db:
        record = RecoveryRecord(
            backend="local", original_path=candidate,
            recovery_path=str(local.quarantine_path(candidate, "interrupted")),
            status="pending", size=4,
        )
        db.add(record)
        db.commit()
        record_id = record.id
    local.trash_file(candidate, "interrupted")

    recovery = client.get("/api/recovery").json()["files"]
    assert [item["id"] for item in recovery] == [record_id]
    assert client.get("/api/stats").json()["duplicates"]["extra_copy_bytes"] == 0
    restored = client.post("/api/restore", json={"ids": [record_id], "confirm": True})
    assert restored.json()["restored_count"] == 1, restored.text
    assert (root / candidate.lstrip("/")).read_bytes() == b"same"


def test_local_path_validation_and_no_overwrite(app_client):
    _, root = app_client
    local = LocalClient(str(root))
    with pytest.raises(ValueError):
        local.get_file_metadata("/../sibling/file.txt")
    (root / "a.txt").write_text("a")
    (root / "b.txt").write_text("b")
    with pytest.raises(FileExistsError):
        local.move_file("/a.txt", "/b.txt")
    assert (root / "a.txt").read_text() == "a"
    assert (root / "b.txt").read_text() == "b"
    (root / "alias.txt").symlink_to(root / "a.txt")
    with pytest.raises(ValueError):
        local.get_file_metadata("/alias.txt")


def test_naming_response_and_rename_conflict(app_client):
    client, root = app_client
    (root / "IMG_0001.jpg").write_bytes(b"image bytes")
    scan(client)
    suggestions = client.get("/api/naming/suggestions").json()["suggestions"]
    suggestion = next(item for item in suggestions if item["path"] == "/IMG_0001.jpg")
    assert suggestion["current_name"] == "IMG_0001.jpg"
    assert suggestion["suggested_name"].endswith(".jpg")
    target = "/" + suggestion["suggested_name"]
    (root / target.lstrip("/")).write_bytes(b"existing data")
    blocked = client.post("/api/rename", json={
        "operations": [{"from": suggestion["path"], "to": target}],
        "confirm": True,
    })
    assert blocked.json()["failed_count"] == 1
    assert (root / target.lstrip("/")).read_bytes() == b"existing data"
    (root / target.lstrip("/")).unlink()
    moved = client.post("/api/rename", json={
        "operations": [{"from": suggestion["path"], "to": target}],
        "confirm": True,
    })
    assert moved.json()["renamed_count"] == 1, moved.text
    assert not (root / "IMG_0001.jpg").exists()
    assert (root / target.lstrip("/")).read_bytes() == b"image bytes"


def test_optional_image_analysis_and_recovery(app_client):
    client, root = app_client
    for name, color in [("a.png", (100, 110, 120)), ("b.png", (101, 111, 121))]:
        image = Image.new("RGB", (32, 32), color)
        image.save(root / name)
    scan(client, images=False)
    assert client.get("/api/similar").json()["groups"] == []
    scan(client, images=True)
    groups = client.get("/api/similar").json()["groups"]
    assert len(groups) == 1
    candidate = next(file["path"] for file in groups[0]["files"] if not file["is_best_quality"])
    result = client.post("/api/trash", json={"paths": [candidate], "confirm": True})
    assert result.json()["trashed_count"] == 1, result.text
    record = client.get("/api/recovery").json()["files"][0]
    assert client.post("/api/restore", json={"ids": [record["id"]], "confirm": True}).json()["restored_count"] == 1
    with Image.open(root / candidate.lstrip("/")) as restored:
        assert restored.size == (32, 32)


def test_simulated_dropbox_pagination_cleanup_restore_and_failure(app_client, monkeypatch):
    client, _ = app_client
    monkeypatch.setattr(main.settings, "storage_mode", "dropbox")

    class SimulatedDropbox:
        active = {
            "/folder/one.txt": ("a" * 64, "rev-one", b"same"),
            "/folder/two.txt": ("a" * 64, "rev-two", b"same"),
            "/folder/other.txt": ("b" * 64, "rev-other", b"other"),
        }
        deleted = {}
        fail_delete = False
        lose_response = False
        offline = False
        page_visits = 0

        def iter_folder(self, path, recursive):
            assert path == "" and recursive
            items = list(self.active.items())
            for page in (items[:2], items[2:]):
                self.page_visits += 1
                for path, (digest, revision, content) in page:
                    yield {
                        "type": "file", "path": path, "name": path.rsplit("/", 1)[-1],
                        "id": "id:" + path, "size": len(content),
                        "content_hash": digest, "rev": revision, "modified": None,
                    }

        def is_image(self, name):
            return False

        def get_image_for_analysis(self, path):
            raise AssertionError("Default exact scan downloaded an image")

        def download_file(self, path):
            raise AssertionError("Default exact scan downloaded file contents")

        def get_file_metadata(self, path):
            digest, revision, content = self.active[path]
            return {
                "type": "file", "path": path, "name": path.rsplit("/", 1)[-1],
                "id": "id:" + path, "size": len(content),
                "content_hash": digest, "rev": revision,
            }

        def path_exists(self, path):
            if self.offline:
                raise TimeoutError("Offline")
            return path in self.active

        def delete_file(self, path, rev):
            assert rev == self.active[path][1]
            if self.fail_delete:
                raise RuntimeError("Simulated Dropbox failure")
            self.deleted[path] = self.active.pop(path)
            if self.lose_response:
                self.offline = True
                raise TimeoutError("Response lost after move")

        def restore_file(self, path, rev):
            if path in self.active:
                raise FileExistsError(path)
            digest, revision, content = self.deleted[path]
            assert rev == revision
            self.active[path] = self.deleted.pop(path)
            return self.get_file_metadata(path)

    fake = SimulatedDropbox()
    monkeypatch.setattr(main, "DropboxClient", lambda: fake)
    main.app.dependency_overrides[main.get_dropbox_client] = lambda: fake
    scan(client)
    assert fake.page_visits == 2
    group = client.get("/api/duplicates").json()["groups"][0]
    candidate = next(f["path"] for f in group["files"] if not f["is_recommended"])
    assert client.post("/api/trash", json={"paths": [group["recommended_keep"]], "confirm": True}).status_code == 409
    fake.active[candidate] = ("changed", "new-rev", b"same")
    assert client.post("/api/trash", json={"paths": [candidate], "confirm": True}).status_code == 409
    fake.active[candidate] = ("a" * 64, "rev-one" if candidate.endswith("one.txt") else "rev-two", b"same")

    fake.fail_delete = True
    failed = client.post("/api/trash", json={"paths": [candidate], "confirm": True})
    assert failed.json()["failed_count"] == 1
    assert candidate in fake.active
    fake.fail_delete = False
    moved = client.post("/api/trash", json={"paths": [candidate], "confirm": True})
    assert moved.json()["trashed_count"] == 1, moved.text
    assert candidate in fake.deleted and candidate not in fake.active
    record = client.get("/api/recovery").json()["files"][0]
    restored = client.post("/api/restore", json={"ids": [record["id"]], "confirm": True})
    assert restored.json()["restored_count"] == 1, restored.text
    assert candidate in fake.active and candidate not in fake.deleted

    # A timeout on both delete and the immediate status check must not lose
    # the only recovery record for a move that completed on Dropbox.
    fake.lose_response = True
    uncertain = client.post("/api/trash", json={"paths": [candidate], "confirm": True})
    assert uncertain.json()["failed_count"] == 1
    assert candidate in fake.deleted
    fake.offline = False
    records = client.get("/api/recovery").json()["files"]
    assert [item["path"] for item in records] == [candidate]
    assert client.get("/api/stats").json()["duplicates"]["extra_copy_bytes"] == 0
    restored = client.post("/api/restore", json={"ids": [records[0]["id"]], "confirm": True})
    assert restored.json()["restored_count"] == 1
    assert candidate in fake.active


def test_failed_scan_invalidates_review(app_client, monkeypatch):
    client, root = app_client
    (root / "a.txt").write_text("same")
    (root / "b.txt").write_text("same")
    scan(client)
    assert client.get("/api/duplicates").json()["groups"]

    class BrokenLocal(LocalClient):
        def __init__(self):
            super().__init__(str(root))

        def iter_folder(self, path="", recursive=False):
            yield self.get_file_metadata("/a.txt")
            raise RuntimeError("Simulated listing failure")

    monkeypatch.setattr(main, "LocalClient", BrokenLocal)
    result = client.post("/api/scan", json={})
    assert result.status_code == 200
    job = client.get(f"/api/jobs/{result.json()['job_id']}").json()
    assert job["status"] == "failed"
    assert "Simulated listing failure" in job["error_message"]
    assert client.get("/api/duplicates").json()["groups"] == []


def test_exact_bytes_exclude_keeper_and_do_not_double_count_similar_images(app_client):
    client, root = app_client
    for name in ["lake.png", "copy.png", "second-copy.png"]:
        Image.new("RGB", (32, 32), (20, 110, 120)).save(root / name)
    size = (root / "lake.png").stat().st_size
    job = scan(client, images=True)
    stats = client.get("/api/stats").json()
    duplicates = client.get("/api/duplicates").json()
    assert job["extra_copy_bytes"] == 2 * size
    assert stats["similar"]["other_image_bytes"] == 2 * size
    assert stats["duplicates"]["extra_copy_bytes"] == 2 * size
    assert duplicates["groups"][0]["extra_copy_bytes"] == 2 * size
    assert duplicates["groups"][0]["total_size"] == 3 * size


def test_transparent_preview_and_consistent_image_review(app_client):
    client, root = app_client
    for name in ["alpha.png", "omega.png"]:
        Image.new("RGBA", (40, 40), (12, 20, 30, 128)).save(root / name)
    scan(client, images=True)
    preview = client.get("/api/image", params={"path": "/alpha.png"})
    assert preview.status_code == 200
    with Image.open(BytesIO(preview.content)) as image:
        assert image.format == "JPEG"
        assert image.size == (40, 40)
    exact = client.get("/api/duplicates").json()["groups"][0]
    similar = client.get("/api/similar").json()["groups"][0]
    assert exact["recommended_keep"] == similar["best_quality_path"]
    extra = next(f["path"] for f in exact["files"] if not f["is_recommended"])
    assert client.post("/api/trash", json={"paths": [extra]}).json()["preview"]
    assert client.post("/api/trash", json={"paths": [exact["recommended_keep"]]}).status_code == 409


def test_similar_images_identify_protected_exact_copies(app_client):
    client, root = app_client
    for index, color in enumerate([(110, 115, 120), (120, 125, 130)]):
        for suffix in ["", " copy"]:
            Image.new("RGB", (32, 32), color).save(root / f"lake{index}{suffix}.png")
    scan(client, images=True)
    exact = client.get("/api/duplicates").json()["groups"]
    keepers = {group["recommended_keep"] for group in exact}
    assert len(keepers) == 2
    similar = client.get("/api/similar").json()["groups"][0]
    assert similar["best_quality_path"] in keepers
    assert {f["path"] for f in similar["files"] if f["is_recommended"]} == keepers
    selection = [f["path"] for f in similar["files"] if not f["is_best_quality"] and not f["is_recommended"]]
    assert client.post("/api/trash", json={"paths": selection}).json()["preview"]


def test_local_quarantine_is_reserved_even_for_explicit_paths(app_client):
    _, root = app_client
    local = LocalClient(str(root))
    (root / "held.txt").write_text("test")
    saved = local.trash_file("/held.txt", "record")
    with pytest.raises(ValueError, match="quarantine"):
        local.get_file_metadata("/.dbxclean-quarantine/web/record/held.txt")
    with pytest.raises(ValueError, match="quarantine"):
        local.list_folder("/.dbxclean-quarantine", recursive=True)
    local.restore_file("/held.txt", saved)
    assert (root / "held.txt").read_text() == "test"


def test_restore_rejects_replaced_quarantine_directory(app_client):
    _, root = app_client
    local = LocalClient(str(root))
    (root / "held.txt").write_text("test")
    saved = local.trash_file("/held.txt", "record")
    web = root / ".dbxclean-quarantine" / "web"
    web.rename(root / "moved")
    web.symlink_to(root / "moved", target_is_directory=True)
    assert not local.recovery_exists(saved)
    with pytest.raises(ValueError):
        local.restore_file("/held.txt", saved)
    assert not (root / "held.txt").exists()


def test_reject_invalid_storage_mode():
    from backend.app.config import Settings

    assert Settings(storage_mode="LOCAL").storage_mode == "local"
    with pytest.raises(ValueError, match="storage_mode"):
        Settings(storage_mode="locla")
