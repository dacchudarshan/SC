const eyeSvg = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg>';
const eyeOffSvg = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M3 3l18 18"/><path d="M10.6 10.6a2 2 0 0 0 2.8 2.8"/><path d="M9.9 5.2A10.8 10.8 0 0 1 12 5c6.5 0 10 7 10 7a17 17 0 0 1-2.1 3"/><path d="M6.2 6.2C3.5 8.1 2 12 2 12s3.5 7 10 7a9.8 9.8 0 0 0 3-.5"/></svg>';

document.querySelectorAll('input[type="password"]').forEach(input => {
  if (input.closest(".admin-settings-page") && !["password-new", "security-new"].includes(input.id)) return;
  if (
    input.dataset.visibilityManaged === "true"
    || input.parentNode?.querySelector('[data-toggle-password]')
  ) return;
  input.dataset.visibilityManaged = "true";
  let wrapper = input.closest(".password-field");
  if (!wrapper) {
    wrapper = document.createElement("div");
    wrapper.className = "password-field";
    input.parentNode.insertBefore(wrapper, input);
    wrapper.append(input);
  }
  const button = document.createElement("button");
  button.type = "button";
  button.className = "password-visibility-toggle";
  button.setAttribute("aria-label", "Show password");
  button.innerHTML = eyeSvg;
  button.addEventListener("click", () => {
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    button.setAttribute("aria-label", show ? "Hide password" : "Show password");
    button.innerHTML = show ? eyeOffSvg : eyeSvg;
  });
  wrapper.append(button);
});
