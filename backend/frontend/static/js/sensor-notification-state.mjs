const NOTIFICATION_SOURCES = new Set(["PICO_W", "WOKWI_SIMULATED", "PHYSICAL"]);
const FAULT_STATUSES = new Set(["FAULT", "UNHEALTHY", "OFFLINE", "ERROR"]);

function readingIdentity(reading) {
  if (reading.id !== undefined && reading.id !== null) return String(reading.id);
  return String(reading.received_at || reading.timestamp || "");
}

function isSensorFault(reading) {
  return reading.overall_health === "FAULT"
    || FAULT_STATUSES.has(reading.ultrasonic_status)
    || FAULT_STATUSES.has(reading.magnetic_status);
}

function snapshot(reading) {
  if (!reading || !NOTIFICATION_SOURCES.has(reading.source)) return null;
  const id = readingIdentity(reading);
  if (!reading.locker_id || !id) return null;
  return {
    id,
    lockerId: String(reading.locker_id),
    doorOpen: reading.door_status === "OPEN" || reading.magnetic_contact_status === "OPEN",
    sensorFault: isSensorFault(reading),
    availability: reading.availability,
  };
}

export function sensorReadingChanges(previous, reading) {
  const current = snapshot(reading);
  if (!current) return { state: previous, events: [] };
  if (previous?.id === current.id) return { state: previous, events: [] };

  const events = [];
  if (current.doorOpen && !previous?.doorOpen) {
    events.push({ type: "door-open", tone: "critical" });
  }
  if (current.sensorFault && !previous?.sensorFault) {
    events.push({ type: "sensor-fault", tone: "critical" });
  }
  if (previous?.doorOpen && !current.doorOpen) {
    events.push({ type: "door-closed", tone: "success" });
  }
  if (previous?.sensorFault && !current.sensorFault) {
    events.push({ type: "sensor-recovered", tone: "success" });
  }
  if (
    previous?.availability
    && current.availability
    && previous.availability !== current.availability
  ) {
    events.push({
      type: "occupancy-changed",
      tone: "info",
      availability: current.availability,
    });
  }
  return { state: current, events };
}
