import { apiRequest, notifyUser } from "./auth-client.js?v=notifications-v1";

const ROLE = "ADMIN";
const LOCKER_CODES = ["001", "002", "003", "004", "005"];
const LOCKER_LOCATIONS = {
  "001": "GJB Block",
  "002": "SJCE Block",
  "003": "Central Library Block",
  "004": "Laboratory Block",
  "005": "Administrative Block",
};
const host = document.querySelector("[data-premium-3d-view]");
if (!host) throw new Error("The premium 3D View container is missing.");

const sceneHost = host.querySelector("[data-locker-three-scene]");
const statusText = host.querySelector("[data-locker-three-status]");
const errorText = host.querySelector("[data-locker-three-error]");
const detailText = host.querySelector("[data-locker-three-details]");
const controlsHost = host.querySelector("[data-locker-three-controls]");
const refreshButton = host.querySelector("[data-locker-three-refresh]");
const modeButtons = [...host.querySelectorAll("[data-premium-mode]")];
const manualSection = host.querySelector("[data-premium-manual-section]");
const automaticSection = host.querySelector(".premium-3d-detail-section");
const manualForm = host.querySelector("[data-manual-3d-reading]");
const manualLocker = host.querySelector("[data-premium-manual-locker]");
const liveStatus = host.querySelector("[data-premium-live-status]");
const liveDot = host.querySelector("[data-premium-live-dot]");
const activity = host.querySelector("[data-premium-activity]");
const selectedTitle = host.querySelector("[data-premium-selected-title]");
const selectedLocation = host.querySelector("[data-premium-selected-location]");
const selectedStatus = host.querySelector("[data-premium-selected-status]");
const statusCards = host.querySelector("[data-premium-status-cards]");
const details = host.querySelector("[data-premium-details]");
const detailSource = host.querySelector("[data-premium-detail-source]");

let mode = "automatic";
let selectedCode = "001";
let lockers = new Map();
let latestReadings = new Map();
let three = null;
let pollTimer = null;
let destroyed = false;
let sensorFailureReported = false;
let sensorApiUnavailable = false;
const doorOpenStates = new Map();
const activityEntries = [];

function codeOf(value) {
  const code = String(value ?? "").replace(/^LOCKER_/i, "").replace(/[^0-9]/g, "");
  return code ? code.padStart(3, "0") : "";
}

function lockerLocation(code) {
  return LOCKER_LOCATIONS[code] || "Location unavailable";
}

function formatTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata", day: "2-digit", month: "short", year: "numeric",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
  }).format(date);
}

function textValue(value, fallback = "Unavailable") {
  return value === null || value === undefined || value === "" ? fallback : String(value);
}

function sensorLabel(value) {
  if (value === true || value === "HEALTHY") return "Healthy";
  if (value === false || value === "UNHEALTHY") return "Unhealthy";
  return "Unavailable";
}

function sensorClass(value) {
  if (value === true || value === "HEALTHY") return "healthy";
  if (value === false || value === "UNHEALTHY") return "fault";
  return "offline";
}

function lockerStatus(locker) {
  if (!locker) return { label: "Unavailable", className: "offline" };
  const status = String(locker.status || "").toUpperCase();
  if (["OCCUPIED", "ALLOCATED", "RESERVED"].includes(status) || locker.parcelPlaced === true) {
    return { label: "Occupied", className: "occupied" };
  }
  if (status === "AVAILABLE") return { label: "Available", className: "available" };
  return { label: "Unavailable", className: "offline" };
}

function connectionStatus(locker) {
  if (!locker) return { label: "Disconnected", className: "offline" };
  return locker.online === true
    ? { label: "Connected", className: "connected" }
    : { label: "Disconnected", className: "offline" };
}

function currentLocker() {
  return lockers.get(selectedCode) || null;
}

function addActivity(message, tone = "info") {
  if (!activity) return;
  activityEntries.unshift({ message, tone, at: new Date() });
  activityEntries.splice(6);
  activity.replaceChildren();
  for (const entry of activityEntries) {
    const item = document.createElement("li");
    item.className = `premium-3d-activity-${entry.tone}`;
    const stamp = document.createElement("time");
    stamp.textContent = formatTime(entry.at);
    const copy = document.createElement("span");
    copy.textContent = entry.message;
    item.append(stamp, copy);
    activity.append(item);
  }
}

