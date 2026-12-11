"""Run the host-side Chromium verification used by the pre-commit gate."""

import os
import json
from datetime import datetime, timedelta, timezone
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import wave
from io import BytesIO
from pathlib import Path

try:
    from playwright.sync_api import Page, expect, sync_playwright
except ImportError:
    raise SystemExit(
        "Playwright is required by the commit gate. Run: "
        "python3 -m pip install -r requirements-dev.txt && "
        "python3 -m playwright install chromium"
    )


ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "test-results" / "playwright"


def available_port() -> int:
    """Reserve an available loopback port for the deterministic test app."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def wait_for_server(process: subprocess.Popen[bytes], base_url: str) -> None:
    """Wait until the deterministic app is healthy or fail with its log path."""
    for _ in range(50):
        if process.poll() is not None:
            break
        try:
            with urllib.request.urlopen(f"{base_url}/healthz", timeout=1) as response:
                if response.status == 200:
                    return
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(0.2)
    raise RuntimeError(f"Browser-test server failed to start; see {RESULTS / 'server.log'}")


def verify_dashboard(page: Page, base_url: str) -> None:
    """Exercise core UI interactions and collect browser/runtime failures."""
    console_errors: list[str] = []
    page_errors: list[str] = []
    failed_first_party_requests: list[str] = []

    page.on(
        "console",
        lambda message: console_errors.append(message.text)
        if message.type == "error" and "422" not in message.text
        and not ("409" in message.text and message.location["url"] == f"{base_url}/api/announcements/play")
        else None,
    )
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.on(
        "requestfailed",
        lambda request: failed_first_party_requests.append(
            f"{request.method} {request.url}: {request.failure}"
        )
        if request.url.startswith(base_url)
        else None,
    )
    page.route("https://embed.windy.com/**", lambda route: route.abort())
    history_payload = {
        "status": "ready", "baseline": "1991–2026", "date": "2026-09-18",
        "start_date": "1991-01-01", "end_date": "2026-09-13",
        "averages": {"temperature_c": 18.9, "humidity_pct": 51,
                     "wind_kmh": 8.8, "rain_mm": 2.1, "samples": 35,
                     "temperature_c_min": 10, "temperature_c_max": 30,
                     "humidity_pct_min": 20, "humidity_pct_max": 90,
                     "wind_kmh_min": 0, "wind_kmh_max": 16.09344,
                     "rain_mm_min": 0, "rain_mm_max": 25.4},
    }
    for field in ("temperature_c", "humidity_pct", "wind_kmh", "rain_mm"):
        history_payload["averages"][f"{field}_min_year"] = 1995
        history_payload["averages"][f"{field}_max_year"] = 2012
    page.route("**/api/weather-climate", lambda route: route.fulfill(json=history_payload))

    response = page.goto(base_url, wait_until="domcontentloaded")
    assert response is not None and response.ok, "Dashboard did not return HTTP success"
    page.wait_for_selector("main.dashboard-shell")
    assert page.title() == "Caelus · Living Weather"
    megaphone = page.locator(".header-actions [data-play-announcements]")
    expect(megaphone).to_be_visible()
    expect(megaphone).to_be_disabled()
    expect(page.locator(".site-header")).not_to_contain_text("Personal weather station")
    assert page.locator(".pane-heading > span").count() == 0
    assert page.locator('link[rel="apple-touch-icon"]').get_attribute("sizes") == "180x180"
    icon_size = page.evaluate("""async () => {
        const icon = new Image();
        icon.src = document.querySelector('link[rel="apple-touch-icon"]').href;
        await icon.decode();
        return [icon.naturalWidth, icon.naturalHeight];
    }""")
    assert icon_size == [180, 180]
    assert page.locator('[data-reading-field="temperature"]').inner_text() == "72.5"
    expect(page.locator(".readings-footer [data-observation-status]")).to_have_text("Aug 19, 2026 · 12:00 PM")
    expect(page.locator("[data-station-state]")).to_have_count(0)

    # Forecast details must fit without clipping on desktop and mobile.
    assert page.locator("[data-open-forecast], #forecastDialog, .forecast-meta").count() == 0
    expect(page.locator("[data-today-forecast] h2")).to_have_text(
        re.compile(r"^Forecast for [A-Z][a-z]+, [A-Z][a-z]+ \d{1,2} \d{4}$")
    )
    expect(page.locator(".forecast-headline")).to_have_text("Clear")
    expect(page.locator(".forecast-main-icon")).to_have_attribute("src", re.compile(r"/sunny\.svg\?"))
    expect(page.locator(".forecast-synopsis")).to_contain_text("NWS · original units")
    range_label = page.locator(".forecast-range-label:has(+ .forecast-ranges)")
    expect(range_label).to_have_text("Forecast from Now thru Midnight")
    expect(range_label).to_have_css("font-weight", "700")
    expect(page.locator(".forecast-history-label")).to_have_text("Historical Min, Max, Avg 1991–2026 for 18-Sep")
    expect(page.locator(".forecast-history-label")).to_have_css("font-weight", "700")
    expect(page.locator('[data-history-value="temperature_c"]')).to_have_text("Min 50.0°F (1995) Max 86.0°F (2012) Avg 66.0°F")
    expect(page.locator('[data-history-value="rain_mm"]')).to_have_text("Min 0.00 in (1995) Max 1.00 in (2012) Avg 0.08 in")
    expect(page.locator(".forecast-hour-feels_like").first).to_have_text("FL 38°F")
    expect(page.locator(".forecast-hour-wind_chill").first).to_have_text("WC 6°F")
    expect(page.locator(".forecast-day-feels_like").first).to_have_text("FL 0–38°F")
    expect(page.locator(".forecast-day-wind_chill").first).to_have_text("WC -10–6°F")
    expect(page.locator(".forecast-hour-humidity").first).to_have_text("RH 48%")
    expect(page.locator(".forecast-hour-wind").first).to_have_text("Wind 8 mph")
    expect(page.locator(".forecast-day")).to_have_count(6)
    expect(page.locator(".forecast-day-humidity").first).to_have_text("RH 30–85%")
    expect(page.locator(".forecast-day-wind").first).to_have_text("Wind 0–12 mph")
    glyphs = page.locator(".forecast-panel img.forecast-glyph")
    expect(glyphs).to_have_count(31)
    assert glyphs.evaluate_all("""async images => {
        await Promise.all(images.map(image => image.decode()));
        return images.every(image => image.naturalWidth > 0 && image.alt.trim()
            && new URL(image.src).pathname.startsWith('/static/weather-glyphs/'));
    }""")
    for width, maximum_height in ((1480, 650), (1024, 680), (760, 950), (390, 1050)):
        page.set_viewport_size({"width": width, "height": 1200})
        panel = page.locator(".forecast-panel")
        bounds = panel.bounding_box()
        assert bounds and bounds["height"] <= maximum_height
        assert panel.evaluate("el => el.scrollHeight <= el.clientHeight")
        for card in page.locator(".forecast-day, .forecast-hour:visible, .forecast-ranges > span").all():
            assert card.evaluate("el => el.scrollWidth <= el.clientWidth")
        panel.screenshot(path=RESULTS / f"forecast-{width}.png")
    # Map and Moon share the metric grid width, then stack on small screens.
    for width in (1480, 1024, 390, 320):
        page.set_viewport_size({"width": width, "height": 1200})
        row = page.locator(".map-row")
        radar = row.locator(".map-card").bounding_box()
        moon = row.locator(".lunar-header").bounding_box()
        metrics = page.locator(".weather-metric-grid").bounding_box()
        row_bounds = row.bounding_box()
        assert radar and moon and metrics and row_bounds
        assert abs(row_bounds["width"] - metrics["width"]) < 1
        if width > 760:
            assert abs(radar["y"] - moon["y"]) < 1
            assert abs(radar["width"] - moon["width"]) < 1
            assert radar["x"] + radar["width"] < moon["x"]
        else:
            assert radar["y"] + radar["height"] <= moon["y"]
        assert row.locator(".lunar-header").evaluate("el => el.scrollWidth <= el.clientWidth")
        lunar_heading = row.locator(".lunar-heading")
        date_bounds = lunar_heading.locator("#lunarDate").bounding_box()
        toggle_bounds = lunar_heading.locator(".lunar-view-toggle").bounding_box()
        assert date_bounds and toggle_bounds
        assert abs(date_bounds["x"] + date_bounds["width"] / 2 - moon["x"] - moon["width"] / 2) < 1
        assert date_bounds["x"] + date_bounds["width"] <= toggle_bounds["x"]
        expect(lunar_heading.locator("#lunarDate")).to_have_text(re.compile(r"^[A-Z][a-z]+ \d{1,2} \d{4}$"))
        row.screenshot(path=RESULTS / f"map-moon-{width}.png")
    page.locator("[data-hourly-next]").click()
    expect(page.locator("[data-hourly-status]")).to_have_text("Hours 2–9 of 24")
    page.locator("[data-hourly-previous]").click()

    # Exercise unit conversion and loading/missing states without a remote archive.
    unit_save = page.context.request.post(f"{base_url}/settings", form={
        "csrf_token": "playwright-test-token", "settings_pane": "appearance",
        "unit_system": "metric",
    })
    assert unit_save.ok
    page.reload(wait_until="domcontentloaded")
    expect(page.locator('[data-history-value="temperature_c"]')).to_have_text("Min 10.0°C (1995) Max 30.0°C (2012) Avg 18.9°C")
    expect(page.locator('[data-history-value="wind_kmh"]')).to_have_text("Min 0.0 km/h (1995) Max 16.1 km/h (2012) Avg 8.8 km/h")
    expect(page.locator('[data-history-value="rain_mm"]')).to_have_text("Min 0.0 mm (1995) Max 25.4 mm (2012) Avg 2.1 mm")
    history_payload["averages"]["rain_mm"] = 0
    history_payload["averages"]["humidity_pct"] = None
    history_payload["stale"] = True
    page.reload(wait_until="domcontentloaded")
    expect(page.locator('[data-history-value="rain_mm"]')).to_have_text("Min 0.0 mm (1995) Max 25.4 mm (2012) Avg 0.0 mm")
    expect(page.locator('[data-history-value="humidity_pct"]')).to_have_text("Min 20% (1995) Max 90% (2012) Avg —")
    expect(page.locator('.forecast-history-label')).to_contain_text("cached")
    history_payload["status"] = "warming"
    page.reload(wait_until="domcontentloaded")
    expect(page.locator('.forecast-history-label')).to_contain_text("loading")
    history_payload["status"] = "unavailable"
    expect(page.locator('.forecast-history-label')).to_contain_text("unavailable", timeout=10000)
    expect(page.locator('[data-history-value="temperature_c"]')).to_have_text("—")
    history_payload["status"] = "ready"
    page.context.request.post(f"{base_url}/settings", form={
        "csrf_token": "playwright-test-token", "settings_pane": "appearance",
        "unit_system": "imperial",
    })
    page.reload(wait_until="domcontentloaded")

    # Simulate settings saved by another device while this dashboard stays open.
    remote_save = page.context.request.post(f"{base_url}/settings", form={
        "csrf_token": "playwright-test-token", "settings_pane": "location",
        "location_name": "Remote station",
    })
    assert remote_save.ok
    expect(page.locator("#station-title")).to_have_text("Host verification")
    page.set_viewport_size({"width": 390, "height": 844})
    refresh_icon = page.locator("[data-refresh-dashboard]")
    brand_title = page.locator('[aria-describedby="brandHint"]')
    brand_hint = page.locator("#brandHint")
    refresh_icon.hover()
    expect(brand_hint).to_be_hidden()
    brand_title.hover()
    expect(brand_hint).to_contain_text("SEE-ləs")
    expect(brand_hint).to_be_visible()
    brand_hint.get_by_role("link", name="Roman mythology").hover()
    expect(brand_hint).to_be_visible()
    page.keyboard.press("Escape")
    expect(brand_hint).to_be_hidden()
    refresh_icon.focus()
    page.keyboard.press("Tab")
    expect(brand_title).to_be_focused()
    expect(brand_hint).to_be_visible()
    page.keyboard.press("Tab")
    expect(brand_hint.get_by_role("link", name="/ˈsiːləs/")).to_be_focused()
    page.keyboard.press("Escape")
    expect(brand_title).to_be_focused()
    expect(brand_hint).to_be_hidden()
    brand_title.click()
    expect(page.locator("#station-title")).to_have_text("Host verification")
    refresh_icon.click()
    expect(page.locator("#station-title")).to_have_text("Remote station")

    for width in (1440, 390, 320):
        page.set_viewport_size({"width": width, "height": 1200})
        header = page.locator(".site-header")
        brand_bounds = header.locator(".brand").bounding_box()
        location_bounds = header.locator("#station-title").bounding_box()
        actions = header.locator(".header-actions")
        actions_bounds = actions.bounding_box()
        assert brand_bounds and actions_bounds and location_bounds
        assert brand_bounds["y"] + brand_bounds["height"] <= actions_bounds["y"]
        assert actions_bounds["y"] + actions_bounds["height"] <= location_bounds["y"]
        assert actions_bounds["x"] >= 0 and actions_bounds["x"] + actions_bounds["width"] <= width
        expect(header.locator("#station-title")).to_have_css("border-top-width", "0px")
        expect(actions).to_have_css("background-color", "rgba(0, 0, 0, 0)")
        for button in actions.get_by_role("button").all():
            bounds = button.bounding_box()
            assert bounds and bounds["height"] >= 44 and bounds["width"] >= 44
            assert button.evaluate("""el => {
                const oval = getComputedStyle(el, "::before");
                return oval.borderTopLeftRadius === "999px"
                    && oval.backgroundColor !== "rgba(0, 0, 0, 0)"
                    && parseFloat(oval.width) < el.clientWidth
                    && parseFloat(oval.height) < parseFloat(oval.width);
            }""")
        page.mouse.move(0, 0)
        header.screenshot(path=RESULTS / f"header-{width}.png")
    page.set_viewport_size({"width": 1440, "height": 1200})

    page.locator("[data-open-settings]").click()
    settings = page.locator("#settingsDialog")
    assert settings.evaluate("dialog => dialog.open")
    expect(settings.locator(".modal-header .eyebrow")).to_contain_text("Caelus v0.")
    assert "v0." not in page.locator(".site-header").inner_text()
    expect(settings.get_by_role("tab")).to_have_text(["Appearance", "Data", "Forecast", "Location", "Station"])
    expect(settings.get_by_role("tab", selected=True)).to_have_text("Appearance")
    expect(settings.get_by_role("tab", selected=True)).to_be_focused()
    expect(settings.get_by_role("tabpanel", name="Appearance")).to_be_visible()
    settings.get_by_role("tab", name="Location").click()
    expect(page.locator('[data-pane="location"]')).to_be_visible()
    control_styles = settings.locator(
        ".field input:not([type=hidden]), .field select, .input-unit, .provider-option, .theme-option"
    ).evaluate_all("""nodes => nodes.map(node => {
        const style = getComputedStyle(node);
        return {radius: style.borderRadius, appearance: style.appearance, tag: node.tagName};
    })""")
    assert control_styles and control_styles[0]["radius"] != "0px"
    assert all(style["radius"] == control_styles[0]["radius"] for style in control_styles)
    assert all(style["appearance"] == "none" for style in control_styles if style["tag"] == "SELECT")
    for width in (1440, 390, 320):
        page.set_viewport_size({"width": width, "height": 1200})
        fields = page.locator(".location-fields").evaluate("""node =>
            ['#locationName', '#locationTimezone', '#autoLocation', '#locationLatitude', '#locationLongitude', '#locationAltitude'].map(selector =>
                node.querySelector(selector).getBoundingClientRect().toJSON())
        """)
        if width == 1440:
            for row in (fields[:2], fields[2:]):
                assert max(field["y"] for field in row) - min(field["y"] for field in row) < 1
                assert all(left["x"] < right["x"] for left, right in zip(row, row[1:]))
                assert max(field["width"] for field in row) - min(field["width"] for field in row) < 1
            assert fields[0]["y"] < fields[2]["y"]
        else:
            assert all(above["y"] < below["y"] for above, below in zip(fields, fields[1:]))
        pane = page.locator('[data-pane="location"]')
        assert pane.evaluate("node => node.scrollWidth <= node.clientWidth")
        settings.screenshot(path=RESULTS / f"location-settings-{width}.png")
    page.set_viewport_size({"width": 1440, "height": 1200})
    station_tab = page.locator('[data-settings-pane="station"]')
    station_tab.click()
    page.locator('[data-station-card="ecowitt"] > summary').click()
    for width in (1440, 390, 320):
        page.set_viewport_size({"width": width, "height": 1200})
        card = page.locator('[data-station-card="ecowitt"]')
        bounds = card.evaluate("""node =>
            ['.ecowitt-url-row .field', '.station-enable', '.ecowitt-details-row .field', '.ecowitt-info']
                .map(selector => node.querySelector(selector).getBoundingClientRect().toJSON())
        """)
        url, enabled, interval, info = bounds
        if width == 1440:
            assert url["x"] + url["width"] < enabled["x"]
            assert abs(url["y"] + url["height"] - enabled["y"] - enabled["height"]) < 1
            assert abs(interval["y"] - info["y"]) < 1
            assert abs(interval["width"] / info["width"] - 3 / 7) < 0.01
            assert interval["y"] > url["y"] + url["height"]
        else:
            assert url["y"] < enabled["y"] < interval["y"] < info["y"]
        assert card.evaluate("node => node.scrollWidth <= node.clientWidth")
        settings.screenshot(path=RESULTS / f"ecowitt-settings-{width}.png")
    page.set_viewport_size({"width": 1440, "height": 1200})
    page.locator("#ecowittGatewayUrl").fill("http://192.0.2.42")
    station_tab.focus()
    station_tab.press("ArrowUp")
    assert page.locator('[data-pane="location"]').is_visible()
    # Saving re-renders the dashboard and keeps other panes' drafts intact.
    page.locator("#autoLocation").select_option("false")
    page.locator("#locationName").fill("Updated station")
    page.locator("#locationAltitude").fill("5000")
    page.locator('[data-save-pane="location"]').click()
    expect(page.locator("#station-title")).to_have_text("Updated station")
    expect(page.locator("#autoLocation")).to_have_value("false")
    expect(page.locator("#locationAltitude")).to_have_value("5000")
    expect(page.locator("#locationAltitude")).to_have_attribute("value", "5000.0")
    expect(page.locator('[name="altitude_unit"]')).to_have_value("ft")
    expect(page.locator('[data-pane="location"]')).to_be_visible()
    expect(page.locator("#ecowittGatewayUrl")).to_have_value("http://192.0.2.42")
    toast = page.locator("[data-settings-status]")
    expect(toast).to_have_text("Location saved.")
    bounds = toast.bounding_box()
    dialog_bounds = settings.bounding_box()
    assert bounds and dialog_bounds
    assert abs(bounds["x"] + bounds["width"] / 2 - dialog_bounds["x"] - dialog_bounds["width"] / 2) < 2
    assert 0 <= bounds["y"] - dialog_bounds["y"] < 30
    expect(toast).to_be_hidden(timeout=6500)
    page.locator('[data-settings-pane="forecast"]').click()
    forecast_pane = page.locator('[data-pane="forecast"]')
    source_section = forecast_pane.locator('[data-forecast-section="source"]')
    voice_section = forecast_pane.locator('[data-forecast-section="voice"]')
    announcement_section = forecast_pane.locator('[data-forecast-section="announcements"]')
    source_header = source_section.locator(":scope > summary")
    voice_header = voice_section.locator(":scope > summary")
    announcement_header = announcement_section.locator(":scope > summary")
    expect(source_header).to_have_text("Forecast source")
    expect(voice_header).to_contain_text("Voice")
    expect(announcement_header).to_contain_text("Announcements")
    expect(forecast_pane.locator('[data-forecast-section][open]')).to_have_count(0)
    source_header.press("Enter")
    expect(forecast_pane.locator('[data-forecast-section][open]')).to_have_count(1)
    for width in (1440, 390, 320):
        page.set_viewport_size({"width": width, "height": 1200})
        cards = page.locator(".provider-option").evaluate_all(
            "nodes => nodes.map(node => node.getBoundingClientRect().toJSON())"
        )
        if width == 1440:
            assert max(card["y"] for card in cards) - min(card["y"] for card in cards) < 1
            assert cards[0]["x"] < cards[1]["x"] < cards[2]["x"]
        else:
            assert cards[0]["y"] < cards[1]["y"] < cards[2]["y"]
        assert page.locator('[data-pane="forecast"]').evaluate("node => node.scrollWidth <= node.clientWidth")
        settings.screenshot(path=RESULTS / f"forecast-settings-{width}.png")
    page.set_viewport_size({"width": 1440, "height": 1200})
    page.locator('[name="forecast_provider"][value="open_meteo"]').check()
    source_header.press("Space")
    expect(source_section.locator(".provider-picker")).to_be_hidden()
    voice_header.click()
    voice = forecast_pane.get_by_role("combobox", name="Voice", exact=True)
    preview = forecast_pane.get_by_role("button", name="Test voice")
    expect(preview).to_be_disabled()
    voice.select_option("female")
    expect(preview).to_be_enabled()
    sample = BytesIO()
    with wave.open(sample, "wb") as clip:
        clip.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
        clip.writeframes(b"\x00\x00" * 2205)
    preview_path = "**/api/announcements/preview"
    page.route(preview_path, lambda route: route.fulfill(
        body=sample.getvalue(), content_type="audio/wav", headers={"X-Speech-Engine": "eSpeak NG"},
    ))
    with page.expect_request(preview_path) as preview_request:
        preview.click()
    assert "voice=female" in preview_request.value.post_data
    expect(forecast_pane.locator("[data-voice-audio]")).to_be_visible()
    expect(forecast_pane.locator("[data-voice-status]")).to_have_text("eSpeak NG")
    page.unroute(preview_path)
    voice_header.press("Space")
    expect(voice).to_be_hidden()
    announcement_header.press("Enter")
    expect(forecast_pane.locator('[data-forecast-section][open]')).to_have_count(1)
    station_path = "**/api/stations"
    receiving = {"ecowitt": True, "acurite_usb": True, "wmr100_usb": False}
    page.route(station_path, lambda route: route.fulfill(json={"stations": [
        {"key": key, "status": {"enabled": True, "connected": True, "observation_fresh": fresh}}
        for key, fresh in receiving.items()
    ]}))
    siri_shortcut = forecast_pane.get_by_role("button", name="Add Shortcut")
    expect(siri_shortcut).to_be_visible()
    shortcut_path = "**/api/announcements/shortcut"
    page.route(shortcut_path, lambda route: route.fulfill(json={"ok": True}))
    with page.expect_response(shortcut_path) as shortcut_response:
        siri_shortcut.click()
    assert shortcut_response.value.ok
    assert shortcut_response.value.request.method == "POST"
    assert shortcut_response.value.request.post_data == "csrf_token=playwright-test-token"
    expect(siri_shortcut).to_be_enabled()
    page.unroute(shortcut_path)
    forecast_pane.get_by_role("button", name="Add announcement").click()
    announcement = forecast_pane.locator("[data-announcement]")
    announcement_header.click()
    page.locator('[data-save-pane="forecast"]').click()
    name_input = announcement.get_by_label("Name", exact=True)
    schedule_select = announcement.get_by_role("combobox", name="Schedule", exact=True)
    time_input = announcement.get_by_label("Time", exact=True)
    expect(name_input).to_be_focused()
    name_input.fill("Morning weather")
    expect(schedule_select).to_have_value("time")
    time_input.fill("08:15")
    name_box, schedule_box, time_box = [field.bounding_box() for field in (name_input, schedule_select, time_input)]
    assert name_box["x"] < schedule_box["x"] < time_box["x"]
    assert name_box["y"] == schedule_box["y"] == time_box["y"]
    assert name_box["height"] == schedule_box["height"] == time_box["height"]
    for value, label in (("sunset", "Sunset"), ("sunrise", "Sunrise")):
        schedule_select.select_option(value)
        expect(time_input).to_be_hidden()
        expect(time_input).to_be_disabled()
        expect(announcement.locator("[data-announcement-schedule]")).to_have_text(label)
    schedule_select.select_option("time")
    expect(time_input).to_have_value("08:15")
    disclosure = announcement.locator("[data-announcement-disclosure]")
    title = disclosure.locator(":scope > summary")
    title.click()
    announcement.get_by_label("Enabled", exact=True).check()
    expect(disclosure.locator("[data-rule-name]")).to_be_hidden()
    checkbox = announcement.get_by_label("Enabled", exact=True)
    assert checkbox.bounding_box()["x"] > title.locator("[data-announcement-title]").bounding_box()["x"]
    title.click()
    what_to_announce = announcement.get_by_role("group", name="What to announce")
    expect(what_to_announce.get_by_role("checkbox").nth(0)).to_have_accessible_name("Current time")
    expect(what_to_announce.get_by_role("checkbox").nth(1)).to_have_accessible_name("Location")
    what_to_announce.get_by_label("Current time", exact=True).check()
    what_to_announce.get_by_label("Location", exact=True).check()
    announcement.locator("[data-rule-hours]").select_option("3")
    announcement.locator("[data-rule-days]").select_option("2")
    announcement.get_by_label("Sunlight today").check()
    announcement.get_by_label("Moon phase").check()
    announcement.get_by_label("Sunday").uncheck()
    for station in ("ecowitt", "acurite_usb"):
        group = announcement.locator(f'[data-announcement-station="{station}"]')
        expect(group).to_be_visible(timeout=8000)
        group.locator("summary").click()
        group.get_by_label("Outdoor temperature").check()
    expect(announcement.locator('[data-announcement-station="wmr100_usb"]')).to_be_hidden()
    acurite_group = announcement.locator('[data-announcement-station="acurite_usb"]')
    receiving["acurite_usb"] = False
    expect(acurite_group).to_be_hidden(timeout=8000)
    page.set_viewport_size({"width": 320, "height": 900})
    assert forecast_pane.evaluate("node => node.scrollWidth <= node.clientWidth")
    assert name_input.bounding_box()["y"] < schedule_select.bounding_box()["y"] < time_input.bounding_box()["y"]
    page.set_viewport_size({"width": 1440, "height": 1200})
    schedule_select.select_option("sunrise")
    page.locator('[data-save-pane="forecast"]').click()
    expect(page.locator(".provider-label")).to_have_text("open_meteo")
    expect(page.locator('[data-pane="forecast"]')).to_be_visible()
    expect(toast).to_have_text("Forecast saved.")
    expect(forecast_pane.locator('[data-forecast-section][open]')).to_have_count(1)
    expect(voice_section.locator('select[name="announcement_voice"]')).to_have_value("female")
    announcement.get_by_text("Morning weather", exact=True).click()
    expect(schedule_select).to_have_value("sunrise")
    expect(time_input).to_be_hidden()
    schedule_select.select_option("time")
    expect(time_input).to_have_value("08:15")
    expect(announcement.get_by_label("Current time", exact=True)).to_be_checked()
    expect(announcement.get_by_label("Location", exact=True)).to_be_checked()
    expect(announcement.get_by_label("Enabled", exact=True)).to_be_checked()
    expect(announcement.get_by_label("Sunday")).not_to_be_checked()
    expect(announcement.locator("[data-rule-hours]")).to_have_value("3")
    expect(announcement.locator("[data-rule-days]")).to_have_value("2")
    expect(announcement.locator('[data-rule-metric="temperature"]:checked')).to_have_count(2)
    expect(acurite_group).to_be_hidden()
    receiving["acurite_usb"] = True
    expect(acurite_group).to_be_visible(timeout=8000)
    acurite_group.locator("summary").click()
    expect(acurite_group.get_by_label("Outdoor temperature")).to_be_checked()
    page.unroute(station_path)
    page.locator("[data-close-settings]").first.click()
    expect(megaphone).to_be_enabled()
    playback_path = "**/api/announcements/play"
    for status, payload in ((202, {"queued": 1}), (409, {"detail": "Announcements are already queued or playing."})):
        page.route(playback_path, lambda route: route.fulfill(status=status, json=payload))
        with page.expect_response(playback_path) as playback:
            megaphone.click()
        request = playback.value.request
        assert request.method == "POST" and "csrf_token=" in request.post_data
        assert playback.value.status == status
        expect(megaphone).to_be_enabled()
        expect(page.locator(".header-actions")).not_to_contain_text("Personal weather station")
        expect(page.locator(".header-actions").get_by_role("status")).to_have_count(0)
        page.unroute(playback_path)
    page.locator("[data-open-settings]").click()
    expect(settings.get_by_role("tab", selected=True)).to_have_text("Appearance")
    page.locator('[data-settings-pane="forecast"]').click()
    announcement.get_by_role("button", name="Remove announcement").click()
    voice_header.click()
    voice.select_option("none")
    with page.expect_navigation():
        page.locator('[data-save-pane="forecast"]').click()
    expect(announcement).to_have_count(0)
    expect(megaphone).to_be_disabled()
    # Server-side validation failures use the same toast and do not navigate.
    page.locator('[data-settings-pane="location"]').click()
    page.locator("#locationTimezone").fill("Invalid/Timezone")
    page.locator('[data-save-pane="location"]').click()
    expect(toast).to_have_class("settings-status is-error")
    expect(toast).to_be_visible()
    expect(page.locator("#station-title")).to_have_text("Updated station")
    expect(page.locator("#locationAltitude")).to_have_value("5000")
    expect(page.locator("#locationAltitude")).to_have_attribute("value", "5000.0")
    expect(page.locator('[name="altitude_unit"]')).to_have_value("ft")
    page.locator("[data-close-settings]").first.click()
    assert not settings.evaluate("dialog => dialog.open")

    page.locator("[data-open-graph]").click()
    graph = page.locator("#graphDialog")
    assert graph.evaluate("dialog => dialog.open")
    expect(graph.get_by_role("button", name="90 Day")).to_be_visible()
    expect(graph.get_by_role("button", name="1 Year")).to_be_visible()
    custom_route = re.compile(r"/api/metrics/range\?.*start_date=")
    page.route(custom_route, lambda route: route.fulfill(json={
        "hours": 48, "generated_at": "2026-12-03T14:00:00Z", "range_end": "2026-11-03T07:00:00Z",
        "timezone": "America/Denver", "customized": True,
        "metrics": [{"key": "temperature", "label": "Outdoor temperature", "unit": "°F",
                     "current": 45, "series": [{"timestamp": "2026-11-02T16:00:00Z", "value": 45}]}],
    }))
    graph.get_by_text("Custom dates", exact=True).click()
    graph.get_by_label("Start date").fill("2026-11-01")
    graph.get_by_label("End date").fill("2026-11-02")
    with page.expect_request(custom_route) as history_request:
        graph.get_by_role("button", name="Apply dates").click()
    assert "start_date=2026-11-01" in history_request.value.url
    assert "end_date=2026-11-02" in history_request.value.url
    expect(graph.locator("#graphStageTitle")).to_have_text("Custom dates")
    page.unroute(custom_route)
    page.locator("[data-close-graph]").click()
    assert not graph.evaluate("dialog => dialog.open")

    verify_metric_finishes(page, base_url)

    if console_errors or page_errors or failed_first_party_requests:
        details = [
            *(f"console: {error}" for error in console_errors),
            *(f"page: {error}" for error in page_errors),
            *(f"request: {error}" for error in failed_first_party_requests),
        ]
        raise AssertionError("Browser errors detected:\n" + "\n".join(details))



def verify_metric_finishes(page: Page, base_url: str) -> None:
    """Verify disclosure state, finish persistence and equal-height framed views."""
    page.reload(wait_until="domcontentloaded")
    expect(page.locator("#settingsDialog details[open]")).to_have_count(0)
    page.locator('[data-open-settings]').click()
    page.locator('[data-settings-pane="appearance"]').click()
    sections = page.locator('[data-pane="appearance"] .appearance-section')
    headings = sections.locator('summary strong').all_text_contents()
    assert headings == ["Language & Region", "Map", "Metric Display", "Metrics", "Theme"]
    metric_display = sections.filter(has=page.get_by_text("Metric Display", exact=True))
    metric_display.locator('summary').click()
    station = metric_display.get_by_role("combobox", name="Station", exact=True)
    bulk_style = metric_display.get_by_role("combobox", name="All metrics", exact=True)
    finish = metric_display.get_by_role("combobox", name="Metric Tile Style", exact=True)
    visible_fields = metric_display.locator("[data-metric-style-key]:visible")
    expect(station).to_be_disabled()
    expect(station).to_have_value("")
    expect(bulk_style).to_be_disabled()
    for key, fields in (
        ("ecowitt", {"gateway_url": "http://192.0.2.1"}),
        ("acurite_usb", {"model": "01536"}),
    ):
        response = page.request.post(f"{base_url}/api/stations/{key}/settings", data={
            "csrf_token": "playwright-test-token", "enabled": True,
            "poll_interval_seconds": 300, **fields,
        })
        assert response.ok
    page.reload(wait_until="domcontentloaded")
    toggle = page.locator("[data-toggle-weather-metrics]")
    metric_cards = page.locator(".weather-metric-card:visible")
    for width, columns in ((1440, 4), (900, 2), (390, 1)):
        page.set_viewport_size({"width": width, "height": 1200})
        expect(metric_cards).to_have_count(columns)
        toggle.press("Enter")
        expect(toggle).to_have_attribute("aria-expanded", "true")
        expect(metric_cards).to_have_count(6)
        toggle.press("Space")
        expect(toggle).to_have_attribute("aria-expanded", "false")
        expect(metric_cards).to_have_count(columns)
    page.set_viewport_size({"width": 1440, "height": 1200})
    toggle.click()
    page.reload(wait_until="domcontentloaded")
    expect(metric_cards).to_have_count(6)
    toggle.click()

    arrange = page.get_by_role("button", name="Rearrange metric tiles")
    arrange.press("Enter")
    dialog = page.locator("#settingsDialog")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("tab", name="Appearance")).to_have_attribute("aria-selected", "true")
    expect(metric_display.locator('summary')).to_be_focused()
    expect(station).to_have_value("ecowitt")
    expect(station.locator('option[value="wmr100_usb"]:disabled')).to_have_count(1)
    expect(visible_fields).to_have_count(6)
    default_order = ["temperature", "humidity", "wind_dir", "vpd", "pressure", "wind_speed"]

    def visible_order():
        return visible_fields.evaluate_all("nodes => nodes.map(node => node.dataset.metricStyleKey)")

    assert visible_order() == default_order
    humidity_handle = metric_display.get_by_role("button", name="Move Outdoor relative humidity")
    humidity_handle.press("ArrowLeft")
    assert visible_order()[:2] == ["humidity", "temperature"]
    page.locator('[data-close-settings]').first.click()
    page.locator('[data-open-settings]').click()
    expect(visible_fields).to_have_count(6)
    assert visible_order() == default_order
    assert metric_display.locator(".metric-style-bulk").evaluate(
        "row => new Set(Array.from(row.querySelectorAll('select'), select => select.offsetTop)).size"
    ) == 1
    humidity = metric_display.locator('[data-metric-style-key="humidity"]')
    pressure = metric_display.locator('[data-metric-style-key="pressure"]')
    finish.select_option("chrome")
    expect(page.locator('body')).to_have_attribute('data-metric-tile-style', 'chrome')
    page.locator('[data-close-settings]').first.click()
    expect(page.locator('body')).to_have_attribute('data-metric-tile-style', 'theme')
    page.locator('[data-open-settings]').click()
    page.locator('[data-settings-pane="appearance"]').click()
    handle = metric_display.get_by_role("button", name="Move Relative pressure")
    drop = metric_display.locator('[data-metric-order-key="temperature"]')
    handle.scroll_into_view_if_needed()
    origin = handle.bounding_box()
    destination = drop.bounding_box()
    assert origin and destination
    page.mouse.move(origin["x"] + origin["width"] / 2, origin["y"] + origin["height"] / 2)
    page.mouse.down()
    page.mouse.move(destination["x"] + destination["width"] / 2,
                    destination["y"] + destination["height"] / 2, steps=8)
    expect(drop).to_have_class(re.compile("is-metric-drop-target"))
    page.mouse.up()
    saved_order = ["pressure", "temperature", "humidity", "wind_dir", "vpd", "wind_speed"]
    assert visible_order() == saved_order
    expect(metric_display.locator("[data-metric-order-announcement]")).to_have_text(
        "Relative pressure moved to position 1."
    )
    initial_humidity_style = humidity.input_value()
    pressure.select_option("graph6hr")
    finish.select_option("chrome")
    station.select_option("acurite_usb")
    expect(finish).to_have_value("theme")
    expect(pressure).to_have_value("graph24hr")
    expect(page.locator("body")).to_have_attribute("data-metric-tile-style", "chrome")
    expect(visible_fields).to_have_count(1)
    expect(humidity).to_be_hidden()
    expect(pressure).to_be_visible()
    bulk_style.select_option("gauge")
    expect(pressure).to_have_value("gauge")
    expect(humidity).to_have_value(initial_humidity_style)
    expect(page.locator("[data-station-picker]")).to_have_value("ecowitt")
    finish.select_option("brass_mahogany")
    page.locator('[data-settings-pane="station"]').click()
    page.locator('[data-station-card="ecowitt"] > summary').click()
    page.locator('[data-settings-pane="appearance"]').click()
    disclosure_states = page.locator('#settingsDialog details').evaluate_all('nodes => nodes.map(node => node.open)')
    page.locator('[data-save-pane="appearance"]').click()
    expect(page.locator('[data-settings-status]')).to_have_text('Appearance saved.')
    assert page.locator('#settingsDialog details').evaluate_all('nodes => nodes.map(node => node.open)') == disclosure_states
    expect(station).to_have_value("acurite_usb")
    expect(pressure).to_be_visible()
    expect(pressure).to_have_value("gauge")
    expect(finish).to_have_value("brass_mahogany")
    expect(page.locator("body")).to_have_attribute("data-metric-tile-style", "chrome")
    expect(page.locator("#weatherHistoryTitle")).to_contain_text("Ecowitt · 24-hour sensor metrics")
    dashboard_cards = page.locator(".weather-metric-card")
    expect(dashboard_cards).to_have_count(6)
    assert dashboard_cards.evaluate_all("nodes => nodes.map(node => node.dataset.metricKey)") == saved_order
    station.select_option("ecowitt")
    expect(visible_fields).to_have_count(6)
    assert visible_order() == saved_order
    expect(finish).to_have_value("chrome")
    expect(pressure).to_have_value("graph6hr")
    other_station = page.context.new_page()
    other_station.route("https://embed.windy.com/**", lambda route: route.abort())
    other_station.goto(f"{base_url}/?station=acurite_usb", wait_until="domcontentloaded")
    expect(other_station.locator("#weatherHistoryTitle")).to_contain_text("AcuRite · 24-hour sensor metrics")
    expect(other_station.locator("[data-toggle-weather-metrics]")).to_be_hidden()
    expect(other_station.locator("body")).to_have_attribute("data-metric-tile-style", "brass_mahogany")
    other_station.get_by_role("button", name="Rearrange metric tiles").click()
    expect(other_station.locator("[data-metric-display-station]")).to_have_value("acurite_usb")
    expect(other_station.locator("[data-metric-display] [data-metric-style-key]:visible")).to_have_count(1)
    other_station.keyboard.press("Escape")
    expect(other_station.get_by_role("button", name="Rearrange metric tiles")).to_be_focused()
    other_card = other_station.locator('.weather-metric-card[data-metric-key="pressure"]')
    expect(other_card.locator(".metric-visual")).to_have_class(re.compile("is-gauge"))
    with other_station.expect_response(lambda response: response.url == f"{base_url}/settings" and response.request.method == "POST") as card_save:
        other_card.click()
    assert card_save.value.ok
    other_station.reload(wait_until="domcontentloaded")
    expect(other_card.locator(".metric-visual")).not_to_have_class(re.compile("is-gauge"))
    other_station.close()
    page.locator('[data-settings-pane="forecast"]').click()
    page.locator('[data-save-pane="forecast"]').click()
    expect(page.locator('[data-settings-status]')).to_have_text('Forecast saved.')
    assert page.locator('#settingsDialog details').evaluate_all('nodes => nodes.map(node => node.open)') == disclosure_states
    expect(page.locator('body')).to_have_attribute('data-metric-tile-style', 'chrome')

    page.locator('[data-settings-pane="appearance"]').click()
    map_section = sections.filter(has=page.get_by_text("Map", exact=True))
    map_field = map_section.get_by_label('Windy embed URL')
    expect(map_field).to_be_hidden()
    map_section.locator('summary').press('Enter')
    expect(map_field).to_be_visible()
    old_map = page.locator('[data-windy-map]').get_attribute('src')
    map_url = 'https://embed.windy.com/embed2.html?zoom=9'
    map_field.fill(map_url)
    page.locator('[data-settings-pane="data"]').click()
    data_pane = page.locator('[data-pane="data"]')
    expect(data_pane.get_by_role('link', name='Download CSV')).to_be_visible()
    expect(data_pane.get_by_label('Windy embed URL')).to_have_count(0)
    auto_archive = data_pane.locator('[name="auto_archive"]')
    expect(data_pane.get_by_text('Auto-archive readings', exact=True)).to_be_visible()
    expect(data_pane.get_by_text('Save daily files locally and combine them into one weekly file at the end of Sunday.')).to_be_visible()
    archive_destination = data_pane.get_by_label('Weekly Archive Destination')
    folder_path = data_pane.get_by_label('Synced folder path')
    destination = data_pane.get_by_label('SFTP destination')
    expect(archive_destination).to_have_value('local')
    expect(folder_path).to_be_hidden()
    expect(destination).to_be_hidden()
    columns = data_pane.locator(".archive-settings-column")
    assert columns.first.bounding_box()["x"] < columns.last.bounding_box()["x"]
    viewport = page.viewport_size
    page.set_viewport_size({"width": 720, "height": 900})
    left, right = columns.first.bounding_box(), columns.last.bounding_box()
    assert left["x"] == right["x"] and right["y"] >= left["y"] + left["height"]
    page.set_viewport_size(viewport)
    archive_destination.select_option('folder')
    expect(folder_path).to_be_visible()
    page.evaluate("""folder => {
        let selection = folder;
        window.pywebview = {api: {choose_archive_folder: async () => {
            const result = selection;
            selection = null;
            return result;
        }}};
        window.dispatchEvent(new Event("pywebviewready"));
    }""", str(RESULTS))
    choose_folder = data_pane.get_by_role('button', name='Choose Folder')
    choose_folder.click()
    expect(folder_path).to_have_value(str(RESULTS))
    choose_folder.click()
    expect(folder_path).to_have_value(str(RESULTS))
    page.locator('[data-save-pane="data"]').click()
    expect(page.locator('[data-settings-status]')).to_have_text('Data saved.')
    expect(archive_destination).to_have_value('folder')
    expect(folder_path).to_have_value(str(RESULTS))
    assert page.request.get(f"{base_url}/api/archives/status").json()["destination"] == "folder"
    archive_destination.select_option('sftp')
    expect(folder_path).to_be_hidden()
    expect(destination).to_be_visible()
    destination.fill('sftp://backup@server.example/weekly')
    expect(auto_archive).not_to_be_checked()
    auto_archive.locator('xpath=..').click()
    data_pane.locator('[name="retention_days"]').fill('180')
    page.locator('[data-save-pane="data"]').click()
    expect(page.locator('[data-settings-status]')).to_have_text('Data saved.')
    expect(auto_archive).to_be_checked()
    expect(archive_destination).to_have_value('sftp')
    expect(destination).to_have_value('sftp://backup@server.example/weekly')
    expect(page.locator('[data-windy-map]')).to_have_attribute('src', old_map)
    page.locator('[data-settings-pane="appearance"]').click()
    expect(map_field).to_have_value(map_url)
    page.locator('[data-save-pane="appearance"]').click()
    expect(page.locator('[data-settings-status]')).to_have_text('Appearance saved.')
    expect(map_field).to_be_visible()
    expect(page.locator('[data-windy-map]')).to_have_attribute('src', re.compile(r'[?&]zoom=9(?:&|$)'))

    page.locator('[data-close-settings]').first.click()
    page.reload(wait_until="domcontentloaded")
    expect(page.locator('body')).to_have_attribute('data-metric-tile-style', 'chrome')

    expect(page.locator("#settingsDialog details[open]")).to_have_count(0)
    now = datetime.now(timezone.utc)
    series = [{"timestamp": (now - timedelta(hours=24 - hour)).isoformat(), "value": 50 + hour}
              for hour in range(25)]
    metrics = []
    for key, label, unit, current in (
        ("temperature", "Outdoor temperature", "°F", 74),
        ("humidity", "Outdoor relative humidity", "%", 74),
        ("pressure", "Relative pressure", "inHg", 30.1),
        ("wind_dir", "Wind direction", "°", 225),
    ):
        metric = {"key": key, "label": label, "unit": unit, "decimals": 1,
                  "current": current, "series": [dict(point, value=current) for point in series]}
        if key == "wind_dir":
            metric["wind_speed"] = {"unit": "mph", "current": 5, "decimals": 1, "series": [
                {"timestamp": point["timestamp"], "direction": 225, "speed": 5} for point in series]}
        metrics.append(metric)
    page.route("**/api/metrics/24h?*", lambda route: route.fulfill(json={
        "metrics": metrics, "generated_at": now.isoformat(), "timezone": "UTC",
    }))
    styles = {key: "gauge" for key in page.locator("[data-metric-style-key]").evaluate_all(
        "nodes => nodes.map(node => node.dataset.metricStyleKey)"
    )}
    for tile_finish in ("theme", "chrome", "brass", "brass_mahogany"):
        response = page.context.request.post(f"{base_url}/settings", form={
            "csrf_token": "playwright-test-token", "settings_pane": "appearance",
            "station_metric_display": json.dumps({"ecowitt": {"tile_style": tile_finish, "styles": styles}}),
        })
        assert response.ok
        page.reload(wait_until="domcontentloaded")
        gauges = page.locator('.weather-metric-card:visible .metric-visual.is-gauge')
        expect(gauges).to_have_count(4)
        for width in (1440, 390, 320):
            page.set_viewport_size({"width": width, "height": 1200})
            # Let ResizeObserver redraw after the responsive layout changes.
            page.wait_for_timeout(100)
            for gauge in gauges.all():
                bounds = gauge.bounding_box()
                canvas = gauge.locator('canvas').bounding_box()
                assert bounds and canvas
                assert abs(bounds['height'] - 230) < 1
                assert abs(bounds['width'] - bounds['height']) < 1
                assert abs(canvas['width'] - canvas['height']) < 1
                assert abs(canvas['x'] + canvas['width'] / 2 - bounds['x'] - bounds['width'] / 2) < 1
                assert abs(canvas['y'] + canvas['height'] / 2 - bounds['y'] - bounds['height'] / 2) < 1
                assert gauge.evaluate('node => node.scrollWidth <= node.clientWidth')
            page.locator('.weather-metric-grid').screenshot(path=RESULTS / f'metric-{tile_finish}-{width}.png')
        # Graph mode retains a rectangular frame when cycling a dial.
        card = page.locator('.weather-metric-card:visible').first
        card.click()
        expect(card.locator('.metric-visual.is-round')).to_have_count(0)
        graph_height = card.locator('.metric-visual').bounding_box()['height']
        assert abs(graph_height - 230) < 1
        page.set_viewport_size({"width": 1440, "height": 1200})
        graph_stats = card.locator('.weather-metric-stats').bounding_box()
        gauge_stats = page.locator('.weather-metric-card:visible').nth(1).locator('.weather-metric-stats').bounding_box()
        assert graph_stats and gauge_stats
        assert abs(graph_stats['y'] - gauge_stats['y']) < 1
        page.set_viewport_size({"width": 1440, "height": 1200})
        card.screenshot(path=RESULTS / f'metric-graph-{tile_finish}.png')
        wind = page.locator('.weather-metric-card:visible').nth(3)
        for hours in (24, 6):
            wind.click()
            expect(wind.locator('h3')).to_have_text(f'{hours}-hour Wind-Rose')
            expect(wind.locator('.metric-visual.is-round')).to_have_count(1)
            expect(wind.locator('.metric-visual.is-gauge')).to_have_count(0)
            assert abs(wind.locator('.metric-visual').bounding_box()['height'] - graph_height) < 1
            wind.screenshot(path=RESULTS / f'wind-rose-{hours}-{tile_finish}.png')
        # The next iteration reloads the page after writing its fixture settings.
        # Let the final UI save finish before either operation.
        with page.expect_event("requestfinished", predicate=lambda request: (
            request.method == "POST" and request.url == f"{base_url}/settings"
        )) as persisted:
            wind.click()
        saved = persisted.value.response()
        assert saved is not None and saved.ok
        expect(wind.locator('.metric-visual.is-gauge')).to_have_count(1)


def verify_severe_weather(page: Page) -> None:
    """Check live alert replacement, cancellation, and offline expiry in Chromium."""
    now = datetime.now(timezone.utc).replace(minute=10, second=0, microsecond=0)
    page.clock.install(time=now)
    page.locator('[data-open-settings]').first.click()
    page.locator('[data-settings-pane="forecast"]').click()
    source = page.locator('[data-forecast-section="source"]')
    if source.get_attribute("open") is None:
        source.locator("summary").click()
    page.locator('[name="forecast_provider"][value="us"]').check()
    page.locator('[data-save-pane="forecast"]').click()
    expect(page.locator('.provider-label')).to_have_text('us')
    page.locator('[data-close-settings]').first.click()
    page.reload(wait_until='domcontentloaded')
    properties = json.loads((ROOT / 'tests/fixtures/nws-alerts.json').read_text())['features'][0]['properties']
    alert = {**properties, 'effective': (now - timedelta(minutes=1)).isoformat(),
             'description': (properties['description'] + '\n\n') * 12,
             'expires': (now + timedelta(minutes=5)).isoformat()}
    payload = {'provider': 'us', 'alerts': [alert], 'alerts_stale': False}
    page.route('**/api/forecast', lambda route: route.fulfill(json=payload))
    daily = page.locator('[data-today-forecast]')
    notification = page.locator('[data-severe-weather]')
    expect(daily).to_be_visible()
    page.clock.fast_forward(61_000)
    expect(notification).to_be_visible()
    expect(daily).to_be_hidden()
    expect(notification.locator('[data-alert-status]')).to_be_hidden()
    expect(notification).to_contain_text(alert['instruction'])
    expect(page.locator('.hourly-carousel')).to_be_visible()
    expect(page.locator('.daily-strip')).to_be_visible()
    for width in (1440, 390):
        page.set_viewport_size({'width': width, 'height': 1200})
        assert notification.evaluate('node => node.scrollWidth <= node.clientWidth')
        details = notification.locator('[data-alert-list]')
        assert details.evaluate('node => node.scrollHeight > node.clientHeight')
        assert details.evaluate('node => node.clientHeight <= 241')
        details.focus()
        details.press('End')
        page.wait_for_function("document.querySelector('[data-alert-list]').scrollTop > 0")
        details.evaluate('node => node.scrollTop = 0')
        notification.screenshot(path=RESULTS / f'severe-weather-{width}.png')
    payload['alerts'] = []
    page.clock.fast_forward(61_000)
    expect(daily).to_be_visible()
    expect(notification).to_be_hidden()
    payload.update(alerts=[alert], alerts_stale=True)
    page.clock.fast_forward(61_000)
    expect(notification).to_be_visible()
    expect(notification.locator('[data-alert-status]')).to_be_visible()
    # Even a stale server response cannot extend the alert beyond its expiry.
    page.clock.fast_forward(121_000)
    expect(daily).to_be_visible()
    expect(notification).to_be_hidden()


def verify_station_connections(page: Page, base_url: str) -> None:
    """Save each source card, verify responsive scrolling and independent tab selection."""
    page.route("https://embed.windy.com/**", lambda route: route.abort())
    page.goto(f"{base_url}/?station=ecowitt", wait_until="domcontentloaded")
    picker = page.locator("[data-station-picker]")
    expect(picker.locator('option[value="davis_vue"]')).to_be_disabled()
    page.locator("[data-open-settings]").first.click()
    page.locator('[data-settings-pane="station"]').click()
    ecowitt = page.locator('[data-station-card="ecowitt"]')
    acurite = page.locator('[data-station-card="acurite_usb"]')
    expect(ecowitt.locator('[name="gateway_enabled"]')).to_be_hidden()
    expect(acurite.locator('[name="acurite_enabled"]')).to_be_hidden()
    for width in (1440, 390, 320):
        page.set_viewport_size({"width": width, "height": 1200})
        for card in page.locator("[data-station-card]").all():
            status = card.locator("summary [data-source-status]")
            expect(status).to_be_visible()
            expect(status).not_to_have_text("Checking connection…")
            title_bounds = card.locator("summary > span").first.bounding_box()
            status_bounds = status.bounding_box()
            assert title_bounds and status_bounds
            assert title_bounds["x"] + title_bounds["width"] < status_bounds["x"]
            assert card.evaluate("node => node.scrollWidth <= node.clientWidth")
        page.locator("#settingsDialog").screenshot(path=RESULTS / f"station-titles-{width}.png")
    page.set_viewport_size({"width": 1440, "height": 1200})
    page.locator("#settingsDialog").screenshot(path=RESULTS / "station-connections-collapsed.png")
    acurite.locator("summary").focus()
    acurite.locator("summary").press("Enter")
    expect(acurite.locator('[name="acurite_enabled"]')).to_be_visible()
    expect(ecowitt.locator('[name="gateway_enabled"]')).to_be_hidden()
    ecowitt.locator("summary").click()
    expect(ecowitt.locator('[name="gateway_enabled"]')).to_be_visible()
    acurite.locator("summary").press("Space")
    expect(acurite.locator('[name="acurite_enabled"]')).to_be_hidden()
    expect(ecowitt.locator('[name="gateway_enabled"]')).to_be_visible()
    acurite.locator("summary").click()
    model = acurite.locator('[name="acurite_model"]')
    expect(acurite.locator('[data-acurite-mode-help]')).to_contain_text("automatically")
    model.select_option("01035")
    expect(acurite.locator('[data-acurite-mode-help]')).to_contain_text("USB MODE or PC CONNECT MODE 4")
    acurite.locator('[name="acurite_enabled"]').check()
    acurite.locator('[name="acurite_poll_interval_seconds"]').fill("90")
    acurite.locator('[data-station-save="acurite_usb"]').click()
    expect(page.locator("[data-settings-status]")).to_contain_text("AcuRite saved")
    assert page.request.get(f"{base_url}/api/station/status?station=acurite_usb").status == 200
    page.reload(wait_until="domcontentloaded")
    page.locator("[data-open-settings]").first.click()
    page.locator('[data-settings-pane="station"]').click()
    acurite.locator("summary").click()
    expect(model).to_have_value("01035")
    expect(acurite.locator('[data-acurite-mode-help]')).to_contain_text("USB MODE or PC CONNECT MODE 4")
    ecowitt.locator("summary").click()
    ecowitt.locator('[name="gateway_enabled"]').check()
    ecowitt.locator('[name="gateway_url"]').fill("http://192.0.2.1")
    ecowitt.locator("[data-ecowitt-discover]").click()
    expect(page.locator("[data-settings-status]")).to_contain_text("registered sensor")
    label_bounds = ecowitt.locator(".ecowitt-details-row > .field > span").bounding_box()
    version_bounds = ecowitt.locator("[data-ecowitt-summary]").bounding_box()
    interval_bounds = ecowitt.locator(".input-unit").bounding_box()
    sensor_bounds = ecowitt.locator("[data-ecowitt-inventory] > div").first.bounding_box()
    assert label_bounds and version_bounds and interval_bounds and sensor_bounds
    assert abs(label_bounds["y"] - version_bounds["y"]) < 1
    assert abs(label_bounds["height"] - version_bounds["height"]) < 1
    assert abs(interval_bounds["y"] - sensor_bounds["y"]) < 1
    assert abs(interval_bounds["height"] - sensor_bounds["height"]) < 1
    ecowitt.screenshot(path=RESULTS / "ecowitt-aligned-rows.png")
    ecowitt.locator("[data-ecowitt-save]").click()
    expect(page.locator("[data-settings-status]")).to_contain_text("Ecowitt saved")
    oregon = page.locator('[data-station-card="wmr100_usb"]')
    oregon.locator("summary").click()
    oregon.locator('[name="wmr100_enabled"]').check()
    oregon.locator('[name="wmr100_model"]').select_option("WMR100N")
    oregon.locator('[name="wmr100_poll_interval_seconds"]').fill("120")
    oregon.locator('[data-station-save="wmr100_usb"]').click()
    expect(page.locator("[data-settings-status]")).to_contain_text("Oregon Scientific saved")
    davis = page.locator('[data-station-card="davis_vue"]')
    davis.locator("summary").click()
    davis.locator('[name="davis_port"]').fill("/dev/test-vue")
    davis.locator('[name="davis_baud_rate"]').select_option("9600")
    davis.locator('[name="davis_poll_interval_seconds"]').fill("180")
    davis.locator('[name="davis_enabled"]').check()
    davis.locator('[data-station-save="davis_vue"]').click()
    expect(page.locator("[data-settings-status]")).to_contain_text("Davis Vantage Vue saved")
    sources = page.request.get(f"{base_url}/api/stations").json()["stations"]
    assert all(item["status"]["enabled"] for item in sources)
    for width in (1440, 390, 320):
        page.set_viewport_size({"width": width, "height": 1000})
        for card in (acurite, oregon, davis):
            card.scroll_into_view_if_needed()
            fields = card.locator(".station-fields > label").evaluate_all(
                "nodes => nodes.map(node => node.getBoundingClientRect().toJSON())"
            )
            assert len(fields) == 4
            if width == 1440:
                bottoms = [field["y"] + field["height"] for field in fields]
                assert max(bottoms) - min(bottoms) < 1
                assert all(left["x"] < right["x"] for left, right in zip(fields, fields[1:]))
                assert max(field["width"] for field in fields) - min(field["width"] for field in fields) < 1
            else:
                assert all(above["y"] < below["y"] for above, below in zip(fields, fields[1:]))
            assert card.evaluate("node => node.scrollWidth <= node.clientWidth")
            card.screenshot(path=RESULTS / f"{card.get_attribute('data-station-card')}-settings-{width}.png")
        davis.scroll_into_view_if_needed()
        expect(davis.locator("[data-station-save]")).to_be_visible()
        pane = page.locator('[data-pane="station"]')
        assert pane.evaluate("node => node.scrollWidth <= node.clientWidth")
        page.locator("#settingsDialog").screenshot(path=RESULTS / f"station-connections-{width}.png")
    page.locator("[data-close-settings]").first.click()
    expect(picker.locator('option[value="davis_vue"]')).to_be_enabled()
    picker.select_option("acurite_usb")
    page.wait_for_url("**/?station=acurite_usb")
    expect(page.locator('[data-reading-field="temperature"]')).to_have_text("55.0")
    expect(page.locator('a[href="/export?format=csv&station=acurite_usb"]')).to_have_count(1)
    other = page.context.new_page()
    other.route("https://embed.windy.com/**", lambda route: route.abort())
    other.goto(f"{base_url}/?station=ecowitt", wait_until="domcontentloaded")
    expect(other.locator('[data-reading-field="temperature"]')).to_have_text("72.5")
    page.reload(wait_until="domcontentloaded")
    expect(page.locator('[data-reading-field="temperature"]')).to_have_text("55.0")
    page.locator("[data-station-picker]").select_option("wmr100_usb")
    page.wait_for_url("**/?station=wmr100_usb")
    expect(page.locator('[data-reading-field="temperature"]')).to_have_text("58.1")
    expect(page.locator('a[href="/export?format=csv&station=wmr100_usb"]')).to_have_count(1)
    page.locator("[data-open-settings]").first.click()
    page.locator('[data-settings-pane="station"]').click()
    oregon.locator("summary").click()
    expect(oregon.locator('[name="wmr100_model"]')).to_have_value("WMR100N")
    expect(oregon.locator('[name="wmr100_poll_interval_seconds"]')).to_have_value("120")
    page.locator("[data-close-settings]").first.click()
    page.locator("[data-station-picker]").select_option("davis_vue")
    page.wait_for_url("**/?station=davis_vue")
    expect(page.locator('[data-reading-field="temperature"]')).to_have_text("64.2")
    expect(page.locator('a[href="/export?format=csv&station=davis_vue"]')).to_have_count(1)
    page.locator("[data-open-settings]").first.click()
    page.locator('[data-settings-pane="station"]').click()
    davis.locator("summary").click()
    expect(davis.locator('[name="davis_port"]')).to_have_value("/dev/test-vue")
    expect(davis.locator('[name="davis_baud_rate"]')).to_have_value("9600")
    expect(davis.locator('[name="davis_poll_interval_seconds"]')).to_have_value("180")
    davis.locator('[name="davis_enabled"]').uncheck()
    davis.locator('[data-station-save="davis_vue"]').click()
    expect(page.locator("[data-settings-status]")).to_contain_text("Acquisition disabled")
    page.locator("[data-close-settings]").first.click()
    expect(picker.locator('option[value="davis_vue"]')).to_be_disabled()
    expect(picker).to_have_value("davis_vue")
    expect(page.locator('[data-reading-field="temperature"]')).to_have_text("64.2")
    picker.select_option("ecowitt")
    page.wait_for_url("**/?station=ecowitt")
    other.close()
    page.close()


def run_browser_check(base_url: str) -> None:
    """Launch Chromium and retain diagnostics for failed checks."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 1200})
        context.tracing.start(screenshots=True, snapshots=True, sources=True)
        page = context.new_page()
        try:
            verify_dashboard(page, base_url)
            verify_severe_weather(page)
            verify_current_forecast(context.new_page(), base_url)
            verify_station_footer(context.new_page(), base_url)
            verify_station_connections(context.new_page(), base_url)
            language_checks = {
                "es-AR": {
                    "language": "es-419",
                    "forecast": "Pronóstico para el",
                    "range": "Intervalo",
                    "metrics": "Mediciones",
                    "settings": "Configuración",
                    "language_section": "Idioma y región",
                    "appearance_saved": "Apariencia guardada.",
                    "translate": "Traducir pronóstico",
                    "narrative": "Mayormente despejado",
                },
                "fr-CA": {
                    "language": "fr-CA",
                    "forecast": "Prévisions pour le",
                    "range": "Période",
                    "metrics": "Mesures",
                    "settings": "Paramètres",
                    "language_section": "Langue et région",
                    "appearance_saved": "Apparence enregistrée.",
                    "translate": "Traduire les prévisions",
                    "narrative": "Généralement dégagé",
                },
            }
            for locale, messages in language_checks.items():
                with browser.new_context(locale=locale, viewport={"width": 390, "height": 844}) as localized:
                    verify_language_preferences(localized.new_page(), base_url, messages)
            new_locales = [
                ("de-DE", "de-DE", "Vorhersage für", "Zeitraum", "Sprache und Region"),
                ("pt-BR", "pt-BR", "Previsão para", "Intervalo de tempo", "Idioma e região"),
                ("zh-CN", "zh-Hans-CN", "天气预报", "时间范围", "语言和地区"),
                ("ja-JP", "ja-JP", "の天気予報", "期間", "言語と地域"),
                ("it-IT", "it-IT", "Previsioni per", "Intervallo di tempo", "Lingua e area geografica"),
                ("nl-NL", "nl-NL", "Verwachting voor", "Tijdsbereik", "Taal en regio"),
                ("pl-PL", "pl-PL", "Prognoza na", "Zakres czasu", "Język i region"),
                ("uk-UA", "uk-UA", "Прогноз на", "Період", "Мова й регіон"),
                ("ar-EG", "ar", "التوقعات ليوم", "النطاق الزمني", "اللغة والمنطقة"),
                ("hi-IN", "hi-IN", "के लिए पूर्वानुमान", "समय सीमा", "भाषा और क्षेत्र"),
            ]
            for locale, language, forecast, graph_range, language_section in new_locales:
                with browser.new_context(locale=locale, viewport={"width": 390, "height": 844}) as localized:
                    localized_page = localized.new_page()
                    localized_page.route("https://embed.windy.com/**", lambda route: route.abort())
                    localized_page.route("**/api/station/status*", lambda route: route.fulfill(json={
                        "enabled": True, "state": "online", "station": {"reporting": True, "battery_status": "OK"},
                    }))
                    with localized_page.expect_response("**/api/station/status*"):
                        localized_page.goto(base_url, wait_until="domcontentloaded")
                    expect(localized_page.locator("html")).to_have_attribute("lang", language)
                    expect(localized_page.locator("[data-today-forecast] h2")).to_contain_text(forecast)
                    expect(localized_page.locator("html")).to_have_css("direction", "rtl" if language == "ar" else "ltr")
                    if language == "ar":
                        next_hour = localized_page.locator("[data-hourly-next]")
                        expect(next_hour).to_have_attribute("aria-label", "عرض الساعة التالية من التوقعات")
                        expect(next_hour).to_have_text("<")
                        next_hour.click()
                        expect(localized_page.locator('[data-hourly-index="8"]')).to_be_visible()
                        expect(localized_page.locator("[data-forecast-narrative]")).to_have_attribute("dir", "ltr")
                        localized_page.set_viewport_size({"width": 1440, "height": 1200})
                        expect(localized_page.locator(".map-row")).to_have_css("direction", "ltr")
                        expect(localized_page.locator(".lunar-event-timeline")).to_have_css("direction", "ltr")
                    localized_page.locator("[data-open-graph]").click()
                    expect(localized_page.locator("#graphRangeTitle")).to_have_text(graph_range)
                    localized_page.locator("[data-close-graph]").click()
                    localized_page.locator("[data-open-settings]").click()
                    localized_page.locator('[data-settings-pane="appearance"]').click()
                    expect(localized_page.get_by_text(language_section, exact=True)).to_be_visible()
                    if language in {"ar", "hi-IN"}:
                        localized_page.screenshot(path=RESULTS / f"appearance-{language}.png")
        except Exception:
            page.screenshot(path=RESULTS / "failure.png", full_page=True)
            context.tracing.stop(path=RESULTS / "trace.zip")
            raise
        else:
            context.tracing.stop()
        finally:
            browser.close()


