import asyncio
import io
import json
import sqlite3
import wave
from contextlib import asynccontextmanager, closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from queue import Queue
from threading import Event
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import caelus.announcements as announcements
import caelus.routes as routes
import caelus.speech as speech
from caelus.localization import DisplayLocale
from caelus.observations import ChannelCapability
from caelus.settings import AppSettings


def rule(**changes):
    return {"id": "a" * 32, "name": "Morning", "time": "07:00", "weekdays": [0, 1, 2, 3, 4],
            "enabled": True, "today": True, **changes}


def audio_sample(frames=b"\x01\x00" * 100):
    data = io.BytesIO()
    with wave.open(data, "wb") as clip:
        clip.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
        clip.writeframes(frames)
    return data.getvalue()


@pytest.mark.parametrize("changes", [
    {"time": "24:00"}, {"weekdays": [True]}, {"weekdays": []}, {"hours": -1}, {"days": 7},
    {"today": False}, {"stations": {"ecowitt": ["unsupported"]}}, {"enabled": "true"}, {"current_time": 1},
    {"schedule": "noon"}, {"schedule": []}, {"schedule": "time", "time": ""},
])
def test_invalid_announcement_settings_are_rejected(changes):
    with pytest.raises(ValueError):
        announcements.validate_announcements([rule(**changes)])


def test_station_picker_distinguishes_a_connection_from_fresh_data():
    def runtime(name, fresh):
        return SimpleNamespace(name=name, adapter=SimpleNamespace(
            capabilities=lambda: (ChannelCapability("primary", ("temperature",)),),
            status=lambda: {"enabled": True, "connected": True, "observation_fresh": fresh},
        ))

    stations = {"ecowitt": runtime("Ecowitt", True), "acurite_usb": runtime("AcuRite", False)}
    options = announcements.station_metric_options(stations, with_status=True)
    assert [(option["key"], option["receiving"]) for option in options] == [("ecowitt", True), ("acurite_usb", False)]
    assert [option["key"] for option in announcements.station_metric_options(stations)] == ["ecowitt", "acurite_usb"]


def test_forecast_owns_voice_and_rules_while_appearance_captures_language(monkeypatch, tmp_path):
    monkeypatch.setattr(AppSettings, "settings_path", tmp_path / "settings.json")
    app = FastAPI()
    app.state.settings = AppSettings()
    app.state.csrf_token = "token"
    app.state.stations = {"ecowitt": SimpleNamespace(name="Ecowitt", adapter=SimpleNamespace(
        capabilities=lambda: (ChannelCapability("primary", ("temperature",)),),
    ))}
    routes.register_routes(app)
    selections = [
        rule(stations={"ecowitt": ["temperature"]}, hours=3, days=2),
        rule(id="b" * 32, schedule="sunrise", time=None),
        rule(id="c" * 32, schedule="sunset", time=""),
    ]
    with TestClient(app) as client:
        assert client.post("/settings", data={
            "csrf_token": "token", "settings_pane": "forecast", "announcement_voice": "female",
            "announcements": json.dumps(selections), "language_mode": "english",
        }).status_code == 200
        assert client.post("/settings", data={
            "csrf_token": "token", "settings_pane": "forecast", "announcement_voice": "male",
            "announcements": json.dumps([rule(stations={"ecowitt": ["indoor_temperature"]})]),
        }).status_code == 422
        assert client.post("/settings", data={
            "csrf_token": "token", "settings_pane": "appearance", "language_mode": "system",
            "announcement_voice": "none", "announcements": "false",
        }, headers={"Accept-Language": "fr-CA"}).status_code == 200
        loaded = AppSettings.load()
        assert loaded.announcement_voice == "female"
        assert loaded.announcements == announcements.validate_announcements(selections)
        assert [(entry["schedule"], entry["time"]) for entry in loaded.announcements] == [
            ("time", "07:00"), ("sunrise", ""), ("sunset", ""),
        ]
        assert loaded.language_mode == "system"
        assert announcements.announcement_locale(loaded) == DisplayLocale("fr-CA", "fr-CA")

        calls = []
        def render(text, locale, variant):
            calls.append((text, locale, variant))
            return audio_sample(), "eSpeak NG"
        monkeypatch.setattr(routes, "render_speech", render)
        assert client.post("/api/announcements/preview", data={"voice": "male"}).status_code == 403
        preview = client.post("/api/announcements/preview", data={"voice": "male", "csrf_token": "token"},
                              headers={"Accept-Language": "en-US"})
        assert preview.status_code == 200
        assert preview.headers["x-speech-engine"] == "eSpeak NG"
        assert preview.content == audio_sample()
        assert calls == [("Caelus. Prévisions du jour.", DisplayLocale("fr-CA", "fr-CA"), "male")]
        assert app.state.settings.announcement_voice == "female"


