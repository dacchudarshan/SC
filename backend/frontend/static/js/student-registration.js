import { apiRequest, notifyOnNextPage, notifyUser } from "./auth-client.js?v=notifications-v1";

const form = document.querySelector("[data-student-registration]");
const errorElement = document.querySelector("[data-registration-error]");
const successElement = document.querySelector("[data-registration-success]");

form.addEventListener("submit", async event => {
  event.preventDefault();
  errorElement.hidden = true;
  successElement.hidden = true;
  const values = new FormData(form);
  const fullName = String(values.get("fullName")).trim();
  const srDigits = String(values.get("srDigits")).trim();
  const username = String(values.get("username")).trim();
  const password = String(values.get("password"));
  const confirmPassword = String(values.get("confirmPassword"));
  let validationError = "";
  if (!/^[A-Za-z]+(?: [A-Za-z]+)*$/.test(fullName)) {
    validationError = "Name must contain letters and normal spaces only.";
  } else if (!/^[0-9]{6}$/.test(srDigits)) {
    validationError = "Enter exactly 6 digits after UP.";
  } else if (!/^[a-z]+$/.test(username)) {
    validationError = "Email username must contain lowercase letters only.";
  } else if (password.length < 8) {
    validationError = "Password must contain at least 8 characters.";
  } else if (password !== confirmPassword) {
    validationError = "Passwords do not match.";
  }
  if (validationError) {
    notifyUser(validationError, "warning");
    return;
  }

  const button = form.querySelector("[type=submit]");
  button.disabled = true;
  try {
    await apiRequest("/auth/student/register", {
      method: "POST",
      body: {
        fullName,
        srNumber: `UP${srDigits}`,
        username,
        branch: String(values.get("branch")),
        password,
        confirmPassword,
      },
    });
    const flashSaved = notifyOnNextPage("Student account created.", "success", "STUDENT");
    window.setTimeout(
      () => window.location.assign("/login?role=student"),
      flashSaved ? 900 : 2000,
    );
  } catch (error) {
    notifyUser(error.message || "Unable to register student.", "error");
  } finally {
    button.disabled = false;
  }
});
