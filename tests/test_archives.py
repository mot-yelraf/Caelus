import asyncio
import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from threading import Event, RLock
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient

from caelus.archives import ArchiveWeek, ArchiveWorker, WeeklyArchives
from caelus.data_logger import DataLogger
from caelus.routes import register_routes
from caelus.settings import AppSettings


def test_weekly_file_keeps_all_stations_and_only_finalizes_closed_weeks(tmp_path):
    zone = ZoneInfo("America/Denver")
    archive = WeeklyArchives(tmp_path / "archives")
    ecowitt = DataLogger(str(tmp_path / "caelus.db"))
    acurite = DataLogger(str(tmp_path / "acurite.db"))
    stores = {"ecowitt": ecowitt, "acurite_usb": acurite}
    settings = AppSettings(auto_archive=True, timezone=zone.key, archive_timezone=zone.key)
    utc = timezone.utc
    sunday = datetime(2025, 12, 29, 6, 59)
    monday = datetime(2025, 12, 29, 7)
    current = datetime(2026, 1, 5, 7)
    ecowitt.log_reading(sunday, {"temperature": 11})
    ecowitt.log_reading(monday, {"temperature": 0, "rain_increment": 0, "source_id": "outdoor"})
    acurite.log_reading(monday, {"temperature": 12})
    ecowitt.log_reading(current, {"temperature": 25})
    at = datetime(2026, 1, 7, 14, tzinfo=utc)

    assert archive.maintain(stores, settings, at, settings, RLock(), Event()) == (2, None)
    assert [path.name for path in sorted(archive.directory.glob("*.sqlite"))] == ["caelus-2025-W52.sqlite", "caelus-2026-W01.sqlite"]
    assert [path.name for path in archive.daily_directory.iterdir()] == ["caelus-2026-01-05.sqlite"]
    with closing(sqlite3.connect(archive.directory / "caelus-2026-W01.sqlite")) as db:
        assert db.execute("SELECT monday, timezone, start_utc, end_utc FROM archive_info").fetchone() == (
            "2025-12-29", zone.key, "2025-12-29T07:00:00", "2026-01-05T07:00:00",
        )
        rows = {station: json.loads(payload) for station, payload in db.execute("SELECT station_key, payload FROM readings")}
    assert rows["ecowitt"]["temperature"] == 0
    assert rows["ecowitt"]["rain_increment"] == 0
    assert rows["ecowitt"]["humidity"] is None
    assert rows["ecowitt"]["source_id"] == "outdoor"
    assert rows["acurite_usb"]["temperature"] == 12
    assert archive.maintain(stores, settings, at, settings, RLock(), Event()) == (0, None)

    earliest = sunday.replace(tzinfo=utc)
    errors = []
    ecowitt.log_reading(monday, {"temperature": 1})
    assert [row["temperature"] for row in archive.history_windows(ecowitt, "ecowitt", earliest, at, settings, errors)] == [11, 1, 25]
    assert [row["temperature"] for row in archive.history_windows(acurite, "acurite_usb", earliest, at, settings, errors)] == [12]
    assert errors == []


