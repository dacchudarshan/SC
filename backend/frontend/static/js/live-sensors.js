import {
  apiRequest,
  notifyUser,
  showApiError,
} from "./auth-client.js?v=notifications-v1";
import {
  deviceConnection,
  latestReadingByLocker,
  lockerAvailability,
  readingTimestampMs,
} from "./sensor-data.js";
import { formatTimestamp } from "./time.js";

const page = document.querySelector("[data-live-sensors]");
const panel = page.querySelector(".admin-overview-telemetry");
const rowsElement = page.querySelector("[data-sensor-rows]");
const summaryElement = page.querySelector("[data-sensor-summary]");
const connectionElement = page.querySelector("[data-sensor-connection]");
const streamStatusElement = page.querySelector("[data-sensor-stream-status]");
const errorElement = page.querySelector("[data-sensor-error]");
const observerPanel = page.querySelector("[data-observer-panel]");
const localObserverElement = page.querySelector("[data-local-observer]");
const cloudObserverElement = page.querySelector("[data-cloud-observer]");
const observerErrorElement = page.querySelector("[data-observer-error]");
const manualForm = page.querySelector("[data-manual-reading]");
const manualError = page.querySelector("[data-manual-error]");
const manualSuccess = page.querySelector("[data-manual-success]");
const manualHistory = page.querySelector("[data-manual-history]");
const lockerOptions = page.querySelector("[data-locker-options]");
let lockers = [];
let readings = [];
let loadInProgress = false;
let refreshTimer = null;
let observerRefreshTimer = null;
let sensorSocketRefreshTimer = null;
let lastSensorLoadError = "";
let lastObserverError = "";
const FIVE_LOCKER_CODES = new Set(["001", "002", "003", "004", "005"]);

function formattedTimestamp(value) {
  return value ? formatTimestamp(value) : "UNAVAILABLE";
}

function lockerReadingId(locker) {
  const digits = String(locker.code || "").replace(/^LOCKER_/i, "");
  return `LOCKER_${digits.padStart(3, "0")}`;
}

function cell(row, value, className = "") {
  const item = document.createElement("td");
  item.textContent = value;
  if (className) item.className = className;
  row.append(item);
}

function statusClass(value) {
  return String(value).toLowerCase().replace(/[^a-z0-9-]+/g, "-");
}

function statusCell(row, value) {
  const item = document.createElement("td");
  const badge = document.createElement("span");
  badge.className = `status ${statusClass(value)}`;
  badge.textContent = value;
  item.append(badge);
  row.append(item);
}

function readingsForLockers() {
  const deviceReadings = readings.filter(reading => (
    ["PHYSICAL", "PICO_W", "WOKWI_SIMULATED"].includes(reading.source)
  ));
  const latestDevice = latestReadingByLocker(deviceReadings);
  return lockers.map(locker => {
    const id = lockerReadingId(locker);
    const device = latestDevice.get(id)?.reading || null;
    const connection = deviceConnection(device);
    return {
      id,
      selected: device,
      device,
      connection,
      availability: lockerAvailability(device, connection),
    };
  });
}

