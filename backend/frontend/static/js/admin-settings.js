import {
  apiRequest,
  getRoleSession,
  notifyOnNextPage,
  notifyUser,
  saveRoleSession,
  showApiError,
} from "./auth-client.js?v=notifications-v1";

const securityForm = document.querySelector("[data-change-security]");
const passwordForm = document.querySelector("[data-change-password]");

function challengeState(prefix) {
  return {
    id: "",
    seconds: 0,
    panel: document.querySelector(`[data-${prefix}-captcha]`),
    image: document.querySelector(`[data-${prefix}-image]`),
    timer: document.querySelector(`[data-${prefix}-timer]`),
    label: document.querySelector(`[data-${prefix}-captcha-label]`),
    input: document.querySelector(`[data-${prefix}-captcha-input]`),
    error: document.querySelector(`[data-${prefix}-error]`),
    success: document.querySelector(`[data-${prefix}-success]`),
  };
}

const security = challengeState("security");
const password = challengeState("password");

function clearMessage(state) {
  state.error.hidden = true;
  state.success.hidden = true;
}

async function generateCredentialCaptcha(form, state, prefix) {
  clearMessage(state);
  const values = new FormData(form);
  try {
    const endpoint = prefix === "password"
      ? "/admin/password/captcha"
      : "/admin/security-code/captcha";
    const body = prefix === "password"
      ? {
          currentPassword: String(values.get("currentPassword")),
          securityCode: String(values.get("securityCode")),
          newPassword: String(values.get("newPassword")),
          confirmPassword: String(values.get("confirmPassword")),
        }
      : {
          password: String(values.get("password")),
          currentCode: String(values.get("currentCode")),
          newCode: String(values.get("newCode")),
          confirmNewCode: String(values.get("confirmNewCode")),
        };
    const data = await apiRequest(endpoint, { method: "POST", role: "ADMIN", body });
    state.id = data.challengeId;
    state.seconds = data.expiresInSeconds;
    state.image.src = data.captchaImage;
    state.panel.hidden = false;
    state.label.hidden = false;
    state.input.hidden = false;
    state.input.disabled = false;
    state.input.value = "";
    state.timer.textContent = `Expires in ${state.seconds}s`;
  } catch (error) {
    showApiError(state.error, error, "Unable to verify credentials or generate CAPTCHA.");
  }
}

async function updateSession(data) {
  const session = getRoleSession("ADMIN");
  if (!session.user) throw new Error("Admin session is unavailable. Sign in again.");
  await apiRequest("/auth/web-session", {
    method: "POST",
    body: {},
    token: data.token,
  });
  saveRoleSession({
    ...session.user,
    token: data.token,
    mustChangeCredentials: data.mustChangeCredentials,
  });
}

async function submitCredentialForm(form, state, endpoint, payloadFactory, successText) {
  clearMessage(state);
  if (!state.id || state.seconds <= 0) {
    const prefix = form === securityForm ? "security" : "password";
    await generateCredentialCaptcha(form, state, prefix);
    return;
  }
  const button = form.querySelector("[type=submit]");
  button.disabled = true;
  try {
    const values = new FormData(form);
    const data = await apiRequest(endpoint, {
      method: "POST",
      role: "ADMIN",
      body: {
        ...payloadFactory(values),
        captchaChallengeId: state.id,
        captchaCode: String(values.get("captchaCode")),
      },
    });
    await updateSession(data);
    state.id = "";
    state.seconds = 0;
    state.panel.hidden = true;
    state.label.hidden = true;
    state.input.hidden = true;
    state.success.hidden = true;
    form.reset();
    if (!data.mustChangeCredentials) {
      const flashSaved = notifyOnNextPage(successText, "success", "ADMIN");
      window.setTimeout(
        () => window.location.assign("/admin/dashboard"),
        flashSaved ? 600 : 2000,
      );
    } else {
      notifyUser(successText, "success");
    }
  } catch (error) {
    showApiError(state.error, error, "Unable to update Admin credentials.");
    if (error.status === 410) {
      const prefix = form === securityForm ? "security" : "password";
      state.id = "";
      await generateCredentialCaptcha(form, state, prefix);
    }
  } finally {
    button.disabled = false;
  }
}

securityForm.addEventListener("submit", event => {
  event.preventDefault();
  submitCredentialForm(
    securityForm,
    security,
    "/admin/security-code",
    values => ({
      password: String(values.get("password")),
      currentCode: String(values.get("currentCode")),
      newCode: String(values.get("newCode")),
      confirmNewCode: String(values.get("confirmNewCode")),
    }),
    "Admin security code changed.",
  );
});
passwordForm.addEventListener("submit", event => {
  event.preventDefault();
  submitCredentialForm(
    passwordForm,
    password,
    "/admin/password",
    values => ({
      currentPassword: String(values.get("currentPassword")),
      securityCode: String(values.get("securityCode")),
      newPassword: String(values.get("newPassword")),
      confirmPassword: String(values.get("confirmPassword")),
    }),
    "Admin password changed.",
  );
});

window.setInterval(() => {
  for (const state of [security, password]) {
    if (state.seconds <= 0) continue;
    state.seconds -= 1;
    if (state.seconds > 0) {
      state.timer.textContent = `Expires in ${state.seconds}s`;
    } else {
      state.timer.textContent = "CAPTCHA expired.";
      state.input.disabled = true;
    }
  }
}, 1000);