def test_archive_failure_or_a_changed_live_row_cannot_cause_data_loss(tmp_path, monkeypatch):
    archive = WeeklyArchives(tmp_path / "archives")
    store = DataLogger(str(tmp_path / "caelus.db"))
    stores = {"ecowitt": store}
    settings = AppSettings(auto_archive=True, retention_days=30)
    at = datetime(2026, 1, 7, 10, tzinfo=timezone.utc)
    old = datetime(2025, 11, 10, 9)
    last = datetime(2025, 11, 11, 9)
    store.log_reading(old, {"temperature": 45})
    store.log_reading(last, {"temperature": 52, "rain_counter_value": 2})

    def unavailable(*args):
        raise OSError("disk full")

    with monkeypatch.context() as faults:
        faults.setattr(archive, "_publish", unavailable)
        assert archive.maintain(stores, settings, at, settings, RLock(), Event())[1]
        assert not list(archive.directory.glob("*.sqlite"))
        assert not list(archive.daily_directory.iterdir())
    assert store.get_readings_since(old)[0]["temperature"] == 45

    prune = store.prune_archived_readings

    def change_before_pruning(rows):
        store.log_reading(old, {"temperature": 46})
        prune(rows)

    with monkeypatch.context() as race:
        race.setattr(store, "prune_archived_readings", change_before_pruning)
        assert archive.maintain(stores, settings, at, settings, RLock(), Event()) == (1, None)
    assert store.get_readings_since(old)[0]["temperature"] == 46
    assert archive.maintain(stores, settings, at, settings, RLock(), Event()) == (1, None)
    assert store.oldest_reading_at() == last.isoformat()
    assert store.get_latest()["rain_counter_value"] == 2
    errors = []
    history = list(archive.history_windows(store, "ecowitt", old.replace(tzinfo=timezone.utc), at, settings, errors))
    assert [row["temperature"] for row in history] == [46, 52]
    assert errors == []


def test_week_bounds_follow_dst():
    week = ArchiveWeek(date(2026, 3, 2), ZoneInfo("America/Denver"))
    assert (week.start, week.end) == ("2026-03-02T07:00:00", "2026-03-09T06:00:00")


def test_sunday_rollup_retains_staging_until_the_published_week_is_verified(tmp_path, monkeypatch):
    zone = ZoneInfo("America/Denver")
    weekly = tmp_path / "weekly"
    archive = WeeklyArchives(weekly, create_directory=False, daily_directory=tmp_path / "local" / "daily")
    store = DataLogger(str(tmp_path / "caelus.db"))
    settings = AppSettings(auto_archive=True, timezone=zone.key)
    store.log_reading(datetime(2026, 12, 5, 19), {"temperature": 25})
    store.log_reading(datetime(2026, 12, 6, 19), {"temperature": 30})
    store.log_reading(datetime(2026, 12, 7, 7), {"temperature": 40})

    def maintain(at, stores):
        return archive.maintain(stores, settings, at, settings, RLock(), Event())

    def staged():
        return sorted(path.name for path in archive.daily_directory.iterdir())

    sunday = datetime(2026, 12, 6, 23, 59, 59, tzinfo=zone)
    assert maintain(sunday, {"ecowitt": store}) == (0, None)
    assert staged() == ["caelus-2026-12-05.sqlite"]
    assert not weekly.exists()

    midnight = datetime(2026, 12, 7, tzinfo=zone)
    assert maintain(midnight, {"ecowitt": store})[1]
    assert staged() == ["caelus-2026-12-05.sqlite", "caelus-2026-12-06.sqlite"]
    assert not weekly.exists()

    weekly.mkdir()
    current_week = datetime(2026, 12, 8, tzinfo=zone)
    publish = archive._publish

    def incomplete(period, path, changed, exists):
        publish(period, path, changed[:1] if isinstance(period, ArchiveWeek) else changed, exists)

    with monkeypatch.context() as broken:
        broken.setattr(archive, "_publish", incomplete)
        assert maintain(current_week, {"ecowitt": store})[1]
    assert staged() == ["caelus-2026-12-05.sqlite", "caelus-2026-12-06.sqlite", "caelus-2026-12-07.sqlite"]

    # The weekly file is built from daily files even if the original source is unavailable.
    empty = DataLogger(str(tmp_path / "empty.db"))
    assert maintain(current_week, {"ecowitt": empty}) == (1, None)
    assert staged() == ["caelus-2026-12-07.sqlite"]
    assert [path.name for path in weekly.iterdir()] == ["caelus-2026-W49.sqlite"]
    errors = []
    rows = archive.history_windows(empty, "ecowitt", datetime(2026, 12, 5, tzinfo=zone), current_week, settings, errors)
    assert [row["temperature"] for row in rows] == [25, 30, 40]
    assert errors == []