function renderRows() {
  const now = Date.now();
  const models = readingsForLockers();
  const live = models.filter(item => item.connection === "LIVE").length;
  const stale = models.filter(item => item.connection === "STALE").length;
  const faults = models.filter(item => (
    item.connection === "LIVE"
    && item.device
    && (item.device.ultrasonic_status !== "HEALTHY" || item.device.magnetic_status !== "HEALTHY")
  )).length;
  summaryElement.textContent = `${live} live · ${stale} stale · ${faults} sensor faults · refreshes every 5 seconds`;
  connectionElement.textContent = live ? "Telemetry live" : "Not Connected";
  connectionElement.className = `status ${live ? "healthy" : "fault"}`;
  rowsElement.replaceChildren();

  for (const item of models) {
    const reading = item.selected;
    const row = document.createElement("tr");
    const distance = Number(reading?.distance_cm);
    const distanceText = Number.isFinite(distance) ? `${distance.toFixed(1)} cm` : "UNAVAILABLE";
    const source = reading?.source || "No Reading";
    const timestamp = reading?.received_at || reading?.timestamp;
    const timestampMs = readingTimestampMs(reading);
    const stillCurrent = item.connection === "LIVE" && timestampMs !== null && now - timestampMs < 15_000;
    const ultrasonic = stillCurrent ? reading?.ultrasonic_status || "UNAVAILABLE" : "UNAVAILABLE";
    const magnetic = stillCurrent ? reading?.magnetic_status || "UNAVAILABLE" : "UNAVAILABLE";
    const health = stillCurrent
      ? reading?.overall_health || (ultrasonic === "HEALTHY" && magnetic === "HEALTHY" ? "HEALTHY" : "FAULT")
      : item.connection === "STALE" ? "STALE" : "UNAVAILABLE";
    const door = reading?.door_status || "UNAVAILABLE";
    const parcel = !reading
      ? "UNAVAILABLE"
      : reading.ultrasonic_status !== "HEALTHY"
        || !Number.isFinite(distance) || distance < 2 || distance > 400
        ? "UNKNOWN"
        : distance <= 15 ? "DETECTED" : "NOT DETECTED";
    cell(row, item.id);
    cell(row, distanceText);
    cell(row, door);
    cell(row, ultrasonic);
    cell(row, magnetic);
    statusCell(row, item.availability);
    cell(row, parcel);
    statusCell(row, health);
    statusCell(row, item.connection);
    cell(row, formattedTimestamp(timestamp));
    cell(row, source);
    rowsElement.append(row);
  }
  panel.setAttribute("aria-busy", "false");
}

function renderManualHistory() {
  const manual = readings
    .filter(reading => reading.source === "MANUAL")
    .sort((left, right) => (readingTimestampMs(right) || 0) - (readingTimestampMs(left) || 0))
    .slice(0, 20);
  manualHistory.replaceChildren();
  if (!manual.length) {
    const row = document.createElement("tr");
    cell(row, "No manual sensor readings have been recorded.");
    const message = row.firstElementChild;
    message.colSpan = 8;
    manualHistory.append(row);
    return;
  }
  for (const reading of manual) {
    const row = document.createElement("tr");
    const distance = Number(reading.distance_cm);
    cell(row, reading.locker_id || "UNAVAILABLE");
    cell(row, Number.isFinite(distance) ? `${distance.toFixed(1)} cm` : "UNAVAILABLE");
    cell(row, reading.door_status || "UNAVAILABLE");
    cell(row, reading.ultrasonic_status || "UNAVAILABLE");
    cell(row, reading.magnetic_status || "UNAVAILABLE");
    cell(row, reading.overall_health || "UNKNOWN");
    cell(row, "MANUAL");
    cell(row, formattedTimestamp(reading.timestamp || reading.received_at));
    manualHistory.append(row);
  }
}

