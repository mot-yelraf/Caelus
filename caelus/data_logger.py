import csv
import io
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict

from caelus.units import convert_reading


ADDITIONAL_READING_COLUMNS = {
    "source_id": "TEXT",
    "observed_at": "TEXT",
    "received_at": "TEXT",
    "rain_counter_id": "TEXT",
    "rain_counter_value": "REAL",
    "rain_counter_at": "TEXT",
    "feels_like": "REAL",
    "dew_point": "REAL",
    "wind_chill": "REAL",
    "heat_index": "REAL",
    "absolute_pressure": "REAL",
    "daily_max_wind": "REAL",
    "rain_increment": "REAL",
    "rain_event": "REAL",
    "rain_week": "REAL",
    "rain_month": "REAL",
    "rain_year": "REAL",
    "rain_lifetime": "REAL",
    "light_intensity": "REAL",
    "indoor_pressure": "REAL",
    "indoor_absolute_pressure": "REAL",
}


class DataLogger:
    def __init__(self, db_path: str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with closing(sqlite3.connect(self.db_path)) as connection:
            cursor = connection.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS readings (
                    timestamp TEXT PRIMARY KEY,
                    wind_speed REAL,
                    wind_dir INTEGER,
                    wind_gust REAL,
                    rain_rate REAL,
                    rain_total REAL,
                    temperature REAL,
                    humidity REAL,
                    uv REAL,
                    solar_radiation REAL,
                    pressure REAL,
                    indoor_temperature REAL,
                    indoor_humidity REAL
                )
                """
            )
            existing_columns = {
                str(row[1]) for row in cursor.execute("PRAGMA table_info(readings)")
            }
            for name, column_type in ADDITIONAL_READING_COLUMNS.items():
                if name not in existing_columns:
                    cursor.execute(
                        f"ALTER TABLE readings ADD COLUMN {name} {column_type}"
                    )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
                """
            )
            connection.commit()

    def log_reading(self, timestamp: datetime, payload: Dict[str, Any]) -> None:
        """Store a primary-station sample with optional source and receipt metadata."""
        with closing(sqlite3.connect(self.db_path)) as connection:
            cursor = connection.cursor()
            cursor.execute(
                """
                INSERT OR REPLACE INTO readings (
                    timestamp,
                    wind_speed,
                    wind_dir,
                    wind_gust,
                    rain_rate,
                    rain_total,
                    temperature,
                    humidity,
                    uv,
                    solar_radiation,
                    pressure,
                    indoor_temperature,
                    indoor_humidity,
                    dew_point,
                    wind_chill,
                    heat_index,
                    absolute_pressure,
                    daily_max_wind,
                    rain_increment,
                    rain_event,
                    rain_week,
                    rain_month,
                    rain_year,
                    rain_lifetime,
                    light_intensity,
                    indoor_pressure,
                    indoor_absolute_pressure,
                    feels_like,
                    source_id, observed_at, received_at, rain_counter_id, rain_counter_value, rain_counter_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    timestamp.isoformat(),
                    payload.get("wind_speed"),
                    payload.get("wind_dir"),
                    payload.get("wind_gust"),
                    payload.get("rain_rate"),
                    payload.get("rain_total"),
                    payload.get("temperature"),
                    payload.get("humidity"),
                    payload.get("uv"),
                    payload.get("solar_radiation"),
                    payload.get("pressure"),
                    payload.get("indoor_temperature"),
                    payload.get("indoor_humidity"),
                    payload.get("dew_point"),
                    payload.get("wind_chill"),
                    payload.get("heat_index"),
                    payload.get("absolute_pressure"),
                    payload.get("daily_max_wind"),
                    payload.get("rain_increment"),
                    payload.get("rain_event"),
                    payload.get("rain_week"),
                    payload.get("rain_month"),
                    payload.get("rain_year"),
                    payload.get("rain_lifetime"),
                    payload.get("light_intensity"),
                    payload.get("indoor_pressure"),
                    payload.get("indoor_absolute_pressure"),
                    payload.get("feels_like"),
                    payload.get("source_id"),
                    payload.get("observed_at"),
                    payload.get("received_at"),
                    payload.get("rain_counter_id"),
                    payload.get("rain_counter_value"),
                    payload.get("rain_counter_at"),
                ),
            )
            connection.commit()

    def get_latest(self) -> dict[str, Any] | None:
        """Return the latest sample, including nullable provenance on historical rows."""
        with closing(sqlite3.connect(self.db_path)) as connection:
            cursor = connection.cursor()
            cursor.execute(
                "SELECT * FROM readings ORDER BY timestamp DESC LIMIT 1"
            )
            row = cursor.fetchone()
            if row is None:
                return None
            columns = [description[0] for description in cursor.description]
            return dict(zip(columns, row))

    def get_readings_since(self, cutoff: datetime) -> list[Dict[str, Any]]:
        """Return chronologically ordered readings at or after a UTC cutoff."""
        if cutoff.tzinfo is not None:
            cutoff = cutoff.astimezone(timezone.utc).replace(tzinfo=None)
        with closing(sqlite3.connect(self.db_path)) as connection:
            cursor = connection.cursor()
            cursor.execute(
                "SELECT * FROM readings WHERE timestamp >= ? ORDER BY timestamp ASC",
                (cutoff.isoformat(),),
            )
            rows = cursor.fetchall()
            columns = [description[0] for description in cursor.description]
        return [dict(zip(columns, row)) for row in rows]

    def get_readings_between(self, start: str, end: str) -> list[dict[str, Any]]:
        """Return exact stored rows in a half-open UTC interval."""
        with closing(sqlite3.connect(self.db_path)) as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute(
                "SELECT * FROM readings WHERE timestamp >= ? AND timestamp < ? ORDER BY timestamp",
                (start, end),
            )]

    def oldest_reading_at(self) -> str | None:
        """Return the oldest retained UTC timestamp, if the station has readings."""
        with closing(sqlite3.connect(self.db_path)) as connection:
            return connection.execute("SELECT MIN(timestamp) FROM readings").fetchone()[0]

    def prune_archived_readings(self, rows: list[dict[str, Any]]) -> None:
        """Delete unchanged archived snapshots while retaining the station's last reading."""
        if not rows:
            return
        columns = tuple(rows[0])
        comparisons = ['"{}" IS ?'.format(column.replace('"', '""')) for column in columns]
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.executemany(
                "DELETE FROM readings WHERE timestamp < (SELECT MAX(timestamp) FROM readings) AND "
                + " AND ".join(comparisons),
                (tuple(row[column] for column in columns) for row in rows),
            )

    def export_readings(
        self,
        max_days: int,
        format: str = "csv",
        unit_system: str | None = None,
        pressure_unit: str = "auto",
    ) -> str:
        """Export elapsed-window readings, optionally in selected display units."""
        cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=max_days)
        with closing(sqlite3.connect(self.db_path)) as connection:
            cursor = connection.cursor()
            cursor.execute(
                "SELECT * FROM readings WHERE timestamp >= ? ORDER BY timestamp DESC",
                (cutoff.isoformat(),),
            )
            rows = cursor.fetchall()
            columns = [description[0] for description in cursor.description]

        records = [dict(zip(columns, row)) for row in rows]
        if unit_system is not None:
            records = [
                convert_reading(record, unit_system, pressure_unit) for record in records
            ]

        if format == "json":
            import json

            return json.dumps(records, default=str)

        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows([[record.get(column) for column in columns] for record in records])
        return output.getvalue().rstrip("\n")

    def prune_readings(self, retention_days: int) -> None:
        cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=retention_days)
        with closing(sqlite3.connect(self.db_path)) as connection:
            cursor = connection.cursor()
            cursor.execute(
                "DELETE FROM readings WHERE timestamp < ?",
                (cutoff.isoformat(),),
            )
            connection.commit()