def test_worker_catches_up_when_enabled_without_a_station_poll(tmp_path):
    archive = WeeklyArchives(tmp_path / "archives")
    store = DataLogger(str(tmp_path / "caelus.db"))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    store.log_reading(now - timedelta(days=20), {"temperature": 45})
    settings = AppSettings()
    worker = ArchiveWorker(archive, {"ecowitt": store}, settings, RLock())

    async def exercise():
        worker.start()
        try:
            await asyncio.sleep(0)
            assert not archive.directory.exists()
            settings.auto_archive = True
            worker.refresh()
            async with asyncio.timeout(3):
                while worker.last_success is None:
                    await asyncio.sleep(0.01)
            assert len(list(archive.directory.glob("*.sqlite"))) == 1
        finally:
            await worker.stop()

    asyncio.run(exercise())


def test_graphum_reads_archives_with_checkbox_off_and_summarizes_long_ranges(tmp_path):
    archive = WeeklyArchives(tmp_path / "archives")
    store = DataLogger(str(tmp_path / "caelus.db"))
    at = datetime(2026, 1, 28, tzinfo=timezone.utc)
    settings = AppSettings(auto_archive=True, retention_days=30)
    store.log_reading(datetime(2025, 12, 8, 9), {"temperature": 20, "rain_increment": 1})
    store.log_reading(datetime(2025, 12, 8, 17), {"temperature": 40, "rain_increment": 2})
    store.log_reading(datetime(2026, 1, 27, 10), {"temperature": 65, "rain_increment": 0})
    assert archive.maintain({"ecowitt": store}, settings, at, settings, RLock(), Event()) == (1, None)
    settings.auto_archive = False
    app = FastAPI()
    app.state.settings = settings
    app.state.data_logger = store
    app.state.poller = SimpleNamespace()
    app.state.archive_worker = SimpleNamespace(archive=archive)
    register_routes(app)
    with TestClient(app) as client:
        response = client.get("/api/metrics/range", params={
            "start_date": "2025-12-08", "end_date": "2026-01-27", "metrics": "temperature,rain_increment",
        })
        assert response.is_success
        result = response.json()
        assert result["range_start"] == "2025-12-08T00:00:00+00:00"
        assert result["range_end"] == "2026-01-28T00:00:00+00:00"
        metrics = {entry["key"]: entry for entry in result["metrics"]}
        assert [point["value"] for point in metrics["temperature"]["series"]] == [20, 40, 65]
        assert [point["value"] for point in metrics["rain_increment"]["series"]] == [3, 0]
        assert [point["day"] for point in metrics["rain_increment"]["series"]] == ["2025-12-08", "2026-01-27"]
        assert client.get("/api/metrics/range", params={"start_date": "2025-01-01", "end_date": "2026-02-02"}).status_code == 422


def test_archiving_enablement_is_saved_by_data_and_pins_existing_week_boundaries(monkeypatch, tmp_path):
    monkeypatch.setattr(AppSettings, "settings_path", tmp_path / "settings.json")
    refreshes = []
    app = FastAPI()
    app.state.settings = AppSettings(timezone="America/Denver")
    app.state.csrf_token = "token"
    app.state.archive_worker = SimpleNamespace(last_success=None, error=None, refresh=lambda: refreshes.append(True))
    register_routes(app)
    with TestClient(app) as client:
        assert not client.get("/api/archives/status").json()["enabled"]
        for pane, fields in (
            ("forecast", {"auto_archive": "true"}),
            ("data", {"auto_archive": "true"}),
            ("location", {"timezone_name": "America/New_York"}),
            ("data", {"auto_archive": "false"}),
            ("data", {"auto_archive": "true"}),
        ):
            response = client.post("/settings", data={"settings_pane": pane, "csrf_token": "token", **fields})
            assert response.is_success
        assert client.get("/api/archives/status").json()["enabled"]
    saved = AppSettings.load()
    assert saved.timezone == "America/New_York" and saved.archive_timezone == "America/Denver"
    assert refreshes == [True, True, True]
