/**
 * APNATVA — Warm Hands-Free Voice Companion (/elderly/talk)
 *
 * Natural Caregiver Conversation Flow:
 * 1. "Start Talking" -> IST time-based greeting from GET /api/talk/greeting
 * 2. Single-utterance speechSynthesis (NO pause/resume keep-alive)
 *    + window.__activeUtterance + safety timeout Math.max(7000, text.length * 100)
 * 3. After TTS ends -> 650ms echo cooldown -> auto-start listening
 * 4. Clean Web Audio RMS speech gate (threshold 0.035, 250ms continuous speech)
 * 5. 3-Second Silence Rule:
 *    - Silent for 3000ms -> gentle backend check-in (nudge 1, then nudge 2)
 *    - Still silent after 2nd nudge -> warm goodbye & pause cleanly in idle
 * 6. Full interrupt (tap orb while speaking -> listening) & clean End teardown
 */

(function () {
  "use strict";

  const STORAGE_KEY = "apnatva_language_pref";
  const ECHO_COOLDOWN_MS = 650;
  const TTS_START_DELAY_MS = 100;
  const SILENCE_NUDGE_MS = 5000;
  const SPEECH_RMS_THRESHOLD = 0.032; // Exact sweet spot proven on this device (ignores room hum, catches normal voice)
  const CONTINUOUS_SPEECH_MS = 220;
  const END_OF_SPEECH_PAUSE_MS = 1400;
  const MIN_SPEECH_DURATION_MS = 220;
  const MIN_AUDIO_BYTES = 1500;
  const MAX_SILENCE_NUDGES = 2;
  const FETCH_TIMEOUT_MS = 15000;
  const RING_CIRCUMFERENCE = 753.98;
  const DEVA_RE = /[\u0900-\u097F]/;

  const NOISE_HALLUCINATIONS = new Set([
    "", ".", "...", "you", "thank you", "thank you for watching", "thanks for watching",
    "please subscribe", "subscribe", "subtitles", "music", "applause", "laughter",
    "hmm", "hm", "uh", "uhh", "um", "umm", "ah", "ahh", "oh", "huh", "a", "i", "the",
  ]);
  const ALLOWED_SHORT_COMMANDS = new Set([
    "haan", "han", "haa", "ha", "nahi", "nahin", "yes", "no", "ok", "okay", "ji", "jee",
    "help", "sos", "madad", "bachao", "stop", "ruko", "namaste", "hello", "hi", "hey",
    "achha", "accha", "theek", "thik", "good", "fine", "bye", "thanks", "thank",
    "dawai", "dawa", "medicine", "pani", "paani", "water", "dolo", "refill", "khatam",
    "हाँ", "हां", "नहीं", "जी", "मदद", "बचाओ", "रुको", "नमस्ते", "अच्छा", "ठीक", "दवाई", "पानी", "शुक्रिया",
  ]);

  const ORB_PALETTES = {
    idle: { color: "#2852f5", highlight: "#7ec9ff" },
    listening: { color: "#2852f5", highlight: "#7ec9ff" },
    thinking: { color: "#2852f5", highlight: "#7ec9ff" },
    speaking: { color: "#059669", highlight: "#6ee7b7" },
  };

  const COPY = {
    english: {
      home: "Home",
      idlePill: "Tap to Talk",
      listeningPill: "Listening...",
      thinkingPill: "Thinking...",
      speakingPill: "Speaking...",
      idleCaption: "Tap Start Talking for a warm conversation.",
      idleHint: "Replies aloud and listens automatically.",
      listeningCaption: "Go ahead, I’m listening…",
      listeningHint: "Pause naturally when finished.",
      thinkingCaption: "Just a moment…",
      speakingHint: "Tap the orb anytime to interrupt.",
      startBtn: "Start Talking",
      endBtn: "End",
      micError: "Please allow microphone permission to talk.",
      pauseGoodbye: "Alright, whenever you feel like talking, just call me.",
    },
    hindi: {
      home: "होम",
      idlePill: "Tap to Talk",
      listeningPill: "Listening...",
      thinkingPill: "Thinking...",
      speakingPill: "Speaking...",
      idleCaption: "बात शुरू करने के लिए टैप करें।",
      idleHint: "जवाब बोलकर देता है और अपने-आप सुनता है।",
      listeningCaption: "आप बोलिए, मैं सुन रहा हूँ…",
      listeningHint: "बोलने के बाद थोड़ा रुकिए।",
      thinkingCaption: "बस एक पल…",
      speakingHint: "बीच में बोलने के लिए गोल बटन टैप करें।",
      startBtn: "बात शुरू करें",
      endBtn: "समाप्त",
      micError: "Mic permission allow karo.",
      pauseGoodbye: "ठीक है, जब भी बात करनी हो मुझे बुला लेना।",
    },
    hinglish: {
      home: "Home",
      idlePill: "Tap to Talk",
      listeningPill: "Listening...",
      thinkingPill: "Thinking...",
      speakingPill: "Speaking...",
      idleCaption: "Baat shuru karne ke liye Start Talking tap karein.",
      idleHint: "Bolkar jawab deta hai aur khud sunta hai.",
      listeningCaption: "Boliye, main sun raha hoon…",
      listeningHint: "Bolne ke baad aaram se rukiye.",
      thinkingCaption: "Just a moment…",
      speakingHint: "Interrupt karne ke liye orb tap karein.",
      startBtn: "Start Talking",
      endBtn: "End",
      micError: "Mic permission allow karo.",
      pauseGoodbye: "Theek hai, jab baat karni ho tab mujhe bula lena.",
    },
  };

  const boot = window.APNATVA_LIVE_BOOT || {};
  const supportsSpeech =
    typeof window !== "undefined" &&
    "speechSynthesis" in window &&
    "SpeechSynthesisUtterance" in window;

  const state = {
    lang: getInitialLang(),
    friendlyName: boot.friendlyName || "Ji",
    sessionActive: false,
    orbState: "idle", // idle | listening | thinking | speaking
    history: [],
    silenceNudgeCount: 0,
    micStream: null,
    audioCtx: null,
    analyser: null,
    mediaRecorder: null,
    chunks: [],
    rafId: null,
    turnToken: 0,
    ignoreStopResult: false,
    hasSpoken: false,
    listenOpenedAt: 0,
    speechCandidateStart: 0,
    lastSpeechTime: 0,
    cooldownTimer: null,
    ttsStartTimer: null,
    ttsSafetyTimer: null,
    actionTimer: null,
  };

  const stage = document.getElementById("liveVoiceStage");
  const liveOrbBtn = document.getElementById("liveOrbBtn");
  const silenceRingArc = document.getElementById("silenceRingArc");
  const liveStatePill = document.getElementById("liveStatePill");
  const liveCaption = document.getElementById("liveCaption");
  const liveSubHint = document.getElementById("liveSubHint");
  const liveActionPill = document.getElementById("liveActionPill");
  const liveActionIcon = document.getElementById("liveActionIcon");
  const liveActionText = document.getElementById("liveActionText");
  const startTalkingBtn = document.getElementById("startTalkingBtn");
  const startTalkingLabel = document.getElementById("startTalkingLabel");
  const endCallBtn = document.getElementById("endCallBtn");
  const endCallLabel = document.getElementById("endCallLabel");
  const liveHomeLabel = document.getElementById("liveHomeLabel");
  const livePresenceLabel = document.getElementById("livePresenceLabel");
  const langButtons = document.querySelectorAll(".lang-btn");

  const signalOrb =
    liveOrbBtn && typeof window.createSignalOrb === "function"
      ? window.createSignalOrb(liveOrbBtn, {
          state: "idle",
          color: "#2852f5",
          highlight: "#7ec9ff",
          speed: 1,
          intensity: 1,
          sensitivity: 1.15,
          followPointer: true,
        })
      : null;

  function getInitialLang() {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved && COPY[saved]) return saved;
    } catch (_) {}
    return COPY[boot.defaultLang] ? boot.defaultLang : "hinglish";
  }

  function c() {
    return COPY[state.lang] || COPY.hinglish;
  }

  function setRingProgress(fraction) {
    if (!silenceRingArc) return;
    const clamped = Math.max(0, Math.min(1, fraction));
    silenceRingArc.style.strokeDashoffset = String(RING_CIRCUMFERENCE * (1 - clamped));
  }

  function setOrbEnergy(level) {
    if (!signalOrb) return;
    signalOrb.setLevel(typeof level === "number" ? Math.max(0, Math.min(1, level)) : null);
  }

  function setOrbState(next, captionOverride = null) {
    state.orbState = next;
    if (stage) stage.dataset.state = next;
    const copy = c();

    if (liveStatePill) {
      liveStatePill.textContent = copy[`${next}Pill`] || copy.idlePill;
    }

    if (signalOrb) {
      const pal = ORB_PALETTES[next] || ORB_PALETTES.idle;
      signalOrb.setState(next);
      signalOrb.setColors(pal.color, pal.highlight);
      setOrbEnergy(next === "listening" ? 0.06 : null);
    }

    if (liveOrbBtn) {
      const ariaByState = {
        idle: copy.startBtn,
        listening: copy.listeningPill,
        thinking: copy.thinkingPill,
        speaking: `${copy.speakingPill} — tap to interrupt`,
      };
      liveOrbBtn.setAttribute("aria-label", ariaByState[next] || copy.startBtn);
    }

    if (next === "idle") {
      setRingProgress(0);
      if (liveCaption) liveCaption.textContent = captionOverride || copy.idleCaption;
      if (liveSubHint) liveSubHint.textContent = copy.idleHint;
      if (startTalkingBtn) startTalkingBtn.hidden = false;
      if (endCallBtn) endCallBtn.hidden = true;
    } else if (next === "listening") {
      setRingProgress(0);
      if (liveCaption) liveCaption.textContent = captionOverride || copy.listeningCaption;
      if (liveSubHint) liveSubHint.textContent = copy.listeningHint;
      if (startTalkingBtn) startTalkingBtn.hidden = true;
      if (endCallBtn) endCallBtn.hidden = false;
    } else if (next === "thinking") {
      if (liveCaption) liveCaption.textContent = captionOverride || copy.thinkingCaption;
      if (liveSubHint) liveSubHint.textContent = "";
      if (startTalkingBtn) startTalkingBtn.hidden = true;
      if (endCallBtn) endCallBtn.hidden = false;
    } else if (next === "speaking") {
      setRingProgress(0);
      if (liveCaption && captionOverride) liveCaption.textContent = captionOverride;
      if (liveSubHint) liveSubHint.textContent = copy.speakingHint;
      if (startTalkingBtn) startTalkingBtn.hidden = true;
      if (endCallBtn) endCallBtn.hidden = false;
    }
  }

  function showActionPill(action) {
    if (!liveActionPill || !action || !action.label) return;
    clearTimeout(state.actionTimer);
    liveActionPill.className = "live-action-pill";
    const type = action.type || "";
    if (type === "draft_created") {
      liveActionPill.classList.add("is-draft");
      if (liveActionIcon) liveActionIcon.textContent = "📅";
    } else if (type === "medicine_skipped") {
      liveActionPill.classList.add("is-skipped");
      if (liveActionIcon) liveActionIcon.textContent = "⏭";
    } else if (type === "emergency_alert" || type === "sos_triggered" || type === "sos_failed") {
      liveActionPill.classList.add("is-emergency");
      if (liveActionIcon) liveActionIcon.textContent = "!";
    } else if (liveActionIcon) {
      liveActionIcon.textContent = "✓";
    }
    if (liveActionText) liveActionText.textContent = action.label;
    liveActionPill.hidden = false;
    state.actionTimer = setTimeout(() => {
      liveActionPill.hidden = true;
    }, 8000);
  }

  function applyLocalizedChrome() {
    const copy = c();
    if (liveHomeLabel) liveHomeLabel.textContent = copy.home;
    if (startTalkingLabel) startTalkingLabel.textContent = copy.startBtn;
    if (endCallLabel) endCallLabel.textContent = copy.endBtn;
    langButtons.forEach((btn) => {
      const active = btn.dataset.lang === state.lang;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    if (state.orbState === "idle") {
      setOrbState("idle");
    }
  }

  function clearAllTimers() {
    if (state.cooldownTimer) {
      clearTimeout(state.cooldownTimer);
      state.cooldownTimer = null;
    }
    if (state.ttsStartTimer) {
      clearTimeout(state.ttsStartTimer);
      state.ttsStartTimer = null;
    }
    if (state.ttsSafetyTimer) {
      clearTimeout(state.ttsSafetyTimer);
      state.ttsSafetyTimer = null;
    }
  }

  function stopVadLoop() {
    if (state.rafId !== null) {
      cancelAnimationFrame(state.rafId);
      state.rafId = null;
    }
  }

  function stopSpeech() {
    if (state.ttsStartTimer) {
      clearTimeout(state.ttsStartTimer);
      state.ttsStartTimer = null;
    }
    if (state.ttsSafetyTimer) {
      clearTimeout(state.ttsSafetyTimer);
      state.ttsSafetyTimer = null;
    }
    try {
      window.__activeUtterance = null;
    } catch (_) {}
    if (supportsSpeech) {
      try {
        window.speechSynthesis.cancel();
      } catch (_) {}
    }
  }

  function releaseAudioResources() {
    stopVadLoop();
    if (state.mediaRecorder && state.mediaRecorder.state === "recording") {
      state.ignoreStopResult = true;
      try {
        state.mediaRecorder.stop();
      } catch (_) {}
    }
    state.mediaRecorder = null;
    state.chunks = [];

    if (state.micStream) {
      try {
        state.micStream.getTracks().forEach((track) => track.stop());
      } catch (_) {}
      state.micStream = null;
    }
    if (state.audioCtx) {
      state.audioCtx.close().catch(() => {});
      state.audioCtx = null;
      state.analyser = null;
    }
  }

  function endSession(idleCaption = null) {
    state.sessionActive = false;
    state.turnToken += 1;
    state.silenceNudgeCount = 0;
    state.ignoreStopResult = true;
    window.__apnatvaCompanionActive = false;
    clearAllTimers();
    stopSpeech();
    releaseAudioResources();
    setOrbState("idle", idleCaption);
    window.APNATVA_WakeControl?.resume?.();
  }

  function splitIntoSpokenChunks(text, maxChars = 140) {
    const clean = String(text || "").replace(/\s+/g, " ").trim();
    if (!clean) return [];
    if (clean.length <= maxChars) return [clean];

    const sentences = clean.match(/[^.।?!]+[.।?!]+|[^.।?!]+$/g) || [clean];
    const chunks = [];
    let buf = "";
    for (const raw of sentences) {
      const seg = raw.trim();
      if (!seg) continue;
      if (!buf) {
        buf = seg;
      } else if ((buf + " " + seg).length <= maxChars) {
        buf += " " + seg;
      } else {
        chunks.push(buf);
        buf = seg;
      }
    }
    if (buf) chunks.push(buf);

    // Further split any oversized sentence at commas or word boundaries
    const finalChunks = [];
    for (const chunk of chunks) {
      if (chunk.length <= maxChars) {
        finalChunks.push(chunk);
        continue;
      }
      const words = chunk.split(" ");
      let line = "";
      for (const w of words) {
        if (!line) line = w;
        else if ((line + " " + w).length <= maxChars) line += " " + w;
        else {
          finalChunks.push(line);
          line = w;
        }
      }
      if (line) finalChunks.push(line);
    }
    return finalChunks.length ? finalChunks : [clean];
  }

  function pickPreferredVoice(targetLang) {
    if (!supportsSpeech) return null;
    const voices = window.speechSynthesis.getVoices() || [];
    if (!voices.length) return null;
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

  function speakReply(text, replyLangCode = null, options = {}) {
    const cleanText = String(text || "").trim();
    const shouldPauseAfter = Boolean(options.pauseAfter);
    const token = options.token !== undefined ? options.token : state.turnToken;

    const afterSpeech = () => {
      if (token !== state.turnToken) return;
      if (shouldPauseAfter || !state.sessionActive) {
        endSession(cleanText || null);
        return;
      }
      if (state.cooldownTimer) clearTimeout(state.cooldownTimer);
      state.cooldownTimer = setTimeout(() => {
        state.cooldownTimer = null;
        if (state.sessionActive && token === state.turnToken) {
          if (supportsSpeech && window.speechSynthesis.speaking) {
            afterSpeech();
            return;
          }
          startListeningTurn(token);
        }
      }, ECHO_COOLDOWN_MS);
    };

    if (!cleanText || !supportsSpeech) {
      setOrbState("speaking", cleanText);
      afterSpeech();
      return;
    }

    stopSpeech();
    setOrbState("speaking", cleanText);

    // Match working caregiver_voice.js: Hindi AND Hinglish ALWAYS speak with warm hi-IN voice; only pure English uses en-IN
    const norm = String(replyLangCode || state.lang || "hinglish").toLowerCase();
    const isEnglish = (norm === "en" || norm === "english") && !DEVA_RE.test(cleanText);
    const targetLang = isEnglish ? "en-IN" : "hi-IN";
    const chosenVoice = pickPreferredVoice(targetLang);
    const chunks = splitIntoSpokenChunks(cleanText, 140);

    const speakChunk = (idx, skipVoiceRetry = false) => {
      if (token !== state.turnToken) return;
      if (idx >= chunks.length) {
        if (state.ttsSafetyTimer) {
          clearTimeout(state.ttsSafetyTimer);
          state.ttsSafetyTimer = null;
        }
        try {
          window.__activeUtterance = null;
        } catch (_) {}
        afterSpeech();
        return;
      }

      const chunk = chunks[idx];
      let done = false;
      const attemptStartedAt = Date.now();

      const advance = () => {
        if (done || token !== state.turnToken) return;
        done = true;
        if (state.ttsSafetyTimer) {
          clearTimeout(state.ttsSafetyTimer);
          state.ttsSafetyTimer = null;
        }
        try {
          window.__activeUtterance = null;
        } catch (_) {}
        state.ttsStartTimer = setTimeout(() => {
          state.ttsStartTimer = null;
          speakChunk(idx + 1, false);
        }, idx + 1 < chunks.length ? 80 : 40);
      };

      const u = new SpeechSynthesisUtterance(chunk);
      u.lang = targetLang;
      if (!skipVoiceRetry && chosenVoice) {
        u.voice = chosenVoice;
      }
      u.onend = advance;
      u.onerror = () => {
        if (done || token !== state.turnToken) return;
        if (!skipVoiceRetry && chosenVoice && Date.now() - attemptStartedAt < 500) {
          done = true;
          if (state.ttsSafetyTimer) {
            clearTimeout(state.ttsSafetyTimer);
            state.ttsSafetyTimer = null;
          }
          try { window.speechSynthesis.cancel(); } catch (_) {}
          state.ttsStartTimer = setTimeout(() => {
            state.ttsStartTimer = null;
            speakChunk(idx, true);
          }, 90);
          return;
        }
        advance();
      };

      // Strong global reference prevents Chromium garbage-collecting mid-sentence audio
      window.__activeUtterance = u;

      // Generous per-chunk safety timer matching working caregiver_voice.js (NO pause/resume!)
      state.ttsSafetyTimer = setTimeout(() => {
        if (supportsSpeech) {
          try { window.speechSynthesis.cancel(); } catch (_) {}
        }
        advance();
      }, Math.max(12000, chunk.length * 165));

      try {
        window.speechSynthesis.speak(u);
      } catch (err) {
        console.warn("speechSynthesis error:", err);
        advance();
      }
    };

    state.ttsStartTimer = setTimeout(() => {
      state.ttsStartTimer = null;
      speakChunk(0, false);
    }, TTS_START_DELAY_MS);
  }

  function pushHistory(role, content) {
    state.history.push({ role, content });
    if (state.history.length > 8) {
      state.history = state.history.slice(-8);
    }
  }

  async function fetchWithTimeout(url, options = {}, timeoutMs = FETCH_TIMEOUT_MS) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs);
    try {
      return await fetch(url, { ...options, signal: ctrl.signal });
    } finally {
      clearTimeout(timer);
    }
  }

  async function ensureMicrophone() {
    if (state.micStream && state.micStream.active && state.audioCtx && state.analyser) {
      if (state.audioCtx.state === "suspended") {
        await state.audioCtx.resume().catch(() => {});
      }
      return true;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
      setOrbState("idle", c().micError);
      return false;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
      });
      state.micStream = stream;
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      state.audioCtx = new AudioCtx();
      const source = state.audioCtx.createMediaStreamSource(stream);
      state.analyser = state.audioCtx.createAnalyser();
      state.analyser.fftSize = 1024;
      state.analyser.smoothingTimeConstant = 0.25;
      source.connect(state.analyser);
      return true;
    } catch (err) {
      console.warn("Microphone error:", err);
      setOrbState("idle", c().micError);
      if (typeof window.APNATVA_showToast === "function") {
        window.APNATVA_showToast(c().micError, "amber");
      }
      return false;
    }
  }

  // 2-Attempt No-Response Safety Escalation Ladder (with 5-min alert cooldown)
  const FINAL_WARNING_WINDOW_MS = 4000;
  const ALERT_COOLDOWN_MS = 5 * 60 * 1000;
  let alertCooldownUntil = 0;

  function safetyCopy(stage) {
    const nm = state.friendlyName || "Ji";
    if (stage === 1) {
      return {
        english: `${nm}, can you hear me? Would you like to talk or need anything?`,
        hindi: `${nm}, क्या आप सुन रहे हैं? कोई बात करनी है या किसी चीज़ की ज़रूरत है?`,
        hinglish: `${nm}, kya aap sun rahe hain? Koi baat karni hai ya kisi cheez ki zaroorat hai?`,
      }[state.lang] || `${nm}, kya aap sun rahe hain? Koi baat karni hai ya kisi cheez ki zaroorat hai?`;
    }
    if (stage === 2) {
      return {
        english: `${nm}, I'm not getting a response. Please reply now, otherwise I will send a safety alert to your caregiver.`,
        hindi: `${nm}, आपका जवाब नहीं मिल रहा है। कृपया जवाब दीजिए, वरना मैं आपके केयरगिवर को सुरक्षा अलर्ट भेज रही हूँ।`,
        hinglish: `${nm}, aapka jawab nahi mil raha hai. Kripya respond kijiye, warna main aapke caregiver ko safety alert bhej rahi hoon.`,
      }[state.lang] || `${nm}, aapka jawab nahi mil raha hai. Kripya respond kijiye, warna main aapke caregiver ko safety alert bhej rahi hoon.`;
    }
    return {
      english: "I have sent an alert to your caregiver. Don't worry, they will reach out to you very soon.",
      hindi: "मैंने आपके केयरगिवर को अलर्ट भेज दिया है। घबराइए मत, वो आपसे जल्दी संपर्क करेंगे।",
      hinglish: "Maine aapke caregiver ko alert bhej diya hai. Ghabraiye mat, woh aapse jaldi sampark karenge.",
    }[state.lang] || "Maine aapke caregiver ko alert bhej diya hai. Ghabraiye mat, woh aapse jaldi sampark karenge.";
  }

  async function handleSilenceTimeout(token) {
    if (!state.sessionActive || token !== state.turnToken) return;
    stopVadLoop();
    state.ignoreStopResult = true;
    if (state.mediaRecorder && state.mediaRecorder.state === "recording") {
      try {
        state.mediaRecorder.stop();
      } catch (_) {}
    }
    state.mediaRecorder = null;
    state.chunks = [];

    state.silenceNudgeCount += 1;
    const attempt = state.silenceNudgeCount;

    if (attempt === 1) {
      // Attempt 1: warm check-in -> listen again for 3000ms
      speakReply(safetyCopy(1), state.lang, { token });
      return;
    }

    if (attempt === 2) {
      // Attempt 2: FINAL calm urgent warning -> generous 4000ms window before escalating
      speakReply(safetyCopy(2), state.lang, { token });
      return;
    }

    // Still zero response after Attempt 2 warning + 4000ms window -> escalate via existing SOS helper
    const nowMs = Date.now();
    if (nowMs >= alertCooldownUntil) {
      alertCooldownUntil = nowMs + ALERT_COOLDOWN_MS;
      try {
        const res = await fetchWithTimeout("/api/elderly/no_response_alert", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            reason: "No response after 2 voice check-in attempts (Hey Saathi safety check)",
          }),
        });
        if (res.ok) {
          showActionPill({ type: "emergency_alert", label: "Safety alert sent to caregiver" });
        }
      } catch (_) {}
    }
    if (!state.sessionActive || token !== state.turnToken) return;
    speakReply(safetyCopy(3), state.lang, { pauseAfter: true, token });
  }

  function startVadLoop(token) {
    stopVadLoop();
    if (!state.analyser) return;
    const buffer = new Float32Array(state.analyser.fftSize);

    const tick = () => {
      if (!state.sessionActive || token !== state.turnToken || state.orbState !== "listening") {
        stopVadLoop();
        return;
      }

      state.analyser.getFloatTimeDomainData(buffer);
      let sum = 0;
      for (let i = 0; i < buffer.length; i += 1) {
        sum += buffer[i] * buffer[i];
      }
      const rms = Math.sqrt(sum / buffer.length);
      const now = Date.now();
      const aboveThreshold = rms >= SPEECH_RMS_THRESHOLD;

      setOrbEnergy(aboveThreshold ? Math.min(1, 0.25 + (rms - SPEECH_RMS_THRESHOLD) * 12) : 0.05);

      if (!state.hasSpoken) {
        if (aboveThreshold) {
          if (state.speechCandidateStart === 0) state.speechCandidateStart = now;
          if (now - state.speechCandidateStart >= CONTINUOUS_SPEECH_MS) {
            state.hasSpoken = true;
            state.firstSpeechTime = state.speechCandidateStart;
            state.silenceNudgeCount = 0; // Reset nudges as soon as elder truly speaks
            state.lastSpeechTime = now;
            setRingProgress(0);
          }
        } else {
          state.speechCandidateStart = 0;
          const waitedMs = now - state.listenOpenedAt;
          const activeTimeout = state.silenceNudgeCount === 2 ? Math.max(FINAL_WARNING_WINDOW_MS, 5000) : SILENCE_NUDGE_MS;
          setRingProgress(waitedMs / activeTimeout);
          if (waitedMs >= activeTimeout) {
            handleSilenceTimeout(token);
            return;
          }
        }
      } else {
        if (aboveThreshold) {
          state.lastSpeechTime = now;
          setRingProgress(0);
        } else {
          const silentMs = now - state.lastSpeechTime;
          setRingProgress(silentMs / END_OF_SPEECH_PAUSE_MS);
          if (silentMs >= END_OF_SPEECH_PAUSE_MS) {
            stopVadLoop();
            stopRecordingAndSend();
            return;
          }
        }
      }

      state.rafId = requestAnimationFrame(tick);
    };

    state.rafId = requestAnimationFrame(tick);
  }

  async function startListeningTurn(token = state.turnToken) {
    if (!state.sessionActive || token !== state.turnToken) return;
    stopVadLoop();
    stopSpeech();

    const ok = await ensureMicrophone();
    if (!ok || !state.sessionActive || token !== state.turnToken) return;

    if (state.mediaRecorder && state.mediaRecorder.state === "recording") {
      state.ignoreStopResult = true;
      try {
        state.mediaRecorder.stop();
      } catch (_) {}
    }

    state.chunks = [];
    state.ignoreStopResult = false;
    state.hasSpoken = false;
    state.firstSpeechTime = 0;
    state.speechCandidateStart = 0;
    state.listenOpenedAt = Date.now();
    state.lastSpeechTime = Date.now();

    const mimeType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
      ? "audio/webm;codecs=opus"
      : MediaRecorder.isTypeSupported("audio/webm")
      ? "audio/webm"
      : "";

    let recorder;
    try {
      recorder = mimeType
        ? new MediaRecorder(state.micStream, { mimeType })
        : new MediaRecorder(state.micStream);
    } catch (err) {
      console.warn("MediaRecorder error:", err);
      endSession(c().micError);
      return;
    }

    state.mediaRecorder = recorder;
    recorder.ondataavailable = (evt) => {
      if (evt.data && evt.data.size > 0) {
        state.chunks.push(evt.data);
      }
    };
    recorder.onstop = () => {
      if (state.mediaRecorder === recorder) {
        state.mediaRecorder = null;
      }
      stopVadLoop();
      if (state.ignoreStopResult || !state.sessionActive || token !== state.turnToken) {
        return;
      }
      const blob = new Blob(state.chunks, { type: recorder.mimeType || "audio/webm" });
      state.chunks = [];
      const speechDurMs = state.hasSpoken && state.firstSpeechTime
        ? Math.max(state.lastSpeechTime - state.firstSpeechTime, Date.now() - state.firstSpeechTime - END_OF_SPEECH_PAUSE_MS + 150)
        : 0;
      if (!state.hasSpoken || speechDurMs < MIN_SPEECH_DURATION_MS || blob.size < MIN_AUDIO_BYTES) {
        handleSilenceTimeout(token);
        return;
      }
      processAudioBlob(blob, token);
    };
    recorder.onerror = () => {
      stopVadLoop();
      if (state.sessionActive && token === state.turnToken) {
        startListeningTurn(token);
      }
    };

    try {
      recorder.start();
      setOrbState("listening");
      startVadLoop(token);
    } catch (err) {
      console.warn("recorder.start error:", err);
      endSession(c().micError);
    }
  }

  function stopRecordingAndSend() {
    stopVadLoop();
    if (state.mediaRecorder && state.mediaRecorder.state === "recording") {
      try {
        state.mediaRecorder.stop();
      } catch (_) {
        handleSilenceTimeout(state.turnToken);
      }
    }
  }

  function isNoiseTranscript(raw) {
    const cleaned = String(raw || "")
      .trim()
      .toLowerCase()
      .replace(/^[\s.,!?।;:"'()\-]+|[\s.,!?।;:"'()\-]+$/g, "");
    if (!cleaned || cleaned.length < 3) return true;
    if (NOISE_HALLUCINATIONS.has(cleaned)) return true;
    if (cleaned.startsWith("thank you for watching") || cleaned.startsWith("thanks for watching")) return true;
    const words = cleaned.replace(/[^\w\u0900-\u097F\s]+/g, " ").trim().split(/\s+/).filter(Boolean);
    if (words.length === 1 && !ALLOWED_SHORT_COMMANDS.has(words[0])) return true;
    return false;
  }

  async function processAudioBlob(audioBlob, token) {
    setOrbState("thinking");

    const fd = new FormData();
    fd.append("audio", audioBlob, "turn.webm");
    fd.append("language", state.lang);

    let transcript = "";
    let detectedLanguage = null;
    try {
      const trRes = await fetchWithTimeout("/api/talk/transcribe", {
        method: "POST",
        body: fd,
      });
      const trData = await trRes.json();
      if (token !== state.turnToken || !state.sessionActive) return;

      if (!trRes.ok || !trData.ok) {
        if (trData.error_code === "empty_audio" || trData.error_code === "empty_transcript") {
          handleSilenceTimeout(token);
          return;
        }
        if (liveCaption) {
          liveCaption.textContent = "Awaaz clear nahi aayi, please ek baar phir boliye…";
        }
        setTimeout(() => {
          if (token === state.turnToken && state.sessionActive) startListeningTurn(token);
        }, 700);
        return;
      }
      transcript = String(trData.text || "").trim();
      detectedLanguage = trData.detected_language || null;
    } catch (_) {
      if (token === state.turnToken && state.sessionActive) startListeningTurn(token);
      return;
    }

    if (isNoiseTranscript(transcript)) {
      handleSilenceTimeout(token);
      return;
    }

    state.silenceNudgeCount = 0;
    if (liveCaption) liveCaption.textContent = `“${transcript}”`;

    // Non-blocking background mood & stress check (never delays STT/TTS/wake-word/refill)
    try {
      const moodFd = new FormData();
      moodFd.append("audio", audioBlob, "turn.webm");
      moodFd.append("transcript", transcript);
      fetch("/api/elderly/mood/analyze", { method: "POST", body: moodFd }).catch(() => {});
    } catch (_) {}

    // Closed-loop Smart Pill Refill reply intercept (notify_caregiver_refill / snooze)
    if (state.pendingRefillAlert) {
      const low = transcript.toLowerCase();
      const wantsNotify = /(haan|han|ha|yes|yeah|sure|ok|okay|bata do|batao|bhej|inform|tell|send|jaldi|हाँ|हां|बता|भेज)/.test(low);
      const wantsSkip = /(nahi|nahin|no|later|baad|abhi nahi|not now|mat|नहीं|बाद|अभी नहीं)/.test(low);
      if (wantsNotify || wantsSkip) {
        const alertObj = state.pendingRefillAlert;
        state.pendingRefillAlert = null;
        try {
          const rfRes = await fetchWithTimeout("/api/refill/request", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              elder_id: alertObj.elder_id,
              medicine_id: alertObj.medicine_id,
              action: wantsNotify ? "notify" : "snooze",
              language: state.lang,
              message: wantsNotify ? `${state.friendlyName} requested refill: ${alertObj.medication_name} (${alertObj.stock_count} left)` : "",
            }),
          });
          const rfData = await rfRes.json();
          if (rfRes.ok && rfData.ok && rfData.reply) {
            showActionPill({
              type: wantsNotify ? "medicine_confirmed" : "medicine_skipped",
              label: wantsNotify
                ? `Refill sent to ${alertObj.caregiver_name}`
                : "Refill snoozed for today",
            });
            pushHistory("assistant", rfData.reply);
            speakReply(rfData.reply, alertObj.language || state.lang, { token });
            return;
          }
        } catch (_) {}
      } else {
        state.pendingRefillAlert = null;
      }
    }

    const historySnapshot = state.history.slice(-8);
    pushHistory("user", transcript);

    try {
      const chatRes = await fetchWithTimeout("/api/talk/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: transcript,
          language: state.lang,
          detected_language: detectedLanguage,
          history: historySnapshot,
        }),
      });
      const data = await chatRes.json();
      if (token !== state.turnToken || !state.sessionActive) return;

      if (!chatRes.ok || !data.ok) {
        startListeningTurn(token);
        return;
      }

      if (data.friendly_name) {
        state.friendlyName = data.friendly_name;
        if (livePresenceLabel) {
          livePresenceLabel.textContent = `For ${data.friendly_name}`;
        }
      }
      if (data.action_performed) {
        showActionPill(data.action_performed);
      }

      const reply = String(data.reply || "").trim();
      if (!reply) {
        startListeningTurn(token);
        return;
      }

      pushHistory("assistant", reply);
      speakReply(reply, data.reply_language || data.response_lang || null, { token });
    } catch (_) {
      if (token === state.turnToken && state.sessionActive) startListeningTurn(token);
    }
  }

  async function startSession() {
    if (state.sessionActive) return;
    // Strict mic handoff: pause Hey Saathi wake listener BEFORE claiming the mic
    window.__apnatvaCompanionActive = true;
    window.APNATVA_WakeControl?.pause?.();

    const micOk = await ensureMicrophone();
    if (!micOk) {
      window.__apnatvaCompanionActive = false;
      window.APNATVA_WakeControl?.resume?.();
      return;
    }

    state.sessionActive = true;
    state.history = [];
    state.silenceNudgeCount = 0;
    const myToken = ++state.turnToken;
    setOrbState("thinking");

    try {
      const res = await fetchWithTimeout(
        `/api/talk/greeting?lang=${encodeURIComponent(state.lang)}`,
        { cache: "no-store" }
      );
      const data = await res.json();
      if (myToken !== state.turnToken || !state.sessionActive) return;

      if (res.ok && data.ok && data.reply) {
        if (data.friendly_name) {
          state.friendlyName = data.friendly_name;
          if (livePresenceLabel) {
            livePresenceLabel.textContent = `For ${data.friendly_name}`;
          }
        }
        pushHistory("assistant", data.reply);
        speakReply(data.reply, data.reply_language || null, { token: myToken });
        return;
      }
    } catch (_) {}

    if (myToken === state.turnToken && state.sessionActive) {
      startListeningTurn(myToken);
    }
  }

  function handleOrbTap() {
    if (!state.sessionActive || state.orbState === "idle") {
      startSession();
      return;
    }
    if (state.orbState === "speaking") {
      // Interrupt immediately and switch straight to listening
      clearAllTimers();
      stopSpeech();
      state.silenceNudgeCount = 0;
      const myToken = ++state.turnToken;
      startListeningTurn(myToken);
    } else if (state.orbState === "listening" && state.hasSpoken) {
      stopRecordingAndSend();
    }
  }

  startTalkingBtn?.addEventListener("click", startSession);
  liveOrbBtn?.addEventListener("click", handleOrbTap);
  endCallBtn?.addEventListener("click", () => endSession());

  langButtons.forEach((btn) => {
    btn.addEventListener("click", async () => {
      const next = btn.dataset.lang;
      if (!COPY[next] || next === state.lang) return;
      state.lang = next;
      try {
        localStorage.setItem(STORAGE_KEY, next);
      } catch (_) {}
      applyLocalizedChrome();
      try {
        await fetch("/api/user/language", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ language_pref: next }),
        });
      } catch (_) {}
    });
  });

  if (supportsSpeech && typeof window.speechSynthesis.onvoiceschanged !== "undefined") {
    window.speechSynthesis.onvoiceschanged = () => window.speechSynthesis.getVoices();
  }

  window.addEventListener("beforeunload", () => {
    endSession();
    if (signalOrb) signalOrb.destroy();
  });

  // ------------------------------------------------------------------
  // Proactive Smart Pill Refill Poll (18s, only when orbState === 'idle')
  // ------------------------------------------------------------------
  let refillPollTimer = null;
  let userHasInteracted = false;
  let refillBannerEl = null;

  document.addEventListener("pointerdown", () => { userHasInteracted = true; }, { once: true, passive: true });
  document.addEventListener("keydown", () => { userHasInteracted = true; }, { once: true, passive: true });

  function showRefillBanner(alertObj) {
    if (!refillBannerEl) {
      refillBannerEl = document.createElement("button");
      refillBannerEl.type = "button";
      refillBannerEl.style.cssText =
        "position:fixed;top:76px;left:50%;transform:translateX(-50%);z-index:920;" +
        "display:inline-flex;align-items:center;gap:10px;padding:11px 18px;border-radius:999px;" +
        "border:1px solid #FDA4AF;background:#BE123C;color:#FFFFFF;font-family:inherit;" +
        "font-size:0.88rem;font-weight:700;cursor:pointer;" +
        "box-shadow:0 16px 36px -12px rgba(190,18,60,0.55);";
      document.body.appendChild(refillBannerEl);
    }
    refillBannerEl.textContent = "Tap to hear urgent medicine stock update";
    refillBannerEl.hidden = false;
    refillBannerEl.onclick = async () => {
      userHasInteracted = true;
      refillBannerEl.hidden = true;
      await triggerProactiveRefill(alertObj);
    };
  }

  async function triggerProactiveRefill(alertObj) {
    if (!alertObj || state.orbState !== "idle") return;
    if (refillBannerEl) refillBannerEl.hidden = true;
    state.pendingRefillAlert = alertObj;
    state.sessionActive = true;
    state.silenceNudgeCount = 0;
    const myToken = ++state.turnToken;
    await ensureMicrophone();
    pushHistory("assistant", alertObj.spoken_prompt);
    showActionPill({
      type: "emergency_alert",
      label: `${alertObj.medication_name} · ${alertObj.stock_count} left`,
    });
    speakReply(alertObj.spoken_prompt, alertObj.language || state.lang, { token: myToken });
  }

  async function pollPendingRefill() {
    if (document.hidden || state.orbState !== "idle" || state.pendingRefillAlert) return;
    try {
      const res = await fetch(`/api/refill/pending?lang=${encodeURIComponent(state.lang)}`, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (!data.ok || !data.pending) return;
      if (state.orbState !== "idle") return;
      if (userHasInteracted) {
        await triggerProactiveRefill(data.pending);
      } else {
        showRefillBanner(data.pending);
      }
    } catch (_) {}
  }

  refillPollTimer = setInterval(pollPendingRefill, 18000);
  setTimeout(pollPendingRefill, 2500);
  window.addEventListener("beforeunload", () => { if (refillPollTimer) clearInterval(refillPollTimer); });

  // Expose safe launcher for Hey Saathi wake-word + auto-start on ?auto_start=1
  window.__apnatvaStartTalkSession = startSession;
  if (new URLSearchParams(window.location.search).get("auto_start") === "1") {
    setTimeout(() => {
      if (!state.sessionActive) startSession();
    }, 220);
  }

  applyLocalizedChrome();
})();
