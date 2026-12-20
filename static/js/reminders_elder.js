/**
 * APNATVA Phase 5 — Proactive Elder Smart Reminder Overlay
 * - Polls GET /api/reminders/elder-active every 5 seconds across ALL /elderly/* screens.
 * - SOS ALWAYS WINS: suppresses/hides reminder popup & cancels speech whenever
 *   emergency_active is true.
 * - Gentle Web Audio chime + localized TTS (hi-IN / en-IN) once per stage update.
 * - Giant tactile actions: Yes, Taken | Remind in X Min (max 2 snoozes) | Skip.
 */
(function () {
  "use strict";

  const POLL_MS = 5000;
  const overlay = document.getElementById("elderReminderOverlay");
  if (!overlay) return;

  const stageBadge = document.getElementById("remStageBadge");
  const timeBadge = document.getElementById("remTimeBadge");
  const titleEl = document.getElementById("remItemTitle");
  const metaEl = document.getElementById("remItemMeta");
  const promptEl = document.getElementById("remSpokenText");
  const snoozeNoteEl = document.getElementById("remSnoozeNote");
  const errorEl = document.getElementById("remErrorBanner");
  const confirmBtn = document.getElementById("remConfirmBtn");
  const snoozeBtn = document.getElementById("remSnoozeBtn");
  const skipBtn = document.getElementById("remSkipBtn");
  const speakBtn = document.getElementById("remListenBtn");

  const LABELS = {
    english: {
      due1: "Gentle Reminder",
      due2: "Second Reminder",
      confirm: "✓ Yes, Taken",
      confirmTask: "✓ Done",
      snooze: (m) => `⏰ Remind in ${m} Min`,
      skip: "⏭ Skip",
      listen: "🔊 Listen",
      finalNote: "Final reminder — your caregiver will be gently notified if unanswered.",
      snoozesLeft: (n) => `${n} snooze${n === 1 ? "" : "s"} left`,
    },
    hindi: {
      due1: "समय हो गया है",
      due2: "दूसरा अनुस्मारक",
      confirm: "✓ हाँ, ले ली",
      confirmTask: "✓ पूरा हो गया",
      snooze: (m) => `⏰ ${m} मिनट बाद याद दिलाएं`,
      skip: "⏭ छोड़ दें",
      listen: "🔊 सुनें",
      finalNote: "अंतिम याद — जवाब न मिलने पर आपके परिवार को सूचना जाएगी।",
      snoozesLeft: (n) => `${n} बार और टाल सकते हैं`,
    },
    hinglish: {
      due1: "Reminder",
      due2: "Second Reminder",
      confirm: "✓ Yes, Taken",
      confirmTask: "✓ Done",
      snooze: (m) => `⏰ Remind in ${m} Min`,
      skip: "⏭ Skip",
      listen: "🔊 Listen",
      finalNote: "Final reminder — unanswered rehne par caregiver ko inform kiya jayega.",
      snoozesLeft: (n) => `${n} snooze left`,
    },
  };

  let audioCtx = null;
  let activeReminder = null;
  let lastSpokenKey = null;
  let busy = false;

  function getLang() {
    try {
      const saved = localStorage.getItem("apnatva_language_pref");
      if (saved && LABELS[saved]) return saved;
    } catch (_) {}
    const fallback = (window.APNATVA_REM_DEFAULT_LANG || "hinglish").toLowerCase();
    return LABELS[fallback] ? fallback : "hinglish";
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

  function playGentleChime(isStage2) {
    unlockAudio();
    if (!audioCtx || audioCtx.state !== "running") return;
    try {
      const now = audioCtx.currentTime;
      const notes = isStage2
        ? [
            { freq: 587.33, t: 0, d: 0.2 },
            { freq: 739.99, t: 0.22, d: 0.2 },
            { freq: 587.33, t: 0.44, d: 0.28 },
          ]
        : [
            { freq: 523.25, t: 0, d: 0.22 },
            { freq: 659.25, t: 0.24, d: 0.3 },
          ];
      notes.forEach(({ freq, t, d }) => {
        const osc = audioCtx.createOscillator();
        const gain = audioCtx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now + t);
        gain.gain.setValueAtTime(0.0001, now + t);
        gain.gain.exponentialRampToValueAtTime(0.11, now + t + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + t + d);
        osc.connect(gain);
        gain.connect(audioCtx.destination);
        osc.start(now + t);
        osc.stop(now + t + d + 0.02);
      });
    } catch (_) {}
  }

  function speakPrompt(text, locale) {
    if (!("speechSynthesis" in window) || !("SpeechSynthesisUtterance" in window)) return;
    try {
      window.speechSynthesis.cancel();
      const targetLocale = locale || "hi-IN";
      const prefix = targetLocale.split("-")[0];
      const u = new SpeechSynthesisUtterance(text);
      u.lang = targetLocale;
      u.rate = 0.94;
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

  function hideOverlay(stopSpeech) {
    overlay.hidden = true;
    activeReminder = null;
    if (errorEl) errorEl.hidden = true;
    if (stopSpeech && "speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch (_) {}
    }
  }

  function renderReminder(rem) {
    const lang = getLang();
    const copy = LABELS[lang];
    const isStage2 = rem.stage === "due_2";
    const isMed = rem.item_type === "medicine";

    activeReminder = rem;
    overlay.dataset.stage = rem.stage;
    overlay.hidden = false;

    if (stageBadge) {
      stageBadge.textContent = isStage2 ? copy.due2 : copy.due1;
      stageBadge.className = `chip ${isStage2 ? "chip-warn" : "chip-blue"}`;
    }
    if (timeBadge) timeBadge.textContent = rem.scheduled_time_label || rem.scheduled_time;
    if (titleEl) titleEl.textContent = rem.item_title || "Reminder";
    if (metaEl) {
      metaEl.textContent = rem.item_meta || (isMed ? "Approved medicine" : "Daily task");
    }
    if (promptEl) promptEl.textContent = rem.spoken_prompt || "";
    if (speakBtn) speakBtn.textContent = copy.listen;
    if (confirmBtn) confirmBtn.textContent = isMed ? copy.confirm : copy.confirmTask;
    if (skipBtn) skipBtn.textContent = copy.skip;

    if (snoozeBtn) {
      if (rem.can_snooze) {
        snoozeBtn.hidden = false;
        snoozeBtn.textContent = copy.snooze(rem.nudge_delay_mins || 5);
        if (snoozeNoteEl) {
          snoozeNoteEl.textContent = copy.snoozesLeft(rem.snoozes_remaining);
        }
      } else {
        snoozeBtn.hidden = true;
        if (snoozeNoteEl) snoozeNoteEl.textContent = copy.finalNote;
      }
    }

    const speakKey = `${rem.id}:${rem.stage}:${rem.last_notified_at || ""}`;
    if (speakKey !== lastSpokenKey) {
      lastSpokenKey = speakKey;
      playGentleChime(isStage2);
      if (rem.spoken_prompt) speakPrompt(rem.spoken_prompt, rem.prompt_locale);
    }
  }

  async function sendAction(action) {
    if (!activeReminder || busy) return;
    busy = true;
    if (errorEl) errorEl.hidden = true;
    const btns = [confirmBtn, snoozeBtn, skipBtn].filter(Boolean);
    btns.forEach((b) => (b.disabled = true));

    const remId = activeReminder.id;
    try {
      const res = await fetch(`/api/reminders/${remId}/respond`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        throw new Error(data.error || "Could not update reminder.");
      }

      if (window.APNATVA_showToast) {
        const tone = action === "confirm" ? "success" : action === "skip" ? "amber" : "neutral";
        window.APNATVA_showToast(data.message || "Updated.", tone);
      }

      hideOverlay(true);
      window.dispatchEvent(new CustomEvent("apnatva:reminder-updated", { detail: { action, reminderId: remId } }));

      // Keep /elderly/medicines and /elderly/schedule cards synced immediately
      const p = window.location.pathname;
      if ((p === "/elderly/medicines" || p === "/elderly/schedule" || p === "/elderly/dashboard") && action !== "snooze") {
        setTimeout(() => window.location.reload(), 450);
      } else {
        setTimeout(pollReminders, 600);
      }
    } catch (err) {
      if (errorEl) {
        errorEl.textContent = err.message || "Could not save response. Please try again.";
        errorEl.hidden = false;
      }
    } finally {
      busy = false;
      btns.forEach((b) => (b.disabled = false));
    }
  }

  async function pollReminders() {
    if (busy) return;
    try {
      const res = await fetch("/api/reminders/elder-active", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (!data.ok) return;

      // SOS ALWAYS WINS: suppress reminder card cleanly during active emergency
      if (data.emergency_active) {
        hideOverlay(true);
        return;
      }

      const list = data.reminders || [];
      if (list.length === 0) {
        hideOverlay(false);
        return;
      }
      renderReminder(list[0]);
    } catch (_) {}
  }

  confirmBtn?.addEventListener("click", () => sendAction("confirm"));
  snoozeBtn?.addEventListener("click", () => sendAction("snooze"));
  skipBtn?.addEventListener("click", () => sendAction("skip"));
  speakBtn?.addEventListener("click", () => {
    if (activeReminder?.spoken_prompt) {
      speakPrompt(activeReminder.spoken_prompt, activeReminder.prompt_locale);
    }
  });

  pollReminders();
  setInterval(pollReminders, POLL_MS);
})();
