from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from caelus.archive_copy import ArchiveCopyWorker, FolderCopyConflict
from caelus.archives import WeeklyArchives
from caelus.routes import register_routes
from caelus.settings import AppSettings


def test_data_pane_switches_from_legacy_sftp_to_folder_and_local(tmp_path, monkeypatch):
    monkeypatch.setattr(AppSettings, "settings_path", tmp_path / "settings.json")
    AppSettings.settings_path.write_text(
        '{"archive_sftp_enabled": true, "archive_sftp_url": "sftp://backup@server/weekly"}',
        encoding="utf-8",
    )
    app = FastAPI()
    app.state.settings = AppSettings.load()
    app.state.csrf_token = "test-token"
    refresh = Mock()
    app.state.archive_copy_worker = SimpleNamespace(refresh=refresh, last_success=None, error=None)
    register_routes(app)
    folder = str(tmp_path / "Cloud Storage" / "Caelus")
    with TestClient(app) as client:
        assert client.get("/api/archives/status").json()["destination"] == "sftp"
        data = {"settings_pane": "data", "archive_destination": "folder", "archive_folder_path": folder}
        assert client.post("/settings", data=data).status_code == 403
        data["csrf_token"] = "test-token"
        for invalid in ("", "relative/folder", "https://cloud.example/caelus"):
            result = client.post("/settings", data={**data, "archive_folder_path": invalid, "retention_days": 90})
            assert result.status_code == 422
        assert AppSettings.load().archive_destination == "sftp"
        assert AppSettings.load().retention_days == 366
        assert client.post("/settings", data={**data, "settings_pane": "appearance"}).is_success
        assert AppSettings.load().archive_destination == "sftp"
        assert client.post("/settings", data=data).is_success
        saved = AppSettings.load()
        assert saved.archive_destination == "folder"
        assert saved.archive_folder_path == folder
        assert saved.archive_sftp_url == "sftp://backup@server:22/weekly"
        status = client.get("/api/archives/status").json()
        assert status["destination"] == "folder"
        assert not status["sftp_enabled"]
        assert client.post("/settings", data={**data, "archive_destination": "local"}).is_success
        assert client.get("/api/archives/status").json()["destination"] == "local"
        assert AppSettings.load().archive_folder_path == folder
        assert client.post("/settings", data={**data, "archive_destination": "sftp"}).is_success
        assert AppSettings.load().archive_destination == "sftp"
        assert AppSettings.load().archive_folder_path == folder
    assert refresh.call_count == 3


def test_folder_copy_retries_and_updates_only_its_own_weekly_files(tmp_path):
    archive = WeeklyArchives(tmp_path / "archives")
    archive.daily_directory.mkdir(parents=True)
    weekly = archive.directory / "caelus-2026-W49.sqlite"
    weekly.write_bytes(b"completed week")
    daily = archive.daily_directory / "caelus-2026-12-01.sqlite"
    daily.write_bytes(b"daily input")
    folder = tmp_path / "Cloud Storage"
    settings = AppSettings(archive_destination_mode="folder", archive_folder_path=str(folder))
    worker = ArchiveCopyWorker(archive, tmp_path / "uploads.db", settings)

    with pytest.raises(FileNotFoundError):
        worker.sync(str(folder), "folder")
    assert not folder.exists()
    folder.mkdir()
    assert worker.sync(str(folder), "folder") == 0
    assert not list(folder.iterdir())
    daily.unlink()

    destination = folder / weekly.name
    destination.write_bytes(b"unrelated file")
    other_week = archive.directory / "caelus-2026-W50.sqlite"
    other_week.write_bytes(b"another completed week")
    with pytest.raises(FolderCopyConflict):
        worker.sync(str(folder), "folder")
    assert destination.read_bytes() == b"unrelated file"
    assert (folder / other_week.name).read_bytes() == b"another completed week"
    destination.unlink()

    assert worker.sync(str(folder), "folder") == 1
    assert destination.read_bytes() == weekly.read_bytes()
    assert worker.sync(str(folder), "folder") == 0
    weekly.write_bytes(b"revised week")
    assert worker.sync(str(folder), "folder") == 1
    assert destination.read_bytes() == b"revised week"
    destination.write_bytes(b"externally modified")
    weekly.write_bytes(b"later revision")
    with pytest.raises(FolderCopyConflict):
        worker.sync(str(folder), "folder")
    assert destination.read_bytes() == b"externally modified"
    destination.unlink()
    assert worker.sync(str(folder), "folder") == 1
    assert destination.read_bytes() == weekly.read_bytes() == b"later revision"
    assert sorted(path.name for path in folder.iterdir()) == [weekly.name, other_week.name]

    settings.archive_folder_path = str(archive.directory)
    with pytest.raises(ValueError, match="separate"):
        worker.sync(str(archive.directory), "folder")
    assert weekly.read_bytes() == b"later revision"


def test_browser_folder_picker_requires_loopback_and_csrf(tmp_path, monkeypatch):
    app = FastAPI()
    app.state.csrf_token = "test-token"
    choose = Mock(side_effect=[str(tmp_path), None, OSError("No desktop session")])
    monkeypatch.setattr("caelus.routes.choose_host_folder", choose)
    register_routes(app)
    path = "/api/archives/choose-folder"
    token = {"csrf_token": "test-token"}
    with (
        TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 54321)) as local,
        TestClient(app, base_url="http://127.0.0.1", client=("192.0.2.1", 54321)) as remote,
    ):
        assert remote.post(path, data=token).status_code == 403
        assert local.post(path, data=token, headers={"host": "weather.example"}).status_code == 403
        assert local.post(path).status_code == 403
        choose.assert_not_called()
        assert local.post(path, data=token).json() == {"folder": str(tmp_path)}
        assert local.post(path, data=token).json() == {"folder": None}
        assert local.post(path, data=token).status_code == 503
