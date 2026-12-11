const {region: displayRegion, messages: displayMessages, translateWeather} = JSON.parse(
  document.getElementById("displayLocale")?.textContent || '{"region":"en-US","messages":{}}'
);
function t(message, values = {}) {
  const translated = Object.hasOwn(displayMessages, message) ? displayMessages[message] : message;
  return String(translated ?? "").replace(/\{(\w+)\}/g, (placeholder, key) => (
    Object.hasOwn(values, key) ? String(values[key]) : placeholder
  ));
}

function displayNumber(value, options) {
  return typeof value === "number" ? value.toLocaleString(displayRegion, options) : value;
}

function displayDate(value, fallback, options) {
  const date = new Date(value);
  return displayRegion === "en-US" || !value || !Number.isFinite(date.getTime())
    ? fallback : new Intl.DateTimeFormat(displayRegion, {...options, calendar: "gregory"}).format(date);
}

function displayClock(value, fallback) {
  return displayDate(`2000-01-01T${value}:00Z`, fallback, {
    timeZone: "UTC", hour: "numeric", minute: "2-digit",
  });
}

(function () {
  const dialog = document.getElementById("settingsDialog");
  const form = document.getElementById("settingsForm");
  if (!dialog || !form) return;

  const body = document.body;
  const stationKey = body.dataset.stationKey || "";
  function stationUrl(path, key = stationKey) {
    if (!key) return path;
    return `${path}${path.includes("?") ? "&" : "?"}station=${encodeURIComponent(key)}`;
  }
  const stationPicker = document.querySelector("[data-station-picker]");
  stationPicker?.addEventListener("change", () => {
    const selected = stationPicker.selectedOptions[0];
    if (!selected || selected.disabled) return;
    const url = new URL(window.location.href);
    url.searchParams.set("station", selected.value);
    window.location.assign(url);
  });

  document.querySelector("[data-refresh-dashboard]")?.addEventListener("click", (event) => {
    event.preventDefault();
    window.location.reload();
  });

  const brandTitle = document.querySelector("[data-brand-title]");
  if (brandTitle) {
    const title = brandTitle.querySelector("strong");
    const hint = document.getElementById("brandHint");
    const resetHint = () => brandTitle.removeAttribute("data-hint-dismissed");
    brandTitle.addEventListener("pointerenter", resetHint);
    title.addEventListener("focus", resetHint);
    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || getComputedStyle(hint).visibility !== "visible") return;
      if (hint.contains(document.activeElement)) title.focus();
      brandTitle.setAttribute("data-hint-dismissed", "");
    });
  }

  const themeInputs = () => Array.from(form.querySelectorAll('input[name="theme"]'));
  const tabs = Array.from(dialog.querySelectorAll("[data-settings-pane]"));
  const panes = Array.from(dialog.querySelectorAll("[data-pane]"));
  const settingsStatus = form.querySelector("[data-settings-status]");
  const toastTimers = new WeakMap();
  const paneSavedMessages = {
    location: "Location saved.", forecast: "Forecast saved.", appearance: "Appearance saved.",
    data: "Data saved.",
  };

  function showToast(target, message, isError = false) {
    if (!target) return;
    window.clearTimeout(toastTimers.get(target));
    target.classList.toggle("is-error", isError);
    target.textContent = message;
    toastTimers.set(target, window.setTimeout(() => {
      target.textContent = "";
    }, 5000));
  }

  function refreshSavedSettings(pane) {
    // Preserve drafts in other panes while re-rendering all server-derived views.
    const controls = Array.from(form.querySelectorAll("input, select, textarea"))
      .filter((control) => control.name && control.name !== "csrf_token" && control.type !== "file")
      .map((control) => ({name: control.name, value: control.value, checked: control.checked}));
    const disclosures = Array.from(form.querySelectorAll("details:not([data-announcement-disclosure], [data-announcement-station])"), (section) => section.open);
    try {
      sessionStorage.setItem("caelus-settings-return", JSON.stringify({
        pane, controls, disclosures, metricStation: metricDisplayStation.value,
      }));
    } catch (_error) {
      showToast(settingsStatus, t("Settings saved. Close Settings to refresh the dashboard."));
      dialog.addEventListener("close", () => window.location.reload(), {once: true});
      return;
    }
    window.location.reload();
  }
  const metricDisplay = form.querySelector("[data-metric-display]");
  const metricDisplayStation = metricDisplay.querySelector("[data-metric-display-station]");
  const metricDisplayStatus = metricDisplay.querySelector("[data-metric-display-status]");
  const metricDisplayInput = form.elements.station_metric_display;
  const dashboardMetricStation = metricDisplay.dataset.dashboardStation;
  const metricOrderGrid = metricDisplay.querySelector(".metric-style-grid");
  const metricOrderHint = document.getElementById("metricOrderHint");
  const metricOrderAnnouncement = metricDisplay.querySelector("[data-metric-order-announcement]");
  const metricOrderScroller = metricDisplay.closest(".appearance-pane-scroll");
  const savedMetricDisplays = JSON.parse(metricDisplay.querySelector("[data-station-metric-profiles]").textContent);
  const metricFields = new Map(Array.from(metricOrderGrid.children, (field) => [
    field.dataset.metricOrderKey, field,
  ]));
  let metricDisplayDrafts = {};
  let metricCardSave = Promise.resolve();
  let visibleMetricKeys = new Set();
  let metricDrag;
  const allMetricStyles = form.querySelector("[data-all-metric-styles]");
  const metricStyleSelects = Array.from(form.querySelectorAll("[data-metric-style-key]"));
  let visibleMetricStyles = [];
  let metricDisplayRequest = 0;
  const customThemeProperties = ["--surface-light", "--surface-tint", "--surface-ink", "--surface-muted", "--surface-accent", "--surface-border", "--scene-image", "--scene-position", "--scene-fallback", "--scene-shade", "--scene-vignette", "--accent", "--accent-2", "--line"];
  const tileStyleSelect = metricDisplay.querySelector("[data-metric-tile-style-selector]");

  function applyTileStyle(style) {
    if (body.dataset.metricTileStyle === style) return;
    body.dataset.metricTileStyle = style;
    document.querySelectorAll(".weather-metric-card").forEach((card) => {
      card.dispatchEvent(new Event("themechange"));
    });
  }

  let originalTheme = themeInputs().find((input) => input.checked)?.value || "garden";
  let activeMutationRequests = 0;

  function dashboardEditingIsActive() {
    return Boolean(dialog.open || customThemeDialog?.open || activeMutationRequests);
  }

  async function mutationFetch(...args) {
    activeMutationRequests += 1;
    try {
      return await fetch(...args);
    } finally {
      activeMutationRequests -= 1;
      resumeDeferredForecastRefresh();
    }
  }

  function mergeMetricDisplay(base, patch) {
    return patch.styles ? {...base, ...patch, styles: {...base.styles, ...patch.styles}} : {...base, ...patch};
  }

  function metricDisplayFor(station) {
    return mergeMetricDisplay(savedMetricDisplays[station] ?? {
      tile_style: "theme", styles: {}, order: [],
    }, metricDisplayDrafts[station] ?? {});
  }

  function syncMetricDisplayInput() {
    metricDisplayInput.value = JSON.stringify(metricDisplayDrafts);
  }

  function updateMetricDisplayDraft(station, patch) {
    metricDisplayDrafts[station] = mergeMetricDisplay(metricDisplayDrafts[station] ?? {}, patch);
    syncMetricDisplayInput();
  }

  function metricStyle(preferences, key) {
    return preferences.styles[key] ?? (key === "rain_total" ? "gauge" : "graph24hr");
  }

  function renderMetricDisplayControls() {
    const preferences = metricDisplayFor(metricDisplayStation.value);
    tileStyleSelect.value = preferences.tile_style;
    tileStyleSelect.disabled = !metricDisplayStation.value;
    metricStyleSelects.forEach((select) => {
      select.value = metricStyle(preferences, select.dataset.metricStyleKey);
    });
    updateAllMetricStyles();
    applyTileStyle(metricDisplayFor(dashboardMetricStation).tile_style);
  }

  function updateAllMetricStyles() {
    const styles = new Set(visibleMetricStyles.map((select) => select.value));
    allMetricStyles.disabled = !visibleMetricStyles.length;
    allMetricStyles.value = styles.size === 1 ? visibleMetricStyles[0].value : "";
  }

  function currentMetricOrder() {
    return [...new Set([...metricDisplayFor(metricDisplayStation.value).order, ...metricFields.keys()])];
  }

  function showMetricDisplayFields(keys) {
    visibleMetricKeys = keys;
    visibleMetricStyles = [];
    for (const key of currentMetricOrder()) {
      const field = metricFields.get(key);
      const visible = keys.has(key);
      field.hidden = !visible;
      field.querySelector(".metric-order-handle").disabled = keys.size < 2;
      metricOrderGrid.append(field);
      if (visible) visibleMetricStyles.push(field.querySelector("select"));
    }
    metricOrderHint.hidden = keys.size < 2;
    updateAllMetricStyles();
  }

  function moveMetric(source, destination) {
    const order = currentMetricOrder();
    const visible = order.filter((key) => visibleMetricKeys.has(key));
    const from = visible.indexOf(source);
    const to = visible.indexOf(destination);
    if (from < 0 || to < 0 || from === to) return;
    visible.splice(from, 1);
    visible.splice(to, 0, source);
    // Keep the slots of metrics temporarily absent from the station's history.
    let index = 0;
    const nextOrder = order.map((key) =>
      visibleMetricKeys.has(key) ? visible[index++] : key
    );
    updateMetricDisplayDraft(metricDisplayStation.value, {order: nextOrder});
    showMetricDisplayFields(visibleMetricKeys);
    const field = metricFields.get(source);
    field.querySelector(".metric-order-handle").focus();
    metricOrderAnnouncement.textContent = t("{metric} moved to position {position}.", {
      metric: field.querySelector("label").textContent, position: displayNumber(to + 1),
    });
  }

  metricOrderGrid.addEventListener("keydown", (event) => {
    const handle = event.target.closest(".metric-order-handle");
    if (!handle) return;
    const columns = getComputedStyle(metricOrderGrid).gridTemplateColumns.split(" ").length;
    const inlineStep = getComputedStyle(metricOrderGrid).direction === "rtl" ? -1 : 1;
    const step = {
      ArrowLeft: -inlineStep, ArrowRight: inlineStep, ArrowUp: -columns, ArrowDown: columns,
    }[event.key];
    if (!step) return;
    event.preventDefault();
    const source = handle.closest("[data-metric-order-key]").dataset.metricOrderKey;
    const visible = visibleMetricStyles.map((select) => select.dataset.metricStyleKey);
    moveMetric(source, visible[visible.indexOf(source) + step]);
  });

  function metricDropTarget(x, y) {
    const field = document.elementFromPoint(x, y)?.closest("[data-metric-order-key]");
    return field?.parentElement === metricOrderGrid ? field : null;
  }

  function updateMetricDrag() {
    if (!metricDrag) return;
    const {x, y, field} = metricDrag;
    const bounds = metricOrderScroller.getBoundingClientRect();
    if (x >= bounds.left && x <= bounds.right && y >= bounds.top && y <= bounds.bottom) {
      if (y < bounds.top + 36) metricOrderScroller.scrollTop -= 10;
      if (y > bounds.bottom - 36) metricOrderScroller.scrollTop += 10;
    }
    const target = metricDropTarget(x, y);
    metricDrag.target?.classList.remove("is-metric-drop-target");
    metricDrag.target = target === field ? null : target;
    metricDrag.target?.classList.add("is-metric-drop-target");
    metricDrag.frame = requestAnimationFrame(updateMetricDrag);
  }

  function endMetricDrag() {
    if (!metricDrag) return;
    cancelAnimationFrame(metricDrag.frame);
    metricDrag.field.classList.remove("is-metric-dragging");
    metricDrag.target?.classList.remove("is-metric-drop-target");
    metricDrag = null;
  }

  metricOrderGrid.addEventListener("pointerdown", (event) => {
    const handle = event.target.closest(".metric-order-handle");
    if (!handle || handle.disabled || event.button !== 0 || metricDrag) return;
    const field = handle.closest("[data-metric-order-key]");
    handle.setPointerCapture(event.pointerId);
    metricDrag = {
      pointer: event.pointerId, field, x: event.clientX, y: event.clientY,
      frame: requestAnimationFrame(updateMetricDrag),
    };
    field.classList.add("is-metric-dragging");
  });
  metricOrderGrid.addEventListener("pointermove", (event) => {
    if (metricDrag?.pointer !== event.pointerId) return;
    metricDrag.x = event.clientX;
    metricDrag.y = event.clientY;
  });
  metricOrderGrid.addEventListener("pointerup", (event) => {
    if (metricDrag?.pointer !== event.pointerId) return;
    const source = metricDrag.field.dataset.metricOrderKey;
    const target = metricDropTarget(event.clientX, event.clientY)?.dataset.metricOrderKey;
    endMetricDrag();
    moveMetric(source, target);
  });
  for (const name of ["pointercancel", "lostpointercapture"]) {
    metricOrderGrid.addEventListener(name, (event) => {
      if (metricDrag?.pointer === event.pointerId) endMetricDrag();
    });
  }

  async function loadMetricDisplay() {
    const request = ++metricDisplayRequest;
    endMetricDrag();
    showMetricDisplayFields(new Set());
    renderMetricDisplayControls();
    if (!metricDisplayStation.value || metricDisplayStation.selectedOptions[0]?.disabled) {
      metricDisplayStatus.textContent = "";
      return;
    }
    metricDisplayStatus.textContent = t("Loading 24-hour weather sensor history…");
    try {
      const response = await fetch(stationUrl("/api/metrics/24h", metricDisplayStation.value), {cache: "no-store"});
      if (!response.ok) throw new Error();
      const {metrics} = await response.json();
      if (request !== metricDisplayRequest) return;
      showMetricDisplayFields(new Set(metrics.map((metric) => metric.key)));
      metricDisplayStatus.textContent = visibleMetricStyles.length ? "" :
        t("No valid sensor readings have been stored in the last 24 hours.");
    } catch (_error) {
      if (request === metricDisplayRequest) {
        metricDisplayStatus.textContent = t("The 24-hour weather history could not be loaded.");
      }
    }
  }

  metricDisplay.addEventListener("toggle", () => {
    if (metricDisplay.open) loadMetricDisplay();
  });
  metricDisplayStation.addEventListener("change", loadMetricDisplay);

  function syncMetricDisplayStations() {
    const available = Array.from(metricDisplayStation.options).filter((option) => !option.disabled);
    metricDisplayStation.disabled = !available.length;
    if (available.some((option) => option.selected)) return;
    const next = available[0]?.value ?? "";
    if (metricDisplayStation.value !== next) {
      metricDisplayStation.value = next;
      if (metricDisplay.open) loadMetricDisplay();
      else renderMetricDisplayControls();
    }
  }

  metricStyleSelects.forEach((select) => {
    select.addEventListener("change", () => {
      updateMetricDisplayDraft(metricDisplayStation.value, {styles: {[select.dataset.metricStyleKey]: select.value}});
      updateAllMetricStyles();
    });
  });
  allMetricStyles?.addEventListener("change", () => {
    if (!allMetricStyles.value) return;
    const styles = Object.fromEntries(visibleMetricStyles.map((select) => [
      select.dataset.metricStyleKey, allMetricStyles.value,
    ]));
    updateMetricDisplayDraft(metricDisplayStation.value, {styles});
    renderMetricDisplayControls();
  });
  tileStyleSelect.addEventListener("change", () => {
    updateMetricDisplayDraft(metricDisplayStation.value, {tile_style: tileStyleSelect.value});
    applyTileStyle(metricDisplayFor(dashboardMetricStation).tile_style);
  });
  renderMetricDisplayControls();

  function applyTheme(theme, styleText = "") {
    Array.from(body.classList)
      .filter((name) => name.startsWith("theme-"))
      .forEach((name) => body.classList.remove(name));
    customThemeProperties.forEach((property) => body.style.removeProperty(property));
    if (theme.startsWith("custom:")) {
      body.classList.add("theme-custom");
      const scratch = document.createElement("span");
      scratch.style.cssText = styleText;
      customThemeProperties.forEach((property) => {
        const value = scratch.style.getPropertyValue(property);
        if (value) body.style.setProperty(property, value);
      });
    } else {
      body.classList.add(`theme-${theme}`);
    }
    body.dataset.themeSelection = theme;
    document.querySelectorAll(".weather-metric-card").forEach((card) => {
      card.dispatchEvent(new Event("themechange"));
    });
  }

  function applyThemeInput(input) {
    if (input) applyTheme(input.value, input.dataset.themeStyle || "");
  }

  function activatePane(name, focusTab) {
    tabs.forEach((tab) => {
      const active = tab.dataset.settingsPane === name;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", String(active));
      if (active && focusTab) tab.focus();
    });
    panes.forEach((pane) => {
      const active = pane.dataset.pane === name;
      pane.classList.toggle("is-active", active);
      pane.hidden = !active;
    });
    if (name === "data") refreshArchiveStatus();
  }

  function openSettings() {
    originalTheme = themeInputs().find((input) => input.checked)?.value || "garden";
    dialog.showModal();
    body.classList.add("modal-open");
    activatePane(tabs[0].dataset.settingsPane, true);
  }

  function closeSettings(restoreTheme) {
    endMetricDrag();
    if (restoreTheme) {
      metricDisplayDrafts = {};
      syncMetricDisplayInput();
      renderMetricDisplayControls();
      showMetricDisplayFields(visibleMetricKeys);
      applyThemeInput(themeInputs().find((input) => input.value === originalTheme));
    }
    dialog.close();
    body.classList.remove("modal-open");
    resumeDeferredForecastRefresh();
  }

  document.querySelectorAll("[data-open-settings]").forEach((button) => {
    button.addEventListener("click", openSettings);
  });
  document.querySelector("[data-open-metric-arrangement]")?.addEventListener("click", () => {
    openSettings();
    const stationChanged = metricDisplayStation.value !== dashboardMetricStation &&
      Array.from(metricDisplayStation.options).some((option) => (
        option.value === dashboardMetricStation && !option.disabled
      ));
    if (stationChanged) {
      metricDisplayStation.value = dashboardMetricStation;
      if (metricDisplay.open) loadMetricDisplay();
    }
    metricDisplay.open = true;
    const summary = metricDisplay.querySelector("summary");
    summary.focus({preventScroll: true});
    summary.scrollIntoView({block: "nearest"});
  });
  dialog.querySelectorAll("[data-close-settings]").forEach((button) => {
    button.addEventListener("click", () => closeSettings(true));
  });
  tabs.forEach((tab, index) => {
    const paneName = tab.dataset.settingsPane;
    const pane = panes.find((item) => item.dataset.pane === paneName);
    tab.id = `settings-tab-${paneName}`;
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-controls", `settings-pane-${paneName}`);
    if (pane) {
      pane.id = `settings-pane-${paneName}`;
      pane.setAttribute("role", "tabpanel");
      pane.setAttribute("aria-labelledby", tab.id);
    }
    tab.addEventListener("click", () => activatePane(tab.dataset.settingsPane, false));
    tab.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      event.preventDefault();
      const direction = event.key === "ArrowDown" ? 1 : -1;
      const next = (index + direction + tabs.length) % tabs.length;
      activatePane(tabs[next].dataset.settingsPane, true);
    });
  });
  form.addEventListener("change", (event) => {
    if (event.target.matches('input[name="theme"]')) applyThemeInput(event.target);
  });
  dialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    closeSettings(true);
  });
  dialog.addEventListener("click", (event) => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    const inside = event.clientX >= rect.left && event.clientX <= rect.right && event.clientY >= rect.top && event.clientY <= rect.bottom;
    if (!inside) closeSettings(true);
  });

  const customThemeDialog = document.getElementById("customThemeDialog");
  const customThemeName = customThemeDialog?.querySelector("[data-custom-theme-name]");
  const customThemeImages = customThemeDialog?.querySelector("[data-custom-theme-images]");
  const customThemeStatus = customThemeDialog?.querySelector("[data-custom-theme-status]");
  const customThemeCreate = customThemeDialog?.querySelector("[data-create-custom-theme]");
  const customThemeList = form.querySelector("[data-custom-theme-list]");
  let customThemeReturnFocus = null;
  let themePalettes = [];
  try {
    themePalettes = JSON.parse(document.getElementById("themePalettesData")?.textContent || "[]");
  } catch (_error) {
    themePalettes = [];
  }

  function customThemeCsrfToken() {
    return form.querySelector('input[name="csrf_token"]')?.value || "";
  }

  function customThemeField(labelText, control) {
    const label = document.createElement("label");
    label.className = "field";
    const text = document.createElement("span");
    text.textContent = labelText;
    label.append(text, control);
    return label;
  }

  function revokeCustomThemePreviews() {
    customThemeImages?.querySelectorAll("[data-object-url]").forEach((preview) => {
      URL.revokeObjectURL(preview.dataset.objectUrl);
      delete preview.dataset.objectUrl;
    });
  }

  function updateCustomThemeRowActions() {
    const rows = Array.from(customThemeImages?.querySelectorAll(".custom-theme-image-row") || []);
    rows.forEach((row) => {
      const remove = row.querySelector("[data-remove-custom-image]");
      if (remove) remove.disabled = rows.length === 1;
    });
    const add = customThemeDialog?.querySelector("[data-add-custom-image]");
    if (add) add.disabled = rows.length >= 5;
  }

  function addCustomThemeImageRow() {
    if (!customThemeImages || customThemeImages.children.length >= 5) return;
    const row = document.createElement("section");
    row.className = "custom-theme-image-row";
    const file = document.createElement("input");
    file.type = "file";
    file.accept = "image/webp,image/jpeg,image/png";
    file.className = "custom-theme-file";
    const preview = document.createElement("div");
    preview.className = "custom-theme-upload-preview";
    preview.setAttribute("role", "img");
    preview.setAttribute("aria-label", t("Selected theme image preview"));
    const palette = document.createElement("select");
    palette.className = "custom-theme-palette";
    themePalettes.forEach((item) => {
      const option = document.createElement("option");
      option.value = String(item.id || "");
      option.textContent = t(item.name || item.id || "Palette");
      palette.appendChild(option);
    });
    const swatches = document.createElement("span");
    swatches.className = "custom-theme-palette-preview";
    swatches.setAttribute("aria-hidden", "true");
    swatches.append(document.createElement("i"), document.createElement("i"), document.createElement("i"));
    const updatePalette = () => {
      const selected = themePalettes.find((item) => String(item.id) === palette.value) || themePalettes[0] || {};
      [selected.panel, selected.soft, selected.border].forEach((color, index) => {
        if (swatches.children[index]) swatches.children[index].style.background = String(color || "#d8e5dc");
      });
    };
    palette.addEventListener("change", updatePalette);
    updatePalette();
    const paletteField = customThemeField(t("Palette"), palette);
    paletteField.appendChild(swatches);
    const imageName = document.createElement("input");
    imageName.type = "text";
    imageName.maxLength = 60;
    imageName.placeholder = t("Image name");
    imageName.className = "custom-theme-image-name";
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "button-secondary";
    remove.dataset.removeCustomImage = "";
    remove.textContent = t("Remove Image");
    remove.addEventListener("click", () => {
      if (preview.dataset.objectUrl) URL.revokeObjectURL(preview.dataset.objectUrl);
      row.remove();
      updateCustomThemeRowActions();
    });
    file.addEventListener("change", () => {
      if (preview.dataset.objectUrl) URL.revokeObjectURL(preview.dataset.objectUrl);
      const selected = file.files?.[0];
      if (!selected) {
        preview.style.backgroundImage = "";
        delete preview.dataset.objectUrl;
        return;
      }
      const objectUrl = URL.createObjectURL(selected);
      preview.dataset.objectUrl = objectUrl;
      preview.style.backgroundImage = `url('${objectUrl}')`;
      if (!imageName.value.trim()) imageName.value = selected.name.replace(/\.[^.]+$/, "");
    });
    const grid = document.createElement("div");
    grid.className = "custom-theme-image-grid";
    grid.append(customThemeField("Image selector", file), customThemeField("Image", preview), paletteField);
    const actions = document.createElement("div");
    actions.className = "custom-theme-image-actions";
    actions.append(customThemeField(t("Image name"), imageName), remove);
    row.append(grid, actions);
    customThemeImages.appendChild(row);
    updateCustomThemeRowActions();
  }

  function closeCustomThemeDialog() {
    if (!customThemeDialog?.open) return;
    revokeCustomThemePreviews();
    customThemeDialog.close();
    customThemeReturnFocus?.focus({preventScroll: true});
    customThemeReturnFocus = null;
    resumeDeferredForecastRefresh();
  }

  function openCustomThemeDialog(button) {
    if (!customThemeDialog || !customThemeImages) return;
    customThemeReturnFocus = button;
    revokeCustomThemePreviews();
    customThemeImages.replaceChildren();
    if (customThemeName) customThemeName.value = "";
    if (customThemeStatus) showToast(customThemeStatus, "");
    addCustomThemeImageRow();
    customThemeDialog.showModal();
    customThemeName?.focus();
  }

  function appendCustomThemeCollection(theme) {
    if (!customThemeList) return;
    const collection = document.createElement("section");
    collection.className = "custom-theme-collection";
    collection.dataset.customThemeId = String(theme.id || "");
    const header = document.createElement("header");
    const title = document.createElement("strong");
    title.textContent = String(theme.name || t("Custom Theme"));
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "custom-theme-delete";
    remove.dataset.deleteCustomTheme = String(theme.id || "");
    remove.textContent = t("Delete");
    header.append(title, remove);
    const picker = document.createElement("div");
    picker.className = "theme-picker";
    (theme.images || []).forEach((image) => {
      const label = document.createElement("label");
      label.className = "theme-option custom-theme-option";
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "theme";
      radio.value = String(image.selection || "");
      radio.dataset.themeStyle = String(image.style || "");
      const preview = document.createElement("span");
      preview.className = "theme-preview";
      preview.style.backgroundImage = `url('${String(image.thumbnail_url || "")}')`;
      const badge = document.createElement("b");
      badge.textContent = t("Custom");
      preview.appendChild(badge);
      const copy = document.createElement("span");
      const imageTitle = document.createElement("strong");
      imageTitle.textContent = String(image.name || t("Custom Theme"));
      const paletteName = document.createElement("small");
      paletteName.textContent = t(image.palette_name || "Custom palette");
      copy.append(imageTitle, paletteName);
      label.append(radio, preview, copy);
      picker.appendChild(label);
    });
    collection.append(header, picker);
    customThemeList.appendChild(collection);
  }

  async function createCustomTheme() {
    const rows = Array.from(customThemeImages?.querySelectorAll(".custom-theme-image-row") || []);
    const name = String(customThemeName?.value || "").trim();
    if (!name) {
      if (customThemeStatus) showToast(customThemeStatus, t("Enter a theme name."), true);
      return;
    }
    const payload = new FormData();
    payload.append("csrf_token", customThemeCsrfToken());
    payload.append("name", name);
    for (const row of rows) {
      const file = row.querySelector(".custom-theme-file")?.files?.[0];
      const imageName = String(row.querySelector(".custom-theme-image-name")?.value || "").trim();
      const palette = String(row.querySelector(".custom-theme-palette")?.value || "");
      if (!file || !imageName) {
        if (customThemeStatus) showToast(customThemeStatus, t("Choose and name every image."), true);
        return;
      }
      if (file.size > 5 * 1024 * 1024) {
        if (customThemeStatus) showToast(customThemeStatus, t("Each image must be 5 MB or smaller."), true);
        return;
      }
      payload.append("images", file);
      payload.append("image_names", imageName);
      payload.append("palettes", palette);
    }
    const originalLabel = customThemeCreate.textContent;
    customThemeCreate.disabled = true;
    customThemeCreate.textContent = t("Creating…");
    if (customThemeStatus) showToast(customThemeStatus, t("Processing images…"));
    try {
      const response = await mutationFetch("/api/themes", {method: "POST", body: payload});
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.ok) throw new Error(result.detail || t("Could not create theme."));
      const created = result.theme;
      created.images = (created.images || []).map((image) => ({...image, style: result.styles?.[image.selection] || ""}));
      appendCustomThemeCollection(created);
      closeCustomThemeDialog();
      if (settingsStatus) showToast(settingsStatus, t("Custom theme created. Choose an image, then save Appearance."));
    } catch (error) {
      if (customThemeStatus) showToast(customThemeStatus, t(error.message) || t("Could not create theme."), true);
    } finally {
      customThemeCreate.disabled = false;
      customThemeCreate.textContent = originalLabel;
    }
  }

  async function deleteCustomTheme(button) {
    const themeId = button.dataset.deleteCustomTheme || "";
    if (!themeId || !window.confirm("Delete this custom theme and its images?")) return;
    const payload = new FormData();
    payload.append("csrf_token", customThemeCsrfToken());
    button.disabled = true;
    try {
      const response = await mutationFetch(`/api/themes/${encodeURIComponent(themeId)}`, {method: "DELETE", body: payload});
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.ok) throw new Error(result.detail || t("Could not delete theme."));
      const collection = button.closest(".custom-theme-collection");
      if (collection?.querySelector('input[name="theme"]:checked')) {
        const garden = form.querySelector('input[name="theme"][value="garden"]');
        if (garden) {
          garden.checked = true;
          applyThemeInput(garden);
        }
      }
      collection?.remove();
      if (settingsStatus) showToast(settingsStatus, t("Custom theme deleted."));
    } catch (error) {
      button.disabled = false;
      if (settingsStatus) {
        showToast(settingsStatus, t(error.message) || t("Could not delete theme."), true);
      }
    }
  }

  form.querySelector("[data-open-custom-theme]")?.addEventListener("click", (event) => openCustomThemeDialog(event.currentTarget));
  customThemeDialog?.querySelectorAll("[data-close-custom-theme]").forEach((button) => button.addEventListener("click", closeCustomThemeDialog));
  customThemeDialog?.addEventListener("cancel", (event) => { event.preventDefault(); closeCustomThemeDialog(); });
  customThemeDialog?.addEventListener("click", (event) => {
    if (event.target === customThemeDialog) closeCustomThemeDialog();
  });
  customThemeCreate?.addEventListener("click", createCustomTheme);
  customThemeDialog?.addEventListener("click", (event) => {
    if (event.target.closest("[data-add-custom-image]")) addCustomThemeImageRow();
  });
  customThemeList?.addEventListener("click", (event) => {
    const button = event.target.closest("[data-delete-custom-theme]");
    if (button) deleteCustomTheme(button);
  });
  form.addEventListener("invalid", (event) => {
    event.preventDefault();
    const connection = event.target.closest("details.station-connection");
    if (connection) connection.open = true;
    const forecastSection = event.target.closest("[data-forecast-section]");
    if (forecastSection) forecastSection.open = true;
    const appearanceSection = event.target.closest('[data-pane="appearance"] details');
    if (appearanceSection) appearanceSection.open = true;
    const announcement = event.target.closest("[data-announcement-disclosure]");
    if (announcement) announcement.open = true;
    const pane = event.target.closest("[data-pane]");
    if (pane) activatePane(pane.dataset.pane, false);
    if (settingsStatus) {
      const fieldName = event.target.closest("label")?.querySelector("span")?.textContent || t("highlighted field");
      showToast(settingsStatus, t("Check the {field} before saving.", {field: fieldName.toLocaleLowerCase(displayRegion)}), true);
    }
  }, true);
  async function savePane(paneName, saveButton) {
    const pane = panes.find((item) => item.dataset.pane === paneName);
    if (!pane) return;
    const controls = Array.from(pane.querySelectorAll("input, select, textarea"));
    const invalidControl = controls.find((control) => !control.checkValidity());
    if (invalidControl) {
      activatePane(paneName, false);
      invalidControl.focus();
      return;
    }

    const formData = new FormData();
    formData.append("csrf_token", form.querySelector('input[name="csrf_token"]')?.value || "");
    formData.append("settings_pane", paneName);
    controls.forEach((control) => {
      if (!control.name || control.disabled) return;
      if (control.type === "radio" && !control.checked) return;
      if (control.type === "checkbox") {
        formData.append(control.name, control.checked ? "true" : "false");
        return;
      }
      formData.append(control.name, control.value);
    });

    const originalLabel = saveButton.textContent;
    saveButton.disabled = true;
    saveButton.textContent = t("Saving…");
    if (settingsStatus) {
      showToast(settingsStatus, t("Saving settings…"));
    }
    try {
      if (paneName === "appearance") await metricCardSave;
      const response = await mutationFetch(form.action, {method: "POST", body: formData});
      const payload = await response.json().catch(() => ({}));
      if (!response.ok || !payload.ok) {
        throw new Error(typeof payload.detail === "string"
          ? t(payload.detail) : t("Settings could not be saved ({status})", {status: response.status}));
      }
      if (paneName === "appearance") {
        const submitted = JSON.parse(formData.get("station_metric_display"));
        for (const [station, patch] of Object.entries(submitted)) {
          savedMetricDisplays[station] = mergeMetricDisplay(savedMetricDisplays[station], patch);
          if (JSON.stringify(metricDisplayDrafts[station]) === JSON.stringify(patch)) {
            delete metricDisplayDrafts[station];
          }
        }
        syncMetricDisplayInput();
        originalTheme = themeInputs().find((input) => input.checked)?.value || originalTheme;
      }
      if (settingsStatus) showToast(settingsStatus, t(paneSavedMessages[paneName] || "Settings saved."));
      if (paneName === "station") {
        setDashboardRefreshInterval(Number(ecowittInterval?.value));
      }
      refreshSavedSettings(paneName);
    } catch (error) {
      if (settingsStatus) {
        showToast(settingsStatus, t(error.message) || t("Settings could not be saved."), true);
      }
    } finally {
      saveButton.disabled = false;
      saveButton.textContent = originalLabel;
    }
  }

  form.querySelectorAll("[data-save-pane]").forEach((button) => {
    button.addEventListener("click", () => savePane(button.dataset.savePane, button));
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const activePane = panes.find((pane) => pane.classList.contains("is-active"));
    activePane?.querySelector("[data-save-pane]")?.click();
  });

  const ecowittUrl = document.getElementById("ecowittGatewayUrl");
  const ecowittInterval = document.getElementById("ecowittPollInterval");
  const ecowittStatus = settingsStatus;
  const ecowittSummary = form.querySelector("[data-ecowitt-summary]");
  const ecowittInventory = form.querySelector("[data-ecowitt-inventory]");
  const ecowittDiscoverButton = form.querySelector("[data-ecowitt-discover]");
  const ecowittSaveButton = form.querySelector("[data-ecowitt-save]");
  const csrfToken = form.querySelector('input[name="csrf_token"]')?.value || "";
  const playAnnouncements = document.querySelector("[data-play-announcements]");
  playAnnouncements?.addEventListener("click", async () => {
    playAnnouncements.disabled = true;
    try {
      await mutationFetch("/api/announcements/play", {
        method: "POST", body: new URLSearchParams({csrf_token: csrfToken}),
      });
    } catch (_error) {
      // Keep playback requests silent on the dashboard, including connection failures.
    } finally {
      playAnnouncements.disabled = false;
    }
  });
  const siriShortcut = form.querySelector("[data-add-siri-shortcut]");
  siriShortcut?.addEventListener("click", async () => {
    siriShortcut.disabled = true;
    try {
      const response = await mutationFetch("/api/announcements/shortcut", {
        method: "POST", body: new URLSearchParams({csrf_token: csrfToken}),
      });
      if (!response.ok) showToast(settingsStatus, t("Could not open the Siri shortcut."), true);
    } catch (_error) {
      showToast(settingsStatus, t("Could not open the Siri shortcut."), true);
    } finally {
      siriShortcut.disabled = false;
    }
  });
  const announcementEditor = form.querySelector("[data-announcement-editor]");
  const announcementValue = form.querySelector('[name="announcements"]');
  const announcementList = form.querySelector("[data-announcement-list]");
  const addAnnouncement = form.querySelector("[data-add-announcement]");
  const announcementTemplate = form.querySelector("[data-announcement-template]");

  function syncAnnouncements() {
    const rules = Array.from(announcementList.children, (row) => {
      const switches = Object.fromEntries(Array.from(row.querySelectorAll("[data-rule-switch]"),
        (control) => [control.dataset.ruleSwitch, control.checked]));
      const weekdays = Array.from(row.querySelectorAll("[data-rule-day]:checked"),
        (control) => Number(control.dataset.ruleDay));
      const stations = {};
      row.querySelectorAll("[data-rule-station]").forEach((group) => {
        const keys = Array.from(group.querySelectorAll("[data-rule-metric]:checked"),
          (control) => control.dataset.ruleMetric);
        if (keys.length) stations[group.dataset.ruleStation] = keys;
        group.parentElement.querySelector("[data-selected-metrics]").textContent = keys.length ? `(${displayNumber(keys.length)})` : "";
      });
      const name = row.querySelector("[data-rule-name]").value;
      const scheduleSelect = row.querySelector("[data-rule-schedule]");
      const schedule = scheduleSelect.value;
      const timeInput = row.querySelector("[data-rule-time]");
      const usesTime = schedule === "time";
      const time = timeInput.value;
      row.querySelector("[data-rule-time-field]").hidden = !usesTime;
      timeInput.disabled = !usesTime;
      row.querySelector("[data-announcement-title]").textContent = name.trim() || t("New announcement");
      row.querySelector("[data-announcement-schedule]").textContent = usesTime
        ? (time ? displayClock(time, time) : "")
        : scheduleSelect.selectedOptions[0].textContent;
      return {
        id: row.dataset.announcement, name, schedule, time, weekdays, stations, ...switches,
        hours: Number(row.querySelector("[data-rule-hours]").value),
        days: Number(row.querySelector("[data-rule-days]").value),
      };
    });
    announcementValue.value = JSON.stringify(rules);
    addAnnouncement.disabled = rules.length >= 24;
  }

  function appendAnnouncement(rule) {
    const row = announcementTemplate.content.firstElementChild.cloneNode(true);
    row.dataset.announcement = rule.id;
    row.querySelector("[data-rule-name]").value = rule.name;
    row.querySelector("[data-rule-schedule]").value = rule.schedule ?? "time";
    row.querySelector("[data-rule-time]").value = rule.time ?? "";
    row.querySelector("[data-rule-hours]").value = rule.hours;
    row.querySelector("[data-rule-days]").value = rule.days;
    row.querySelectorAll("[data-rule-switch]").forEach((control) => {
      control.checked = Boolean(rule[control.dataset.ruleSwitch]);
    });
    row.querySelectorAll("[data-rule-day]").forEach((control) => {
      control.checked = rule.weekdays.includes(Number(control.dataset.ruleDay));
    });
    row.querySelectorAll("[data-rule-station]").forEach((group) => {
      const keys = rule.stations[group.dataset.ruleStation] || [];
      group.querySelectorAll("[data-rule-metric]").forEach((control) => {
        control.checked = keys.includes(control.dataset.ruleMetric);
      });
    });
    row.querySelector("[data-remove-announcement]").addEventListener("click", () => {
      row.remove();
      syncAnnouncements();
      addAnnouncement.focus();
    });
    announcementList.append(row);
    return row;
  }

  announcementEditor?.addEventListener("input", (event) => {
    if (event.target.closest("[data-announcement]")) syncAnnouncements();
  });
  addAnnouncement?.addEventListener("click", () => {
    const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
    const row = appendAnnouncement({
      id, name: "", time: "07:00", weekdays: [0, 1, 2, 3, 4, 5, 6],
      hours: 0, days: 0, today: true, stations: {},
    });
    row.querySelector("[data-announcement-disclosure]").open = true;
    row.querySelector("[data-rule-name]").focus();
    syncAnnouncements();
  });

  const voiceSelect = form.querySelector('[name="announcement_voice"]');
  const voiceSection = voiceSelect?.closest("[data-forecast-section]");
  const voiceTest = form.querySelector("[data-test-voice]");
  const voiceStatus = form.querySelector("[data-voice-status]");
  const voiceAudio = form.querySelector("[data-voice-audio]");
  let voicePreviewUrl = "";
  let testingVoice = false;
  function clearVoicePreview() {
    voiceAudio.pause();
    voiceAudio.hidden = true;
    voiceAudio.removeAttribute("src");
    if (voicePreviewUrl) URL.revokeObjectURL(voicePreviewUrl);
    voicePreviewUrl = "";
    voiceStatus.textContent = "";
    voiceTest.disabled = testingVoice || voiceSelect.value === "none";
  }
  voiceSelect?.addEventListener("change", clearVoicePreview);
  voiceSection?.addEventListener("toggle", () => {
    if (!voiceSection.open) clearVoicePreview();
  });
  dialog.addEventListener("close", () => {
    if (voiceAudio) clearVoicePreview();
  });
  voiceTest?.addEventListener("click", async () => {
    testingVoice = true;
    clearVoicePreview();
    voiceStatus.textContent = t("Testing voice…");
    const voice = voiceSelect.value;
    try {
      const response = await mutationFetch("/api/announcements/preview", {
        method: "POST", body: new URLSearchParams({voice, csrf_token: csrfToken}),
      });
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(t(error.detail || "Voice test failed."));
      }
      const clip = await response.blob();
      if (dialog.open && voiceSection.open && voiceSelect.value === voice) {
        voicePreviewUrl = URL.createObjectURL(clip);
        voiceAudio.src = voicePreviewUrl;
        voiceAudio.hidden = false;
        voiceStatus.textContent = response.headers.get("X-Speech-Engine") || "";
        // Some browsers require a second click on the audio control after fetching.
        await voiceAudio.play().catch(() => {});
      }
    } catch (error) {
      if (dialog.open && voiceSection.open && voiceSelect.value === voice) voiceStatus.textContent = error.message;
    } finally {
      testingVoice = false;
      voiceTest.disabled = voiceSelect.value === "none";
    }
  });
  let ecowittDiscovery = null;

  function renderEcowittInventory(inventory) {
    if (!ecowittInventory) return;
    ecowittInventory.replaceChildren();
    (Array.isArray(inventory) ? inventory : []).forEach((sensor) => {
      const row = document.createElement("div");
      const name = document.createElement("strong");
      const detail = document.createElement("span");
      name.textContent = sensor.name || t("Ecowitt sensor");
      detail.textContent = `${sensor.family || "Ecowitt"} · ID ${sensor.id || t("unknown")} · ${sensor.reporting === false ? t("not reporting") : t("signal {strength}", {strength: sensor.signal ?? "—"})}`;
      row.append(name, detail);
      ecowittInventory.append(row);
    });
  }

  async function ecowittRequest(path, body) {
    const response = await mutationFetch(path, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({...body, csrf_token: csrfToken}),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok || !payload.ok) {
      throw new Error(payload.error || payload.detail || t("Ecowitt request failed ({status})", {status: response.status}));
    }
    return payload;
  }

  ecowittDiscoverButton?.addEventListener("click", async () => {
    ecowittDiscoverButton.disabled = true;
    ecowittSaveButton.disabled = true;
    if (ecowittStatus) showToast(ecowittStatus, t("Querying the Ecowitt gateway…"));
    try {
      ecowittDiscovery = await ecowittRequest("/api/ecowitt/discover", {gateway_url: ecowittUrl.value});
      renderEcowittInventory(ecowittDiscovery.inventory);
      if (ecowittStatus) showToast(ecowittStatus, t("{model}: {sensors} registered sensor(s), {metrics} live metric(s).", {
        model: ecowittDiscovery.gateway_model, sensors: ecowittDiscovery.inventory.length, metrics: ecowittDiscovery.live_metric_count,
      }));
      ecowittSaveButton.disabled = false;
    } catch (error) {
      ecowittDiscovery = null;
      renderEcowittInventory([]);
      if (ecowittStatus) showToast(ecowittStatus, t(error.message) || t("Gateway discovery failed."), true);
    } finally {
      ecowittDiscoverButton.disabled = false;
    }
  });

  const acuriteModel = form.querySelector("[data-acurite-model]");
  function syncAcuriteModeHelp() {
    const help = form.querySelector("[data-acurite-mode-help]");
    if (help && acuriteModel) help.textContent = acuriteModel.selectedOptions[0]?.dataset.usbModeHelp || "";
  }
  acuriteModel?.addEventListener("change", syncAcuriteModeHelp);
  queueMicrotask(syncAcuriteModeHelp);

  async function saveStation(key, button) {
    const card = form.querySelector(`[data-station-card="${key}"]`);
    if (!card) return;
    const enabled = card.querySelector('input[type="checkbox"]').checked;
    const controls = Array.from(card.querySelectorAll("input, select"));
    const invalid = controls.find((control) => !control.checkValidity());
    if (invalid) { invalid.focus(); return; }
    const prefix = key.replace(/_usb$/, "");
    const payload = key === "ecowitt" ? {
      enabled, gateway_url: ecowittUrl.value, poll_interval_seconds: Number(ecowittInterval.value),
    } : key === "davis_vue" ? {
      enabled, port: card.querySelector('[name="davis_port"]').value,
      baud_rate: Number(card.querySelector('[name="davis_baud_rate"]').value),
      poll_interval_seconds: Number(card.querySelector('[name="davis_poll_interval_seconds"]').value),
    } : {
      enabled, model: card.querySelector(`[name="${prefix}_model"]`).value,
      usb_serial: card.querySelector(`[name="${prefix}_usb_serial"]`).value,
      poll_interval_seconds: Number(card.querySelector(`[name="${prefix}_poll_interval_seconds"]`).value),
    };
    button.disabled = true;
    showToast(settingsStatus, t("Saving station connection…"));
    try {
      const saved = await ecowittRequest(`/api/stations/${key}/settings`, payload);
      const option = stationPicker?.querySelector(`option[value="${key}"]`);
      if (option) option.disabled = !saved.enabled;
      const metricOption = metricDisplayStation.querySelector(`option[value="${key}"]`);
      if (metricOption) metricOption.disabled = !saved.enabled;
      syncMetricDisplayStations();
      if (key === "ecowitt" && ecowittSummary) {
        ecowittSummary.textContent = enabled ? ecowittDiscovery?.gateway_model || t("Ecowitt polling enabled") : t("Ecowitt polling disabled");
      }
      showToast(settingsStatus, t("{station} saved.", {station: {
        ecowitt: "Ecowitt", wmr100_usb: "Oregon Scientific", davis_vue: "Davis Vantage Vue", acurite_usb: "AcuRite",
      }[key]}) + " " + t(enabled ? "Waiting for fresh readings." : "Acquisition disabled; history retained."));
      await refreshStationConnections();
      if (key === stationKey) {
        setDashboardRefreshInterval(payload.poll_interval_seconds);
        await refreshEcowittDashboard();
      }
    } catch (error) {
      showToast(settingsStatus, t(error.message) || t("Station could not be saved."), true);
    } finally {
      button.disabled = false;
    }
  }
  ecowittSaveButton?.addEventListener("click", () => saveStation("ecowitt", ecowittSaveButton));
  form.querySelectorAll("[data-station-save]").forEach((button) => {
    button.addEventListener("click", () => saveStation(button.dataset.stationSave, button));
  });
  function updateAnnouncementStations(stations) {
    if (!announcementTemplate) return;
    const receiving = new Set(stations.filter((item) => item.status.observation_fresh).map((item) => item.key));
    for (const root of [announcementTemplate.content, announcementList]) {
      root.querySelectorAll("[data-announcement-readings]").forEach((fieldset) => {
        const groups = Array.from(fieldset.querySelectorAll("[data-announcement-station]"));
        // Hide the controls without clearing selections during a station outage.
        groups.forEach((group) => { group.hidden = !receiving.has(group.dataset.announcementStation); });
        fieldset.querySelector("[data-announcement-no-readings]").hidden = groups.some((group) => !group.hidden);
      });
    }
  }
  async function refreshStationConnections() {
    try {
      const response = await fetch("/api/stations", {cache: "no-store"});
      if (!response.ok) throw new Error("Station status unavailable");
      const payload = await response.json();
      const stations = payload.stations || [];
      updateAnnouncementStations(stations);
      stations.forEach((item) => {
        const status = item.status;
        const option = stationPicker?.querySelector(`option[value="${item.key}"]`);
        if (option) option.disabled = !status.enabled;
        const metricOption = Array.from(metricDisplayStation.options).find((option) => option.value === item.key);
        if (metricOption) metricOption.disabled = !status.enabled;
        const target = form.querySelector(`[data-source-status="${item.key}"]`);
        if (!target) return;
        target.textContent = !status.enabled ? t("Disabled · history retained") : status.last_error ||
          (status.observation_fresh ? t("Receiving fresh observations") : status.connected ? t("Connected · waiting for outdoor sensors") : t("Waiting for connection"));
        target.classList.toggle("is-error", Boolean(status.enabled && status.last_error));
      });
      syncMetricDisplayStations();
    } catch (_error) {
      updateAnnouncementStations([]);
      form.querySelectorAll("[data-source-status]").forEach((item) => { item.textContent = t("Connection status unavailable"); });
    }
  }
  refreshStationConnections();
  window.setInterval(() => { if (dialog.open) refreshStationConnections(); }, 5000);

  const archiveDestination = form.querySelector('[name="archive_destination"]');
  const archiveDestinationFields = form.querySelectorAll("[data-archive-destination-field]");
  const chooseArchiveFolder = form.querySelector("[data-choose-archive-folder]");
  const archiveFolderPath = form.querySelector('[name="archive_folder_path"]');
  function syncArchiveDestinationFields() {
    archiveDestinationFields.forEach((field) => {
      const active = field.dataset.archiveDestinationField === archiveDestination.value;
      field.hidden = !active;
      field.querySelector("input").disabled = !active;
    });
  }
  archiveDestination?.addEventListener("change", syncArchiveDestinationFields);
  function updateFolderPickerAvailability() {
    if (chooseArchiveFolder) {
      chooseArchiveFolder.hidden = !chooseArchiveFolder.hasAttribute("data-host-picker")
        && typeof window.pywebview?.api?.choose_archive_folder !== "function";
    }
  }
  window.addEventListener("pywebviewready", updateFolderPickerAvailability);
  updateFolderPickerAvailability();
  chooseArchiveFolder?.addEventListener("click", async () => {
    chooseArchiveFolder.disabled = true;
    try {
      let folder;
      if (typeof window.pywebview?.api?.choose_archive_folder === "function") {
        folder = await window.pywebview.api.choose_archive_folder();
      } else {
        const response = await mutationFetch("/api/archives/choose-folder", {
          method: "POST", body: new URLSearchParams({csrf_token: csrfToken}),
        });
        if (!response.ok) throw new Error();
        ({folder} = await response.json());
      }
      if (folder && dialog.open && archiveDestination.value === "folder") {
        archiveFolderPath.value = folder;
        archiveFolderPath.focus();
      }
    } catch (_error) {
      showToast(settingsStatus, t("Could not open the folder picker."), true);
    } finally {
      chooseArchiveFolder.disabled = false;
    }
  });

  async function refreshArchiveStatus() {
    const status = form.querySelector("[data-archive-status]");
    const remote = form.querySelector("[data-archive-copy-status]");
    if (!dialog.open || !remote || remote.closest("[data-pane]").hidden) return;
    try {
      const response = await fetch("/api/archives/status", {cache: "no-store"});
      if (!response.ok) throw new Error();
      const result = await response.json();
      const checkTime = (value) => new Date(value).toLocaleString(displayRegion, {timeZone: body.dataset.stationTimezone || "UTC"});
      if (status) {
        status.textContent = !result.enabled ? t("Auto-archiving is off.") : result.error ? t(result.error)
          : result.last_success ? t("Last successful archive check: {time}", {time: checkTime(result.last_success)})
          : t("Waiting for the first archive check.");
      }
      remote.textContent = result.destination === "local" ? "" : result.copy_error ? t(result.copy_error)
        : result.copy_last_success ? t(result.destination === "sftp" ? "Last successful SFTP copy: {time}"
          : "Last successful synced folder copy: {time}", {time: checkTime(result.copy_last_success)})
        : t("Waiting for a weekly archive to copy.");
    } catch (_error) {
      if (status) status.textContent = t("Archive status unavailable.");
      remote.textContent = "";
    }
  }
  window.setInterval(refreshArchiveStatus, 5000);

  document.querySelectorAll("[data-hourly-carousel]").forEach((carousel) => {
    const hours = Array.from(carousel.querySelectorAll("[data-hourly-index]"));
    const previousButton = carousel.querySelector("[data-hourly-previous]");
    const nextButton = carousel.querySelector("[data-hourly-next]");
    const status = carousel.parentElement?.querySelector("[data-hourly-status]");
    const pageSize = Number(carousel.dataset.pageSize) || 8;
    let pageStart = 0;

    const headline = carousel.parentElement.querySelector(".forecast-headline");
    const mainIcon = carousel.parentElement.querySelector(".forecast-main-icon");
    const periods = hours.filter(hour => hour.hasAttribute("data-forecast-start")).map(hour => ({
      start: Number(hour.dataset.forecastStart),
      end: Number(hour.dataset.forecastEnd),
      icon: hour.querySelector(".forecast-glyph"),
    }));
    let currentForecastTimer;

    function updateCurrentForecast() {
      window.clearTimeout(currentForecastTimer);
      const now = Date.now();
      let current;
      let next = Infinity;
      for (const period of periods) {
        if (period.start > now) {
          next = Math.min(next, period.start);
        } else if (now < period.end) {
          if (!current || period.start > current.start) current = period;
          next = Math.min(next, period.end);
        }
      }
      const icon = current?.icon;
      const condition = icon?.alt || t("Forecast unavailable");
      if (headline.textContent !== condition) headline.textContent = condition;
      mainIcon.hidden = !icon;
      mainIcon.alt = icon?.alt || "";
      if (icon && mainIcon.src !== icon.src) mainIcon.src = icon.src;
      if (Number.isFinite(next)) currentForecastTimer = window.setTimeout(updateCurrentForecast, next - now);
    }

    if (headline && mainIcon && periods.length) {
      updateCurrentForecast();
      document.addEventListener("visibilitychange", () => {
        if (!document.hidden) updateCurrentForecast();
      });
    }

    function showPage() {
      const pageEnd = Math.min(pageStart + pageSize, hours.length);
      hours.forEach((hour, index) => {
        hour.hidden = index < pageStart || index >= pageEnd;
      });
      if (previousButton) previousButton.hidden = pageStart === 0;
      if (nextButton) nextButton.hidden = pageEnd >= hours.length;
      if (status) status.textContent = t("Hours {start}–{end} of {total}", {start: pageStart + 1, end: pageEnd, total: hours.length});
    }

    previousButton?.addEventListener("click", () => {
      pageStart = Math.max(0, pageStart - 1);
      showPage();
    });
    nextButton?.addEventListener("click", () => {
      pageStart = Math.min(Math.max(0, hours.length - pageSize), pageStart + 1);
      showPage();
    });
    showPage();
  });

  const detectButton = dialog.querySelector("[data-detect-location]");
  const detectStatus = settingsStatus;
  if (detectButton) {
    detectButton.addEventListener("click", async () => {
      detectButton.disabled = true;
      if (detectStatus) showToast(detectStatus, t("Finding approximate location…"));
      try {
        const csrfToken = form.querySelector('input[name="csrf_token"]')?.value || "";
        const response = await mutationFetch("/api/location/detect", {
          method: "POST",
          headers: {"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
          body: new URLSearchParams({csrf_token: csrfToken}).toString(),
        });
        const payload = await response.json();
        if (!response.ok || !payload.ok) throw new Error(payload.reason || t("Location detection failed"));
        document.getElementById("locationLatitude").value = Number(payload.latitude).toFixed(4);
        document.getElementById("locationLongitude").value = Number(payload.longitude).toFixed(4);
        document.getElementById("locationTimezone").value = payload.timezone || "UTC";
        if (payload.location_name) document.getElementById("locationName").value = payload.location_name;
        document.getElementById("autoLocation").value = "true";
        if (detectStatus) showToast(detectStatus, t("Located via {provider}. Save Location to refresh the dashboard.", {provider: payload.provider}));
      } catch (error) {
        if (detectStatus) showToast(detectStatus, t(error.message) || t("Location detection failed"), true);
      } finally {
        detectButton.disabled = false;
      }
    });
  }

  const moonSurfaceImage = new Image();
  const moonRenders = new Map();
  let lunarViewMode = "local";

  function referenceBrightLimbAngle(phaseIndex) {
    const index = Number(phaseIndex);
    if (index >= 1 && index <= 3) return 90;
    if (index >= 5 && index <= 7) return 270;
    return 0;
  }

  function renderMoonDisk(canvas, moon) {
    if (!canvas) return;
    moonRenders.set(canvas, moon);
    const context = canvas.getContext("2d");
    if (!context) return;

    const canonicalIllumination = [0, 15, 50, 85, 100, 85, 50, 15];
    const phaseIndex = Number(moon.index ?? canvas.dataset.phaseIndex);
    let illuminationPercent = Number(moon.illumination);
    if (!Number.isFinite(illuminationPercent)
      || (canvas.hasAttribute("data-phase-moon") && phaseIndex > 0 && illuminationPercent === 0)) {
      illuminationPercent = canonicalIllumination[phaseIndex] ?? 0;
    }
    const illumination = Math.max(0, Math.min(100, illuminationPercent)) / 100;
    const angle = Number(moon.bright_limb_angle || 0) * Math.PI / 180;
    const diskRotation = Number(moon.disk_rotation || 0) * Math.PI / 180;
    const rotationCosine = Math.cos(diskRotation);
    const rotationSine = Math.sin(diskRotation);
    const width = canvas.width;
    const height = canvas.height;
    const centerX = width / 2;
    const centerY = height / 2;
    const radius = Math.min(width, height) * 0.455;
    const lightDepth = 2 * illumination - 1;
    const lightAcross = Math.sqrt(Math.max(0, 1 - lightDepth * lightDepth));
    const lightX = Math.sin(angle) * lightAcross;
    const lightY = Math.cos(angle) * lightAcross;
    const pixels = context.createImageData(width, height);
    let surfacePixels = null;
    if (moonSurfaceImage.complete && moonSurfaceImage.naturalWidth > 0) {
      const surfaceCanvas = document.createElement("canvas");
      surfaceCanvas.width = width;
      surfaceCanvas.height = height;
      const surfaceContext = surfaceCanvas.getContext("2d", {willReadFrequently: true});
      if (surfaceContext) {
        surfaceContext.drawImage(moonSurfaceImage, 0, 0, width, height);
        surfacePixels = surfaceContext.getImageData(0, 0, width, height).data;
      }
    }

    for (let pixelY = 0; pixelY < height; pixelY += 1) {
      for (let pixelX = 0; pixelX < width; pixelX += 1) {
        const x = (pixelX + 0.5 - centerX) / radius;
        const y = (centerY - pixelY - 0.5) / radius;
        const distanceSquared = x * x + y * y;
        if (distanceSquared > 1.025) continue;

        const z = Math.sqrt(Math.max(0, 1 - Math.min(1, distanceSquared)));
        const sunlight = x * lightX + y * lightY + z * lightDepth;
        const terminator = Math.max(0, Math.min(1, (sunlight + 0.018) / 0.036));
        const texture = 0.92 + 0.045 * Math.sin(pixelX * 0.31 + pixelY * 0.17)
          + 0.025 * Math.sin(pixelX * 0.08 - pixelY * 0.23);
        const index = (pixelY * width + pixelX) * 4;
        const textureX = rotationCosine * x - rotationSine * y;
        const textureY = rotationSine * x + rotationCosine * y;
        const sourceX = Math.max(0, Math.min(width - 1, Math.round(centerX + textureX * radius)));
        const sourceY = Math.max(0, Math.min(height - 1, Math.round(centerY - textureY * radius)));
        const sourceIndex = (sourceY * width + sourceX) * 4;
        const sourceRed = surfacePixels ? surfacePixels[sourceIndex] : Math.round(224 * texture);
        const sourceGreen = surfacePixels ? surfacePixels[sourceIndex + 1] : Math.round(211 * texture);
        const sourceBlue = surfacePixels ? surfacePixels[sourceIndex + 2] : Math.round(170 * texture);
        const brightness = 0.035 + terminator * (0.9 + z * 0.065);
        pixels.data[index] = Math.min(255, Math.round(sourceRed * brightness));
        pixels.data[index + 1] = Math.min(255, Math.round(sourceGreen * brightness));
        pixels.data[index + 2] = Math.min(255, Math.round(sourceBlue * brightness + (1 - terminator) * 5));
        pixels.data[index + 3] = distanceSquared <= 1 ? 255 : Math.round((1.025 - distanceSquared) / 0.025 * 255);
      }
    }
    context.putImageData(pixels, 0, 0);
    context.beginPath();
    context.arc(centerX, centerY, radius, 0, Math.PI * 2);
    context.strokeStyle = "rgba(255, 240, 198, 0.28)";
    context.lineWidth = 1.5;
    context.stroke();
    canvas.dataset.illumination = String(illuminationPercent);
    canvas.dataset.brightLimbAngle = String(moon.bright_limb_angle || 0);
    canvas.dataset.diskRotation = String(moon.disk_rotation || 0);
    const viewLabel = t(moon.view_label || "Observer-local view");
    canvas.setAttribute("aria-label", t("{view} of the {phase}, {amount} percent illuminated", {
      view: viewLabel, phase: t(moon.name), amount: illuminationPercent,
    }));
    const phase = t(moon.name);
    const view = viewLabel.toLocaleLowerCase(displayRegion);
    canvas.title = moon.representative_date
      ? t("{phase} · {view} near lunar transit on {date}", {
        phase, view, date: displayDate(moon.representative_date, moon.representative_date, {timeZone: "UTC", dateStyle: "medium"}),
      })
      : t("{phase} · {view} now", {phase, view});
  }

  function renderLocalMoon(moon) {
    const canvas = document.getElementById("currentMoonDisk");
    if (!canvas) return;
    canvas.dataset.phaseIndex = moon.phase_index;
    canvas.dataset.illumination = moon.illumination;
    canvas.dataset.localBrightLimbAngle = moon.bright_limb_angle || 0;
    canvas.dataset.localDiskRotation = moon.disk_rotation || 0;
    renderMoonForView(canvas, {...moon, index: moon.phase_index});
  }

  function phaseFromCanvas(canvas) {
    return {
      index: Number(canvas.dataset.phaseIndex),
      illumination: canvas.dataset.illumination,
      bright_limb_angle: canvas.dataset.localBrightLimbAngle,
      disk_rotation: canvas.dataset.localDiskRotation,
      representative_date: canvas.dataset.representativeDate,
      name: canvas.closest(".lunar-step")?.querySelector("[data-phase-name]")?.textContent || t("Moon phase"),
    };
  }

  function renderMoonForView(canvas, moon) {
    const reference = lunarViewMode === "reference";
    renderMoonDisk(canvas, {
      ...moon,
      bright_limb_angle: reference ? referenceBrightLimbAngle(moon.index) : moon.bright_limb_angle,
      disk_rotation: reference ? 0 : moon.disk_rotation,
      view_label: reference ? "Reference diagram" : "Observer-local view",
    });
  }

  function renderSelectedLunarView() {
    const current = document.getElementById("currentMoonDisk");
    if (current) {
      renderMoonForView(current, {
        index: Number(current.dataset.phaseIndex),
        illumination: current.dataset.illumination,
        bright_limb_angle: current.dataset.localBrightLimbAngle,
        disk_rotation: current.dataset.localDiskRotation,
        name: document.getElementById("currentMoonName")?.textContent || t("Moon"),
      });
    }
    document.querySelectorAll("[data-phase-moon]").forEach((canvas) => {
      renderMoonForView(canvas, phaseFromCanvas(canvas));
    });
    const reference = lunarViewMode === "reference";
    document.querySelectorAll("[data-lunar-view]").forEach((button) => {
      const active = button.dataset.lunarView === lunarViewMode;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
    const status = document.getElementById("lunarViewStatus");
    if (status) status.textContent = reference ? t("Reference phase diagram") : t("Observer-local phase timeline");
    const orientation = document.getElementById("moonLocalView");
    if (orientation) {
      orientation.hidden = reference;
    }
  }

  function pairedPhaseCycle(phases) {
    const paired = phases.map((phase) => ({...phase}));
    [[1, 7], [2, 6], [3, 5]].forEach(([waxingIndex, waningIndex]) => {
      const waxing = paired.find((phase) => Number(phase.index) === waxingIndex);
      const waning = paired.find((phase) => Number(phase.index) === waningIndex);
      if (!waxing || !waning) return;
      const waxingAngle = Number(waxing.bright_limb_angle);
      const waningAsWaxing = (Number(waning.bright_limb_angle) + 180) % 360;
      if (!Number.isFinite(waxingAngle) || !Number.isFinite(waningAsWaxing)) return;
      const waxingRadians = waxingAngle * Math.PI / 180;
      const waningRadians = waningAsWaxing * Math.PI / 180;
      const pairedAngle = (Math.atan2(
        Math.sin(waxingRadians) + Math.sin(waningRadians),
        Math.cos(waxingRadians) + Math.cos(waningRadians),
      ) * 180 / Math.PI + 360) % 360;
      waxing.bright_limb_angle = pairedAngle;
      waning.bright_limb_angle = (pairedAngle + 180) % 360;
    });
    return paired;
  }

  function updatePhaseStrip(period, phases) {
    const steps = document.querySelectorAll(`[data-lunar-period="${period}"] .lunar-step`);
    phases.slice(0, steps.length).forEach((phase, position) => {
      const step = steps[position];
      const canvas = step.querySelector("[data-phase-moon]");
      const name = step.querySelector("[data-phase-name]");
      const date = step.querySelector("[data-phase-date]");
      if (!canvas) return;
      canvas.dataset.phaseIndex = phase.index;
      canvas.dataset.illumination = phase.illumination;
      canvas.dataset.localBrightLimbAngle = phase.bright_limb_angle;
      canvas.dataset.localDiskRotation = phase.disk_rotation;
      canvas.dataset.representativeDate = phase.representative_date;
      if (name) name.textContent = t(phase.name);
      if (date) {
        date.textContent = displayDate(phase.representative_date, phase.date_label, {timeZone: "UTC", month: "short", day: "numeric"});
        date.setAttribute("datetime", phase.representative_date);
      }
      renderMoonForView(canvas, phase);
    });
  }

  function updatePhaseTimeline(previousPhases, upcomingPhases) {
    const previousCount = previousPhases.length;
    const paired = pairedPhaseCycle([...previousPhases, ...upcomingPhases]);
    updatePhaseStrip("previous", paired.slice(0, previousCount));
    updatePhaseStrip("upcoming", paired.slice(previousCount));
  }

  document.querySelectorAll("[data-lunar-view]").forEach((button) => {
    button.addEventListener("click", () => {
      lunarViewMode = button.dataset.lunarView === "reference" ? "reference" : "local";
      renderSelectedLunarView();
    });
  });

  moonSurfaceImage.addEventListener("load", () => {
    moonRenders.forEach((moon, canvas) => renderMoonDisk(canvas, moon));
  });
  moonSurfaceImage.src = "/static/moon-surface.png?v=1";

  function updateDaylightTrack(progressValue) {
    const sunMarker = document.getElementById("daylightSun");
    if (!sunMarker) return;
    const progress = Math.max(0, Math.min(100, Number(progressValue) || 0));
    const horizontalOffset = progress / 50 - 1;
    sunMarker.style.setProperty("--daylight-progress", `${5 + progress * 0.9}%`);
    sunMarker.style.setProperty("--sun-rise", String(Math.sqrt(1 - horizontalOffset ** 2)));
    sunMarker.dataset.daylightProgress = String(progress);
  }

  function positionLunarEventMarker(markerId, eventAt, startAt, endAt) {
    const marker = document.getElementById(markerId);
    if (!marker) return;
    const eventMs = Date.parse(String(eventAt || ""));
    const startMs = Date.parse(String(startAt || ""));
    const endMs = Date.parse(String(endAt || ""));
    const available = Number.isFinite(eventMs)
      && Number.isFinite(startMs)
      && Number.isFinite(endMs)
      && endMs > startMs
      && eventMs >= startMs
      && eventMs <= endMs;
    marker.classList.toggle("is-unavailable", !available);
    if (!available) return;
    const percent = Math.max(0, Math.min(100, ((eventMs - startMs) / (endMs - startMs)) * 100));
    marker.style.setProperty("--timeline-left", `${percent.toFixed(2)}%`);
  }

  function updateLunarEventTimeline(moon) {
    const timeline = document.getElementById("lunarEventTimeline");
    if (!timeline) return;
    const startAt = moon.timeline_start_at || "";
    const endAt = moon.timeline_end_at || "";
    const hasWindow = Boolean(startAt && endAt);
    const values = {
      sunriseTime: moon.sunrise,
      sunsetTime: moon.sunset,
      nextSunriseTime: moon.next_sunrise,
      moonriseTime: moon.timeline_moonrise,
      moonsetTime: moon.timeline_moonset,
    };
    Object.entries(values).forEach(([id, value]) => {
      const element = document.getElementById(id);
      if (element) element.textContent = /^\d{1,2}:\d{2}$/.test(String(value || "")) ? value : "—";
    });
    document.getElementById("lunarSunriseMarker")?.classList.toggle("is-unavailable", !hasWindow);
    document.getElementById("lunarNextSunriseMarker")?.classList.toggle("is-unavailable", !hasWindow);
    positionLunarEventMarker("lunarSunsetMarker", moon.timeline_sunset_at, startAt, endAt);
    positionLunarEventMarker("lunarMoonriseMarker", moon.timeline_moonrise_at, startAt, endAt);
    positionLunarEventMarker("lunarMoonsetMarker", moon.timeline_moonset_at, startAt, endAt);
    Object.entries({
      startAt,
      sunsetAt: moon.timeline_sunset_at || "",
      endAt,
      moonriseAt: moon.timeline_moonrise_at || "",
      moonsetAt: moon.timeline_moonset_at || "",
    }).forEach(([key, value]) => { timeline.dataset[key] = value; });
  }

  const initialLunarTimeline = document.getElementById("lunarEventTimeline");
  if (initialLunarTimeline) {
    updateLunarEventTimeline({
      sunrise: document.getElementById("sunriseTime")?.textContent,
      sunset: document.getElementById("sunsetTime")?.textContent,
      next_sunrise: document.getElementById("nextSunriseTime")?.textContent,
      timeline_moonrise: document.getElementById("moonriseTime")?.textContent,
      timeline_moonset: document.getElementById("moonsetTime")?.textContent,
      timeline_start_at: initialLunarTimeline.dataset.startAt,
      timeline_sunset_at: initialLunarTimeline.dataset.sunsetAt,
      timeline_end_at: initialLunarTimeline.dataset.endAt,
      timeline_moonrise_at: initialLunarTimeline.dataset.moonriseAt,
      timeline_moonset_at: initialLunarTimeline.dataset.moonsetAt,
    });
  }

  function formatSolarTime(value) {
    const match = String(value || "").match(/^(\d{1,2}):(\d{2})$/);
    if (!match) return "—";
    const hour24 = Number(match[1]);
    if (!Number.isFinite(hour24) || hour24 > 23) return "—";
    const hour12 = (hour24 % 12) || 12;
    return `${hour12}:${match[2]} ${hour24 < 12 ? "AM" : "PM"}`;
  }

  const initialMoonDisk = document.getElementById("currentMoonDisk");
  if (initialMoonDisk) {
    renderLocalMoon({
      phase_index: initialMoonDisk.dataset.phaseIndex,
      illumination: initialMoonDisk.dataset.illumination,
      bright_limb_angle: initialMoonDisk.dataset.brightLimbAngle,
      disk_rotation: initialMoonDisk.dataset.diskRotation,
      name: document.getElementById("currentMoonName")?.textContent || t("Moon"),
    });
  }
  const initialPhaseCanvases = Array.from(document.querySelectorAll("[data-phase-moon]"));
  pairedPhaseCycle(initialPhaseCanvases.map(phaseFromCanvas)).forEach((phase, position) => {
    renderMoonDisk(initialPhaseCanvases[position], phase);
  });
  updateDaylightTrack(document.getElementById("daylightSun")?.dataset.daylightProgress || 0);

  const windyFrame = document.querySelector("[data-windy-map]");
  const windyResetButton = document.querySelector("[data-reset-windy]");
  const windyInteraction = document.querySelector("[data-windy-interaction]");
  const windyGuard = document.querySelector("[data-windy-guard]");
  if (windyFrame && windyInteraction && windyGuard) {
    const setWindyActive = (active) => {
      windyInteraction.classList.toggle("is-active", active);
      windyFrame.setAttribute("tabindex", active ? "0" : "-1");
    };
    windyGuard.addEventListener("click", () => {
      setWindyActive(true);
      windyFrame.focus();
    });
    windyInteraction.addEventListener("mouseleave", () => setWindyActive(false));
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && windyInteraction.classList.contains("is-active")) {
        setWindyActive(false);
        windyGuard.focus();
      }
    });
  }
  if (windyFrame && windyResetButton) {
    windyResetButton.addEventListener("click", () => {
      const mapUrl = windyFrame.getAttribute("src");
      if (!mapUrl) return;
      windyResetButton.disabled = true;
      windyResetButton.textContent = t("Resetting…");
      windyFrame.addEventListener("load", () => {
        windyResetButton.disabled = false;
        windyResetButton.textContent = t("Reload");
      }, {once: true});
      windyFrame.setAttribute("src", mapUrl);
    });
  }

  function metricDate(value) {
    const text = String(value || "");
    return new Date(/[zZ]|[+-]\d\d:\d\d$/.test(text) ? text : `${text}Z`);
  }

  function metricValue(value, decimals, unit) {
    if (value == null) return "—";
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) return "—";
    const precision = Number(decimals) || 0;
    const formatted = displayNumber(numeric, {
      minimumFractionDigits: precision, maximumFractionDigits: precision, useGrouping: false,
    });
    return `${formatted}${unit ? ` ${unit}` : ""}`;
  }

  function metricTime(value, timezoneName) {
    const date = metricDate(value);
    if (Number.isNaN(date.getTime())) return "—";
    return new Intl.DateTimeFormat(displayRegion, {
      calendar: "gregory", timeZone: timezoneName,
      hour: "numeric",
      minute: "2-digit",
    }).format(date);
  }

  const graphDialog = document.getElementById("graphDialog");
  const fullScreenGraph = graphDialog?.querySelector("[data-full-screen-graph]");
  const graphMetricInputs = Array.from(graphDialog?.querySelectorAll("[data-graph-metric]") || []);
  const graphRangeButtons = Array.from(graphDialog?.querySelectorAll("[data-graph-hours]") || []);
  const graphCustomDates = graphDialog?.querySelector("[data-graph-custom-dates]");
  const graphSelectionCount = graphDialog?.querySelector("[data-graph-selection-count]");
  const graphSelectionStatus = graphDialog?.querySelector("[data-graph-selection-status]");
  const graphStageTitle = graphDialog?.querySelector("#graphStageTitle");
  const graphStageMeta = graphDialog?.querySelector("[data-graph-stage-meta]");
  const graphStageMessage = graphDialog?.querySelector("[data-graph-stage-message]");
  let selectedGraphHours = 24;
  let selectedGraphDates = null;
  let renderedGraphPayload = null;
  let renderedGraphKeys = [];
  let fullGraphRequestSequence = 0;

  const graphRangeLabels = new Map([
    [1, t("Last hour")], [6, t("Last 6 hours")], [12, t("Last 12 hours")], [24, t("Last 24 hours")],
    [72, t("Last 3 days")], [168, t("Last 7 days")], [336, t("Last 14 days")], [696, t("Last 29 days")],
    [2160, t("Last 90 days")], [8760, t("Last year")],
  ]);
  function graphTitle(hours = selectedGraphHours, customized = Boolean(selectedGraphDates)) {
    return customized ? t("Custom dates") : graphRangeLabels.get(Number(hours)) || t("{hours} hours", {hours});
  }

  function updateGraphSelectionState(message = "") {
    const count = graphMetricInputs.filter((input) => input.checked).length;
    if (graphSelectionCount) graphSelectionCount.textContent = t("{count} of 4", {count});
    if (graphSelectionStatus) {
      graphSelectionStatus.textContent = message || t("Select up to four metrics.");
      graphSelectionStatus.classList.toggle("is-error", Boolean(message));
    }
  }

  graphMetricInputs.forEach((input) => {
    input.addEventListener("change", () => {
      const selected = graphMetricInputs.filter((item) => item.checked);
      if (selected.length > 4) {
        input.checked = false;
        updateGraphSelectionState(t("A maximum of four metrics can be graphed."));
        return;
      }
      updateGraphSelectionState();
      renderSelectedFullGraph();
    });
  });
  graphRangeButtons.forEach((button) => {
    button.addEventListener("click", () => {
      selectedGraphHours = Number(button.dataset.graphHours) || 24;
      selectedGraphDates = null;
      graphRangeButtons.forEach((item) => item.setAttribute("aria-pressed", String(item === button)));
      renderSelectedFullGraph();
    });
  });
  graphCustomDates?.addEventListener("submit", (event) => {
    event.preventDefault();
    selectedGraphDates = Object.fromEntries(new FormData(graphCustomDates));
    graphRangeButtons.forEach((button) => button.setAttribute("aria-pressed", "false"));
    renderSelectedFullGraph();
  });

  function fullGraphValue(value, decimals) {
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) return "—";
    const precision = Math.min(2, Math.max(0, Number(decimals) || 0));
    return numeric.toLocaleString(displayRegion, {minimumFractionDigits: precision, maximumFractionDigits: precision});
  }

  function fullGraphTimeLabel(time, payload, isDayBoundary = false) {
    const date = new Date(time);
    const parts = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
      timeZone: payload.timezone, day: "2-digit", month: "short",
      hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).formatToParts(date).map((part) => [part.type, part.value]));
    if (isDayBoundary || (payload.hours <= 24 && parts.hour === "00"
      && (payload.hours > 6 || parts.minute === "00"))) {
      return displayRegion === "en-US" ? `${parts.day}${parts.month}`
        : new Intl.DateTimeFormat(displayRegion, {calendar: "gregory", timeZone: payload.timezone, day: "numeric", month: "short"}).format(date);
    }
    const options = payload.hours <= 24
      ? {timeZone: payload.timezone, hour: "numeric", minute: payload.hours <= 6 ? "2-digit" : undefined}
      : {timeZone: payload.timezone, month: "short", day: "numeric"};
    const label = new Intl.DateTimeFormat(displayRegion, {...options, calendar: "gregory"}).format(date);
    return displayRegion === "en-US" ? label.replace(" ", "") : label;
  }

  function fullGraphDayTicks(startTime, endTime, timezoneName) {
    // Find calendar transitions in the station timezone, including DST changes.
    const formatter = new Intl.DateTimeFormat("en-US", {
      timeZone: timezoneName, year: "numeric", month: "numeric", day: "numeric",
    });
    const day = (time) => formatter.format(new Date(time));
    const ticks = day(startTime - 1) !== day(startTime) ? [startTime] : [];
    for (let cursor = startTime; cursor < endTime;) {
      const next = Math.min(endTime, cursor + 6 * 60 * 60 * 1000);
      const currentDay = day(cursor);
      if (day(next) !== currentDay) {
        let low = cursor;
        let high = next;
        while (high - low > 1) {
          const middle = Math.floor((low + high) / 2);
          if (day(middle) === currentDay) low = middle;
          else high = middle;
        }
        ticks.push(high);
      }
      cursor = next;
    }
    return ticks;
  }

  function drawFullScreenGraph(canvas, metrics, payload) {
    if (!canvas || !metrics.length) return;
    const context = canvas.getContext("2d");
    const width = Math.max(720, Math.round(canvas.clientWidth || 1100));
    const height = Math.max(420, Math.round(canvas.clientHeight || 650));
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    context.scale(ratio, ratio);
    context.clearRect(0, 0, width, height);

    const colors = ["#5eead4", "#7dd3fc", "#fbbf24", "#fb7185"];
    const plotLeft = 132;
    const plotRight = width - 132;
    const plotTop = 42;
    const plotBottom = height - 68;
    const axes = metrics.map((metric, index) => {
      const points = (metric.series || []).map((point) => ({time: metricDate(point.timestamp).getTime(), value: Number(point.value), day: point.day}))
        .filter((point) => Number.isFinite(point.time) && Number.isFinite(point.value));
      let minimum = points.length ? Math.min(...points.map((point) => point.value)) : 0;
      let maximum = points.length ? Math.max(...points.map((point) => point.value)) : 1;
      const padding = maximum === minimum ? Math.max(Math.abs(maximum) * 0.05, 1) : (maximum - minimum) * 0.06;
      minimum -= padding;
      maximum += padding;
      const side = index < 2 ? "left" : "right";
      const sideIndex = index % 2;
      const axisX = side === "left" ? plotLeft - sideIndex * 62 : plotRight + sideIndex * 62;
      return {metric, points, minimum, maximum, side, sideIndex, axisX, color: metrics.length === 1 ? "#ffffff" : colors[index]};
    });
    const requestedDuration = Math.max(1, Number(payload.hours) || 24) * 60 * 60 * 1000;
    const requestedEndTime = metricDate(payload.range_end || payload.generated_at).getTime();
    const requestedStartTime = requestedEndTime - requestedDuration;
    const earliestDataTime = Math.min(...axes.flatMap((axis) => axis.points.map((point) => point.time)));
    const startTime = !payload.customized && payload.hours <= 696 && Number.isFinite(earliestDataTime) && earliestDataTime > requestedStartTime
      ? earliestDataTime
      : requestedStartTime;
    const endTime = startTime + requestedDuration;
    const x = (time) => plotLeft + Math.max(0, Math.min(1, (time - startTime) / requestedDuration)) * (plotRight - plotLeft);

    if (axes.length === 1) {
      const axis = axes[0];
      drawMetricZones(context, axis.metric, axis.minimum, axis.maximum, plotLeft, plotTop, plotRight, plotBottom);
    }

    context.font = "10px Inter, sans-serif";
    context.strokeStyle = "rgba(185,226,211,.14)";
    context.fillStyle = "rgba(225,242,235,.66)";
    context.lineWidth = 1;
    const xTickCount = width < 1000 ? 5 : 8;
    const dayTicks = payload.hours > 696 ? [] : fullGraphDayTicks(startTime, endTime, payload.timezone);
    const ticks = dayTicks.map((time) => ({time, isDay: true}));
    for (let tick = 0; tick <= xTickCount; tick += 1) {
      const time = startTime + (endTime - startTime) * tick / xTickCount;
      if (!dayTicks.some((dayTime) => Math.abs(x(dayTime) - x(time)) < 44)) {
        ticks.push({time, isDay: false});
      }
    }
    const denseDays = dayTicks.length > 1 && (plotRight - plotLeft) / dayTicks.length < 44;
    ticks.sort((a, b) => a.time - b.time).forEach(({time, isDay}) => {
      const tickX = x(time);
      context.strokeStyle = isDay ? "rgba(185,226,211,.38)" : "rgba(185,226,211,.14)";
      context.beginPath();
      context.moveTo(tickX, plotTop);
      context.lineTo(tickX, plotBottom + (isDay ? 5 : 0));
      context.stroke();
      const label = fullGraphTimeLabel(time, payload, isDay);
      context.save();
      if (isDay && denseDays) {
        context.translate(tickX, plotBottom + 12);
        context.rotate(-Math.PI / 3);
        context.textAlign = "right";
        context.fillText(label, 0, 0);
      } else {
        context.textAlign = tickX < plotLeft + 22 ? "left" : tickX > plotRight - 22 ? "right" : "center";
        context.fillText(label, tickX, plotBottom + 24);
      }
      context.restore();
    });
    context.strokeStyle = "rgba(185,226,211,.14)";

    if (axes.length === 1) {
      for (let tick = 0; tick <= 4; tick += 1) {
        const tickY = plotBottom - (plotBottom - plotTop) * tick / 4;
        context.beginPath();
        context.moveTo(plotLeft, tickY);
        context.lineTo(plotRight, tickY);
        context.stroke();
      }
    }

    axes.forEach((axis) => {
      const valueRange = axis.maximum - axis.minimum;
      const tickStep = valueRange / 4;
      const stepDecimals = tickStep < 1 ? 2 : Number.isInteger(tickStep) ? 0 : 1;
      const decimals = Math.min(2, Math.max(Number(axis.metric.decimals) || 0, stepDecimals));
      const y = (value) => plotBottom - ((value - axis.minimum) / valueRange) * (plotBottom - plotTop);
      context.strokeStyle = axis.color;
      context.fillStyle = axis.color;
      context.lineWidth = 1;
      context.beginPath();
      context.moveTo(axis.axisX, plotTop);
      context.lineTo(axis.axisX, plotBottom);
      context.stroke();
      for (let tick = 0; tick <= 4; tick += 1) {
        const value = axis.minimum + valueRange * tick / 4;
        const tickY = y(value);
        context.beginPath();
        context.moveTo(axis.axisX + (axis.side === "left" ? -5 : 5), tickY);
        context.lineTo(axis.axisX, tickY);
        context.stroke();
        context.textAlign = axis.side === "left" ? "right" : "left";
        context.textBaseline = "middle";
        context.fillText(fullGraphValue(value, decimals), axis.axisX + (axis.side === "left" ? -8 : 8), tickY);
      }
      context.save();
      context.translate(axis.axisX + (axis.side === "left" ? -46 : 46), (plotTop + plotBottom) / 2);
      context.rotate(axis.side === "left" ? -Math.PI / 2 : Math.PI / 2);
      context.textAlign = "center";
      context.font = "700 11px Inter, sans-serif";
      context.fillText(`${axis.metric.label}${axis.metric.unit ? ` (${axis.metric.unit})` : ""}`, 0, 0);
      context.restore();

      context.strokeStyle = axis.color;
      context.lineWidth = 2.5;
      context.lineJoin = "round";
      context.lineCap = "round";
      context.beginPath();
      axis.points.forEach((point, pointIndex) => {
        const pointX = x(point.time);
        const pointY = y(point.value);
        const previous = axis.points[pointIndex - 1];
        const hasGap = point.day && previous?.day && Date.parse(point.day) - Date.parse(previous.day) > 86400000;
        if (!previous || hasGap) context.moveTo(pointX, pointY);
        else context.lineTo(pointX, pointY);
      });
      context.stroke();
    });

    context.font = "700 10px Inter, sans-serif";
    context.textBaseline = "alphabetic";
    let legendX = plotLeft;
    axes.forEach((axis) => {
      const current = axis.metric.current;
      const label = `${axis.metric.label}: ${fullGraphValue(current, axis.metric.decimals)}${axis.metric.unit ? ` ${axis.metric.unit}` : ""}`;
      context.fillStyle = axis.color;
      context.fillRect(legendX, 12, 10, 10);
      context.fillText(label, legendX + 15, 21);
      legendX += context.measureText(label).width + 42;
    });
    canvas.setAttribute("aria-label", t("{range} graph of {metrics}", {
      range: payload.customized ? t("Custom dates") : graphRangeLabels.get(Number(payload.hours)) || t("{hours} hours", {hours: payload.hours}),
      metrics: metrics.map((metric) => metric.label).join(", "),
    }));
  }

  async function renderSelectedFullGraph({silent = false} = {}) {
    const selectedKeys = graphMetricInputs.filter((input) => input.checked).map((input) => input.value);
    if (!selectedKeys.length) {
      fullGraphRequestSequence += 1;
      renderedGraphPayload = null;
      renderedGraphKeys = [];
      if (fullScreenGraph) fullScreenGraph.width = fullScreenGraph.width;
      if (graphStageTitle) graphStageTitle.textContent = graphTitle();
      if (graphStageMeta) graphStageMeta.textContent = t("No metrics selected");
      if (graphStageMessage) {
        graphStageMessage.hidden = false;
        graphStageMessage.textContent = t("Select at least one metric.");
      }
      updateGraphSelectionState(t("Select at least one metric."));
      return;
    }
    const requestSequence = ++fullGraphRequestSequence;
    if (!silent && graphStageMessage) {
      graphStageMessage.hidden = false;
      graphStageMessage.textContent = t("Loading graph data…");
    }
    try {
      const params = new URLSearchParams({hours: selectedGraphHours, metrics: selectedKeys.join(","), ...selectedGraphDates});
      const response = await fetch(stationUrl(`/api/metrics/range?${params}`), {cache: "no-store"});
      const payload = await response.json();
      if (!response.ok) throw new Error(t(typeof payload.detail === "string" ? payload.detail : "Graph data is unavailable."));
      if (requestSequence !== fullGraphRequestSequence) return;
      const metricsByKey = new Map((payload.metrics || []).map((metric) => [metric.key, {...metric, label: t(metric.label)}]));
      const selectedMetrics = selectedKeys.map((key) => metricsByKey.get(key)).filter(Boolean);
      if (!selectedMetrics.length) throw new Error(t(payload.archive_warning || "No stored readings are available for the selected metrics."));
      renderedGraphPayload = payload;
      renderedGraphKeys = selectedMetrics.map((metric) => metric.key);
      if (graphStageTitle) graphStageTitle.textContent = graphTitle(payload.hours, payload.customized);
      if (graphStageMeta) graphStageMeta.textContent = selectedMetrics.map((metric) => metric.label).join(" · ");
      if (graphStageMessage) graphStageMessage.hidden = true;
      drawFullScreenGraph(fullScreenGraph, selectedMetrics, payload);
      updateGraphSelectionState(payload.archive_warning ? t(payload.archive_warning)
        : selectedMetrics.length < selectedKeys.length ? t("Metrics without stored readings were omitted.") : "");
    } catch (error) {
      if (requestSequence === fullGraphRequestSequence && !silent && graphStageMessage) {
        graphStageMessage.hidden = false;
        graphStageMessage.textContent = t(error.message) || t("Graph data is unavailable.");
      }
    }
  }

  document.querySelectorAll("[data-open-graph]").forEach((button) => {
    button.addEventListener("click", () => {
      graphDialog?.showModal();
      body.classList.add("modal-open");
      updateGraphSelectionState();
      renderSelectedFullGraph();
    });
  });
  graphDialog?.querySelectorAll("[data-close-graph]").forEach((button) => button.addEventListener("click", () => graphDialog.close()));
  graphDialog?.addEventListener("close", () => body.classList.remove("modal-open"));
  graphDialog?.addEventListener("click", (event) => {
    if (event.target === graphDialog) graphDialog.close();
  });
  if (window.ResizeObserver && fullScreenGraph) {
    new ResizeObserver(() => {
      if (!renderedGraphPayload || !graphDialog?.open) return;
      const metricsByKey = new Map((renderedGraphPayload.metrics || []).map((metric) => [metric.key, {...metric, label: t(metric.label)}]));
      drawFullScreenGraph(fullScreenGraph, renderedGraphKeys.map((key) => metricsByKey.get(key)).filter(Boolean), renderedGraphPayload);
    }).observe(fullScreenGraph);
  }

  function drawMetricGraph(canvas, metric, generatedAt, timezoneName, hours = 24) {
    const context = canvas.getContext("2d");
    const width = Math.max(320, Math.round(canvas.clientWidth || 520));
    const height = 230;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    context.scale(ratio, ratio);
    context.clearRect(0, 0, width, height);

    const styles = getComputedStyle(canvas);
    const accent = "#ffffff";
    const muted = styles.getPropertyValue("--muted").trim() || "rgba(235,247,240,.7)";
    const line = "rgba(0,0,0,.18)";
    const left = 52;
    const right = width - 12;
    const top = 12;
    const bottom = height - 28;
    const generatedTime = metricDate(generatedAt).getTime();
    const rollingStart = generatedTime - (hours * 60 * 60 * 1000);
    const points = (metric.series || []).map((point) => ({
      time: metricDate(point.timestamp).getTime(),
      value: Number(point.value),
    })).filter((point) => Number.isFinite(point.time) && Number.isFinite(point.value))
      .filter((point) => point.time >= rollingStart && point.time <= generatedTime)
      .sort((a, b) => a.time - b.time);
    if (!points.length) return;
    const start = Math.max(rollingStart, points[0].time);
    const latestTime = points[points.length - 1].time;
    const end = latestTime > start ? latestTime : start + 1;
    const displayedDuration = end - start;
    let low = Math.min(...points.map((point) => point.value));
    let high = Math.max(...points.map((point) => point.value));
    if (high === low) {
      const padding = Math.max(Math.abs(high) * 0.05, 1);
      low -= padding;
      high += padding;
    }
    const x = (time) => left + ((time - start) / (end - start)) * (right - left);
    const y = (value) => bottom - ((value - low) / (high - low)) * (bottom - top);

    drawMetricZones(context, metric, low, high, left, top, right, bottom);
    const valueRange = high - low;
    const yTickCount = 4;
    const tickStep = valueRange / yTickCount;
    const stepDecimals = tickStep < 1 ? 2 : Number.isInteger(tickStep) ? 0 : 1;
    const axisDecimals = Math.min(2, Math.max(Number(metric.decimals) || 0, stepDecimals));
    const formatAxisValue = (value) => Number(value).toLocaleString(displayRegion, {
      minimumFractionDigits: axisDecimals,
      maximumFractionDigits: axisDecimals,
    });

    context.strokeStyle = line;
    context.fillStyle = muted;
    context.lineWidth = 1;
    context.font = "10px Inter, sans-serif";
    context.textBaseline = "middle";
    context.textAlign = "right";
    for (let tick = 0; tick <= yTickCount; tick += 1) {
      const tickValue = low + (high - low) * tick / yTickCount;
      const tickY = y(tickValue);
      context.beginPath();
      context.moveTo(left - 5, tickY);
      context.lineTo(right, tickY);
      context.stroke();
      context.fillText(formatAxisValue(tickValue), left - 8, tickY);
    }
    context.beginPath();
    context.moveTo(left, top);
    context.lineTo(left, bottom);
    context.stroke();

    context.textBaseline = "alphabetic";
    context.textAlign = "center";
    const tickCount = width < 400 ? 4 : 8;
    for (let tick = 0; tick <= tickCount; tick += 1) {
      const tickTime = start + displayedDuration * tick / tickCount;
      const tickX = x(tickTime);
      context.beginPath();
      context.moveTo(tickX, top);
      context.lineTo(tickX, bottom);
      context.stroke();
      const tickDate = new Date(tickTime);
      const tickLabel = new Intl.DateTimeFormat(displayRegion, {
        calendar: "gregory", timeZone: timezoneName, hour: "numeric",
        minute: displayedDuration < 6 * 60 * 60 * 1000 ? "2-digit" : undefined,
      }).format(tickDate);
      context.textAlign = tick === 0 ? "left" : tick === tickCount ? "right" : "center";
      context.fillText(displayRegion === "en-US" ? tickLabel.replace(" ", "") : tickLabel, tickX, height - 9);
    }

    const average = points.reduce((sum, point) => sum + point.value, 0) / points.length;
    if (Number.isFinite(average)) {
      const averageY = y(average);
      context.save();
      context.setLineDash([5, 4]);
      context.strokeStyle = accent;
      context.beginPath();
      context.moveTo(left, averageY);
      context.lineTo(right, averageY);
      context.stroke();
      context.restore();

      const averageLabel = t("AVG {value}", {value: metricValue(average, metric.decimals, metric.unit)});
      context.font = "700 9px Inter, sans-serif";
      context.textAlign = "right";
      context.textBaseline = "middle";
      const labelWidth = context.measureText(averageLabel).width + 8;
      const labelY = Math.max(top + 7, Math.min(bottom - 7, averageY - 8));
      context.fillStyle = "rgba(0,0,0,.65)";
      context.fillRect(right - labelWidth, labelY - 7, labelWidth, 14);
      context.fillStyle = accent;
      context.fillText(averageLabel, right - 4, labelY);
    }

    context.strokeStyle = accent;
    context.lineWidth = 2.25;
    context.lineJoin = "round";
    context.lineCap = "round";
    context.beginPath();
    points.forEach((point, index) => {
      const pointX = Math.max(left, Math.min(right, x(point.time)));
      const pointY = y(point.value);
      if (index === 0) context.moveTo(pointX, pointY);
      else context.lineTo(pointX, pointY);
    });
    context.stroke();
    if (points.length === 1) {
      context.fillStyle = accent;
      context.beginPath();
      context.arc(x(points[0].time), y(points[0].value), 3, 0, Math.PI * 2);
      context.fill();
    }
  }

  const windDirections = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"];

  function drawWindRose(canvas, metric, generatedAt, hours) {
    const context = gaugeContext(canvas);

    const styles = getComputedStyle(canvas);
    const muted = styles.getPropertyValue("--muted").trim() || "rgba(235,247,240,.7)";
    const line = styles.getPropertyValue("--line").trim() || "rgba(196,235,220,.28)";
    const ink = styles.getPropertyValue("--ink").trim() || "#eef8f4";
    const metricWind = metric.wind_speed?.unit === "km/h";
    const speedBands = metricWind ? [
      {maximum: 8, label: "0–8", color: "#b9e7fb"},
      {maximum: 24, label: "8–24", color: "#72c7ed"},
      {maximum: 48, label: "24–48", color: "#2e91ca"},
      {maximum: Infinity, label: "48+", color: "#164d80"},
    ] : [
      {maximum: 5, label: "0–5", color: "#b9e7fb"},
      {maximum: 15, label: "5–15", color: "#72c7ed"},
      {maximum: 30, label: "15–30", color: "#2e91ca"},
      {maximum: Infinity, label: "30+", color: "#164d80"},
    ];
    const end = metricDate(generatedAt).getTime();
    const start = end - hours * 60 * 60 * 1000;
    const bins = Array.from({length: 16}, () => ({bands: [0, 0, 0, 0], count: 0, speedTotal: 0}));
    (metric.wind_speed?.series || []).forEach((point) => {
      const time = metricDate(point.timestamp).getTime();
      const direction = Number(point.direction);
      const speed = Number(point.speed);
      if (!Number.isFinite(time) || time < start || time > end || !Number.isFinite(direction) || !Number.isFinite(speed)) return;
      const directionIndex = Math.round(((direction % 360) + 360) % 360 / 22.5) % 16;
      const bandIndex = speedBands.findIndex((band) => speed < band.maximum);
      bins[directionIndex].bands[Math.max(0, bandIndex)] += 1;
      bins[directionIndex].count += 1;
      bins[directionIndex].speedTotal += speed;
    });

    const total = bins.reduce((sum, bin) => sum + bin.count, 0);
    const maxCount = Math.max(...bins.map((bin) => bin.count), 1);
    const centerX = 150;
    const centerY = 150;
    const radius = 84;
    context.strokeStyle = line;
    context.lineWidth = 1;
    [0.25, 0.5, 0.75, 1].forEach((fraction) => {
      context.beginPath();
      context.arc(centerX, centerY, radius * fraction, 0, Math.PI * 2);
      context.stroke();
    });
    context.beginPath();
    context.moveTo(centerX - radius, centerY);
    context.lineTo(centerX + radius, centerY);
    context.moveTo(centerX, centerY - radius);
    context.lineTo(centerX, centerY + radius);
    context.stroke();

    bins.forEach((bin, directionIndex) => {
      let accumulated = 0;
      const centerAngle = directionIndex * Math.PI / 8 - Math.PI / 2;
      const halfWidth = Math.PI / 8 * 0.42;
      bin.bands.forEach((count, bandIndex) => {
        if (!count) return;
        const innerRadius = radius * accumulated / maxCount;
        accumulated += count;
        const outerRadius = radius * accumulated / maxCount;
        context.fillStyle = speedBands[bandIndex].color;
        context.beginPath();
        context.arc(centerX, centerY, outerRadius, centerAngle - halfWidth, centerAngle + halfWidth);
        context.arc(centerX, centerY, innerRadius, centerAngle + halfWidth, centerAngle - halfWidth, true);
        context.closePath();
        context.fill();
      });
    });

    context.fillStyle = ink;
    context.font = "700 11px Inter, sans-serif";
    context.textAlign = "center";
    context.textBaseline = "middle";
    context.fillText("N", centerX, centerY - radius - 14);
    context.fillText("E", centerX + radius + 14, centerY);
    context.fillText("S", centerX, centerY + radius + 14);
    context.fillText(t("W"), centerX - radius - 14, centerY);

    if (total) {
      const dominantIndex = bins.reduce((best, bin, index) => bin.count > bins[best].count ? index : best, 0);
      const dominantPercent = Math.round(bins[dominantIndex].count / total * 100);
      context.fillStyle = "rgba(6, 24, 33, 0.88)";
      context.beginPath();
      context.arc(centerX, centerY, 23, 0, Math.PI * 2);
      context.fill();
      context.fillStyle = "#ffffff";
      context.font = "700 11px Inter, sans-serif";
      context.fillText(t(windDirections[dominantIndex]), centerX, centerY - 5);
      context.font = "700 9px Inter, sans-serif";
      context.fillText(`${dominantPercent}%`, centerX, centerY + 8);
    } else {
      context.fillStyle = muted;
      context.font = "10px Inter, sans-serif";
      context.fillText(t("No wind samples"), centerX, centerY);
    }

    const legendWidth = 180;
    const legendStart = centerX - legendWidth / 2;
    context.textAlign = "left";
    context.font = "700 9px Inter, sans-serif";
    speedBands.forEach((band, index) => {
      const x = legendStart + index * legendWidth / 4;
      context.fillStyle = band.color;
      context.fillRect(x, 262, 8, 8);
      context.fillStyle = muted;
      context.fillText(band.label, x + 11, 267);
    });
    context.textAlign = "center";
    context.fillText(metric.wind_speed?.unit || "mph", centerX, 283);
    canvas.windRoseSummary = {bins, total, hours};
  }

  function gaugeConfig(metric) {
    const values = (metric.series || []).map((point) => Number(point.value)).filter(Number.isFinite);
    const observedMin = values.length ? Math.min(...values) : 0;
    const observedMax = values.length ? Math.max(...values) : 100;
    const rainKeys = new Set([
      "rain_rate", "rain_increment", "rain_total", "rain_event",
      "rain_week", "rain_month", "rain_year", "rain_lifetime",
    ]);
    if (rainKeys.has(metric.key)) {
      const metricRain = metric.unit.startsWith("mm");
      const maximumsMm = {
        rain_rate: 100,
        rain_increment: 25,
        rain_total: 100,
        rain_event: 300,
        rain_week: 300,
        rain_month: 500,
        rain_year: 1500,
      };
      const observedMaxMm = metricRain ? observedMax : observedMax * 25.4;
      const maximumMm = maximumsMm[metric.key]
        || Math.max(1500, Math.ceil(observedMaxMm / 500) * 500);
      const maximum = metricRain ? maximumMm : maximumMm / 25.4;
      const oneMillimeter = metricRain ? 1 : 1 / 25.4;
      return [
        0,
        maximum,
        ["#d9f2ff", "#a9dcf5", "#6abce5", "#2c8fca", "#0d4f91"],
        [0, oneMillimeter / maximum, 0.1, 0.25, 0.5, 1],
      ];
    }
    // Sensorius temperature/humidity zones, shared by gauges and graph fills.
    // Convert the thresholds themselves so a unit change preserves every band.
    const zoned = (bounds, colors, convert = (value) => value) => {
      const converted = bounds.map(convert);
      const minimum = converted[0];
      const maximum = converted[converted.length - 1];
      return [minimum, maximum, colors, converted.map((value) => (value - minimum) / (maximum - minimum))];
    };
    if (["temperature", "feels_like", "indoor_temperature", "dew_point", "wind_chill", "heat_index"].includes(metric.key)) {
      return zoned([-20, 0, 10, 30, 40, 60],
        ["#0000ff", "#3399ff", "#66cc66", "#ffcc00", "#ff0000"],
        metric.unit === "°F" ? (value) => value * 9 / 5 + 32 : undefined);
    }
    if (["humidity", "indoor_humidity"].includes(metric.key)) {
      return zoned([0, 20, 30, 70, 80, 100],
        ["#bf9000", "#ffcc00", "#add8e6", "#66b2ff", "#0033cc"]);
    }
    if (metric.key === "vpd") {
      return zoned([0, 0.4, 0.8, 1.2, 1.6, 5],
        ["#0033cc", "#66cc66", "#03a603", "#3e803e", "#bf9000"]);
    }
    if (["pressure", "absolute_pressure", "indoor_pressure", "indoor_absolute_pressure"].includes(metric.key)) {
      return zoned([700, 1100], ["#add8e6"],
        metric.unit === "inHg" ? (value) => value / 33.8638866667 : undefined);
    }
    if (metric.key === "uv") {
      return zoned([0, 3, 6, 8, 11, 15], ["#66cc66", "#ffcc00", "#ffa500", "#ff0000", "#800080"]);
    }
    if (["wind_speed", "wind_gust", "daily_max_wind"].includes(metric.key)) {
      return zoned([0, 5, 15, 30, 50], ["#add8e6", "#66b2ff", "#3399ff", "#0033cc"],
        metric.unit === "km/h" ? (value) => value * 1.609344 : undefined);
    }
    if (metric.key === "solar_radiation") return [0, 1500, ["#add8e6"]];
    if (metric.key === "light_intensity") return [0, Math.max(100000, observedMax), ["#add8e6"]];
    const spread = Math.max(observedMax - observedMin, Math.abs(observedMax) * 0.2, 1);
    return [Math.min(0, observedMin - spread * 0.15), observedMax + spread * 0.2, ["#add8e6"]];
  }

  function drawMetricZones(context, metric, low, high, left, top, right, bottom) {
    const [minimum, maximum, colors, configuredStops] = gaugeConfig(metric);
    const stops = configuredStops || colors.map((_color, index) => index / colors.length).concat(1);
    colors.forEach((color, index) => {
      // Extend the outer colors beyond the dial range; never leave gaps for
      // outlying readings or the padding around a constant-value series.
      const lower = index === 0 ? low : Math.max(low, minimum + stops[index] * (maximum - minimum));
      const upper = index === colors.length - 1 ? high : Math.min(high, minimum + stops[index + 1] * (maximum - minimum));
      if (upper <= lower) return;
      const y = (value) => bottom - (value - low) / (high - low) * (bottom - top);
      context.fillStyle = color;
      context.fillRect(left, y(upper), right - left, y(lower) - y(upper));
    });
  }

  // Draw every dial in a square coordinate system. Its pivot and the CSS bezel
  // share the same center, regardless of tile width or display pixel density.
  function gaugeContext(canvas) {
    const context = canvas.getContext("2d");
    const size = Math.max(1, canvas.clientWidth || 260);
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(size * ratio);
    canvas.height = Math.round(size * ratio);
    context.scale(canvas.width / 300, canvas.height / 300);
    context.clearRect(0, 0, 300, 300);
    return context;
  }

  function drawMetricGauge(canvas, metric) {
    const context = gaugeContext(canvas);
    const styles = getComputedStyle(canvas);
    const ink = styles.getPropertyValue("--ink").trim() || "#eef8f4";
    const muted = styles.getPropertyValue("--muted").trim() || "rgba(235,247,240,.7)";
    const rainGauge = metric.key.startsWith("rain_");
    const rawValue = metric.current == null ? NaN : Number(metric.current);
    const value = rainGauge && Number.isFinite(rawValue) ? Math.max(0, rawValue) : rawValue;
    const [minimum, maximum, zones, configuredZoneStops] = gaugeConfig(metric);
    const zoneStops = configuredZoneStops || zones.map((_color, index) => index / zones.length).concat(1);
    const centerX = 150;
    const centerY = 150;
    const radius = 100;
    const start = Math.PI * 0.75;
    const end = Math.PI * 2.25;
    const angleFor = (number) => start + Math.max(0, Math.min(1, (number - minimum) / (maximum - minimum))) * (end - start);

    context.lineCap = "butt";
    context.lineWidth = 44;
    zones.forEach((color, index) => {
      context.strokeStyle = color;
      context.beginPath();
      context.arc(centerX, centerY, radius, start + (end - start) * zoneStops[index], start + (end - start) * zoneStops[index + 1]);
      context.stroke();
    });
    context.fillStyle = muted;
    context.font = "500 12px Inter, sans-serif";
    context.textAlign = "center";
    context.textBaseline = "middle";
    for (let index = 0; index <= 5; index += 1) {
      const tickValue = minimum + (maximum - minimum) * index / 5;
      const angle = angleFor(tickValue);
      context.save();
      context.translate(centerX + Math.cos(angle) * 137, centerY + Math.sin(angle) * 137);
      const rotation = angle + Math.PI / 2;
      context.rotate(rotation + (Math.cos(rotation) < 0 ? Math.PI : 0));
      context.fillText(Math.abs(tickValue) >= 100 ? Math.round(tickValue) : Number(tickValue.toFixed(1)), 0, 0);
      context.restore();
    }
    if (Number.isFinite(value)) {
      const needle = angleFor(value);
      context.fillStyle = ink;
      context.beginPath();
      context.moveTo(centerX + Math.cos(needle) * radius * 0.9, centerY + Math.sin(needle) * radius * 0.9);
      context.lineTo(centerX + Math.cos(needle + Math.PI / 2) * 6, centerY + Math.sin(needle + Math.PI / 2) * 6);
      context.lineTo(centerX + Math.cos(needle - Math.PI / 2) * 6, centerY + Math.sin(needle - Math.PI / 2) * 6);
      context.closePath();
      context.fill();
      context.fillStyle = ink;
      context.beginPath();
      context.arc(centerX, centerY, 7, 0, Math.PI * 2);
      context.fill();
    }
    context.fillStyle = ink;
    context.font = "700 15px Inter, sans-serif";
    context.fillText(metricValue(value, metric.decimals, metric.unit), centerX, 247);
  }

  function drawCompassGauge(canvas, metric) {
    const context = gaugeContext(canvas);
    const styles = getComputedStyle(canvas);
    const ink = styles.getPropertyValue("--ink").trim() || "#eef8f4";
    const line = styles.getPropertyValue("--line").trim() || "rgba(196,235,220,.28)";
    const centerX = 150;
    const centerY = 150;
    const radius = 114;
    context.fillStyle = "rgba(158, 214, 228, 0.5)";
    context.strokeStyle = line;
    context.lineWidth = 10;
    context.beginPath();
    context.arc(centerX, centerY, radius, 0, Math.PI * 2);
    context.fill();
    context.stroke();
    for (let degrees = 0; degrees < 360; degrees += 15) {
      const angle = (degrees - 90) * Math.PI / 180;
      const major = degrees % 45 === 0;
      context.strokeStyle = ink;
      context.lineWidth = major ? 2 : 1;
      context.beginPath();
      context.moveTo(centerX + Math.cos(angle) * (radius - (major ? 13 : 8)), centerY + Math.sin(angle) * (radius - (major ? 13 : 8)));
      context.lineTo(centerX + Math.cos(angle) * radius, centerY + Math.sin(angle) * radius);
      context.stroke();
    }
    context.fillStyle = ink;
    context.font = "700 16px Inter, sans-serif";
    context.textAlign = "center";
    [["N", 0], ["E", 90], ["S", 180], ["W", 270]].forEach(([label, degrees]) => {
      const angle = (degrees - 90) * Math.PI / 180;
      context.fillText(t(label), centerX + Math.cos(angle) * 53, centerY + Math.sin(angle) * 53 + 5);
    });
    const value = metric.current == null ? NaN : Number(metric.current);
    if (Number.isFinite(value)) {
      const angle = (value - 90) * Math.PI / 180;
      context.fillStyle = ink;
      context.beginPath();
      context.moveTo(centerX + Math.cos(angle) * 67, centerY + Math.sin(angle) * 67);
      context.lineTo(centerX + Math.cos(angle + Math.PI / 2) * 7 - Math.cos(angle) * 16, centerY + Math.sin(angle + Math.PI / 2) * 7 - Math.sin(angle) * 16);
      context.lineTo(centerX + Math.cos(angle - Math.PI / 2) * 7 - Math.cos(angle) * 16, centerY + Math.sin(angle - Math.PI / 2) * 7 - Math.sin(angle) * 16);
      context.closePath();
      context.fill();
      context.beginPath();
      context.arc(centerX, centerY, 8, 0, Math.PI * 2);
      context.fill();
    }
  }

  function persistMetricCardStyle(key, style) {
    const station = dashboardMetricStation;
    const patch = {styles: {[key]: style}};
    updateMetricDisplayDraft(station, patch);
    metricCardSave = metricCardSave.then(async () => {
      const formData = new FormData();
      formData.append("csrf_token", form.querySelector('input[name="csrf_token"]')?.value || "");
      formData.append("settings_pane", "appearance");
      formData.append("station_metric_display", JSON.stringify({[station]: patch}));
      try {
        const response = await mutationFetch(form.action, {method: "POST", body: formData});
        if (!response.ok) return;
        savedMetricDisplays[station] = mergeMetricDisplay(savedMetricDisplays[station], patch);
        const draft = metricDisplayDrafts[station];
        if (draft?.styles?.[key] === style) {
          delete draft.styles[key];
          if (!Object.keys(draft.styles).length) delete draft.styles;
          if (!Object.keys(draft).length) delete metricDisplayDrafts[station];
          syncMetricDisplayInput();
        }
      } catch (_error) {
        // The card has already changed locally; the next Appearance save retries it.
      }
    });
  }

  function createMetricCard(metric, generatedAt, timezoneName) {
    const card = document.createElement("article");
    card.className = "glass-card weather-metric-card";
    card.dataset.metricKey = metric.key;
    card.tabIndex = 0;
    card.setAttribute("role", "button");
    const heading = document.createElement("header");
    const titleBlock = document.createElement("div");
    const eyebrow = document.createElement("p");
    const title = document.createElement("h3");
    const current = document.createElement("strong");
    eyebrow.className = "eyebrow";
    current.className = "metric-current";
    titleBlock.append(eyebrow, title);
    heading.append(titleBlock, current);
    const canvas = document.createElement("canvas");
    canvas.setAttribute("role", "img");
    const stats = document.createElement("dl");
    stats.className = "weather-metric-stats";
    const statElements = [t("Min"), t("Avg"), t("Max")].map((label) => {
      const item = document.createElement("div");
      const term = document.createElement("dt");
      const definition = document.createElement("dd");
      const time = document.createElement("time");
      term.textContent = label;
      item.append(term, definition, time);
      stats.append(item);
      return {term, definition, time};
    });
    const visual = document.createElement("div");
    visual.className = "metric-visual";
    visual.append(canvas);
    card.append(heading, visual, stats);

    const isWindRose = metric.key === "wind_dir" && metric.wind_speed;
    let displayStyle = metricStyle(metricDisplayFor(dashboardMetricStation), metric.key);

    function updateStats(displayedMetric, hours) {
      const statsByHours = displayedMetric.stats_by_hours;
      const exactStats = statsByHours?.[String(hours)] || (!statsByHours && hours === 24 ? displayedMetric.stats : null);
      if (exactStats) {
        [[exactStats.min, exactStats.min_at], [exactStats.avg, null], [exactStats.max, exactStats.max_at]].forEach(([value, timestamp], index) => {
          statElements[index].term.textContent = isWindRose ? t("{hours}h {stat}", {hours, stat: [t("Min"), t("Avg"), t("Max")][index]}) : [t("Min"), t("Avg"), t("Max")][index];
          statElements[index].definition.textContent = metricValue(value, displayedMetric.decimals, displayedMetric.unit);
          statElements[index].time.textContent = timestamp ? metricTime(timestamp, timezoneName) : "";
          statElements[index].time.dateTime = timestamp || "";
        });
        return;
      }
      if (statsByHours) return;
      const end = metricDate(generatedAt).getTime();
      const start = end - hours * 60 * 60 * 1000;
      const points = (displayedMetric.series || []).map((point) => ({
        timestamp: point.timestamp,
        value: Number(point.value ?? point.speed),
      })).filter((point) => Number.isFinite(point.value) && metricDate(point.timestamp).getTime() >= start);
      if (!points.length) return;
      const minimum = points.reduce((best, point) => point.value < best.value ? point : best);
      const maximum = points.reduce((best, point) => point.value > best.value ? point : best);
      const average = points.reduce((sum, point) => sum + point.value, 0) / points.length;
      [[minimum.value, minimum.timestamp], [average, null], [maximum.value, maximum.timestamp]].forEach(([value, timestamp], index) => {
        statElements[index].term.textContent = isWindRose ? t("{hours}h {stat}", {hours, stat: [t("Min"), t("Avg"), t("Max")][index]}) : [t("Min"), t("Avg"), t("Max")][index];
        statElements[index].definition.textContent = metricValue(value, displayedMetric.decimals, displayedMetric.unit);
        statElements[index].time.textContent = timestamp ? metricTime(timestamp, timezoneName) : "";
        statElements[index].time.dateTime = timestamp || "";
      });
    }

    function render() {
      const hours = displayStyle === "graph6hr" ? 6 : 24;
      const gaugeMode = displayStyle === "gauge";
      const displayedMetric = isWindRose && !gaugeMode ? metric.wind_speed : metric;
      eyebrow.textContent = gaugeMode ? t("Gauge") : t("{hours}hr graph", {hours});
      title.textContent = isWindRose ? (gaugeMode ? t("Wind direction") : t("{hours}-hour Wind-Rose", {hours})) : metric.label;
      current.textContent = metricValue(displayedMetric.current, displayedMetric.decimals, displayedMetric.unit);
      visual.classList.toggle("is-gauge", gaugeMode);
      visual.classList.toggle("is-round", gaugeMode || Boolean(isWindRose));
      canvas.className = `weather-metric-graph${gaugeMode ? " weather-metric-gauge" : isWindRose ? " wind-rose-graph" : ""}`;
      canvas.setAttribute("aria-label", gaugeMode
        ? t("Gauge for {title}", {title: title.textContent})
        : isWindRose ? t("{hours}-hour wind rose with wind-speed bands", {hours})
          : t("{hours}-hour graph of {metric}", {hours, metric: metric.label}));
      card.setAttribute("aria-label", t("{title}, {style}. Click to change display style.", {title: title.textContent, style: eyebrow.textContent}));
      updateStats(displayedMetric, gaugeMode ? 24 : hours);
      if (gaugeMode) {
        if (isWindRose) drawCompassGauge(canvas, metric);
        else drawMetricGauge(canvas, metric);
      } else if (isWindRose) {
        drawWindRose(canvas, metric, generatedAt, hours);
      } else {
        drawMetricGraph(canvas, metric, generatedAt, timezoneName, hours);
      }
    }

    function cycleDisplayStyle() {
      displayStyle = displayStyle === "graph24hr" ? "graph6hr" : displayStyle === "graph6hr" ? "gauge" : "graph24hr";
      render();
      persistMetricCardStyle(metric.key, displayStyle);
    }

    card.addEventListener("themechange", render);
    card.addEventListener("click", cycleDisplayStyle);
    card.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      cycleDisplayStyle();
    });
    canvas.addEventListener("mousemove", (event) => {
      const summary = canvas.windRoseSummary;
      if (!summary?.total || displayStyle === "gauge") return;
      const rect = canvas.getBoundingClientRect();
      const angle = (Math.atan2((event.clientY - rect.top) * 300 / rect.height - 150, (event.clientX - rect.left) * 300 / rect.width - 150) + Math.PI / 2 + Math.PI * 2) % (Math.PI * 2);
      const index = Math.round(angle / (Math.PI / 8)) % 16;
      const bin = summary.bins[index];
      const percent = Math.round(bin.count / summary.total * 100);
      const average = bin.count ? (bin.speedTotal / bin.count).toFixed(1) : "0.0";
      canvas.title = t("{hours} Hours wind rose — {direction} {percent}% — average {average} {unit}", {
        hours: summary.hours, direction: t(windDirections[index]), percent, average, unit: metric.wind_speed.unit,
      });
    });
    requestAnimationFrame(render);
    if (window.ResizeObserver) new ResizeObserver(render).observe(canvas);
    return card;
  }

  const weatherHistory = document.getElementById("weather-history");
  const weatherMetricGrid = weatherHistory?.querySelector("[data-weather-metric-grid]");
  const expansionToggle = weatherHistory?.querySelector("[data-toggle-weather-metrics]");
  const legacyExpansionKey = "caelus.weatherMetricsExpanded";
  const expansionStorageKey = `${legacyExpansionKey}.${dashboardMetricStation}`;
  let metricsExpanded = false;
  try {
    metricsExpanded = (window.localStorage.getItem(expansionStorageKey) ??
      window.localStorage.getItem(legacyExpansionKey)) === "true";
  } catch (_error) {
    // Use the default when browser storage is unavailable.
  }

  function updateMetricExpansion() {
    if (!expansionToggle || !weatherMetricGrid) return;
    const columns = Number(getComputedStyle(weatherMetricGrid).getPropertyValue("--metric-columns"));
    const cards = weatherMetricGrid.querySelectorAll(".weather-metric-card");
    cards.forEach((card, index) => {
      card.hidden = !metricsExpanded && index >= columns;
    });
    expansionToggle.hidden = cards.length <= columns;
    expansionToggle.setAttribute("aria-expanded", String(metricsExpanded));
    expansionToggle.setAttribute("aria-label", metricsExpanded ? t("Show fewer weather sensor metrics") : t("Show all weather sensor metrics"));
    expansionToggle.querySelector("span").textContent = metricsExpanded ? "▼" : "▶";
  }

  expansionToggle?.addEventListener("click", () => {
    metricsExpanded = !metricsExpanded;
    updateMetricExpansion();
    try {
      window.localStorage.setItem(expansionStorageKey, String(metricsExpanded));
    } catch (_error) {
      // The expansion state still lasts until the page closes.
    }
  });
  window.addEventListener("resize", updateMetricExpansion);

  async function loadWeatherHistory() {
    if (!weatherMetricGrid) return;
    try {
      const response = await fetch(stationUrl("/api/metrics/24h"), {cache: "no-store"});
      if (!response.ok) throw new Error("history unavailable");
      const payload = await response.json();
      const metrics = Array.isArray(payload.metrics) ? payload.metrics : [];
      weatherMetricGrid.replaceChildren();
      if (!metrics.length) {
        const empty = document.createElement("p");
        empty.className = "metric-loading";
        empty.textContent = t("No valid sensor readings have been stored in the last 24 hours.");
        weatherMetricGrid.append(empty);
        updateMetricExpansion();
        return;
      }
      const timezoneName = payload.timezone || weatherHistory.dataset.timezone || "UTC";
      metrics.forEach((metric) => {
        weatherMetricGrid.append(createMetricCard({...metric, label: t(metric.label)}, payload.generated_at, timezoneName));
      });
    } catch (_error) {
      const error = document.createElement("p");
      error.className = "metric-loading metric-error";
      error.textContent = t("The 24-hour weather history could not be loaded.");
      weatherMetricGrid.replaceChildren(error);
    }
    updateMetricExpansion();
  }

  loadWeatherHistory();

  function renderSensorOnlineStatus(status) {
    const battery = ["OK", "LOW"].includes(status?.station?.battery_status) ? status.station.battery_status : "UNKNOWN";
    const batteryElement = document.querySelector("[data-battery-status]");
    if (batteryElement) {
      const batteryText = t({OK: "Ok", LOW: "Replace", UNKNOWN: "Unknown"}[battery]);
      const batteryLabel = t("Battery Status {status}", {status: batteryText});
      batteryElement.dataset.batteryStatus = battery;
      batteryElement.querySelector("[data-battery-label]").textContent = batteryText;
      batteryElement.setAttribute("aria-label", batteryLabel);
      batteryElement.title = batteryLabel;
    }
    const indicator = document.querySelector("[data-sensor-online-status]");
    const label = indicator?.querySelector("[data-sensor-online-label]");
    if (!indicator || !label) return;
    const online = status?.enabled === true && status?.state === "online";
    indicator.classList.toggle("is-online", online);
    label.textContent = online ? t("Online") : status?.state === "offline" ? t("Offline") : t("Standing by");
    indicator.title = label.textContent;
  }

  async function refreshSensorOnlineStatus() {
    try {
      const response = await fetch(stationUrl("/api/station/status"), {cache: "no-store"});
      if (!response.ok) throw new Error("gateway status unavailable");
      renderSensorOnlineStatus(await response.json());
    } catch (_error) {
      renderSensorOnlineStatus({state: "offline"});
    }
  }

  refreshSensorOnlineStatus();

  function renderCurrentReading(reading, observationTime) {
    document.querySelectorAll("[data-reading-field]").forEach((element) => {
      const value = reading?.[element.dataset.readingField];
      element.textContent = value == null ? "—"
        : `${displayNumber(value, {maximumFractionDigits: 3, useGrouping: false})}${element.dataset.readingSuffix || ""}`;
    });
    const observationStatus = document.querySelector("[data-observation-status]");
    if (observationStatus) {
      if (reading?.timestamp) {
        const time = document.createElement("time");
        time.dateTime = String(reading.timestamp);
        time.textContent = displayDate(metricDate(reading.timestamp), t(observationTime || "—"), {
          timeZone: body.dataset.stationTimezone, dateStyle: "medium", timeStyle: "short",
        });
        observationStatus.replaceChildren(time);
      } else {
        observationStatus.textContent = "—";
      }
    }

  }

  async function refreshEcowittDashboard() {
    if (document.hidden) return;
    try {
      const response = await fetch(stationUrl("/api/readings/current"), {cache: "no-store"});
      if (!response.ok) throw new Error("current reading unavailable");
      const payload = await response.json();
      Object.entries(payload.display_units || {}).forEach(([field, unit]) => {
        const element = document.querySelector(`[data-reading-field="${field}"]`);
        if (element && field !== "temperature") element.dataset.readingSuffix = unit ? ` ${unit}` : "";
        const unitElement = document.querySelector(`[data-reading-unit="${field}"]`);
        if (unitElement) unitElement.textContent = unit;
      });
      renderCurrentReading(payload.reading, payload.latest_observation_time);
      setDashboardRefreshInterval(Number(payload.poll_interval_seconds), false);
    } catch (_error) {
      // Keep the last displayed reading when a transient refresh fails.
    }
    await refreshSensorOnlineStatus();
    await loadWeatherHistory();
    if (graphDialog?.open && renderedGraphPayload) {
      await renderSelectedFullGraph({silent: true});
    }
  }

  let dashboardRefreshTimer = null;
  let dashboardRefreshSeconds = 0;
  function setDashboardRefreshInterval(seconds, restart = true) {
    const safeSeconds = Math.min(3600, Math.max(60, Number(seconds) || 300));
    if (!restart && safeSeconds === dashboardRefreshSeconds) return;
    dashboardRefreshSeconds = safeSeconds;
    if (dashboardRefreshTimer) window.clearInterval(dashboardRefreshTimer);
    dashboardRefreshTimer = window.setInterval(refreshEcowittDashboard, safeSeconds * 1000);
  }
  setDashboardRefreshInterval(Number(body.dataset.pollIntervalSeconds));

  async function translateProviderText(button, source, alertId, expires) {
    button.disabled = true;
    const status = document.createElement("p");
    status.setAttribute("role", "status");
    status.textContent = t("Translating…");
    button.after(status);
    try {
      const data = new FormData();
      data.set("csrf_token", form.elements.csrf_token.value);
      if (alertId) data.set("alert_id", alertId);
      const response = await fetch("/api/forecast/translation", {method: "POST", body: data});
      if (!response.ok) throw new Error();
      const {source: original, translation} = await response.json();
      if (!button.isConnected || (expires && Date.now() >= Date.parse(expires))) return;
      const fields = Object.keys(source);
      const normalized = value => value.replace(/\r\n?/g, "\n");
      if (fields.some(field => normalized(source[field]) !== normalized(original[field])
        || (source[field] && !translation[field]))) throw new Error();
      status.textContent = t("Machine translation");
      const translated = document.createElement("div");
      translated.className = "weather-translation";
      for (const field of fields) {
        if (!translation[field]) continue;
        const paragraph = document.createElement("p");
        paragraph.textContent = translation[field];
        translated.append(paragraph);
      }
      status.after(translated);
      button.hidden = true;
    } catch (_error) {
      status.textContent = t("Weather translation is unavailable.");
      button.disabled = false;
      button.addEventListener("click", () => status.remove(), {once: true});
    }
  }

  const forecastPanel = document.querySelector('[data-forecast-provider]');
  forecastPanel?.querySelector("[data-translate-narrative]")?.addEventListener("click", (event) => {
    const narrative = forecastPanel.querySelector("[data-forecast-narrative]")?.textContent;
    if (narrative) translateProviderText(event.currentTarget, {narrative});
  });
  if (forecastPanel?.dataset.forecastProvider === 'us') {
    const notification = forecastPanel.querySelector('[data-severe-weather]');
    const daily = forecastPanel.querySelector('[data-today-forecast]');
    let alertData = JSON.parse(document.getElementById('nwsAlertData').textContent);
    let alertSignature = null;
    let alertsInFlight = false;
    function renderSevereWeather() {
      const now = Date.now();
      const alerts = (alertData.alerts || []).filter(alert =>
        Date.parse(alert.effective) <= now && now < Date.parse(alert.expires));
      notification.hidden = !alerts.length;
      daily.hidden = !!alerts.length;
      const signature = JSON.stringify([alerts, alertData.alerts_stale]);
      if (signature === alertSignature) return;
      alertSignature = signature;
      const list = notification.querySelector('[data-alert-list]');
      list.replaceChildren();
      notification.querySelector('[data-alert-status]').hidden = !alertData.alerts_stale;
      const formatTime = value => new Date(value).toLocaleString(displayRegion, {
        calendar: 'gregory', timeZone: forecastPanel.dataset.timezone || 'UTC', timeZoneName: 'short',
      });
      alerts.forEach(alert => {
        const article = document.createElement('article');
        article.className = 'severe-weather-alert';
        const add = (tag, content, className = '', language = '') => {
          if (!content) return;
          const element = document.createElement(tag);
          element.textContent = content;
          element.className = className;
          if (language) {
            element.lang = language;
            if (language === "en") element.dir = "ltr";
          }
          article.append(element);
        };
        add('h3', alert.event, '', 'en');
        add('p', alert.headline, '', 'en');
        add('p', `${t(alert.severity)} · ${alert.senderName}`, 'alert-meta');
        add('p', alert.areaDesc, '', 'en');
        add('p', t("Effective {start} · Until {end}", {start: formatTime(alert.effective), end: formatTime(alert.expires)}), 'alert-meta');
        add('p', alert.description, 'alert-description', 'en');
        add('p', alert.instruction, 'alert-instruction', 'en');
        if (translateWeather && alert.id) {
          const button = document.createElement("button");
          button.type = "button";
          button.className = "button-secondary";
          button.textContent = t("Translate alert");
          button.addEventListener("click", () => translateProviderText(button, {
            event: alert.event, headline: alert.headline,
            description: alert.description, instruction: alert.instruction,
          }, alert.id, alert.expires));
          article.append(button);
        }
        list.append(article);
      });
    }
    async function refreshSevereWeather() {
      renderSevereWeather();
      if (document.hidden || alertsInFlight) return;
      alertsInFlight = true;
      try {
        const response = await fetch('/api/forecast', {cache: 'no-store'});
        if (!response.ok) throw new Error('Alert refresh unavailable');
        const payload = await response.json();
        if (!Array.isArray(payload.alerts)) throw new Error('Alert data unavailable');
        alertData = payload.provider === 'us' ? payload : {alerts: []};
      } catch (_error) {
        alertData.alerts_stale = true;
      } finally {
        alertsInFlight = false;
        renderSevereWeather();
      }
    }
    renderSevereWeather();
    window.setInterval(refreshSevereWeather, 60 * 1000);
    // Expiry is enforced locally even when the connection is down.
    window.setInterval(renderSevereWeather, 1000);
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) refreshSevereWeather();
    });
  }

  let forecastRefreshDue = false;
  function resumeDeferredForecastRefresh() {
    if (forecastRefreshDue && !document.hidden && !dashboardEditingIsActive()) {
      window.setTimeout(refreshForecastOnTheHour, 0);
    }
  }

  async function refreshForecastOnTheHour() {
    if (document.hidden || dashboardEditingIsActive()) {
      forecastRefreshDue = true;
      return;
    }
    forecastRefreshDue = false;
    try {
      await fetch("/api/forecast?force=true", {cache: "no-store"});
    } finally {
      if (dashboardEditingIsActive()) {
        forecastRefreshDue = true;
      } else {
        window.location.reload();
      }
    }
  }

  function scheduleForecastRefresh() {
    const now = new Date();
    const nextHour = new Date(now);
    nextHour.setMinutes(60, 1, 0);
    window.setTimeout(refreshForecastOnTheHour, nextHour.getTime() - now.getTime());
  }
  scheduleForecastRefresh();

  async function refreshAstronomy() {
    if (document.hidden) return;
    try {
      const response = await fetch("/api/astronomy", {cache: "no-store"});
      if (!response.ok) return;
      const moon = await response.json();
      const lunarDate = document.getElementById("lunarDate");
      lunarDate.dateTime = moon.calendar_date;
      lunarDate.textContent = moon.calendar_date_label;
      renderLocalMoon(moon);
      updatePhaseTimeline(moon.previous_phases || [], moon.upcoming_phases || []);
      document.getElementById("currentMoonName").textContent = t(moon.name);
      document.getElementById("currentMoonIllumination").textContent = `${moon.illumination}%`;
      document.getElementById("currentMoonAge").textContent = displayNumber(moon.age_days);
      document.getElementById("moonLocalView").textContent = moon.moon_altitude == null
        ? t("Observer-local orientation")
        : t("Observer-local orientation · {angle}° altitude{below}", {
          angle: displayNumber(moon.moon_altitude), below: moon.moon_altitude < 0 ? " " + t("(below horizon)") : "",
        });
      updateLunarEventTimeline(moon);
      document.getElementById("mapSunriseTime").textContent = displayClock(moon.sunrise, moon.sunrise_display || formatSolarTime(moon.sunrise));
      document.getElementById("mapSunsetTime").textContent = displayClock(moon.sunset, moon.sunset_display || formatSolarTime(moon.sunset));
      document.getElementById("solarNoonTime").textContent = displayClock(moon.solar_noon, moon.solar_noon_display || formatSolarTime(moon.solar_noon));
      document.getElementById("daylightDuration").textContent = moon.daylight_duration;
      document.getElementById("nextSeasonLabel").textContent = t(moon.next_season_label ?? "—");
      const nextSeasonDate = document.getElementById("nextSeasonDate");
      nextSeasonDate.textContent = displayDate(moon.next_season_at?.slice(0, 10), moon.next_season_date ?? "—", {timeZone: "UTC", dateStyle: "medium"});
      nextSeasonDate.setAttribute("datetime", moon.next_season_at || "");
      const eclipseList = document.getElementById("nextEclipseList");
      eclipseList.replaceChildren();
      const eclipses = Array.isArray(moon.next_eclipses) ? moon.next_eclipses.slice(0, 3) : [];
      if (!eclipses.length) {
        const emptyItem = document.createElement("li");
        emptyItem.className = "eclipse-empty";
        emptyItem.textContent = moon.eclipse_calculation_available
          ? t("No visible eclipses for the next 12 months")
          : t("Eclipse calculations unavailable · rerun the Caelus installer");
        eclipseList.append(emptyItem);
      } else {
        eclipses.forEach((eclipse) => {
          const item = document.createElement("li");
          const kind = document.createElement("strong");
          const date = document.createElement("time");
          kind.textContent = t(eclipse.kind || "Eclipse");
          date.textContent = displayDate(eclipse.at?.slice(0, 10), eclipse.date || "—", {timeZone: "UTC", dateStyle: "medium"});
          date.setAttribute("datetime", eclipse.at || "");
          item.append(kind, date);
          eclipseList.append(item);
        });
      }
      document.getElementById("sunState").textContent = moon.sun_is_up ? t("Sun above horizon") : t("Sun below horizon");
      updateDaylightTrack(moon.daylight_progress);
      document.getElementById("lunarUpdated").textContent = t("Updated {time} UTC", {time: moon.updated_at.slice(11, 16)});
      renderSelectedLunarView();
    } catch (_error) {
      return;
    }
  }

  window.setInterval(refreshAstronomy, 5 * 60 * 1000);
  document.addEventListener("visibilitychange", () => {
    refreshAstronomy();
    refreshEcowittDashboard();
    if (!document.hidden) {
      refreshStationConnections();
      if (forecastRefreshDue) refreshForecastOnTheHour();
    }
  });
  try {
    const saved = JSON.parse(sessionStorage.getItem("caelus-settings-return") || "null");
    sessionStorage.removeItem("caelus-settings-return");
    if (saved) {
      const disclosures = form.querySelectorAll("details:not([data-announcement-disclosure], [data-announcement-station])");
      saved.disclosures?.forEach((open, index) => {
        if (disclosures[index]) disclosures[index].open = open === true;
      });
      saved.controls.forEach((draft) => {
        form.querySelectorAll("input, select, textarea").forEach((control) => {
          if (control.name !== draft.name) return;
          if (control.type === "radio") {
            if (control.value === draft.value) control.checked = draft.checked;
          } else {
            control.value = draft.value;
            if (control.type === "checkbox") control.checked = draft.checked;
          }
        });
      });
      if (Array.from(metricDisplayStation.options).some((option) => (
        option.value === saved.metricStation && !option.disabled
      ))) metricDisplayStation.value = saved.metricStation;
      metricDisplayDrafts = JSON.parse(metricDisplayInput.value || "{}");
      renderMetricDisplayControls();
      // originalTheme remains the persisted theme for cancel-time restoration.
      dialog.showModal();
      body.classList.add("modal-open");
      syncArchiveDestinationFields();
      activatePane(saved.pane, true);
      applyThemeInput(themeInputs().find((input) => input.checked));
      showToast(settingsStatus, t(paneSavedMessages[saved.pane] || "Settings saved."));
    }
  } catch (_error) {
    // A blocked or stale session store must not prevent dashboard use.
  }
  if (announcementValue) {
    JSON.parse(announcementValue.value).forEach(appendAnnouncement);
    syncAnnouncements();
  }
  if (voiceSelect) clearVoicePreview();
})();