function renderSensorGraphs() {
  const distanceContainer = document.querySelector("[data-distance-chart]");
  const parcelContainer = document.querySelector("[data-parcel-chart]");
  const doorContainer = document.querySelector("[data-door-chart]");
  const healthContainer = document.querySelector("[data-health-chart]");
  if (!distanceContainer || !parcelContainer || !doorContainer || !healthContainer) return;
  const colors = {"001":"#176b50","002":"#2563a8","003":"#8655a8","004":"#c17621","005":"#b44c45"};
  const genuine = readings.filter(reading => ["PICO_W", "WOKWI_SIMULATED", "PHYSICAL"].includes(reading.source))
    .map(reading => ({reading, code: String(reading.locker_id || "").replace(/^LOCKER_/i, "").padStart(3, "0"), at: readingTimestampMs(reading)}))
    .filter(item => FIVE_LOCKER_CODES.has(item.code) && item.at !== null)
    .sort((left, right) => left.at - right.at);

  function renderSeries(container, title, accessor, {max = 400, ticks = [0, 100, 200, 300, 400]} = {}) {
    const points = genuine.map(item => ({...item, value: accessor(item.reading)}))
      .filter(item => item.value && Number.isFinite(item.value.y));
    container.replaceChildren();
    if (!points.length) {
      const empty = document.createElement("p");
      empty.className = "workflow-note sensor-chart-empty";
      empty.textContent = "Waiting for live sensor data.";
      container.append(empty);
      return;
    }
    const byLocker = new Map();
    for (const point of points) {
      if (!byLocker.has(point.code)) byLocker.set(point.code, []);
      byLocker.get(point.code).push(point);
    }
    const allTimes = points.map(point => point.at);
    const minTime = Math.min(...allTimes);
    const maxTime = Math.max(...allTimes);
    const timeSpan = Math.max(1, maxTime - minTime);
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 600 250");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", title);
    svg.classList.add("live-sensor-chart");
    const left = 48, right = 580, top = 18, bottom = 194;
    for (const tick of ticks) {
      const y = bottom - (tick / max) * (bottom - top);
      const line = document.createElementNS(svg.namespaceURI, "line");
      line.setAttribute("x1", left); line.setAttribute("x2", right);
      line.setAttribute("y1", y); line.setAttribute("y2", y);
      line.setAttribute("class", "sensor-chart-gridline"); svg.append(line);
      const label = document.createElementNS(svg.namespaceURI, "text");
      label.setAttribute("x", left - 7); label.setAttribute("y", y + 4);
      label.setAttribute("text-anchor", "end"); label.setAttribute("class", "sensor-chart-axis");
      label.textContent = tick === 0 || max === 1 ? String(tick) : `${tick}${title.includes("Distance") ? "" : ""}`;
      svg.append(label);
    }
    for (const [code, series] of byLocker) {
      const coords = series.map(point => ({
        x: left + ((point.at - minTime) / timeSpan) * (right - left),
        y: bottom - (point.value.y / max) * (bottom - top),
      }));
      if (coords.length > 1) {
        const line = document.createElementNS(svg.namespaceURI, "polyline");
        line.setAttribute("points", coords.map(p => `${p.x},${p.y}`).join(" "));
        line.setAttribute("fill", "none"); line.setAttribute("stroke", colors[code]);
        line.setAttribute("stroke-width", "2"); line.setAttribute("class", "sensor-chart-line");
        svg.append(line);
      }
      series.forEach((point, index) => {
        const circle = document.createElementNS(svg.namespaceURI, "circle");
        circle.setAttribute("cx", coords[index].x); circle.setAttribute("cy", coords[index].y);
        circle.setAttribute("r", "4"); circle.setAttribute("fill", colors[code]);
        const detail = document.createElementNS(svg.namespaceURI, "title");
        detail.textContent = `LOCKER_${code} · ${formattedTimestamp(point.reading.received_at || point.reading.timestamp)} · ${point.value.label}`;
        circle.append(detail); svg.append(circle);
      });
    }
    const first = document.createElementNS(svg.namespaceURI, "text");
    first.setAttribute("x", left); first.setAttribute("y", 224); first.setAttribute("class", "sensor-chart-axis");
    first.textContent = formattedTimestamp(points[0].reading.received_at || points[0].reading.timestamp);
    const last = document.createElementNS(svg.namespaceURI, "text");
    last.setAttribute("x", right); last.setAttribute("y", 224); last.setAttribute("text-anchor", "end"); last.setAttribute("class", "sensor-chart-axis");
    last.textContent = formattedTimestamp(points[points.length - 1].reading.received_at || points[points.length - 1].reading.timestamp);
    svg.append(first, last); container.append(svg);
    const legend = document.createElement("div"); legend.className = "sensor-chart-legend";
    for (const code of byLocker.keys()) {
      const item = document.createElement("span"); item.textContent = `LOCKER_${code}`;
      item.style.setProperty("--locker-chart-color", colors[code]); legend.append(item);
    }
    container.append(legend);
  }

  renderSeries(distanceContainer, "Ultrasonic distance readings (centimeters)", reading => {
    const value = Number(reading.distance_cm);
    return reading.ultrasonic_status === "HEALTHY" && Number.isFinite(value) && value >= 2 && value <= 400
      ? {y: value, label: `${value.toFixed(1)} cm`} : null;
  });
  renderSeries(parcelContainer, "Parcel detection derived from healthy ultrasonic readings", reading => {
    const value = Number(reading.distance_cm);
    if (reading.ultrasonic_status !== "HEALTHY" || !Number.isFinite(value) || value < 2 || value > 400) return null;
    const detected = value <= 15;
    return {y: detected ? 1 : 0, label: detected ? "Parcel detected" : "Parcel absent"};
  }, {max: 1, ticks: [0, 1]});
  renderSeries(doorContainer, "Door / reed-switch contact state", reading => {
    if (reading.magnetic_status !== "HEALTHY" || !["OPEN", "CLOSED"].includes(reading.magnetic_contact_status)) return null;
    const open = reading.magnetic_contact_status === "OPEN";
    return {y: open ? 1 : 0, label: open ? "Door open" : "Door closed"};
  }, {max: 1, ticks: [0, 1]});
  renderSeries(healthContainer, "Sensor health from recorded device readings", reading => {
    const healthy = reading.overall_health === "HEALTHY"
      || (reading.ultrasonic_status === "HEALTHY" && reading.magnetic_status === "HEALTHY");
    const fault = reading.overall_health === "FAULT"
      || reading.ultrasonic_status === "UNHEALTHY" || reading.magnetic_status === "UNHEALTHY";
    return {y: healthy ? 1 : fault ? 0 : 0.5, label: healthy ? "Healthy" : fault ? "Fault" : "Unknown"};
  }, {max: 1, ticks: [0, 0.5, 1]});
}

