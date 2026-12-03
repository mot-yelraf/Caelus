import shlex
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import caelus.archive_sftp as sftp
from caelus.archives import WeeklyArchives
from caelus.routes import register_routes
from caelus.settings import AppSettings

DESTINATION = "sftp://backup@server:2222/weekly%20archive"
WEEKLY = "caelus-2026-W49.sqlite"


@pytest.mark.parametrize("value", [
    "http://backup@server/archive", "sftp://server/archive", "sftp://backup:password@server/archive",
    "sftp://backup@server", "sftp://backup@server:0/archive", "sftp://backup@-server/archive",
    "sftp://backup@server/archive/../other", "sftp://backup@server/archive%0Aput%20other",
    "sftp://backup@server/archive%22", "sftp://backup@server/archive*", "sftp://backup@server/archive?password=x",
])
def test_sftp_destination_rejects_invalid_or_unsafe_urls(value):
    with pytest.raises(ValueError):
        sftp.parse_sftp_destination(value)


def test_sftp_destination_handles_encoded_spaces_ipv6_and_default_port():
    target = sftp.parse_sftp_destination(DESTINATION)
    assert (target.endpoint, target.folder, target.url) == (
        "sftp://backup@server:2222", "/weekly archive", DESTINATION,
    )
    assert sftp.parse_sftp_destination("sftp://backup@[::1]/archive").endpoint == "sftp://backup@[::1]:22"


def test_data_pane_saves_opt_in_sftp_settings_without_persisting_passwords(tmp_path, monkeypatch):
    monkeypatch.setattr(AppSettings, "settings_path", tmp_path / "settings.json")
    refresh = Mock()
    app = FastAPI()
    app.state.settings = AppSettings()
    app.state.csrf_token = "test-token"
    app.state.archive_sftp_worker = SimpleNamespace(refresh=refresh, last_success=None, error=None)
    register_routes(app)
    token = {"csrf_token": "test-token"}
    with TestClient(app) as client:
        assert not client.get("/api/archives/status").json()["sftp_enabled"]
        reply = client.post("/settings", data={
            **token, "settings_pane": "data", "archive_sftp_enabled": "true",
        })
        assert reply.status_code == 422
        assert client.post("/settings", data={
            **token, "settings_pane": "location", "archive_sftp_enabled": "true", "archive_sftp_url": DESTINATION,
        }).is_success
        assert not AppSettings.load().archive_sftp_enabled
        reply = client.post("/settings", data={
            **token, "settings_pane": "data", "archive_sftp_enabled": "true", "archive_sftp_url": DESTINATION,
        })
        assert reply.is_success
        assert client.get("/api/archives/status").json()["sftp_enabled"]
        assert AppSettings.load().archive_sftp_url == DESTINATION
        assert client.post("/settings", data={
            **token, "settings_pane": "data", "archive_sftp_url": "sftp://backup:password@server/archive",
        }).status_code == 422
        assert AppSettings.load().archive_sftp_url == DESTINATION
        assert client.post("/settings", data={
            **token, "settings_pane": "data", "archive_sftp_enabled": "false", "archive_sftp_url": "",
        }).is_success
        assert not AppSettings.load().archive_sftp_enabled
        assert not AppSettings.load().archive_sftp_url
    assert refresh.call_count == 2


def test_weekly_copy_is_verified_retried_and_skips_daily_staging(tmp_path, monkeypatch):
    archive = WeeklyArchives(tmp_path / "archives")
    archive.daily_directory.mkdir(parents=True)
    weekly = archive.directory / WEEKLY
    weekly.write_bytes(b"completed week")
    daily = archive.daily_directory / f"caelus-{date.fromisocalendar(2026, 49, 1) + timedelta(days=1)}.sqlite"
    daily.write_bytes(b"daily input")
    settings = AppSettings(archive_sftp_enabled=True, archive_sftp_url=DESTINATION)
    worker = sftp.SFTPArchiveWorker(archive, tmp_path / "uploads.db", settings)
    monkeypatch.setattr(sftp.shutil, "which", lambda _: "/usr/bin/sftp")
    remote = {}
    commands_seen = []
    corrupt = True

    def batch(executable, target, commands, stopping):
        assert target.folder == "/weekly archive"
        for command in commands:
            operation, source, destination = shlex.split(command)
            commands_seen.append(operation)
            if operation == "put":
                remote[destination] = Path(source).read_bytes()
            elif operation == "get":
                Path(destination).write_bytes(b"incomplete" if corrupt else remote[source])
            elif operation == "rename":
                remote[destination] = remote.pop(source)

    monkeypatch.setattr(sftp, "_sftp_batch", batch)
    assert worker.sync(DESTINATION) == 0
    daily.unlink()
    with pytest.raises(OSError, match="verification"):
        worker.sync(DESTINATION)
    assert weekly.read_bytes() == b"completed week" and WEEKLY not in remote
    corrupt = False
    assert worker.sync(DESTINATION) == 1
    assert remote == {WEEKLY: b"completed week"}
    assert worker.sync(DESTINATION) == 0
    weekly.write_bytes(b"revised week")
    assert worker.sync(DESTINATION) == 1
    assert remote == {WEEKLY: b"revised week"}
    assert commands_seen == ["put", "get", "put", "get", "rename", "put", "get", "rename"]
    settings.archive_sftp_enabled = False
    weekly.write_bytes(b"local only")
    assert worker.sync(DESTINATION) == 0
    assert remote[WEEKLY] == b"revised week"
