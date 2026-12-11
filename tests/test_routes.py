import io
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from urllib.parse import urljoin

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from PIL import Image
import pytest

import caelus.routes as routes_module
from caelus import __version__
from caelus.astronomy import FULL_MOON_NAMES, moon_phase_context
from caelus.gateway import EcowittGateway, EcowittGatewayError
from caelus.routes import format_observation_time, register_routes
from caelus.settings import AppSettings
from caelus.theme_manager import ThemeManager


class FakeDataLogger:
    def get_latest(self):
        return {"temperature": 0.0, "wind_speed": 0.0, "wind_dir": 0}

    def export_readings(self, max_days, format, unit_system=None, pressure_unit="auto"):
        return "[]" if format == "json" else "timestamp"

    def get_readings_since(self, cutoff):
        return []


class FakePoller:
    def __init__(self, task=None) -> None:
        self.task = task
        self.poll_calls = 0
        self.schedule_resets = 0

    def poll_once(self):
        self.poll_calls += 1
        return {"temperature": 0.0}

    def reset_schedule(self):
        self.schedule_resets += 1


class FakeTask:
    def __init__(self, done: bool) -> None:
        self._done = done

    def done(self) -> bool:
        return self._done

    def cancelled(self) -> bool:
        return False

    def exception(self):
        return RuntimeError("poller failed") if self._done else None


def make_app(task=None) -> FastAPI:
    app = FastAPI()
    app.state.templates = Jinja2Templates(
        directory=str(Path(__file__).resolve().parents[1] / "templates")
    )
    app.state.settings = AppSettings()
    app.state.data_logger = FakeDataLogger()
    app.state.poller = FakePoller(task)
    app.state.csrf_token = "test-token"
    register_routes(app)
    return app


@pytest.mark.parametrize(("voice", "rules", "available"), [
    ("female", [], False),
    ("female", [{"enabled": False}], False),
    ("female", [{"enabled": False}, {"enabled": True}], True),
    ("none", [{"enabled": True}], False),
])
def test_dashboard_megaphone_requires_saved_enabled_announcement_and_voice(voice, rules, available):
    app = make_app()
    app.state.settings.announcement_voice = voice
    app.state.settings.announcements = rules
    response = TestClient(app).get("/")
    assert response.status_code == 200
    button = re.search(r"<button\b[^>]*\bdata-play-announcements\b[^>]*>", response.text)
    assert button
    assert (" disabled" not in button.group()) == available


def test_add_shortcut_opens_the_bundled_file_only_from_the_local_dashboard(monkeypatch, tmp_path):
    app = make_app()
    app.state.siri_shortcut = tmp_path / "Get Caelus Forecast.shortcut"
    opened = []
    monkeypatch.setattr("caelus.routes.open_shortcut", opened.append)
    path = "/api/announcements/shortcut"
    data = {"csrf_token": "test-token"}
    local = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 54321))
    remote = TestClient(app, base_url="http://127.0.0.1", client=("192.0.2.1", 54321))

    assert local.post(path).status_code == 403
    assert remote.post(path, data=data).status_code == 403
    assert local.post(path, data=data, headers={"Host": "example.test"}).status_code == 403
    assert opened == []
    response = local.post(path, data=data)
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert opened == [app.state.siri_shortcut]


def test_dashboard_displays_zero_values() -> None:
    response = TestClient(make_app()).get("/")

    assert response.status_code == 200
    assert 'data-reading-field="temperature">0.0</span>' in response.text
    assert "0.0 mph" in response.text
    assert 'class="weather-badge"' not in response.text


def test_dashboard_negotiates_spanish_and_falls_back_per_viewer() -> None:
    client = TestClient(make_app())
    spanish = client.get("/", headers={"Accept-Language": "es-AR, en-US;q=0.8"})
    assert spanish.headers["content-language"] == "es-419"
    assert spanish.headers["vary"] == "Accept-Language"
    assert '<html lang="es-419">' in spanish.text
    assert '<h2 id="settingsTitle">Configuración</h2>' in spanish.text
    assert 'Idioma y región' in spanish.text
    assert 'Abrir gráfica' in spanish.text
    assert '<h2>Pronóstico para el ' in spanish.text
    assert '"region": "es-AR"' in spanish.text
    french = client.get("/", headers={"Accept-Language": "fr-FR, en-US;q=0.8"})
    assert french.headers["content-language"] == "fr-CA"
    assert '<html lang="fr-CA">' in french.text
    assert '<h2 id="settingsTitle">Paramètres</h2>' in french.text
    assert 'Langue et région' in french.text
    assert 'Ouvrir le graphique' in french.text
    assert '<h2>Prévisions pour le ' in french.text
    assert '"region": "fr-FR"' in french.text
    unsupported = client.get("/", headers={"Accept-Language": "sv-SE, es-MX;q=0.8"})
    assert unsupported.headers["content-language"] == "en-US"
    assert '"region": "sv-SE"' in unsupported.text
    assert '<h2>Forecast for ' in unsupported.text
    assert client.get("/").headers["content-language"] == "en-US"


