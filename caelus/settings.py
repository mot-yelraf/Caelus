import json
import logging
import os
import threading
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

SCENE_THEMES = {"garden", "island", "river", "desert"}
LEGACY_THEME_MAP = {"light": "garden", "dark": "river", "midnight": "island"}
ALLOWED_THEMES = SCENE_THEMES | set(LEGACY_THEME_MAP)
ALLOWED_EXPORT_FORMATS = {"csv", "json"}
ARCHIVE_DESTINATIONS = ("local", "folder", "sftp")
FOLDER_PATH_ERROR = "Enter an absolute path to a local synced folder on the Caelus host."
ALLOWED_FORECAST_PROVIDERS = {"met_no", "open_meteo", "us"}
ALLOWED_METRIC_TILE_STYLES = {"theme", "chrome", "brass", "brass_mahogany"}
ALLOWED_METRIC_DISPLAY_STYLES = {"graph24hr", "graph6hr", "gauge"}


def normalize_theme(value: str) -> str:
    """Return a supported scene theme, migrating legacy palette names."""
    from caelus.theme_manager import is_custom_theme_selection

    if is_custom_theme_selection(value):
        return value
    if value not in ALLOWED_THEMES:
        raise ValueError("unsupported theme")
    return LEGACY_THEME_MAP.get(value, value)


def validate_gateway_url(value: str) -> str:
    """Validate a configurable HTTP(S) Ecowitt gateway URL."""
    parsed = urlsplit(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("gateway URL must be an absolute HTTP(S) URL")
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise ValueError("gateway URL cannot contain credentials or a fragment")
    return value.strip()


def validate_windy_iframe_url(value: str) -> str:
    """Restrict the dashboard iframe to Windy's HTTPS embed endpoint."""
    parsed = urlsplit(value.strip())
    if (
        parsed.scheme != "https"
        or parsed.hostname != "embed.windy.com"
        or parsed.path != "/embed2.html"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise ValueError("Windy URL must use https://embed.windy.com/embed2.html")
    return value.strip()


def build_windy_iframe_url(value: str, latitude: float, longitude: float) -> str:
    """Center the supported Windy embed and enable its station marker."""
    validated = validate_windy_iframe_url(value)
    parsed = urlsplit(validated)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    coordinate = {"lat": f"{latitude:.4f}", "lon": f"{longitude:.4f}"}
    query.update(
        coordinate,
        detailLat=coordinate["lat"],
        detailLon=coordinate["lon"],
        marker="true",
        location="coordinates",
        type="map",
        overlay="radar",
    )
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ""))


