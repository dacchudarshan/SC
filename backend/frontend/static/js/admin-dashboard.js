import { apiRequest, notifyUser, showApiError } from "./auth-client.js?v=notifications-v1";

const page = document.querySelector("[data-admin-dashboard]");
const errorElement = page.querySelector("[data-dashboard-error]");
const lockerBody = page.querySelector("[data-dashboard-lockers]");
const clockElement = page.querySelector("[data-local-clock]");
const refreshButton = page.querySelector("[data-refresh-dashboard]");

function renderLocalClock() {
  if (clockElement) {
    clockElement.textContent = new Date().toLocaleTimeString(undefined, {
      hour: "2-digit", minute: "2-digit", second: "2-digit",
    });
  }
}

renderLocalClock();
const clockTimer = window.setInterval(renderLocalClock, 1000);
window.addEventListener("pagehide", () => window.clearInterval(clockTimer), { once: true });

function appendCell(row, value) {
  const cell = document.createElement("td");
  cell.textContent = value;
  row.append(cell);
}

function appendStatus(row, label, kind) {
  const cell = document.createElement("td");
  const badge = document.createElement("span");
  badge.className = `status ${kind}`;
  badge.textContent = label;
  cell.append(badge);
  row.append(cell);
}

function availabilityFor(status) {
  if (status === "AVAILABLE") return { label: "Available", kind: "available" };
  if (["OCCUPIED", "ALLOCATED", "RESERVED"].includes(status)) {
    const label = status === "OCCUPIED" ? "Occupied" : `Occupied · ${status.toLowerCase()}`;
    return { label, kind: "occupied" };
  }
  if (["MAINTENANCE", "DISABLED", "FAULTY"].includes(status)) {
    return { label: `Unavailable · ${status.toLowerCase()}`, kind: "unavailable" };
  }
  return { label: status || "Unknown", kind: "warning" };
}

function healthFor(health) {
  if (health === "HEALTHY") return { label: "Healthy", kind: "healthy" };
  if (health === "FAULT" || health === "UNHEALTHY") return { label: "Fault", kind: "fault" };
  return { label: health || "Unknown", kind: "warning" };
}

function renderLockers(lockers) {
  lockerBody.replaceChildren();
  if (!lockers.length) {
    const row = document.createElement("tr");
    appendCell(row, "No locker records are available.");
    row.firstElementChild.colSpan = 4;
    lockerBody.append(row);
    return;
  }
  for (const locker of lockers) {
    const row = document.createElement("tr");
    appendCell(row, locker.code ? String(locker.code).replace(/^LOCKER_/i, "") : "Unknown locker");
    appendCell(row, locker.location || "Location unavailable");
    const availability = availabilityFor(locker.status);
    appendStatus(row, availability.label, availability.kind);
    const health = healthFor(locker.sensorHealth);
    appendStatus(row, health.label, health.kind);
    lockerBody.append(row);
  }
}

async function loadDashboard(showRefreshNotice = false) {
  errorElement.hidden = true;
  try {
    const [lockers, parcels, alerts] = await Promise.all([
      apiRequest("/lockers", { role: "ADMIN" }),
      apiRequest("/parcels", { role: "ADMIN" }),
      apiRequest("/alerts", { role: "ADMIN" }).catch(() => null),
    ]);
    if (!Array.isArray(lockers) || !Array.isArray(parcels)) {
      throw new TypeError("The dashboard API returned an invalid response.");
    }
    page.querySelector("[data-stat-total]").textContent = String(lockers.length);
    page.querySelector("[data-stat-occupied]").textContent = String(
      lockers.filter(locker => ["OCCUPIED", "ALLOCATED", "RESERVED"].includes(locker.status)).length,
    );
    page.querySelector("[data-stat-available]").textContent = String(
      lockers.filter(locker => locker.status === "AVAILABLE").length,
    );
    const connected = lockers.filter(locker => locker.online === true).length;
    page.querySelector("[data-stat-connected]").textContent = String(connected);
    page.querySelector("[data-stat-disconnected]").textContent = String(Math.max(0, lockers.length - connected));
    page.querySelector("[data-stat-alerts]").textContent = Array.isArray(alerts)
      ? String(alerts.filter(alert => alert.active === true).length)
      : "—";
    page.querySelector("[data-stat-parcels]").textContent = String(
      parcels.filter(parcel => !["COLLECTED", "CANCELLED"].includes(parcel.status)).length,
    );
    page.querySelector("[data-stat-faults]").textContent = String(
      lockers.filter(locker => locker.sensorHealth === "FAULT" || locker.status === "FAULTY").length,
    );
    renderLockers(lockers);
    if (showRefreshNotice) notifyUser("Dashboard refreshed.", "success");
  } catch (error) {
    showApiError(errorElement, error, "Unable to load current Admin dashboard data.");
  }
}

refreshButton?.addEventListener("click", async () => {
  refreshButton.disabled = true;
  refreshButton.classList.add("is-refreshing");
  try {
    await loadDashboard(true);
  } finally {
    refreshButton.classList.remove("is-refreshing");
    refreshButton.disabled = false;
  }
});
window.scdlsSessionReady?.then(session => {
  if (session) loadDashboard();
});
