/**
 * APNATVA — Ultra-Premium Continuous Floating Orb "Ask SAATHI" (Caregiver Side)
 *
 * - Floating 68px WebGL2 <SignalOrb /> in bottom-right corner with "Ask SAATHI" pill
 * - Dynamic FLIP spring animation: glides smoothly upward from the EXACT dock position
 *   to center stage on open, and smoothly glides back on close (60fps GPU transform)
 * - Explicit language lock pill [English | हिंदी | Hinglish] persisted in localStorage
 *   so Hindi/Hinglish NEVER silently flips back to English
 * - True continuous hands-free loop: auto-listens on open -> 1.4s pause auto-sends ->
 *   sentence-chunked non-freezing TTS -> 650ms echo cooldown -> auto-listens again
 * - Gentle 8s idle guard prevents running forever in an empty room
 * - ZERO edits to elderly talk.js, saathi_api.py, SOS, or caregiver.js
 */
(function () {
  "use strict";

  const root = document.getElementById("cgVoiceRoot");
  if (!root) return;

  const LANG_STORAGE_KEY = "apnatva_cg_voice_lang";
  const SPEECH_RMS_THRESHOLD = 0.032;
  const CONTINUOUS_SPEECH_MS = 220;
  const END_SILENCE_MS = 1400;
  const IDLE_LISTEN_TIMEOUT_MS = 8000;
  const ECHO_COOLDOWN_MS = 650;
  const MIN_AUDIO_BYTES = 1500;
  const TTS_DELAY_MS = 100;
  const DEVA_RE = /[\u0900-\u097F]/;

  const ORB_PALETTES = {
    idle: { color: "#2852f5", highlight: "#7ec9ff" },
    listening: { color: "#1d4ed8", highlight: "#7dd3fc" },
    thinking: { color: "#3730a3", highlight: "#93c5fd" },
    speaking: { color: "#059669", highlight: "#6ee7b7" },
  };

  const COPY = {
    hinglish: {
      listen: "Listening…",
      listenCaption: "Boliye, main sun raha hoon…",
      think: "Thinking…",
      thinkCaption: "Samajh raha hoon…",
      speak: "Speaking…",
      paused: "Paused — tap orb to speak",
      pausedCaption: "Dobara baat karne ke liye orb tap karein.",
      placeholder: "Ya type karein: Add Dolo 650 at 9 PM…",
      hint: "Continuous hands-free mode · Esc to close",
      micErr: "Mic permission allow karein, ya neeche type karein.",
      retryCaption: "Saaf sunai nahi diya — phir se boliye.",
    },
    hindi: {
      listen: "सुन रहा हूँ…",
      listenCaption: "आप बोलिए, मैं सुन रहा हूँ…",
      think: "सोच रहा हूँ…",
      thinkCaption: "बस एक पल…",
      speak: "बोल रहा हूँ…",
      paused: "रुका हुआ — बोलने के लिए टैप करें",
      pausedCaption: "दोबारा बात करने के लिए ऑर्ब टैप करें।",
      placeholder: "या लिखें: रात 9 बजे Dolo 650 जोड़ें…",
      hint: "लगातार हैंड्स-फ़्री मोड · बंद करने के लिए Esc दबाएं",
      micErr: "माइक की अनुमति दें, या नीचे लिखें।",
      retryCaption: "साफ़ सुनाई नहीं दिया — कृपया फिर बोलें।",
    },
    english: {
      listen: "Listening…",
      listenCaption: "Go ahead, I’m listening…",
      think: "Thinking…",
      thinkCaption: "Working on it…",
      speak: "Speaking…",
      paused: "Paused — tap orb to speak",
      pausedCaption: "Tap the orb whenever you’re ready to talk.",
      placeholder: "Or type: Add Dolo 650 at 9 PM…",
      hint: "Continuous hands-free mode · Esc to close",
      micErr: "Please allow microphone access, or type below.",
      retryCaption: "Didn’t catch that — please try again.",
    },
  };

  function getSavedLang() {
    try {
      const v = localStorage.getItem(LANG_STORAGE_KEY);
      if (v && COPY[v]) return v;
    } catch (_) {}
    return "hinglish";
  }

  const STYLE_ID = "cgvPremiumOrbStyle";
  if (!document.getElementById(STYLE_ID)) {
    const style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = `
      .cgv-dock {
        position: fixed;
        right: 26px;
        bottom: 24px;
        z-index: 940;
        display: flex;
        flex-direction: column;
        align-items: center;
        gap: 7px;
        border: none;
        background: transparent;
        padding: 0;
        cursor: pointer;
        -webkit-tap-highlight-color: transparent;
        transition: transform 340ms cubic-bezier(0.16, 1, 0.3, 1), opacity 220ms ease;
      }
      .cgv-dock:hover { transform: translateY(-4px) scale(1.06); }
      .cgv-dock:active { transform: translateY(-1px) scale(0.97); }
      .cgv-dock.is-hidden {
        opacity: 0;
        transform: scale(0.7);
        pointer-events: none;
      }
      .cgv-dock-orb-wrap {
        position: relative;
        width: 68px;
        height: 68px;
        border-radius: 50%;
        display: flex;
        align-items: center;
        justify-content: center;
        box-shadow:
          0 16px 36px -10px rgba(30, 64, 175, 0.52),
          0 2px 10px rgba(15, 23, 42, 0.14),
          0 0 0 1px rgba(255, 255, 255, 0.8);
        background: rgba(255, 255, 255, 0.25);
        transition: box-shadow 260ms ease;
      }
      .cgv-dock:hover .cgv-dock-orb-wrap {
        box-shadow:
          0 20px 42px -10px rgba(30, 64, 175, 0.65),
          0 0 30px rgba(126, 201, 255, 0.55),
          0 0 0 1px rgba(255, 255, 255, 0.95);
      }
      .cgv-dock-orb { width: 66px !important; height: 66px !important; border-radius: 50%; pointer-events: none; }
      .cgv-dock-label {
        font-family: var(--font-ui, "Plus Jakarta Sans", sans-serif);
        font-size: 0.74rem;
        font-weight: 700;
        letter-spacing: -0.01em;
        color: #0A0F1C;
        background: rgba(255, 255, 255, 0.95);
        backdrop-filter: blur(10px);
        -webkit-backdrop-filter: blur(10px);
        border: 1px solid rgba(15, 23, 42, 0.09);
        padding: 4px 12px;
        border-radius: 999px;
        box-shadow: 0 6px 16px -8px rgba(10, 15, 28, 0.24);
        white-space: nowrap;
      }

      /* Smooth Frosted Overlay */
      .cgv-overlay {
        position: fixed;
        inset: 0;
        z-index: 980;
        display: flex;
        align-items: center;
        justify-content: center;
        padding: 20px;
        background: rgba(10, 15, 28, 0.30);
        backdrop-filter: blur(16px) saturate(150%);
        -webkit-backdrop-filter: blur(16px) saturate(150%);
        opacity: 0;
        pointer-events: none;
        transition: opacity 380ms cubic-bezier(0.16, 1, 0.3, 1);
      }
      .cgv-overlay.is-open {
        opacity: 1;
        pointer-events: auto;
      }
      .cgv-stage {
        position: relative;
        width: min(448px, 100%);
        border-radius: 32px;
        padding: 28px 28px 22px;
        background: linear-gradient(180deg, rgba(255, 255, 255, 0.96) 0%, rgba(248, 250, 252, 0.94) 100%);
        backdrop-filter: blur(28px) saturate(170%);
        -webkit-backdrop-filter: blur(28px) saturate(170%);
        border: 1px solid rgba(255, 255, 255, 0.9);
        box-shadow:
          0 48px 100px -28px rgba(10, 15, 28, 0.42),
          0 10px 30px -12px rgba(30, 64, 175, 0.2),
          inset 0 1px 0 rgba(255, 255, 255, 1);
        display: flex;
        flex-direction: column;
        align-items: center;
        text-align: center;
        gap: 13px;
        transform-origin: center center;
        will-change: transform, opacity;
      }
      .cgv-close {
        position: absolute;
        top: 16px;
        right: 16px;
        width: 34px;
        height: 34px;
        border-radius: 999px;
        border: 1px solid rgba(15, 23, 42, 0.08);
        background: rgba(248, 250, 252, 0.95);
        color: #475569;
        font-size: 1.2rem;
        line-height: 1;
        cursor: pointer;
        display: inline-flex;
        align-items: center;
        justify-content: center;
        transition: background 200ms ease, color 200ms ease, transform 220ms ease;
      }
      .cgv-close:hover { background: #0A0F1C; color: #FFFFFF; transform: rotate(90deg); }
      .cgv-eyebrow {
        font-size: 0.72rem;
        font-weight: 800;
        letter-spacing: 0.1em;
        text-transform: uppercase;
        color: #1E40AF;
      }
      .cgv-elder-tag { margin-top: -9px; font-size: 0.84rem; font-weight: 600; color: #475569; }

      /* Language Lock Pill */
      .cgv-lang-pill {
        display: inline-flex;
        align-items: center;
        padding: 3px;
        border-radius: 999px;
        background: #F1F5F9;
        border: 1px solid #E2E8F0;
        gap: 2px;
      }
      .cgv-lang-btn {
        border: none;
        background: transparent;
        padding: 4px 12px;
        border-radius: 999px;
        font-family: inherit;
        font-size: 0.74rem;
        font-weight: 600;
        color: #475569;
        cursor: pointer;
        transition: all 180ms ease;
      }
      .cgv-lang-btn.is-active {
        background: #FFFFFF;
        color: #1E40AF;
        font-weight: 700;
        box-shadow: 0 2px 6px rgba(15, 23, 42, 0.08);
      }

      /* Floating Hero Orb + Soft Ambient Halo */
      .cgv-stage-orb-wrap {
        position: relative;
        width: 186px;
        height: 186px;
        margin: 4px 0 2px;
        display: flex;
        align-items: center;
        justify-content: center;
        animation: cgvFloat 4.2s ease-in-out infinite;
      }
      .cgv-stage-orb-wrap::before {
        content: "";
        position: absolute;
        inset: -8px;
        border-radius: 50%;
        background: radial-gradient(circle, rgba(40, 82, 245, 0.14) 0%, rgba(126, 201, 255, 0.04) 55%, transparent 72%);
        pointer-events: none;
        transition: background 320ms ease;
      }
      .cgv-stage-orb-wrap.is-speaking::before {
        background: radial-gradient(circle, rgba(5, 150, 105, 0.18) 0%, rgba(110, 231, 183, 0.06) 55%, transparent 72%);
      }
      @keyframes cgvFloat {
        0%, 100% { transform: translateY(0); }
        50% { transform: translateY(-8px); }
      }
      .cgv-stage-orb {
        position: relative;
        z-index: 1;
        width: 174px !important;
        height: 174px !important;
        border: none;
        background: transparent;
        padding: 0;
        cursor: pointer;
        border-radius: 50%;
      }
      .cgv-state-pill {
        display: inline-flex;
        align-items: center;
        gap: 7px;
        font-size: 0.78rem;
        font-weight: 700;
        padding: 5px 14px;
        border-radius: 999px;
        background: #EFF6FF;
        color: #1E40AF;
        border: 1px solid #BFDBFE;
        transition: all 220ms ease;
      }
      .cgv-state-pill.is-listening { background: #FFF1F2; color: #BE123C; border-color: #FECDD3; }
      .cgv-state-pill.is-thinking { background: #EEF2FF; color: #3730A3; border-color: #C7D2FE; }
      .cgv-state-pill.is-speaking { background: #ECFDF5; color: #047857; border-color: #A7F3D0; }
      .cgv-state-dot {
        width: 7px;
        height: 7px;
        border-radius: 50%;
        background: currentColor;
        animation: cgvPulse 1.3s ease-in-out infinite;
      }
      @keyframes cgvPulse {
        0%, 100% { opacity: 1; transform: scale(1); }
        50% { opacity: 0.42; transform: scale(0.8); }
      }
      .cgv-caption {
        margin: 0;
        min-height: 46px;
        max-width: 368px;
        font-size: 1.02rem;
        font-weight: 600;
        line-height: 1.48;
        color: #0A0F1C;
        letter-spacing: -0.015em;
      }
      .cgv-heard { margin: -6px 0 0; font-size: 0.8rem; color: #64748B; font-style: italic; max-width: 348px; }
      .cgv-action-pill {
        font-size: 0.78rem;
        font-weight: 700;
        color: #047857;
        background: #ECFDF5;
        border: 1px solid #A7F3D0;
        border-radius: 999px;
        padding: 5px 13px;
      }
      .cgv-type-form {
        width: 100%;
        display: flex;
        align-items: center;
        gap: 7px;
        margin-top: 4px;
        padding: 5px 5px 5px 14px;
        border-radius: 999px;
        background: #F8FAFC;
        border: 1px solid #E2E8F0;
      }
      .cgv-type-form:focus-within { border-color: #1E40AF; box-shadow: 0 0 0 3px rgba(30, 64, 175, 0.12); }
      .cgv-input {
        flex: 1; min-width: 0; border: none; background: transparent;
        font-family: inherit; font-size: 0.84rem; color: #0A0F1C; outline: none;
      }
      .cgv-send-btn {
        height: 32px; padding: 0 14px; border: none; border-radius: 999px;
        background: #0A0F1C; color: #FFFFFF; font-family: inherit; font-size: 0.76rem; font-weight: 700; cursor: pointer;
      }
      .cgv-send-btn:hover { background: #1E40AF; }
      .cgv-hint { margin: -5px 0 0; font-size: 0.71rem; color: #94A3B8; }

      @media (max-width: 640px) {
        .cgv-dock { right: 16px; bottom: 16px; }
        .cgv-dock-orb-wrap { width: 58px; height: 58px; }
        .cgv-dock-orb { width: 56px !important; height: 56px !important; }
        .cgv-stage { padding: 24px 20px 18px; }
        .cgv-stage-orb-wrap { width: 156px; height: 156px; }
        .cgv-stage-orb { width: 148px !important; height: 148px !important; }
      }
    `;
    document.head.appendChild(style);
  }

  root.innerHTML = `
    <button type="button" id="cgvDockBtn" class="cgv-dock" aria-label="Ask SAATHI voice assistant">
      <span class="cgv-dock-orb-wrap">
        <span id="cgvDockOrb" class="signal-orb cgv-dock-orb" aria-hidden="true">
          <span aria-hidden="true" class="signal-orb__glow" style="box-shadow: 0 -4cqw 18cqw 2cqw var(--so-high), 0 4cqw 22cqw 3cqw var(--so-low);"></span>
          <canvas aria-hidden="true" class="signal-orb__surface"></canvas>
        </span>
      </span>
      <span class="cgv-dock-label">Ask SAATHI</span>
    </button>

    <div id="cgvOverlay" class="cgv-overlay" hidden aria-hidden="true">
      <div id="cgvStageCard" class="cgv-stage" role="dialog" aria-modal="true" aria-labelledby="cgvHeading">
        <button type="button" id="cgvCloseBtn" class="cgv-close" aria-label="Close Ask SAATHI">×</button>
        <div id="cgvHeading" class="cgv-eyebrow">Ask SAATHI</div>
        <div id="cgvElderLabel" class="cgv-elder-tag">For active elder</div>

        <div class="cgv-lang-pill" role="group" aria-label="Caregiver voice language">
          <button type="button" class="cgv-lang-btn" data-cgv-lang="english">English</button>
          <button type="button" class="cgv-lang-btn" data-cgv-lang="hindi">हिंदी</button>
          <button type="button" class="cgv-lang-btn" data-cgv-lang="hinglish">Hinglish</button>
        </div>

        <div id="cgvOrbWrap" class="cgv-stage-orb-wrap">
          <button type="button" id="cgvStageOrb" class="signal-orb cgv-stage-orb" aria-label="Tap to speak or interrupt">
            <span aria-hidden="true" class="signal-orb__glow" style="box-shadow: 0 -4cqw 18cqw 2cqw var(--so-high), 0 4cqw 22cqw 3cqw var(--so-low);"></span>
            <canvas aria-hidden="true" class="signal-orb__surface"></canvas>
          </button>
        </div>

        <div id="cgvStatePill" class="cgv-state-pill">
          <span class="cgv-state-dot" aria-hidden="true"></span>
          <span id="cgvStateText">Listening…</span>
        </div>

        <p id="cgvCaption" class="cgv-caption" aria-live="polite">Boliye, main sun raha hoon…</p>
        <p id="cgvHeard" class="cgv-heard" hidden></p>
        <div id="cgvAction" class="cgv-action-pill" hidden></div>

        <form id="cgvForm" class="cgv-type-form" autocomplete="off">
          <input id="cgvInput" class="cgv-input" type="text" placeholder="Ya type karein: Add Dolo 650 at 9 PM…" />
          <button type="submit" class="cgv-send-btn">Ask</button>
        </form>
        <p id="cgvHint" class="cgv-hint">Continuous hands-free mode · Esc to close</p>
      </div>
    </div>
  `;

  const dockBtn = document.getElementById("cgvDockBtn");
  const dockOrbEl = document.getElementById("cgvDockOrb");
  const overlay = document.getElementById("cgvOverlay");
  const stageCard = document.getElementById("cgvStageCard");
  const orbWrap = document.getElementById("cgvOrbWrap");
  const closeBtn = document.getElementById("cgvCloseBtn");
  const elderLabel = document.getElementById("cgvElderLabel");
  const stageOrbEl = document.getElementById("cgvStageOrb");
  const statePill = document.getElementById("cgvStatePill");
  const stateText = document.getElementById("cgvStateText");
  const captionEl = document.getElementById("cgvCaption");
  const heardEl = document.getElementById("cgvHeard");
  const actionEl = document.getElementById("cgvAction");
  const form = document.getElementById("cgvForm");
  const inputEl = document.getElementById("cgvInput");
  const hintEl = document.getElementById("cgvHint");
  const langButtons = root.querySelectorAll("[data-cgv-lang]");

  const dockOrb =
    dockOrbEl && typeof window.createSignalOrb === "function"
      ? window.createSignalOrb(dockOrbEl, { state: "idle", color: "#2852f5", highlight: "#7ec9ff", speed: 0.9, intensity: 1, followPointer: true })
      : null;
  const stageOrb =
    stageOrbEl && typeof window.createSignalOrb === "function"
      ? window.createSignalOrb(stageOrbEl, { state: "idle", color: "#2852f5", highlight: "#7ec9ff", speed: 1, intensity: 1.05, sensitivity: 1.2, followPointer: true })
      : null;

  let currentLang = getSavedLang();
  let isOpen = false;
  let orbState = "idle";
  let micStream = null;
  let audioCtx = null;
  let analyser = null;
  let mediaRecorder = null;
  let chunks = [];
  let rafId = null;
  let hasSpoken = false;
  let listenOpenedAt = 0;
  let speechStartAt = 0;
  let lastSpeechAt = 0;
  let ignoreStop = false;
  let turnToken = 0;
  let cooldownTimer = null;
  let ttsTimer = null;
  let ttsSafety = null;
  let history = [];

  function c() { return COPY[currentLang] || COPY.hinglish; }

  function applyLangUI() {
    langButtons.forEach((btn) => {
      const active = btn.dataset.cgvLang === currentLang;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    inputEl.placeholder = c().placeholder;
    hintEl.textContent = c().hint;
  }

  function syncActiveElderLabel() {
    const heading = document.getElementById("activeElderHeading");
    const name = heading ? heading.textContent.trim() : "";
    elderLabel.textContent = name && name !== "Loading…" ? `For ${name}` : "For active elder";
  }

  function setVisualState(next, pillLabel, caption) {
    orbState = next;
    statePill.className = "cgv-state-pill" + (next !== "idle" ? ` is-${next}` : "");
    stateText.textContent = pillLabel;
    orbWrap.classList.toggle("is-speaking", next === "speaking");
    if (caption !== undefined && caption !== null) captionEl.textContent = caption;

    if (stageOrb) {
      const pal = ORB_PALETTES[next] || ORB_PALETTES.idle;
      stageOrb.setState(next);
      stageOrb.setColors(pal.color, pal.highlight);
      if (next !== "listening") stageOrb.setLevel(null);
    }
  }

  function clearTimers() {
    if (cooldownTimer) { clearTimeout(cooldownTimer); cooldownTimer = null; }
    if (ttsTimer) { clearTimeout(ttsTimer); ttsTimer = null; }
    if (ttsSafety) { clearTimeout(ttsSafety); ttsSafety = null; }
  }

  function stopVad() {
    if (rafId !== null) { cancelAnimationFrame(rafId); rafId = null; }
  }

  function stopTts() {
    if (ttsTimer) { clearTimeout(ttsTimer); ttsTimer = null; }
    if (ttsSafety) { clearTimeout(ttsSafety); ttsSafety = null; }
    try { window.__caregiverVoiceUtterance = null; } catch (_) {}
    if ("speechSynthesis" in window) {
      try { window.speechSynthesis.cancel(); } catch (_) {}
    }
  }

  function releaseAudio() {
    stopVad();
    if (mediaRecorder && mediaRecorder.state === "recording") {
      ignoreStop = true;
      try { mediaRecorder.stop(); } catch (_) {}
    }
    mediaRecorder = null;
    chunks = [];
    if (micStream) {
      try { micStream.getTracks().forEach((t) => t.stop()); } catch (_) {}
      micStream = null;
    }
    if (audioCtx) {
      audioCtx.close().catch(() => {});
      audioCtx = null;
      analyser = null;
    }
  }

  function splitChunks(text, maxLen = 140) {
    const clean = String(text || "").replace(/\s+/g, " ").trim();
    if (!clean) return [];
    if (clean.length <= maxLen) return [clean];
    const parts = clean.match(/[^.।?!]+[.।?!]+|[^.।?!]+$/g) || [clean];
    const out = [];
    let buf = "";
    for (const raw of parts) {
      const s = raw.trim();
      if (!s) continue;
      if (!buf) buf = s;
      else if ((buf + " " + s).length <= maxLen) buf += " " + s;
      else { out.push(buf); buf = s; }
    }
    if (buf) out.push(buf);
    return out;
  }

  function pickVoice(targetLang) {
    if (!("speechSynthesis" in window)) return null;
    const voices = window.speechSynthesis.getVoices() || [];
    const target = targetLang.toLowerCase();
    const prefix = target.split("-")[0];
    return (
      voices.find((v) => v.localService && v.lang && v.lang.toLowerCase() === target) ||
      voices.find((v) => v.lang && v.lang.toLowerCase() === target) ||
      voices.find((v) => v.localService && v.lang && v.lang.toLowerCase().startsWith(prefix)) ||
      voices.find((v) => v.lang && v.lang.toLowerCase().startsWith(prefix)) ||
      null
    );
  }

  function scheduleNextTurn(token) {
    if (cooldownTimer) clearTimeout(cooldownTimer);
    cooldownTimer = setTimeout(() => {
      cooldownTimer = null;
      if (isOpen && token === turnToken) {
        startListening();
      }
    }, ECHO_COOLDOWN_MS);
  }

  function speak(text, replyLangCode, token) {
    const clean = String(text || "").trim();
    if (!clean || !("speechSynthesis" in window) || !("SpeechSynthesisUtterance" in window)) {
      scheduleNextTurn(token);
      return;
    }
    stopTts();
    setVisualState("speaking", c().speak, clean);

    const code = String(replyLangCode || currentLang).toLowerCase();
    const isEnglish = (code === "en" || code === "english") && !DEVA_RE.test(clean);
    const targetLang = isEnglish ? "en-IN" : "hi-IN";
    const chosenVoice = pickVoice(targetLang);
    const list = splitChunks(clean, 140);

    const playIdx = (idx, skipVoice = false) => {
      if (!isOpen || token !== turnToken) return;
      if (idx >= list.length) {
        try { window.__caregiverVoiceUtterance = null; } catch (_) {}
        scheduleNextTurn(token); // Continuous hands-free reopen after reply completes!
        return;
      }
      const chunk = list[idx];
      let done = false;
      const startedAt = Date.now();
      const advance = () => {
        if (done || token !== turnToken || !isOpen) return;
        done = true;
        if (ttsSafety) { clearTimeout(ttsSafety); ttsSafety = null; }
        try { window.__caregiverVoiceUtterance = null; } catch (_) {}
        ttsTimer = setTimeout(() => { ttsTimer = null; playIdx(idx + 1, false); }, 60);
      };

      const u = new SpeechSynthesisUtterance(chunk);
      u.lang = targetLang;
      if (!skipVoice && chosenVoice) u.voice = chosenVoice;
      u.onend = advance;
      u.onerror = () => {
        if (done || token !== turnToken || !isOpen) return;
        if (!skipVoice && chosenVoice && Date.now() - startedAt < 500) {
          done = true;
          if (ttsSafety) { clearTimeout(ttsSafety); ttsSafety = null; }
          try { window.speechSynthesis.cancel(); } catch (_) {}
          ttsTimer = setTimeout(() => { ttsTimer = null; playIdx(idx, true); }, 90);
          return;
        }
        advance();
      };
      window.__caregiverVoiceUtterance = u;
      ttsSafety = setTimeout(() => {
        try { window.speechSynthesis.cancel(); } catch (_) {}
        advance();
      }, Math.max(12000, chunk.length * 165));
      try { window.speechSynthesis.speak(u); } catch (_) { advance(); }
    };

    ttsTimer = setTimeout(() => { ttsTimer = null; playIdx(0, false); }, TTS_DELAY_MS);
  }

  async function sendCommand(message, detectedLanguage, token) {
    const clean = String(message || "").trim();
    if (!clean) { scheduleNextTurn(token); return; }
    heardEl.textContent = `“${clean}”`;
    heardEl.hidden = false;
    actionEl.hidden = true;
    setVisualState("thinking", c().think, c().thinkCaption);

    try {
      const res = await fetch("/api/caregiver/voice", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: clean,
          language: currentLang, // Strict language lock!
          detected_language: detectedLanguage || null,
          history: history.slice(-6),
        }),
      });
      const data = await res.json();
      if (token !== turnToken || !isOpen) return;

      if (!res.ok || !data.ok) {
        setVisualState("idle", c().paused, data.error || c().retryCaption);
        return;
      }

      if (data.elder_name) elderLabel.textContent = `For ${data.elder_name}`;
      history.push({ role: "user", content: clean });
      history.push({ role: "assistant", content: data.reply || "Done." });
      if (history.length > 6) history = history.slice(-6);

      if (data.action_executed && data.action_executed.label) {
        actionEl.textContent = `✓ ${data.action_executed.label}`;
        actionEl.hidden = false;
      }
      if (data.mutated || data.refresh_dashboard) {
        document.getElementById("refreshBtn")?.click();
      }

      speak(data.reply || "Done.", data.reply_language || currentLang, token);
    } catch (_) {
      if (token === turnToken && isOpen) {
        setVisualState("idle", c().paused, c().retryCaption);
      }
    }
  }

  function startVadLoop(token) {
    stopVad();
    if (!analyser) return;
    const buffer = new Float32Array(analyser.fftSize);

    const tick = () => {
      if (!isOpen || token !== turnToken || orbState !== "listening") {
        stopVad();
        return;
      }
      analyser.getFloatTimeDomainData(buffer);
      let sum = 0;
      for (let i = 0; i < buffer.length; i += 1) sum += buffer[i] * buffer[i];
      const rms = Math.sqrt(sum / buffer.length);
      const now = Date.now();
      const active = rms >= SPEECH_RMS_THRESHOLD;

      if (stageOrb) {
        stageOrb.setLevel(active ? Math.min(1, 0.25 + (rms - SPEECH_RMS_THRESHOLD) * 9) : 0.08);
      }

      if (active) {
        if (!hasSpoken) {
          if (speechStartAt === 0) speechStartAt = now;
          if (now - speechStartAt >= CONTINUOUS_SPEECH_MS) {
            hasSpoken = true;
            lastSpeechAt = now;
          }
        } else {
          lastSpeechAt = now;
        }
      } else if (!hasSpoken) {
        speechStartAt = 0;
        if (now - listenOpenedAt >= IDLE_LISTEN_TIMEOUT_MS) {
          // Gentle pause after 8s of quiet so it never loops endlessly in an empty room
          releaseAudio();
          setVisualState("idle", c().paused, c().pausedCaption);
          return;
        }
      } else if (now - lastSpeechAt >= END_SILENCE_MS) {
        stopVad();
        if (mediaRecorder && mediaRecorder.state === "recording") {
          try { mediaRecorder.stop(); } catch (_) {}
        }
        return;
      }

      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
  }

  async function startListening() {
    if (!isOpen) return;
    clearTimers();
    stopTts();
    releaseAudio();
    const myToken = ++turnToken;

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
      setVisualState("idle", c().paused, c().micErr);
      return;
    }

    setVisualState("listening", c().listen, c().listenCaption);
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
    } catch (_) {
      if (myToken === turnToken && isOpen) {
        setVisualState("idle", c().paused, c().micErr);
      }
      return;
    }
    if (myToken !== turnToken || !isOpen) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }

    micStream = stream;
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    audioCtx = new AudioCtx();
    const source = audioCtx.createMediaStreamSource(stream);
    analyser = audioCtx.createAnalyser();
    analyser.fftSize = 1024;
    analyser.smoothingTimeConstant = 0.25;
    source.connect(analyser);

    chunks = [];
    hasSpoken = false;
    listenOpenedAt = Date.now();
    speechStartAt = 0;
    lastSpeechAt = Date.now();
    ignoreStop = false;

    const mimeType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
      ? "audio/webm;codecs=opus"
      : MediaRecorder.isTypeSupported("audio/webm")
      ? "audio/webm"
      : "";
    const rec = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
    mediaRecorder = rec;

    rec.ondataavailable = (e) => { if (e.data && e.data.size > 0) chunks.push(e.data); };
    rec.onstop = async () => {
      const localChunks = chunks.slice();
      const recType = rec.mimeType || "audio/webm";
      releaseAudio();
      if (ignoreStop || myToken !== turnToken || !isOpen) return;

      const blob = new Blob(localChunks, { type: recType });
      if (blob.size < MIN_AUDIO_BYTES) {
        scheduleNextTurn(myToken);
        return;
      }

      setVisualState("thinking", c().think, c().thinkCaption);
      const fd = new FormData();
      fd.append("audio", blob, "caregiver_turn.webm");
      fd.append("language", currentLang); // Pass locked language to Whisper!
      try {
        const res = await fetch("/api/caregiver/voice/transcribe", { method: "POST", body: fd });
        const tr = await res.json();
        if (myToken !== turnToken || !isOpen) return;
        if (!res.ok || !tr.ok || !tr.text) {
          scheduleNextTurn(myToken);
          return;
        }
        await sendCommand(tr.text, tr.detected_language, myToken);
      } catch (_) {
        if (myToken === turnToken && isOpen) scheduleNextTurn(myToken);
      }
    };

    try {
      rec.start();
      startVadLoop(myToken);
    } catch (_) {
      releaseAudio();
      setVisualState("idle", c().paused, c().retryCaption);
    }
  }

  function getFlipOffset() {
    const dockRect = dockBtn.getBoundingClientRect();
    const dx = dockRect.left + dockRect.width / 2 - window.innerWidth / 2;
    const dy = dockRect.top + dockRect.height / 2 - window.innerHeight / 2;
    return { dx, dy };
  }

  function openAssistant() {
    if (isOpen) return;
    isOpen = true;
    syncActiveElderLabel();
    applyLangUI();
    heardEl.hidden = true;
    actionEl.hidden = true;

    const { dx, dy } = getFlipOffset();
    stageCard.style.transition = "none";
    stageCard.style.opacity = "0";
    stageCard.style.transform = `translate3d(${dx}px, ${dy}px, 0) scale(0.26)`;
    overlay.hidden = false;
    overlay.setAttribute("aria-hidden", "false");
    dockBtn.classList.add("is-hidden");

    // Force layout once so the spring-upward FLIP transition runs buttery smooth
    void stageCard.offsetWidth;

    requestAnimationFrame(() => {
      overlay.classList.add("is-open");
      stageCard.style.transition =
        "transform 560ms cubic-bezier(0.16, 1, 0.3, 1), opacity 320ms cubic-bezier(0.16, 1, 0.3, 1)";
      stageCard.style.opacity = "1";
      stageCard.style.transform = "translate3d(0, 0, 0) scale(1)";
      // Auto-start continuous listening smoothly right as the orb lifts into place
      setTimeout(() => {
        if (isOpen) startListening();
      }, 180);
    });
  }

  function closeAssistant() {
    if (!isOpen) return;
    isOpen = false;
    turnToken += 1;
    clearTimers();
    stopTts();
    releaseAudio();

    const { dx, dy } = getFlipOffset();
    stageCard.style.transition =
      "transform 400ms cubic-bezier(0.4, 0, 0.2, 1), opacity 260ms ease";
    stageCard.style.opacity = "0";
    stageCard.style.transform = `translate3d(${dx}px, ${dy}px, 0) scale(0.26)`;
    overlay.classList.remove("is-open");
    overlay.setAttribute("aria-hidden", "true");
    dockBtn.classList.remove("is-hidden");

    setTimeout(() => {
      if (!isOpen) overlay.hidden = true;
    }, 420);
  }

  langButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.cgvLang;
      if (!COPY[next] || next === currentLang) return;
      currentLang = next;
      try { localStorage.setItem(LANG_STORAGE_KEY, next); } catch (_) {}
      applyLangUI();
    });
  });

  dockBtn.addEventListener("click", openAssistant);
  closeBtn.addEventListener("click", closeAssistant);
  overlay.addEventListener("click", (e) => { if (e.target === overlay) closeAssistant(); });
  stageOrbEl.addEventListener("click", () => {
    if (orbState === "listening" && mediaRecorder && mediaRecorder.state === "recording") {
      if (hasSpoken) {
        stopVad();
        try { mediaRecorder.stop(); } catch (_) {}
      }
      return;
    }
    startListening();
  });
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const val = inputEl.value.trim();
    if (!val) return;
    inputEl.value = "";
    clearTimers();
    stopTts();
    releaseAudio();
    sendCommand(val, null, ++turnToken);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && isOpen) closeAssistant();
  });
  if ("speechSynthesis" in window && typeof window.speechSynthesis.onvoiceschanged !== "undefined") {
    window.speechSynthesis.onvoiceschanged = () => window.speechSynthesis.getVoices();
  }
  window.addEventListener("beforeunload", () => {
    clearTimers();
    stopTts();
    releaseAudio();
    dockOrb?.destroy?.();
    stageOrb?.destroy?.();
  });

  applyLangUI();
})();