def verify_language_preferences(page: Page, base_url: str, messages: dict[str, str]) -> None:
    """Verify localized controls, live readings, and settings reload on a narrow screen."""
    page.route("https://embed.windy.com/**", lambda route: route.abort())
    page.route("**/api/readings/current*", lambda route: route.fulfill(json={
        "reading": {"temperature": 12.5}, "display_units": {"temperature": "°F"},
        "poll_interval_seconds": 300,
    }))
    page.clock.install(time=datetime(2026, 10, 28, 12, 5, tzinfo=timezone.utc))
    page.goto(base_url, wait_until="domcontentloaded")
    expect(page.locator("html")).to_have_attribute("lang", messages["language"])
    expect(page.locator("[data-today-forecast] h2")).to_contain_text(messages["forecast"])
    page.clock.fast_forward(301_000)
    expect(page.locator('[data-reading-field="temperature"]')).to_have_text("12,5")
    page.locator("[data-open-graph]").click()
    expect(page.locator("#graphRangeTitle")).to_have_text(messages["range"])
    expect(page.locator("#graphMetricsTitle")).to_have_text(messages["metrics"])
    page.locator("[data-close-graph]").click()
    page.locator("[data-open-settings]").click()
    expect(page.locator("#settingsTitle")).to_have_text(messages["settings"])
    page.locator('[data-settings-pane="appearance"]').click()
    page.get_by_text(messages["language_section"], exact=True).click()
    page.locator('[name="language_mode"]').select_option("english")
    page.locator('[data-save-pane="appearance"]').click()
    expect(page.locator("html")).to_have_attribute("lang", "en-US")
    expect(page.locator("[data-settings-status]")).to_have_text("Appearance saved.")
    page.locator('[name="language_mode"]').select_option("system")
    page.locator('[data-save-pane="appearance"]').click()
    expect(page.locator("html")).to_have_attribute("lang", messages["language"])
    expect(page.locator("[data-settings-status]")).to_have_text(messages["appearance_saved"])
    response = page.request.post(f"{base_url}/settings", form={
        "csrf_token": "playwright-test-token", "settings_pane": "forecast", "forecast_provider": "us",
    })
    assert response.ok
    page.reload(wait_until="domcontentloaded")
    original = page.locator("[data-forecast-narrative]")
    expect(original).to_contain_text("Mostly clear")
    page.get_by_role("button", name=messages["translate"]).click()
    expect(page.locator(".weather-translation")).to_contain_text(messages["narrative"])
    expect(original).to_be_visible()


