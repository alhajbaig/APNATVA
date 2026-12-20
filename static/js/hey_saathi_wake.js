/**
 * APNATVA — Hands-Free "Hey Saathi" Wake-Word Listener (ELDERLY PAGES ONLY)
 *
 * - Web Speech API (SpeechRecognition || webkitSpeechRecognition) continuous='true', lang='en-IN'
 * - Sleek single-tap "Hey Saathi: ON / OFF" pill persisted in localStorage
 * - Phonetic fuzzy matching for Indian-accented English & Hindi STT variants
 * - 1.5s debounce/cooldown prevents double-triggers
 * - Auto-restart resilience (400ms delay) on silent disconnects/network blips
 * - Strict mic handoff: completely stops wakeRecognition BEFORE launching talk.js
 * - Redirects to /elderly/talk?auto_start=1 from Dashboard/Medicines/Schedule
 * - ZERO inclusion on Caregiver pages.
 */
(function () {
  "use strict";

  const STORAGE_KEY = "apnatva_hey_saathi_enabled";
  const RESTART_DELAY_MS = 400;
  const TRIGGER_COOLDOWN_MS = 1500;

  const WAKE_PHRASES = [
    "hey saathi",
    "hey sathi",
    "hi saathi",
    "hi sathi",
    "he saathi",
    "he sathi",
    "a saathi",
    "a sathi",
    "hey saathii",
    "hey saati",
    "hey shati",
    "hey sathy",
    "hey saadi",
    "hey sati",
    "ओ साथी",
    "हे साथी",
    "हाय साथी",
    "ए साथी",
    "है साथी",
  ];
  const WAKE_REGEX = /\b(hey|hi|he|hay|ha|a)\s+s[ao]?[at][ht]?h?[iy]+e?\b/i;

  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;

  let wakeEnabled = false;
  try {
    wakeEnabled = localStorage.getItem(STORAGE_KEY) === "1";
  } catch (_) {}

  let recognition = null;
  let isRecognizing = false;
  let pausedByCompanion = false;
  let restartTimer = null;
  let lastTriggerAt = 0;

  // Inject sleek toggle pill styled in APNATVA's editorial palette
  const STYLE_ID = "apvWakePillStyle";
  if (!document.getElementById(STYLE_ID)) {
    const s = document.createElement("style");
    s.id = STYLE_ID;
    s.textContent = `
      .apv-wake-pill {
        position: fixed;
        left: 20px;
        bottom: 20px;
        z-index: 910;
        display: inline-flex;
        align-items: center;
        gap: 8px;
        height: 40px;
        padding: 0 15px;
        border-radius: 999px;
        border: 1px solid #CBD5E1;
        background: rgba(255, 255, 255, 0.94);
        backdrop-filter: blur(12px);
        -webkit-backdrop-filter: blur(12px);
        color: #334155;
        font-family: var(--font-ui, "Plus Jakarta Sans", sans-serif);
        font-size: 0.8rem;
        font-weight: 700;
        cursor: pointer;
        box-shadow: 0 8px 22px -10px rgba(10, 15, 28, 0.22);
        transition: all 200ms cubic-bezier(0.22, 1, 0.36, 1);
      }
      .apv-wake-pill:hover { transform: translateY(-2px); border-color: #1E40AF; }
      .apv-wake-pill.is-on {
        border-color: #10B981;
        background: #ECFDF5;
        color: #047857;
        box-shadow: 0 10px 26px -10px rgba(5, 150, 105, 0.42);
      }
      .apv-wake-dot {
        width: 8px;
        height: 8px;
        border-radius: 50%;
        background: #94A3B8;
      }
      .apv-wake-pill.is-on .apv-wake-dot {
        background: #059669;
        animation: apvWakePulse 1.5s ease-in-out infinite;
      }
      @keyframes apvWakePulse {
        0%, 100% { transform: scale(1); opacity: 1; }
        50% { transform: scale(1.35); opacity: 0.55; }
      }
      @media (max-width: 640px) {
        .apv-wake-pill { left: 12px; bottom: 12px; height: 38px; padding: 0 12px; font-size: 0.76rem; }
      }
    `;
    document.head.appendChild(s);
  }

  const pillBtn = document.createElement("button");
  pillBtn.type = "button";
  pillBtn.id = "apvHeySaathiToggle";
  pillBtn.className = "apv-wake-pill";
  pillBtn.setAttribute("aria-pressed", String(wakeEnabled));
  pillBtn.innerHTML = `<span class="apv-wake-dot" aria-hidden="true"></span><span id="apvWakeLabel"></span>`;
  document.body.appendChild(pillBtn);
  const labelEl = pillBtn.querySelector("#apvWakeLabel");

  function renderPill() {
    pillBtn.classList.toggle("is-on", wakeEnabled);
    pillBtn.setAttribute("aria-pressed", String(wakeEnabled));
    if (!SpeechRec) {
      labelEl.textContent = "Hey Saathi: Unsupported";
      pillBtn.disabled = true;
      return;
    }
    if (wakeEnabled && pausedByCompanion) {
      labelEl.textContent = "Hey Saathi: Active";
    } else {
      labelEl.textContent = wakeEnabled ? "Hey Saathi: ON" : "Hey Saathi: OFF";
    }
  }

  function normalizeText(raw) {
    return String(raw || "")
      .toLowerCase()
      .replace(/[.,!?;:'"()\-।]+/g, " ")
      .replace(/\s+/g, " ")
      .trim();
  }

  function matchesWakeWord(rawTranscript) {
    const norm = normalizeText(rawTranscript);
    if (!norm) return false;
    if (WAKE_PHRASES.some((p) => norm.includes(p))) return true;
    return WAKE_REGEX.test(norm);
  }

  function clearRestartTimer() {
    if (restartTimer) {
      clearTimeout(restartTimer);
      restartTimer = null;
    }
  }

  function stopRecognition() {
    clearRestartTimer();
    if (!recognition) return;
    try {
      recognition.onend = null;
      recognition.onresult = null;
      recognition.onerror = null;
      recognition.abort();
    } catch (_) {}
    recognition = null;
    isRecognizing = false;
  }

  function triggerWake() {
    const now = Date.now();
    if (now - lastTriggerAt < TRIGGER_COOLDOWN_MS) return;
    lastTriggerAt = now;

    // STRICT MIC HANDOFF: stop wake listener completely BEFORE launching talk.js!
    pausedByCompanion = true;
    stopRecognition();
    renderPill();

    const onTalkPage = window.location.pathname.indexOf("/elderly/talk") === 0;
    if (onTalkPage && typeof window.__apnatvaStartTalkSession === "function") {
      setTimeout(() => {
        window.__apnatvaStartTalkSession();
      }, 120);
    } else {
      window.location.href = "/elderly/talk?auto_start=1";
    }
  }

  function scheduleRestart() {
    clearRestartTimer();
    if (!wakeEnabled || pausedByCompanion || window.__apnatvaCompanionActive || document.hidden) return;
    restartTimer = setTimeout(() => {
      restartTimer = null;
      startRecognition();
    }, RESTART_DELAY_MS);
  }

  function startRecognition() {
    if (!SpeechRec || !wakeEnabled || pausedByCompanion || window.__apnatvaCompanionActive || document.hidden) {
      return;
    }
    if (isRecognizing) return;

    try {
      const rec = new SpeechRec();
      rec.continuous = true;
      rec.interimResults = true;
      rec.lang = "en-IN";
      rec.maxAlternatives = 2;

      rec.onstart = () => {
        isRecognizing = true;
      };
      rec.onresult = (event) => {
        if (!wakeEnabled || pausedByCompanion || window.__apnatvaCompanionActive) return;
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const res = event.results[i];
          for (let j = 0; j < res.length; j += 1) {
            const text = res[j].transcript || "";
            if (matchesWakeWord(text)) {
              triggerWake();
              return;
            }
          }
        }
      };
      rec.onerror = (evt) => {
        if (evt && (evt.error === "not-allowed" || evt.error === "service-not-allowed")) {
          wakeEnabled = false;
          try { localStorage.setItem(STORAGE_KEY, "0"); } catch (_) {}
          stopRecognition();
          renderPill();
        }
      };
      rec.onend = () => {
        isRecognizing = false;
        recognition = null;
        scheduleRestart();
      };

      recognition = rec;
      rec.start();
    } catch (_) {
      isRecognizing = false;
      recognition = null;
      scheduleRestart();
    }
  }

  function pauseForCompanion() {
    pausedByCompanion = true;
    stopRecognition();
    renderPill();
  }

  function resumeFromCompanion() {
    pausedByCompanion = false;
    renderPill();
    if (wakeEnabled) {
      scheduleRestart();
    }
  }

  pillBtn.addEventListener("click", () => {
    if (!SpeechRec) return;
    wakeEnabled = !wakeEnabled;
    try { localStorage.setItem(STORAGE_KEY, wakeEnabled ? "1" : "0"); } catch (_) {}
    if (wakeEnabled) {
      pausedByCompanion = Boolean(window.__apnatvaCompanionActive);
      if (!pausedByCompanion) startRecognition();
    } else {
      stopRecognition();
    }
    renderPill();
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) stopRecognition();
    else if (wakeEnabled && !pausedByCompanion && !window.__apnatvaCompanionActive) scheduleRestart();
  });
  window.addEventListener("beforeunload", stopRecognition);

  // Public handoff API for talk.js
  window.APNATVA_WakeControl = {
    pause: pauseForCompanion,
    resume: resumeFromCompanion,
    isEnabled: () => wakeEnabled,
    matchesWakeWord,
  };

  renderPill();
  if (wakeEnabled && !window.__apnatvaCompanionActive) {
    // Wait briefly so /elderly/talk?auto_start=1 can claim the mic first without collision
    const params = new URLSearchParams(window.location.search);
    if (params.get("auto_start") === "1" && window.location.pathname.indexOf("/elderly/talk") === 0) {
      pausedByCompanion = true;
      renderPill();
    } else {
      setTimeout(startRecognition, 350);
    }
  }
})();
