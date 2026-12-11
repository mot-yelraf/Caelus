![Caelus dashboard showing the station status dot, expand control, and tile arrangement shortcut above the first row of sensor metrics](screenshots/dashboard-overview.png)

# Caelus User Guide

Caelus is a local weather dashboard and history service for Ecowitt LAN gateways, AcuRite PC Connect USB consoles, Oregon Scientific WMR100-family USB consoles, and Davis Vantage Vue consoles with local dataloggers. It combines current station readings, forecasts, 24-hour metric cards, longer-range graphs, a regional Windy radar map, and observer-local Sun and Moon information in one browser view.

This guide is for day-to-day users. You do not need to understand Python, FastAPI, or SQLite to operate Caelus.

The dashboard overview screenshot was refreshed on December 11, 2026, using a simulated Ecowitt station. The full-dashboard screenshot was captured on October 19, 2026. Other dashboard screenshots were updated on September 30, 2026. The desktop and mobile Settings screenshots were refreshed on December 8, 2026. The Ecowitt, AcuRite, Oregon Scientific, and Davis connection detail screenshots were updated on November 19, 2026. Enter your own coordinates and gateway address during setup. Your location, readings, gateway model, forecast, lunar view, and available metrics will differ.

## Open Caelus

Caelus requires Python 3.11 or newer. If upgrading from Python 3.10, install a supported Python version and follow the [environment-upgrade steps in the README](../README.md#source-development) before updating Caelus.

Start Caelus with the launcher created by the installer, then open one of these addresses:

- On the Caelus computer: `http://127.0.0.1:8767`
- From another device on the same trusted network: `http://<Caelus-computer-LAN-IP>:8767`

The usual installed launchers are `/Users/<name>/Caelus/run_caelus.sh` on macOS, `/home/<name>/Caelus/run_caelus.sh` on Linux or Raspberry Pi, and `C:\Users\<name>\Caelus\run_caelus.cmd` on Windows.

The top of the dashboard shows the station name, the time of the last stored observation, and station status. **Station reporting** means Caelus is receiving usable observations. **Station offline** means the selected station is unavailable, disabled, or no longer reporting fresh observations.

## Station selection

The station selector lists **Ecowitt**, **AcuRite**, **Oregon Scientific**, and **Davis Vantage Vue**. Enable a station in **Settings → Station** to select it. Each station has separate current readings, graphs, and exports. If you disable the station you are viewing, its saved readings stay visible until you choose another station.
Connections may run simultaneously. Location, forecast, appearance, and
retention settings are shared. Each browser tab keeps its station in the URL.

**Settings > Station** contains independently expandable connection sections.
Select a station heading to expand or collapse its controls; sections start
collapsed, and several can remain open at the same time. Each section has its own
enable control, history interval, and Save button. Connection status appears in
the right column of each heading, even when its controls are collapsed. AcuRite
connects by USB to the same Raspberry Pi, Linux PC, Mac, or Windows PC running
Caelus; see the
[AcuRite setup and validation guide](acurite_usb.md).
For Oregon Scientific models, see the [WMR100-family setup guide](wmr100_usb.md).

## Quick Station Setup

### Location settings

Start with **Settings > Location** so forecasts, Sun and Moon calculations, and
station dates use the right place and timezone.

![Location settings with name and timezone above IP location, coordinates, and altitude](screenshots/settings-location.png)

1. Enter **Location name** and an IANA **Timezone**, such as `America/Denver`.
2. Choose **Disabled** under **IP location** to enter **Latitude** and
   **Longitude** manually. To detect an approximate location instead, select
   **Detect & fill from IP**, then review the name, timezone, and coordinates.
   Detection sends the server's public IP to `ipapi.co` or `ipwho.is`.
3. Enter **Altitude** above sea level if known, using the displayed feet or
   metres. Leave it blank if unknown.
4. Select **Save Location**.

Then open **Settings > Station** and expand the connection you want to configure.
You can enable several stations; their readings and histories stay separate.
The right side of each station heading shows its connection status, even when
its controls are collapsed.

![Station settings with all four connection sections collapsed and status in each title row](screenshots/settings-station.png)

### Ecowitt gateway

Caelus supports GW1100, GW1200, GW2000, and GW3000 primary weather readings.
See the [gateway compatibility details](weather_adapters.md#ecowitt-gateway-compatibility)
for measurement coverage and validation status.

1. Connect the gateway to your LAN using its supported Wi-Fi or Ethernet
   connection. Pair the weather array or individual weather sensors using
   Ecowitt's interface, and confirm live readings there first.
2. Give the gateway a stable LAN address, preferably with a DHCP reservation.
3. Expand **Ecowitt gateway** in Station settings and select **Enabled**.
4. Enter the gateway's HTTP base URL, such as `http://192.168.1.100`.
5. Select **Find Sensors** to review the gateway model and paired inventory.
6. Set **History interval** from 60 to 3600 seconds, then select **Save Gateway**.

### AcuRite USB console

1. Connect a supported AcuRite PC Connect console by USB to the computer running Caelus, and confirm
   the console receives its outdoor array.
2. Complete the platform-specific USB setup described in the
   [AcuRite USB guide](acurite_usb.md). Standard installers include the Python
   USB libraries; Linux additionally offers administrator-authorized device access.
3. Expand **AcuRite USB console**, choose **Console model**, and follow its mode-4
   instructions. For 01025, 01035, 01036, 01525, and 02032 families, select USB or
   PC Connect mode **4** on the console. The 01536-RX uses mode 4 automatically.
   Then select **Enabled**.
4. Leave **USB SN (optional)** blank when one matching console is connected.
   Use an actual serial descriptor to select among multiple matching consoles.
5. Set **History interval** from 60 to 3600 seconds, then select **Save AcuRite**.
6. Check the connection status. Allow a USB sampling cycle and a history interval
   for the first saved observation, then choose **AcuRite** in the station selector above current
   readings on the dashboard.

### Davis Vantage Vue with USB datalogger

1. Confirm that a compatible USB datalogger is installed in the legacy Vue
   console, then connect it to the computer running Caelus. Rerun Caelus's normal
   installer after upgrading so the serial communication dependency is installed.
   Close WeatherLink, WeeWX, and other software reading the same console.
2. Find the datalogger's **virtual serial port**: for example, `/dev/ttyUSB0` on
   Raspberry Pi OS/Linux, `/dev/cu.usbserial-123` on macOS, or `COM3` in Windows
   Device Manager. Use the actual port assigned to your logger. On Linux, prefer
   its full `/dev/serial/by-id/` device path when available, since numbered ports
   can change after reconnecting.
3. If the USB logger does not expose a serial port, it may be in Davis's
   direct-USB mode. Follow [Davis's WeatherLink setup guide](https://www.weatherlink.com/static/software/weatherlink_software_getting_started_guide_pc_2018_11_28.pdf)
   to use **CP210X to Serial Converter** from the WeatherLink program group and
   restore COM-port emulation. Install the manufacturer's virtual-serial driver
   if required. Caelus does not switch logger modes or replace OS drivers.
4. Open **Settings > Station > Davis Vantage Vue**. Enter **Datalogger serial
   port**, set **Baud rate** to match the console (normally **19200**), and select
   **Enabled**. Set **History interval** from 60 to 3600 seconds, then select
   **Save Davis Vantage Vue**.
5. Configure one enabled Vue outdoor sensor array (ISS) on the console and confirm
   it receives live weather. Leave the console's setup and number-entry screens.
   Under Caelus's **Location** settings, match **Timezone** to the console so daily
   rainfall resets agree. Caelus reads the console's rain-collector size automatically.
6. Check the connection status and choose **Davis Vantage Vue** in the station
   selector. Allow two live samples to confirm advancing radio reception, then
   a history interval for the first saved outdoor observation. A connected
   datalogger can still be waiting for fresh outdoor readings.

On Linux, the account running Caelus needs access to the serial device. The
installer's AcuRite/Oregon USB permission setup does not grant Davis serial-port
access. Use your distribution's normal serial-device permissions; keep Caelus
running under your regular account.

Vue support has been checked with protocol fixtures and simulated serial
sessions; physical console/logger/platform validation remains outstanding.
See the [Davis Vue guide](davis_vue.md) for measurements, limitations, serial
dataloggers, and hardware validation.

To stop collecting from any connection, clear its **Enabled** checkbox and
select that section's Save button. Its existing history remains available.

## Settings

Select the **Settings gear** to the right of the Caelus title. Settings opens on **Appearance**, the first item in the menu. The menu lists **Appearance**, **Data**, **Forecast**, **Location**, and **Station** in that order. The dialog header shows the Caelus version. Each pane saves independently. A save in one pane does not submit unsaved edits from another pane.

The dialog supports mouse, touch, and keyboard navigation. Closing without saving restores an unsaved theme preview. Saved settings refresh the dashboard automatically while keeping the current pane open and preserving unsaved edits in other panes. Action and warning messages appear as toasts at the top center of the dialog and disappear after five seconds.

### Station

The station connection headings independently expand
or collapse their controls. Use a mouse or touch, or focus a heading and press
Enter or Space. Sections start collapsed. Scroll within the pane to reach lower controls.
Expanding a section does not
enable collection; changes take effect when you select that section's Save button.

#### Ecowitt gateway controls

![Ecowitt gateway controls with title status and vertically aligned history interval, version, and sensor inventory](screenshots/settings-station-ecowitt.png)

- **Enabled** starts or stops Ecowitt collection when saved.
- **Gateway base URL** is the local HTTP base address, without a path, query,
  embedded credentials, or fragment. The screenshot uses the example address
  `http://192.0.2.1`; enter your gateway's actual LAN address.
- **History interval** accepts 60 to 3600 seconds for this station's polling
  and saved observations.
- **Find Sensors** queries the gateway and displays its model and paired inventory.
- **Save Gateway** validates and saves an enabled connection, then attempts its
  first observation. You can save directly; Find Sensors lets you review the
  discovery first. A disabled connection can be saved without contacting the gateway.

Caelus reads Ecowitt's LAN endpoints. Pair sensors and configure the gateway
through Ecowitt's own interface. Caelus does not configure cloud upload,
custom-server push, MQTT, irrigation, or switches.

#### AcuRite USB controls

![AcuRite controls in a four-column row with connection status in the title](screenshots/settings-station-acurite.png)

- **Enabled** starts or stops AcuRite collection when saved.
- **Console model** selects the supported console family and displays its USB
  mode instructions. Set mode 4 on the console for families with a mode menu,
  and recheck it after a console power loss.
- **USB SN (optional)** selects a particular console. Leave it blank
  for automatic selection when only one matching device is connected.
- **History interval** accepts 60 to 3600 seconds for saved observations. Outdoor
  USB reports are sampled every 18 seconds independently of this interval.
- **Save AcuRite** saves only this connection's settings. The status line reports
  whether collection is disabled, waiting for a connection or outdoor sensors,
  receiving fresh observations, or encountering an access/decoding problem.

The console must be attached to the
computer running Caelus. Console pressure is displayed as **Absolute pressure**.
**Recorded rain today** counts recorded intervals and can have gaps before the
first baseline or during outages. Live indoor humidity and wind gusts are
unavailable. See the [USB setup and console validation guide](acurite_usb.md)
for platform permissions, decoding limits, and report capture.

#### Oregon Scientific USB controls

![Oregon Scientific controls with model, optional USB serial number, history interval, and Enabled](screenshots/settings-station-oregon.png)

Read the control row from left to right:

1. **Console model** records your WMR100-family console. Choose its actual model;
   WMRS200 is supported, but WMR200, WMR300, and WMR89 use different protocols.
2. **USB SN (optional)** selects a specific console. Leave it blank when only
   one compatible console is connected.
3. **History interval** accepts 60 to 3600 seconds for saved observations;
   live USB sampling runs independently.
4. **Enabled** starts or stops collection when saved.
5. **Save Oregon Scientific** applies this connection's settings.
6. **Title status** reports whether the connection is disabled, waiting for
   observations, receiving fresh data, or encountering an error. It remains
   visible when the section is collapsed.

Connect the console to the computer running Caelus and close other software
reading it. Set **Altitude** in Location settings for estimated barometric
pressure; a blank altitude leaves pressure absolute. **Recorded rain today**
counts observed increments and can have gaps during outages. See the
[Oregon Scientific setup and validation guide](wmr100_usb.md) for USB access,
measurements, and physical-validation limits.

#### Davis Vantage Vue controls

![Davis controls with datalogger serial port, baud rate, history interval, and Enabled](screenshots/settings-station-davis.png)

Read the control row from left to right:

1. **Datalogger serial port** identifies the local port for your USB
   virtual-serial or serial datalogger. It is required when enabling collection.
   The screenshot uses `/dev/test-vue`; replace it with your actual device path.
2. **Baud rate** must match the console; the default is **19200**. The screenshot
   shows **9600** as a saved example, not a required setting.
3. **History interval** accepts 60 to 3600 seconds for saved observations.
   Live sampling runs independently of this interval.
4. **Enabled** starts or stops Vue collection when saved.
5. **Save Davis Vantage Vue** applies only this connection's settings.
6. **Title status** shows connection and device-access errors or fresh-observation
   status, even when the section is collapsed.

The Vue supplies indoor/outdoor temperature and humidity, wind speed/direction,
the console's 10-minute wind gust, relative and absolute pressure, rain rate,
and daily, monthly, yearly, and storm rain. **Rain today** is the console's daily
total. Its units follow the configured collector size; Caelus does not change
console calibration, clock, pairing, or archive settings. Outdoor fields expire
after 120 seconds without radio reception progress, even if the console still
answers. Indoor readings and pressure can remain available during an RF outage.

Connections can run at the same time. Saving one does not submit unsaved
changes in another. A failed fetch does not erase the station's last stored
observation; check its status and observation time for freshness. Each station's
current readings, graphs, and downloads follow the dashboard's station selector.

### Forecast

![Forecast source settings](screenshots/settings-forecast.png)

Choose one provider, then select **Save Forecast**:

- **MET Norway**: global location forecast.
- **Open-Meteo**: global best-match weather models.
- **US · NWS**: National Weather Service data for US locations only.

Forecast requests send the saved latitude and longitude to the selected provider. All provider responses are normalized into the same dashboard layout.

### Appearance

Expand an Appearance section to change its settings.

- **Language & Region** uses US English or follows the browser’s language and region.
- **Map** sets the Windy embed URL. Use `https://embed.windy.com/embed2.html`.
  Caelus adds the saved station coordinates and marker to the displayed map.
- **Metric Display** lists enabled stations and shows the selected station’s
  metrics with valid readings in the last 24 hours. Drag a metric’s handle onto
  another tile, or focus the handle and use the arrow keys. **Save Appearance**
  saves the order for that station. The dashboard shows the first four available
  tiles in that order before you expand the grid. Use **All metrics** to set the
  starting graph or gauge view for the displayed list, or set each metric
  individually. **Metric Tile Style** sets the finish for the selected station.
  Each station saves its own tile order, tile finish, and graph or gauge choices.
- **Metrics** switches between Imperial (`°F`, mph, inHg, inches) and Metric (`°C`, km/h, hPa, millimetres).
- **Theme** previews Mountain Garden, Sunny Beach, Forest River, Desert Bloom, or a custom image theme as soon as you select it.

Select **Save Appearance** to apply your changes. Caelus stores weather history
in its original units regardless of the display settings.

![Metric Display settings with an enabled station selected, bulk display and tile style selectors, and four-way handles for reordering metric tiles](screenshots/settings-appearance-metric-display.png)

#### Create a Custom Theme

Select **Custom Theme** at the bottom of the expanded Theme section to open the creator.

![Expanded Theme section showing the Custom Theme button](screenshots/settings-appearance-custom-themes.png)

![Create Custom Theme dialog showing the My Garden collection, a Greenhouse image preview, and the Pale Sage palette](screenshots/custom-theme-dialog.png)

1. Enter a collection name, such as **My Garden**.
2. Choose an image, give it a display name, and select a palette. The palette controls the preview accents and is limited to Caelus's tested, readable choices.
3. Select **Add Image** to add more image choices to the same collection. A collection can contain one to five images, and each image can use a different palette.
4. Select **Create Theme**. Caelus validates and processes every image, then adds the collection to **Appearance > Theme**.
5. Select one of the new image cards and choose **Save Appearance** to make it the active dashboard theme.

Custom Theme image requirements:

- WebP, JPEG, or PNG format.
- Static images only; animated images are rejected.
- At least 320 x 180 pixels and no more than 20 million pixels.
- No more than 5 MB per image.
- A 16:9 image at 1920 x 1080 is recommended. Other aspect ratios are center-cropped.
- Theme and image names are required and may contain up to 60 characters.
- Every image must use one of the eight supplied palettes: Pale Sage, Pale Earth, Pale Water, Pale Sky, Pale Blossom, Pale Fruit, Warm Neutral, or Cool Neutral.

Caelus converts accepted images to 1920 x 1080 WebP files and creates 480 x 270 WebP thumbnails. On a standard installation, the manifest is stored at `/Users/<name>/Caelus/data/theme_settings/themes.json` on macOS, `/home/<name>/Caelus/data/theme_settings/themes.json` on Linux or Raspberry Pi, or `C:\Users\<name>\Caelus\data\theme_settings\themes.json` on Windows. Processed images are stored beside it under the absolute `data/theme_assets` path for that installation. Back up the entire installed `data` directory to preserve custom themes with settings and history.

Select **Delete** beside a collection to remove that collection and its generated images. If the deleted collection is active, Caelus immediately falls back to Mountain Garden and saves that fallback. Deletion cannot be undone except by restoring a backup or recreating the theme.

### Data

- **Retention** accepts 30 to 366 elapsed days. Successful gateway polls prune readings older than this window.
- **Download Data** contains **Download CSV** and **Download JSON** buttons. Select a format to download observations in the saved retention window. CSV is intended for spreadsheets; JSON provides a machine-readable object structure. There is no default-format selector.

Select **Save Data** to apply changes to retention. Download buttons start an export immediately using the saved retention window.

Enable **Auto-archive readings** before saving to preserve readings past the active retention window. Caelus stages each day locally at midnight. At midnight ending Sunday, it rolls up the previous Monday–Sunday files into one SQLite file and deletes the daily files once the weekly file is verified. Each weekly file contains full-resolution readings from all stations, with each station identified separately. Copy the completed weekly files from the folder shown in Data to external storage. Caelus retains daily files and unarchived active readings when a rollover fails. See the [archive setup and backup instructions](../README.md#weekly-observation-archives).

In **Weekly Archive Destination**, choose **Local only**, **Synced folder**, or **SFTP**. For a synced folder, use **Choose Folder** in the local dashboard to select or create a folder managed by your cloud storage app. From a remote dashboard, enter the folder's absolute path on the Caelus host. For SFTP, enter the destination URL with the account, host, and absolute folder path. Select **Save Data** to apply the choice. The Data pane reports copy status, and your cloud storage app reports upload progress. See the [weekly archive destination setup](../README.md#weekly-archive-destinations).

## Dashboard Overview

On a wide screen, the first row contains **Current readings**, **Today’s forecast**, and **Sunlight today**. The next row places the **Windy** map on the left and **Lunar Calendar** on the right in equal-width tiles. Together they span the same width as the four-column **24-hour sensor metrics** rows below. Narrow screens stack the tiles vertically.

Exports are available under **Settings > Data > Download Data**.

The overview at the start of this guide shows the sensor metrics collapsed to their first row. [View the full dashboard](screenshots/dashboard-full.png).

### Current Readings

The **Current readings** card shows the latest outdoor temperature and a compact summary of outdoor humidity, relative pressure, wind, gust, rain today, UV, and solar radiation. A dash means a required reading is unavailable or the conditions are outside a derived metric’s applicable range.

Below the outdoor temperature:

- **Feels Like** estimates how the air feels using temperature, relative humidity, and wind, assuming shade. It can be cooler or warmer than the measured temperature.
- **Wind Chill** estimates the cooling effect of wind in cold weather. It is shown only at temperatures of 50°F (10°C) or below with wind above 3 mph (about 4.8 km/h); otherwise it shows a dash.

Both values are calculated locally and saved with each new station observation.

Values are displayed in the unit system selected under **Settings > Appearance > Metrics**. Caelus stores readings in their original units.

### Today’s Forecast

The **Forecast from Now thru Midnight** summary shows the temperature, humidity, and wind ranges and the chance of precipitation for the rest of the day. The compact card also shows the current forecast condition, historical comparisons, a forecast synopsis when available, up to 24 hourly samples, and six future daily summaries. Use the arrow at the right of the hourly row to page through later hours.

Hourly forecast samples include **FL** (Feels Like) and **WC** (Wind Chill), calculated from the provider’s predicted conditions. Daily cards show their minimum–maximum ranges; Wind Chill ranges include only periods where the calculation applies. A legend above the hourly row explains the abbreviations.

Each daily card also shows the date, weather glyph, minimum–maximum temperature, minimum–maximum relative humidity (RH), precipitation chance, and minimum–maximum wind speed. Temperature and wind use your selected units. A dash means required forecast data is missing or the calculation does not apply. On mobile, the six cards wrap into two rows.

The provider label identifies the active forecast source. When a provider is temporarily unavailable, Caelus preserves and labels the last good cached forecast rather than replacing it with an empty result.

### Sunlight and Seasonal Information

The **Sunlight today** card uses the saved coordinates and timezone. Sunrise, solar noon, sunset, daylight duration, and the daylight track come from the same local-date calculation. It also shows the next seasonal event and locally visible eclipse information when the astronomy data package is available.

If eclipse calculations are unavailable, rerun the Caelus installer so the packaged astronomy data is installed in the Caelus runtime.

### Regional Radar

The Windy map is centered on the saved station coordinates and starts with its interaction guard enabled so normal page scrolling is not captured accidentally.

1. Select **Click to interact with map** before panning, zooming, or opening a Windy forecast.
2. Move the pointer away from the map or press Escape to restore the scroll guard.
3. Select **Reload** above the map to return to the station-centered view and close any open Windy forecast panel.

Windy is a separate cross-origin service. Caelus cannot directly operate the controls inside its forecast panel.

### Lunar Calendar

The **Lunar Calendar** tile sits to the right of the Windy map on wide screens. The live Moon appears above two groups showing the four previous and four upcoming phases. The live disk is calculated for the saved observer location: illumination, lunar age, altitude, bright-limb direction, and lunar-surface rotation reflect the local sky instead of a fixed phase icon. Choose **Local** for that observer-local view or **Ref** for a conventional upright phase diagram. The Sun and Moon rows share a sunrise-to-next-sunrise scale, placing sunset, moonrise, and moonset in chronological context.

![Windy map on the left and Lunar Calendar on the right](screenshots/dashboard-map-moon.png)

### 24-Hour Sensor Metrics

The **24-hour sensor metrics** heading shows the active station’s name. Its
controls run from left to right:

- **Triangle**. Expand to show every metric with valid data for the station from
  the past 24 hours. Collapse to show only the top row, which holds four tiles
  on a wide screen and one on a phone. Caelus remembers the choice for each
  station in your browser. The triangle appears when there is more than one row.
- **Status dot**. Green means the station is online. Red means it is offline or
  standing by. Hover over the dot to read its status.
- **Four-arrow button**. To the right of the heading, this opens
  **Settings → Appearance → Metric Display** for the active station. Drag the
  reorder handles or use the arrow keys, then select **Save Appearance**.

Each card includes the current value and the minimum, average, and maximum calculated from the complete 24-hour window. Minimum and maximum timestamps use the configured local timezone.

**Outdoor VPD** (vapor pressure deficit) is calculated from outdoor temperature
and relative humidity recorded together. It uses the Sensorius saturation-pressure
formula: `VPD = 0.61078 × 10^(7.5 × T / (237.3 + T)) × (1 − RH/100)`,
where `T` is in °C. Values remain in kPa with either display unit system. Missing
or invalid inputs are skipped. The card supports both history graphs and a gauge,
and appears in Metric Display settings when the station has paired readings in
the last 24 hours. It is also listed in the full-screen graph selector.
Its Sensorius color boundaries are 0.4, 0.8, 1.2, and 1.6 kPa; the gauge spans
0–5 kPa. Calculated readings above 5 kPa remain available in history graphs and
statistics, while the gauge needle stops at its upper limit.

A card can display:

- **24Hr Graph**: stored readings for the last 24 hours.
- **6Hr Graph**: stored readings for the last six hours.
- **Gauge**: the current value on that metric’s display scale.

Gauges and graph backgrounds share fixed color zones. Temperature and dew point
use blue, green, yellow, and red bands; relative humidity uses dry-to-wet bands.
Pressure uses light blue, while rain keeps its graduated blue bands. Thresholds
convert with the selected units. Graph traces and dashed averages are white.

Select a metric card to cycle its current view. To set the starting style, use **Settings > Appearance > Metric Display**.

![Four-column sensor metric row](screenshots/dashboard-metrics.png)

## Caelus Graphum

Select the **Graph glyph** to the left of the Caelus title to open the full-screen history graph.

![Full-screen weather history graph](screenshots/history-graph.png)

Horizontal grid lines appear when a single metric is graphed. With multiple metrics, those horizontal lines are omitted. Every station-local day boundary has a vertical line and a date tick in `ddmmm` format, such as `09Sep`.

A single metric uses its color-zone background and a white trace. Multiple
metrics retain distinct line colors on a shared neutral background.

Choose a preset from 1 hour to 1 year, or use **Custom dates** for a window of up to 366 days. Graphum combines active readings and weekly archives for the selected station and shows overlapping samples once. Longer windows show daily extremes, circular mean wind direction, and daily sums for interval rain. Select up to four metrics. Each metric has its own scale.

The available list contains only metric types Caelus knows how to normalize; a selected metric can still have gaps when the gateway did not report it. Close the graph with the **X** button or Escape.

## Mobile Operation

**Mobile access is available only while your phone is connected to the same local area network (LAN) as the Caelus host. Cellular data or Wi-Fi on another network will not provide access. Adding Caelus to the Home Screen does not make it available remotely or offline.**

Connect the phone to that LAN's Wi-Fi, then open Caelus in its browser or from the Home Screen icon. Leave Caelus running on the host. Use the host's network address, such as `http://samhain.local:8767`; `127.0.0.1` on the phone refers to the phone itself.

<table class="mobile-screenshots">
  <tr><th>Mobile dashboard</th><th>Mobile settings</th></tr>
  <tr>
    <td><img src="screenshots/caelus-iphone.png" alt="Caelus dashboard on iPhone" width="200"></td>
    <td><img src="screenshots/caelus-iphone-nav.png" alt="Caelus mobile Settings with Appearance selected in the horizontal menu" width="200"></td>
  </tr>
</table>

### Dashboard and Refresh

- **Scroll vertically** to move through current readings, forecasts, sunlight, the map, the lunar calendar, and sensor metrics. The dashboard stacks its cards to fit a narrow screen.
- **Tap the Caelus icon or title** to reload the dashboard. Use this to pick up a location, forecast source, or other setting changed on another device, without closing or restarting the web app. Readings also refresh automatically while the dashboard is active.
- **Tap the Graph glyph** to the left of the title to open Caelus Graphum. Choose a time range and up to four metrics; tap **X** to return to the dashboard.
- **Tap a sensor card** to cycle its graph or gauge view. Use the triangle to the left of the station status dot to switch between the top row and all metrics.
- **Tap Click to interact with map** before panning or zooming Windy. Use **Reload** above the map to return to the station-centered view.

### Mobile Settings

1. Tap the **Settings gear** to the right of the title. Settings opens on **Appearance**, with the Caelus version shown at the top.
2. Swipe the **menu row horizontally** to see all five options. Tap a menu choice to open its pane.
3. Scroll **within the pane** to reach its fields and controls. Edit the values, then tap that pane's **Save** button. Each pane saves independently; Station uses **Find Sensors**, then **Save Gateway**.
4. Look for the confirmation or warning toast at the top center of the dialog. Messages disappear after five seconds. A successful save refreshes the dashboard and keeps the current pane open.
5. Tap the **X** at the top right to close Settings. Closing does not save pending edits, and an unsaved theme preview returns to the saved theme.

Settings belong to the Caelus host and are shared by its connected devices. After saving on the Mac or another phone, tap the **Caelus icon or title on each already-open dashboard** to display those changes there. Use this refresh control in the Home Screen web app rather than relying on a browser pull-down gesture.

## Routine Operation

- Leave Caelus running on the host computer so scheduled polling and retention continue.
- Give the gateway and Caelus computer stable LAN addresses when possible.
- Check the station-status label and last-observation time before relying on a reading.
- Treat forecast data as guidance; it is supplied by the selected external provider, not by the Ecowitt gateway.
- Back up the installed `data` directory if the local history matters. Typical paths are `/Users/<name>/Caelus/data` on macOS, `/home/<name>/Caelus/data` on Linux or Raspberry Pi, and `C:\Users\<name>\Caelus\data` on Windows.

## Troubleshooting

### The Dashboard Does Not Open

Confirm that the Caelus launcher is still running and open `http://127.0.0.1:8767` on the host. From another device, use the Caelus computer’s LAN address and confirm that both devices are on the same trusted network. A host firewall may need to allow inbound TCP port 8767.

If Caelus was installed elsewhere, use the absolute launcher path for that installation rather than a relative command.

### The Station Is Standing By or the Observation Is Old

1. Confirm that the Ecowitt gateway is powered and shows sensor data in its own interface.
2. Confirm that the gateway and Caelus computer are on the same LAN.
3. Open **Settings > Station** and verify the gateway’s current base URL.
4. Select **Find Sensors** and review the reported model and inventory.
5. Select **Save Gateway** after a successful discovery.

If the gateway received a new DHCP address, update the URL and create a DHCP reservation to prevent another change.

### The Davis USB Logger Does Not Connect

1. Confirm that the datalogger appears as a serial port on the Caelus computer.
   If it does not, check its cable, virtual-serial driver, and COM-port emulation
   mode using the [Davis USB setup steps](#davis-vantage-vue-with-usb-datalogger).
2. Verify **Datalogger serial port** and **Baud rate** in **Settings > Station >
   Davis Vantage Vue**. Reconnecting USB can change a numbered port name.
3. Close other console readers and confirm your Caelus account can access the
   serial port. Leave the console's setup screens, then save the connection again.
4. If connected but waiting for outdoor readings, confirm the Vue receives its
   outdoor array and has one enabled Vue ISS transmitter. Allow two samples for
   radio reception progress and a history interval for a saved outdoor reading.

The last stored reading remains visible during an outage; check station status
and observation time. For an installation at `/home/pi/Caelus`, Davis history is
kept separately in `/home/pi/Caelus/data/davis.db`. Substitute your actual absolute
installation path when locating files.

### Forecast, Sun, Moon, or Map Information Is Wrong

Open **Settings > Location** and verify the latitude, longitude, and timezone together. Then verify that the chosen forecast provider supports the location. The US National Weather Service option is limited to US coordinates.

### A Metric Is Missing

Caelus displays a metric only after the gateway supplies a valid value and Caelus stores it. Expand the metric section, confirm the sensor reports that measurement in the Ecowitt interface, and allow at least one successful poll. Malformed or unavailable gateway fields are skipped without stopping the poller.

### Health Check

Open `http://127.0.0.1:8767/healthz` on the Caelus computer. A healthy running poller returns HTTP 200 with `{"status":"ok"}`. A stopped, failed, or cancelled poller returns HTTP 503 with a diagnostic detail.

## Privacy and Network Safety

Caelus is intended for a trusted private LAN and does not provide its own login screen. Do not expose port 8767 directly to the public internet.

External requests can disclose:

- The server’s public IP address to the location provider when IP location is used.
- Saved latitude and longitude to the selected forecast provider.
- Saved latitude and longitude to the embedded Windy map.

Use manual coordinates and disable IP location if you do not want to use public IP-geolocation services.