function setError(error, fallback) {
  if (!errorText) return;
  errorText.textContent = error?.message || fallback;
  errorText.hidden = false;
}

function setLive(connected, message) {
  liveStatus.textContent = message;
  liveDot.classList.toggle("is-live", connected);
  liveDot.classList.toggle("is-error", !connected);
}

function latestReadingFor(code) {
  return latestReadings.get(code) || null;
}

function mergedLocker(code) {
  const locker = lockers.get(code);
  const reading = latestReadingFor(code);
  if (!locker) return null;
  return {
    ...locker,
    reading,
    distanceCm: reading?.distance_cm ?? locker.lastDistanceCm,
    door: doorOpenStates.has(code)
      ? (doorOpenStates.get(code) ? "OPEN" : "CLOSED")
      : reading?.door_status || locker.doorStatus || locker.simulatedDoorStatus,
    ultrasonic: reading?.ultrasonic_status || locker.ultrasonicHealthy,
    magnetic: reading?.magnetic_status || locker.reedSwitchHealthy,
    lastUpdated: reading?.received_at || reading?.timestamp || locker.lastTelemetryAt,
  };
}

function renderStatusCards() {
  if (!statusCards) return;
  statusCards.replaceChildren();
  for (const code of LOCKER_CODES) {
    const locker = mergedLocker(code);
    const status = lockerStatus(locker);
    const connection = connectionStatus(locker);
    const button = document.createElement("button");
    button.type = "button";
    button.className = `premium-3d-status-card ${status.className} ${code === selectedCode ? "is-selected" : ""}`;
    button.setAttribute("aria-pressed", String(code === selectedCode));
    button.dataset.lockerCode = code;
    const title = document.createElement("strong");
    title.textContent = `LOCKER_${code}`;
    const state = document.createElement("span");
    state.textContent = status.label;
    const location = document.createElement("small");
    location.textContent = lockerLocation(code);
    const connectionText = document.createElement("small");
    connectionText.textContent = connection.label;
    button.append(title, state, location, connectionText);
    button.addEventListener("click", () => selectLocker(code));
    statusCards.append(button);
  }
}

function renderDetails() {
  const locker = mergedLocker(selectedCode);
  if (!locker) return;
  const status = lockerStatus(locker);
  const connection = connectionStatus(locker);
  selectedTitle.textContent = `LOCKER_${selectedCode}`;
  selectedLocation.textContent = textValue(locker.location, "Location unavailable");
  selectedStatus.textContent = status.label;
  selectedStatus.className = `status ${status.className}`;
  detailSource.textContent = locker.reading ? `PICO_W · ${mode.toUpperCase()}` : `${mode.toUpperCase()} · API`;
  const values = [
    ["Door", textValue(locker.door, "Unavailable")],
    ["Ultrasonic", sensorLabel(locker.ultrasonic)],
    ["Magnetic", sensorLabel(locker.magnetic)],
    ["Distance", locker.distanceCm === null || locker.distanceCm === undefined ? "Unavailable" : `${Number(locker.distanceCm).toFixed(1)} cm`],
    ["Parcel", locker.parcelPlaced === true ? "Stored" : locker.parcelPlaced === false ? "Empty" : "Unavailable"],
    ["Last update", formatTime(locker.lastUpdated)],
  ];
  details.replaceChildren();
  for (const [label, value] of values) {
    const wrapper = document.createElement("div");
    const dt = document.createElement("dt");
    const dd = document.createElement("dd");
    dt.textContent = label;
    dd.textContent = value;
    dd.className = sensorClass(label === "Ultrasonic" ? locker.ultrasonic : label === "Magnetic" ? locker.magnetic : null);
    wrapper.append(dt, dd);
    details.append(wrapper);
  }
  detailText.textContent = `LOCKER_${selectedCode} · ${status.label} · Door ${textValue(locker.door)} · ${connection.label} · ${formatTime(locker.lastUpdated)}`;
}