def test_announcement_uses_forecast_horizons_and_keeps_zero_in_station_units(monkeypatch):
    now = datetime(2026, 12, 3, 14, tzinfo=timezone.utc)
    settings = AppSettings(timezone="America/Denver", latitude=40, longitude=-105, unit_system="metric")
    forecast = {"ok": True, "updated_at": now.isoformat(), "summary": "Clear", "low_c": -3, "high_c": 5,
                "precip_probability": 0, "hours": [
                    {"time": (now + timedelta(hours=offset)).isoformat(), "condition": condition, "temperature_f": 32}
                    for offset, condition in ((-1, "Expired weather"), (0, "Current hour"), (1, "Outside horizon"))
                ], "days": [
                    {"date": "2026-12-04", "summary": "Friday forecast"},
                    {"date": "2026-12-05", "summary": "Outside daily horizon"},
                ]}
    monkeypatch.setattr(announcements, "astronomy_context", lambda settings, at: {
        "daylight_hours": 9.5, "sunrise": "07:10", "sunset": "16:40",
    })
    monkeypatch.setattr(announcements, "moon_phase_context", lambda at: {"name": "Waning crescent"})

    def runtime(name, timestamp, temperature):
        return SimpleNamespace(name=name, adapter=SimpleNamespace(status=lambda: {"observation_fresh": True}),
                               poller=SimpleNamespace(settings=SimpleNamespace(poll_interval_seconds=60)),
                               data_logger=SimpleNamespace(get_latest=lambda: {
                                   "timestamp": timestamp.isoformat(), "temperature": temperature,
                               }))

    stations = {"ecowitt": runtime("Ecowitt", now - timedelta(seconds=30), 32),
                "acurite_usb": runtime("AcuRite", now - timedelta(minutes=5), 70)}
    entry = announcements.validate_announcements([rule(hours=1, days=1, daylight=True, moon=True,
        stations={"ecowitt": ["temperature"], "acurite_usb": ["temperature"]})])[0]
    parts = announcements.compose_announcement(entry, settings, now, stations, SimpleNamespace(get=lambda _: forecast))
    text = " ".join(parts)
    assert "Low -3 degrees Celsius, High 5 degrees Celsius" in text
    assert "Rain chance, 0 percent" in text
    assert "Current hour, 0 degrees Celsius" in text
    assert "Friday forecast" in text
    assert "Outside" not in text and "Expired" not in text
    assert parts[3:6] == ["Sunlight today. 9 hours, 30 minutes.", "Sunrise. 7:10\u202fAM.", "Sunset. 4:40\u202fPM."]
    assert "Waning crescent" in text
    assert "Ecowitt. Outdoor temperature. 0 degrees Celsius" in text
    assert "AcuRite" not in text


def test_announcement_can_speak_only_station_local_time_and_location():
    now = datetime(2026, 12, 3, 14, 37, tzinfo=timezone.utc)
    settings = AppSettings(timezone="America/Denver", location_name="Garden Ridge")
    entry = announcements.validate_announcements([rule(today=False, current_time=True, location=True)])[0]
    assert announcements.compose_announcement(entry, settings, now, {}, None) == [
        "Current time. 7:37\u202fAM.", "Location. Garden Ridge.",
    ]
    settings.location_name = ""
    settings.latitude, settings.longitude = 40.001, -105.1234
    assert announcements.compose_announcement(entry, settings, now, {}, None)[-1] == (
        "Latitude 40.001, Longitude -105.1234."
    )
    original = announcements.validate_announcements([rule()])[0]
    assert not original["current_time"] and not original["location"]