function populateLockerOptions() {
  lockerOptions.replaceChildren();
  for (const locker of lockers) {
    const option = document.createElement("option");
    option.value = locker.code;
    option.textContent = lockerReadingId(locker);
    lockerOptions.append(option);
  }
  manualForm.querySelector("[type=submit]").disabled = lockers.length === 0;
}

async function loadSensorData() {
  if (loadInProgress) return;
  loadInProgress = true;
  panel.setAttribute("aria-busy", "true");
  errorElement.hidden = true;
  try {
    const [lockerData, readingData] = await Promise.all([
      apiRequest("/lockers", { role: "ADMIN" }),
      apiRequest("/sensors/readings/?limit=200", { role: "ADMIN" }),
    ]);
    if (!Array.isArray(lockerData) || !Array.isArray(readingData)) {
      throw new TypeError("The sensor API returned an invalid response.");
    }
    lockers = lockerData.filter(locker => FIVE_LOCKER_CODES.has(String(locker.code || "").replace(/^LOCKER_/i, "").padStart(3, "0")));
    readings = readingData.filter(reading => FIVE_LOCKER_CODES.has(String(reading.locker_id || "").replace(/^LOCKER_/i, "").padStart(3, "0")));
    lastSensorLoadError = "";
    populateLockerOptions();
    renderRows();
    renderManualHistory();
    renderSensorGraphs();
  } catch (error) {
    const message = error instanceof Error ? error.message : "Unable to refresh persisted sensor data.";
    if (message !== lastSensorLoadError) {
      showApiError(errorElement, error, "Unable to refresh persisted sensor data.");
    }
    lastSensorLoadError = message;
    panel.setAttribute("aria-busy", "false");
    if (!rowsElement.children.length) {
      rowsElement.replaceChildren();
    } else {
      renderRows();
    }
  } finally {
    loadInProgress = false;
  }
}

