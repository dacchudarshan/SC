export const APP_TIME_ZONE = "Asia/Kolkata";

function parseTimestamp(value) {
  if (value == null || value === "") return null;
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? date : null;
}

export function formatDate(value) {
  const date = parseTimestamp(value);
  if (!date) return "—";
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: APP_TIME_ZONE,
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  }).format(date);
}

export function formatTimestamp(value, style = "medium") {
  const date = parseTimestamp(value);
  if (!date) return "—";
  const options = style === "short"
    ? { timeZone: APP_TIME_ZONE, day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false }
    : { timeZone: APP_TIME_ZONE, day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false };
  return new Intl.DateTimeFormat("en-GB", options).format(date);
}

export function formatCurrentTime(date = new Date()) {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: APP_TIME_ZONE,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
}

export function startPortalClock() {
  const clock = document.querySelector("[data-portal-header-clock]");
  if (!clock) return;
  const render = () => {
    clock.textContent = formatCurrentTime();
  };
  render();
  window.setInterval(render, 1000);
}

if (typeof window !== "undefined") {
  startPortalClock();
  window.SCDLSTime = { formatDate, formatTimestamp, formatCurrentTime, APP_TIME_ZONE };
}