@pytest.mark.parametrize(("schedule", "hour", "minute"), [("sunrise", 11, 34), ("sunset", 2, 21)])
def test_solar_announcement_uses_station_local_date_and_weekday(monkeypatch, tmp_path, schedule, hour, minute):
    # Both events are Monday in Denver, even though sunset falls on Tuesday in UTC.
    event = datetime(2026, 6, 1 if schedule == "sunrise" else 2, hour, minute, tzinfo=timezone.utc)
    zone = ZoneInfo("America/Denver")
    entry = announcements.validate_announcements([rule(schedule=schedule, time=None, weekdays=[0])])[0]
    settings = AppSettings(timezone=zone.key, latitude=39.74, longitude=-104.99,
                           announcement_voice="female", announcements=[entry])
    at = event.astimezone(zone)
    assert not announcements._matches_schedule(entry, settings, at - timedelta(minutes=1))
    assert not announcements._matches_schedule({**entry, "weekdays": [1]}, settings, at)

    class FrozenTime(datetime):
        @classmethod
        def now(cls, tz):
            return (event + timedelta(seconds=10)).astimezone(tz)

    monkeypatch.setattr(announcements, "datetime", FrozenTime)
    monkeypatch.setattr(announcements, "compose_announcement", lambda *_: [schedule])
    monkeypatch.setattr(announcements, "render_speech", lambda parts, *_: (parts, "fake speech"))

    async def exercise():
        played = asyncio.Event()

        async def record_clip(clip):
            assert clip == [schedule]
            played.set()

        monkeypatch.setattr(announcements, "play_on_host", record_clip)
        state = SimpleNamespace(settings=settings, stations={}, forecast_service=None)
        scheduler = announcements.AnnouncementScheduler(state, tmp_path / "ledger.db")
        scheduler.start()
        try:
            await asyncio.wait_for(played.wait(), 3)
        finally:
            await scheduler.stop()

    asyncio.run(exercise())


@pytest.mark.parametrize("schedule", ["sunrise", "sunset"])
def test_solar_schedules_skip_days_without_the_event(schedule):
    settings = AppSettings(timezone="Arctic/Longyearbyen", latitude=78.22, longitude=15.65)
    local = datetime(2026, 6, 1, 7, tzinfo=ZoneInfo(settings.timezone))
    entry = announcements.validate_announcements([rule(schedule=schedule)])[0]
    assert not announcements._matches_schedule(entry, settings, local)


@pytest.mark.parametrize(("occurrences", "expected_slots"), [
    ([(11, 1, 1, 30, 0), (11, 1, 1, 30, 0), (11, 1, 1, 30, 1)], ["01:30"]),
    ([(12, 3, 7, 10, 0), (12, 3, 7, 15, 0), (12, 3, 7, 17, 0),
      (12, 3, 7, 15, 0)], ["07:10", "07:15", "07:17"]),
], ids=["repeat-hour-and-restart", "edited-later-the-same-day"])
def test_announcement_runs_once_per_wall_clock_slot(monkeypatch, tmp_path, occurrences, expected_slots):
    zone = ZoneInfo("America/Denver")
    entry = announcements.validate_announcements([rule(weekdays=list(range(7)))])[0]
    settings = AppSettings(timezone=zone.key, announcement_voice="female", announcements=[entry])
    state = SimpleNamespace(settings=settings, stations={}, forecast_service=None)
    monkeypatch.setattr(announcements, "compose_announcement", lambda rule, *_: rule["time"])
    monkeypatch.setattr(announcements, "render_speech", lambda text, *_: (text, "fake speech"))
    played = []
    playback_complete = None

    async def play(clip):
        played.append(clip)
        playback_complete.set()
    monkeypatch.setattr(announcements, "play_on_host", play)

    async def run(at):
        nonlocal playback_complete
        playback_complete = asyncio.Event()
        settings.announcements = [{**entry, "time": at.strftime("%H:%M")}]

        class FrozenTime(datetime):
            @classmethod
            def now(cls, tz):
                return at.astimezone(tz)
        monkeypatch.setattr(announcements, "datetime", FrozenTime)
        scheduler = announcements.AnnouncementScheduler(state, tmp_path / "ledger.db")
        loop = asyncio.get_running_loop()
        # Wait for the ledger worker, including the case that suppresses a duplicate.
        claimed = asyncio.Event()
        claim = scheduler._claim
        accepted = []

        def record(*args):
            result = claim(*args)
            accepted.append(result)
            loop.call_soon_threadsafe(claimed.set)
            return result
        monkeypatch.setattr(scheduler, "_claim", record)
        scheduler.start()
        try:
            await asyncio.wait_for(claimed.wait(), 3)
            if accepted[0]:
                await asyncio.wait_for(playback_complete.wait(), 3)
        finally:
            await scheduler.stop()

    for month, day, hour, minute, fold in occurrences:
        asyncio.run(run(datetime(2026, month, day, hour, minute, tzinfo=zone, fold=fold)))
    assert played == expected_slots


