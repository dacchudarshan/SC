const assert = require("node:assert/strict");
const { test } = require("node:test");
const { resolve } = require("node:path");

const scriptPath = resolve(__dirname, "../static/js/dashboard-notifications.js");

class FakeElement {
  constructor(tagName) {
    this.tagName = tagName;
    this.dataset = {};
    this.attributes = new Map();
    this.children = [];
    this.handlers = new Map();
    this.parentNode = null;
    this._className = "";
    this._textContent = "";
    this.style = { setProperty() {} };
    this.classList = {
      add: (...tokens) => {
        this._className = [...new Set([...this._className.split(/\s+/).filter(Boolean), ...tokens])].join(" ");
      },
      contains: token => this._className.split(/\s+/).includes(token),
    };
  }

  set className(value) {
    this._className = value;
  }

  get className() {
    return this._className;
  }

  set textContent(value) {
    this._textContent = String(value);
    this.children = [];
  }

  get textContent() {
    return this._textContent + this.children.map(child => child.textContent).join("");
  }

  append(...children) {
    for (const child of children) {
      child.parentNode = this;
      this.children.push(child);
    }
  }

  setAttribute(name, value) {
    this.attributes.set(name, String(value));
  }

  getAttribute(name) {
    return this.attributes.get(name) || null;
  }

  addEventListener(name, handler) {
    this.handlers.set(name, handler);
  }

  getBoundingClientRect() {
    return { height: 44 };
  }

  remove() {
    if (this.parentNode) {
      this.parentNode.children = this.parentNode.children.filter(child => child !== this);
      this.parentNode = null;
    }
  }

  click() {
    this.handlers.get("click")?.();
  }
}

function loadNotifications(role, flash) {
  const timers = [];
  const body = new FakeElement("body");
  body.dataset.requiredRole = role;
  const storage = new Map();
  if (flash) storage.set(flash.key, JSON.stringify(flash.value));
  global.document = {
    body,
    createElement: tagName => new FakeElement(tagName),
  };
  global.CustomEvent = class {
    constructor(type, options = {}) {
      this.type = type;
      this.detail = options.detail;
    }
  };
  global.window = {
    addEventListener() {},
    dispatchEvent(event) {
      this.handlers?.get(event.type)?.(event);
    },
    handlers: new Map(),
    location: { pathname: "/admin/dashboard", search: "" },
    sessionStorage: {
      getItem: key => storage.get(key) || null,
      setItem: (key, value) => storage.set(key, String(value)),
      removeItem: key => storage.delete(key),
    },
    setTimeout(callback, delay) {
      const timer = { callback, delay };
      timers.push(timer);
      return timer;
    },
  };
  global.window.addEventListener = (name, handler) => global.window.handlers.set(name, handler);
  delete require.cache[scriptPath];
  require(scriptPath);
  return {
    area: body.children[0],
    api: global.window.SCDLSNotifications,
    storage,
    timers,
  };
}

test("notifications are appended FIFO and ordinary messages expire after two seconds", () => {
  const { area, api, timers } = loadNotifications("ADMIN");
  const first = api.notify("First", "info");
  const second = api.notify("Second", "success");

  assert.deepEqual(area.children, [first, second]);
  assert.equal(first.children[0].textContent, "First");
  assert.equal(second.children[0].textContent, "Second");
  assert.deepEqual(timers.map(timer => timer.delay), [2000, 2000]);

  timers[0].callback();
  assert.equal(first.classList.contains("leaving"), true);
  timers[2].callback();
  assert.deepEqual(area.children, [second]);
});

test("application notifications are routed through the shared queue", () => {
  const { area } = loadNotifications("STUDENT");
  window.dispatchEvent(new CustomEvent("campuslock:toast", {
    detail: {
      message: "Parcel status updated.",
      tone: "success",
      dedupeKey: "parcel-status",
    },
  }));

  assert.equal(area.children.length, 1);
  assert.equal(area.children[0].children[0].textContent, "Parcel status updated.");
  assert.equal(area.children[0].className.includes("success"), true);
});

