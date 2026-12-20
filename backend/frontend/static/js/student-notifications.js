import { apiRequest, ApiError, notifyUser } from "./auth-client.js?v=notifications-v1";
import { formatTimestamp } from "./time.js";

const root = document.querySelector("[data-student-notifications]");
const toggle = root?.querySelector("[data-notifications-toggle]");
const menu = root?.querySelector("[data-notification-menu]");
const list = root?.querySelector("[data-notification-list]");
const badge = root?.querySelector("[data-notification-count]");
const clearButton = root?.querySelector("[data-notifications-clear]");
let notifications = [];
let refreshTimer = null;
let lastError = "";
let loading = false;
let hasLoaded = false;
let knownNotificationIds = new Set();
const suppressedCategories = new Map();

window.addEventListener("campuslock:toast", event => {
  const category = event.detail?.notificationCategory;
  if (!category) return;
  const current = suppressedCategories.get(category);
  suppressedCategories.set(category, {
    count: current && current.expiresAt > Date.now() ? current.count + 1 : 1,
    expiresAt: Date.now() + 30_000,
  });
});

function formatTime(value) {
  return value ? formatTimestamp(value, "short") : "Date unavailable";
}

function render() {
  if (!list) return;
  const unread = notifications.filter(item => !item.readAt).length;
  badge.textContent = unread > 99 ? "99+" : String(unread);
  badge.classList.toggle("visible", unread > 0);
  clearButton.hidden = notifications.length === 0;
  list.replaceChildren();
  if (!notifications.length) {
    const empty = document.createElement("div");
    empty.className = "student-bell-empty";
    empty.textContent = "No notifications yet";
    list.append(empty);
    return;
  }
  for (const notification of notifications) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `student-bell-item${notification.readAt ? " read" : ""}`;
    button.dataset.notificationId = String(notification.id);
    const icon = document.createElement("span");
    icon.className = "student-bell-item-icon";
    icon.textContent = notification.category === "PARCEL_ALLOCATED" ? "L" : "P";
    icon.setAttribute("aria-hidden", "true");
    const content = document.createElement("span");
    const message = document.createElement("span");
    message.className = "student-bell-message";
    message.textContent = notification.message;
    const time = document.createElement("time");
    time.dateTime = notification.createdAt || "";
    time.textContent = formatTime(notification.createdAt);
    content.append(message, time);
    button.append(icon, content);
    list.append(button);
  }
}

function showError(error) {
  const message = error instanceof ApiError
    ? error.message
    : "Unable to load Student notifications.";
  if (message !== lastError) {
    notifyUser(message, "error", { dedupeKey: "student-notifications-load-error" });
  }
  lastError = message;
}

function clearError() {
  lastError = "";
}

async function loadNotifications() {
  if (loading) return;
  loading = true;
  try {
    const data = await apiRequest("/student/notifications", { role: "STUDENT" });
    if (!Array.isArray(data)) throw new TypeError("The notifications API returned an invalid response.");
    notifications = data.sort((a, b) => Date.parse(a.createdAt || "") - Date.parse(b.createdAt || ""));
    for (const notification of notifications) {
      if (knownNotificationIds.has(notification.id)) continue;
      const suppression = suppressedCategories.get(notification.category);
      const isSuppressed = suppression && suppression.expiresAt > Date.now() && suppression.count > 0;
      if (isSuppressed) {
        if (suppression.count === 1) suppressedCategories.delete(notification.category);
        else suppression.count -= 1;
      } else if (hasLoaded) {
        const tone = ["PARCEL_CANCELLED", "OTP_EXPIRED"].includes(notification.category)
          ? "warning"
          : "info";
        notifyUser(notification.message, tone, {
          dedupeKey: `student-notification:${notification.id}`,
        });
      }
    }
    knownNotificationIds = new Set(notifications.map(item => item.id));
    hasLoaded = true;
    render();
    clearError();
  } finally {
    loading = false;
  }
}

async function markRead(notification) {
  if (!notification || notification.readAt) return;
  const updated = await apiRequest(`/student/notifications/${notification.id}/read`, {
    method: "PATCH",
    role: "STUDENT",
  });
  notifications = notifications.map(item => item.id === updated.id ? updated : item);
  render();
}

async function markAllRead() {
  const unread = notifications.filter(item => !item.readAt);
  const updated = await Promise.all(unread.map(item => apiRequest(
    `/student/notifications/${item.id}/read`,
    { method: "PATCH", role: "STUDENT" },
  )));
  const byId = new Map(updated.map(item => [item.id, item]));
  notifications = notifications.map(item => byId.get(item.id) || item);
  render();
}

toggle?.addEventListener("click", async () => {
  const open = menu.hidden;
  menu.hidden = !open;
  toggle.setAttribute("aria-expanded", String(open));
  if (!open) return;
  try {
    await markAllRead();
  } catch (error) {
    showError(error);
  }
});

list?.addEventListener("click", async event => {
  const button = event.target.closest("[data-notification-id]");
  if (!button) return;
  const notification = notifications.find(item => String(item.id) === button.dataset.notificationId);
  try {
    await markRead(notification);
    clearError();
  } catch (error) {
    showError(error);
  }
});

clearButton?.addEventListener("click", async () => {
  if (!window.confirm("Clear all notifications belonging to your account?")) return;
  try {
    await apiRequest("/student/notifications/clear", { method: "DELETE", role: "STUDENT" });
    notifications = [];
    knownNotificationIds.clear();
    menu.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
    render();
    clearError();
    notifyUser("Notifications cleared.", "success");
  } catch (error) {
    showError(error);
  }
});

document.addEventListener("pointerdown", event => {
  if (root && !root.contains(event.target)) {
    menu.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
  }
});

document.addEventListener("keydown", event => {
  if (event.key === "Escape" && !menu.hidden) {
    menu.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
    toggle.focus();
  }
});

window.scdlsSessionReady?.then(session => {
  if (!session) return;
  void loadNotifications().catch(showError);
  refreshTimer = window.setInterval(() => {
    void loadNotifications().catch(showError);
  }, 15_000);
}).catch(showError);

window.addEventListener("pagehide", () => {
  if (refreshTimer) window.clearInterval(refreshTimer);
});