def test_legacy_claim_without_time_does_not_block_a_rescheduled_occurrence(tmp_path):
    path = tmp_path / "ledger.db"
    with closing(sqlite3.connect(path)) as database, database:
        database.execute("CREATE TABLE last_played (id TEXT PRIMARY KEY, local_date TEXT NOT NULL)")
        database.execute("INSERT INTO last_played VALUES (?, ?)", (rule()["id"], "2026-12-03"))

    scheduler = announcements.AnnouncementScheduler(None, path)
    slot = datetime(2026, 12, 3, 7, 17, tzinfo=ZoneInfo("America/Denver"))
    assert scheduler._claim(rule()["id"], slot)
    assert not scheduler._claim(rule()["id"], slot)


def test_saving_current_minute_wakes_running_scheduler(monkeypatch, tmp_path):
    initial_scan = Event()
    played = Queue()

    class FrozenTime(datetime):
        current = datetime(2026, 12, 3, 14, 15, 30, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz):
            initial_scan.set()
            return cls.current.astimezone(tz)

    monkeypatch.setattr(AppSettings, "settings_path", tmp_path / "settings.json")
    monkeypatch.setattr(announcements, "datetime", FrozenTime)
    monkeypatch.setattr(announcements, "compose_announcement", lambda entry, *_: entry["time"])
    monkeypatch.setattr(announcements, "render_speech", lambda text, *_: (text.encode(), "fake speech"))

    async def play(clip):
        played.put(clip.decode())
    monkeypatch.setattr(announcements, "play_on_host", play)

    @asynccontextmanager
    async def lifespan(app):
        app.state.announcement_scheduler.start()
        try:
            yield
        finally:
            await app.state.announcement_scheduler.stop()

    app = FastAPI(lifespan=lifespan)
    app.state.settings = AppSettings(
        timezone="America/Denver", announcement_voice="female",
        announcements=announcements.validate_announcements([rule(time="07:10")]),
    )
    app.state.csrf_token = "token"
    app.state.stations = {}
    app.state.forecast_service = None
    app.state.announcement_scheduler = announcements.AnnouncementScheduler(app.state, tmp_path / "ledger.db")
    routes.register_routes(app)

    with TestClient(app) as client:
        assert initial_scan.wait(3)
        for clock in ("07:15", "07:17"):
            FrozenTime.current = FrozenTime.current.replace(minute=int(clock[-2:]))
            response = client.post("/settings", data={
                "csrf_token": "token", "settings_pane": "forecast",
                "announcements": json.dumps([rule(time=clock)]),
            })
            assert response.is_success
            assert played.get(timeout=3) == clock


