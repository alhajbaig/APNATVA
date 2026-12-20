/**
 * APNATVA — Live Elder Notifications & Two-Way Sync (5s Polling)
 * - Polls GET /api/elder/notifications every 5s across ALL /elderly/* pages.
 * - Priority rule: NEVER overlaps Phase 4 SOS or Phase 5 active Reminder Card.
 * - Uses sessionStorage to track last seen ID so refreshes don't replay old chimes/toasts.
 * - Dispatches 'apnatva:elder-notification' so /elderly/schedule & /elderly/medicines
 *   automatically refresh their live lists without reloading.
 * - Powers the top-bar Bell badge & "Updates from {Caregiver}" drawer on /elderly/dashboard.
 */
(function () {
  "use strict";

  const POLL_MS = 5000;
  const LAST_SEEN_KEY = "apnatva_elder_last_notif_id";

  const banner = document.getElementById("elderNotifBanner");
  const bannerTitle = document.getElementById("enBannerTitle");
  const bannerMsg = document.getElementById("enBannerMsg");
  const bannerTypeBadge = document.getElementById("enBannerBadge");
  const listenBtn = document.getElementById("enListenBtn");
  const gotItBtn = document.getElementById("enGotItBtn");

  // Dashboard bell + updates drawer (optional — present on /elderly/dashboard)
  const bellBtn = document.getElementById("elderNotifBellBtn");
  const bellBadge = document.getElementById("elderNotifBellBadge");
  const drawer = document.getElementById("elderUpdatesSection");
  const drawerHeading = document.getElementById("elderUpdatesHeading");
  const drawerList = document.getElementById("elderUpdatesList");
  const markAllBtn = document.getElementById("elderMarkAllReadBtn");

  let audioCtx = null;
  let currentToastNotif = null;
  let notificationsCache = [];
  let caregiverName = "Caregiver";
  let initialized = false;

  const TYPE_META = {
    task_assigned: { label: "New Task", chip: "chip-blue" },
    medicine_added: { label: "New Medicine", chip: "chip-ok" },
    medicine_updated: { label: "Medicine Update", chip: "chip-warn" },
    draft_approved: { label: "Confirmed", chip: "chip-blue" },
    caregiver_note: { label: "Note", chip: "chip-warn" },
    reminder_missed: { label: "Reminder", chip: "chip-warn" },
    sos: { label: "Alert", chip: "chip-err" },
  };

  function esc(val) {
    const d = document.createElement("div");
    d.textContent = val == null ? "" : String(val);
    return d.innerHTML;
  }

  function formatTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" });
  }

  function getLang() {
    try {
      return (localStorage.getItem("apnatva_language_pref") || window.APNATVA_REM_DEFAULT_LANG || "hinglish").toLowerCase();
    } catch (_) {
      return "hinglish";
    }
  }

  function getLastSeenId() {
    try {
      const v = Number(sessionStorage.getItem(LAST_SEEN_KEY) || "0");
      return Number.isFinite(v) ? v : 0;
    } catch (_) {
      return 0;
    }
  }

  function setLastSeenId(id) {
    try {
      if (Number(id) > getLastSeenId()) {
        sessionStorage.setItem(LAST_SEEN_KEY, String(Number(id)));
      }
    } catch (_) {}
  }

  function unlockAudio() {
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      if (!audioCtx) audioCtx = new Ctx();
      if (audioCtx.state === "suspended") audioCtx.resume().catch(() => {});
    } catch (_) {}
  }
  document.addEventListener("pointerdown", unlockAudio, { once: true, passive: true });
  document.addEventListener("keydown", unlockAudio, { once: true, passive: true });

  function playPleasantChime() {
    unlockAudio();
    if (!audioCtx || audioCtx.state !== "running") return;
    try {
      const now = audioCtx.currentTime;
      [
        { freq: 659.25, t: 0, d: 0.16 },
        { freq: 783.99, t: 0.16, d: 0.24 },
      ].forEach(({ freq, t, d }) => {
        const osc = audioCtx.createOscillator();
        const gain = audioCtx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now + t);
        gain.gain.setValueAtTime(0.0001, now + t);
        gain.gain.exponentialRampToValueAtTime(0.09, now + t + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + t + d);
        osc.connect(gain);
        gain.connect(audioCtx.destination);
        osc.start(now + t);
        osc.stop(now + t + d + 0.02);
      });
    } catch (_) {}
  }

  function speakText(text) {
    if (!("speechSynthesis" in window) || !("SpeechSynthesisUtterance" in window) || !text) return;
    try {
      window.speechSynthesis.cancel();
      const lang = getLang();
      const targetLocale = lang === "english" ? "en-IN" : "hi-IN";
      const prefix = targetLocale.split("-")[0];
      const u = new SpeechSynthesisUtterance(text);
      u.lang = targetLocale;
      u.rate = 0.96;
      const voices = window.speechSynthesis.getVoices() || [];
      const match =
        voices.find((v) => v.lang && v.lang.toLowerCase() === targetLocale.toLowerCase()) ||
        voices.find((v) => v.lang && v.lang.toLowerCase().startsWith(prefix)) ||
        voices.find((v) => v.lang && v.lang.toLowerCase().startsWith("en")) ||
        null;
      if (match) u.voice = match;
      setTimeout(() => {
        try {
          window.speechSynthesis.resume();
          window.speechSynthesis.speak(u);
        } catch (_) {}
      }, 60);
    } catch (_) {}
  }

  function isBlockedByHigherPriority() {
    const remOverlay = document.getElementById("elderReminderOverlay");
    if (remOverlay && !remOverlay.hidden) return true;
    const sosActiveView = document.getElementById("sosActiveView");
    if (sosActiveView && !sosActiveView.hidden) return true;
    return false;
  }

  function hideBanner() {
    if (banner) banner.hidden = true;
    currentToastNotif = null;
  }

  function showTopBanner(notif, emergencyActive) {
    if (!banner || !notif) return;
    if (emergencyActive || isBlockedByHigherPriority()) {
      hideBanner();
      return;
    }
    currentToastNotif = notif;
    const meta = TYPE_META[notif.notif_type] || { label: "Update", chip: "chip-blue" };
    if (bannerTypeBadge) {
      bannerTypeBadge.textContent = meta.label;
      bannerTypeBadge.className = `chip ${meta.chip}`;
    }
    if (bannerTitle) bannerTitle.textContent = notif.title || `Update from ${caregiverName}`;
    if (bannerMsg) bannerMsg.textContent = notif.message || "";
    banner.hidden = false;
  }

  async function markOneRead(notifId) {
    try {
      const res = await fetch(`/api/elder/notifications/${notifId}/read`, { method: "POST" });
      if (res.ok) {
        await pollNotifications(true);
      }
    } catch (_) {}
  }

  async function markAllRead() {
    try {
      const res = await fetch("/api/elder/notifications/read-all", { method: "POST" });
      if (res.ok) {
        hideBanner();
        await pollNotifications(true);
        if (window.APNATVA_showToast) window.APNATVA_showToast("All updates marked as read.", "success");
      }
    } catch (_) {}
  }

  function renderDashboardDrawer(items, unreadCount) {
    if (bellBadge) {
      bellBadge.hidden = unreadCount <= 0;
      bellBadge.textContent = String(unreadCount);
    }
    if (drawerHeading) {
      drawerHeading.textContent = `Updates from ${caregiverName}`;
    }
    if (markAllBtn) {
      markAllBtn.hidden = unreadCount <= 0;
    }
    if (!drawerList) return;

    if (!items || items.length === 0) {
      drawerList.innerHTML = `<div class="en-empty">No updates from ${esc(caregiverName)} yet.</div>`;
      return;
    }

    drawerList.innerHTML = items
      .map((n) => {
        const meta = TYPE_META[n.notif_type] || { label: "Update", chip: "chip-blue" };
        return `
          <article class="en-item ${n.is_read ? "" : "is-unread"}">
            <div class="en-item-top">
              <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                <span class="chip ${meta.chip}">${esc(meta.label)}</span>
                <strong class="en-item-title">${n.is_read ? "" : "● "}${esc(n.title)}</strong>
              </div>
              <span class="en-item-time tabular">${esc(formatTime(n.created_at))}</span>
            </div>
            <p class="en-item-msg">${esc(n.message)}</p>
            <div class="en-item-actions">
              <button type="button" class="btn btn-outline btn-sm" data-en-listen="${n.id}">🔊 Listen</button>
              ${n.is_read ? "" : `<button type="button" class="btn btn-primary btn-sm" data-en-read="${n.id}">Mark Read</button>`}
            </div>
          </article>
        `;
      })
      .join("");

    drawerList.querySelectorAll("[data-en-listen]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = items.find((x) => x.id === Number(btn.dataset.enListen));
        if (item) speakText(`${item.title}. ${item.message}`);
      });
    });
    drawerList.querySelectorAll("[data-en-read]").forEach((btn) => {
      btn.addEventListener("click", () => markOneRead(Number(btn.dataset.enRead)));
    });
  }

  async function pollNotifications(silent = false) {
    try {
      const res = await fetch("/api/elder/notifications", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (!data.ok) return;

      const items = data.notifications || [];
      const unreadCount = Number(data.unread_count || 0);
      const emergencyActive = Boolean(data.emergency_active);
      caregiverName = data.caregiver_name || caregiverName;
      notificationsCache = items;

      renderDashboardDrawer(items, unreadCount);

      if (emergencyActive || isBlockedByHigherPriority()) {
        hideBanner();
        return;
      }

      const maxId = items.reduce((m, x) => Math.max(m, Number(x.id || 0)), 0);
      const storedLastSeen = getLastSeenId();

      if (!initialized) {
        initialized = true;
        // On first load in a fresh tab session, seed sessionStorage so old unread items don't spam chime
        if (storedLastSeen === 0 && maxId > 0) {
          setLastSeenId(maxId);
          return;
        }
      }

      if (!silent) {
        const newestUnread = items.find((x) => !x.is_read && Number(x.id) > storedLastSeen);
        if (newestUnread) {
          setLastSeenId(maxId);
          showTopBanner(newestUnread, emergencyActive);
          playPleasantChime();
          // Trigger live list refresh on /elderly/schedule and /elderly/medicines
          window.dispatchEvent(
            new CustomEvent("apnatva:elder-notification", { detail: newestUnread })
          );
        } else if (maxId > storedLastSeen) {
          setLastSeenId(maxId);
        }
      }
    } catch (_) {}
  }

  listenBtn?.addEventListener("click", () => {
    if (currentToastNotif) {
      speakText(`${currentToastNotif.title}. ${currentToastNotif.message}`);
    }
  });
  gotItBtn?.addEventListener("click", async () => {
    if (!currentToastNotif) {
      hideBanner();
      return;
    }
    const id = currentToastNotif.id;
    hideBanner();
    await markOneRead(id);
  });

  bellBtn?.addEventListener("click", () => {
    if (drawer) {
      drawer.hidden = false;
      drawer.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  });
  markAllBtn?.addEventListener("click", markAllRead);

  // Re-evaluate priority if reminder overlay opens/closes
  window.addEventListener("apnatva:reminder-updated", () => {
    if (currentToastNotif) hideBanner();
  });

  pollNotifications(false);
  setInterval(() => pollNotifications(false), POLL_MS);
})();