test("duplicate keyed notifications remain deduplicated during exit animation", () => {
  const { area, api, timers } = loadNotifications("ADMIN");
  const original = api.notify("Sensor fault reported.", "critical", {
    dedupeKey: "sensor-fault-001",
  });
  original.children[1].click();
  const duplicate = api.notify("Sensor fault reported.", "critical", {
    dedupeKey: "sensor-fault-001",
  });

  assert.equal(duplicate, original);
  assert.deepEqual(area.children, [original]);
  assert.equal(timers.length, 1);
});

test("critical notifications remain until dismissed and message text is not parsed as HTML", () => {
  const { area, api, timers } = loadNotifications("ADMIN");
  const message = "<img src=x onerror=alert(1)>";
  const critical = api.notify(message, "critical");
  const persistent = api.notify("Collection code ready.", "info", { persistent: true });

  assert.equal(critical.getAttribute("role"), "alert");
  assert.equal(critical.children[0].textContent, message);
  assert.equal(critical.children[0].children.length, 0);
  assert.equal(timers.length, 0);
  assert.equal(persistent.children[0].textContent, "Collection code ready.");

  critical.children[1].click();
  assert.equal(critical.classList.contains("leaving"), true);
  assert.equal(timers[0].delay, 400);
  timers[0].callback();
  assert.deepEqual(area.children, [persistent]);
});

test("deferred notifications are isolated by role", () => {
  const key = "scdls-notification-flash:ADMIN";
  const flash = {
    key,
    value: { message: "Admin action completed.", tone: "success" },
  };
  const studentPage = loadNotifications("STUDENT", flash);
  assert.deepEqual(studentPage.area.children, []);
  assert.equal(studentPage.storage.has(key), true);

  const adminPage = loadNotifications("ADMIN", flash);
  assert.equal(adminPage.area.children.length, 1);
  assert.equal(adminPage.area.children[0].children[0].textContent, "Admin action completed.");
  assert.equal(adminPage.storage.has(key), false);
});

test("persisted device readings notify only when locker state changes", async () => {
  const { sensorReadingChanges } = await import("../static/js/sensor-notification-state.mjs");
  const healthy = {
    id: 1,
    locker_id: "LOCKER_001",
    source: "PICO_W",
    door_status: "CLOSED",
    magnetic_contact_status: "CLOSED",
    ultrasonic_status: "HEALTHY",
    magnetic_status: "HEALTHY",
    overall_health: "HEALTHY",
    availability: "AVAILABLE",
  };
  const first = sensorReadingChanges(null, healthy);
  assert.deepEqual(first.events, []);

  const occupied = sensorReadingChanges(first.state, { ...healthy, id: 2, availability: "OCCUPIED" });
  assert.deepEqual(occupied.events.map(event => event.type), ["occupancy-changed"]);

  const open = sensorReadingChanges(occupied.state, {
    ...healthy,
    id: 3,
    door_status: "OPEN",
    availability: "OCCUPIED",
  });
  assert.deepEqual(open.events, [{ type: "door-open", tone: "critical" }]);
  assert.deepEqual(sensorReadingChanges(open.state, { ...healthy, id: 3, door_status: "OPEN" }).events, []);

  const fault = sensorReadingChanges(open.state, {
    ...healthy,
    id: 4,
    door_status: "OPEN",
    magnetic_contact_status: "OPEN",
    ultrasonic_status: "UNHEALTHY",
    overall_health: "FAULT",
    availability: "OCCUPIED",
  });
  assert.deepEqual(fault.events.map(event => event.type), ["sensor-fault"]);
  const recovered = sensorReadingChanges(fault.state, {
    ...healthy,
    id: 5,
    availability: "OCCUPIED",
  });
  assert.deepEqual(recovered.events.map(event => event.type), ["door-closed", "sensor-recovered"]);

  const ignored = sensorReadingChanges(recovered.state, {
    ...healthy,
    id: 6,
    source: "SOFTWARE_SIMULATED",
    door_status: "OPEN",
  });
  assert.equal(ignored.state.id, recovered.state.id);
  assert.deepEqual(ignored.events, []);
});