async function loadObserverStatus() {
  observerErrorElement.hidden = true;
  observerPanel.setAttribute("aria-busy", "true");
  try {
    const data = await apiRequest("/observers/status", { role: "ADMIN" });
    if (!data?.local || !data?.cloud?.database || !data?.cloud?.history) {
      throw new TypeError("The observer API returned an invalid response.");
    }
    const local = data.local;
    lastObserverError = "";
    localObserverElement.textContent = (
      `Local ${local.status} · API ${local.api} · database ${local.database} · `
      + `${local.staleLockers} stale lockers · ${local.recentReadings24h} readings in 24h`
    );
    const cloud = data.cloud;
    const cloudSummary = cloud.history.summary;
    cloudObserverElement.textContent = cloudSummary
      ? `Cloud ${cloud.database.status} · ${cloudSummary.recentReadings24h} readings in 24h`
      : `Cloud database ${cloud.database.status} · history ${cloud.history.status}`;
  } catch (error) {
    const message = error instanceof Error ? error.message : "Unable to refresh observer status.";
    if (message !== lastObserverError) {
      showApiError(observerErrorElement, error, "Unable to refresh observer status.");
    }
    lastObserverError = message;
  } finally {
    observerPanel.setAttribute("aria-busy", "false");
  }
}

manualForm.addEventListener("submit", async event => {
  event.preventDefault();
  manualError.hidden = true;
  manualSuccess.hidden = true;
  const values = new FormData(manualForm);
  const payload = {
    lockerId: String(values.get("lockerId")),
    distanceCm: Number(values.get("distanceCm")),
    doorStatus: String(values.get("doorStatus")),
    ultrasonicStatus: String(values.get("ultrasonicStatus")),
    magneticStatus: String(values.get("magneticStatus")),
  };
  if (payload.ultrasonicStatus === "HEALTHY" && (payload.distanceCm < 2 || payload.distanceCm > 400)) {
    notifyUser("Healthy ultrasonic readings must be between 2 and 400 cm.", "warning");
    return;
  }
  const button = manualForm.querySelector("[type=submit]");
  button.disabled = true;
  try {
    const data = await apiRequest("/sensors/manual-readings/", {
      method: "POST",
      role: "ADMIN",
      body: payload,
    });
    notifyUser(
      `Recorded a manual test reading for ${data.locker_id}; it is not device telemetry.`,
      "info",
    );
    await loadSensorData();
  } catch (error) {
    showApiError(manualError, error, "Unable to save the manual sensor reading.");
  } finally {
    button.disabled = false;
  }
});

document.querySelector("[data-refresh-sensors]")?.addEventListener("click", loadSensorData);

window.addEventListener("campuslock:sensor:reading", event => {
  if (!event.detail?.reading?.locker_id) return;
  if (sensorSocketRefreshTimer) window.clearTimeout(sensorSocketRefreshTimer);
  sensorSocketRefreshTimer = window.setTimeout(() => {
    sensorSocketRefreshTimer = null;
    void loadSensorData();
  }, 250);
});

window.addEventListener("campuslock:sensor:connection", event => {
  const message = event.detail?.message;
  if (typeof message === "string" && message) streamStatusElement.textContent = message;
});

window.scdlsSessionReady?.then(session => {
  if (!session) return;
  void loadSensorData();
  void loadObserverStatus();
  refreshTimer = window.setInterval(() => void loadSensorData(), 5000);
  observerRefreshTimer = window.setInterval(() => void loadObserverStatus(), 30_000);
});

window.addEventListener("pagehide", () => {
  if (refreshTimer) window.clearInterval(refreshTimer);
  if (observerRefreshTimer) window.clearInterval(observerRefreshTimer);
  if (sensorSocketRefreshTimer) window.clearTimeout(sensorSocketRefreshTimer);
});
