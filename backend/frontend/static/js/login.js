import {
  apiRequest,
  notifyOnNextPage,
  notifyUser,
  saveRoleSession,
} from "./auth-client.js?v=notifications-v1";

const adminLogin = document.querySelector("[data-admin-login]");
const adminSecurity = document.querySelector("[data-admin-security]");
const studentLogin = document.querySelector("[data-student-login]");
const roleButtons = [...document.querySelectorAll("[data-role-select]")];
const loginTitle = document.querySelector("#login-title");
const loginDescription = document.querySelector("[data-login-description]");
let adminChallengeId = "";
let studentChallenge = null;
let captchaSeconds = 0;

function selectRole(role) {
  roleButtons.forEach(button => button.classList.toggle("active", button.dataset.roleSelect === role));
  adminLogin.hidden = role !== "ADMIN";
  adminSecurity.hidden = true;
  studentLogin.hidden = role !== "STUDENT";
  document.querySelector("[data-login-captcha]").hidden = true;
  document.querySelector("[data-captcha-entry]").hidden = true;
  loginTitle.textContent = role === "ADMIN" ? "Admin Login" : "Student Login";
  loginDescription.textContent = role === "ADMIN"
    ? "Sign in with your Admin account."
    : "Sign in with your Student account.";
  adminChallengeId = "";
  studentChallenge = null;
  captchaSeconds = 0;
}

function setError(element, message) {
  if (!element) return;
  element.textContent = "";
  element.hidden = true;
  if (message) notifyUser(message, "error");
}

async function saveLogin(data) {
  await apiRequest("/auth/web-session", {
    method: "POST",
    body: {},
    token: data.token,
  });
  saveRoleSession(data);
  const flashSaved = notifyOnNextPage("Signed in successfully.", "success", data.role);
  const destination = data.role === "ADMIN"
    ? data.mustChangeCredentials ? "/admin/settings" : "/admin/dashboard"
    : "/student/dashboard";
  if (!flashSaved) {
    await new Promise(resolve => window.setTimeout(resolve, 2000));
  }
  window.location.assign(destination);
}

async function prepareAdmin(event) {
  event.preventDefault();
  const form = new FormData(adminLogin);
  const button = adminLogin.querySelector("[type=submit]");
  const originalText = button.textContent;
  button.disabled = true;
  button.textContent = "Signing in…";
  setError(document.querySelector("[data-admin-error]"), "");
  try {
    const data = await apiRequest("/auth/login/prepare", {
      method: "POST",
      body: {
        email: String(form.get("email")).trim(),
        password: String(form.get("password")),
        role: "ADMIN",
      },
    });
    adminChallengeId = data.challengeId;
    adminLogin.hidden = true;
    adminSecurity.hidden = false;
  } catch (error) {
    setError(document.querySelector("[data-admin-error]"), error.message || "Unable to sign in. Please try again.");
  } finally {
    button.disabled = false;
    button.textContent = originalText;
  }
}

async function verifyAdmin(event) {
  event.preventDefault();
  const code = new FormData(adminSecurity).get("securityCode");
  const errorElement = document.querySelector("[data-security-error]");
  const button = adminSecurity.querySelector("[type=submit]");
  const originalText = button.textContent;
  button.disabled = true;
  button.textContent = "Verifying…";
  setError(errorElement, "");
  try {
    await saveLogin(await apiRequest("/auth/admin/challenge", {
      method: "POST",
      body: { challengeId: adminChallengeId, securityCode: String(code) },
    }));
  } catch (error) {
    setError(errorElement, error.message || "Unable to verify security code.");
  } finally {
    button.disabled = false;
    button.textContent = originalText;
  }
}

function renderCaptcha() {
  const panel = document.querySelector("[data-login-captcha]");
  const entry = document.querySelector("[data-captcha-entry]");
  panel.hidden = !studentChallenge;
  entry.hidden = !studentChallenge;
  if (!studentChallenge) return;
  document.querySelector("[data-captcha-code]").textContent = studentChallenge.captchaCode;
  document.querySelector("[data-captcha-timer]").textContent = captchaSeconds > 0
    ? `Expires in ${captchaSeconds}s`
    : "CAPTCHA expired. Refresh and try again.";
  const submit = document.querySelector("[data-student-submit]");
  submit.textContent = "Verify & Login";
  submit.disabled = captchaSeconds <= 0;
}

