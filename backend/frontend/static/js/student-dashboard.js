import { apiRequest, notifyUser, showApiError } from "./auth-client.js?v=notifications-v1";

const page = document.querySelector("[data-student-dashboard]");
const errorElement = page.querySelector("[data-dashboard-error]");
const parcelBody = page.querySelector("[data-student-parcels]");

function appendCell(row, value) {
  const cell = document.createElement("td");
  cell.textContent = value;
  row.append(cell);
}

function renderParcels(parcels) {
  parcelBody.replaceChildren();
  if (!parcels.length) {
    const row = document.createElement("tr");
    appendCell(row, "No parcels are registered to your account.");
    row.firstElementChild.colSpan = 4;
    parcelBody.append(row);
    return;
  }
  for (const parcel of parcels.slice(0, 10)) {
    const row = document.createElement("tr");
    appendCell(row, parcel.parcelName || parcel.trackingCode || "Parcel");
    appendCell(row, parcel.trackingCode || "UNAVAILABLE");
    appendCell(row, parcel.locker?.code || "Unallocated");
    appendCell(row, parcel.status || "UNKNOWN");
    parcelBody.append(row);
  }
}

async function loadDashboard(showRefreshNotice = false) {
  errorElement.hidden = true;
  try {
    const [profile, parcels] = await Promise.all([
      apiRequest("/student/profile", { role: "STUDENT" }),
      apiRequest("/student/parcels", { role: "STUDENT" }),
    ]);
    if (!Array.isArray(parcels)) throw new TypeError("The parcel API returned an invalid response.");
    page.querySelector("[data-student-name]").textContent = profile.name || "Student";
    page.querySelector("[data-student-details]").textContent = [profile.srNumber, profile.email, profile.branch]
      .filter(Boolean)
      .join(" · ");
    page.querySelector("[data-stat-parcels]").textContent = String(parcels.length);
    page.querySelector("[data-stat-ready]").textContent = String(
      parcels.filter(parcel => parcel.status === "READY").length,
    );
    renderParcels(parcels);
    if (showRefreshNotice) notifyUser("Dashboard refreshed.", "success");
  } catch (error) {
    showApiError(errorElement, error, "Unable to load your Student dashboard.");
  }
}

document.querySelector("[data-refresh-dashboard]").addEventListener("click", () => loadDashboard(true));
window.scdlsSessionReady?.then(session => {
  if (session) loadDashboard();
});
