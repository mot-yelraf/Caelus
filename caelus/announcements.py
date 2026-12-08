"""Validate, compose, and schedule station-local spoken weather announcements."""

import asyncio
import logging
import math
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from astral import Observer
from astral.sun import sunrise, sunset
from babel.dates import format_date, format_time
from babel.units import format_compound_unit, format_unit

from caelus.astronomy import astronomy_context, moon_phase_context
from caelus.localization import DisplayLocale, resolve_display_locale
from caelus.metrics import calculate_outdoor_vpd, metric_display_options
from caelus.speech import SPEECH_PAUSE_MS, play_on_host, render_speech
from caelus.units import convert_value, display_unit_for

if TYPE_CHECKING:
    from caelus.settings import AppSettings

logger = logging.getLogger(__name__)
STATION_KEYS = {"ecowitt", "acurite_usb", "wmr100_usb", "davis_vue"}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
SOLAR_EVENTS = {"sunrise": sunrise, "sunset": sunset}
METRICS = {spec.key: spec for spec in metric_display_options()}
UNIT_NAMES = {
    "%": "concentr-percent", "°C": "temperature-celsius", "°F": "temperature-fahrenheit",
    "°": "angle-degree", "mph": "speed-mile-per-hour", "km/h": "speed-kilometer-per-hour",
    "hPa": "pressure-hectopascal", "inHg": "pressure-inch-ofhg", "kPa": "pressure-kilopascal",
    "mm": "length-millimeter", "in": "length-inch", "lux": "light-lux",
}
COMPOUND_UNITS = {
    "mm/hr": ("length-millimeter", "duration-hour"),
    "in/hr": ("length-inch", "duration-hour"),
    "W/m²": ("power-watt", "area-square-meter"),
}