(function () {
  let historyTimer;
  let historyInFlight = false;
  let historyStopped = false;
  async function refreshHistoricalAverages() {
    if (historyInFlight || historyStopped) return;
    clearTimeout(historyTimer);
    let delay = 300000;
    historyInFlight = true;
    try {
      if (!document.hidden && document.querySelector('[data-weather-history]')) {
        const response = await fetch('/api/weather-climate', { cache: 'no-store', signal: AbortSignal.timeout(10000) });
        if (!response.ok) throw new Error('Historical statistics unavailable');
        const payload = await response.json();
        renderHistoricalAverages(payload);
        if (payload.status === 'warming') delay = 3000;
      }
    } catch (_) {
      renderHistoricalAverages({ status: 'unavailable' });
    } finally {
      historyInFlight = false;
      if (!historyStopped) historyTimer = setTimeout(refreshHistoricalAverages, delay);
    }
  }

  function renderHistoricalAverages(payload) {
    const row = document.querySelector('[data-weather-history]');
    if (!row) return;
    const ready = payload.status === 'ready';
    const imperial = row.dataset.unitSystem === 'imperial';
    const averages = ready ? payload.averages || {} : {};
    const format = (value, factor, offset, digits, unit) => Number.isFinite(value)
      ? displayNumber(value * factor + offset, {
        minimumFractionDigits: digits, maximumFractionDigits: digits, useGrouping: false,
      }) + unit : '—';
    const statistics = (field, ...units) => ready
      ? ['min', 'max', 'avg'].map(stat => {
        const key = stat === 'avg' ? field : `${field}_${stat}`;
        const year = averages[`${key}_year`];
        const suffix = stat !== 'avg' && Number.isFinite(averages[key]) && Number.isInteger(year) ? ` (${year})` : '';
        return `${t(stat[0].toUpperCase() + stat.slice(1))} ${format(averages[key], ...units)}${suffix}`;
      }).join('\n')
      : '—';
    const values = {
      temperature_c: statistics('temperature_c', imperial ? 1.8 : 1, imperial ? 32 : 0, 1, imperial ? '°F' : '°C'),
      humidity_pct: statistics('humidity_pct', 1, 0, 0, '%'),
      wind_kmh: statistics('wind_kmh', imperial ? 1 / 1.609344 : 1, 0, 1, imperial ? ' mph' : ' km/h'),
      rain_mm: statistics('rain_mm', imperial ? 1 / 25.4 : 1, 0, imperial ? 2 : 1, imperial ? ' in' : ' mm'),
    };
    row.querySelectorAll('[data-history-value]').forEach(node => { node.textContent = values[node.dataset.historyValue]; });
    row.dataset.status = payload.status;
    const dateParts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(payload.date || '');
    const monthNames = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    const englishDate = dateParts && monthNames[Number(dateParts[2]) - 1]
      ? `${dateParts[3]}-${monthNames[Number(dateParts[2]) - 1]}` : '';
    const regionDate = displayDate(payload.date, englishDate, {timeZone: "UTC", month: "short", day: "numeric"});
    row.querySelector('.forecast-history-label').textContent = ready && payload.baseline && regionDate
      ? t("Historical Min, Max, Avg {baseline} for {date}", {baseline: payload.baseline, date: regionDate})
      : t(payload.status === "warming" ? "Historical Min, Max, Avg since 1991 · loading" : "Historical Min, Max, Avg since 1991 · unavailable");
    if (ready && payload.stale) row.querySelector('.forecast-history-label').textContent += t(' · cached');
    row.title = ready
      ? t("Historical minimum, maximum, and average for the same calendar date as {date} across available years, using history from {start} through {end} at the station location ({samples} samples). Open-Meteo / ERA5. Min/max are extrema across historical daily lows/highs; Years identify when each extreme occurred (earliest year for ties). Avg is the mean of daily averages. Rain uses daily totals including dry days, not probabilities.", {
        date: payload.date, start: payload.start_date || "1991-01-01",
        end: payload.end_date || t("the latest available date"), samples: averages.samples || t("available"),
      })
      : t(payload.status === "warming" ? "Historical statistics are loading" : "Historical statistics are unavailable");
  }
  refreshHistoricalAverages();
  window.addEventListener('pagehide', () => { historyStopped = true; clearTimeout(historyTimer); });
  window.addEventListener('pageshow', event => { if (event.persisted) { historyStopped = false; refreshHistoricalAverages(); } });
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) refreshHistoricalAverages();
  });

})();