def test_appearance_language_saves_atomically(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(AppSettings, "settings_path", tmp_path / "settings.json")
    app = make_app()
    client = TestClient(app, headers={"Accept-Language": "es-MX"})
    data = {"settings_pane": "appearance", "csrf_token": "test-token"}
    assert client.post("/settings", data={**data, "language_mode": "english"}).status_code == 200
    assert AppSettings.load().language_mode == "english"
    assert client.get("/").headers["content-language"] == "en-US"
    rejected = client.post("/settings", data={**data, "language_mode": "es", "unit_system": "metric"})
    assert rejected.status_code == 422
    assert app.state.settings.unit_system == "imperial"
    assert app.state.settings.language_mode == "english"
    assert client.post("/settings", data={**data, "language_mode": "system"}).status_code == 200
    assert client.get("/").headers["content-language"] == "es-419"


@pytest.mark.parametrize(("preference", "language"), [("es-MX", "es-419"), ("fr-CA", "fr-CA")])
def test_weather_translation_uses_provider_content_and_respects_locale(preference, language) -> None:
    app = make_app()
    app.state.settings.forecast_provider = "us"
    forecast = {"provider": "us", "hours": [{"narrative": "High near 47."}], "alerts": [
        {"id": "active-alert", "event": "Flood Warning", "instruction": "Move to higher ground."},
    ]}

    class Forecast:
        def get(self, _settings):
            return forecast

    class Translator:
        def translate(self, source, requested_language):
            assert requested_language == language
            return {field: f"{language} {value}" for field, value in source.items()}

    app.state.forecast_service = Forecast()
    app.state.weather_translator = Translator()
    client = TestClient(app)
    url = "/api/forecast/translation"
    localized = {"Accept-Language": preference}
    token = {"csrf_token": "test-token"}
    assert client.post(url, headers=localized).status_code == 403
    assert client.post(url, data=token).status_code == 404
    narrative = client.post(url, headers=localized, data={**token, "narrative": "Ignored"})
    assert narrative.json()["translation"] == {"narrative": f"{language} High near 47."}
    alert = client.post(url, headers=localized, data={**token, "alert_id": "active-alert"})
    assert alert.json()["source"]["instruction"] == "Move to higher ground."
    assert client.post(url, headers=localized, data={**token, "alert_id": "expired-alert"}).status_code == 404


def test_favicon_serves_caelus_icon() -> None:
    client = TestClient(make_app())
    response = client.get("/favicon.ico")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/x-icon"
    assert response.content.startswith(b"\x00\x00\x01\x00")

    response = client.head("/favicon.ico")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/x-icon"
    assert response.content == b""

    response = client.get("/caelus-favicon.png")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(b"\x89PNG\r\n\x1a\n")

    response = client.head("/caelus-favicon.png")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == b""

    for favicon_path in ("/favicon.svg", "/caelus-favicon.svg"):
        response = client.get(favicon_path)
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/svg+xml"
        assert "Caelus weather compass" in response.text

        response = client.head(favicon_path)
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/svg+xml"
        assert response.content == b""

    favicon_svg = (
        Path(__file__).resolve().parents[1]
        / "static"
        / "icons"
        / "caelus-weather-compass.svg"
    ).read_text(encoding="utf-8")
    assert "<image" not in favicon_svg
    assert "data:image" not in favicon_svg
    assert "Caelus weather compass" in favicon_svg
    assert 'viewBox="0 0 512 512"' in favicon_svg


def test_android_manifest_and_icons_are_discoverable() -> None:
    app = make_app()
    app.mount("/static", StaticFiles(
        directory=str(Path(__file__).resolve().parents[1] / "static")
    ), name="static")
    client = TestClient(app)
    dashboard = client.get("/")
    manifest_url = "/static/manifest.webmanifest"
    assert f'<link rel="manifest" href="{manifest_url}" />' in dashboard.text
    response = client.get(manifest_url)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/manifest+json"
    manifest = response.json()
    assert manifest["name"] == manifest["short_name"] == "Caelus"
    assert manifest["id"] == manifest["start_url"] == manifest["scope"] == "/"
    assert client.get(manifest["start_url"]).status_code == 200
    assert manifest["display"] == "standalone"
    assert f'content="{manifest["theme_color"]}"' in dashboard.text
    assert {(icon["sizes"], icon["purpose"]) for icon in manifest["icons"]} == {
        ("192x192", "any"), ("512x512", "any"), ("512x512", "maskable"),
    }
    for icon in manifest["icons"]:
        response = client.get(urljoin(manifest_url, icon["src"]))
        assert response.status_code == 200
        assert response.headers["content-type"] == icon["type"] == "image/png"
        with Image.open(io.BytesIO(response.content)) as image:
            assert image.size == tuple(map(int, icon["sizes"].split("x")))
            if icon["purpose"] == "maskable":
                assert image.convert("RGBA").getchannel("A").getextrema() == (255, 255)


def test_observation_time_is_local_without_seconds_or_offset() -> None:
    assert (
        format_observation_time("2026-08-12T12:35:15.584178", "America/Denver")
        == "Aug 12, 2026 · 6:35 AM"
    )
    assert (
        format_observation_time(
            "2026-08-12T06:35:15.584178-06:00", "America/Denver"
        )
        == "Aug 12, 2026 · 6:35 AM"
    )


def test_dashboard_renders_local_observation_time() -> None:
    app = make_app()
    app.state.settings.timezone = "America/Denver"
    app.state.data_logger.get_latest = lambda: {
        "timestamp": "2026-08-12T06:35:15.584178-06:00",
        "temperature": 70.0,
    }

    response = TestClient(app).get("/")

    assert response.status_code == 200
    footer = response.text.split('<footer class="readings-footer"', 1)[1].split('</footer>', 1)[0]
    assert (
        '<span data-observation-status><time datetime="2026-08-12T06:35:15.584178-06:00">'
        "Aug 12, 2026 · 6:35 AM</time></span>"
    ) in footer


def test_dashboard_dates_use_the_station_day_at_utc_midnight(monkeypatch) -> None:
    app = make_app()
    app.state.settings.timezone = "America/Denver"
    instant = datetime(2026, 12, 12, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(routes_module, "astronomy_context", lambda _settings: moon_phase_context(instant))
    client = TestClient(app)

    response = client.get("/")
    assert '<h2>Forecast for Friday, December 11 2026</h2>' in response.text
    assert '<time id="lunarDate" datetime="2026-12-11">December 11 2026</time>' in response.text
    assert "Personal weather station" not in response.text
    astronomy = client.get("/api/astronomy").json()
    assert astronomy["calendar_date"] == "2026-12-11"
    assert astronomy["calendar_date_label"] == "December 11 2026"


def test_current_reading_api_uses_configured_refresh_interval() -> None:
    app = make_app()
    app.state.settings.poll_interval_seconds = 120
    app.state.settings.timezone = "America/Denver"
    app.state.data_logger.get_latest = lambda: {
        "timestamp": "2026-08-12T12:35:15",
        "temperature": 71.5,
    }

    response = TestClient(app).get("/api/readings/current")

    assert response.status_code == 200
    assert response.json() == {
        "reading": {
            "timestamp": "2026-08-12T12:35:15",
            "temperature": 71.5,
        },
        "latest_observation_time": "Aug 12, 2026 · 6:35 AM",
        "poll_interval_seconds": 120,
        "display_units": {
            "temperature": "°F",
            "feels_like": "°F",
            "wind_chill": "°F",
            "pressure": "inHg",
            "indoor_absolute_pressure": "inHg",
            "wind_speed": "mph",
            "wind_gust": "mph",
            "rain_total": "in",
        },
    }


def test_gateway_relative_pressure_follows_display_unit_preset() -> None:
    app = make_app()
    app.state.data_logger.get_latest = lambda: {
        "timestamp": "2026-08-12T12:35:15",
        "pressure": None,
        "indoor_pressure": 29.708,
    }
    client = TestClient(app)

    dashboard = client.get("/")
    current = client.get("/api/readings/current")

    assert 'data-reading-field="pressure"' in dashboard.text
    assert ">29.7 inHg</strong>" in dashboard.text
    assert current.json()["reading"]["pressure"] == 29.7

def test_dashboard_refresh_timers_follow_station_and_forecast_contract() -> None:
    root = Path(__file__).resolve().parents[1]
    script = (root / "static" / "dashboard.js").read_text(encoding="utf-8")

    assert 'fetch(stationUrl("/api/readings/current"), {cache: "no-store"})' in script
    assert 'fetch(stationUrl("/api/station/status"), {cache: "no-store"})' in script
    assert 'label.textContent = online ? t("Online")' in script
    assert "window.setInterval(refreshEcowittDashboard, safeSeconds * 1000)" in script
    assert 'fetch("/api/forecast?force=true", {cache: "no-store"})' in script
    assert "nextHour.setMinutes(60, 1, 0)" in script
    assert "document.hidden || dashboardEditingIsActive()" in script
    assert "resumeDeferredForecastRefresh()" in script
    assert "window.setInterval(refreshAstronomy, 5 * 60 * 1000)" in script


def test_dashboard_includes_scene_themes_settings_modal_and_lunar_cycle() -> None:
    response = TestClient(make_app()).get("/")

    assert response.status_code == 200
    assert '<dialog class="settings-dialog" id="settingsDialog"' in response.text
    assert "data-settings-status" in response.text
    assert response.text.count("data-save-pane=") == 4
    assert "data-ecowitt-discover" in response.text
    assert "data-ecowitt-save" in response.text
    assert "data-ecowitt-disable" not in response.text
    assert response.text.index("data-ecowitt-inventory") < response.text.index("data-ecowitt-discover")
    assert 'class="settings-tip"' not in response.text
    assert "data-save-settings" not in response.text
    assert 'id="forecastDialog"' not in response.text
    assert "data-open-forecast" not in response.text
    assert '<dialog class="graph-dialog" id="graphDialog"' in response.text
    assert 'rel="icon" href="/caelus-favicon.svg" type="image/svg+xml"' in response.text
    assert response.text.count('rel="icon"') == 1
    assert 'rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png"' in response.text
    assert 'name="apple-mobile-web-app-capable" content="yes"' in response.text
    assert 'name="apple-mobile-web-app-title" content="Caelus"' in response.text
    assert response.text.count('<div class="pane-heading"><div><h3>') == 4
    assert re.findall(r'<details [^>]*data-forecast-section="([^"]+)"', response.text) == [
        "source", "voice", "announcements",
    ]
    for number in range(1, 6):
        assert f'<div class="pane-heading"><span>0{number}</span>' not in response.text
    assert "data-open-graph" in response.text
    assert 'data-open-graph aria-label="Open graph"' in response.text
    assert '<img src="/static/icons/dashboard-graph.svg" alt="" width="22" height="22" /></button>' in response.text
    assert 'data-open-settings aria-label="Open settings"' in response.text
    assert 'href="#moon"' not in response.text
    assert 'href="#conditions"' not in response.text
    assert 'href="#map"' not in response.text
    assert response.text.count("data-graph-hours=") == 10
    assert response.text.count("data-graph-metric") == 28
    assert "data-render-graph" not in response.text
    assert "6-day details" not in response.text
    assert f'<p class="eyebrow">Caelus {__version__}</p>' in response.text
    assert "brand-version" not in response.text
    assert "Caelus control room" not in response.text
    assert 'class="brand-mark" src="/static/icons/caelus-weather-compass-titled.png"' in response.text
    assert 'href="/" data-refresh-dashboard aria-label="Caelus — refresh dashboard"' in response.text
    assert '<span class="brand-mark">C</span>' not in response.text
    for theme in ("garden", "island", "river", "desert"):
        assert f'name="theme" value="{theme}"' in response.text
    assert 'id="customThemeDialog"' in response.text
    assert "data-open-custom-theme" in response.text
    assert 'class="custom-theme-help"' not in response.text
    for phase in ("New moon", "First quarter", "Last quarter"):
        assert phase in response.text
    assert any(name in unescape(response.text) for name in FULL_MOON_NAMES.values())
    for heading in ("Current readings", "Forecast for", "Sunlight today", "Weather in motion"):
        assert heading in response.text
    conditions_position = response.text.index('class="conditions-row"')
    sensor_position = response.text.index('class="weather-history"')
    map_position = response.text.index('class="map-row"')
    moon_position = response.text.index('class="glass-card lunar-header"')
    assert conditions_position < map_position < moon_position < sensor_position
    assert 'class="glass-card map-card"' in response.text
    assert "Take your observations with you." not in response.text
    data_pane = response.text.split('data-pane="data"', 1)[1]
    assert 'href="/export?format=csv"' in data_pane
    assert 'href="/export?format=json"' in data_pane
    assert 'name="retention_days"' in data_pane
    assert 'name="windy_iframe_url"' not in data_pane
    assert "Environmental decisions" not in response.text
    assert 'id="currentMoonDisk"' in response.text
    assert response.text.count("data-phase-moon") == 8
    assert 'data-lunar-period="previous"' in response.text
    assert 'data-lunar-period="upcoming"' in response.text
    assert response.text.count("data-phase-date") == 8
    assert "🌒" not in response.text
    assert "Observer-local orientation" in response.text
    assert "Lunar Calendar" in response.text
    assert 'aria-label="Lunar Calendar view mode"' in response.text
    assert "Observer-local phase timeline" in response.text
    assert 'id="lunarEventTimeline"' in response.text
    assert 'id="lunarNextSunriseMarker"' in response.text
    assert 'id="lunarMoonriseMarker"' in response.text
    assert 'id="lunarMoonsetMarker"' in response.text
    moon_timeline_position = response.text.index('class="lunar-event-row lunar-event-row-moon"')
    sun_timeline_position = response.text.index('class="lunar-event-row lunar-event-row-sun"')
    assert moon_timeline_position < sun_timeline_position
    assert 'id="northPoleDaylight"' not in response.text
    assert 'id="southPoleDaylight"' not in response.text
    assert 'id="nextSeasonHeading"' in response.text
    assert 'id="nextEclipseHeading"' in response.text
    assert 'id="nextEclipseList"' in response.text
    assert (
        "No visible eclipses for the next 12 months" in response.text
        or "Eclipse calculations unavailable · rerun the Caelus installer" in response.text
        or "lunar eclipse" in response.text
        or "Solar eclipse" in response.text
    )
    assert 'id="daylightHours"' not in response.text
    assert "Created By Peace Hill Studios" not in response.text
    assert 'src="/static/peace-hill-studios-512.png"' in response.text
    assert 'class="modal-footer"' not in response.text
    assert "data-reset-windy>Reload</button>" in response.text
    assert "Regional radar" not in response.text
    assert "data-windy-map" in response.text
    assert "data-windy-interaction" in response.text
    assert "data-windy-guard" in response.text
    assert "Click to interact with map" in response.text
    assert "overlay=radar" in response.text
    assert "data-weather-history" in response.text
    assert "24-hour sensor metrics" in response.text
    assert "data-sensor-online-status" in response.text
    assert "data-sensor-online-label" in response.text
    assert "data-hourly-carousel" not in response.text
    assert "forecast-range" not in response.text


def test_dashboard_pages_hourly_forecast_in_groups_of_eight() -> None:
    app = make_app()
    app.state.forecast_service = type(
        "FakeForecastService",
        (),
        {
            "get": staticmethod(
                lambda _settings: {
                    "ok": True,
                    "provider": "open_meteo",
                    "provider_label": "Open-Meteo",
                    "condition": "Clear",
                    "icon_key": "sunny",
                    "high_f": 80,
                    "low_f": 55,
                    "precip_probability": 37,
                    "precip_label": "Rain chance",
                    "hours": [
                        {
                            "label": f"{index:02d}:00",
                            "icon_key": "sunny", "condition": "Clear",
                            "temperature_f": 60 + index,
                            "precip_probability": 0,
                            "precip_label": "Rain chance",
                        }
                        for index in range(24)
                    ],
                    "days": [
                        {
                            "date": "2026-08-13",
                            "label": "Thu Aug 13",
                            "icon_key": "rain", "condition": "Rain",
                            "summary": "Cloudy early, snow afternoon",
                            "high_f": 80,
                            "low_f": 55,
                            "high_c": 26.7,
                            "low_c": 12.8,
                            "humidity_low": 30,
                            "humidity_high": 70,
                            "precip_probability": 42,
                            "precip_label": "Snow chance",
                            "wind_descriptor": "light/moderate",
                            "wind_low_mps": 1,
                            "wind_high_mps": 4,
                            "wind_low_mph": 2,
                            "wind_high_mph": 9,
                        }
                    ],
                }
            )
        },
    )()

    response = TestClient(app).get("/")

    assert response.status_code == 200
    assert response.text.count("data-hourly-index=") == 24
    assert 'data-hourly-index="7"' in response.text
    assert 'data-hourly-index="8" hidden' in response.text
    assert 'data-hourly-previous aria-label="Show previous forecast hour" hidden' in response.text
    assert "data-hourly-next" in response.text
    assert "Hours 1–8 of 24" in response.text
    assert "<strong>37%</strong> Rain chance" in response.text
    assert "Rain 0%" in response.text
    assert '<small class="forecast-day-rain">Snow 42%</small>' in response.text
    assert '<small class="forecast-day-humidity">RH 30–70%</small>' in response.text
    assert '<small class="forecast-day-wind">Wind 2–9 mph</small>' in response.text
    assert '55–80°F</strong>' in response.text
    assert "Updated from" not in response.text
    assert "PoP" not in response.text
    assert "0.0 mm" not in response.text

    payload = app.state.forecast_service.get(app.state.settings)
    payload.update(high_c=26.7, low_c=12.8, stale=True, humidity_low=0, humidity_high=70,
                   wind_low_mph=0, wind_high_mph=9, summary="Clear early, partly cloudy late",
                   synopsis="Tonight (NWS · original units): Mostly clear.")
    now = datetime.now(timezone.utc)
    payload["hours"][0].update(humidity=0, wind_mph=0, time=(now - timedelta(minutes=90)).isoformat())
    payload["hours"][1].update(
        humidity=70, wind_mph=9, time=(now - timedelta(minutes=30)).isoformat(),
        condition="Mostly clear", icon_key="clear-night",
    )
    app.state.forecast_service.get = lambda _settings: payload
    app.state.settings.unit_system = "metric"
    response = TestClient(app).get("/")
    assert '12.8–26.7°C</strong>' in response.text
    assert '<small class="forecast-day-wind">Wind 3–14 km/h</small>' in response.text
    assert "Cached · provider unavailable" in response.text
    assert '<p class="forecast-headline" aria-live="polite">Mostly clear</p>' in response.text
    assert 'forecast-main-icon forecast-glyph" src="/static/weather-glyphs/clear-night.svg' in response.text
    assert "Tonight (NWS · original units): Mostly clear." in response.text
    assert "<strong>0–70%</strong>RH" in response.text
    assert "<strong>0–14 km/h</strong>Wind" in response.text
    assert '<small class="forecast-hour-humidity">RH 0%</small>' in response.text
    assert '<small class="forecast-hour-humidity">RH —</small>' in response.text
    assert '<small class="forecast-hour-wind">Wind 0 km/h</small>' in response.text
    assert '<small class="forecast-hour-wind">Wind 14 km/h</small>' in response.text
    assert '<small class="forecast-hour-wind">Wind —</small>' in response.text

    day = payload["days"][0]
    day.update(humidity_low=0, humidity_high=0, wind_low_mph=0, wind_high_mph=0)
    response = TestClient(app).get("/")
    assert '<small class="forecast-day-humidity">RH 0–0%</small>' in response.text
    assert '<small class="forecast-day-wind">Wind 0–0 km/h</small>' in response.text
    day.update(humidity_low=None, wind_high_mph=None)
    payload["hours"][1]["time"] = (now + timedelta(minutes=30)).isoformat()
    response = TestClient(app).get("/")
    assert '<small class="forecast-day-humidity">RH —</small>' in response.text
    assert '<small class="forecast-day-wind">Wind —</small>' in response.text
    assert '<p class="forecast-headline" aria-live="polite">Forecast unavailable</p>' in response.text
    assert 'forecast-main-icon forecast-glyph" alt="" hidden' in response.text


def test_24_hour_metrics_endpoint_returns_only_valid_stored_metrics() -> None:
    app = make_app()
    app.state.settings.timezone = "America/Denver"
    app.state.data_logger.get_readings_since = lambda _cutoff: [
        {
            "timestamp": "2026-08-12T12:00:00",
            "temperature": 68.0,
            "humidity": None,
            "wind_speed": 0.0,
        },
        {
            "timestamp": "2026-08-12T13:00:00",
            "temperature": 72.0,
            "humidity": None,
            "wind_speed": 4.0,
        },
    ]

    response = TestClient(app).get("/api/metrics/24h")

    assert response.status_code == 200
    payload = response.json()
    assert payload["timezone"] == "America/Denver"
    assert [metric["key"] for metric in payload["metrics"]] == [
        "temperature",
        "wind_speed",
    ]
    assert payload["metrics"][0]["stats"] == {
        "min": 68.0,
        "min_at": "2026-08-12T12:00:00",
        "avg": 70.0,
        "max": 72.0,
        "max_at": "2026-08-12T13:00:00",
        "samples": 2,
    }


def test_vpd_is_available_in_metric_routes_and_display_controls() -> None:
    app = make_app()
    app.state.data_logger.get_readings_since = lambda _cutoff: [
        {"timestamp": "2026-10-19T12:00:00", "temperature": 77, "humidity": 50},
    ]
    client = TestClient(app)
    for endpoint in ("/api/metrics/24h", "/api/metrics/range?hours=168"):
        response = client.get(endpoint)
        assert response.status_code == 200
        card = next(metric for metric in response.json()["metrics"] if metric["key"] == "vpd")
        assert card["unit"] == "kPa"
        assert card["current"] == pytest.approx(1.584, abs=0.002)
    dashboard = client.get("/").text
    assert 'value="vpd"' in dashboard
    assert 'data-metric-style-key="vpd"' in dashboard


def test_saved_metric_tile_order_is_station_specific_and_skips_unavailable_tiles(tmp_path, monkeypatch):
    from caelus.stations import StationRuntime

    monkeypatch.setattr(AppSettings, "settings_path", tmp_path / "settings.json")
    app = make_app()
    loggers = {key: FakeDataLogger() for key in ("ecowitt", "acurite_usb")}
    for logger in loggers.values():
        logger.get_readings_since = lambda _cutoff: [{
            "timestamp": "2026-12-11T13:00:00", "temperature": 50, "wind_dir": 0, "wind_speed": 3,
        }]
    app.state.stations = {
        key: StationRuntime(key, key, None, logger, app.state.poller)
        for key, logger in loggers.items()
    }
    client = TestClient(app)

    def save(order):
        return client.post("/settings", data={
            "settings_pane": "appearance", "csrf_token": "test-token",
            "metric_tile_order": json.dumps(order),
        })

    ecowitt_order = ["uv", "wind_speed", "temperature"]
    assert save({"ecowitt": ecowitt_order}).status_code == 200
    assert save({"acurite_usb": ["wind_dir"]}).status_code == 200
    assert save({"ecowitt": ["temperature", "temperature"]}).status_code == 422
    assert save({"unknown": ["temperature"]}).status_code == 422
    assert save({"ecowitt": ["unknown"]}).status_code == 422
    app.state.settings = AppSettings.load()
    assert app.state.settings.metric_tile_order == {"ecowitt": ecowitt_order, "acurite_usb": ["wind_dir"]}
    for key, expected in (
        ("ecowitt", ["wind_speed", "temperature", "wind_dir"]),
        ("acurite_usb", ["wind_dir", "temperature", "wind_speed"]),
    ):
        response = client.get("/api/metrics/24h", params={"station": key})
        assert [card["key"] for card in response.json()["metrics"]] == expected


def test_station_metric_display_uses_legacy_defaults_and_merges_individual_preferences(tmp_path, monkeypatch):
    from caelus.stations import StationRuntime

    monkeypatch.setattr(AppSettings, "settings_path", tmp_path / "settings.json")
    AppSettings(
        metric_tile_style="chrome",
        metric_display_styles={"temperature": "gauge", "humidity": "graph6hr"},
        metric_tile_order={"ecowitt": ["pressure", "temperature"]},
    ).save()
    app = make_app()
    app.state.settings = AppSettings.load()
    app.state.stations = {
        key: StationRuntime(key, name, None, app.state.data_logger, app.state.poller)
        for key, name in (("ecowitt", "Ecowitt"), ("acurite_usb", "AcuRite"))
    }
    app.state.data_logger.get_readings_since = lambda _cutoff: [{
        "timestamp": "2026-12-11T13:00:00", "temperature": 50, "pressure": 30.1,
    }]
    client = TestClient(app)

    def save(display, pane="appearance"):
        return client.post("/settings", data={
            "settings_pane": pane,
            "csrf_token": "test-token",
            "station_metric_display": json.dumps(display),
        })

    assert app.state.settings.metric_display_for("acurite_usb") == {
        "tile_style": "chrome", "styles": {"temperature": "gauge", "humidity": "graph6hr"}, "order": [],
    }
    assert save({
        "ecowitt": {"tile_style": "theme", "styles": {"temperature": "graph6hr"}, "order": []},
        "acurite_usb": {"tile_style": "brass", "styles": {"temperature": "graph24hr"}, "order": ["pressure"]},
    }).status_code == 200
    assert save({"ecowitt": {"styles": {"pressure": "gauge"}}}).status_code == 200
    assert save({"ecowitt": {"styles": {"temperature": "graph24hr"}}}, pane="forecast").status_code == 200
    assert save({"ecowitt": {"tile_style": "chrome"}, "acurite_usb": {"styles": {"pressure": "dial"}}}).status_code == 422
    app.state.settings = AppSettings.load()
    assert app.state.settings.metric_display_for("ecowitt") == {
        "tile_style": "theme",
        "styles": {"temperature": "graph6hr", "humidity": "graph6hr", "pressure": "gauge"},
        "order": [],
    }
    assert app.state.settings.metric_display_for("acurite_usb") == {
        "tile_style": "brass", "styles": {"temperature": "graph24hr", "humidity": "graph6hr"},
        "order": ["pressure"],
    }
    for key, name, finish, order in (
        ("ecowitt", "Ecowitt", "theme", ["temperature", "pressure"]),
        ("acurite_usb", "AcuRite", "brass", ["pressure", "temperature"]),
    ):
        html = client.get("/", params={"station": key}).text
        assert f"{name} · 24-hour sensor metrics" in html
        assert f'data-metric-tile-style="{finish}"' in html
        response = client.get("/api/metrics/24h", params={"station": key})
        assert [card["key"] for card in response.json()["metrics"]] == order


def test_ecowitt_discovery_save_status_and_disable_routes(tmp_path, monkeypatch) -> None:
    class FakeGateway:
        def __init__(self, settings):
            self.settings = settings
            self.last_status = {"state": "waiting", "label": "Waiting"}

        def discover(self, gateway_url):
            assert gateway_url == "http://gw1100.local"
            return {
                "ok": True,
                "gateway_url": gateway_url,
                "gateway_id": "ecowitt-e8db840f1543",
                "gateway_model": "GW1100A_V2.3.1",
                "inventory": [{"id": "E8", "name": "7-in-1", "signal": 3}],
                "rain_source": "traditional",
                "rain_reset_hour": 9,
                "live_metric_count": 12,
            }

        def disable(self):
            self.last_status.update(state="disabled")

        def status(self):
            return {
                **self.last_status,
                "enabled": self.settings.gateway_enabled,
                "gateway_url": self.settings.gateway_url,
            }

    settings_path = tmp_path / "settings.json"
    monkeypatch.setattr(AppSettings, "settings_path", settings_path)
    app = make_app()
    app.state.gateway = FakeGateway(app.state.settings)
    client = TestClient(app)
    request = {
        "gateway_url": "http://gw1100.local",
        "csrf_token": "test-token",
    }

    discovered = client.post("/api/ecowitt/discover", json=request)
    assert discovered.status_code == 200
    assert discovered.json()["inventory"][0]["name"] == "7-in-1"

    saved = client.post(
        "/api/ecowitt/save",
        json={**request, "poll_interval_seconds": 120},
    )
    assert saved.status_code == 200
    assert app.state.settings.gateway_id == "ecowitt-e8db840f1543"
    assert app.state.settings.poll_interval_seconds == 120
    assert settings_path.exists()
    assert saved.json()["initial_reading_stored"] is True
    assert app.state.poller.poll_calls == 1
    assert app.state.poller.schedule_resets == 1

    status = client.get("/api/ecowitt/status")
    assert status.json()["enabled"] is True

    disabled = client.post(
        "/api/ecowitt/disable", json={"csrf_token": "test-token"}
    )
    assert disabled.status_code == 200
    assert app.state.settings.gateway_enabled is False


def test_ecowitt_mutations_require_csrf() -> None:
    app = make_app()
    app.state.gateway = object()

    response = TestClient(app).post(
        "/api/ecowitt/discover", json={"gateway_url": "http://gw1100.local"}
    )

    assert response.status_code == 403


@pytest.mark.parametrize("endpoint", ["discover", "save"])
def test_ecowitt_errors_keep_diagnostics_in_logs(endpoint, caplog) -> None:
    diagnostic = "ConnectionError: private-gateway.example:8767 /private/operator/config"

    class FailingGateway:
        def discover(self, gateway_url):
            raise EcowittGatewayError(diagnostic)

        def discover_for_save(self, gateway_url):
            raise EcowittGatewayError(diagnostic)

    app = make_app()
    app.state.gateway = FailingGateway()
    original_url = app.state.settings.gateway_url
    with caplog.at_level(logging.WARNING, logger="caelus.routes"):
        response = TestClient(app).post(
            f"/api/ecowitt/{endpoint}",
            json={"gateway_url": "http://gateway.local", "csrf_token": "test-token"},
        )
    assert response.status_code == 400
    assert response.json()["ok"] is False
    assert "see server logs" in response.json()["error"]
    for private_value in (diagnostic, "private-gateway.example", "/private/operator/config"):
        assert private_value not in response.text
    assert diagnostic in caplog.text
    assert app.state.settings.gateway_url == original_url
    assert app.state.poller.poll_calls == 0


def test_ecowitt_status_hides_diagnostics_without_changing_private_state() -> None:
    app = make_app()
    gateway = EcowittGateway(app.state.settings)
    app.state.gateway = gateway
    diagnostic = "private-gateway.example /private/operator/config"
    fields = ("last_error", "connection_error", "inventory_error")
    gateway.last_status.update({field: diagnostic for field in fields})
    client = TestClient(app)
    response = client.get("/api/ecowitt/status")
    assert response.status_code == 200
    assert diagnostic not in response.text
    for field in fields:
        assert "See server logs" in response.json()[field]
        assert gateway.last_status[field] == diagnostic
    gateway.last_status.update({field: "" for field in fields})
    cleared = client.get("/api/ecowitt/status").json()
    assert all(cleared[field] == "" for field in fields)


def test_manual_poll_requires_csrf_before_calling_poller() -> None:
    app = make_app()
    client = TestClient(app)
    for data in ({}, {"csrf_token": "incorrect"}):
        response = client.post("/poll", data=data, headers={"Origin": "https://untrusted.example"})
        assert response.status_code == 403
    assert app.state.poller.poll_calls == 0
    response = client.post("/poll", data={"csrf_token": "test-token"})
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert app.state.poller.poll_calls == 1


def test_dashboard_tolerates_astronomy_payload_from_running_older_code(monkeypatch) -> None:
    monkeypatch.setattr(routes_module, "astronomy_context", lambda _settings: moon_phase_context())

    response = TestClient(make_app()).get("/")

    assert response.status_code == 200
    assert 'data-bright-limb-angle="0"' in response.text
    assert 'data-phase-index="4" data-illumination="100"' in response.text
    assert 'id="daylightDuration">—</h2>' in response.text


def test_sunlight_card_layout_and_refresh_contract() -> None:
    root = Path(__file__).resolve().parents[1]
    css = (root / "static" / "styles.css").read_text(encoding="utf-8")
    script = (root / "static" / "dashboard.js").read_text(encoding="utf-8")

    assert "grid-template-columns: repeat(3, minmax(0, 1fr))" in css
    assert ".daylight-times dd { order: -1;" in css
    assert "--daylight-title-color: var(--accent);" in css
    assert "--daylight-data-color: var(--ink);" in css
    assert "--daylight-status-color: var(--warm);" in css
    assert "border: 1px solid var(--daylight-track-color);" in css
    assert "border-bottom: 1px solid var(--daylight-horizon-color);" in css
    assert "--daylight-track-color: var(--surface-accent);" in css
    assert "color: var(--daylight-sun-color);" in css
    assert "--daylight-sun-color: #ffb000;" in css
    assert "bottom: calc(var(--sun-rise, 0) * 5rem);" in css
    assert "transform: translate(-50%, 50%);" in css
    assert "Math.sqrt(1 - horizontalOffset ** 2)" in script
    assert "function formatSolarTime(value)" in script
    assert "northPoleDaylight" not in script
    assert "southPoleDaylight" not in script
    assert 'moon.next_season_label ?? "—"' in script
    assert "moon.next_eclipses" in script
    assert "moon.eclipse_calculation_available" in script


def test_current_reading_hero_reserves_space_for_precise_values() -> None:
    root = Path(__file__).resolve().parents[1]
    css = (root / "static" / "styles.css").read_text(encoding="utf-8")

    assert "grid-template-columns: 7rem minmax(0, 1fr);" in css
    assert ".reading-hero .temperature-number { font-size: clamp(4rem, 6vw, 6rem); }" in css
    assert "min-width: 0; text-align: left; white-space: nowrap;" in css


def test_sunny_beach_and_daylight_desert_theme_contract() -> None:
    root = Path(__file__).resolve().parents[1]
    template = (root / "templates" / "dashboard.html").read_text(encoding="utf-8")
    css = (root / "static" / "styles.css").read_text(encoding="utf-8")

    assert "Sunny Beach" in template
    assert "Ocean Island" not in template
    assert "sunny-beach.webp" in css
    assert "desert-clear.webp" in css
    assert ".theme-desert, .theme-swatch-desert" in css
    assert (root / "static" / "backgrounds" / "sunny-beach.webp").is_file()
    assert (root / "static" / "backgrounds" / "desert-clear.webp").is_file()
    assert not (root / "static" / "backgrounds" / "island.webp").exists()
    assert not (root / "static" / "backgrounds" / "desert.webp").exists()


def test_metric_display_style_settings_contract() -> None:
    response = TestClient(make_app()).get("/")
    root = Path(__file__).resolve().parents[1]
    css = (root / "static" / "styles.css").read_text(encoding="utf-8")

    assert "Pressure unit" not in response.text
    assert 'data-metric-style-key="temperature"' in response.text
    assert "data-all-metric-styles" in response.text
    assert "<span>All metrics</span>" in response.text
    assert ">24Hr Graph</option>" in response.text
    assert ">6Hr Graph</option>" in response.text
    assert ">Gauge</option>" in response.text
    assert ".metric-style-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr))" in css
    assert ".metric-style-bulk { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr))" in css
    assert response.text.count('class="appearance-section"') == 5
    assert "<strong>Theme</strong>" in response.text
    assert "<strong>Metrics</strong>" in response.text
    headings = re.findall(
        r'<details class="appearance-section"[^>]*>\s*<summary>(?:<span>)?<strong>([^<]+)</strong>',
        response.text,
    )
    assert headings == ["Language &amp; Region", "Map", "Metric Display", "Metrics", "Theme"]
    controls = ("data-metric-display-station", "data-all-metric-styles", "data-metric-tile-style-selector")
    positions = [response.text.index(control) for control in controls]
    assert positions == sorted(positions)
    for label in ("Theme", "Chrome", "Brass", "Brass + Mahogany"):
        assert f">{label}</option>" in response.text
    assert 'data-save-pane="appearance"' in response.text
    assert ".appearance-pane-scroll" in css
    assert '.appearance-section > summary::before { content: "▶";' in css
    assert '.appearance-section[open] > summary::before { content: "▼";' in css
    assert ".appearance-section > summary::after" not in css
    script = (root / "static" / "dashboard.js").read_text(encoding="utf-8")
    assert "function updateAllMetricStyles()" in script
    assert 'allMetricStyles?.addEventListener("change"' in script


def test_settings_label_and_metric_expansion_contract() -> None:
    response = TestClient(make_app()).get("/")
    root = Path(__file__).resolve().parents[1]
    script = (root / "static" / "dashboard.js").read_text(encoding="utf-8")

    assert "System Settings" not in response.text
    assert 'aria-label="Open settings" title="Settings"><span aria-hidden="true">⚙</span></button>' in response.text
    assert 'data-toggle-weather-metrics aria-expanded="false"' in response.text
    assert 'aria-controls="weatherMetricGrid"' in response.text
    assert "card.hidden = !expanded && index >= 4" in script
    assert 'window.localStorage.getItem(expansionStorageKey) === "true"' in script
    assert "storeExpansionState(expanded)" in script
    assert 'icon.textContent = expanded ? "▼" : "▶"' in script
    assert response.text.index("data-toggle-weather-metrics") < response.text.index("24-hour sensor metrics")


def test_primary_metric_display_style_defaults() -> None:
    response = TestClient(make_app()).get("/")
    root = Path(__file__).resolve().parents[1]
    script = (root / "static" / "dashboard.js").read_text(encoding="utf-8")

    assert '<span>Outdoor relative humidity</span>' in response.text
    assert 'preferences.styles[key] ?? (key === "rain_total" ? "gauge" : "graph24hr")' in script
    primary_positions = [
        response.text.index(f'data-metric-style-key="{key}"')
        for key in ("temperature", "humidity", "wind_dir", "rain_total")
    ]
    first_remaining_position = response.text.index('data-metric-style-key="absolute_pressure"')
    assert primary_positions == sorted(primary_positions)
    assert primary_positions[-1] < first_remaining_position
    humidity_control = response.text[primary_positions[1]:primary_positions[2]]
    rain_control = response.text[primary_positions[3]:first_remaining_position]
    assert '<option value="graph24hr" selected>24Hr Graph</option>' in humidity_control
    assert '<option value="gauge" selected>Gauge</option>' in rain_control


def test_map_interaction_gate_and_metric_graph_contract() -> None:
    root = Path(__file__).resolve().parents[1]
    css = (root / "static" / "styles.css").read_text(encoding="utf-8")
    script = (root / "static" / "dashboard.js").read_text(encoding="utf-8")

    assert 'windyGuard.addEventListener("click"' in script
    assert 'windyInteraction.addEventListener("mouseleave"' in script
    assert 'event.key === "Escape"' in script
    assert 'fetch(stationUrl("/api/metrics/24h")' in script
    assert "function drawMetricGraph(" in script
    assert "const height = 230;" in script
    assert ".weather-metric-graph { display: block; width: 100%; height: 230px;" in css
    assert "const rollingStart = generatedTime - (hours * 60 * 60 * 1000)" in script
    assert "const start = Math.max(rollingStart, points[0].time)" in script
    assert "const end = latestTime > start ? latestTime : start + 1" in script
    assert "const yTickCount = 4;" in script
    assert "context.fillText(formatAxisValue(tickValue), left - 8, tickY);" in script
    assert "points.reduce((sum, point) => sum + point.value, 0) / points.length" in script
    assert "displayedMetric.stats_by_hours" in script
    assert 't("AVG {value}", {value: metricValue(average, metric.decimals, metric.unit)})' in script
    assert "function drawWindRose(" in script
    assert 't("{hours}-hour Wind-Rose", {hours})' in script
    assert '{maximum: 5, label: "0–5"' in script
    assert "function drawMetricGauge(" in script
    assert "rain_total: 100" in script
    assert "rain_week: 300" in script
    assert "rain_month: 500" in script
    assert "rain_year: 1500" in script
    assert "Math.max(1500, Math.ceil(observedMaxMm / 500) * 500)" in script
    assert '["#d9f2ff", "#a9dcf5", "#6abce5", "#2c8fca", "#0d4f91"]' in script
    assert "Math.max(0, rawValue)" in script
    assert "function drawCompassGauge(" in script
    assert 'displayStyle === "graph24hr" ? "graph6hr"' in script
    assert "wind-rose-controls" not in script
    assert ".windy-map-interaction.is-active .windy-map-guard" in css
    assert "grid-template-columns: repeat(4, minmax(0, 1fr))" in css
    assert ".wind-rose-controls" in css


def test_full_screen_metric_graph_range_api_accepts_only_supported_windows() -> None:
    client = TestClient(make_app())

    response = client.get("/api/metrics/range?hours=696")

    assert response.status_code == 200
    assert response.json()["hours"] == 696
    assert client.get("/api/metrics/range?hours=2").status_code == 422


def test_full_screen_graph_enforces_four_metric_axes_contract() -> None:
    root = Path(__file__).resolve().parents[1]
    template = (root / "templates" / "dashboard.html").read_text(encoding="utf-8")
    script = (root / "static" / "dashboard.js").read_text(encoding="utf-8")
    css = (root / "static" / "styles.css").read_text(encoding="utf-8")

    assert '<h2 id="graphDialogTitle">Caelus Graphum</h2>' in template
    assert "Full-Screen Graph" not in template
    assert "if (selected.length > 4)" in script
    assert '"A maximum of four metrics can be graphed."' in script
    assert 'const side = index < 2 ? "left" : "right";' in script
    assert "plotLeft - sideIndex * 62" in script
    assert "plotRight + sideIndex * 62" in script
    assert "function drawFullScreenGraph(" in script
    assert "earliestDataTime > requestedStartTime" in script
    assert "const endTime = startTime + requestedDuration;" in script
    assert 'data-graph-custom-dates' in template
    assert "let fullGraphRequestSequence = 0;" in script
    assert "requestSequence !== fullGraphRequestSequence" in script
    assert "if (graphDialog?.open && renderedGraphPayload)" in script
    assert "renderSelectedFullGraph({silent: true})" in script
    assert "data-close-graph" in (root / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert "data-render-graph" not in (root / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert "grid-template-columns: clamp(17rem, 19vw, 20rem) minmax(0, 1fr)" in css
    assert ".graph-controls-footer" not in css


def test_health_reports_failed_poller() -> None:
    response = TestClient(make_app(FakeTask(done=True))).get("/healthz")

    assert response.status_code == 503
    assert response.json()["status"] == "degraded"


def test_settings_requires_csrf_token() -> None:
    response = TestClient(make_app()).post(
        "/settings",
        data={
            "gateway_url": "http://192.168.1.100/weatherstation",
            "poll_interval_seconds": "300",
        },
    )

    assert response.status_code == 403


def test_settings_accepts_valid_values_with_csrf_token(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(AppSettings, "settings_path", tmp_path / "settings.json")
    app = make_app()

    response = TestClient(app).post(
        "/settings",
        data={
            "gateway_url": "http://192.168.1.10/weatherstation",
            "poll_interval_seconds": "60",
            "theme": "desert",
            "retention_days": "90",
            "export_format": "json",
            "windy_iframe_url": "https://embed.windy.com/embed2.html?lat=1",
            "csrf_token": "test-token",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert app.state.settings.gateway_url == "http://192.168.1.10/weatherstation"
    assert app.state.settings.theme == "desert"
    assert AppSettings.settings_path.exists()


def test_appearance_pane_saves_without_other_settings_fields(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(AppSettings, "settings_path", tmp_path / "settings.json")
    app = make_app()
    original_gateway = app.state.settings.gateway_url

    response = TestClient(app).post(
        "/settings",
        data={
            "settings_pane": "appearance",
            "theme": "river",
            "unit_system": "metric",
            "metric_tile_style": "brass_mahogany",
            "metric_display_styles": '{"temperature":"gauge","humidity":"graph6hr"}',
            "csrf_token": "test-token",
        },
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True, "pane": "appearance"}
    assert app.state.settings.metric_tile_style == "brass_mahogany"
    assert AppSettings.load().metric_tile_style == "brass_mahogany"
    assert app.state.settings.theme == "river"
    assert app.state.settings.unit_system == "metric"
    assert app.state.settings.pressure_unit == "auto"
    assert app.state.settings.metric_display_styles == {
        "temperature": "gauge", "humidity": "graph6hr"
    }
    assert app.state.settings.gateway_url == original_gateway
    assert AppSettings.load().theme == "river"
    assert AppSettings.load().unit_system == "metric"
    assert AppSettings.load().pressure_unit == "auto"
    assert AppSettings.load().metric_display_styles["temperature"] == "gauge"


def test_custom_theme_routes_create_list_delete_and_require_csrf(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(AppSettings, "settings_path", tmp_path / "settings.json")
    app = make_app()
    app.state.theme_manager = ThemeManager(tmp_path)
    image = io.BytesIO()
    Image.new("RGB", (640, 360), "#78a889").save(image, "PNG")
    client = TestClient(app)

    denied = client.post(
        "/api/themes",
        data={"name": "My Garden", "image_names": "Morning", "palettes": "pale_sage"},
        files={"images": ("morning.png", image.getvalue(), "image/png")},
    )
    assert denied.status_code == 403

    oversized = client.post(
        "/api/themes",
        data={"name": "Too Large", "image_names": "Huge", "palettes": "pale_sage", "csrf_token": "test-token"},
        files={"images": ("huge.png", b"0" * (5 * 1024 * 1024 + 1), "image/png")},
    )
    assert oversized.status_code == 422
    assert "5 MB or smaller" in oversized.json()["detail"]

    created = client.post(
        "/api/themes",
        data={"name": "My Garden", "image_names": "Morning", "palettes": "pale_sage", "csrf_token": "test-token"},
        files={"images": ("morning.png", image.getvalue(), "image/png")},
    )
    assert created.status_code == 200
    payload = created.json()
    selection = payload["theme"]["images"][0]["selection"]
    assert payload["styles"][selection].startswith("--scene-image:")
    assert client.get("/api/themes").json()["themes"][0]["name"] == "My Garden"

    app.state.settings.theme = selection
    deleted = client.request("DELETE", f"/api/themes/{payload['theme']['id']}", data={"csrf_token": "test-token"})
    assert deleted.status_code == 200
    assert deleted.json()["fallback"] == "garden"
    assert app.state.settings.theme == "garden"


def test_settings_rejects_non_http_gateway_with_csrf_token() -> None:
    response = TestClient(make_app()).post(
        "/settings",
        data={
            "gateway_url": "file:///etc/passwd",
            "poll_interval_seconds": "300",
            "csrf_token": "test-token",
        },
    )

    assert response.status_code == 422


def test_saved_location_and_forecast_render_without_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(AppSettings, "settings_path", tmp_path / "settings.json")
    app = make_app()
    original_settings = app.state.settings
    client = TestClient(app)
    for pane, fields in (
        ("location", {"location_name": "Updated station", "timezone_name": "America/Denver"}),
        ("forecast", {"forecast_provider": "open_meteo"}),
    ):
        response = client.post("/settings", data={
            "csrf_token": "test-token", "settings_pane": pane, **fields,
        })
        assert response.status_code == 200
        assert response.json()["ok"]
    assert app.state.settings is original_settings
    dashboard = client.get("/").text
    assert '<h1 id="station-title">Updated station</h1>' in dashboard
    assert '<span class="provider-label">open meteo</span>' in dashboard
    assert AppSettings.load().forecast_provider == "open_meteo"


def test_appearance_saves_the_windy_url_independently_of_data(tmp_path, monkeypatch):
    monkeypatch.setattr(AppSettings, "settings_path", tmp_path / "settings.json")
    app = make_app()
    client = TestClient(app)
    token = {"csrf_token": "test-token"}
    url = "https://embed.windy.com/embed2.html?zoom=9"
    response = client.post("/settings", data={
        **token, "settings_pane": "appearance", "windy_iframe_url": url, "retention_days": "35",
    })
    assert response.json() == {"ok": True, "pane": "appearance"}
    assert AppSettings.load().windy_iframe_url == url
    assert AppSettings.load().retention_days == 366
    assert 'data-windy-map src="https://embed.windy.com/embed2.html?zoom=9&amp;' in client.get("/").text

    invalid = client.post("/settings", data={
        **token, "settings_pane": "appearance", "windy_iframe_url": "https://example.com/embed2.html", "theme": "desert",
    })
    assert invalid.status_code == 422
    assert AppSettings.load().theme == "garden"
    assert AppSettings.load().windy_iframe_url == url

    data = client.post("/settings", data={
        **token, "settings_pane": "data", "windy_iframe_url": "https://example.com/embed2.html", "retention_days": "35",
    })
    assert data.json() == {"ok": True, "pane": "data"}
    assert AppSettings.load().retention_days == 35
    assert AppSettings.load().windy_iframe_url == url


def test_safari_home_screen_icon_uses_full_size_app_artwork():
    client = TestClient(make_app())
    response = client.get("/apple-touch-icon.png")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    with Image.open(io.BytesIO(response.content)) as icon:
        assert icon.format == "PNG"
        assert icon.size == (180, 180)
    expected = Path(__file__).resolve().parents[1] / "static/icons/caelus-apple-touch-icon.png"
    assert response.content == expected.read_bytes()
    response = client.head("/apple-touch-icon.png")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == b""


def test_weather_climate_endpoint_returns_snapshot_without_http_cache():
    app = make_app()
    class Climate:
        def snapshot(self, settings):
            assert settings is app.state.settings
            return {'status': 'warming'}
    app.state.weather_climate_service = Climate()
    response = TestClient(app).get('/api/weather-climate')
    assert response.json() == {'status': 'warming'}
    assert response.headers['cache-control'] == 'no-store'
    del app.state.weather_climate_service
    assert TestClient(app).get('/api/weather-climate').json() == {'status': 'unavailable'}


def test_station_selector_is_in_current_readings_heading():
    from caelus.stations import StationRuntime

    app = make_app()
    app.state.stations = {
        "ecowitt": StationRuntime("ecowitt", "Ecowitt", None, app.state.data_logger, app.state.poller),
    }
    response = TestClient(app).get("/")
    footer = response.text.split('<footer class="readings-footer"', 1)[1].split('</footer>', 1)[0]
    heading = response.text.split('<div class="readings-heading">', 1)[1].split('</div>', 1)[0]
    assert 'data-station-picker' in heading
    assert 'value="ecowitt" selected' in heading
    assert 'Right outside' not in heading
    assert 'data-station-picker' not in footer
    assert response.text.count('data-station-picker') == 1


def test_current_readings_footer_uses_runtime_station_health():
    from caelus.gateway import EcowittGateway
    app = make_app()
    app.state.settings.gateway_enabled = True
    app.state.gateway = EcowittGateway(app.state.settings)
    app.state.gateway.last_status.update(
        state="online", last_success=datetime.now(timezone.utc).isoformat(),
        inventory=[{"family": "wh69", "signal": 3, "battery": "1"}],
    )
    client = TestClient(app)
    response = client.get("/")
    assert 'data-battery-status="LOW"' in response.text
    assert 'data-battery-label>Replace</span>' in response.text
    assert 'data-station-state' not in response.text
    assert client.get("/api/ecowitt/status").json()["station"] == {"reporting": True, "battery_status": "LOW"}
    app.state.gateway.last_status["state"] = "offline"
    response = client.get("/")
    assert 'data-battery-status="UNKNOWN"' in response.text
    assert 'data-battery-label>Unknown</span>' in response.text
    assert 'data-reading-field="temperature">0.0' in response.text


@pytest.mark.parametrize('system,expected_feels,expected_chill,unit', [
    ('imperial', 20.0, 6.2, '°F'), ('metric', -6.7, -14.3, '°C'),
])
def test_derived_temperatures_render_and_refresh(system, expected_feels, expected_chill, unit):
    app = make_app()
    app.state.settings.unit_system = system
    app.state.data_logger.get_latest = lambda: {
        'temperature': 20, 'feels_like': 20, 'wind_chill': 6.2189,
    }
    client = TestClient(app)
    html = client.get('/').text
    assert f'{expected_feels} {unit}</dd>' in html
    assert f'{expected_chill} {unit}</dd>' in html
    payload = client.get('/api/readings/current').json()
    assert payload['reading']['feels_like'] == expected_feels
    assert payload['reading']['wind_chill'] == expected_chill
    assert payload['display_units']['feels_like'] == unit
    assert payload['display_units']['wind_chill'] == unit


@pytest.mark.parametrize('unit_system', ['imperial', 'metric'])
def test_forecast_thermal_values_use_compact_labels_and_selected_units(unit_system):
    from datetime import date
    from types import SimpleNamespace
    from caelus.forecast import _daily_detail, normalize_open_meteo

    rows = normalize_open_meteo({'hourly': {
        'time': ['2026-10-26T06:00Z', '2026-10-26T12:00Z'],
        'temperature_2m': [20, 41], 'relative_humidity_2m': [70, 91],
        'wind_speed_10m': [15, 0.2],
    }}, 'UTC')
    day = _daily_detail(rows, date(2026, 10, 26), 'UTC')
    forecast = {'ok': True, 'provider_label': 'Fixture', 'condition': 'Clear',
                'icon_key': 'sunny', 'high_f': 41, 'low_f': 20, 'high_c': 5, 'low_c': -6.7,
                'precip_probability': 0, 'precip_label': 'Rain chance',
                'hours': rows, 'days': [day]}
    app = make_app()
    app.state.settings.unit_system = unit_system
    app.state.forecast_service = SimpleNamespace(get=lambda settings: forecast)
    html = TestClient(app).get('/').text
    assert 'FL: Feels Like · WC: Wind Chill' in html
    assert 'title="Feels Like" aria-label="Feels Like">FL ' in html
    assert 'title="Wind Chill" aria-label="Wind Chill">WC ' in html
    assert 'aria-label="Feels Like minimum to maximum">FL ' in html
    assert '>WC —</small>' in html
    if unit_system == 'imperial':
        assert '>FL 6°F</small>' in html
        assert '>FL 6–38°F</small>' in html
        assert '>WC 6°F</small>' in html
    else:
        assert '>FL -14°C</small>' in html
        assert '>FL -14–4°C</small>' in html
        assert '>WC -14°C</small>' in html


@pytest.mark.parametrize('altitude,unit,expected', [('5000', 'ft', 1524), ('1500', 'm', 1500), ('0', 'm', 0), ('', 'ft', None)])
def test_location_altitude_save_and_clear(altitude, unit, expected, tmp_path, monkeypatch):
    monkeypatch.setattr(AppSettings, 'settings_path', tmp_path / 'settings.json')
    app = make_app()
    app.state.settings.altitude_m = 100
    client = TestClient(app)
    response = client.post('/settings', data={
        'csrf_token': 'test-token', 'settings_pane': 'location',
        'altitude': altitude, 'altitude_unit': unit,
    })
    assert response.status_code == 200
    assert app.state.settings.altitude_m == expected
    assert AppSettings.load().altitude_m == expected


@pytest.mark.parametrize('altitude,unit', [('nan', 'm'), ('inf', 'm'), ('9001', 'm'), ('-501', 'm'), ('abc', 'ft'), ('100', 'km')])
def test_invalid_altitude_location_save_is_atomic(altitude, unit, tmp_path, monkeypatch):
    monkeypatch.setattr(AppSettings, 'settings_path', tmp_path / 'settings.json')
    app = make_app()
    response = TestClient(app).post('/settings', data={
        'csrf_token': 'test-token', 'settings_pane': 'location', 'location_name': 'Changed',
        'altitude': altitude, 'altitude_unit': unit,
    })
    assert response.status_code == 422
    assert app.state.settings.location_name == ''
    assert app.state.settings.altitude_m is None
    assert not AppSettings.settings_path.exists()


def test_altitude_is_owned_by_location_pane(tmp_path, monkeypatch):
    monkeypatch.setattr(AppSettings, 'settings_path', tmp_path / 'settings.json')
    app = make_app()
    app.state.settings.altitude_m = 1524
    client = TestClient(app)
    assert client.post('/settings', data={
        'csrf_token': 'test-token', 'settings_pane': 'forecast', 'altitude': 'invalid',
    }).status_code == 200
    assert client.post('/settings', data={
        'csrf_token': 'test-token', 'settings_pane': 'location', 'location_name': 'New name',
    }).status_code == 200
    assert app.state.settings.altitude_m == 1524
    assert 'name="altitude" value="5000.0"' in client.get('/').text
    app.state.settings.unit_system = 'metric'
    assert 'name="altitude" value="1524"' in client.get('/').text


def test_acurite_current_pressure_uses_adjusted_value_when_altitude_configured():
    from caelus.stations import StationRuntime

    app = make_app()
    app.state.settings.altitude_m = 1524
    app.state.stations = {
        'acurite_usb': StationRuntime('acurite_usb', 'AcuRite', None, app.state.data_logger, app.state.poller),
    }
    app.state.data_logger.get_latest = lambda: {'pressure': 30.0, 'indoor_absolute_pressure': 24.8}
    client = TestClient(app)
    response = client.get('/?station=acurite_usb')
    assert 'Barometric pressure</span><strong data-reading-field="pressure"' in response.text
    assert client.get('/api/readings/current?station=acurite_usb').json()['reading']['pressure'] == 30.0
    app.state.settings.altitude_m = None
    assert 'Absolute pressure</span><strong data-reading-field="indoor_absolute_pressure"' in client.get('/?station=acurite_usb').text


def test_invalid_tile_finish_keeps_appearance_save_atomic(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(AppSettings, "settings_path", tmp_path / "settings.json")
    app = make_app()
    original_theme = app.state.settings.theme
    response = TestClient(app).post("/settings", data={
        "csrf_token": "test-token", "settings_pane": "appearance",
        "theme": "river", "metric_tile_style": "plastic",
    })
    assert response.status_code == 422
    assert app.state.settings.theme == original_theme
    assert app.state.settings.metric_tile_style == "theme"
    assert not AppSettings.settings_path.exists()


def test_other_settings_panes_preserve_tile_finish(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(AppSettings, "settings_path", tmp_path / "settings.json")
    app = make_app()
    app.state.settings.metric_tile_style = "chrome"
    response = TestClient(app).post("/settings", data={
        "csrf_token": "test-token", "settings_pane": "forecast",
        "forecast_provider": "met_no", "metric_tile_style": "brass",
    })
    assert response.status_code == 200
    assert app.state.settings.metric_tile_style == "chrome"


def test_all_menu_disclosures_start_collapsed() -> None:
    response = TestClient(make_app()).get("/")
    details = re.findall(r"<details\b[^>]*>", response.text)
    assert details
    assert all(not re.search(r"\sopen(?:\s|=|>)", tag) for tag in details)
