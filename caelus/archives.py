"""Stage daily observations, publish weekly files, and read station history."""

import asyncio
import json
import logging
import os
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from threading import Event, RLock
from typing import Any, Callable, ClassVar, Iterator
from zoneinfo import ZoneInfo

from caelus.data_logger import DataLogger
from caelus.settings import AppSettings

logger = logging.getLogger(__name__)
DAY = timedelta(days=1)
WEEK = 7 * DAY
ARCHIVE_ERRORS = (OSError, ValueError, sqlite3.Error)


def _utc_stamp(instant: datetime) -> str:
    return instant.astimezone(timezone.utc).replace(tzinfo=None).isoformat()


def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def archive_zone(settings: AppSettings) -> ZoneInfo:
    """Use the timezone saved when weekly archiving was first enabled."""
    return ZoneInfo(settings.archive_timezone or settings.timezone)


@dataclass(frozen=True)
class ArchivePeriod:
    """A local calendar period with half-open UTC bounds."""

    day: date
    zone: ZoneInfo
    duration: ClassVar[timedelta] = DAY

    @property
    def filename(self) -> str:
        return f"caelus-{self.day.isoformat()}.sqlite"

    @property
    def start(self) -> str:
        return _utc_stamp(datetime.combine(self.day, time.min, self.zone))

    @property
    def end(self) -> str:
        return _utc_stamp(datetime.combine(self.day + self.duration, time.min, self.zone))

    @property
    def metadata(self) -> tuple:
        return (1, self.day.isoformat(), self.zone.key, self.start, self.end)


class ArchiveWeek(ArchivePeriod):
    """One Monday–Sunday ISO week."""

    duration = WEEK

    @property
    def filename(self) -> str:
        iso = self.day.isocalendar()
        return f"caelus-{iso.year:04d}-W{iso.week:02d}.sqlite"


def _read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)


def _check_period(connection: sqlite3.Connection, period: ArchivePeriod) -> None:
    actual = connection.execute("SELECT * FROM archive_info").fetchall()
    if actual != [period.metadata]:
        raise ValueError(f"Unexpected metadata in {period.filename}")


def _payloads(connection: sqlite3.Connection, station: str, start: str, end: str) -> dict[str, str]:
    return dict(connection.execute(
        "SELECT timestamp, payload FROM readings WHERE station_key = ? AND timestamp >= ? AND timestamp < ?",
        (station, start, end),
    ))