def verify_current_forecast(page: Page, base_url: str) -> None:
    """Check day and night periods advance on an open dashboard without a reload."""
    page.route("https://embed.windy.com/**", lambda route: route.abort())
    page.clock.install(time=datetime.now(timezone.utc))
    page.goto(base_url, wait_until="domcontentloaded")
    headline = page.locator(".forecast-headline")
    icon = page.locator(".forecast-main-icon")
    expect(headline).to_have_text("Clear")
    expect(icon).to_have_attribute("src", re.compile(r"/sunny\.svg\?"))
    page.locator("[data-open-settings]").click()
    expect(page.locator("#settingsDialog")).to_be_visible()
    for index, condition, glyph in ((2, "Mostly clear", "clear-night"), (3, "Partly cloudy", "partly-cloudy")):
        starts_at = int(page.locator(f'[data-hourly-index="{index}"]').get_attribute("data-forecast-start"))
        page.clock.fast_forward(starts_at - page.evaluate("Date.now()") + 2000)
        expect(headline).to_have_text(condition)
        expect(icon).to_have_attribute("alt", condition)
        expect(icon).to_have_attribute("src", re.compile(rf"/{glyph}\.svg\?"))
        expect(page.locator("#settingsDialog")).to_be_visible()
    page.close()


def verify_station_footer(page: Page, base_url: str) -> None:
    """Exercise battery and observation timestamp refreshes at desktop and phone widths."""
    status = {"enabled": True, "state": "online", "station": {"reporting": True, "battery_status": "OK"}}
    page.route("https://embed.windy.com/**", lambda route: route.abort())
    page.route("**/api/station/status*", lambda route: route.fulfill(json=status))
    # Keep the footer exercise away from the independent hourly forecast reload.
    page.clock.install(time=datetime(2026, 10, 28, 12, 5, tzinfo=timezone.utc))
    page.goto(base_url, wait_until="domcontentloaded")
    page.route("**/api/readings/current*", lambda route: route.fulfill(json={
        "reading": {"timestamp": "2026-10-28T12:05:00", "temperature": 20, "feels_like": 20, "wind_chill": 6.2},
        "latest_observation_time": "Oct 28, 2026 · 6:05 AM",
        "display_units": {"temperature": "°F", "feels_like": "°F", "wind_chill": "°F"},
        "poll_interval_seconds": 300,
    }))
    page.clock.fast_forward(301_000)
    expect(page.locator('[data-reading-field="feels_like"]')).to_have_text("20 °F")
    expect(page.locator('[data-reading-field="wind_chill"]')).to_have_text("6.2 °F")
    footer = page.locator(".readings-footer")
    expect(page.locator(".readings-heading [data-station-picker]")).to_be_visible()
    expect(footer.locator("[data-station-picker]")).to_have_count(0)
    expect(footer.locator(".reading-timestamp > span").first).to_have_text("Last Reading")
    expect(footer.locator("[data-observation-status]")).to_have_text("Oct 28, 2026 · 6:05 AM")
    expect(footer.locator("[data-battery-status]")).to_have_attribute("aria-label", "Battery Status Ok")
    expect(footer.locator(".battery-status > span").first).to_have_text("Battery Status")
    expect(footer.locator("[data-battery-label]:has(+ .battery-icon)")).to_have_text("Ok")
    expect(footer.locator(".battery-icon")).to_have_css("color", "rgb(39, 156, 72)")
    online = page.locator("[data-sensor-online-status]")
    dot = online.locator(".status-dot")
    expect(online).to_have_attribute("title", "Online")
    expect(dot).to_have_css("background-color", "rgb(39, 156, 72)")
    assert dot.bounding_box()["width"] >= 12
    status["state"] = "offline"
    page.clock.fast_forward(301_000)
    expect(online).to_have_attribute("title", "Offline")
    expect(dot).to_have_css("background-color", "rgb(211, 47, 47)")
    status["state"] = "online"
    for width in (1440, 390, 320):
        page.set_viewport_size({"width": width, "height": 1200})
        expect(footer).to_be_visible()
        bounds = footer.bounding_box()
        assert bounds and bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= width
        for selector in (".reading-timestamp", ".battery-status"):
            label, value = footer.locator(f"{selector} > span").all()
            assert label.bounding_box()["y"] < value.bounding_box()["y"]
        footer.screenshot(path=RESULTS / f"station-footer-{width}.png")
        derived = page.locator(".derived-temperatures")
        expect(derived).to_be_visible()
        bounds = derived.bounding_box()
        assert bounds and bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= width
        page.locator(".readings-panel").screenshot(path=RESULTS / f"derived-temperatures-{width}.png")
    for reporting, battery, label in ((True, "LOW", "Replace"), (False, "UNKNOWN", "Unknown"), (True, "OK", "Ok")):
        status["station"] = {"reporting": reporting, "battery_status": battery}
        page.clock.fast_forward(301_000)
        expect(footer.locator("[data-battery-status]")).to_have_attribute("aria-label", f"Battery Status {label}")
        expect(footer.locator("[data-battery-label]")).to_have_text(label)
        colors = {"OK": "rgb(39, 156, 72)", "LOW": "rgb(211, 47, 47)", "UNKNOWN": "rgb(128, 128, 128)"}
        expect(footer.locator(".battery-icon")).to_have_css("color", colors[battery])


def main() -> None:
    """Start the test app, run verification, and always stop the app."""
    RESULTS.mkdir(parents=True, exist_ok=True)
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment["CAELUS_PLAYWRIGHT_PORT"] = str(port)
    with (RESULTS / "server.log").open("wb") as server_log:
        process = subprocess.Popen(
            [sys.executable, "-m", "scripts.playwright_app"],
            cwd=ROOT,
            env=environment,
            stdout=server_log,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for_server(process, base_url)
            run_browser_check(base_url)
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
    print("Host-side Playwright verification passed.")


if __name__ == "__main__":
    main()
