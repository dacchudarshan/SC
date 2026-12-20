export const DEVICE_SENSOR_SOURCES = new Set([
  "PHYSICAL",
  "PICO_W",
  "WOKWI_SIMULATED",
  "SOFTWARE_SIMULATED",
]);

export const SENSOR_STALE_AFTER_MS = 15_000;

export function readingTimestampMs(reading) {
  const timestamp = reading?.received_at || reading?.timestamp;
  const value = Date.parse(timestamp);
  return Number.isFinite(value) ? value : null;
}

export function latestReadingByLocker(readings) {
  const latest = new Map();
  for (const reading of readings) {
    const lockerId = String(reading?.locker_id || "");
    const receivedAt = readingTimestampMs(reading);
    if (!lockerId || receivedAt === null) continue;
    const previous = latest.get(lockerId);
    if (!previous || receivedAt > previous.receivedAt) {
      latest.set(lockerId, { reading, receivedAt });
    }
  }
  return latest;
}

export function deviceConnection(reading, now = Date.now(), staleAfterMs = SENSOR_STALE_AFTER_MS) {
  if (!DEVICE_SENSOR_SOURCES.has(reading?.source)) return "NOT CONNECTED";
  const timestamp = readingTimestampMs(reading);
  if (timestamp === null || timestamp > now) return "UNAVAILABLE";
  return now - timestamp < staleAfterMs ? "LIVE" : "STALE";
}

export function lockerAvailability(reading, connection) {
  const distance = Number(reading?.distance_cm);
  const healthyDistance = Number.isFinite(distance) && distance >= 2 && distance <= 400;
  const sensorsHealthy = reading?.ultrasonic_status === "HEALTHY"
    && reading?.magnetic_status === "HEALTHY";
  if (
    connection === "LIVE"
    && sensorsHealthy
    && healthyDistance
    && reading?.door_status === "CLOSED"
    && reading?.magnetic_contact_status === "CLOSED"
    && reading?.availability === "AVAILABLE"
  ) {
    return "AVAILABLE";
  }
  return "NOT AVAILABLE";
}
