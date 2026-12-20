import {
  ApiError,
  apiRequest,
  notifyUser,
  showApiError,
} from "./auth-client.js?v=notifications-v1";
import { APP_TIME_ZONE, formatDate, formatTimestamp } from "./time.js";

const page = document.querySelector("[data-portal-data-page]");
const pageType = page?.dataset.portalDataPage;
const role = document.body.dataset.requiredRole;
const errorElement = page?.querySelector("[data-page-error]");
let refreshTimer = null;

function fail(error, fallback) {
  const message = error instanceof ApiError ? error.message : fallback;
  notifyUser(message || fallback, "error");
  if (errorElement) {
    errorElement.textContent = "";
    errorElement.hidden = true;
  }
}

function clearError() {
  if (errorElement) {
    errorElement.textContent = "";
    errorElement.hidden = true;
  }
}

function text(value, fallback = "—") {
  return value == null || value === "" ? fallback : String(value);
}

function date(value) {
  return formatTimestamp(value);
}

function addCell(row, value) {
  const cell = document.createElement("td");
  cell.textContent = text(value);
  row.append(cell);
  return cell;
}

function addStatusCell(row, value, tone) {
  const cell = document.createElement("td");
  const badge = document.createElement("span");
  badge.className = `status ${tone}`;
  badge.textContent = value;
  cell.append(badge);
  row.append(cell);
  return cell;
}

function messageRow(body, columns, message) {
  body.replaceChildren();
  const row = document.createElement("tr");
  const cell = addCell(row, message);
  cell.colSpan = columns;
  body.append(row);
}

function actionButton(label, action, id, disabled = false) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "secondary-button";
  button.textContent = label;
  button.dataset.pageAction = action;
  button.dataset.recordId = String(id);
  button.disabled = disabled;
  return button;
}

function lockerCode(locker) {
  return text(locker.code);
}

