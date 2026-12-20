import { apiRequest, notifyUser, showApiError } from "./auth-client.js?v=notifications-v1";

const role = "ADMIN";
const autoSelect = document.querySelector("[data-auto-locker]");
const manualSelect = document.querySelector("#manual-locker");
const autoDetails = document.querySelector("[data-auto-reading-details]");
const manualForm = document.querySelector("[data-manual-3d-reading]");
const manualError = document.querySelector("[data-manual-3d-error]");
const manualSuccess = document.querySelector("[data-manual-3d-success]");

function formatTimestamp(value) {
  if (!value) return "No timestamp";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Timestamp unavailable";
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
}

async function loadLockers() {
  const [lockers, readings] = await Promise.all([
    apiRequest("/lockers", { role }),
    apiRequest("/sensors/readings/?limit=200", { role }),
  ]);
  const codes = ["001", "002", "003", "004", "005"];
  const visibleLockers = lockers.filter(locker => codes.includes(String(locker.code).replace(/^LOCKER_/i, "")));
  for (const select of [autoSelect, manualSelect]) {
    select.replaceChildren();
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Select a locker";
    select.append(placeholder);
    for (const locker of visibleLockers) {
      const option = document.createElement("option");
      option.value = String(locker.code);
      option.textContent = `LOCKER_${locker.code}`;
      select.append(option);
    }
  }
  window.scdls3dReadings = readings;
  window.scdls3dLockers = visibleLockers;
  renderAutomatic();
}

function renderAutomatic() {
  const code = String(autoSelect.value || "").replace(/^LOCKER_/i, "");
  if (!code) {
    autoDetails.textContent = "No locker selected.";
    return;
  }
  const reading = (window.scdls3dReadings || [])
    .filter(item => String(item.locker_id || "").replace(/^LOCKER_/i, "") === code)
    .filter(item => item.source === "PICO_W")
    .sort((a, b) => Date.parse(b.received_at || b.timestamp || "") - Date.parse(a.received_at || a.timestamp || ""))[0];
  if (!reading) {
    autoDetails.textContent = `LOCKER_${code} · Node ${code} · Disconnected · No genuine telemetry`;
    return;
  }
  const timestamp = reading.received_at || reading.timestamp;
  const stale = Date.parse(timestamp) < Date.now() - 15_000;
  autoDetails.textContent = `LOCKER_${code} · Node ${code} · ${stale ? "STALE" : "LIVE"} · Distance ${reading.distance_cm ?? "UNAVAILABLE"} cm · Door ${reading.door_status || "UNAVAILABLE"} · Ultrasonic ${reading.ultrasonic_status || "UNAVAILABLE"} · Magnetic ${reading.magnetic_status || "UNAVAILABLE"} · Source ${reading.source} · ${formatTimestamp(timestamp)}`;
}

autoSelect?.addEventListener("change", renderAutomatic);

manualForm?.addEventListener("submit", async event => {
  event.preventDefault();
  manualError.hidden = true;
  manualSuccess.hidden = true;
  const values = new FormData(manualForm);
  const distance = Number(values.get("distanceCm"));
  if (!manualSelect.value || !Number.isFinite(distance) || distance < 0 || distance > 400) {
    notifyUser("Select a locker and enter a distance between 0 and 400 cm.", "warning");
    return;
  }
  try {
    const data = await apiRequest("/sensors/manual-readings/", {
      method: "POST",
      role,
      body: {
        lockerId: String(manualSelect.value),
        distanceCm: distance,
        doorStatus: String(values.get("doorStatus")),
        ultrasonicStatus: String(values.get("ultrasonicStatus")),
        magneticStatus: String(values.get("magneticStatus")),
      },
    });
    notifyUser(`Manual test reading recorded for ${data.locker_id}; it is not device telemetry.`, "info");
    await loadLockers();
  } catch (error) {
    showApiError(manualError, error, "Unable to save the manual sensor reading.");
  }
});

window.scdlsSessionReady?.then(session => {
  if (!session) return;
  void loadLockers();
  window.setInterval(() => void loadLockers(), 5000);
});
