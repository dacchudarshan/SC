const role = document.body.dataset.requiredRole;
const shell = document.querySelector(".app-shell");
const toggle = document.querySelector("[data-theme-toggle]");

const icons = {
  light: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.93 4.93l1.42 1.42m11.3 11.3 1.42 1.42M2 12h2m16 0h2M4.93 19.07l1.42-1.42m11.3-11.3 1.42-1.42"/></svg>',
  dark: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M20.5 15.5A8.5 8.5 0 0 1 8.5 3.5 8.5 8.5 0 1 0 20.5 15.5Z"/></svg>',
};

if (role && shell && toggle) {
  const key = `campuslock-theme-${role}`;
  let theme = "light";
  try {
    theme = window.localStorage.getItem(key) === "dark" ? "dark" : "light";
  } catch (error) {
    console.error("Unable to read the portal theme preference.", error);
  }

  function applyTheme() {
    shell.classList.toggle("theme-dark", theme === "dark");
    const next = theme === "dark" ? "light" : "dark";
    toggle.setAttribute("aria-label", `Switch to ${next} mode`);
    toggle.title = `Switch to ${next} mode`;
    toggle.innerHTML = icons[theme];
  }

  applyTheme();
  toggle.addEventListener("click", () => {
    theme = theme === "dark" ? "light" : "dark";
    applyTheme();
    try {
      window.localStorage.setItem(key, theme);
    } catch (error) {
      console.error("Unable to persist the portal theme preference.", error);
    }
  });
}