function newRequestId() {
  return window.crypto?.randomUUID?.()
    || `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

async function loadAdminStudents() {
  const branchesElement = page.querySelector("[data-branch-stats]");
  const data = await apiRequest("/admin/students/statistics", { role });
  const studentStatValues = {
    total: data.total,
    active: data.active,
    branches: Object.keys(data.branches || {}).length,
    recent: Array.isArray(data.recentRegistrations) ? data.recentRegistrations.length : 0,
  };
  for (const [key, value] of Object.entries(studentStatValues)) {
    const element = page.querySelector(`[data-student-stat-${key}]`);
    if (element) element.textContent = String(value ?? 0);
  }
  const branchGroups = {
    cse: ["cse", "computer science & engineering"],
    mechanical: ["mechanical", "mechanical engineering"],
    information: ["information", "information science & engineering"],
    civil: ["civil", "civil engineering"],
    electrical: ["electrical", "electrical engineering"],
    electronics: ["electronics", "electronics and communication engineering"],
    chemical: ["chemical", "chemical engineering"],
    mca: ["mca"],
    mba: ["mba"],
    msc: ["m.sc.", "m.sc", "msc"],
  };
  const branchEntries = Object.entries(data.branches || {});
  for (const [key, aliases] of Object.entries(branchGroups)) {
    const accepted = new Set(aliases.map(value => value.toLocaleLowerCase()));
    const count = branchEntries.reduce((total, [branch, branchCount]) => (
      accepted.has(branch.trim().toLocaleLowerCase()) ? total + Number(branchCount || 0) : total
    ), 0);
    const countElement = branchesElement.querySelector(`[data-branch-count="${key}"]`);
    if (countElement) countElement.textContent = String(count);
  }
}

let selectedStudentId = "";

function showStudentResult(result) {
  const container = page.querySelector("[data-student-result]");
  container.hidden = false;
  selectedStudentId = result.srNumber || "";
  container.querySelector("[data-student-detail-name]").textContent = text(result.name);
  container.querySelector("[data-student-detail-id]").textContent = text(result.srNumber);
  container.querySelector("[data-student-detail-email]").textContent = text(result.email);
  container.querySelector("[data-student-detail-branch]").textContent = text(result.branch);
  container.querySelector("[data-student-detail-date]").textContent = formatDate(result.registrationDate);
  container.querySelector("[data-student-detail-status]").textContent = text(result.status, "—").toUpperCase();
  const registration = new Date(result.registrationDate);
  container.querySelector("[data-student-detail-time]").textContent = Number.isFinite(registration.getTime())
    ? new Intl.DateTimeFormat("en-GB", {
        timeZone: APP_TIME_ZONE,
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false,
      }).format(registration)
    : "—";
  container.querySelector("[data-student-name-edit] [name=name]").value = result.name || "";
  const nameError = container.querySelector("[data-student-name-error]");
  nameError.hidden = true;
  nameError.textContent = "";
}

async function fetchStudentDetails(identifier) {
  const value = identifier.trim();
  const normalized = /^\d{6}$/.test(value)
    ? `UP${value}`
    : /^up[0-9]{6}$/i.test(value) ? value.toUpperCase() : value;
  const match = await apiRequest(
    `/admin/students/lookup?identifier=${encodeURIComponent(normalized)}`,
    { role },
  );
  return apiRequest(
    `/admin/students/search?srNumber=${encodeURIComponent(match.srNumber)}`,
    { role },
  );
}

async function initAdminStudents() {
  const form = page.querySelector("[data-student-search]");
  const result = page.querySelector("[data-student-result]");
  const editForm = page.querySelector("[data-student-name-edit]");
  const nameError = page.querySelector("[data-student-name-error]");
  page.querySelector("[data-student-search-clear]").addEventListener("click", () => {
    form.reset();
    result.hidden = true;
    selectedStudentId = "";
    clearError();
  });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const query = String(new FormData(form).get("query") || "").trim();
    result.hidden = true;
    selectedStudentId = "";
    if (!query) {
      fail(new Error("Enter a student name or Student ID."), "Enter a student name or Student ID.");
      return;
    }
    try {
      showStudentResult(await fetchStudentDetails(query));
      clearError();
    } catch (error) {
      fail(error, "Unable to find that student.");
    }
  });
  editForm.addEventListener("submit", async event => {
    event.preventDefault();
    const input = editForm.elements.name;
    const name = input.value.trim();
    if (!selectedStudentId) return;
    if (!/^[A-Za-z]+(?: [A-Za-z]+)*$/.test(name)) {
      notifyUser("Name must contain letters and normal spaces only.", "error");
      nameError.textContent = "";
      nameError.hidden = true;
      return;
    }
    const button = editForm.querySelector("[type=submit]");
    button.disabled = true;
    nameError.hidden = true;
    try {
      const response = await apiRequest(
        `/admin/students/${encodeURIComponent(selectedStudentId)}/name`,
        { method: "PUT", role, body: { name } },
      );
      showStudentResult(response.student || await fetchStudentDetails(selectedStudentId));
      notifyUser("Student name updated.", "success");
      clearError();
    } catch (error) {
      nameError.textContent = "";
      nameError.hidden = true;
      fail(error, "Unable to update the student name.");
    } finally {
      button.disabled = false;
    }
  });
  await loadAdminStudents();
  return loadAdminStudents;
}

async function loadAdminLockers() {
  const body = page.querySelector("[data-locker-rows]");
  const lockers = await apiRequest("/lockers", { role });
  if (!Array.isArray(lockers)) {
    throw new TypeError("The locker API returned an invalid response.");
  }
  const query = page.querySelector("[data-locker-search]").value.trim().toLowerCase();
  const visible = lockers.filter(locker => {
    const matchesSearch = `${locker.code || ""} ${locker.location || ""}`.toLowerCase().includes(query);
    return matchesSearch;
  });
  if (!visible.length) {
    messageRow(body, 9, lockers.length ? "No lockers match this search." : "No registered lockers were returned.");
    return;
  }
  body.replaceChildren();
  for (const locker of visible) {
    const row = document.createElement("tr");
    addCell(row, lockerCode(locker));
    addCell(row, locker.location || "—");
    const isOccupied = ["OCCUPIED", "ALLOCATED", "RESERVED"].includes(locker.status);
    addStatusCell(row, locker.status === "AVAILABLE" ? "Available" : isOccupied ? "Occupied" : "Unavailable", locker.status === "AVAILABLE" ? "available" : isOccupied ? "occupied" : "unavailable");
    addStatusCell(row, locker.online === true ? "Connected" : "Disconnected", locker.online === true ? "connected" : "offline");
    addStatusCell(row, locker.ultrasonicHealthy == null ? "—" : locker.ultrasonicHealthy ? "Healthy" : "Unhealthy", locker.ultrasonicHealthy == null ? "unknown" : locker.ultrasonicHealthy ? "healthy" : "unhealthy");
    addStatusCell(row, locker.reedSwitchHealthy == null ? "—" : locker.reedSwitchHealthy ? "Healthy" : "Unhealthy", locker.reedSwitchHealthy == null ? "unknown" : locker.reedSwitchHealthy ? "healthy" : "unhealthy");
    addStatusCell(row, ["OPEN", "CLOSED"].includes(locker.doorStatus) ? locker.doorStatus[0] + locker.doorStatus.slice(1).toLowerCase() : "—", locker.doorStatus === "OPEN" ? "door-open" : locker.doorStatus === "CLOSED" ? "door-closed" : "unknown");
    addCell(row, locker.lastConnectionCheckAt ? formatTimestamp(locker.lastConnectionCheckAt, "medium") : "—");
    const actions = document.createElement("td");
    const menu = document.createElement("details");
    menu.className = "locker-action-menu";
    const summary = document.createElement("summary");
    summary.textContent = "⋮";
    summary.setAttribute("aria-label", `Actions for locker ${lockerCode(locker)}`);
    summary.addEventListener("click", event => {
      event.preventDefault();
      openLockerActionPortal(summary, locker);
    });
    menu.append(summary);
    actions.append(menu);
    row.append(actions);
    body.append(row);
  }
}

async function loadAdminParcels() {
  const body = page.querySelector("[data-admin-parcels]");
  const parcels = await apiRequest("/parcels", { role });
  if (!Array.isArray(parcels)) throw new TypeError("The parcel API returned an invalid response.");
  if (!body) return;
  const query = page.querySelector("[data-parcel-search]")?.value.trim().toLowerCase() || "";
  const filter = page.querySelector("[data-parcel-filter]")?.value || "ALL";
  const visible = parcels.filter(parcel => {
    const haystack = `${parcel.trackingCode || ""} ${parcel.studentSrNumber || ""} ${parcel.recipientName || ""} ${parcel.parcelName || ""} ${parcel.locker?.code || ""}`.toLowerCase();
    const matchesSearch = !query || haystack.includes(query);
    const matchesFilter = filter === "ALL" || parcel.status === filter || (filter === "READY" && parcel.status === "COLLECTION_PENDING_DOOR_CLOSURE");
    return matchesSearch && matchesFilter;
  });
  if (!visible.length) {
    messageRow(body, 8, parcels.length ? "No parcels match the current search and filter." : "No parcels have been registered.");
    return;
  }
  body.replaceChildren();
  visible.forEach((parcel, index) => {
    const row = document.createElement("tr");
    addCell(row, String(index + 1)); addCell(row, parcel.trackingCode);
    const studentCell = document.createElement("td"); const sid=document.createElement("strong");sid.textContent=text(parcel.studentSrNumber);const sn=document.createElement("span");sn.textContent=text(parcel.recipientName);studentCell.append(sid,document.createElement("br"),sn);row.append(studentCell);
    addCell(row, parcel.parcelName || "Unnamed parcel"); addCell(row, parcel.locker?.code || "—");
    const statusLabel = parcel.status === "PENDING" ? "REGISTERED" : parcel.status === "COLLECTION_PENDING_DOOR_CLOSURE" ? "READY TO COLLECT" : parcel.status;
    addStatusCell(row, statusLabel, parcel.status === "COLLECTED" ? "collected" : parcel.status === "ALLOCATED" || parcel.status === "READY" || parcel.status === "COLLECTION_PENDING_DOOR_CLOSURE" ? "allocated" : "registered");
    addCell(row, date(parcel.collectedAt || parcel.readyAt || parcel.allocatedAt || parcel.createdAt));
    const actions = document.createElement("td");
    if (parcel.status === "PENDING" && !parcel.locker) {
      actions.append(actionButton("Auto allocate", "parcel-allocate", parcel.id));
      if (parcel.canDelete) actions.append(actionButton("Delete", "parcel-delete", parcel.id));
    } else if (parcel.status === "ALLOCATED") {
      actions.append(actionButton("Confirm placement", "parcel-place", parcel.id));
    } else if (parcel.status === "READY" && parcel.allocationMode !== "DEMO") {
      actions.append(actionButton("Confirm collection", "parcel-release", parcel.id));
    }
    row.append(actions);
    body.append(row);
  });
}

async function initAdminParcels() {
  const allocationStep = page.querySelector("[data-parcel-view-panel=action]");
  const form = page.querySelector("[data-parcel-register]");
  const matchElement = page.querySelector("[data-student-match]");
  const identifier = form.elements.studentIdentifier;
  const submit = page.querySelector("[data-register-parcel]");
  let matchedIdentifier = "";
  let student = null;
  let requestId = "";
  const resetRequestId = () => { requestId = ""; };
  const lookupButton = page.querySelector("[data-student-lookup]");
  const lookupStudent = async () => {
    try {
      const value = identifier.value.trim();
      if (!value) throw new Error("Enter a student SR number or email address.");
      student = await apiRequest(`/admin/students/lookup?identifier=${encodeURIComponent(value)}`, { role });
      matchedIdentifier = value;
      matchElement.textContent = `${student.name} · SR ${student.srNumber} · ${student.email}`;
      matchElement.hidden = false;
      submit.disabled = false;
      clearError();
    } catch (error) {
      student = null;
      matchedIdentifier = "";
      submit.disabled = true;
      fail(error, "Unable to find that student.");
    }
  };
  lookupButton?.addEventListener("click", lookupStudent);
  let lookupTimer = null;
  identifier.addEventListener("input", () => {
    window.clearTimeout(lookupTimer);
    lookupTimer = window.setTimeout(() => {
      if (identifier.value.trim().length >= 6) void lookupStudent();
    }, 350);
  });
  identifier.addEventListener("input", () => {
    resetRequestId();
    if (identifier.value.trim() !== matchedIdentifier) {
      student = null;
      matchedIdentifier = "";
      matchElement.hidden = true;
      submit.disabled = true;
    }
  });
  form.elements.parcelName.addEventListener("input", resetRequestId);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (!student || identifier.value.trim() !== matchedIdentifier) {
      fail(new Error("Find and verify the student before registering the parcel."), "Find and verify the student first.");
      return;
    }
    try {
      requestId ||= newRequestId();
      const registered = await apiRequest("/parcels", {
        method: "POST",
        role,
        body: {
          studentIdentifier: matchedIdentifier,
          parcelName: form.elements.parcelName.value.trim(),
          requestId,
        },
      });
      form.reset();
      requestId = "";
      student = null;
      matchedIdentifier = "";
      matchElement.hidden = true;
      submit.disabled = true;
      clearError();
      notifyUser("Parcel registered successfully.", "success");
      allocationStep.hidden = false;
      await loadAdminParcels();
      await loadAllocationOptions();
      const newId = String(registered.id || "");
      if (newId) {
        autoParcel.value = newId;
        manualParcel.value = newId;
        autoParcel.dispatchEvent(new Event("change"));
      }
    } catch (error) {
      fail(error, "Unable to register the parcel.");
    }
  });
  const autoForm = page.querySelector("[data-auto-allocation]");
  const manualForm = page.querySelector("[data-manual-allocation]");
  autoForm.dataset.allocationMode = "automatic";
  manualForm.dataset.allocationMode = "manual";
  page.querySelectorAll("[data-parcel-view-panel]").forEach(panel => { panel.hidden = panel.dataset.parcelViewPanel !== "action"; });
  const autoParcel = page.querySelector("[data-auto-parcels]");
  const manualParcel = page.querySelector("[data-manual-parcels]");
  const manualLocker = page.querySelector("[data-manual-lockers]");
  const autoProposed = page.querySelector("[data-auto-proposed]");
  const autoConfirm = page.querySelector("[data-auto-confirm]");
  const manualConfirm = page.querySelector("[data-manual-confirm]");
  page.querySelectorAll("[data-parcel-view]").forEach(tab => tab.addEventListener("click", () => {
    const selected = tab.dataset.parcelView;
    page.querySelectorAll("[data-parcel-view]").forEach(item => item.classList.toggle("active", item === tab));
    page.querySelectorAll("[data-parcel-view-panel]").forEach(panel => { panel.hidden = panel.dataset.parcelViewPanel !== selected; panel.classList.toggle("active", panel.dataset.parcelViewPanel === selected); });
    if (selected === "all") void loadAdminParcels();
  }));
  page.querySelectorAll("[data-allocation-mode]").forEach(tab => tab.addEventListener("click", () => {
    const selected = tab.dataset.allocationMode;
    page.querySelectorAll("[data-allocation-mode]").forEach(item => item.classList.toggle("active", item === tab));
    page.querySelectorAll("[data-auto-allocation], [data-manual-allocation]").forEach(formElement => { formElement.hidden = formElement.dataset.allocationMode !== selected; });
  }));
  page.querySelector("[data-parcel-search]")?.addEventListener("input", () => void loadAdminParcels());
  page.querySelector("[data-parcel-filter]")?.addEventListener("change", () => void loadAdminParcels());
  const updateManualState = () => {
    if (manualConfirm) manualConfirm.disabled = !manualParcel?.value || !manualLocker?.value;
  };
  manualParcel?.addEventListener("change", updateManualState);
  manualLocker?.addEventListener("change", updateManualState);
  async function loadAllocationOptions() {
    const [parcels, lockers] = await Promise.all([
      apiRequest("/parcels", { role }),
      apiRequest("/lockers", { role }),
    ]);
    const pending = parcels.filter(parcel => parcel.status === "PENDING" && !parcel.locker);
    const available = lockers.filter(locker => locker.allocationAvailable);
    autoParcel.replaceChildren();
    manualParcel?.replaceChildren();
    manualLocker.replaceChildren();
    const autoPlaceholder = document.createElement("option");
    autoPlaceholder.value = "";
    autoPlaceholder.textContent = pending.length ? "Select a parcel" : "No eligible parcels";
    autoParcel.append(autoPlaceholder);
    const manualPlaceholder = document.createElement("option");
    manualPlaceholder.value = "";
    manualPlaceholder.textContent = pending.length ? "Select a parcel" : "No eligible parcels";
    manualParcel?.append(manualPlaceholder);
    for (const parcel of pending) {
      for (const select of [autoParcel, manualParcel].filter(Boolean)) {
        const option = document.createElement("option");
        option.value = String(parcel.id);
        option.textContent = `${parcel.trackingCode} · ${parcel.recipientName}`;
        select.append(option);
      }
    }
    const lockerPlaceholder = document.createElement("option");
    lockerPlaceholder.value = "";
    lockerPlaceholder.textContent = available.length ? "Select a locker" : "No available lockers";
    manualLocker.append(lockerPlaceholder);
    for (const locker of available) {
      const option = document.createElement("option");
      option.value = String(locker.id);
      const linkState = locker.online === true
        ? "Connected"
        : locker.telemetrySimulation || locker.deviceType === "SIMULATED" ? "Simulated" : "Disconnected";
      option.textContent = `LOCKER_${locker.code} · ${locker.location || "No location"} · Available · ${linkState}`;
      manualLocker.append(option);
    }
    autoConfirm.disabled = !autoParcel.value || !pending.some(parcel => String(parcel.id) === autoParcel.value);
    updateManualState();
  }
  if (autoParcel && manualLocker) {
    autoParcel.addEventListener("change", async () => {
      const parcelId = autoParcel.value;
      if (!parcelId) {
        autoProposed.textContent = "No parcel selected.";
        autoConfirm.disabled = true;
        return;
      }
      try {
        const lockers = await apiRequest("/lockers", { role });
        const proposed = lockers.find(locker => locker.allocationAvailable);
        const linkState = proposed?.online === true
          ? "Connected"
          : proposed?.telemetrySimulation || proposed?.deviceType === "SIMULATED" ? "Simulated" : "Disconnected";
        autoProposed.textContent = proposed
          ? `Backend-eligible: LOCKER_${proposed.code} · ${proposed.location || "Location unavailable"} · ${linkState}`
          : "No eligible locker is available.";
        autoConfirm.disabled = !proposed;
      } catch (error) {
        fail(error, "Unable to identify an eligible locker.");
      }
    });
    autoForm.addEventListener("submit", async event => {
      event.preventDefault();
      if (!autoParcel.value) return;
      try {
        const result = await apiRequest(`/parcels/${autoParcel.value}/allocate`, {
          method: "POST",
          role,
          body: {},
        });
        clearError();
        notifyUser(
          result.locker?.code
            ? `Parcel allocated to LOCKER_${result.locker.code}.`
            : "Parcel allocated successfully.",
          "success",
        );
        await loadAdminParcels();
        await loadAllocationOptions();
      } catch (error) {
        fail(error, "Unable to automatically allocate this parcel.");
      }
    });
    manualForm?.addEventListener("submit", async event => {
      event.preventDefault();
      if (!manualParcel.value || !manualLocker.value) return;
      try {
        const result = await apiRequest("/allocations/manual", {
          method: "POST",
          role,
          body: {
            parcelId: Number(manualParcel.value),
            lockerId: Number(manualLocker.value),
          },
        });
        clearError();
        notifyUser(
          result.locker?.code
            ? `Parcel allocated to LOCKER_${result.locker.code}.`
            : "Parcel allocated successfully.",
          "success",
        );
        await loadAdminParcels();
        await loadAllocationOptions();
      } catch (error) {
        fail(error, "Unable to manually allocate this parcel.");
      }
    });
  }
  await loadAdminParcels();
  return async () => {
    await loadAdminParcels();
    if (!allocationStep.hidden) await loadAllocationOptions();
  };
}

function pageAction(event) {
  const button = event.target.closest("[data-page-action]");
  if (!button || (!page.contains(button) && !button.closest(".locker-action-portal"))) return;
  return button;
}

let lockerActionPortal = null;
function closeLockerActionPortal() {
  lockerActionPortal?.remove();
  lockerActionPortal = null;
}

function openLockerActionPortal(anchor, locker) {
  closeLockerActionPortal();
  const portal = document.createElement("div");
  portal.className = "locker-action-portal";
  const lockerAction = (label, action) => {
    const button = actionButton(label, action, locker.id, Boolean(locker.allocationLocked));
    const icon = document.createElement("span");
    icon.className = "locker-action-icon";
    icon.setAttribute("aria-hidden", "true");
    icon.textContent = action === "locker-check" ? "↻" : action === "locker-health" ? "♥" : "⚙";
    const text = document.createElement("span");
    text.textContent = label;
    button.replaceChildren(icon, text);
    return button;
  };
  portal.append(
    lockerAction("Check Connection", "locker-check"),
    lockerAction("Health Check", "locker-health"),
    lockerAction("Maintenance", "locker-maintenance"),
  );
  document.body.append(portal);
  lockerActionPortal = portal;
  const anchorRect = anchor.getBoundingClientRect();
  const portalRect = portal.getBoundingClientRect();
  const left = Math.max(8, Math.min(window.innerWidth - portalRect.width - 8, anchorRect.right - portalRect.width));
  const below = anchorRect.bottom + 6;
  const top = below + portalRect.height <= window.innerHeight - 8 ? below : Math.max(8, anchorRect.top - portalRect.height - 6);
  portal.style.left = `${left}px`;
  portal.style.top = `${top}px`;
}

async function handleAdminAction(event) {
  const button = pageAction(event);
  if (!button) return;
  const id = button.dataset.recordId;
  button.disabled = true;
  try {
    if (button.dataset.pageAction === "locker-check") {
      const result = await apiRequest(`/lockers/${id}/connection-test`, { role });
      notifyUser(`${result.lockerCode}: ${result.message}`, result.online === true ? "success" : "error");
      await loadAdminLockers();
    } else if (button.dataset.pageAction === "locker-health") {
      const result = await apiRequest(`/lockers/${id}/health-check`, { method: "POST", role, body: {} });
      notifyUser(result.message || "Locker health check completed.", "success");
      await loadAdminLockers();
    } else if (button.dataset.pageAction === "locker-maintenance") {
      const locker = (await apiRequest("/lockers", { role })).find(item => String(item.id) === id);
      if (!locker) throw new Error("The selected locker is no longer available.");
      const result = await apiRequest(`/lockers/${id}/maintenance`, {
        method: "POST",
        role,
        body: { action: locker.status === "MAINTENANCE" ? "RESTORE" : "MAINTENANCE" },
      });
      notifyUser(result.message || "Locker maintenance status updated.", "success");
      await loadAdminLockers();
    } else if (button.dataset.pageAction === "parcel-allocate") {
      await apiRequest(`/parcels/${id}/allocate`, { method: "POST", role, body: {} });
      notifyUser("Parcel allocated successfully.", "success");
      await loadAdminParcels();
    } else if (button.dataset.pageAction === "parcel-place") {
      const result = await apiRequest(`/parcels/${id}/confirm-placement`, { method: "POST", role, body: {} });
      notifyUser(result.message || "Parcel placement confirmed.", "success");
      await loadAdminParcels();
    } else if (button.dataset.pageAction === "parcel-release") {
      if (!window.confirm("Confirm that this parcel has been collected and release its locker?")) return;
      const result = await apiRequest(`/parcels/${id}/admin-release`, { method: "POST", role, body: {} });
      notifyUser(result.message || "Parcel collection recorded.", "success");
      await loadAdminParcels();
    } else if (button.dataset.pageAction === "parcel-delete") {
      if (!window.confirm("Delete this registered parcel? Only parcels that have never been allocated can be deleted.")) return;
      const result = await apiRequest(`/parcels/${id}`, { method: "DELETE", role });
      notifyUser(result.message || "Parcel registration deleted.", "success");
      await loadAdminParcels();
    }
    clearError();
  } catch (error) {
    fail(error, "Unable to complete that action.");
  } finally {
    button.disabled = false;
    closeLockerActionPortal();
  }
}

async function loadAdminAlerts() {
  const body = page.querySelector("[data-alert-rows]");
  const alerts = await apiRequest("/alerts", { role });
  if (!Array.isArray(alerts)) throw new TypeError("The alert API returned an invalid response.");
  const filter = page.querySelector("[data-alert-filter]")?.value || "ALL";
  const visible = alerts.filter(alert => filter === "ALL" || (filter === "SOLVED" ? alert.active !== true : alert.active === true));
  if (!visible.length) {
    messageRow(body, 7, "No sensor alerts are recorded.");
    return;
  }
  body.replaceChildren();
  visible.forEach((alert, index) => {
    const row = document.createElement("tr");
    addCell(row, String(index + 1));
    addCell(row, alert.lockerCode || "—");
    addCell(row, alert.lockerLocation || "—");
    addCell(row, alert.message || `${alert.sensorType || "Sensor"} alert`);
    addStatusCell(row, alert.active === true ? "UNSOLVED" : "SOLVED", alert.active === true ? "unresolved" : "solved");
    addCell(row, date(alert.detectedAt));
    addCell(row, alert.resolvedAt ? date(alert.resolvedAt) : "—");
    body.append(row);
  });
}

function renderCounts(container, entries) {
  container.replaceChildren();
  for (const [label, value] of entries) {
    const item = document.createElement("div");
    item.className = "department-card";
    const name = document.createElement("span");
    name.textContent = label;
    const count = document.createElement("b");
    count.textContent = String(value);
    item.append(name, count);
    container.append(item);
  }
}

function renderAnalyticsChart(container, entries) {
    container.replaceChildren();
    const width = 520;
    const height = 260;
    const margin = { top: 16, right: 12, bottom: 48, left: 40 };
    const chartWidth = width - margin.left - margin.right;
    const chartHeight = height - margin.top - margin.bottom;
    const maxValue = Math.max(1, ...entries.map(([, value]) => Number(value) || 0));
    const slotWidth = chartWidth / entries.length;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "Database-backed analytics chart");
    svg.classList.add("analytics-bar-chart");
    for (let tick = 0; tick <= 4; tick += 1) {
      const y = margin.top + chartHeight - (chartHeight * tick / 4);
      const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
      line.setAttribute("x1", margin.left);
      line.setAttribute("x2", width - margin.right);
      line.setAttribute("y1", y);
      line.setAttribute("y2", y);
      line.setAttribute("stroke", "#edf0f5");
      svg.append(line);
      const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
      label.setAttribute("x", margin.left - 8);
      label.setAttribute("y", y + 4);
      label.setAttribute("text-anchor", "end");
      label.setAttribute("fill", "#8792a3");
      label.setAttribute("font-size", "10");
      label.textContent = String(Math.round(maxValue * tick / 4));
      svg.append(label);
    }
    entries.forEach(([label, rawValue, color], index) => {
      const value = Number(rawValue) || 0;
      const barHeight = chartHeight * value / maxValue;
      const x = margin.left + index * slotWidth + slotWidth * 0.18;
      const y = margin.top + chartHeight - barHeight;
      const bar = document.createElementNS("http://www.w3.org/2000/svg", "rect");
      bar.setAttribute("x", x);
      bar.setAttribute("y", y);
      bar.setAttribute("width", slotWidth * 0.64);
      bar.setAttribute("height", barHeight);
      bar.setAttribute("rx", "5");
      bar.setAttribute("fill", color);
      const title = document.createElementNS("http://www.w3.org/2000/svg", "title");
      title.textContent = `${label}: ${value}`;
      bar.append(title);
      svg.append(bar);
      const valueLabel = document.createElementNS("http://www.w3.org/2000/svg", "text");
      valueLabel.setAttribute("x", x + slotWidth * 0.32);
      valueLabel.setAttribute("y", Math.max(margin.top + 12, y - 6));
      valueLabel.setAttribute("text-anchor", "middle");
      valueLabel.setAttribute("fill", "#34435b");
      valueLabel.setAttribute("font-size", "11");
      valueLabel.setAttribute("font-weight", "700");
      valueLabel.textContent = String(value);
      svg.append(valueLabel);
      const nameLabel = document.createElementNS("http://www.w3.org/2000/svg", "text");
      nameLabel.setAttribute("x", x + slotWidth * 0.32);
      nameLabel.setAttribute("y", height - 18);
      nameLabel.setAttribute("text-anchor", "middle");
      nameLabel.setAttribute("fill", "#667085");
      nameLabel.setAttribute("font-size", "9");
      nameLabel.textContent = label;
      svg.append(nameLabel);
    });
  container.append(svg);
}

async function loadAdminAnalytics() {
  const [lockers, parcels] = await Promise.all([
    apiRequest("/lockers", { role }),
    apiRequest("/parcels", { role }),
  ]);
  renderAnalyticsChart(
    page.querySelector("[data-locker-analytics]"),
    [
      ["Available", lockers.filter(locker => locker.status === "AVAILABLE").length, "#2169E8"],
      ["Reserved", lockers.filter(locker => ["RESERVED", "ALLOCATED"].includes(locker.status)).length, "#2169E8"],
      ["Occupied", lockers.filter(locker => locker.status === "OCCUPIED").length, "#2169E8"],
      ["Maintenance", lockers.filter(locker => ["MAINTENANCE", "FAULTY"].includes(locker.status)).length, "#2169E8"],
    ],
  );
  renderAnalyticsChart(
    page.querySelector("[data-parcel-analytics]"),
    [
      ["Pending", parcels.filter(parcel => parcel.status === "PENDING").length, "#7956D8"],
      ["Allocated", parcels.filter(parcel => parcel.status === "ALLOCATED").length, "#7956D8"],
      ["Ready", parcels.filter(parcel => ["READY", "COLLECTION_PENDING_DOOR_CLOSURE"].includes(parcel.status)).length, "#7956D8"],
      ["Collected", parcels.filter(parcel => parcel.status === "COLLECTED").length, "#7956D8"],
      ["Cancelled", parcels.filter(parcel => parcel.status === "CANCELLED").length, "#7956D8"],
    ],
  );
}

async function loadAdminHistory() {
  const body = page.querySelector("[data-history-rows]");
  const parcels = await apiRequest("/parcels", { role });
  const collected = parcels.filter(parcel => parcel.status === "COLLECTED").sort((a, b) => Date.parse(b.collectedAt || "") - Date.parse(a.collectedAt || ""));
  const count = page.querySelector("[data-history-count]");
  if (count) count.textContent = String(collected.length);
  if (!collected.length) {
    messageRow(body, 7, "No collected parcels are recorded.");
    return;
  }
  body.replaceChildren();
  collected.forEach((parcel, index) => {
    const row = document.createElement("tr");
    addCell(row, String(index + 1));
    addCell(row, parcel.trackingCode);
    addCell(row, parcel.parcelName);
    const student = document.createElement("td");
    const studentId = document.createElement("strong"); studentId.textContent = text(parcel.studentSrNumber);
    const studentName = document.createElement("span"); studentName.textContent = text(parcel.recipientName);
    const studentEmail = document.createElement("small"); studentEmail.textContent = text(parcel.studentEmail);
    student.append(studentId, document.createElement("br"), studentName, document.createElement("br"), studentEmail);
    row.append(student);
    const locker = document.createElement("td");
    const lockerCode = document.createElement("strong"); lockerCode.textContent = text(parcel.locker?.code);
    const lockerLocation = document.createElement("span"); lockerLocation.textContent = text(parcel.locker?.location);
    locker.append(lockerCode, document.createElement("br"), lockerLocation);
    row.append(locker);
    addStatusCell(row, "COLLECTED", "collected");
    addCell(row, date(parcel.collectedAt));
    body.append(row);
  });
}

async function loadAdminActivity() {
  const body = page.querySelector("[data-activity-rows]");
  const events = await apiRequest("/history", { role });
  const filter = page.querySelector("[data-activity-filter]").value;
  const rows = events.filter(event => filter === "ALL" || event.action === filter);
  if (!rows.length) {
    messageRow(body, 4, "No activity matches this filter.");
    return;
  }
  body.replaceChildren();
  for (const activity of rows) {
    const row = document.createElement("tr");
    addCell(row, activity.action);
    addCell(row, activity.details);
    addCell(row, activity.actor);
    addCell(row, date(activity.createdAt));
    body.append(row);
  }
}

async function loadStudentParcels() {
  const body = page.querySelector("[data-student-parcels]");
  const parcels = await apiRequest("/student/parcels", { role });
  if (!Array.isArray(parcels)) throw new TypeError("The Student parcel API returned an invalid response.");
  if (!parcels.length) {
    messageRow(body, 5, "No parcels are registered to your account.");
    return;
  }
  body.replaceChildren();
  for (const parcel of parcels) {
    const row = document.createElement("tr");
    addCell(row, parcel.trackingCode);
    addCell(row, parcel.parcelName);
    addCell(row, parcel.locker?.code);
    addCell(row, parcel.status);
    addCell(row, date(parcel.createdAt));
    body.append(row);
  }
}

async function initStudentParcels() {
  const form = page.querySelector("[data-student-parcel-register]");
  let requestId = "";
  form.elements.parcelName.addEventListener("input", () => { requestId = ""; });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    try {
      requestId ||= newRequestId();
      const result = await apiRequest("/student/parcels", {
        method: "POST",
        role,
        body: {
          parcelName: form.elements.parcelName.value.trim(),
          requestId,
        },
      });
      form.reset();
      requestId = "";
      notifyUser(result.status === "PENDING"
        ? "Parcel registered. It is awaiting Admin locker allocation."
        : "Parcel registration already exists.", result.status === "PENDING" ? "success" : "info", {
          notificationCategory: result.status === "PENDING" ? "PARCEL_REGISTERED" : undefined,
        });
      clearError();
      await loadStudentParcels();
    } catch (error) {
      fail(error, "Unable to register the parcel.");
    }
  });
  await loadStudentParcels();
  return loadStudentParcels;
}

async function loadStudentHistory() {
  const body = page.querySelector("[data-student-history]");
  const parcels = await apiRequest("/student/parcels", { role });
  const history = parcels.filter(parcel => ["COLLECTED", "CANCELLED"].includes(parcel.status));
  if (!history.length) {
    messageRow(body, 6, "No collected or cancelled parcels are recorded.");
    return;
  }
  body.replaceChildren();
  for (const parcel of history) {
    const row = document.createElement("tr");
    addCell(row, parcel.trackingCode);
    addCell(row, parcel.parcelName);
    addCell(row, parcel.locker?.code);
    addCell(row, parcel.status);
    addCell(row, date(parcel.collectedAt || parcel.cancelledAt));
    addCell(row, parcel.cancellationReason);
    body.append(row);
  }
}

async function loadStudentProfile() {
  const profile = await apiRequest("/student/profile", { role });
  page.querySelector("[data-profile-name]").textContent = text(profile.name, "Student");
  page.querySelector("[data-profile-details]").textContent = [
    profile.srNumber,
    profile.email,
    profile.branch,
  ].filter(Boolean).join(" · ");
}

function initStudentSettings() {
  const form = page.querySelector("[data-student-password]");
  const captchaButton = page.querySelector("[data-password-captcha]");
  const captchaPanel = page.querySelector("[data-password-captcha-code]");
  const captchaCode = captchaPanel.querySelector("b");
  const captchaTimer = page.querySelector("[data-password-captcha-timer]");
  let challengeId = "";
  let challengeSeconds = 0;
  captchaButton.addEventListener("click", async () => {
    try {
      const data = await apiRequest("/auth/login/captcha", { method: "POST", role, body: {} });
      challengeId = data.challengeId;
      challengeSeconds = data.expiresInSeconds;
      captchaCode.textContent = data.challengeCode;
      captchaTimer.textContent = `Expires in ${challengeSeconds}s`;
      captchaPanel.hidden = false;
      clearError();
    } catch (error) {
      fail(error, "Unable to generate a password-change CAPTCHA.");
    }
  });
  window.setInterval(() => {
    if (!challengeId || challengeSeconds <= 0) return;
    challengeSeconds -= 1;
    captchaTimer.textContent = challengeSeconds > 0
      ? `Expires in ${challengeSeconds}s`
      : "CAPTCHA expired.";
  }, 1000);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const values = new FormData(form);
    if (values.get("newPassword") !== values.get("confirmPassword")) {
      fail(new Error("New passwords do not match."), "New passwords do not match.");
      return;
    }
    if (!challengeId || challengeSeconds <= 0) {
      fail(new Error("Generate a valid CAPTCHA before changing your password."), "Generate a valid CAPTCHA first.");
      return;
    }
    try {
      await apiRequest("/student/password", {
        method: "POST",
        role,
        body: {
          currentPassword: String(values.get("currentPassword")),
          newPassword: String(values.get("newPassword")),
          confirmPassword: String(values.get("confirmPassword")),
          captchaChallengeId: challengeId,
          captchaCode: String(values.get("captchaCode")),
        },
      });
      notifyUser("Password changed successfully.", "success");
      form.reset();
      challengeId = "";
      challengeSeconds = 0;
      captchaPanel.hidden = true;
      clearError();
    } catch (error) {
      fail(error, "Unable to change the password.");
    }
  });
  return loadStudentProfile;
}

function collectionStatus(
  message,
  isError = false,
  { persistent = false, notificationCategory } = {},
) {
  notifyUser(message, isError ? "error" : "info", {
    persistent,
    notificationCategory,
  });
}

async function getLocationProof(parcelId, locationMode) {
  if (!locationMode?.configured) {
    throw new Error(locationMode?.message || "Location verification is not configured for this locker.");
  }
  let verification;
  if (locationMode.mode === "SIMULATION") {
    verification = { simulationAcknowledged: true };
  } else if (locationMode.mode === "GEOFENCE") {
    if (!navigator.geolocation) throw new Error("This browser does not support geolocation.");
    const position = await new Promise((resolve, reject) => {
      navigator.geolocation.getCurrentPosition(resolve, reject, {
        enableHighAccuracy: true,
        maximumAge: 0,
        timeout: 10000,
      });
    });
    verification = {
      latitude: position.coords.latitude,
      longitude: position.coords.longitude,
    };
  } else {
    throw new Error(locationMode.message || "Location verification is disabled.");
  }
  const result = await apiRequest(`/student/parcels/${parcelId}/location-verification`, {
    method: "POST",
    role,
    body: verification,
  });
  return result.verificationToken;
}

async function initStudentCollection() {
  const select = page.querySelector("[data-collection-parcel]");
  const steps = page.querySelector("[data-collection-steps]");
  const captchaDisplay = page.querySelector("[data-collection-captcha]");
  const captchaInput = page.querySelector("[data-captcha-input]");
  const captchaTimer = page.querySelector("[data-captcha-timer]");
  const verifyCaptchaButton = page.querySelector("[data-captcha-verify]");
  const requestCodeButton = page.querySelector("[data-request-code]");
  const codeField = page.querySelector("[data-code-field]");
  const codeInput = page.querySelector("[data-collection-code]");
  const openButton = page.querySelector("[data-collection-open]");
  const closeButton = page.querySelector("[data-collection-close]");
  const confirmButton = page.querySelector("[data-collection-confirm]");
  let parcels = [];
  let locationMode = null;
  let captcha = null;
  let captchaToken = "";
  let seconds = 0;
  let codeExpiresAt = null;
  let codeExpiryTimer = null;
  let selected = null;

  async function load() {
    parcels = await apiRequest("/student/parcels", { role });
    if (!Array.isArray(parcels)) throw new TypeError("The collection API returned an invalid response.");
    const eligible = parcels.filter(item => [
      "READY",
      "COLLECTION_PENDING_DOOR_CLOSURE",
    ].includes(item.status));
    select.replaceChildren();
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = eligible.length ? "Choose a parcel" : "No parcels are ready";
    select.append(placeholder);
    for (const parcel of eligible) {
      const option = document.createElement("option");
      option.value = String(parcel.id);
      option.textContent = `${parcel.parcelName || "Parcel"} · ${parcel.trackingCode} · ${parcel.locker?.code || "—"}`;
      select.append(option);
    }
    if (selected && eligible.some(item => String(item.id) === String(selected.id))) {
      selected = eligible.find(item => String(item.id) === String(selected.id));
      select.value = String(selected.id);
      showWorkflow();
    } else {
      selected = null;
      steps.hidden = true;
    }
  }

  async function startCaptcha() {
    if (!selected) return;
    try {
      const data = await apiRequest(`/student/parcels/${selected.id}/captcha`, {
        method: "POST",
        role,
        body: {},
      });
      captcha = data.challengeId;
      captchaToken = "";
      seconds = Number(data.expiresInSeconds) || 30;
      captchaDisplay.textContent = data.challengeCode;
      captchaTimer.textContent = `Expires in ${seconds}s`;
      captchaInput.value = "";
      requestCodeButton.disabled = true;
      collectionStatus("Complete and verify the CAPTCHA for this parcel.");
    } catch (error) {
      collectionStatus(error.message || "Unable to generate the collection CAPTCHA.", true);
    }
  }

  function showWorkflow() {
    steps.hidden = false;
    const pending = selected?.status === "COLLECTION_PENDING_DOOR_CLOSURE";
    verifyCaptchaButton.hidden = pending;
    requestCodeButton.hidden = pending;
    page.querySelector("[data-captcha-refresh]").hidden = pending;
    captchaInput.disabled = pending;
    codeField.hidden = !codeExpiresAt;
    openButton.hidden = !codeExpiresAt;
    closeButton.hidden = !pending || selected?.collectionMode !== "SIMULATION" || !selected?.simulatedDoorOpen;
    confirmButton.hidden = !pending || Boolean(selected?.simulatedDoorOpen);
  }

  select.addEventListener("change", async () => {
    if (codeExpiryTimer) window.clearInterval(codeExpiryTimer);
    codeExpiryTimer = null;
    selected = parcels.find(item => String(item.id) === select.value) || null;
    locationMode = null;
    captcha = null;
    captchaToken = "";
    codeExpiresAt = null;
    codeInput.value = "";
    if (!selected) {
      steps.hidden = true;
      return;
    }
    showWorkflow();
    if (selected.status === "READY") {
      try {
        locationMode = await apiRequest(`/student/parcels/${selected.id}/location-verification/mode`, { role });
        if (!locationMode.configured) throw new Error(locationMode.message);
        await startCaptcha();
      } catch (error) {
        collectionStatus(error.message || "Collection verification is unavailable.", true);
      }
    }
  });

  page.querySelector("[data-captcha-refresh]").addEventListener("click", startCaptcha);
  verifyCaptchaButton.addEventListener("click", async () => {
    if (!captcha || seconds <= 0 || !/^\d{6}$/.test(captchaInput.value)) {
      collectionStatus("Enter the active six-digit CAPTCHA.", true);
      return;
    }
    try {
      const data = await apiRequest(`/student/parcels/${selected.id}/captcha/verify`, {
        method: "POST",
        role,
        body: { challengeId: captcha, code: captchaInput.value },
      });
      captchaToken = data.verificationToken;
      requestCodeButton.disabled = false;
      collectionStatus("CAPTCHA verified. Continue to request your collection code.");
      clearError();
    } catch (error) {
      collectionStatus(error.message || "CAPTCHA verification failed.", true);
    }
  });

  requestCodeButton.addEventListener("click", async () => {
    if (!captchaToken || seconds <= 0) {
      collectionStatus("Verify the CAPTCHA before requesting a collection code.", true);
      return;
    }
    try {
      const verificationToken = await getLocationProof(selected.id, locationMode);
      const data = await apiRequest(`/student/parcels/${selected.id}/otp`, {
        method: "POST",
        role,
        body: {
          verificationToken,
          captchaVerificationToken: captchaToken,
        },
      });
      if (!/^\d{6}$/.test(String(data.code ?? ""))) {
        throw new TypeError("The collection API returned an invalid code.");
      }
      codeExpiresAt = data.expiresAt;
      captchaToken = "";
      codeInput.value = String(data.code);
      requestCodeButton.disabled = true;
      codeField.hidden = false;
      openButton.hidden = false;
      showWorkflow();
      collectionStatus(
        `Collection code issued. Enter it before ${date(data.expiresAt)}.`,
      );
      if (codeExpiryTimer) window.clearInterval(codeExpiryTimer);
      codeExpiryTimer = window.setInterval(() => {
        if (Date.parse(codeExpiresAt) > Date.now()) return;
        codeExpiresAt = null;
        window.clearInterval(codeExpiryTimer);
        codeExpiryTimer = null;
        codeInput.value = "";
        showWorkflow();
        void startCaptcha();
      }, 1000);
      await load();
    } catch (error) {
      collectionStatus(error.message || "Unable to request a collection code.", true);
    }
  });

  openButton.addEventListener("click", async () => {
    if (!selected || !/^\d{6}$/.test(codeInput.value)) {
      collectionStatus("Enter the six-digit collection code.", true);
      return;
    }
    try {
      const verificationToken = await getLocationProof(selected.id, locationMode);
      const result = await apiRequest(`/student/parcels/${selected.id}/open`, {
        method: "POST",
        role,
        body: { code: codeInput.value, verificationToken },
      });
      codeExpiresAt = null;
      codeInput.value = "";
      collectionStatus(result.status === "COLLECTED"
        ? "Parcel collected successfully."
        : "Collection is in progress. Follow the instructions at the locker.",
        false,
        { notificationCategory: result.status === "COLLECTED" ? "PARCEL_COLLECTED" : undefined },
      );
      await load();
    } catch (error) {
      const notificationCategory = error.data?.status === "CANCELLED"
        ? "PARCEL_CANCELLED"
        : error.status === 410 ? "OTP_EXPIRED" : undefined;
      collectionStatus(error.message || "Unable to verify the collection code.", true, { notificationCategory });
      await load();
    }
  });

  closeButton.addEventListener("click", async () => {
    try {
      const result = await apiRequest(`/student/parcels/${selected.id}/simulate-close`, {
        method: "POST",
        role,
        body: {},
      });
      collectionStatus(result.message || "The simulated locker door is closed.", false, {
        notificationCategory: "DOOR_CLOSED",
      });
      await load();
    } catch (error) {
      collectionStatus(error.message || "Unable to continue the simulated collection.", true);
    }
  });

  confirmButton.addEventListener("click", async () => {
    try {
      const result = await apiRequest(`/student/parcels/${selected.id}/confirm-collection`, {
        method: "POST",
        role,
        body: {},
      });
      if (result.status !== "COLLECTED") throw new Error("Collection is not ready to be confirmed.");
      collectionStatus("Parcel collected successfully.", false, {
        notificationCategory: "PARCEL_COLLECTED",
      });
      selected = null;
      await load();
    } catch (error) {
      collectionStatus(error.message || "Unable to confirm collection.", true);
    }
  });

  window.setInterval(() => {
    if (!captcha || seconds <= 0) return;
    seconds -= 1;
    captchaTimer.textContent = seconds > 0 ? `Expires in ${seconds}s` : "CAPTCHA expired.";
    if (seconds === 0) {
      captchaToken = "";
      requestCodeButton.disabled = true;
    }
  }, 1000);
  window.addEventListener("pagehide", () => {
    if (codeExpiryTimer) window.clearInterval(codeExpiryTimer);
  });
  await load();
  return load;
}

const initializers = {
  "admin-students": initAdminStudents,
  "admin-parcels": initAdminParcels,
  "student-parcels": initStudentParcels,
  "student-collection": initStudentCollection,
  "student-settings": async () => {
    await loadStudentProfile();
    return initStudentSettings();
  },
};
const loaders = {
  "admin-students": loadAdminStudents,
  "admin-lockers": loadAdminLockers,
  "admin-parcels": loadAdminParcels,
  "admin-alerts": loadAdminAlerts,
  "admin-analytics": loadAdminAnalytics,
  "admin-history": loadAdminHistory,
  "admin-activity": loadAdminActivity,
  "student-parcels": loadStudentParcels,
  "student-history": loadStudentHistory,
  "student-settings": loadStudentProfile,
};
let initialized = false;
let refreshPage = null;
let searchDebounceTimer = null;

async function reloadPage() {
  clearError();
  try {
    const load = initialized ? (refreshPage || loaders[pageType]) : (initializers[pageType] || loaders[pageType]);
    if (!load) throw new Error("This portal page is not configured.");
    const refresh = await load();
    if (!initialized) {
      refreshPage = typeof refresh === "function" ? refresh : loaders[pageType] || null;
      initialized = true;
    }
  } catch (error) {
    if (pageType === "admin-lockers") {
      messageRow(page.querySelector("[data-locker-rows]"), 6, "Locker data is unavailable. Use Refresh to try again.");
    } else if (pageType === "admin-parcels") {
      messageRow(page.querySelector("[data-admin-parcels]"), 6, "Parcel data is unavailable. Use Refresh to try again.");
    }
    fail(error, "Unable to load this page. Please try again.");
  }
}

if (page) {
  page.querySelector("[data-page-refresh]")?.addEventListener("click", async () => {
    await reloadPage();
    notifyUser("Page refreshed.", "success");
  });
  page.addEventListener("click", event => {
    if (pageType.startsWith("admin-")) {
      void handleAdminAction(event);
    }
  });
  page.querySelector("[data-locker-search]")?.addEventListener("input", () => {
    window.clearTimeout(searchDebounceTimer);
    searchDebounceTimer = window.setTimeout(() => void reloadPage(), 250);
  });
  page.querySelector("[data-activity-filter]")?.addEventListener("change", () => void reloadPage());
  if (pageType === "admin-alerts") {
    const menu = page.querySelector("[data-alert-filter-menu]");
    const toggle = menu?.querySelector("[data-alert-filter-toggle]");
    const dropdown = menu?.querySelector("[data-alert-filter-dropdown]");
    const select = menu?.querySelector("[data-alert-filter]");
    toggle?.addEventListener("click", event => {
      event.stopPropagation();
      const isOpen = !dropdown.hidden;
      dropdown.hidden = isOpen;
      toggle.setAttribute("aria-expanded", String(!isOpen));
    });
    menu?.querySelectorAll("[data-alert-filter-option]").forEach(option => option.addEventListener("click", () => {
      const value = option.dataset.alertFilterOption;
      select.value = value;
      toggle.firstChild.textContent = `${option.textContent} `;
      menu.querySelectorAll("[data-alert-filter-option]").forEach(item => item.setAttribute("aria-selected", String(item === option)));
      dropdown.hidden = true;
      toggle.setAttribute("aria-expanded", "false");
      void reloadPage();
    }));
    page.addEventListener("click", event => {
      if (menu && !menu.contains(event.target)) {
        dropdown.hidden = true;
        toggle.setAttribute("aria-expanded", "false");
      }
    });
  }
  if (pageType === "admin-lockers") {
    document.addEventListener("click", event => {
      if (event.target.closest(".locker-action-portal")) {
        void handleAdminAction(event);
      } else if (!event.target.closest(".locker-action-menu")) {
        closeLockerActionPortal();
      }
    });
    window.addEventListener("resize", closeLockerActionPortal);
    window.addEventListener("scroll", closeLockerActionPortal, true);
  }

  window.scdlsSessionReady?.then(session => {
    if (!session) return;
    void reloadPage();
    if (["admin-alerts", "admin-lockers", "admin-activity"].includes(pageType)) {
      refreshTimer = window.setInterval(() => void reloadPage(), 5000);
    } else if (pageType === "admin-students") {
      refreshTimer = window.setInterval(() => void reloadPage(), 30000);
    }
  }).catch(error => fail(error, "Unable to verify your account."));
  window.addEventListener("pagehide", () => {
    window.clearTimeout(searchDebounceTimer);
    if (refreshTimer) window.clearInterval(refreshTimer);
  });
}