async function prepareStudent(event) {
  event.preventDefault();
  const form = new FormData(studentLogin);
  const identifier = String(form.get("identifier")).trim();
  if (!/^(?:UP[0-9]{6}|[^@\s]+@[^@\s]+\.[^@\s]+)$/i.test(identifier)) {
    setError(document.querySelector("[data-student-error]"), "Enter a valid college email or SR number in UP followed by 6 digits format.");
    return;
  }
  const button = document.querySelector("[data-student-submit]");
  const originalText = button.textContent;
  button.disabled = true;
  button.textContent = "Signing in…";
  setError(document.querySelector("[data-student-error]"), "");
  try {
    const data = await apiRequest("/auth/login/prepare", {
      method: "POST",
      body: { email: identifier, password: String(form.get("password")), role: "STUDENT" },
    });
    studentChallenge = {
      credentialChallengeId: data.credentialChallengeId,
      captchaChallengeId: data.captchaChallengeId,
      captchaCode: data.captchaCode,
    };
    captchaSeconds = data.expiresInSeconds;
    renderCaptcha();
  } catch (error) {
    setError(document.querySelector("[data-student-error]"), error.message || "Unable to sign in. Please try again.");
  } finally {
    if (studentChallenge) {
      renderCaptcha();
    } else {
      button.disabled = false;
      button.textContent = originalText;
    }
  }
}

async function refreshCaptcha() {
  const errorElement = document.querySelector("[data-student-error]");
  setError(errorElement, "");
  try {
    const data = await apiRequest("/auth/login/captcha", { method: "POST", body: {} });
    studentChallenge = {
      ...studentChallenge,
      captchaChallengeId: data.challengeId,
      captchaCode: data.challengeCode,
    };
    captchaSeconds = data.expiresInSeconds;
    studentLogin.elements.captchaCode.value = "";
    renderCaptcha();
  } catch (error) {
    setError(errorElement, error.message || "Unable to refresh CAPTCHA.");
  }
}

async function verifyStudent(event) {
  event.preventDefault();
  if (!studentChallenge) return prepareStudent(event);
  if (captchaSeconds <= 0) {
    setError(document.querySelector("[data-student-error]"), "CAPTCHA expired. Refresh it and try again.");
    return;
  }
  const errorElement = document.querySelector("[data-student-error]");
  const button = document.querySelector("[data-student-submit]");
  const originalText = button.textContent;
  button.disabled = true;
  button.textContent = "Verifying…";
  setError(errorElement, "");
  try {
    await saveLogin(await apiRequest("/auth/login/verify", {
      method: "POST",
      body: {
        credentialChallengeId: studentChallenge.credentialChallengeId,
        captchaChallengeId: studentChallenge.captchaChallengeId,
        captchaCode: String(studentLogin.elements.captchaCode.value),
      },
    }));
  } catch (error) {
    setError(errorElement, error.status === 410
      ? "Your login session or CAPTCHA expired. Refresh the CAPTCHA and try again."
      : error.message || "Unable to sign in. Please try again.");
  } finally {
    button.disabled = captchaSeconds <= 0;
    button.textContent = originalText;
  }
}

adminLogin.addEventListener("submit", prepareAdmin);
adminSecurity.addEventListener("submit", verifyAdmin);
roleButtons.forEach(button => button.addEventListener("click", () => selectRole(button.dataset.roleSelect)));
studentLogin.addEventListener("submit", event => {
  if (studentChallenge) verifyStudent(event);
  else prepareStudent(event);
});
document.querySelector("[data-reset-admin]").addEventListener("click", () => {
  adminChallengeId = "";
  adminSecurity.reset();
  adminSecurity.hidden = true;
  adminLogin.hidden = false;
});
document.querySelector("[data-refresh-captcha]").addEventListener("click", refreshCaptcha);
document.querySelectorAll("[data-toggle-password]").forEach(button => {
  button.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg>';
  button.addEventListener("click", () => {
    const input = document.getElementById(button.dataset.togglePassword);
    input.type = input.type === "password" ? "text" : "password";
    button.innerHTML = input.type === "password"
      ? '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg>'
      : '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M3 3l18 18"/><path d="M10.6 10.6a2 2 0 0 0 2.8 2.8"/></svg>';
    button.setAttribute("aria-label", input.type === "password" ? "Show password" : "Hide password");
  });
});
window.setInterval(() => {
  if (!studentChallenge || captchaSeconds <= 0) return;
  captchaSeconds = Math.max(0, captchaSeconds - 1);
  renderCaptcha();
}, 1000);
selectRole("ADMIN");
