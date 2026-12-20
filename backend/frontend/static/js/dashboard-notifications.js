const DEFAULT_DURATION_MS = 4000;
const EXIT_DURATION_MS = 1000;
const FLASH_KEY_PREFIX = "scdls-notification-flash:";
const VALID_ROLES = new Set(["ADMIN", "STUDENT"]);
const VALID_TONES = new Set(["info", "success", "warning", "error", "critical"]);

function normalizedTone(tone) { return VALID_TONES.has(tone) ? tone : "info"; }

// Keep the same global API available on login pages, but render only inline form messages there.
const isLogin = window.location.pathname === "/login";
const loginApi = {
  notify: () => null,
  notifyNextPage(message, tone, role) {
    const targetRole = typeof role === "string" ? role.toUpperCase() : "";
    if (!VALID_ROLES.has(targetRole) || typeof message !== "string" || !message.trim()) return false;
    try {
      sessionStorage.setItem(`${FLASH_KEY_PREFIX}${targetRole}`, JSON.stringify({ message: message.trim(), tone: normalizedTone(tone) }));
      return true;
    } catch { return false; }
  },
};

if (false && isLogin) {
  window.SCDLSNotifications = loginApi;
} else {
  const area = document.createElement("div");
  area.className = "dashboard-notification-area";
  area.setAttribute("role", "region");
  area.setAttribute("aria-label", "Notifications");
  area.setAttribute("aria-live", "polite");
  document.body.append(area);
  let sequence = 0;
  const active = [];
  const keyed = new Map();

  const titleFor = tone => ({ success: "Success", error: "Error", warning: "Warning", critical: "Critical", info: "Information" })[tone] || "Information";
  const iconFor = tone => ({ success: "✓", error: "!", warning: "⚠", critical: "!", info: "i" })[tone] || "i";

  function render(notification) {
    const item = document.createElement("div");
    item.className = `dashboard-notification-message ${notification.tone}`;
    item.setAttribute("role", notification.tone === "error" || notification.tone === "critical" ? "alert" : "status");
    const icon = document.createElement("span");
    icon.className = "dashboard-notification-icon";
    icon.setAttribute("aria-hidden", "true");
    icon.textContent = iconFor(notification.tone);
    const content = document.createElement("span");
    content.className = "dashboard-notification-content";
    const title = document.createElement("strong");
    title.className = "dashboard-notification-title";
    title.textContent = titleFor(notification.tone);
    const description = document.createElement("span");
    description.className = "dashboard-notification-description";
    description.textContent = notification.message;
    const close = document.createElement("button");
    close.type = "button";
    close.className = "dashboard-notification-dismiss";
    close.setAttribute("aria-label", "Dismiss notification");
    close.textContent = "×";
    content.append(title, description);
    item.append(icon, content, close);
    item.addEventListener("click", () => dismiss(notification));
    close.addEventListener("click", event => { event.stopPropagation(); dismiss(notification); });
    item.addEventListener("mouseenter", () => window.clearTimeout(notification.timer));
    item.addEventListener("mouseleave", () => {
      if (!notification.leaving) notification.timer = window.setTimeout(() => dismiss(notification), notification.duration);
    });
    area.append(item);
    notification.item = item;
    notification.timer = window.setTimeout(() => dismiss(notification), notification.duration);
  }

  function dismiss(notification) {
    if (!active.includes(notification) || notification.leaving) return;
    notification.leaving = true;
    window.clearTimeout(notification.timer);
    notification.item.classList.add("leaving");
    const duration = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ? 20 : EXIT_DURATION_MS;
    window.setTimeout(() => {
      notification.item.remove();
      active.splice(active.indexOf(notification), 1);
      if (notification.key && keyed.get(notification.key) === notification) keyed.delete(notification.key);
    }, duration);
  }

  function notify(message, tone = "info", { dedupeKey, persistent = false } = {}) {
    if (typeof message !== "string" || !message.trim()) return null;
    const key = typeof dedupeKey === "string" && dedupeKey ? dedupeKey : null;
    if (key && keyed.has(key)) return keyed.get(key);
    const safeTone = normalizedTone(tone);
    const notification = { id: ++sequence, key, message: message.trim(), tone: safeTone, duration: persistent ? 86400000 : DEFAULT_DURATION_MS };
    active.push(notification);
    if (key) keyed.set(key, notification);
    render(notification);
    return notification;
  }

  function notifyNextPage(message, tone, role) {
    const targetRole = typeof role === "string" ? role.toUpperCase() : "";
    if (!VALID_ROLES.has(targetRole) || typeof message !== "string" || !message.trim()) return false;
    try {
      sessionStorage.setItem(`${FLASH_KEY_PREFIX}${targetRole}`, JSON.stringify({ message: message.trim(), tone: normalizedTone(tone) }));
      return true;
    } catch { return false; }
  }

  function consumeNextPageNotification() {
    const role = document.body.dataset.requiredRole?.toUpperCase();
    if (!VALID_ROLES.has(role)) return;
    try {
      const key = `${FLASH_KEY_PREFIX}${role}`;
      const value = sessionStorage.getItem(key);
      if (!value) return;
      sessionStorage.removeItem(key);
      const flash = JSON.parse(value);
      notify(flash.message, flash.tone);
    } catch (error) { console.error("Could not read deferred notification.", error); }
  }

  window.SCDLSNotifications = { notify, notifyNextPage };
  window.addEventListener("campuslock:toast", event => {
    const detail = event.detail || {};
    notify(detail.message, detail.tone, { dedupeKey: detail.dedupeKey, persistent: detail.persistent });
  });
  consumeNextPageNotification();
}