@dataclass
class AppSettings:
    settings_path: ClassVar[Path] = Path(__file__).resolve().parent.parent / "data" / "settings.json"
    _save_lock: ClassVar[threading.Lock] = threading.Lock()
    weather_adapter: str = "ecowitt"
    acurite_enabled: bool = False
    acurite_model: str = "01536"
    acurite_usb_serial: str = ""
    acurite_poll_interval_seconds: int = 60
    wmr100_enabled: bool = False
    wmr100_model: str = "WMR100"
    wmr100_usb_serial: str = ""
    wmr100_poll_interval_seconds: int = 60
    davis_enabled: bool = False
    davis_port: str = ""
    davis_baud_rate: int = 19200
    davis_poll_interval_seconds: int = 60
    gateway_enabled: bool = False
    gateway_url: str = "http://192.168.1.100"
    gateway_id: str = ""
    gateway_model: str = ""
    gateway_inventory: list[dict[str, Any]] = field(default_factory=list)
    gateway_rain_source: str = "traditional"
    gateway_rain_reset_hour: int = 0
    poll_interval_seconds: int = 300
    location_name: str = ""
    latitude: float = 0.0
    longitude: float = 0.0
    altitude_m: float | None = None
    use_ip_location: bool = True
    timezone: str = "UTC"
    location_source: str = ""
    location_provider: str = ""
    forecast_provider: str = "met_no"
    announcement_voice: str = "none"
    announcements: list[dict[str, Any]] = field(default_factory=list)
    theme: str = "garden"
    language_mode: str = "system"
    announcement_locale: str = "en-US"
    unit_system: str = "imperial"
    pressure_unit: str = "auto"
    metric_tile_style: str = "theme"
    metric_display_styles: dict[str, str] = field(default_factory=dict)
    metric_tile_order: dict[str, list[str]] = field(default_factory=dict)
    station_metric_display: dict[str, dict[str, Any]] = field(default_factory=dict)
    retention_days: int = 366
    auto_archive: bool = False
    archive_timezone: str = ""
    archive_sftp_url: str = ""
    archive_sftp_enabled: bool = False
    archive_folder_path: str = ""
    archive_destination_mode: str = ""
    export_format: str = "csv"
    windy_iframe_url: str = "https://embed.windy.com/embed2.html"

    @property
    def archive_destination(self) -> str:
        """Return the copy destination, including for older SFTP settings."""
        return self.archive_destination_mode or ("sftp" if self.archive_sftp_enabled else "local")

    def metric_display_for(self, station: str) -> dict[str, Any]:
        """Resolve station preferences using the previous display settings as defaults."""
        overrides = self.station_metric_display.get(station, {})
        return {
            "tile_style": overrides.get("tile_style", self.metric_tile_style),
            "styles": self.metric_display_styles | overrides.get("styles", {}),
            "order": overrides.get("order", self.metric_tile_order.get(station, [])),
        }

    def updated_metric_display(self, updates: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Merge validated station and metric changes with the live preferences."""
        result = self.station_metric_display.copy()
        for station, patch in updates.items():
            previous = result.get(station, {})
            result[station] = previous | patch
            if "styles" in patch:
                result[station]["styles"] = previous.get("styles", {}) | patch["styles"]
        return result

    @classmethod
    def load(cls, theme_manager: Any | None = None) -> "AppSettings":
        cls.settings_path.parent.mkdir(parents=True, exist_ok=True)
        if not cls.settings_path.exists():
            return cls()
        try:
            with cls.settings_path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                raise TypeError("settings document must be an object")
        except (OSError, json.JSONDecodeError, TypeError) as exc:
            logger.warning("Could not load settings from %s: %s", cls.settings_path, exc)
            return cls()

        known_fields = {item.name for item in fields(cls)}
        unknown_fields = sorted(set(data) - known_fields)
        if unknown_fields:
            logger.warning("Ignoring unknown settings: %s", ", ".join(unknown_fields))

        settings = cls()
        for name in known_fields & set(data):
            try:
                setattr(settings, name, cls._validate_value(name, data[name]))
            except (TypeError, ValueError) as exc:
                logger.warning("Ignoring invalid setting %s: %s", name, exc)
        # Older releases allowed pressure to override the unit preset. The
        # control no longer exists, so migrate all loaded values to automatic.
        settings.pressure_unit = "auto"
        if theme_manager is not None and str(settings.theme).startswith("custom:"):
            settings.theme = theme_manager.normalize_selection(settings.theme)
        return settings

    @staticmethod
    def _validate_value(name: str, value: Any) -> Any:
        if name == "davis_port":
            from caelus.davis import validate_port
            return validate_port(value)
        if name == "davis_baud_rate":
            from caelus.davis import BAUD_RATES
            if isinstance(value, bool) or not isinstance(value, int) or value not in BAUD_RATES:
                raise ValueError("Unsupported Davis baud rate")
            return value
        if name == "wmr100_model":
            from caelus.wmr100 import normalize_model
            return normalize_model(value)
        if name == "acurite_model":
            from caelus.acurite_models import console_profile
            return console_profile(value).key
        if name in {"acurite_usb_serial", "wmr100_usb_serial"}:
            if not isinstance(value, str) or len(value) > 128 or any(ord(char) < 32 for char in value):
                raise ValueError("invalid USB serial number")
            return value.strip()
        if name == "weather_adapter":
            if value not in {"ecowitt", "acurite_usb", "wmr100_usb", "davis_vue"}:
                raise ValueError("unsupported weather adapter")
            return value
        if name == "gateway_url":
            return validate_gateway_url(str(value))
        if name == "windy_iframe_url":
            return validate_windy_iframe_url(str(value))
        if name == "archive_sftp_url":
            from caelus.archive_copy import parse_sftp_destination
            if isinstance(value, str) and not value.strip():
                return ""
            return parse_sftp_destination(value).url
        if name == "archive_folder_path":
            if value == "" or (
                isinstance(value, str) and len(value) <= 2048 and value.isprintable() and Path(value).is_absolute()
            ):
                return value
            raise ValueError(FOLDER_PATH_ERROR)
        if name == "archive_destination_mode":
            if value == "" or value in ARCHIVE_DESTINATIONS:
                return value
            raise ValueError("Unsupported weekly archive destination.")
        if name == "theme":
            return normalize_theme(value)
        if name == "language_mode":
            if not isinstance(value, str) or value not in {"english", "system"}:
                raise ValueError("Unsupported display language")
            return value
        if name == "announcement_locale":
            from caelus.localization import PREFERENCE
            if not isinstance(value, str) or not PREFERENCE.fullmatch(value) or value == "*":
                raise ValueError("Invalid announcement language")
            return value
        if name == "announcement_voice":
            from caelus.speech import VOICE_CHOICES
            if value not in VOICE_CHOICES:
                raise ValueError("Select None, Male, or Female for voice.")
            return value
        if name == "announcements":
            from caelus.announcements import validate_announcements
            return validate_announcements(value)
        if name == "unit_system":
            if value not in {"imperial", "metric"}:
                raise ValueError("unsupported display unit system")
            return value
        if name == "pressure_unit":
            if value not in {"auto", "hpa", "inhg"}:
                raise ValueError("unsupported pressure display unit")
            return value
        if name == "metric_tile_style":
            if not isinstance(value, str) or value not in ALLOWED_METRIC_TILE_STYLES:
                raise ValueError("unsupported metric tile style")
            return value
        if name == "metric_display_styles":
            if not isinstance(value, dict):
                raise TypeError("must be an object")
            result = {}
            for metric, style in value.items():
                if not isinstance(metric, str) or not isinstance(style, str) or style not in ALLOWED_METRIC_DISPLAY_STYLES:
                    raise ValueError("unsupported metric display style")
                result[metric] = style
            return result
        if name == "metric_tile_order":
            from caelus.announcements import STATION_KEYS
            from caelus.metrics import WEATHER_METRICS

            if not isinstance(value, dict):
                raise TypeError("Metric tile order must be an object.")
            supported = {metric.key for metric in WEATHER_METRICS}
            for station, keys in value.items():
                if (
                    station not in STATION_KEYS
                    or not isinstance(keys, list)
                    or any(not isinstance(key, str) or key not in supported for key in keys)
                    or len(set(keys)) != len(keys)
                ):
                    raise ValueError("Choose a valid metric tile order for each station.")
            return value
        if name == "station_metric_display":
            from caelus.announcements import STATION_KEYS
            from caelus.metrics import WEATHER_METRICS

            if not isinstance(value, dict):
                raise TypeError("Station metric display preferences must be an object.")
            supported = {metric.key for metric in WEATHER_METRICS}
            for station, preferences in value.items():
                if station not in STATION_KEYS or not isinstance(preferences, dict):
                    raise ValueError("Choose a supported station for Metric Display.")
                if preferences.keys() - {"tile_style", "styles", "order"}:
                    raise ValueError("Unsupported station metric display preference.")
                if "tile_style" in preferences:
                    AppSettings._validate_value("metric_tile_style", preferences["tile_style"])
                if "styles" in preferences:
                    styles = AppSettings._validate_value("metric_display_styles", preferences["styles"])
                    if styles.keys() - supported:
                        raise ValueError("Choose supported station metrics.")
                if "order" in preferences:
                    AppSettings._validate_value("metric_tile_order", {station: preferences["order"]})
            return value
        if name == "export_format":
            if value not in ALLOWED_EXPORT_FORMATS:
                raise ValueError("unsupported export format")
            return value
        if name == "forecast_provider":
            if value not in ALLOWED_FORECAST_PROVIDERS:
                raise ValueError("unsupported weather forecast provider")
            return value
        if name in {"poll_interval_seconds", "retention_days", "gateway_rain_reset_hour", "acurite_poll_interval_seconds", "wmr100_poll_interval_seconds", "davis_poll_interval_seconds"}:
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError("must be an integer")
            if name in {"poll_interval_seconds", "acurite_poll_interval_seconds", "wmr100_poll_interval_seconds", "davis_poll_interval_seconds"}:
                return min(max(60, value), 3600)
            if name == "gateway_rain_reset_hour":
                return min(max(0, value), 23)
            return min(max(30, value), 366)
        if name == "altitude_m":
            if value is None:
                return None
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError("altitude must be numeric")
            if not -500 <= value <= 9000:
                raise ValueError("altitude must be between -500 and 9000 meters")
            return float(value)
        if name in {"latitude", "longitude"}:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError("must be numeric")
            numeric = float(value)
            limit = 90 if name == "latitude" else 180
            if not -limit <= numeric <= limit:
                raise ValueError(f"must be between {-limit} and {limit}")
            return numeric
        if name in {"use_ip_location", "gateway_enabled", "acurite_enabled", "wmr100_enabled", "davis_enabled", "auto_archive", "archive_sftp_enabled"}:
            if not isinstance(value, bool):
                raise TypeError("must be a boolean")
            return value
        if name in {
            "location_name", "location_source", "location_provider", "gateway_id",
            "gateway_model", "acurite_usb_serial",
            "unit_system", "pressure_unit",
        }:
            if not isinstance(value, str):
                raise TypeError("must be a string")
            return value
        if name == "gateway_inventory":
            if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
                raise TypeError("must be a list of sensor records")
            return value
        if name == "gateway_rain_source":
            if value not in {"none", "traditional", "piezo"}:
                raise ValueError("unsupported Ecowitt rain source")
            return value
        if name in {"timezone", "archive_timezone"}:
            if not isinstance(value, str):
                raise TypeError("must be a string")
            if name == "archive_timezone" and not value:
                return value
            try:
                ZoneInfo(value)
            except Exception as exc:
                raise ValueError("unknown timezone") from exc
            return value
        return value

    def save(self) -> None:
        """Persist settings atomically so interrupted writes keep the last good file."""
        with self._save_lock:
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.settings_path.with_suffix(f"{self.settings_path.suffix}.tmp")
            with temporary.open("w", encoding="utf-8") as handle:
                json.dump(self.__dict__, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            temporary.replace(self.settings_path)