def validate_announcements(value: Any) -> list[dict]:
    """Return a normalized list of independently enabled, named schedules."""
    if not isinstance(value, list) or len(value) > 24:
        raise ValueError("Save up to 24 announcements.")
    validated = []
    ids = set()
    for row in value:
        if not isinstance(row, dict):
            raise ValueError("Invalid announcement.")
        rule_id, name, at = (row.get(key) for key in ("id", "name", "time"))
        if not isinstance(rule_id, str) or not re.fullmatch(r"[a-f0-9]{32}", rule_id) or rule_id in ids:
            raise ValueError("Invalid or duplicate announcement ID.")
        ids.add(rule_id)
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise ValueError("Give each announcement a name of up to 80 characters.")
        schedule = row.get("schedule", "time")
        if schedule not in ("time", "sunrise", "sunset"):
            raise ValueError("Choose Time, Sunrise, or Sunset for each announcement.")
        valid_time = isinstance(at, str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", at)
        if schedule == "time" and not valid_time:
            raise ValueError("Choose a valid time for each announcement.")
        weekdays = row.get("weekdays")
        if not isinstance(weekdays, list) or not weekdays or any(type(day) is not int or day not in range(7) for day in weekdays):
            raise ValueError("Choose at least one day of the week.")
        enabled = row.get("enabled", False)
        sections = {key: row.get(key, False) for key in ("current_time", "location", "today", "daylight", "moon")}
        if type(enabled) is not bool or any(type(flag) is not bool for flag in sections.values()):
            raise ValueError("Invalid announcement selection.")
        hours, days = row.get("hours", 0), row.get("days", 0)
        if type(hours) is not int or hours not in range(25) or type(days) is not int or days not in range(7):
            raise ValueError("Choose up to 24 forecast hours and six future days.")
        stations = row.get("stations", {})
        if not isinstance(stations, dict) or any(
            station not in STATION_KEYS or not isinstance(keys, list) or not keys
            or any(not isinstance(key, str) or key not in METRICS for key in keys)
            for station, keys in stations.items()
        ):
            raise ValueError("Choose supported station metrics.")
        if not (hours or days or stations or any(sections.values())):
            raise ValueError("Choose what each announcement will say.")
        validated.append({
            "id": rule_id, "name": name.strip(), "schedule": schedule,
            "time": at if valid_time else "", "weekdays": sorted(set(weekdays)),
            "enabled": enabled, **sections, "hours": hours, "days": days,
            "stations": {station: list(dict.fromkeys(keys)) for station, keys in stations.items()},
        })
    return validated


def _matches_schedule(rule: dict, settings: "AppSettings", local_minute: datetime) -> bool:
    if local_minute.weekday() not in rule["weekdays"]:
        return False
    schedule = rule.get("schedule", "time")
    if schedule == "time":
        return rule["time"] == local_minute.strftime("%H:%M")

    observer = Observer(settings.latitude, settings.longitude)
    try:
        event = SOLAR_EVENTS[schedule](observer, date=local_minute.date(), tzinfo=local_minute.tzinfo)
    except ValueError:
        # At high latitudes a given date can have no sunrise or no sunset.
        return False
    event_minute = event.astimezone(timezone.utc).replace(second=0, microsecond=0)
    return event_minute == local_minute.astimezone(timezone.utc)


def station_metric_options(stations: dict, *, with_status: bool = False) -> list[dict]:
    """List supported primary metrics, optionally including current reception status."""
    result = []
    for key, runtime in stations.items():
        if runtime.adapter is None:
            continue
        supported = {metric for channel in runtime.adapter.capabilities() if channel.primary for metric in channel.metrics}
        if {"temperature", "humidity"} <= supported:
            supported.update(("vpd", "heat_index"))
        if {"temperature", "wind_speed"} <= supported:
            supported.update(("feels_like", "wind_chill"))
        option = {"key": key, "name": runtime.name, "metrics": [spec for name, spec in METRICS.items() if name in supported]}
        if with_status:
            option["receiving"] = runtime.adapter.status().get("observation_fresh", False)
        if option["metrics"]:
            result.append(option)
    return result


def announcement_locale(settings: "AppSettings") -> DisplayLocale:
    """Use the language captured by the most recent explicit Appearance save."""
    locale = resolve_display_locale(settings.language_mode, settings.announcement_locale)
    if locale.region.split("-")[0].lower() != locale.language.split("-")[0]:
        return DisplayLocale(locale.language, locale.language)
    return locale


def _instant(value: Any) -> datetime | None:
    try:
        result = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    return result if result.tzinfo else result.replace(tzinfo=timezone.utc)


def _measurement(locale: DisplayLocale, value: float, unit: str) -> str:
    region = locale.region.replace("-", "_")
    if unit in UNIT_NAMES:
        return format_unit(value, UNIT_NAMES[unit], locale=region)
    if unit in COMPOUND_UNITS:
        numerator, denominator = COMPOUND_UNITS[unit]
        return format_compound_unit(value, numerator, denominator_unit=denominator, locale=region)
    return str(locale.number(value))


def _forecast_parts(rule: dict, settings: "AppSettings", locale: DisplayLocale, now: datetime, forecast: dict) -> list[str]:
    if not forecast.get("ok"):
        return [locale.translate("Forecast unavailable")]
    parts = []
    unit = "°C" if settings.unit_system == "metric" else "°F"
    suffix = "c" if unit == "°C" else "f"

    def precipitation(row: dict) -> str:
        chance = row.get("precip_probability")
        if chance is None:
            return ""
        return f"{locale.translate(row.get('precip_label') or 'Rain chance')}, {_measurement(locale, chance, '%')}"

    def daily(title: str, row: dict) -> str:
        summary = locale.forecast_summary(row).rstrip(".")
        temperatures = ", ".join(
            f"{locale.translate(label)} {_measurement(locale, value, unit)}"
            for bound, label in (("low", "Low"), ("high", "High"))
            if (value := row.get(f"{bound}_{suffix}")) is not None
        )
        return ". ".join(filter(None, (title, summary, temperatures, precipitation(row))))

    today = now.date()
    updated = _instant(forecast.get("updated_at"))
    if rule["today"] and updated and updated.astimezone(now.tzinfo).date() == today:
        parts.append(daily(locale.translate("Today’s forecast"), forecast))
    end = now.astimezone(timezone.utc).replace(second=0, microsecond=0) + timedelta(hours=rule["hours"])
    for row in forecast.get("hours", ()) if rule["hours"] else ():
        start = _instant(row.get("time"))
        if start is None or start >= end or start + timedelta(hours=row.get("duration_hours") or 1) <= now:
            continue
        local = start.astimezone(now.tzinfo)
        clock = format_time(local, "short", locale=locale.region.replace("-", "_"))
        if local.date() != today:
            clock = f"{locale.date_label(local.date().isoformat(), local.strftime('%b %d'))}, {clock}"
        temperature = convert_value("temperature", row.get("temperature_f"), settings.unit_system, settings.pressure_unit)
        values = [clock, locale.translate(row.get("condition"))]
        if temperature is not None:
            values.append(_measurement(locale, round(temperature), unit))
        values.append(precipitation(row))
        parts.append(", ".join(filter(None, values)))
    if rule["days"]:
        last = today + timedelta(days=rule["days"])
        for row in forecast.get("days", ()):
            day = date.fromisoformat(row["date"])
            if today < day <= last:
                parts.append(daily(format_date(day, "full", locale=locale.region.replace("-", "_")), row))
    if parts and forecast.get("stale"):
        parts.insert(0, locale.translate("Cached · provider unavailable").replace(" · ", ", "))
    return parts or [locale.translate("Forecast unavailable")]


def compose_announcement(rule: dict, settings: "AppSettings", now: datetime, stations: dict, forecast_service: Any) -> list[str]:
    """Build the spoken items from current station readings and weather services."""
    locale = announcement_locale(settings)
    local = now.astimezone(ZoneInfo(settings.timezone))
    region = locale.region.replace("-", "_")
    parts = []
    if rule.get("current_time"):
        clock = format_time(local, "short", locale=region)
        parts.append(f"{locale.translate('Current time')}. {clock}")
    if rule.get("location"):
        if name := settings.location_name.strip().rstrip("."):
            parts.append(f"{locale.translate('Location')}. {name}")
        elif (settings.latitude, settings.longitude) != (0, 0):
            latitude = locale.number(round(settings.latitude, 4))
            longitude = locale.number(round(settings.longitude, 4))
            parts.append(f"{locale.translate('Latitude')} {latitude}, {locale.translate('Longitude')} {longitude}")
        else:
            parts.append(locale.translate("Location unavailable"))
    if rule["today"] or rule["hours"] or rule["days"]:
        forecast = forecast_service.get(settings) if forecast_service is not None else {}
        parts.extend(_forecast_parts(rule, settings, locale, local, forecast))
    if rule["daylight"]:
        solar = astronomy_context(settings, at=now) if (settings.latitude, settings.longitude) != (0, 0) else {}
        daylight = solar.get("daylight_hours")
        if daylight is None:
            parts.append(locale.translate("Daylight duration unavailable"))
        else:
            hours, minutes = divmod(round(daylight * 60), 60)
            duration = []
            if hours or not minutes:
                duration.append(format_unit(hours, "duration-hour", locale=region))
            if minutes:
                duration.append(format_unit(minutes, "duration-minute", locale=region))
            parts.append(f"{locale.translate('Sunlight today')}. {', '.join(duration)}")
            for key, label in (("sunrise", "Sunrise"), ("sunset", "Sunset")):
                clock = format_time(time.fromisoformat(solar[key]), "short", locale=region)
                parts.append(f"{locale.translate(label)}. {clock}")
    if rule["moon"]:
        parts.append(f"{locale.translate('Moon phase')}. {locale.translate(moon_phase_context(now)['name'])}")
    for station, keys in rule["stations"].items():
        runtime = stations.get(station)
        if runtime is None:
            continue
        status = runtime.adapter.status()
        outdoor_fresh = status.get("observation_fresh")
        if not outdoor_fresh and not status.get("connected"):
            continue
        reading = runtime.data_logger.get_latest() or {}
        observed = _instant(reading.get("timestamp"))
        max_age = timedelta(seconds=2 * runtime.poller.settings.poll_interval_seconds)
        if observed is None or not timedelta(0) <= now - observed <= max_age:
            continue
        metrics = []
        for key in keys:
            if not outdoor_fresh and not key.startswith("indoor_"):
                continue
            spec = METRICS[key]
            value = (
                calculate_outdoor_vpd(reading.get("temperature"), reading.get("humidity"))
                if key == "vpd" else convert_value(key, reading.get(key), settings.unit_system, settings.pressure_unit)
            )
            if not isinstance(value, (float, int)) or not math.isfinite(value):
                continue
            unit = display_unit_for(key, settings.unit_system, settings.pressure_unit) or spec.unit
            spoken = _measurement(locale, round(value, spec.decimals), unit)
            metrics.append(f"{locale.translate(spec.label)}. {spoken}")
        if metrics:
            parts.extend((runtime.name, *metrics))
    return [f"{part.rstrip('.')}." for part in parts]


@dataclass(frozen=True)
class AnnouncementRequest:
    """A batch of saved rules, optionally tied to a scheduled occurrence."""

    rule_ids: tuple[str, ...]
    slot: datetime | None = None
    zone: str = ""


class AnnouncementScheduler:
    """Queue local-minute schedules and serialize playback independently of polling."""

    def __init__(self, state: Any, ledger_path: Path) -> None:
        self.state = state
        self.ledger_path = ledger_path
        self.tasks: tuple[asyncio.Task, ...] = ()
        self.schedule_changed = asyncio.Event()
        self.queue: asyncio.Queue[AnnouncementRequest] = asyncio.Queue(maxsize=48)
        self.manual_pending = False

    def start(self) -> None:
        """Start one clock and one playback worker for this app lifespan."""
        if not self.tasks:
            self.schedule_changed = asyncio.Event()
            self.queue = asyncio.Queue(maxsize=48)
            self.tasks = (asyncio.create_task(self._schedule()), asyncio.create_task(self._play()))

    async def stop(self) -> None:
        """Cancel queued announcements and stop any active playback process."""
        tasks, self.tasks = self.tasks, ()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.manual_pending = False

    def enqueue_enabled(self) -> int | None:
        """Queue enabled announcements in saved order, or report a batch already pending."""
        if not self.tasks or any(task.done() for task in self.tasks):
            raise RuntimeError("Announcement playback unavailable.")
        if self.manual_pending:
            return None
        settings = self.state.settings
        if settings.announcement_voice == "none":
            raise ValueError("Enable a voice in Forecast settings.")
        rule_ids = tuple(rule["id"] for rule in settings.announcements if rule["enabled"])
        if not rule_ids:
            raise ValueError("No enabled announcements.")
        try:
            self.queue.put_nowait(AnnouncementRequest(rule_ids))
        except asyncio.QueueFull as exc:
            raise RuntimeError("Announcement playback unavailable.") from exc
        self.manual_pending = True
        return len(rule_ids)

    def refresh_schedule(self) -> None:
        """Check the current minute again after a saved scheduling change."""
        self.schedule_changed.set()

    def _claim(self, rule_id: str, local_slot: datetime) -> bool:
        # Match the wall-clock slot so a repeated DST hour is suppressed and a new time can play.
        # The legacy last_played table has no scheduled time to migrate into this ledger.
        scheduled_date = local_slot.date()
        with closing(sqlite3.connect(self.ledger_path)) as database, database:
            database.execute(
                "CREATE TABLE IF NOT EXISTS played_slots (id TEXT NOT NULL, local_date TEXT NOT NULL, "
                "local_time TEXT NOT NULL, PRIMARY KEY (id, local_date, local_time))"
            )
            database.execute("DELETE FROM played_slots WHERE local_date < ?", ((scheduled_date - timedelta(days=7)).isoformat(),))
            result = database.execute(
                "INSERT INTO played_slots (id, local_date, local_time) VALUES (?, ?, ?) "
                "ON CONFLICT(id, local_date, local_time) DO NOTHING",
                (rule_id, scheduled_date.isoformat(), local_slot.strftime("%H:%M")),
            )
            return result.rowcount == 1

    async def _schedule(self) -> None:
        while True:
            self.schedule_changed.clear()
            now = datetime.now(timezone.utc)
            minute = now.replace(second=0, microsecond=0)
            settings = self.state.settings
            if settings.announcement_voice != "none":
                local = minute.astimezone(ZoneInfo(settings.timezone))
                for rule in settings.announcements:
                    if rule["enabled"] and _matches_schedule(rule, settings, local):
                        try:
                            self.queue.put_nowait(AnnouncementRequest((rule["id"],), minute, settings.timezone))
                        except asyncio.QueueFull:
                            logger.warning("Announcement queue is full. Skipped %s", rule["name"])
            try:
                await asyncio.wait_for(self.schedule_changed.wait(), 60 - now.second - now.microsecond / 1_000_000)
            except TimeoutError:
                pass

    async def _play(self) -> None:
        while True:
            request = await self.queue.get()
            try:
                for rule_id in request.rule_ids:
                    await self._play_rule(rule_id, request)
            finally:
                if request.slot is None:
                    self.manual_pending = False
                self.queue.task_done()

    async def _play_rule(self, rule_id: str, request: AnnouncementRequest) -> None:
        app_settings = self.state.settings
        settings = replace(app_settings)
        rule = next((row for row in settings.announcements if row["id"] == rule_id), None)
        if not rule or not rule["enabled"] or settings.announcement_voice == "none":
            return
        try:
            if request.slot is not None:
                if settings.timezone != request.zone:
                    return
                local_slot = request.slot.astimezone(ZoneInfo(request.zone))
                if not _matches_schedule(rule, settings, local_slot):
                    return
                if not await asyncio.to_thread(self._claim, rule_id, local_slot):
                    return
            parts = await asyncio.to_thread(
                compose_announcement, rule, settings, datetime.now(timezone.utc), self.state.stations, self.state.forecast_service,
            )
            if not parts:
                logger.warning("No data available for announcement %s", rule["name"])
                return
            clip, engine = await asyncio.to_thread(render_speech, parts, announcement_locale(settings), settings.announcement_voice)
            if app_settings.announcement_voice == settings.announcement_voice and rule in app_settings.announcements:
                await play_on_host(clip)
                await asyncio.sleep(SPEECH_PAUSE_MS / 1000)
                logger.info("Played announcement %s with %s", rule["name"], engine)
        except Exception:
            logger.exception("Announcement failed: %s", rule["name"])