def test_play_button_queues_enabled_rules_in_order_without_claiming_slots(monkeypatch, tmp_path):
    played = Queue()
    allow_next = Event()
    path = tmp_path / "ledger.db"
    monday, tuesday = [0], [1]
    saved_rules = announcements.validate_announcements([
        rule(id="a" * 32, name="First", time="00:11", weekdays=monday),
        rule(id="b" * 32, name="Disabled", enabled=False),
        rule(id="c" * 32, name="Last", time="23:29", weekdays=tuesday),
    ])

    class FrozenTime(datetime):
        @classmethod
        def now(cls, tz):
            return datetime(2026, 12, 3, 14, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(announcements, "datetime", FrozenTime)
    monkeypatch.setattr(announcements, "compose_announcement", lambda entry, *_: entry["name"])
    monkeypatch.setattr(announcements, "render_speech", lambda text, *_: (text.encode(), "fake speech"))

    async def play(clip):
        played.put(clip.decode())
        if clip == b"First":
            assert await asyncio.to_thread(allow_next.wait, 5)
    monkeypatch.setattr(announcements, "play_on_host", play)

    @asynccontextmanager
    async def lifespan(app):
        app.state.announcement_scheduler.start()
        try:
            yield
        finally:
            await app.state.announcement_scheduler.stop()

    app = FastAPI(lifespan=lifespan)
    app.state.settings = AppSettings(timezone="America/Denver")
    app.state.csrf_token = "token"
    app.state.stations = {}
    app.state.forecast_service = None
    app.state.announcement_scheduler = announcements.AnnouncementScheduler(app.state, path)
    routes.register_routes(app)

    url = "/api/announcements/play"
    token = {"csrf_token": "token"}
    with TestClient(app) as client:
        assert client.post(url).status_code == 403
        assert client.post(url, data=token).json()["detail"] == "Enable a voice in Forecast settings."
        app.state.settings.announcement_voice = "female"
        assert client.post(url, data=token).json()["detail"] == "No enabled announcements."
        app.state.settings.announcements = saved_rules
        response = client.post(url, data=token)
        assert response.status_code == 202 and response.json() == {"queued": 2}
        try:
            assert played.get(timeout=3) == "First"
            assert client.post(url, data=token).status_code == 409
        finally:
            allow_next.set()
        assert played.get(timeout=3) == "Last"
        assert not path.exists()


@pytest.mark.parametrize("empty_audio", [False, True])
def test_macos_speech_uses_say_and_pauses_between_items(monkeypatch, empty_audio):
    monkeypatch.setattr(speech.platform, "system", lambda: "Darwin")

    def run(args):
        assert args[0] == str(speech.SAY)
        if args[-1] == "?":
            return "Samantha (English) en_US # example\nFred en_US # example\n"
        assert args[2] == "Fred"
        output = Path(args[-1])
        assert output.with_suffix(".txt").read_text(encoding="utf-8") == "［［slnc 2000］］. [[slnc 10]] A forecast."
        output.write_bytes(audio_sample(b"") if empty_audio else audio_sample())
        return ""

    monkeypatch.setattr(speech, "_run", run)
    parts = ["[[slnc 2000]].", "A forecast."]
    if empty_audio:
        with pytest.raises(RuntimeError, match="macOS say: Fred: Speech engine produced empty audio"):
            speech.render_speech(parts, DisplayLocale(), "male")
    else:
        assert speech.render_speech(parts, DisplayLocale(), "male") == (audio_sample(), "macOS say")


@pytest.mark.parametrize("system", ["Linux", "Windows"])
def test_espeak_uses_matching_voice_and_pauses_between_items(monkeypatch, system):
    monkeypatch.setattr(speech.platform, "system", lambda: system)
    monkeypatch.setattr(speech, "_espeak_executable", lambda: "espeak-ng")

    def run(args, *, text):
        assert args[:5] == ["espeak-ng", "-v", "en-us+m2", "-m", "-w"]
        assert text == b'Wind &amp; rain. <break time="10ms"/> &lt;Cloudy&gt;.'
        Path(args[5]).write_bytes(audio_sample())

    monkeypatch.setattr(speech, "_run", run)
    assert speech.render_speech(["Wind & rain.", "<Cloudy>."], DisplayLocale(), "male") == (audio_sample(), "eSpeak NG")


@pytest.mark.parametrize("empty_reed", [False, True])
def test_us_male_voice_prefers_reed_then_eddy_with_exact_locale(monkeypatch, tmp_path, empty_reed):
    calls = []

    def run(args):
        if args[-1] == "?":
            return (
                "Fred en_US # example\nEddy (English (US)) en_US # example\n"
                "Reed (English (US)) en_US # example\nReed (Spanish) es_ES # example\n"
            )
        selected = args[2]
        calls.append(selected)
        sample = audio_sample(b"") if empty_reed and selected.startswith("Reed") else audio_sample()
        output.write_bytes(sample)
        return ""

    output = tmp_path / "speech.wav"
    monkeypatch.setattr(speech, "_run", run)
    assert speech._render_say("A forecast.", "en_US", "male", output) == audio_sample()
    assert calls == (["Reed (English (US))", "Eddy (English (US))"] if empty_reed else ["Reed (English (US))"])
