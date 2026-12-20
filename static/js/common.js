/**
 * APNATVA Shared Frontend Utilities
 * Global non-blocking toast notifications & lightweight JSON fetch helper.
 */

(function () {
  "use strict";

  window.APNATVA_showToast = function (message, variant) {
    const root = document.getElementById("toastRoot");
    if (!root) return;
    const el = document.createElement("div");
    el.className = "toast";
    const iconMap = { success: "✓", amber: "🔔", error: "!", neutral: "↺" };
    if (variant === "success") el.classList.add("toast-success");
    else if (variant === "amber") el.classList.add("toast-amber");
    else if (variant === "error") el.classList.add("toast-error");
    el.setAttribute("role", "status");

    const icon = document.createElement("span");
    icon.setAttribute("aria-hidden", "true");
    icon.textContent = iconMap[variant] || "✓";

    const text = document.createElement("span");
    text.textContent = message;

    el.appendChild(icon);
    el.appendChild(text);
    root.innerHTML = "";
    root.appendChild(el);

    requestAnimationFrame(() => el.classList.add("is-visible"));
    clearTimeout(window.__apnatvaToastTimer);
    window.__apnatvaToastTimer = setTimeout(() => {
      el.classList.remove("is-visible");
      setTimeout(() => {
        if (el.parentNode) el.remove();
      }, 250);
    }, 3600);
  };

  window.APNATVA_fetchJSON = async function (url, options = {}) {
    const res = await fetch(url, { cache: "no-store", ...options });
    const data = await res.json();
    if (!res.ok || data.ok === false) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  };
})();
