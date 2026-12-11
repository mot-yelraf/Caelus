<p align="center">
  <img src="docs/screenshots/caelus-brand.png" alt="Caelus · Living Weather" width="400">
</p>

Caelus is a Python-based weather dashboard for Ecowitt LAN gateways/sensors and AcuRite PC Connect, Oregon Scientific WMR100-family, or Davis Vantage Vue with weather station and USB consoles connected locally to the same Raspberry Pi, Linux PC, Mac, or Windows PC running Caelus. Mulitiple stations can run simultaneously with separate histories.

Supported Ecowitt gateways and their compatible WS sensor arrays:

| Gateway | Manufacturer-listed compatible WS sensor arrays |
| --- | --- |
| [GW1100](https://oss.ecowitt.net/uploads/20241218/GW1100%20Manual%20.pdf) | WS68, WS69, WS80, WS85, WS90 |
| [GW1200](https://oss.ecowitt.net/uploads/20240924/GW1200%20Manual.pdf) | WS68, WS69, WS80, WS85, WS90 |
| [GW2000](https://oss.ecowitt.net/uploads/20250318/GW2000.pdf) | WS68, WS69, WS80, WS85, WS90 |
| [GW3000](https://oss.ecowitt.net/uploads/20260320/GW3000Manual.pdf) | WS68, WS69, WS80, WS85, WS90 |

Gateway and sensor must use the same regional radio frequency and compatible
firmware. Available measurements depend on the sensor model; when multiple
arrays are paired, the gateway's sensor-priority rules select the primary station
values Caelus receives. GW2000/GW3000 integration is verified with protocol-derived
test fixtures; physical gateway validation is still needed.

Supported AcuRite console families use the shared PC Connect live USB adapter:

| Console family | Related display/model numbers | USB setup |
| --- | --- | --- |
| **01536-RX** | 01536, 06056 | USB mode 4 automatically |
| **01025** | 01025 | Select USB / PC Connect mode **4** on the console |
| **01035** | 01035 | Select USB / PC Connect mode **4** on the console |
| **01036** | 01036, 01092, 06006 | Select USB / PC Connect mode **4** on the console |
| **01525** | 01525 | Select USB / PC Connect mode **4** on the console |
| **02032** | 02032, 02032C, 02033, 01093, 06037 | Select USB / PC Connect mode **4** on the console |

Choose the console family in **Settings > Station > AcuRite USB console**.
For families with a mode menu, set mode 4 on the physical console before enabling
collection and recheck it after a console power loss. Caelus does not change USB
mode or read the console archive. Model selection supplies setup instructions;
pressure decoding follows the calibration data in each report. Coverage is verified
with synthetic protocol fixtures; physical validation of these models is still needed.
Model groupings follow [AcuRite's PC Connect display list](https://support.acurite.com/hc/en-us/articles/1260802952850-PC-Connect-Display-Unit),
with mode guidance from [WeeWX's AcuRite hardware guide](https://weewx.com/docs/5.5/hardware/acurite/).

Set the AcuRite console's **Station altitude** in **Settings > Location** (feet
with Imperial units, meters with Metric). New readings retain absolute pressure
and store an altitude-adjusted barometric pressure estimate using the
[NWS altimeter-setting formula](https://www.weather.gov/media/epz/wxcalc/altimeterSetting.pdf).
This uses a standard atmosphere, rather than a temperature-based sea-level
pressure reduction. Leave altitude blank for absolute pressure only. Historical
rows remain unchanged; the adjusted value appears after the next successful poll.
Ecowitt's gateway-supplied pressure is unchanged.

For direct AcuRite USB setup and hardware validation, see the
[AcuRite USB guide](docs/acurite_usb.md).

Oregon Scientific USB acquisition targets **WMR100/N, WMR88/A, WMR180/A, and
WMRS200**. Configure it under **Settings > Station > Oregon Scientific USB
console**. It collects primary indoor/outdoor temperature and RH, wind, rain,
pressure, and optional UV in a separate history. WMR200, WMR300, and WMR89 are
excluded. Coverage is protocol-fixture based; physical model/platform validation
is still required. See the [Oregon Scientific USB guide](docs/wmr100_usb.md).

Davis **Vantage Vue** acquisition uses an installed USB virtual-serial or serial
datalogger. Configure its local serial port and baud rate under **Settings >
Station > Davis Vantage Vue**. It keeps a separate history and reads live weather,
collector configuration, and radio diagnostics without modifying the console.
Coverage is fixture-based; physical console/logger/platform validation remains
outstanding. See the [Davis Vue setup guide](docs/davis_vue.md), including the
USB logger's required virtual-serial mode.

For adding station families, see the [weather adapter guide](docs/weather_adapters.md).

For illustrated setup and operating instructions, see the
[Caelus User Guide](docs/user_guide.md).


## Features

- FastAPI backend with server-rendered templates
- Separate Ecowitt, AcuRite, Oregon Scientific, and Davis Vue station connections, dashboard selection, history,
  graphs, and exports; all can collect at the same time
- AcuRite PC Connect live USB reports on Raspberry Pi/Linux, macOS,
  and Windows, with USB libraries included in the standard install, platform-specific
  access setup, bounded sampling, RF freshness checks, and rolling-counter rain
- Read-only Ecowitt GW1100, GW1200, GW2000, and GW3000 LAN HTTP discovery
  and polling for primary weather measurements from paired sensors
- Additively migrated SQLite weather history, including normalized temperature,
  humidity, pressure, wind, UV/solar, rain-rate, interval-rain, and cumulative
  rain metrics
- Locally calculated Feels Like (temperature/RH/wind) and Wind Chill (temperature/wind)
  displayed below the current temperature and persisted with each new observation.
  Feels Like uses the [Bureau of Meteorology's apparent-temperature formula](https://www.bom.gov.au/info/thermal_stress/#atapproximation)
  across cool and hot conditions, using station wind without a sensor-height
  correction and assuming shade. [NWS wind chill](https://www.weather.gov/epz/wxcalc_windchill)
  applies at ≤50°F with wind >3 mph; outside that range it is stored as NULL
  and displayed as a dash. Missing or invalid required inputs also yield NULL.
  Values are stored in °F and converted for metric display and exports. Existing
  history is preserved without backfilling; new Wind Chill values are calculated
  locally instead of using gateway-reported wind chill.
- Heat Index is calculated locally from station temperature/RH and stored in the
  existing heat-index column, using the NWS Rothfusz formula and humidity
  adjustments when temperature is at least 80°F and the NWS screening value
  reaches 80°F; otherwise NULL. It is available in history graphs and exports.
- The forecast headline and icon follow the current forecast period, including
  day and night artwork. Hourly forecasts include Feels Like and Wind Chill calculated from each
  provider's predicted conditions. Daily cards show ranges of valid calculated
  values within that day; Wind Chill excludes hours outside its applicable range.
  Compact forecast labels use FL (Feels Like) and WC (Wind Chill), with a legend.
  Missing required inputs display a dash. Forecast values remain separate from
  recorded station readings and follow the selected °F/°C display units.
- Immersive current-conditions dashboard with wind, rain, atmosphere, indoor
  metrics, and a Windy iframe map
- Full-width Windy map that defaults to radar and remains interaction-locked
  until deliberately activated, so page scrolling is not captured accidentally.
  Configure its embed URL under **Settings → Appearance → Map**.
- Responsive 24-hour cards for the active station, with local three-hour graph
  ticks and complete-window minimum, average, and maximum stats. The green or
  red dot beside the station name indicates its status. Use the chevron beside
  the dot to switch between the first row and all metrics for that station.
- The four-arrow button beside **24-hour sensor metrics** opens
  **Settings → Appearance → Metric Display** for the active station. Select an enabled station to
  see the metrics it recorded in the last 24 hours. Drag tiles into the dashboard
  order you want for that station, then choose **Save Appearance**. Set the
  initial graph or gauge view for individual metrics or for the whole list.
  Choose Theme, Chrome, Brass, or Brass + Mahogany for that station’s metric
  cards. Metal gauges use
  centered circular bezels at the same height as graph areas. Both Wind Rose
  windows also use circular bezels; other graphs keep rectangular frames. Menu
  sections start collapsed and keep their open/closed state across settings saves.
  Unsaved finish previews revert when Settings closes.
- Full-screen live history graph with eight selectable windows from one hour to
  29 days and up to four independently scaled metrics across two axes per side
- Calculated eight-phase moon cycle with illumination, lunar age, and a live
  observer-local disk whose bright limb follows the Sun in the user's sky; a
  detailed lunar surface texture remains visible through the calculated phase
  and every phase marker is rendered as a representative local-sky view, with
  an optional reference view and sunrise-to-sunrise Sun/Moon event timelines
- Sunrise, solar noon, sunset, total daylight, polar daylight, the next
  seasonal event, and locally visible eclipse details calculated offline with
  Skyfield beside the regional map
- Automatic IP-based coordinate/timezone detection with Astral sunrise and
  sunset calculations
- Selectable MET Norway, Open-Meteo, or US National Weather Service forecasts
- With US NWS selected at a US location, active NWS weather alerts rated Severe
  or Extreme replace today’s summary with the official headline, affected area,
  validity times, description, and instructions. Alerts are checked every minute
  using the station coordinates; hourly and six-day forecasts remain available.
  Today’s summary returns when alerts expire or NWS removes them. During outages,
  unexpired cached alerts remain visible with an unavailable-update notice.
  Alert data uses the [NWS active alerts API](https://www.weather.gov/documentation/services-web-api).
- Today’s forecast includes temperature, RH and wind ranges, an early/late
  sky summary, and a synopsis (native NWS text retains its original units).
  The 24-hour carousel shows temperature, RH, wind and rain/snow chance.
- Six-day forecast details with daily condition summaries, dual-unit
  temperatures and wind, humidity ranges, and precipitation outlook
- Forecast-derived irrigation, frost, and outdoor-work decisions
- Time-based CSV / JSON export and retention settings
- Four built-in scene themes plus device-persistent custom themes created from
  local images and accessible color palettes. Each theme pairs light and tinted
  surfaces across settings and dashboard tiles, with contrasting text; theme
  selectors preview their own palette.
- Modal Settings with keyboard navigation and live theme previews
- Poller-aware health reporting at `/healthz`

The full-screen history graph shows horizontal grid lines for a single metric
and omits them for multiple metrics. Every station-local day boundary has a vertical line and a date tick in `ddmmm`
format (for example, `09Sep`), including across daylight-saving changes. The
header has glyph-only Graph and Settings buttons to the left and right of the title.

Tap or click the Caelus icon or title to reload the dashboard and pick up settings
changed on another device. This also works in an installed Home Screen web app.

Settings saves refresh the dashboard immediately and keep System Settings on the
current pane, preserving drafts in other panes. Action and warning toasts appear
at the top center of the dialog and disappear after five seconds.

To add Caelus to an iPhone Home Screen, open the dashboard in Safari, choose
**Share > Add to Home Screen**, then **Add**. Caelus supplies its 180×180 app
icon and web-app title using [Apple’s Safari web-app metadata](https://developer.apple.com/library/archive/documentation/AppleApplications/Reference/SafariWebContent/ConfiguringWebApplications/ConfiguringWebApplications.html).

Caelus also supplies a web app manifest with standard 192×192 and 512×512 Android
icons and a separate 512×512 maskable icon for adaptive launcher shapes. The
manifest opens the dashboard in standalone mode when installed by a supporting
browser.

## Recovery and troubleshooting

Gateway polling retries automatically after failed requests and temporary database
errors. After three consecutive connection failures for a read-only gateway API
request, Caelus also tries that request in a fresh Python process. This allows
readings to resume when the server process has lost LAN access but a new process
can still reach the gateway. The worker has an eight-second deadline and a
512 KiB response limit. Each poll continues trying the direct connection and
returns to it automatically when it succeeds. HTTP errors and malformed data
continue through normal polling retries.

`/api/ecowitt/status` exposes `recovery_active` and fixed summaries in
`connection_error`, `inventory_error`, and `last_error` when those failures occur.
Full exception diagnostics remain in server logs rather than browser responses.
An active recovery path can still report the gateway online when it is receiving
valid readings. Connection-loss
and recovery transitions are logged without repeating an outage warning on
every poll. For a default macOS installation, inspect
`/Users/<username>/Caelus/data/desktop-launch.log`; saved settings and observations
remain in `/Users/<username>/Caelus/data/settings.json` and
`/Users/<username>/Caelus/data/caelus.db`.

Polling starts independently of optional service failures. Forecast warmup runs
in the background so an unavailable provider cannot hold up server readiness;
later forecast and historical-weather requests retry and retain available cached
data. Shutdown stops polling even if another service fails during cleanup.

Manual `POST /poll` requests require the dashboard's `csrf_token` form field,
like other browser mutation requests.

`/healthz` reports whether the polling task is running; use the gateway status
and latest reading timestamp to assess data freshness. A disconnected gateway,
revoked macOS Local Network permission, or failed hardware still requires the
underlying network or device problem to be corrected. The fallback uses the
installed Python runtime and does not restart the application. Legacy gateway
URLs with a path use their existing direct-request retry path. Fatal server
exits require a desktop relaunch or an external service manager; the desktop
launcher does not currently supervise a server after opening its window.

## Language and region

Choose **Settings → Appearance → Language & Region**, then save Appearance.
**System** follows the viewing browser or desktop webview's language preference
and regional formats. The bundled interface supports US English, Latin
American Spanish, Canadian French, German, Brazilian Portuguese, Simplified
Chinese, Japanese, Italian, Dutch, Polish, Ukrainian, Modern Standard Arabic,
and Hindi. Unsupported languages use the US English interface. **English**
forces US English and US formatting.
The station's configured timezone and measurement units apply to every viewer.

For optional on-demand translation of National Weather Service forecast
narratives and alerts into the supported interface languages, enable [Google Cloud Translation Basic](https://cloud.google.com/translate/docs/reference/rest/v2/translate)
and set `CAELUS_TRANSLATION_API_KEY` in the Caelus server environment before
starting Caelus. Caelus sends public NWS text to Google when a viewer selects
**Translate forecast** or **Translate alert**. Translations require internet
access and may incur charges. The original remains visible alongside any
machine translation. The bundled interface and Caelus-generated forecast text
use local message catalogs.

See the [localization guide](docs/localization_support.md) for the full locale
table and the implementation pattern for other projects.

## Weekly observation archives

Enable **Auto-archive readings** in **Settings → Data**, then select **Save Data**.
At midnight Caelus stages the completed day in a local SQLite file. At midnight
ending Sunday, it combines the previous Monday–Sunday daily files into one
`caelus-YYYY-Www.sqlite` file. Each file contains all stations' readings under
separate station keys. Caelus verifies the published weekly file before deleting
the daily files it covers. A failed rollover keeps the daily files for retry.
Caelus catches up at startup. Days and weeks use the station timezone saved when
archiving was first enabled.

The Data pane shows the archive folder and the last successful check. The
default on macOS is `/Users/<username>/Caelus/data/archives` for a standard
installation. Daily staging stays in `/Users/<username>/Caelus/data/archives/daily`.
Use **Weekly Archive Destination** to copy completed files automatically. For
Graphum to read files on another mounted drive, set `CAELUS_ARCHIVE_DIR` to that
existing absolute directory and restart Caelus. Graphum combines archived and
active readings for the selected station, including any daily files still in staging.
It includes 90-day, one-year and
custom date windows. Longer windows plot daily summaries from the full-resolution
readings.

The `archive_info` table records the week and its UTC boundaries. The `readings`
table contains the station key, UTC timestamp, and original reading columns as a
JSON payload. A completed file can be safely copied while Caelus is running.
Late readings can update an earlier file, so copy that file again if its
modification time changes.

With archiving enabled, the retention setting controls which readings remain
in the active database after Caelus publishes their weekly file. If archiving
fails, affected readings stay active. Caelus also keeps each station's latest
sample for current readings and rain-counter calculations. Disabling archiving
restores ordinary retention cleanup, and Graphum can still read existing weekly files. For a
complete backup, copy the active databases as well as the weekly archives.

### Weekly archive destinations

**Local only** is the default. To keep an additional cloud copy, select
**Synced folder** in **Settings → Data**. On the computer running Caelus, use
**Choose Folder** to select or create a folder managed by your cloud storage app.
The picker is available in the desktop app and in a local browser on macOS
and Windows. A local browser on Linux uses Zenity when installed. From another device
or a headless host, enter the folder's absolute path on the Caelus host. Select
**Save Data**. Use a dedicated folder such as
`/Users/<username>/Dropbox/Caelus`. Caelus verifies and publishes each weekly
copy there, and your cloud storage app handles the upload. Check that app for
cloud sync progress. Caelus retries failed copies in the background and reports
filename conflicts in the Data pane. Choose a separate folder for each Caelus
installation.

### Remote copies over SFTP

To copy completed weekly files automatically, choose **SFTP** under
**Weekly Archive Destination** in **Settings → Data**, enter a destination such as
`sftp://backup@nas.example.com/caelus`, and select **Save Data**. Use an existing
remote directory dedicated to this installation. The URL accepts an optional
port and percent-encoded spaces in the folder path.

Install the OpenSSH `sftp` client on the Caelus host. Configure an SSH key or
SSH agent and verify the remote host key in `known_hosts` for the account that
runs Caelus. The destination URL contains the remote username. Authentication
comes from OpenSSH configuration, and host-key verification remains enabled.

Caelus uploads new or revised weekly files under a `.part` name, reads back the
copy to verify its SHA-256 checksum, then renames the verified file in place.
The server must allow uploads, read-back, and renames within the destination
directory. A revised week replaces the previous remote copy. Caelus retries
unfinished transfers in the background and keeps daily files and local archive
maintenance separate from SFTP. Data shows the last successful SFTP copy.

## Voice and scheduled announcements

Open **Settings → Forecast**, expand **Voice**, and choose **None**, **Male**, or
**Female**. **Test voice** plays a preview in your browser and shows which engine
generated it. Caelus uses the built-in `say` command on macOS and requires a
matching installed macOS voice. Linux, Raspberry Pi, and Windows use eSpeak NG.
Scheduled playback on Linux and Raspberry Pi also needs `paplay` or `aplay`
and an audio output the Caelus process can access.

Expand **Announcements** in the same Forecast pane to add named schedules and
enable them individually. Choose **Time**, **Sunrise**, or **Sunset** and the days of the week,
then use **What to announce** to select the current station-local time, the
configured location, today’s forecast, up to 24 hours of forecast periods, up
to six daily forecasts starting tomorrow, or the lunar phase. **Sunlight today**
speaks the daylight duration and the local sunrise and sunset times. You can
also select current metrics from one or more stations. Select **Save Forecast**
to apply your changes.
Caelus speaks the available forecast periods and skips missing or stale station
readings. The metric picker shows supported primary measurements for stations
currently receiving data. Saved selections resume when a station reports again.

Scheduled announcements play through the Caelus host’s default audio output,
even with the dashboard closed. Each announcement plays once at its scheduled
local date and time. You can move it to a later time and hear it again that day.
Saving an announcement for the current minute can play it immediately.
If Caelus is stopped, or the local time is skipped when clocks move forward,
Caelus skips that occurrence. Sunrise and sunset follow the saved station location
and time zone. Caelus skips dates when the selected solar event does not occur.
Use **None** to pause all announcements.

Select the megaphone beside **Personal weather station** to play all enabled
announcements on the host in their saved order. The button is available when at
least one saved announcement is enabled and a voice is selected.

Choose the speech language in **Settings → Appearance → Language & Region**.
When you save **System**, Caelus remembers that browser’s language and region
for scheduled speech and voice previews. Before the first Appearance save,
announcements use US English. Speech generation runs locally.

### Siri on macOS

On macOS 13 or newer, the installer registers a local handler for announcement
playback. In the Caelus app or at `http://127.0.0.1:8767` on the same Mac, open **Settings → Forecast → Announcements**
and choose **Add Shortcut**. Caelus opens the complete shortcut for macOS to
import. Approve the import if Shortcuts prompts you, then say **“Siri, get Caelus
Forecast.”** Caelus plays the currently enabled announcements on the host in
their saved order, using the same queue as the megaphone.

The installer includes a prebuilt universal companion. Maintainers can rebuild
it with `bash scripts/build_macos_shortcuts.sh` using full Xcode, and regenerate
the signed workflow with `python3 scripts/build_macos_shortcut.py`.

## Location and forecast privacy

Today’s forecast also shows same-calendar-date minimums, maximums, and averages for temperature, relative
humidity, wind speed, and daily rainfall from 1991 through the latest available
archive date. These use [Open-Meteo / ERA5 reanalysis](https://open-meteo.com/en/docs/historical-weather-api),
not station observations. Minimums and maximums are historical extrema from daily
lows/highs, with their year of occurrence (earliest year for ties); averages are
means of daily averages. Rainfall uses minimum, maximum,
and average daily totals including dry days, not rain probabilities. Dates follow the station timezone and values follow the
selected metric/imperial units. The label shows the archive year range; its
tooltip gives the exact coverage and sample count (leap days use only leap years).

Historical retrieval sends the saved coordinates and timezone to Open-Meteo,
regardless of the selected forecast provider. It runs in the background and
stores a compact 366-day summary at
`/Users/twfarley/Projects/Caelus_Weather/data/weather_climate.json` for this checkout.
The service checks hourly, refreshes as new archive dates become available
(allowing ERA5’s five-day publication delay), and retries failures after five
minutes. Same-location cached statistics remain visible during outages; changing
coordinates or timezone discards the old displayed values. Loading, unavailable,
and cached states appear in the historical row.

When **Use IP location** is enabled, Caelus sends the server's public IP address
to `ipapi.co` (with `ipwho.is` as a fallback) to obtain an approximate city,
timezone, latitude, and longitude. Astral then uses the saved coordinates
locally to calculate sunrise, sunset, and moon information; Astral does not
perform IP geolocation.

Forecast requests send the saved latitude and longitude to the selected weather
provider (MET Norway, Open-Meteo, or the US National Weather Service). Disable
IP location and enter coordinates manually if you do not want to use a public
IP-geolocation service.

## Ecowitt gateway setup

New installations start with every station disabled. Enable and save the desired
station under **Settings → Station** to begin acquisition. Updates preserve saved
station enablement settings.

Caelus supports the shared local HTTP API on **GW1100, GW1200, GW2000,
and GW3000** gateways. GW2000/GW3000 compatibility is verified with synthetic
fixtures derived from Ecowitt's protocol documentation; physical gateway testing
is still needed. See the [gateway compatibility details](docs/weather_adapters.md#ecowitt-gateway-compatibility).

1. Connect the gateway to your LAN using its supported Wi-Fi or Ethernet
   connection, pair the weather array or individual weather sensors in the
   Ecowitt interface, and verify live readings.
2. Give the gateway a stable LAN address, preferably with a DHCP reservation.
3. In Caelus, open **Settings → Station**, enter the gateway base URL
   such as `http://192.168.1.100`, and choose **Find Sensors**.
4. Review the discovered sensor inventory, choose a 60–3600 second retrieval
   interval, and choose **Save Gateway**.

Caelus calls only the gateway's read-only local HTTP endpoints. It does not
configure Ecowitt cloud upload, custom-server push, MQTT, Nodus sensors, or
switches. Disabling the gateway stops polling without deleting historical data.

The Current readings footer shows the **Last Reading** timestamp for the selected
station. For Ecowitt, **Battery Status** shows **Ok** or **Replace** for recognized
WS69/WH65-style binary flags and **Unknown** when inventory or battery status is
unavailable. Caelus refreshes sensor inventory on each poll and keeps usable
weather readings if the inventory request fails. Battery status is tracked at
runtime.

## Standalone installation

The installers ask where Caelus should be installed, defaulting to the existing
`Caelus` folder under the user's home directory. The selected location is saved
in the user's local configuration and offered again during later installations
or updates. They copy the application into that user-owned runtime folder,
create a private `.venv`, install the pinned modules in `requirements.txt`, and
preserve the runtime `data` folder during later installations or updates. The
installed desktop launcher opens Caelus in a centered, resizable pywebview window. Its
default size is 1600 × 1000 pixels and is reduced automatically when the usable
display is smaller. The installation includes Skyfield and its packaged DE421
ephemeris, so eclipse calculations do not download astronomy data while Caelus
is running.

The macOS launcher source is `scripts/macos_launcher.c`. Maintainers can rebuild
the bundled universal executable with `bash scripts/build_macos_launcher.sh` on
a Mac with Command Line Tools; installing Caelus does not require those tools.

The desktop launcher starts the local server when necessary and stops that
server when its window closes. If a healthy Caelus server is already running,
the desktop window attaches to it. On macOS and Linux, quitting also checks for
orphaned servers from the same installation owned by the current user and sends
them a termination signal. Startup also clears these orphans before opening the
dashboard, and macOS Quit runs cleanup through the native termination notification.
Servers still owned by another process and explicit
`CAELUS_GUI_URL` connections are left running.
The separate server launcher remains available for unattended and LAN use.

### macOS

With Python 3.11 or newer installed, run `install.sh` from the downloaded source
directory. For example:

```bash
chmod +x /Users/alice/Downloads/Caelus_Weather/install.sh
/Users/alice/Downloads/Caelus_Weather/install.sh
```

The installer creates `/Users/alice/Applications/Caelus.app`, following the
Gaiascapes launcher pattern. Double-click it in Finder, or drag it to the Dock.
The app points to the selected runtime; reinstalling updates that path. You can
also run `/Users/alice/Caelus/run_caelus_gui.sh` directly. The Finder app uses a
bundled native launcher for Intel and Apple Silicon, signed locally during
installation, so macOS can associate local-network permission with Caelus.
Allow Caelus in **System Settings → Privacy & Security → Local Network** when
prompted; the first gateway request may fail while the prompt is open, and the
next scheduled poll retries it. Startup failures show
an alert, with details in `/Users/alice/Caelus/data/desktop-launch.log`.

The application appears as Caelus in the macOS Dock and app switcher. The
default runtime database is `/Users/alice/Caelus/data/caelus.db`. To run only
the server, use `/Users/alice/Caelus/run_caelus.sh`.

### Linux and Raspberry Pi OS Bookworm/Trixie

The installer offers AcuRite and Oregon Scientific USB system setup and requests administrator
authorization for its libusb package and device-specific udev rule. Run it as your
normal account. macOS and Windows use their native HID drivers through bindings
included in the standard install; see the [USB setup guide](docs/acurite_usb.md).

Install the system dependencies, including eSpeak NG for announcements:

```bash
sudo apt update
sudo apt install python3 python3-venv python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 espeak-ng
```

Then install and run Caelus. For a Raspberry Pi user named `pi`:

```bash
chmod +x /home/pi/Caelus_Weather/install.sh
/home/pi/Caelus_Weather/install.sh
/home/pi/Caelus/run_caelus_gui.sh
```

On Raspberry Pi OS Trixie, the desktop launcher uses WebKitGTK software
rendering to avoid display corruption. Restart the desktop window after an
update to apply the renderer settings.

The default runtime database is `/home/pi/Caelus/data/caelus.db`. The same
commands work on x86-64 or ARM Linux with the appropriate absolute home path.
The installer creates the Caelus application-menu entry at
`/home/pi/.local/share/applications/weather.caelus.Caelus.desktop` and its hicolor
icon under `/home/pi/.local/share/icons` (or the configured `XDG_DATA_HOME`).
Select Caelus from the application menu to open its desktop window. Use `/home/pi/Caelus/run_caelus.sh` for a
headless server. A graphical GTK session using X11 or Wayland is required for
the desktop launcher.

### Windows 10/11

Install Python 3.11 or newer from python.org with the Python launcher enabled.
Open PowerShell and run the native installer:

```powershell
powershell -ExecutionPolicy Bypass -File C:\Users\Alice\Downloads\Caelus_Weather\install.ps1
C:\Users\Alice\Caelus\run_caelus_gui.cmd
```

The installer uses WinGet to install eSpeak NG if it is missing. On systems
without WinGet, install the appropriate MSI from the
[eSpeak NG releases](https://github.com/espeak-ng/espeak-ng/releases) before
running the Caelus installer.

The installer creates icon shortcuts named Caelus on the user's Desktop and in
the Start menu's Caelus folder. Both point to the selected runtime and are updated
when the installer is run again.

The desktop window uses the installed Microsoft Edge WebView2 runtime and shows
the native Caelus icon in its window and taskbar. The default runtime database
is `C:\Users\Alice\Caelus\data\caelus.db`. Use
`C:\Users\Alice\Caelus\run_caelus.cmd` for a headless server.

After starting the Caelus server on any platform, open
`http://127.0.0.1:8767` on the Caelus computer or
`http://<Caelus-computer-LAN-IP>:8767` from another device
on the same network. Caelus listens on all network interfaces by default; keep
it on a trusted private LAN and allow inbound TCP port 8767 through the host
firewall if needed.

The graphical selector accepts either the `Caelus` installation folder itself
or its parent directory. Selecting a folder named `Caelus` uses it directly;
selecting any other folder creates or reuses a `Caelus` folder beneath it.
macOS remembers the resulting absolute path in
`/Users/<name>/.config/caelus/install-location`; Linux and Raspberry Pi use
`/home/<name>/.config/caelus/install-location` unless `XDG_CONFIG_HOME` is set;
Windows uses
`C:\Users\<name>\AppData\Local\Caelus\install-location.txt`.

For unattended installation or an exact custom folder name, set
`CAELUS_INSTALL_DIR` before running `install.sh`, or pass `-InstallDir` to
`install.ps1`. An explicit location skips the dialog and becomes the remembered
location after installation succeeds. Existing `.venv` and `data` directories
in that dedicated runtime folder are reused. A headless Unix installer without
a graphical chooser uses the remembered location, or `/home/<name>/Caelus` on
Linux and Raspberry Pi when no location has been saved.

Override the desktop window geometry when needed. Omitting `CAELUS_GUI_X` and
`CAELUS_GUI_Y` lets the operating system center the window:

```bash
CAELUS_GUI_WIDTH=1400 CAELUS_GUI_HEIGHT=900 /home/pi/Caelus/run_caelus_gui.sh
```

```powershell
$env:CAELUS_GUI_WIDTH = "1400"
$env:CAELUS_GUI_HEIGHT = "900"
C:\Users\Alice\Caelus\run_caelus_gui.cmd
```

Override the application port when needed:

```bash
CAELUS_HTTP_PORT=8877 /home/pi/Caelus/run_caelus.sh
```

```powershell
$env:CAELUS_HTTP_PORT = "8877"
C:\Users\Alice\Caelus\run_caelus.cmd
```

To restrict Caelus to the local computer again, set `CAELUS_HTTP_HOST` to
`127.0.0.1` before starting it:

```bash
CAELUS_HTTP_HOST=127.0.0.1 /home/pi/Caelus/run_caelus.sh
```

```powershell
$env:CAELUS_HTTP_HOST = "127.0.0.1"
C:\Users\Alice\Caelus\run_caelus.cmd
```

## Source development

To run directly from a source checkout, open a terminal in your local clone of
[Caelus_Weather](https://github.com/mot-yelraf/Caelus_Weather) and run:

```bash
python3 -m pip install -r requirements.txt
python3 Caelus.py
```

Dependency updates must continue to install and pass CI on Python 3.11 and
3.13. CI checks the installed dependency graph with `pip check` and audits
runtime dependencies on both versions. Keep both quality-and-tests checks
required in GitHub branch protection before merging dependency updates.

Pillow 13.0.0 supplies the image-processing security fixes and requires Python
3.11 or newer. The old Python 3.10 compatibility ceilings for Pillow and
Starlette have been removed from Dependabot. Existing Python 3.10 installations
must upgrade Python before updating Caelus. Stop Caelus, rename its installed
virtual environment directory (`/Users/<name>/Caelus/.venv` on macOS,
`/home/<name>/Caelus/.venv` on Linux or Raspberry Pi, or
`C:\Users\<name>\Caelus\.venv` on Windows) to `.venv-python310-backup`, then rerun the installer with
Python 3.11 or newer to create a fresh environment. Preserve the installed
`data/` directory; it contains settings and historical readings.

Dependabot groups Python minor and patch version updates into one weekly PR;
major version updates remain separate for review. New update PRs are expected
while version updates are enabled, even after existing PRs have been resolved.

## License

Copyright (c) 2026 T.W. Farley, dba Peace Hill Studios.

Caelus is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License, version 3 only (SPDX: `GPL-3.0-only`).
See [LICENSE](LICENSE) for the full terms.

Caelus is distributed without any warranty, including the implied warranties
of merchantability or fitness for a particular purpose. See the GNU General
Public License for details.

Third-party dependencies, data, and weather artwork retain their own licenses
and notices; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Attribution

- System Architecture: TW Farley
- Implementation and Coding: TW Farley and ChatGPT/Codex