function renderControls() {
  controlsHost.replaceChildren();
  for (const code of LOCKER_CODES) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "locker-three-select premium-3d-locker-select";
    button.setAttribute("aria-pressed", String(code === selectedCode));
    button.textContent = `LOCKER_${code} · ${lockerLocation(code)}`;
    button.title = lockerLocation(code);
    button.addEventListener("click", () => selectLocker(code));
    controlsHost.append(button);
  }
}

function selectLocker(code, { focus = true } = {}) {
  if (!LOCKER_CODES.includes(code)) return;
  selectedCode = code;
  renderControls();
  renderStatusCards();
  renderDetails();
  three?.select(code);
  if (focus) three?.view("selected");
  if (manualLocker) manualLocker.value = code;
}

function renderManualOptions() {
  if (!manualLocker) return;
  manualLocker.replaceChildren();
  for (const code of LOCKER_CODES) {
    const option = document.createElement("option");
    option.value = code;
    option.textContent = `LOCKER_${code}`;
    option.selected = code === selectedCode;
    manualLocker.append(option);
  }
}

function setMode(nextMode) {
  mode = nextMode === "manual" ? "manual" : "automatic";
  modeButtons.forEach(button => {
    const active = button.dataset.premiumMode === mode;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  manualSection.hidden = mode !== "manual";
  automaticSection.hidden = mode === "manual";
  host.classList.toggle("is-manual", mode === "manual");
  if (mode === "automatic") syncDoorsFromAPI();
  renderDetails();
}

function syncDoorsFromAPI() {
  for (const code of LOCKER_CODES) {
    const locker = mergedLocker(code);
    const state = String(locker?.door || "").toUpperCase() === "OPEN";
    three?.setDoor(code, state);
  }
}

function normalizeReading(reading) {
  const code = codeOf(reading?.locker_id || reading?.lockerId || reading?.code);
  if (!LOCKER_CODES.includes(code)) return null;
  return { ...reading, code };
}

async function loadState({ quiet = false } = {}) {
  if (destroyed) return;
  errorText.hidden = true;
  try {
    const response = await apiRequest("/lockers", { role: ROLE });
    if (!Array.isArray(response)) throw new TypeError("The locker API returned an invalid response.");
    const next = new Map(response.map(item => [codeOf(item.code), item]).filter(([code]) => LOCKER_CODES.includes(code)));
    lockers = next;
    if (!sensorApiUnavailable) {
      try {
        const readings = await apiRequest("/sensors/readings/?limit=200", { role: ROLE });
        latestReadings = new Map();
        if (Array.isArray(readings)) {
          for (const item of readings.map(normalizeReading).filter(Boolean)) {
            const previous = latestReadings.get(item.code);
            const itemTime = Date.parse(item.received_at || item.timestamp || "") || 0;
            const previousTime = Date.parse(previous?.received_at || previous?.timestamp || "") || 0;
            if (!previous || itemTime >= previousTime) latestReadings.set(item.code, item);
          }
        }
        sensorFailureReported = false;
      } catch (error) {
        latestReadings = new Map();
        sensorApiUnavailable = true;
        if (!sensorFailureReported) {
          addActivity("Sensor readings unavailable; showing locker API state.", "warning");
          sensorFailureReported = true;
        }
      }
    }
    renderControls();
    renderManualOptions();
    renderStatusCards();
    renderDetails();
    syncDoorsFromAPI();
    setLive(true, `API connected · ${next.size}/5 lockers · ${formatTime(new Date())}`);
    statusText.textContent = `Showing five configured compartments · refreshed ${formatTime(new Date())}`;
    sceneHost.setAttribute("aria-busy", "false");
    if (!quiet) addActivity(`Locker state refreshed from the Django API (${next.size}/5).`, "success");
  } catch (error) {
    setLive(false, "Locker API unavailable");
    setError(error, "Locker API state is unavailable.");
    statusText.textContent = "API unavailable; no sensor values are fabricated. Retaining the last known 3D state.";
    addActivity("Locker API refresh failed; retained the last known state.", "error");
  }
}

async function saveManualReading(event) {
  event.preventDefault();
  const values = new FormData(manualForm);
  const distance = Number(values.get("distanceCm"));
  if (!manualLocker.value || !Number.isFinite(distance) || distance < 0 || distance > 400) {
    notifyUser("Select a locker and enter a distance between 0 and 400 cm.", "warning");
    return;
  }
  try {
    const result = await apiRequest("/sensors/manual-readings/", {
      method: "POST", role: ROLE,
      body: {
        lockerId: String(manualLocker.value), distanceCm: distance,
        doorStatus: String(values.get("doorStatus")),
        ultrasonicStatus: String(values.get("ultrasonicStatus")),
        magneticStatus: String(values.get("magneticStatus")),
      },
    });
    notifyUser(`Manual reading recorded for LOCKER_${codeOf(result.locker_id || manualLocker.value)}.`, "success");
    addActivity(`Manual reading saved for LOCKER_${codeOf(result.locker_id || manualLocker.value)}.`, "success");
    setMode("automatic");
    await loadState({ quiet: true });
  } catch (error) {
    notifyUser(error?.message || "Unable to save the manual sensor reading.", "error");
  }
}

function setupUi() {
  modeButtons.forEach(button => button.addEventListener("click", () => setMode(button.dataset.premiumMode)));
  refreshButton?.addEventListener("click", () => void loadState());
  manualForm?.addEventListener("submit", saveManualReading);
  manualLocker?.addEventListener("change", () => selectLocker(codeOf(manualLocker.value)));
  host.querySelectorAll("[data-camera-view]").forEach(button => button.addEventListener("click", () => three?.view(button.dataset.cameraView)));
  host.querySelector("[data-camera-fullscreen]")?.addEventListener("click", async () => {
    try {
      if (!document.fullscreenElement) await host.querySelector(".premium-3d-canvas-card").requestFullscreen();
      else await document.exitFullscreen();
    } catch (error) {
      notifyUser("Fullscreen mode is unavailable in this browser.", "warning");
    }
  });
}

async function createThreeScene() {
  try {
    const THREE = await import("https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js");
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: "high-performance" });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.15;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    renderer.domElement.setAttribute("role", "img");
    renderer.domElement.setAttribute("aria-label", "Interactive realistic five-compartment smart locker");
    sceneHost.replaceChildren(renderer.domElement);
    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0x101a2b);
    scene.fog = new THREE.Fog(0x101a2b, 18, 42);
    const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 100);
    const target = new THREE.Vector3(0, 3.1, 0);
    const cameraState = { azimuth: 0.34, polar: 1.38, radius: 11.5 };
    const updateCamera = () => {
      const sin = Math.sin(cameraState.polar);
      camera.position.set(target.x + cameraState.radius * sin * Math.sin(cameraState.azimuth), target.y + cameraState.radius * Math.cos(cameraState.polar), target.z + cameraState.radius * sin * Math.cos(cameraState.azimuth));
      camera.lookAt(target);
      renderer.domElement.dataset.cameraState = [camera.position.x, camera.position.y, camera.position.z, target.x, target.y, target.z].map(value => value.toFixed(4)).join(",");
    };
    updateCamera();
    scene.add(new THREE.HemisphereLight(0xaecbff, 0x14233b, 2.4));
    const key = new THREE.DirectionalLight(0xffffff, 3.2);
    key.position.set(-5, 10, 7); key.castShadow = true; key.shadow.mapSize.set(2048, 2048); scene.add(key);
    const rim = new THREE.PointLight(0x2f83ff, 80, 12); rim.position.set(4, 4, 5); scene.add(rim);
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(28, 28), new THREE.MeshStandardMaterial({ color: 0x172437, metalness: 0.22, roughness: 0.78 }));
    floor.rotation.x = -Math.PI / 2; floor.position.y = -0.06; floor.receiveShadow = true; scene.add(floor);
    const hallRoot = new THREE.Group(); scene.add(hallRoot);
    const interactive = [];
    const doors = new Map();
    const parcelMeshes = new Map();
    const stationGroups = new Map();
    const metal = new THREE.MeshStandardMaterial({ color: 0x2c3a4e, metalness: 0.86, roughness: 0.3 });
    const edge = new THREE.MeshStandardMaterial({ color: 0x6f829a, metalness: 0.9, roughness: 0.22 });
    const interior = new THREE.MeshStandardMaterial({ color: 0x17263a, metalness: 0.35, roughness: 0.56 });
    const glass = new THREE.MeshStandardMaterial({ color: 0x18375e, metalness: 0.35, roughness: 0.2, transparent: true, opacity: 0.6 });
    const box = (geometry, material, position, parent = hallRoot) => { const mesh = new THREE.Mesh(geometry, material); mesh.position.set(...position); mesh.castShadow = true; mesh.receiveShadow = true; parent.add(mesh); return mesh; };
    const labelSprite = (text, color = "#dcecff") => { const canvas = document.createElement("canvas"); canvas.width = 512; canvas.height = 96; const context = canvas.getContext("2d"); context.fillStyle = "rgba(8,18,34,.76)"; context.roundRect(4, 4, 504, 88, 18); context.fill(); context.fillStyle = color; context.font = "700 30px Arial"; context.textAlign = "center"; context.textBaseline = "middle"; context.fillText(text, 256, 48); const texture = new THREE.CanvasTexture(canvas); const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map: texture, transparent: true })); sprite.scale.set(2.7, .5, 1); return sprite; };
    box(new THREE.BoxGeometry(2.3, .12, 2.3), edge, [0, .02, 0]);
    const width = 1.65, height = 2.05, front = .94;
    const parcelMaterial = new THREE.MeshStandardMaterial({ color: 0xb9773b, roughness: 0.74, metalness: 0.02 });
    const labelMaterial = new THREE.MeshStandardMaterial({ color: 0xf5e5be, roughness: 0.9 });
    const setLabelText = (sprite, text, color = "#dcecff") => { const texture = sprite.material.map; const context = texture.image.getContext("2d"); context.clearRect(0, 0, 512, 96); context.fillStyle = "rgba(8,18,34,.78)"; context.roundRect(4, 4, 504, 88, 18); context.fill(); context.fillStyle = color; context.font = "700 28px Arial"; context.textAlign = "center"; context.textBaseline = "middle"; context.fillText(text, 256, 48); texture.needsUpdate = true; };
    for (let index = 0; index < LOCKER_CODES.length; index += 1) {
      const code = LOCKER_CODES[index]; const station = new THREE.Group(); station.position.set((index - 2) * 3.25, 0, 0); station.rotation.y = 0; stationGroups.set(code, station); hallRoot.add(station);
      const platform = new THREE.Mesh(new THREE.CylinderGeometry(1.75, 1.75, .12, 48), new THREE.MeshStandardMaterial({ color: 0x1b4b79, metalness: .45, roughness: .4 })); platform.position.y = .06; station.add(platform);
      const cabinet = new THREE.Group(); cabinet.position.y = .15; station.add(cabinet); const stationBox = new THREE.Mesh(new THREE.BoxGeometry(2.45, 4.2, 1.75), metal); stationBox.position.y = 2.1; stationBox.castShadow = true; cabinet.add(stationBox);
      const back = new THREE.Mesh(new THREE.BoxGeometry(2.2, 3.95, .08), interior); back.position.set(0, 2.1, -.89); cabinet.add(back);
      const doorPivot = new THREE.Group(); doorPivot.position.set(-width / 2, 2.1, front); doorPivot.userData.code = code;
      const doorMaterial = new THREE.MeshStandardMaterial({ color: 0x42566e, metalness: 0.72, roughness: 0.26 }); const door = new THREE.Mesh(new THREE.BoxGeometry(width, height, .11), doorMaterial); door.position.x = width / 2; door.castShadow = true; door.userData.code = code; door.userData.kind = "door"; doorPivot.add(door); interactive.push(door);
      const window = new THREE.Mesh(new THREE.BoxGeometry(.72, .55, .018), glass); window.position.set(width / 2 - .04, .1, .07); door.add(window);
      const handle = new THREE.Mesh(new THREE.BoxGeometry(.1, .38, .12), edge); handle.position.set(width - .18, -.03, .1); door.add(handle);
      const ledMaterial = new THREE.MeshStandardMaterial({ color: 0x7b8799, emissive: 0x000000, emissiveIntensity: 1.6, metalness: .2, roughness: .25 }); const led = new THREE.Mesh(new THREE.SphereGeometry(.06, 14, 10), ledMaterial); led.position.set(width - .22, .34, .1); door.add(led);
      const parcel = new THREE.Group(); parcel.position.set(0, 1.35, .65); parcel.visible = false; const parcelBox = new THREE.Mesh(new THREE.BoxGeometry(.78, .48, .58), parcelMaterial); parcelBox.castShadow = true; parcel.add(parcelBox); const tape = new THREE.Mesh(new THREE.BoxGeometry(.12, .5, .6), new THREE.MeshStandardMaterial({ color: 0xd7aa61, roughness: .62 })); parcel.add(tape); const parcelLabel = new THREE.Mesh(new THREE.BoxGeometry(.35, .2, .012), labelMaterial); parcelLabel.position.set(.1, .04, .3); parcel.add(parcelLabel); cabinet.add(parcel); parcelMeshes.set(code, parcel);
      const interiorLight = new THREE.PointLight(0x72b8ff, 0, 2.8, 2); interiorLight.position.set(0, 1.7, .35); cabinet.add(interiorLight);
      const compartmentLabel = labelSprite("DATA UNAVAILABLE", "#dcecff"); compartmentLabel.position.set(0, 1.1, .25); compartmentLabel.scale.set(.9, .25, 1); compartmentLabel.visible = false; cabinet.add(compartmentLabel);
      cabinet.add(doorPivot); const stationIdLabel = labelSprite(`LOCKER_${code}`, "#ffffff"); stationIdLabel.position.set(0, 4.72, 0); stationIdLabel.scale.set(1.65, .36, 1); station.add(stationIdLabel); const stationLocationLabel = labelSprite(lockerLocation(code), "#9fd0ff"); stationLocationLabel.position.set(0, 4.28, 0); stationLocationLabel.scale.set(1.95, .3, 1); station.add(stationLocationLabel); doors.set(code, { pivot: doorPivot, open: false, target: 0, current: 0, ledMaterial, interiorLight, compartmentLabel, labelState: "" });
    }
    const resize = () => { const widthValue = Math.max(sceneHost.clientWidth, 1); const heightValue = Math.max(sceneHost.clientHeight, 320); camera.aspect = widthValue / heightValue; camera.updateProjectionMatrix(); renderer.setSize(widthValue, heightValue, false); };
    const raycaster = new THREE.Raycaster(); const pointer = new THREE.Vector2();
    const pick = event => { const rect = renderer.domElement.getBoundingClientRect(); pointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1; pointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1; raycaster.setFromCamera(pointer, camera); const hit = raycaster.intersectObjects(interactive, false)[0]; return hit?.object?.userData?.code || null; };
    let down = null; let dragMode = null;
    renderer.domElement.addEventListener("pointerdown", event => { down = { startX: event.clientX, startY: event.clientY, x: event.clientX, y: event.clientY }; dragMode = event.button === 2 ? "pan" : "orbit"; renderer.domElement.setPointerCapture?.(event.pointerId); });
    renderer.domElement.addEventListener("pointermove", event => { if (!down) return; const dx = event.clientX - down.x; const dy = event.clientY - down.y; down = { x: event.clientX, y: event.clientY }; if (dragMode === "orbit") { cameraState.azimuth -= dx * 0.008; cameraState.polar = Math.max(0.45, Math.min(2.55, cameraState.polar + dy * 0.006)); } else { target.x -= dx * 0.012; target.y += dy * 0.012; } updateCamera(); });
    renderer.domElement.addEventListener("pointerup", event => { const wasClick = down && Math.abs(event.clientX - down.startX) < 5 && Math.abs(event.clientY - down.startY) < 5; down = null; if (wasClick) { const code = pick(event); if (code) { selectLocker(code, { focus: false }); toggleDoor(code); } } });
    renderer.domElement.addEventListener("contextmenu", event => event.preventDefault());
    renderer.domElement.addEventListener("wheel", event => { event.preventDefault(); cameraState.radius = Math.max(7, Math.min(18, cameraState.radius + event.deltaY * 0.008)); updateCamera(); }, { passive: false });
    const animate = () => { if (destroyed) return; for (const [code, door] of doors) { door.current += (door.target - door.current) * 0.14; door.pivot.rotation.y = door.current; const locker = mergedLocker(code); const parcelPresent = locker?.parcelPlaced === true; const labelState = locker?.parcelPlaced === true ? "PARCEL PRESENT" : locker?.parcelPlaced === false ? "EMPTY" : "DATA UNAVAILABLE"; const color = door.open ? 0x2a95ff : 0x7b8799; door.ledMaterial.color.setHex(color); door.ledMaterial.emissive.setHex(door.open ? 0x0a4d91 : 0x000000); door.interiorLight.intensity = door.open ? 1.8 : 0; parcelMeshes.get(code).visible = door.open && parcelPresent; door.compartmentLabel.visible = door.open; if (door.labelState !== labelState) { setLabelText(door.compartmentLabel, labelState, labelState === "PARCEL PRESENT" ? "#8ce0ae" : labelState === "EMPTY" ? "#c7d6e8" : "#ffb4a9"); door.labelState = labelState; } } renderer.render(scene, camera); window.requestAnimationFrame(animate); };
    const toggleDoor = code => { const door = doors.get(code); if (!door) return; door.open = !door.open; door.target = door.open ? -Math.PI * 0.98 : 0; doorOpenStates.set(code, door.open); selectLocker(code, { focus: false }); renderDetails(); addActivity(`LOCKER_${code} door ${door.open ? "opened" : "closed"}.`, "info"); };
    const focusLocker = (code, close = false) => { const station = stationGroups.get(code); if (!station) return; const position = new THREE.Vector3(); station.getWorldPosition(position); target.set(position.x, close ? 1.9 : 2.2, position.z); cameraState.radius = close ? 7.2 : 10.2; cameraState.azimuth = Math.atan2(position.x, position.z) + Math.PI; cameraState.polar = 1.35; };
    const view = preset => { if (preset === "front") { cameraState.azimuth = 0; cameraState.polar = 1.45; cameraState.radius = 18; target.set(0, 2.2, 0); } else if (preset === "selected") { focusLocker(selectedCode); } else if (preset === "closeup") { focusLocker(selectedCode, true); } else { cameraState.azimuth = 0; cameraState.polar = 1.45; cameraState.radius = 18; target.set(0, 2.2, 0); } updateCamera(); };
    const setDoor = (code, open) => { const door = doors.get(code); doorOpenStates.set(code, Boolean(open)); if (!door || door.open === open) return; door.open = open; door.target = open ? -Math.PI * 0.98 : 0; };
    const select = code => { for (const [key, door] of doors) door.pivot.scale.setScalar(key === code ? 1.035 : 1); };
    new ResizeObserver(resize).observe(sceneHost); document.addEventListener("fullscreenchange", () => window.requestAnimationFrame(resize)); resize(); animate();
    three = { select, setDoor, view };
    view("front");
    host.querySelector("[data-premium-webgl]").textContent = "WEBGL · PBR";
    return true;
  } catch (error) {
    sceneHost.innerHTML = "<div class=\"premium-3d-fallback\"><strong>WebGL 3D rendering is unavailable.</strong><span>Use the API-backed locker status controls beside this panel.</span></div>";
    host.querySelector("[data-premium-webgl]").textContent = "WebGL unavailable";
    setError(error, "Three.js could not initialize in this browser.");
    statusText.textContent = "WebGL unavailable; live API status remains available in the details panel.";
    setLive(false, "3D renderer unavailable");
    return false;
  }
}

setupUi();
setMode("automatic");
void createThreeScene();
window.scdlsSessionReady?.then(session => {
  if (!session) return;
  void loadState();
  pollTimer = window.setInterval(() => void loadState({ quiet: true }), 5000);
});
window.addEventListener("pagehide", () => { destroyed = true; if (pollTimer) window.clearInterval(pollTimer); });