class WeeklyArchives:
    """Stage daily files and publish one verified SQLite file per completed week."""

    def __init__(self, directory: Path, *, create_directory: bool = True, daily_directory: Path | None = None) -> None:
        self.directory = directory.absolute()
        self.daily_directory = daily_directory.absolute() if daily_directory is not None else self.directory / "daily"
        self.create_directory = create_directory

    def _publish(
        self, period: ArchivePeriod, path: Path, changed: list[tuple[str, str, str]],
        exists: bool,
    ) -> None:
        # A copier can open the old or new complete file while this private file is updated.
        descriptor, name = tempfile.mkstemp(prefix=f".{period.filename}-", suffix=".tmp", dir=path.parent)
        os.close(descriptor)
        temporary = Path(name)
        try:
            with closing(sqlite3.connect(temporary)) as database:
                if exists:
                    with closing(_read_only(path)) as previous:
                        previous.backup(database)
                with database:
                    if not exists:
                        database.execute(
                            "CREATE TABLE archive_info (format_version INTEGER, monday TEXT, "
                            "timezone TEXT, start_utc TEXT, end_utc TEXT)"
                        )
                        database.execute("INSERT INTO archive_info VALUES (?, ?, ?, ?, ?)", period.metadata)
                        database.execute(
                            "CREATE TABLE readings (station_key TEXT NOT NULL, timestamp TEXT NOT NULL, "
                            "payload TEXT NOT NULL, PRIMARY KEY (station_key, timestamp)) WITHOUT ROWID"
                        )
                    database.executemany(
                        "INSERT INTO readings VALUES (?, ?, ?) ON CONFLICT(station_key, timestamp) "
                        "DO UPDATE SET payload = excluded.payload", changed,
                    )
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _sync_directory(directory: Path) -> None:
        # Flush a published directory entry before rows are removed from a different database.
        if os.name != "nt":
            descriptor = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)

    def _stage_day(
        self, day: ArchivePeriod, path: Path, snapshots: dict[str, list[dict[str, Any]]],
        published: sqlite3.Connection | None,
    ) -> None:
        exists = path.exists()
        changed = []
        staged = _read_only(path) if exists else None
        try:
            if staged is not None:
                _check_period(staged, day)
            baseline = staged if staged is not None else published
            for key, rows in snapshots.items():
                existing = _payloads(baseline, key, day.start, day.end) if baseline is not None else {}
                for row in rows:
                    stamp = row["timestamp"]
                    payload = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                    if existing.get(stamp) != payload:
                        changed.append((key, stamp, payload))
        finally:
            if staged is not None:
                staged.close()
        if changed:
            self._publish(day, path, changed, exists)
            self._sync_directory(self.daily_directory)

    def _rollup_week(self, week: ArchiveWeek, path: Path, days: list[ArchivePeriod]) -> bool:
        if not days:
            return False
        rows = {}
        existing = {}
        exists = path.exists()
        for day in days:
            start, end = day.start, day.end
            with closing(_read_only(self.daily_directory / day.filename)) as daily:
                _check_period(daily, day)
                for key, stamp, payload in daily.execute("SELECT station_key, timestamp, payload FROM readings"):
                    if not start <= stamp < end:
                        raise ValueError(f"Reading outside the bounds of {day.filename}")
                    rows[key, stamp] = payload
        if exists:
            with closing(_read_only(path)) as weekly:
                _check_period(weekly, week)
                existing = {(key, stamp): payload for key, stamp, payload in weekly.execute(
                    "SELECT station_key, timestamp, payload FROM readings"
                )}
        changed = [(key, stamp, payload) for (key, stamp), payload in rows.items() if existing.get((key, stamp)) != payload]
        if changed or not exists:
            self._publish(week, path, changed, exists)
        # Verify the published file itself before removing any input files.
        existing.update(rows)
        with closing(_read_only(path)) as weekly:
            _check_period(weekly, week)
            for key, stamp, payload in weekly.execute("SELECT station_key, timestamp, payload FROM readings"):
                if existing.pop((key, stamp), None) != payload:
                    raise ValueError(f"Could not verify weekly rollup {week.filename}")
            if existing:
                raise ValueError(f"Incomplete weekly rollup {week.filename}")
        self._sync_directory(self.directory)
        for day in days:
            (self.daily_directory / day.filename).unlink()
        self._sync_directory(self.daily_directory)
        return bool(changed) or not exists

    def _archive_week(
        self, week: ArchiveWeek, stations: dict[str, DataLogger], cutoff: str, today: date,
    ) -> tuple[bool, dict[str, list[dict[str, Any]]]]:
        path = self.directory / week.filename
        exists = path.exists()
        completed = week.day + WEEK <= today
        latest = week.day + 2 * WEEK > today
        # Backfill missing weeks in full. Recheck the newest week for late samples,
        # and always compare older rows before they can reach the retention cutoff.
        scan_end = week.end if not exists or latest else min(week.end, cutoff)
        staged_days = []
        expired: dict[str, list] = {key: [] for key in stations}
        if scan_end <= week.start and not any(
            (self.daily_directory / ArchivePeriod(week.day + offset * DAY, week.zone).filename).exists()
            for offset in range(7)
        ):
            return False, expired
        published = _read_only(path) if exists else None
        try:
            if published is not None:
                _check_period(published, week)
            for offset in range(min(7, (today - week.day).days)):
                day = ArchivePeriod(week.day + offset * DAY, week.zone)
                daily_path = self.daily_directory / day.filename
                end = min(day.end, scan_end)
                if end > day.start:
                    snapshots = {key: store.get_readings_between(day.start, end) for key, store in stations.items()}
                    self._stage_day(day, daily_path, snapshots, published)
                    if completed:
                        for key, rows in snapshots.items():
                            expired[key].extend(row for row in rows if row["timestamp"] < cutoff)
                if daily_path.exists():
                    staged_days.append(day)
        finally:
            if published is not None:
                published.close()
        changed = completed and self._rollup_week(week, path, staged_days)
        if not staged_days and any(expired.values()):
            self._sync_directory(self.directory)
        return changed, expired

    def maintain(
        self, stores: dict[str, DataLogger], settings: AppSettings, at: datetime,
        live_settings: AppSettings, settings_lock: Any,
        stopping: Event,
    ) -> tuple[int, str | None]:
        """Catch up closed weeks and prune only their confirmed, unchanged copies."""
        if self.create_directory and not self.directory.is_dir():
            self.directory.mkdir(parents=True, exist_ok=True)
            self._sync_directory(self.directory.parent)
        if self.daily_directory.parent == self.directory and not self.directory.is_dir():
            raise OSError("Archive directory is unavailable")
        if not self.daily_directory.is_dir():
            self.daily_directory.mkdir(parents=True, exist_ok=True)
            self._sync_directory(self.daily_directory.parent)
        zone = archive_zone(settings)
        oldest_days = [
            datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc).astimezone(zone).date()
            for store in stores.values() if (stamp := store.oldest_reading_at())
        ]
        for path in self.daily_directory.glob("caelus-????-??-??.sqlite"):
            try:
                oldest_days.append(date.fromisoformat(path.stem.removeprefix("caelus-")))
            except ValueError:
                continue
        if not oldest_days:
            return 0, None
        monday = _week_start(min(oldest_days))
        today = at.astimezone(zone).date()
        open_week = _week_start(today)
        cutoff = _utc_stamp(at - timedelta(days=settings.retention_days))
        written, error = 0, None
        while monday <= open_week and not stopping.is_set() and live_settings.auto_archive:
            week = ArchiveWeek(monday, zone)
            monday += WEEK
            try:
                changed, expired = self._archive_week(week, stores, cutoff, today)
                written += int(changed)
                for key, rows in expired.items():
                    for start in range(0, len(rows), 500):
                        with settings_lock:
                            if (stopping.is_set() or not live_settings.auto_archive
                                or live_settings.retention_days != settings.retention_days
                                or archive_zone(live_settings) != zone):
                                return written, error
                            stores[key].prune_archived_readings(rows[start:start + 500])
            except ARCHIVE_ERRORS as exc:
                logger.warning("Archive processing for %s failed: %s", week.filename, exc)
                error = "Some archive files could not be saved. Local readings are retained."
        return written, error

    @staticmethod
    def _read_history(
        path: Path, period: ArchivePeriod, station: str, low: str, high: str, errors: list[str],
    ) -> dict[str, dict[str, Any]]:
        if not path.exists():
            return {}
        try:
            with closing(_read_only(path)) as database:
                _check_period(database, period)
                rows = {stamp: json.loads(payload) for stamp, payload in _payloads(database, station, low, high).items()}
                if any(not isinstance(row, dict) or row.get("timestamp") != stamp for stamp, row in rows.items()):
                    raise ValueError("Invalid archived reading")
                return rows
        except ARCHIVE_ERRORS as exc:
            if path.exists():
                logger.warning("Graph could not read archive %s: %s", path.name, exc)
                errors.append("Some archive files could not be read.")
            return {}

    def history_windows(
        self, store: DataLogger, station: str, start: datetime, end: datetime,
        settings: AppSettings, errors: list[str],
    ) -> Iterator[dict[str, Any]]:
        """Read one week at a time, preferring active rows during archive overlap."""
        zone = archive_zone(settings)
        monday = _week_start(start.astimezone(zone).date())
        start_at, end_at = _utc_stamp(start), _utc_stamp(end)
        if not self.create_directory and not self.directory.is_dir():
            errors.append("Archive directory is unavailable.")
        while True:
            week = ArchiveWeek(monday, zone)
            low, high = max(start_at, week.start), min(end_at, week.end)
            if low >= high:
                return
            # Read active first. A concurrent retention run publishes the archive before deleting.
            active = store.get_readings_between(low, high)
            staged = {}
            for offset in range(7):
                day = ArchivePeriod(monday + offset * DAY, zone)
                if day.start < high and day.end > low:
                    staged.update(self._read_history(self.daily_directory / day.filename, day, station, low, high, errors))
            # Read the weekly file after staging so an in-progress rollover cannot hide a reading.
            combined = self._read_history(self.directory / week.filename, week, station, low, high, errors)
            combined.update(staged)
            combined.update((row["timestamp"], row) for row in active)
            yield from (combined[timestamp] for timestamp in sorted(combined))
            monday += WEEK


