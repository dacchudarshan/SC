const SESSION_KEYS = Object.freeze({
  ADMIN: {
    token: "campuslock_admin_token",
    user: "campuslock_admin_user",
    expired: "campuslock_admin_expired",
    storage: () => window.localStorage,
  },
  STUDENT: {
    token: "campuslock_student_token",
    user: "campuslock_student_user",
    expired: "campuslock_student_expired",
    storage: () => window.sessionStorage,
    deadline: "campuslock_student_deadline",
  },
});

export class ApiError extends Error {
  constructor(message, status, data) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.data = data;
  }
}

function getCsrfToken() {
  const pageToken = document.querySelector('meta[name="csrf-token"]')?.content;
  if (pageToken) return pageToken;

  const cookiePrefix = "csrftoken=";
  return document.cookie
    .split(";")
    .map(cookie => cookie.trim())
    .find(cookie => cookie.startsWith(cookiePrefix))
    ?.slice(cookiePrefix.length) || "";
}

export async function apiRequest(path, { method = "GET", body, role, token } = {}) {
  const headers = new Headers({ Accept: "application/json" });
  if (body !== undefined) headers.set("Content-Type", "application/json");
  if (!token && role) token = getRoleSession(role).token;
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (!["GET", "HEAD", "OPTIONS", "TRACE"].includes(method.toUpperCase())) {
    const csrfToken = getCsrfToken();
    if (!csrfToken) {
      throw new ApiError("Security token unavailable. Refresh the page and try again.", 0, null);
    }
    headers.set("X-CSRFToken", csrfToken);
  }

  const response = await fetch(`/api${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: "same-origin",
  });
  const text = await response.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      if (response.status >= 500) {
        const message = `The server returned HTTP ${response.status}. Check the Django server log for details.`;
        console.error(message);
        throw new ApiError(
          message,
          response.status,
          null,
        );
      }
      if (response.status === 403) {
        throw new ApiError(
          "Your request was blocked by security verification. Refresh the page and try again.",
          response.status,
          null,
        );
      }
      throw new ApiError(
        `The server returned an invalid response (HTTP ${response.status}).`,
        response.status,
        null,
      );
    }
  }
  if (!response.ok) {
    const message = typeof data?.message === "string"
      ? data.message
      : `The request failed with status ${response.status}.`;
    throw new ApiError(message, response.status, data);
  }
  return data;
}

export function getRoleSession(role) {
  const keys = SESSION_KEYS[role];
  if (!keys) return { token: null, user: null, expired: false };
  const storage = keys.storage();
  let user = null;
  try {
    user = JSON.parse(storage.getItem(keys.user));
  } catch {
    storage.removeItem(keys.user);
  }
  return {
    token: storage.getItem(keys.token),
    user,
    expired: storage.getItem(keys.expired) === "true",
  };
}

export function saveRoleSession(data) {
  const keys = SESSION_KEYS[data.role];
  if (!keys) throw new Error("Unsupported authentication role.");
  const storage = keys.storage();
  storage.setItem(keys.token, data.token);
  storage.setItem(keys.user, JSON.stringify(data));
  storage.removeItem(keys.expired);
  if (data.role === "STUDENT") {
    storage.setItem(keys.deadline, String(Date.now() + 30 * 60 * 1000));
  }
}

export function clearRoleSession(role) {
  const keys = SESSION_KEYS[role];
  if (!keys) return;
  const storage = keys.storage();
  storage.removeItem(keys.token);
  storage.removeItem(keys.user);
  storage.removeItem(keys.expired);
  if (keys.deadline) storage.removeItem(keys.deadline);
}

export function notifyUser(message, tone = "info", options = {}) {
  window.dispatchEvent(new CustomEvent("campuslock:toast", {
    detail: { message, tone, ...options },
  }));
}

export function notifyOnNextPage(message, tone, role) {
  const notifications = window.SCDLSNotifications;
  if (typeof notifications?.notifyNextPage !== "function") {
    console.error("The shared notification component is unavailable.");
    notifyUser(message, tone);
    return false;
  }
  return notifications.notifyNextPage(message, tone, role);
}

function tokenExpiry(token) {
  try {
    const payload = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    const claims = JSON.parse(window.atob(payload));
    return Number(claims.exp) * 1000;
  } catch {
    return 0;
  }
}

function expiredAt(role, token) {
  if (role === "STUDENT") {
    const deadline = Number(SESSION_KEYS.STUDENT.storage().getItem(SESSION_KEYS.STUDENT.deadline));
    return Number.isFinite(deadline) ? deadline : 0;
  }
  return tokenExpiry(token);
}

function expireAndRedirect(role) {
  const keys = SESSION_KEYS[role];
  const storage = keys.storage();
  clearRoleSession(role);
  storage.setItem(keys.expired, "true");
  const flashSaved = notifyOnNextPage("Your session has expired. Please sign in again.", "warning", role);
  const redirect = () => window.location.replace(`/access-expired/${role.toLowerCase()}`);
  if (flashSaved) redirect();
  else window.setTimeout(redirect, 2000);
}

export async function ensureRoleSession(role) {
  const session = getRoleSession(role);
  const deadline = session.token ? expiredAt(role, session.token) : 0;
  if (session.expired || !session.token || deadline <= Date.now()) {
    if (session.token && deadline <= Date.now()) {
      expireAndRedirect(role);
      return null;
    }
    const otherRole = role === "ADMIN" ? "STUDENT" : "ADMIN";
    if (getRoleSession(otherRole).token) {
      const flashSaved = notifyOnNextPage("This page is not available for your account role.", "error", role);
      const redirect = () => window.location.replace(`/access-denied?role=${role.toLowerCase()}`);
      if (flashSaved) redirect();
      else window.setTimeout(redirect, 2000);
    } else {
      window.location.replace(`/login?role=${role.toLowerCase()}`);
    }
    return null;
  }

  let user;
  try {
    user = await apiRequest("/auth/me", { token: session.token });
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      expireAndRedirect(role);
      return null;
    }
    throw error;
  }
  if (user.role !== role) {
    const flashSaved = notifyOnNextPage("This page is not available for your account role.", "error", role);
    const redirect = () => window.location.replace(`/access-denied?role=${role.toLowerCase()}`);
    if (flashSaved) redirect();
    else window.setTimeout(redirect, 2000);
    return null;
  }
  if (role === "ADMIN" && user.mustChangeCredentials && window.location.pathname !== "/admin/settings") {
    window.location.replace("/admin/settings");
    return null;
  }

  const keys = SESSION_KEYS[role];
  keys.storage().setItem(keys.user, JSON.stringify({ ...session.user, ...user, token: session.token }));

  const name = document.querySelector("[data-user-name]");
  const initial = document.querySelector("[data-user-initial]");
  if (name) name.textContent = user.name;
  if (initial) initial.textContent = user.name?.trim()?.[0] || "U";
  const remaining = deadline - Date.now();
  window.setTimeout(() => {
    if (getRoleSession(role).token === session.token) expireAndRedirect(role);
  }, Math.max(0, remaining));
  return { ...session, user };
}

export function showApiError(element, error, fallback) {
  if (element) {
    element.textContent = "";
    element.hidden = true;
  }
  const message = error instanceof ApiError && error.message
    ? error.message
    : fallback || "The request could not be completed.";
  notifyUser(message, "error", { dedupeKey: `api-error:${message}` });
}
