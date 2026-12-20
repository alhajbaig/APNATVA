/**
 * APNATVA Phase 4 — Elderly Emergency Help (/elderly/emergency)
 * - Optional localized 1-tap reason pills
 * - Accidental-tap protection: 3-second visual SVG countdown ring + giant Cancel button
 * - Atomic POST /api/emergency/trigger with honest retry feedback on error
 * - 2-second live polling of GET /api/emergency/elder-status
 * - Calm emerald state + gentle localized TTS reassurance when acknowledged
 */
(function () {
  "use strict";

  const STORAGE_KEY = "apnatva_language_pref";
  const COUNTDOWN_SECONDS = 3;
  const RING_CIRCUMFERENCE = 691.15; // 2 * pi * 110
  const POLL_MS = 2000;

  const boot = window.APNATVA_SOS_BOOT || {};

  const I18N = {
    english: {
      home: "Home",
      title: "Need help right now?",
      sub: "Optional: tap a reason below, then press SOS. You have 3 seconds to cancel.",
      btnMain: "SOS",
      btnSub: "Tap for help",
      cancel: "Cancel",
      sendingIn: (s) => `Sending alert in ${s}…`,
      sendingNow: "Sending alert…",
      reasons: [
        "I feel dizzy / weak",
        "Chest pain / breathing",
        "I fell down",
        "Need help urgently",
      ],
      activeTitle: (cg) => `Alert sent to ${cg || "your caregiver"}`,
      activeSub: "Please stay calm and seated. This screen updates the moment they respond.",
      ackTitle: (cg) => `${cg || "Your caregiver"} has seen your alert and is responding!`,
      ackSub: "Help is on the way. Stay comfortable right where you are.",
      ackSpeak: (name, cg) => `${name}, ${cg || "your caregiver"} has seen your alert and is responding right now. Please stay calm.`,
      callLabel: (cg, phone) => `Call ${cg || "Caregiver"} · ${phone}`,
      resolvedToast: "Your alert has been marked resolved. Everything is okay.",
      sendError: "Could not send alert right now. Please try again or call directly.",
      locale: "en-IN",
    },
    hindi: {
      home: "होम",
      title: "क्या आपको अभी मदद चाहिए?",
      sub: "वैकल्पिक: कारण चुनें, फिर SOS दबाएं। रद्द करने के लिए 3 सेकंड मिलेंगे।",
      btnMain: "SOS",
      btnSub: "मदद के लिए दबाएं",
      cancel: "रद्द करें",
      sendingIn: (s) => `${s} सेकंड में अलर्ट भेजा जाएगा…`,
      sendingNow: "अलर्ट भेजा जा रहा है…",
      reasons: [
        "मुझे चक्कर / कमज़ोरी लग रही है",
        "सीने में दर्द / सांस लेने में दिक्कत",
        "मैं गिर गया / गई हूँ",
        "तुरंत मदद चाहिए",
      ],
      activeTitle: (cg) => `${cg || "आपके केयरगिवर"} को अलर्ट भेज दिया गया है`,
      activeSub: "कृपया शांत होकर बैठ जाएं। जवाब मिलते ही यह स्क्रीन अपने-आप बदल जाएगी।",
      ackTitle: (cg) => `${cg || "आपके केयरगिवर"} ने आपका अलर्ट देख लिया है और आ रहे हैं!`,
      ackSub: "मदद रास्ते में है। कृपया आराम से वहीं रुकें।",
      ackSpeak: (name, cg) => `${name}, ${cg || "आपके केयरगिवर"} ने आपका अलर्ट देख लिया है और मदद के लिए आ रहे हैं। कृपया शांत रहें।`,
      callLabel: (cg, phone) => `${cg || "केयरगिवर"} को कॉल करें · ${phone}`,
      resolvedToast: "आपका अलर्ट सुरक्षित रूप से बंद कर दिया गया है।",
      sendError: "अलर्ट भेजा नहीं जा सका। कृपया फिर प्रयास करें या सीधे कॉल करें।",
      locale: "hi-IN",
    },
    hinglish: {
      home: "Home",
      title: "Kya aapko abhi madad chahiye?",
      sub: "Optional: ek reason choose karein, phir SOS dabayein. Cancel karne ke 3 seconds milenge.",
      btnMain: "SOS",
      btnSub: "Tap for help",
      cancel: "Cancel",
      sendingIn: (s) => `Alert ${s} second mein bheja jayega…`,
      sendingNow: "Alert bheja ja raha hai…",
      reasons: [
        "Mujhe chakkar / kamzori aa rahi hai",
        "Seene mein dard / saans ki dikkat",
        "Main gir gaya / gayi hoon",
        "Turant madad chahiye",
      ],
      activeTitle: (cg) => `Alert ${cg || "aapke caregiver"} ko bhej diya gaya hai`,
      activeSub: "Please shaant hokar baith jaiye. Jaise hi response aayega, yeh screen update ho jayegi.",
      ackTitle: (cg) => `${cg || "Aapke caregiver"} ne aapka alert dekh liya hai aur respond kar rahe hain!`,
      ackSub: "Madad aa rahi hai. Please aaram se wahin rukiye.",
      ackSpeak: (name, cg) => `${name}, ${cg || "aapke caregiver"} ne aapka alert dekh liya hai aur respond kar rahe hain. Please shaant rahiye.`,
      callLabel: (cg, phone) => `Call ${cg || "Caregiver"} · ${phone}`,
      resolvedToast: "Alert resolved mark ho gaya hai. Sab theek hai.",
      sendError: "Alert send nahi ho saka. Please dobara try karein ya seedha call karein.",
      locale: "hi-IN",
    },
  };

  let lang = localStorage.getItem(STORAGE_KEY) || boot.defaultLang || "hinglish";
  if (!I18N[lang]) lang = "hinglish";
  let selectedReason = "";
  let countdownTimer = null;
  let countdownRaf = null;
  let isCounting = false;
  let lastAlertStatus = null; // null | "active" | "acknowledged"
  let currentAlert = null;
  let caregiverInfo = { name: boot.caregiverName || "", phone: boot.caregiverPhone || "" };
  let spokenAckForId = null;

  const readyView = document.getElementById("sosReadyView");
  const activeView = document.getElementById("sosActiveView");
  const ackView = document.getElementById("sosAckView");
  const reasonsWrap = document.getElementById("sosReasonsWrap");
  const orbWrap = document.getElementById("sosOrbWrap");
  const ringArc = document.getElementById("sosRingArc");
  const triggerBtn = document.getElementById("sosTriggerBtn");
  const btnMain = document.getElementById("sosBtnMain");
  const btnSub = document.getElementById("sosBtnSub");
  const cancelWrap = document.getElementById("sosCountdownControls");
  const countdownText = document.getElementById("sosCountdownText");
  const cancelBtn = document.getElementById("sosCancelBtn");
  const errorBanner = document.getElementById("sosErrorBanner");

  const activeTitle = document.getElementById("sosActiveTitle");
  const activeSub = document.getElementById("sosActiveSub");
  const activeReason = document.getElementById("sosActiveReason");
  const activeElapsed = document.getElementById("sosActiveElapsed");
  const activeCallBtn = document.getElementById("sosActiveCallBtn");

  const ackTitle = document.getElementById("sosAckTitle");
  const ackSub = document.getElementById("sosAckSub");
  const ackElapsed = document.getElementById("sosAckElapsed");
  const ackCallBtn = document.getElementById("sosAckCallBtn");

  const langBtns = document.querySelectorAll(".lang-btn");

  function t() { return I18N[lang] || I18N.hinglish; }

  function formatElapsed(iso) {
    if (!iso) return "00:00";
    const start = new Date(iso).getTime();
    if (Number.isNaN(start)) return "00:00";
    const sec = Math.max(0, Math.floor((Date.now() - start) / 1000));
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }

  function setRingProgress(frac) {
    if (!ringArc) return;
    const clamped = Math.max(0, Math.min(1, frac));
    ringArc.style.strokeDashoffset = String(RING_CIRCUMFERENCE * (1 - clamped));
  }

  function renderReasons() {
    if (!reasonsWrap) return;
    const reasons = t().reasons;
    reasonsWrap.innerHTML = "";
    reasons.forEach((label) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "sos-reason-pill" + (selectedReason === label ? " is-selected" : "");
      btn.textContent = label;
      btn.addEventListener("click", () => {
        selectedReason = selectedReason === label ? "" : label;
        renderReasons();
      });
      reasonsWrap.appendChild(btn);
    });
  }

  function applyLanguage() {
    const c = t();
    document.getElementById("sosBackLabel").textContent = c.home;
    document.getElementById("sosTitle").textContent = c.title;
    document.getElementById("sosSubtitle").textContent = c.sub;
    btnMain.textContent = c.btnMain;
    btnSub.textContent = c.btnSub;
    cancelBtn.textContent = c.cancel;
    langBtns.forEach((b) => {
      const active = b.dataset.lang === lang;
      b.classList.toggle("is-active", active);
      b.setAttribute("aria-pressed", String(active));
    });
    renderReasons();
    renderStatusView();
  }

  function speakReassurance(cgFirst) {
    if (!("speechSynthesis" in window) || !("SpeechSynthesisUtterance" in window)) return;
    try {
      window.speechSynthesis.cancel();
      const text = t().ackSpeak(boot.friendlyName || "", cgFirst);
      const u = new SpeechSynthesisUtterance(text);
      u.lang = t().locale;
      u.rate = 0.98;
      const voices = window.speechSynthesis.getVoices() || [];
      const prefix = t().locale.split("-")[0];
      const match =
        voices.find((v) => v.lang && v.lang.toLowerCase() === t().locale.toLowerCase()) ||
        voices.find((v) => v.lang && v.lang.toLowerCase().startsWith(prefix)) ||
        voices.find((v) => v.lang && v.lang.toLowerCase().startsWith("en")) ||
        null;
      if (match) u.voice = match;
      window.speechSynthesis.speak(u);
    } catch (_) {}
  }

  function renderStatusView() {
    const c = t();
    const cgFirst = caregiverInfo.name ? caregiverInfo.name.split(/\s+/)[0] : "";
    const phone = caregiverInfo.phone || "";

    if (!currentAlert) {
      readyView.hidden = false;
      activeView.hidden = true;
      ackView.hidden = true;
      return;
    }

    if (currentAlert.status === "acknowledged") {
      readyView.hidden = true;
      activeView.hidden = true;
      ackView.hidden = false;
      ackTitle.textContent = c.ackTitle(cgFirst);
      ackSub.textContent = c.ackSub;
      ackElapsed.textContent = formatElapsed(currentAlert.triggered_at);
      if (phone) {
        ackCallBtn.hidden = false;
        ackCallBtn.href = `tel:${phone}`;
        ackCallBtn.textContent = c.callLabel(cgFirst, phone);
      } else {
        ackCallBtn.hidden = true;
      }
      if (spokenAckForId !== currentAlert.id) {
        spokenAckForId = currentAlert.id;
        speakReassurance(cgFirst);
      }
      return;
    }

    // status === "active"
    readyView.hidden = true;
    activeView.hidden = false;
    ackView.hidden = true;
    activeTitle.textContent = c.activeTitle(cgFirst);
    activeSub.textContent = c.activeSub;
    activeReason.textContent = currentAlert.message || "Emergency help requested";
    activeElapsed.textContent = formatElapsed(currentAlert.triggered_at);
    if (phone) {
      activeCallBtn.hidden = false;
      activeCallBtn.href = `tel:${phone}`;
      activeCallBtn.textContent = c.callLabel(cgFirst, phone);
    } else {
      activeCallBtn.hidden = true;
    }
  }

  function cancelCountdown() {
    isCounting = false;
    if (countdownTimer) {
      clearTimeout(countdownTimer);
      countdownTimer = null;
    }
    if (countdownRaf) {
      cancelAnimationFrame(countdownRaf);
      countdownRaf = null;
    }
    orbWrap?.classList.remove("is-counting");
    cancelWrap.hidden = true;
    triggerBtn.disabled = false;
    btnMain.textContent = t().btnMain;
    btnSub.textContent = t().btnSub;
    setRingProgress(0);
  }

  function startCountdown() {
    if (isCounting || currentAlert) return;
    isCounting = true;
    errorBanner.hidden = true;
    orbWrap?.classList.add("is-counting");
    cancelWrap.hidden = false;

    const startedAt = performance.now();
    const totalMs = COUNTDOWN_SECONDS * 1000;

    const frame = (now) => {
      if (!isCounting) return;
      const elapsed = now - startedAt;
      const frac = Math.min(1, elapsed / totalMs);
      const secsLeft = Math.max(1, Math.ceil((totalMs - elapsed) / 1000));
      setRingProgress(frac);
      btnMain.textContent = String(secsLeft);
      btnSub.textContent = t().cancel;
      countdownText.textContent = t().sendingIn(secsLeft);
      if (elapsed < totalMs) {
        countdownRaf = requestAnimationFrame(frame);
      } else {
        triggerSosNow();
      }
    };
    countdownRaf = requestAnimationFrame(frame);
  }

  async function triggerSosNow() {
    isCounting = false;
    countdownText.textContent = t().sendingNow;
    triggerBtn.disabled = true;

    const message = selectedReason || "Emergency help requested via SOS button";
    try {
      const res = await fetch("/api/emergency/trigger", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source: "sos_button",
          message,
          severity: "critical",
        }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        throw new Error(data.error || t().sendError);
      }
      cancelCountdown();
      currentAlert = data.alert;
      lastAlertStatus = data.alert ? data.alert.status : null;
      if (data.alert && data.alert.caregiver_name) {
        caregiverInfo.name = data.alert.caregiver_name;
      }
      if (data.alert && data.alert.caregiver_phone) {
        caregiverInfo.phone = data.alert.caregiver_phone;
      }
      renderStatusView();
      window.APNATVA_showToast("Emergency alert sent!", "error");
    } catch (err) {
      cancelCountdown();
      errorBanner.textContent = err.message || t().sendError;
      errorBanner.hidden = false;
      window.APNATVA_showToast(err.message || t().sendError, "error");
    }
  }

  async function pollElderStatus() {
    try {
      const res = await fetch("/api/emergency/elder-status", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (!data.ok) return;
      if (data.caregiver) {
        caregiverInfo = {
          name: data.caregiver.name || caregiverInfo.name,
          phone: data.caregiver.phone || caregiverInfo.phone,
        };
      }
      const nextAlert = data.alert || null;
      const nextStatus = nextAlert ? nextAlert.status : null;

      if (lastAlertStatus && !nextStatus) {
        // Caregiver resolved the alert -> calm return + toast
        window.APNATVA_showToast(t().resolvedToast, "success");
        selectedReason = "";
        spokenAckForId = null;
        renderReasons();
      }
      currentAlert = nextAlert;
      lastAlertStatus = nextStatus;
      renderStatusView();
    } catch (_) {}
  }

  triggerBtn?.addEventListener("click", () => {
    if (isCounting) cancelCountdown();
    else startCountdown();
  });
  cancelBtn?.addEventListener("click", cancelCountdown);

  langBtns.forEach((btn) => {
    btn.addEventListener("click", async () => {
      const next = btn.dataset.lang;
      if (!I18N[next] || next === lang) return;
      lang = next;
      try { localStorage.setItem(STORAGE_KEY, next); } catch (_) {}
      applyLanguage();
      try {
        await fetch("/api/user/language", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ language_pref: next }),
        });
      } catch (_) {}
    });
  });

  // Live 1s elapsed ticker + 2s status sync
  setInterval(() => {
    if (currentAlert) {
      const el = formatElapsed(currentAlert.triggered_at);
      if (activeElapsed) activeElapsed.textContent = el;
      if (ackElapsed) ackElapsed.textContent = el;
    }
  }, 1000);

  applyLanguage();
  pollElderStatus();
  setInterval(pollElderStatus, POLL_MS);
})();