class ArchiveWorker:
    """Run catch-up and daily archive maintenance outside polling and HTTP requests."""

    def __init__(self, archive: WeeklyArchives, stores: dict[str, DataLogger], settings: AppSettings,
                 lock: RLock, on_publish: Callable[[], None] | None = None) -> None:
        self.archive = archive
        self.stores = stores
        self.settings = settings
        self.lock = lock
        self.on_publish = on_publish
        self.task: asyncio.Task | None = None
        self.wake = asyncio.Event()
        self.stopping = Event()
        self.last_success = None
        self.error = None

    def start(self) -> None:
        """Start the archive task for this app lifespan."""
        self.wake = asyncio.Event()
        self.stopping.clear()
        self.task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Wake and drain the archive task before shutting the app down."""
        self.stopping.set()
        self.wake.set()
        if self.task is not None:
            await self.task
            self.task = None

    def refresh(self) -> None:
        """Request an immediate check after an archive or retention settings change."""
        self.wake.set()

    async def _run(self) -> None:
        checked = None
        while not self.stopping.is_set():
            requested = self.wake.is_set()
            self.wake.clear()
            settings = replace(self.settings)
            now = datetime.now(timezone.utc)
            local = now.astimezone(archive_zone(settings))
            # Daily staging and Sunday rollover follow the pinned local midnight.
            due = local.date() != checked
            if settings.auto_archive and (due or requested or self.error):
                checked = local.date()
                try:
                    written, self.error = await asyncio.to_thread(
                        self.archive.maintain, self.stores, settings, now, self.settings, self.lock, self.stopping,
                    )
                    if not self.error and not self.stopping.is_set():
                        self.last_success = datetime.now(timezone.utc).isoformat()
                    if written and not self.stopping.is_set():
                        logger.info("Published %d weekly weather archive files", written)
                        if self.on_publish is not None:
                            self.on_publish()
                except ARCHIVE_ERRORS:
                    self.error = "Some archive files could not be saved. Local readings are retained."
                    logger.exception("Archive maintenance failed")
            midnight = datetime.combine(local.date() + DAY, time.min, local.tzinfo).astimezone(timezone.utc)
            remaining = max(1.0, (midnight - datetime.now(timezone.utc)).total_seconds())
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=min(3600, remaining) if self.error else remaining)
            except TimeoutError:
                pass
