import asyncio
import logging
import os
import secrets
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from caelus.settings import AppSettings
from caelus.announcements import AnnouncementScheduler
from caelus.archives import ArchiveWorker, WeeklyArchives
from caelus.archive_sftp import SFTPArchiveWorker
from caelus.theme_manager import ThemeManager
from caelus.data_logger import DataLogger
from caelus.adapters import EcowittAdapter
from caelus.observations import WeatherAdapter
from caelus.station import EcowittStationSetup
from caelus.stations import build_stations, start_station, stop_stations
from caelus.forecast import ForecastService
from caelus.weather_climate import WeatherClimateService
from caelus.weather_translation import WeatherTranslator
from caelus.location import resolve_ip_location
from caelus.poller import GatewayPoller
from caelus.routes import register_routes
from caelus.siri import SiriPlayback, installed_shortcut

BASE_DIR = Path(__file__).resolve().parent
logger = logging.getLogger(__name__)


async def _initialize_optional_services(app: FastAPI) -> None:
    """Warm optional services without preventing gateway polling or the UI."""
    try:
        await asyncio.to_thread(app.state.forecast_service.get, app.state.settings)
    except Exception:
        logger.exception("Startup forecast failed; later requests will retry")
    try:
        app.state.weather_climate_service.snapshot(app.state.settings)
    except Exception:
        logger.exception("Startup weather climate failed; later requests will retry")


def create_app(*, weather_adapter: WeatherAdapter | None = None) -> FastAPI:
    """Wire shared services, optionally injecting a normalized weather adapter."""
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        started = []
        initialization = None
        try:
            if getattr(app.state, "stations", None):
                for runtime in app.state.stations.values():
                    # The alias remains replaceable by embedders and lifecycle tests.
                    if runtime.key == app.state.settings.weather_adapter:
                        runtime.poller = app.state.poller
                    await start_station(runtime)
                    started.append(runtime)
            else:
                await app.state.poller.start()
            # Resolve coordinates before serving settings mutations or warming
            # location-dependent services. Provider requests already have timeouts.
            if app.state.settings.use_ip_location:
                try:
                    await asyncio.to_thread(resolve_ip_location, app.state.settings)
                except Exception:
                    logger.exception("Startup location lookup failed; retaining configured location")
            initialization = asyncio.create_task(_initialize_optional_services(app))
            app.state.announcement_scheduler.start()
            app.state.archive_worker.start()
            app.state.archive_sftp_worker.start()
            if app.state.siri_playback is not None:
                await app.state.siri_playback.start()
            yield
        finally:
            # Finish in-flight settings work before releasing shared services.
            try:
                try:
                    if app.state.siri_playback is not None:
                        await app.state.siri_playback.stop()
                finally:
                    try:
                        try:
                            await app.state.archive_sftp_worker.stop()
                        finally:
                            await app.state.archive_worker.stop()
                    finally:
                        await app.state.announcement_scheduler.stop()
                if initialization is not None:
                    await initialization
            finally:
                try:
                    await app.state.weather_climate_service.close()
                finally:
                    if started:
                        await stop_stations(started)
                    else:
                        await app.state.poller.stop()

    app = FastAPI(title="Caelus", lifespan=lifespan)
    app.state.templates = Jinja2Templates(directory=str(BASE_DIR.parent / "templates"))
    app.state.theme_manager = ThemeManager(BASE_DIR.parent / "data")
    app.state.settings = AppSettings.load(app.state.theme_manager)
    app.state.db_path = BASE_DIR.parent / "data" / "caelus.db"
    app.state.db_path.parent.mkdir(parents=True, exist_ok=True)
    app.state.data_logger = DataLogger(str(app.state.db_path))
    app.state.station_lock = threading.RLock()
    app.state.stations = {}
    app.state.station_setup = None
    if weather_adapter is None:
        app.state.stations = build_stations(app, BASE_DIR.parent / "data")
        selected = app.state.stations[app.state.settings.weather_adapter]
        app.state.weather_adapter = selected.adapter
        app.state.data_logger = selected.data_logger
        app.state.poller = selected.poller
        ecowitt = app.state.stations["ecowitt"].adapter
        app.state.gateway = ecowitt.gateway
        app.state.station_setup = EcowittStationSetup(app.state.settings, ecowitt.gateway, app.state.station_lock)
    else:
        app.state.weather_adapter = weather_adapter
        if isinstance(weather_adapter, EcowittAdapter):
            app.state.gateway = weather_adapter.gateway
            app.state.station_setup = EcowittStationSetup(app.state.settings, weather_adapter.gateway, app.state.station_lock)
        app.state.poller = GatewayPoller(app)
    app.state.forecast_service = ForecastService(BASE_DIR.parent / "data" / "forecast.json")
    archive_override = os.environ.get("CAELUS_ARCHIVE_DIR")
    archive_directory = Path(archive_override).expanduser() if archive_override else BASE_DIR.parent / "data" / "archives"
    if not archive_directory.is_absolute():
        raise ValueError("CAELUS_ARCHIVE_DIR must be an absolute directory path")
    stores = {key: runtime.data_logger for key, runtime in app.state.stations.items()}
    archives = WeeklyArchives(archive_directory, create_directory=not archive_override,
                              daily_directory=BASE_DIR.parent / "data" / "archives" / "daily")
    app.state.archive_sftp_worker = SFTPArchiveWorker(
        archives, BASE_DIR.parent / "data" / "archive_uploads.db", app.state.settings,
    )
    app.state.archive_worker = ArchiveWorker(
        archives,
        stores or {app.state.settings.weather_adapter: app.state.data_logger},
        app.state.settings, app.state.station_lock, app.state.archive_sftp_worker.refresh,
    )
    app.state.announcement_scheduler = AnnouncementScheduler(app.state, BASE_DIR.parent / "data" / "announcements.db")
    shortcut = installed_shortcut(BASE_DIR.parent)
    app.state.siri_shortcut = shortcut
    app.state.siri_playback = (
        SiriPlayback(app.state.announcement_scheduler, Path.home() / ".caelus" / "announcements.sock")
        if shortcut is not None else None
    )
    translation_key = os.environ.get("CAELUS_TRANSLATION_API_KEY", "").strip()
    app.state.weather_translator = WeatherTranslator(translation_key) if translation_key else None
    app.state.weather_climate_service = WeatherClimateService(BASE_DIR.parent / "data" / "weather_climate.json")
    app.state.csrf_token = secrets.token_urlsafe(32)
    app.mount("/static", StaticFiles(directory=str(BASE_DIR.parent / "static")), name="static")
    app.mount(
        "/theme-assets",
        StaticFiles(directory=str(app.state.theme_manager.assets_dir), check_dir=False),
        name="theme-assets",
    )
    register_routes(app)

    return app
