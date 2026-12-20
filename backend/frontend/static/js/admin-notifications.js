import { notifyOnNextPage, notifyUser } from "./auth-client.js?v=notifications-v1";
import { sensorReadingChanges } from "./sensor-notification-state.mjs";
import { SENSOR_STALE_AFTER_MS } from "./sensor-data.js?v=notifications-v1";

const DEVICE_SOURCES = new Set(["PICO_W", "WOKWI_SIMULATED", "PHYSICAL"]);
const LOCKER_IDS = new Set([
  "LOCKER_001",
  "LOCKER_002",
  "LOCKER_003",
  "LOCKER_004",
  "LOCKER_005",
]);
let socket = null;
let retryTimer = null;
let staleTimer = null;
let retryDelay = 1000;
let pageIsClosing = false;
let hasConnected = false;
let connectionWarningShown = false;
const lockerStates = new Map();

function emitSensorEvent(reading) {
  const lockerId = String(reading.locker_id || "");
  if (!LOCKER_IDS.has(lockerId)) return;
  window.dispatchEvent(new CustomEvent("campuslock:sensor:reading", {
    detail: { reading },
  }));
  if (!DEVICE_SOURCES.has(reading.source)) return;
  const timestamp = Date.parse(reading.received_at || reading.timestamp || "");
  if (!Number.isFinite(timestamp) || timestamp > Date.now()) {
    console.error("Ignoring a persisted sensor event with an invalid timestamp.");
    return;
  }

  const tracked = lockerStates.get(lockerId);
  const previous = tracked?.state || null;
  const { state, events } = sensorReadingChanges(previous, reading);
  if (state === previous && events.length === 0) return;

  if (tracked?.staleNotified) {
    notifyUser(`${lockerId} telemetry has resumed.`, "success");
  }
  lockerStates.set(lockerId, {
    state,
    timestamp,
    staleNotified: false,
  });

  for (const event of events) {
    const message = {
      "door-open": `${lockerId} reports its door open. Inspect the locker and close the door.`,
      "sensor-fault": `A sensor fault was reported for ${lockerId}. Check the ultrasonic and magnetic sensors.`,
      "door-closed": `${lockerId} reports that its door is closed.`,
      "sensor-recovered": `Sensor health recovered for ${lockerId}.`,
      "occupancy-changed": `${lockerId} occupancy changed to ${event.availability}.`,
    }[event.type];
    if (!message) {
      console.error(`Ignoring an unknown sensor notification event: ${event.type}`);
      continue;
    }
    notifyUser(message, event.tone, {
      dedupeKey: `sensor:${lockerId}:${state.id}:${event.type}`,
    });
  }
}

function checkStaleLockers() {
  const now = Date.now();
  for (const [lockerId, tracked] of lockerStates) {
    if (tracked.staleNotified || now - tracked.timestamp < SENSOR_STALE_AFTER_MS) continue;
    tracked.staleNotified = true;
    notifyUser(
      `No recent sensor telemetry has been received from ${lockerId}. Check its connection.`,
      "critical",
      { dedupeKey: `sensor:${lockerId}:telemetry-stale` },
    );
  }
}

function publishConnection(connected, message) {
  window.dispatchEvent(new CustomEvent("campuslock:sensor:connection", {
    detail: { connected, message },
  }));
}

function warnConnection(message) {
  if (connectionWarningShown) return;
  notifyUser(message, "warning", { dedupeKey: "admin-sensor-stream-disconnected" });
  connectionWarningShown = true;
}

function connect() {
  if (pageIsClosing) return;
  if (typeof WebSocket === "undefined") {
    publishConnection(false, "WebSocket unavailable; REST refresh remains active.");
    warnConnection("Live sensor updates are unavailable in this browser.");
    return;
  }

  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  try {
    socket = new WebSocket(`${protocol}//${window.location.host}/ws/admin/sensors/`);
  } catch (error) {
    console.error("Could not start the Admin sensor notification stream.", error);
    publishConnection(false, "WebSocket unavailable; REST refresh remains active.");
    warnConnection("Live sensor updates could not connect; automatic reconnection is in progress.");
    scheduleReconnect();
    return;
  }

  socket.addEventListener("open", () => {
    retryDelay = 1000;
    connectionWarningShown = false;
    publishConnection(true, "WebSocket connected; REST refresh remains active.");
    if (hasConnected) notifyUser("Live sensor updates have reconnected.", "success");
    hasConnected = true;
  });
  socket.addEventListener("message", event => {
    try {
      const message = JSON.parse(event.data);
      if (
        message?.type !== "sensor.reading"
        || !message.reading
        || typeof message.reading.locker_id !== "string"
      ) {
        throw new TypeError("The sensor WebSocket returned an invalid event.");
      }
      emitSensorEvent(message.reading);
    } catch (error) {
      console.error("Could not process a persisted sensor WebSocket event.", error);
    }
  });
  socket.addEventListener("close", event => {
    socket = null;
    if (pageIsClosing || event.code === 1000) return;
    if (event.code === 4401) {
      const flashSaved = notifyOnNextPage("Your Admin session has expired. Please sign in again.", "warning", "ADMIN");
      const redirect = () => window.location.assign("/login?role=admin");
      if (flashSaved) redirect();
      else window.setTimeout(redirect, 2000);
      return;
    }
    if (event.code === 4403) {
      const flashSaved = notifyOnNextPage("This page is not available for your account role.", "error", "ADMIN");
      const redirect = () => window.location.assign("/access-denied?role=admin");
      if (flashSaved) redirect();
      else window.setTimeout(redirect, 2000);
      return;
    }
    publishConnection(false, "WebSocket disconnected; REST refresh remains active.");
    warnConnection("Live sensor updates disconnected; automatic reconnection is in progress.");
    scheduleReconnect();
  });
  socket.addEventListener("error", error => {
    console.error("Admin sensor WebSocket transport reported an error.", error);
  });
}

function scheduleReconnect() {
  if (pageIsClosing || retryTimer) return;
  retryTimer = window.setTimeout(() => {
    retryTimer = null;
    connect();
  }, retryDelay);
  retryDelay = Math.min(retryDelay * 2, 30_000);
}

window.scdlsSessionReady?.then(session => {
  if (!session || session.user?.mustChangeCredentials) return;
  staleTimer = window.setInterval(checkStaleLockers, 1000);
  connect();
}).catch(error => {
  console.error("Could not start Admin sensor notifications.", error);
});

window.addEventListener("pagehide", () => {
  pageIsClosing = true;
  if (retryTimer) window.clearTimeout(retryTimer);
  if (staleTimer) window.clearInterval(staleTimer);
  socket?.close(1000, "Page is closing");
});
