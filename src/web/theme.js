(() => {
  const preference = window.matchMedia("(prefers-color-scheme: dark)");
  const apply = () => {
    let saved;
    try {
      saved = localStorage.getItem("dakit-theme");
    } catch {
      // The OS preference remains available when storage is disabled.
    }
    document.documentElement.dataset.theme = saved === "light" || saved === "dark"
      ? saved : (preference.matches ? "dark" : "light");
  };
  apply();
  preference.addEventListener("change", apply);
  window.addEventListener("beforeprint", () => { document.documentElement.dataset.theme = "light"; });
  window.addEventListener("afterprint", apply);
})();
