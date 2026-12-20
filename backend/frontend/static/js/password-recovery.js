import { apiRequest, notifyOnNextPage, notifyUser } from "./auth-client.js?v=notifications-v1";

const panel = document.querySelector("[data-recovery]");
const role = panel.dataset.role;
const forms = {
  identifier: document.querySelector("[data-recovery-identifier]"),
  captcha: document.querySelector("[data-recovery-captcha]"),
  security: document.querySelector("[data-recovery-security]"),
  password: document.querySelector("[data-recovery-password]"),
};
const errorElement = document.querySelector("[data-recovery-error]");
let challengeId = "";
let challengeCode = "";
let seconds = 0;
let phase = "IDENTIFIER";

function showPhase(next) {
  phase = next;
  const key = next === "ADMIN_SECURITY" ? "security" : next.toLowerCase();
  for (const [formKey, form] of Object.entries(forms)) form.hidden = formKey !== key;
}

function showError(message) {
  for (const form of Object.values(forms)) {
    const element = form.querySelector("[data-recovery-error]");
    if (element) {
      element.textContent = "";
      element.hidden = true;
    }
  }
  errorElement.textContent = "";
  errorElement.hidden = true;
  if (message) notifyUser(message, "error");
}

function updateChallenge() {
  document.querySelector("[data-recovery-code]").textContent = challengeCode || "------";
  document.querySelector("[data-recovery-timer]").textContent = seconds > 0
    ? `Expires in ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`
    : "Challenge expired";
  const verify = forms.captcha.querySelector("[type=submit]");
  verify.disabled = seconds <= 0;
}

forms.identifier.addEventListener("submit", async event => {
  event.preventDefault();
  showError("");
  const identifier = String(new FormData(forms.identifier).get("identifier")).trim();
  if (role === "ADMIN" && identifier.toLowerCase() !== "jssstucampusadmin@jssstu.edu.in") {
    showError("Invalid Admin Email ID.");
    return;
  }
  try {
    const data = await apiRequest("/auth/password-reset/start", {
      method: "POST",
      body: { identifier, role },
    });
    challengeId = data.challengeId;
    seconds = data.expiresInSeconds;
    if (role === "ADMIN") {
      showPhase("ADMIN_SECURITY");
    } else {
      challengeCode = data.challengeCode;
      showPhase("CAPTCHA");
      updateChallenge();
    }
  } catch (error) {
    showError(error.message || "Account not found.");
  }
});

forms.captcha.addEventListener("submit", async event => {
  event.preventDefault();
  showError("");
  if (seconds <= 0) return showError("Challenge expired. Generate a new challenge.");
  const code = String(new FormData(forms.captcha).get("code"));
  try {
    const data = await apiRequest("/auth/password-reset/verify-captcha", {
      method: "POST",
      body: { challengeId, code },
    });
    showPhase(data.next === "SECURITY_CODE" ? "ADMIN_SECURITY" : "PASSWORD");
  } catch (error) {
    showError(error.message || "Incorrect verification code.");
  }
});

forms.security.addEventListener("submit", async event => {
  event.preventDefault();
  showError("");
  const securityCode = String(new FormData(forms.security).get("securityCode"));
  try {
    await apiRequest("/auth/password-reset/admin-security", {
      method: "POST",
      body: { challengeId, securityCode },
    });
    showPhase("PASSWORD");
  } catch (error) {
    showError(error.message || "Incorrect Admin security code.");
  }
});

forms.password.addEventListener("submit", async event => {
  event.preventDefault();
  showError("");
  const values = new FormData(forms.password);
  const newPassword = String(values.get("newPassword"));
  const confirmPassword = String(values.get("confirmPassword"));
  if (newPassword.length < 8 || newPassword !== confirmPassword) {
    showError(newPassword.length < 8 ? "Password must contain at least 8 characters." : "Passwords do not match.");
    return;
  }
  try {
    await apiRequest("/auth/password-reset/reset", {
      method: "POST",
      body: { challengeId, newPassword, confirmPassword },
    });
    document.querySelector("[data-recovery-success]").hidden = true;
    const flashSaved = notifyOnNextPage("Password reset successfully.", "success", role);
    window.setTimeout(
      () => window.location.assign(`/login?role=${role.toLowerCase()}`),
      flashSaved ? 900 : 2000,
    );
  } catch (error) {
    showError(error.message || "Unable to reset password.");
  }
});

document.querySelector("[data-regenerate-challenge]").addEventListener("click", async () => {
  showError("");
  try {
    const data = await apiRequest("/auth/password-reset/regenerate", {
      method: "POST",
      body: { challengeId },
    });
    challengeCode = data.challengeCode;
    seconds = data.expiresInSeconds;
    forms.captcha.reset();
    updateChallenge();
  } catch (error) {
    showError(error.message || "Unable to generate a new challenge.");
  }
});

window.setInterval(() => {
  if (phase !== "CAPTCHA" || seconds <= 0) return;
  seconds = Math.max(0, seconds - 1);
  updateChallenge();
}, 1000);
