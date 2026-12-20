import {
  apiRequest,
  ensureRoleSession,
  notifyOnNextPage,
  showApiError,
} from "./auth-client.js?v=notifications-v1";

const role = document.body.dataset.requiredRole;
const errorElement = document.querySelector("[data-portal-error]");

if (role) {
  window.scdlsSessionReady = ensureRoleSession(role).catch(error => {
    showApiError(errorElement, error, "Unable to verify your account. Please try again.");
    return null;
  });
}

document.querySelector("[data-logout]")?.addEventListener("click", async () => {
  if (!window.confirm("Are you sure you want to logout?")) return;
  const button = document.querySelector("[data-logout]");
  button.disabled = true;
  try {
    await apiRequest("/auth/logout", { method: "POST", role });
    const flashSaved = notifyOnNextPage("Signed out successfully.", "success", role);
    if (!flashSaved) await new Promise(resolve => window.setTimeout(resolve, 2000));
    window.location.assign(`/login?role=${role.toLowerCase()}`);
  } catch (error) {
    showApiError(errorElement, error, "Unable to securely sign out. Please try again.");
    button.disabled = false;
  }
});
