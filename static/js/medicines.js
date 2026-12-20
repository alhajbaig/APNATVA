/**
 * APNATVA Feature 1 — Elderly Medicine Reminders (v2)
 * Dynamic profile salutation, live adherence progress, trilingual UI & TTS,
 * Yes/Skip/Undo, and non-blocking toast confirmations.
 */

(function () {
  "use strict";

  const STORAGE_KEY = "apnatva_language_pref";
  const boot = window.APNATVA_ELDERLY_BOOT || {};

  const I18N = {
    english: {
      home: "Home",
      greeting: (name) => `Namaste, ${name}`,
      subtitle: "Your caregiver-approved medicine reminders for today.",
      dueNow: "Due Now",
      listen: "Listen",
      stop: "Stop",
      yesTaken: "Yes, Taken",
      skipLater: "Skip / Later",
      undo: "Undo",
      takenTitle: "Taken ✓",
      skippedTitle: "Skipped for now",
      takenAt: (time) => `Marked taken at ${time}`,
      skippedAt: (time, cg) => `Skipped at ${time} · ${cg} notified`,
      approvedBy: (name) => `Approved by ${name}`,
      progressHeadline: (done, total) => `${done} of ${total} medicines taken today`,
      progressDone: "Wonderful! All approved medicines for today are taken.",
      progressLeft: (n) => (n === 1 ? "Just 1 medicine remaining today." : `${n} medicines remaining today.`),
      progressReviewed: "Every medicine for today has been reviewed.",
      emptyTitle: "No approved medicines yet",
      emptyText: "Your caregiver can add and approve medicines from the Command Center.",
      toastConfirmed: (med) => `Saved! ${med} marked as taken.`,
      toastSkipped: (cg) => `Saved! ${cg} has been notified.`,
      toastUndo: (med) => `${med} moved back to pending.`,
      toastError: "Could not save right now. Please try again.",
      locale: "en-IN",
      speak: (med, name) =>
        `${name}, it is time for ${med.medication_name} at ${med.scheduled_time_label.replace(/^0/, "")}. ${med.instructions}.`,
    },
    hindi: {
      home: "होम",
      greeting: (name) => `नमस्ते, ${name}`,
      subtitle: "आज की देखभालकर्ता द्वारा स्वीकृत दवाइयाँ आराम से लें।",
      dueNow: "अभी का समय",
      listen: "सुनें",
      stop: "रोकें",
      yesTaken: "हाँ, ले ली",
      skipLater: "बाद में / छोड़ें",
      undo: "वापस बदलें",
      takenTitle: "दवा ले ली ✓",
      skippedTitle: "अभी छोड़ दी गई",
      takenAt: (time) => `${time} बजे ली गई`,
      skippedAt: (time, cg) => `${time} बजे छोड़ी गई · ${cg} को सूचित किया गया`,
      approvedBy: (name) => `${name} द्वारा स्वीकृत`,
      progressHeadline: (done, total) => `आज ${total} में से ${done} दवाइयाँ ली जा चुकी हैं`,
      progressDone: "बहुत अच्छा! आज की सभी दवाइयाँ पूरी हो गईं।",
      progressLeft: (n) => `आज ${n} दवाइयाँ और बाकी हैं।`,
      progressReviewed: "आज की सभी दवाइयों की स्थिति दर्ज हो चुकी है।",
      emptyTitle: "अभी कोई स्वीकृत दवा नहीं है",
      emptyText: "आपके देखभालकर्ता कमांड सेंटर से दवाइयाँ जोड़ और स्वीकृत कर सकते हैं।",
      toastConfirmed: (med) => `सहेजा गया! ${med} ले ली दर्ज हुई।`,
      toastSkipped: (cg) => `सहेजा गया! ${cg} को सूचना भेज दी गई है।`,
      toastUndo: (med) => `${med} फिर से बाकी सूची में आ गई।`,
      toastError: "अभी सहेजा नहीं जा सका। कृपया फिर कोशिश करें।",
      locale: "hi-IN",
      speak: (med, name) =>
        `${name}, ${med.scheduled_time_label.replace(/^0/, "").replace(/\s*(AM|PM)$/i, "")} बजे ${med.medication_name} लेनी है। ${med.instructions_hi || med.instructions}.`,
    },
    hinglish: {
      home: "Home",
      greeting: (name) => `Namaste, ${name}`,
      subtitle: "Aaj ki dawaiyaan aaram se aur samay par lein.",
      dueNow: "Due Now",
      listen: "Listen",
      stop: "Stop",
      yesTaken: "Yes, Taken",
      skipLater: "Skip / Later",
      undo: "Undo",
      takenTitle: "Taken ✓",
      skippedTitle: "Skipped / Later",
      takenAt: (time) => `${time} baje li gayi`,
      skippedAt: (time, cg) => `${time} baje skip ki · ${cg} ko bata diya gaya`,
      approvedBy: (name) => `Approved by ${name}`,
      progressHeadline: (done, total) => `${done} of ${total} medicines taken today`,
      progressDone: "Bahut badhiya! Aaj ki saari dawaiyaan ho gayi.",
      progressLeft: (n) => (n === 1 ? "Bas 1 dawai aur baaki hai." : `${n} dawaiyaan baaki hain aaj ke liye.`),
      progressReviewed: "Aaj ki sabhi dawaiyon ka status save ho gaya.",
      emptyTitle: "Abhi koi dawai add nahi hui hai",
      emptyText: "Aapke caregiver Command Center se dawai add aur approve kar sakte hain.",
      toastConfirmed: (med) => `Saved! ${med} le li mark ho gayi.`,
      toastSkipped: (cg) => `Saved! ${cg} has been notified.`,
      toastUndo: (med) => `${med} wapas pending ho gayi.`,
      toastError: "Save nahi ho paaya. Please dobara try karein.",
      locale: "hi-IN",
      speak: (med, name) =>
        `${name}, ${med.scheduled_time_label.replace(/^0/, "").replace(/\s*(AM|PM)$/i, "")} baje ${med.medication_name} leni hai. ${med.instructions_hinglish || med.instructions}.`,
    },
  };

  const state = {
    lang: getInitialLang(),
    firstName: boot.firstName || "Ji",
    primaryCaregiver: boot.primaryCaregiver || "your caregiver",
    medicines: [],
    summary: { total: 0, confirmed: 0, skipped: 0, unconfirmed: 0, progress_percent: 0 },
    speakingId: null,
    savingIds: new Set(),
  };

  const supportsSpeech =
    typeof window !== "undefined" && "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;

  const backDashLabel = document.getElementById("backDashLabel");
  const medGreetingTitle = document.getElementById("medGreetingTitle");
  const medGreetingSub = document.getElementById("medGreetingSub");
  const progressHeadline = document.getElementById("progressHeadline");
  const progressSub = document.getElementById("progressSub");
  const progressPill = document.getElementById("progressPill");
  const progressTrack = document.getElementById("progressTrack");
  const progressFill = document.getElementById("progressFill");
  const medicationsList = document.getElementById("medicationsList");
  const langButtons = document.querySelectorAll(".lang-btn");

  function getInitialLang() {
    try {
      const stored = localStorage.getItem(STORAGE_KEY);
      if (stored && I18N[stored]) return stored;
    } catch (_) {}
    return I18N[boot.defaultLang] ? boot.defaultLang : "hinglish";
  }

  function salutation() {
    return state.lang === "hindi" ? `${state.firstName} जी` : `${state.firstName} Ji`;
  }

  function t() {
    return I18N[state.lang] || I18N.hinglish;
  }

  function formatTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: true });
  }

  function findDueId() {
    const unconfirmed = state.medicines.filter((m) => m.last_taken_status === "unconfirmed");
    if (!unconfirmed.length) return null;
    const now = new Date();
    const nowMin = now.getHours() * 60 + now.getMinutes();
    const match = unconfirmed.find((m) => {
      const [h, min] = (m.scheduled_time || "00:00").split(":").map(Number);
      return h * 60 + min <= nowMin + 60;
    });
    return (match || unconfirmed[0]).id;
  }

  function getInstruction(med) {
    if (state.lang === "hindi") return med.instructions_hi || med.instructions;
    if (state.lang === "hinglish") return med.instructions_hinglish || med.instructions;
    return med.instructions;
  }

  function pickVoice(targetLocale) {
    if (!supportsSpeech) return null;
    const voices = window.speechSynthesis.getVoices() || [];
    const low = targetLocale.toLowerCase();
    const prefix = low.split("-")[0];
    return (
      voices.find((v) => v.lang && v.lang.toLowerCase() === low) ||
      voices.find((v) => v.lang && v.lang.toLowerCase().startsWith(prefix)) ||
      voices.find((v) => v.lang && v.lang.toLowerCase() === "en-in") ||
      voices.find((v) => v.lang && v.lang.toLowerCase().startsWith("en")) ||
      voices[0] ||
      null
    );
  }

  function stopSpeaking() {
    if (supportsSpeech) window.speechSynthesis.cancel();
    state.speakingId = null;
    refreshListenButtons();
  }

  function speakReminder(med) {
    if (!supportsSpeech) {
      window.APNATVA_showToast("Voice playback isn't supported in this browser.", "error");
      return;
    }
    if (state.speakingId === med.id) {
      stopSpeaking();
      return;
    }
    stopSpeaking();

    const copy = t();
    const utterance = new SpeechSynthesisUtterance(copy.speak(med, salutation()));
    utterance.lang = copy.locale;
    utterance.rate = 0.94;
    utterance.pitch = 1.02;
    const voice = pickVoice(copy.locale);
    if (voice) utterance.voice = voice;

    state.speakingId = med.id;
    refreshListenButtons();

    utterance.onend = () => {
      if (state.speakingId === med.id) {
        state.speakingId = null;
        refreshListenButtons();
      }
    };
    utterance.onerror = () => {
      if (state.speakingId === med.id) {
        state.speakingId = null;
        refreshListenButtons();
      }
    };
    window.speechSynthesis.speak(utterance);
  }

  function refreshListenButtons() {
    const copy = t();
    document.querySelectorAll(".btn-listen").forEach((btn) => {
      const id = Number(btn.dataset.medId);
      const active = state.speakingId === id;
      btn.classList.toggle("is-speaking", active);
      btn.setAttribute("aria-pressed", String(active));
      btn.innerHTML = active
        ? `<span class="wave-bars" aria-hidden="true"><span class="wave-bar"></span><span class="wave-bar"></span><span class="wave-bar"></span></span><span>${copy.stop}</span>`
        : `<span aria-hidden="true">🔊</span><span>${copy.listen}</span>`;
    });
  }

  function renderHeader() {
    const copy = t();
    if (backDashLabel) backDashLabel.textContent = copy.home;
    if (medGreetingTitle) medGreetingTitle.textContent = copy.greeting(salutation());
    if (medGreetingSub) medGreetingSub.textContent = copy.subtitle;

    const { total, confirmed, unconfirmed, progress_percent } = state.summary;
    const pct = Number.isFinite(progress_percent) ? progress_percent : 0;

    if (progressHeadline) {
      progressHeadline.textContent =
        total > 0 ? copy.progressHeadline(confirmed, total) : copy.emptyTitle;
    }
    if (progressSub) {
      if (total === 0) progressSub.textContent = copy.emptyText;
      else if (confirmed === total) progressSub.textContent = copy.progressDone;
      else if (unconfirmed === 0) progressSub.textContent = copy.progressReviewed;
      else progressSub.textContent = copy.progressLeft(unconfirmed);
    }
    if (progressPill) progressPill.textContent = `${confirmed} / ${total}`;
    if (progressFill) progressFill.style.width = `${pct}%`;
    if (progressTrack) progressTrack.setAttribute("aria-valuenow", String(pct));

    langButtons.forEach((btn) => {
      const active = btn.dataset.lang === state.lang;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
  }

  function renderList() {
    if (!medicationsList) return;
    const copy = t();

    if (state.medicines.length === 0) {
      medicationsList.innerHTML = "";
      const box = document.createElement("div");
      box.className = "surface-card empty-state";
      box.innerHTML = `<h3></h3><p></p>`;
      box.querySelector("h3").textContent = copy.emptyTitle;
      box.querySelector("p").textContent = copy.emptyText;
      medicationsList.appendChild(box);
      return;
    }

    const dueId = findDueId();
    medicationsList.innerHTML = "";

    state.medicines.forEach((med) => {
      const status = med.last_taken_status;
      const isDue = status === "unconfirmed" && med.id === dueId;
      const card = document.createElement("article");
      card.className = "med-card";
      if (isDue) card.classList.add("is-due");
      if (status === "confirmed") card.classList.add("is-confirmed");
      if (status === "skipped") card.classList.add("is-skipped");
      if (state.savingIds.has(med.id)) card.classList.add("is-saving");

      const top = document.createElement("div");
      top.className = "med-top";

      const pills = document.createElement("div");
      pills.className = "med-pills";

      const timePill = document.createElement("span");
      timePill.className = "time-pill";
      timePill.textContent = med.scheduled_time_label;
      pills.appendChild(timePill);

      if (isDue) {
        const due = document.createElement("span");
        due.className = "due-pill";
        due.innerHTML = `<span class="due-dot" aria-hidden="true"></span>`;
        due.appendChild(document.createTextNode(copy.dueNow));
        pills.appendChild(due);
      }

      const listenBtn = document.createElement("button");
      listenBtn.type = "button";
      listenBtn.className = "btn-listen";
      listenBtn.dataset.medId = String(med.id);
      const isSpeaking = state.speakingId === med.id;
      listenBtn.classList.toggle("is-speaking", isSpeaking);
      listenBtn.setAttribute("aria-pressed", String(isSpeaking));
      listenBtn.innerHTML = isSpeaking
        ? `<span class="wave-bars" aria-hidden="true"><span class="wave-bar"></span><span class="wave-bar"></span><span class="wave-bar"></span></span><span>${copy.stop}</span>`
        : `<span aria-hidden="true">🔊</span><span>${copy.listen}</span>`;
      listenBtn.addEventListener("click", () => speakReminder(med));

      top.appendChild(pills);
      top.appendChild(listenBtn);
      card.appendChild(top);

      const nameEl = document.createElement("h3");
      nameEl.className = "med-name";
      nameEl.textContent = med.medication_name;
      card.appendChild(nameEl);

      const purposeEl = document.createElement("p");
      purposeEl.className = "med-purpose";
      purposeEl.textContent = `${med.purpose}${med.dosage ? ` · ${med.dosage}` : ""}`;
      card.appendChild(purposeEl);

      const instEl = document.createElement("p");
      instEl.className = "med-inst";
      instEl.textContent = getInstruction(med);
      card.appendChild(instEl);

      const trust = document.createElement("div");
      trust.className = "trust-badge";
      trust.textContent = `✓ ${copy.approvedBy(med.approved_by_first_name || state.primaryCaregiver)}`;
      card.appendChild(trust);

      if (med.stock_count !== null && med.stock_count !== undefined) {
        const sc = Number(med.stock_count);
        const th = Number(med.low_stock_threshold ?? 3);
        const low = sc <= th;
        const stockPill = document.createElement("span");
        stockPill.className = `chip ${low ? "chip-err" : "chip-ok"} tabular`;
        stockPill.style.cssText = "align-self:flex-start; margin-top:6px; font-size:0.78rem;";
        stockPill.textContent =
          sc === 0
            ? state.lang === "hindi" ? "दवाई खत्म हो गई (0)" : "Out of stock (0 left)"
            : low
            ? state.lang === "hindi" ? `कम स्टॉक: ${sc} गोली बची` : `Low stock: ${sc} left`
            : state.lang === "hindi" ? `${sc} गोली बची है` : `${sc} tablets left`;
        card.appendChild(stockPill);
      }

      if (status === "unconfirmed") {
        const actions = document.createElement("div");
        actions.className = "med-actions";

        const yesBtn = document.createElement("button");
        yesBtn.type = "button";
        yesBtn.className = "btn-med btn-taken";
        yesBtn.textContent = `✅ ${copy.yesTaken}`;
        yesBtn.addEventListener("click", () => respond(med.id, "confirmed"));

        const skipBtn = document.createElement("button");
        skipBtn.type = "button";
        skipBtn.className = "btn-med btn-skip";
        skipBtn.textContent = `⏭️ ${copy.skipLater}`;
        skipBtn.addEventListener("click", () => respond(med.id, "skipped"));

        actions.appendChild(yesBtn);
        actions.appendChild(skipBtn);
        card.appendChild(actions);
      } else {
        const bar = document.createElement("div");
        bar.className = `med-done-bar ${status === "confirmed" ? "is-confirmed" : "is-skipped"}`;

        const textWrap = document.createElement("div");
        const title = document.createElement("div");
        title.className = "med-done-title";
        title.textContent = status === "confirmed" ? copy.takenTitle : copy.skippedTitle;

        const time = document.createElement("div");
        time.className = "med-done-time";
        const formatted = formatTime(med.last_taken_at) || med.scheduled_time_label;
        time.textContent =
          status === "confirmed"
            ? copy.takenAt(formatted)
            : copy.skippedAt(formatted, state.primaryCaregiver);

        textWrap.appendChild(title);
        textWrap.appendChild(time);

        const undoBtn = document.createElement("button");
        undoBtn.type = "button";
        undoBtn.className = "btn-undo";
        undoBtn.textContent = `↩️ ${copy.undo}`;
        undoBtn.addEventListener("click", () => respond(med.id, "unconfirmed"));

        bar.appendChild(textWrap);
        bar.appendChild(undoBtn);
        card.appendChild(bar);
      }

      medicationsList.appendChild(card);
    });
  }

  function renderAll() {
    renderHeader();
    renderList();
  }

  async function fetchMedicines() {
    try {
      const res = await fetch("/api/medicines", { cache: "no-store" });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Failed to load");

      state.medicines = Array.isArray(data.medicines) ? data.medicines : [];
      state.summary = data.summary || state.summary;
      if (data.primary_caregiver?.full_name) {
        state.primaryCaregiver = data.primary_caregiver.full_name.split(/\s+/)[0];
      }
      renderAll();
    } catch (err) {
      console.error(err);
      window.APNATVA_showToast("Unable to load reminders. Please refresh.", "error");
    }
  }

  async function respond(medId, status) {
    if (state.savingIds.has(medId)) return;
    stopSpeaking();
    state.savingIds.add(medId);
    renderList();

    try {
      const res = await fetch(`/api/medicines/${medId}/respond`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Request failed");

      const idx = state.medicines.findIndex((m) => m.id === medId);
      if (idx !== -1 && data.medicine) state.medicines[idx] = data.medicine;
      if (data.summary) state.summary = data.summary;
      if (data.primary_caregiver_name) state.primaryCaregiver = data.primary_caregiver_name;

      const copy = t();
      const medName = data.medicine?.medication_name || "Medicine";
      if (status === "confirmed") {
        window.APNATVA_showToast(copy.toastConfirmed(medName), "success");
        showTakenWheelAnimation(data.medicine);
      } else if (status === "skipped") {
        window.APNATVA_showToast(copy.toastSkipped(state.primaryCaregiver), "amber");
      } else {
        window.APNATVA_showToast(copy.toastUndo(medName), "neutral");
      }
    } catch (err) {
      console.error(err);
      window.APNATVA_showToast(t().toastError, "error");
    } finally {
      state.savingIds.delete(medId);
      renderAll();
    }
  }

  // React Bits <TimeWheel /> — smooth "Medicine Taken" time-roll animation
  let takenWheelInstance = null;
  let takenWheelHideTimer = null;

  function toHHMM(iso) {
    const d = iso ? new Date(iso) : new Date();
    if (Number.isNaN(d.getTime())) {
      const n = new Date();
      return `${String(n.getHours()).padStart(2, "0")}:${String(n.getMinutes()).padStart(2, "0")}`;
    }
    return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  }

  function hideTakenWheel() {
    const ov = document.getElementById("takenWheelOverlay");
    if (ov) ov.hidden = true;
    if (takenWheelHideTimer) {
      clearTimeout(takenWheelHideTimer);
      takenWheelHideTimer = null;
    }
  }

  function showTakenWheelAnimation(med) {
    const ov = document.getElementById("takenWheelOverlay");
    const mount = document.getElementById("takenWheelMount");
    if (!ov || !mount || typeof window.createTimeWheel !== "function") return;

    const titleEl = document.getElementById("takenWheelTitle");
    const medEl = document.getElementById("takenWheelMedName");
    const capEl = document.getElementById("takenWheelCaption");
    const doneBtn = document.getElementById("takenWheelDoneBtn");

    const schedHHMM = (med && med.scheduled_time) ? String(med.scheduled_time).slice(0, 5) : toHHMM();
    const actualHHMM = toHHMM(med && med.last_taken_at);
    const actualLabel = formatTime(med && med.last_taken_at) || actualHHMM;

    const headings = {
      english: { title: "Dose Confirmed!", cap: `Logged at ${actualLabel}`, done: "Done" },
      hindi: { title: "दवाई ले ली गई!", cap: `${actualLabel} पर दर्ज हुआ`, done: "ठीक है" },
      hinglish: { title: "Dawai Le Li Gayi!", cap: `${actualLabel} par logged`, done: "Done" },
    };
    const h = headings[state.lang] || headings.hinglish;

    if (titleEl) titleEl.textContent = h.title;
    if (medEl) medEl.textContent = med ? `${med.medication_name} · ${med.dosage}` : "Medicine";
    if (capEl) capEl.textContent = h.cap;
    if (doneBtn) doneBtn.textContent = h.done;

    if (!takenWheelInstance) {
      takenWheelInstance = window.createTimeWheel(mount, {
        defaultValue: schedHHMM,
        format: "12h",
        minuteStep: 1,
        visibleRows: 3,
        rowHeight: 44,
        fontSize: 25,
        settle: 0.72,
        surfaceColor: "#ECFDF5",
        selectionColor: "#FFFFFF",
        inkColor: "#065F46",
        disabled: true,
        ariaLabel: "Confirmed medicine time",
      });
    } else {
      takenWheelInstance.setValue(schedHHMM, { animate: false });
    }

    ov.hidden = false;

    // Gentle spring roll from scheduled time → exact actual time taken
    requestAnimationFrame(() => {
      setTimeout(() => {
        takenWheelInstance?.setValue(actualHHMM, { animate: true, dur: 0.85 });
      }, 140);
    });

    if (takenWheelHideTimer) clearTimeout(takenWheelHideTimer);
    takenWheelHideTimer = setTimeout(hideTakenWheel, 2800);
  }

  document.getElementById("takenWheelDoneBtn")?.addEventListener("click", hideTakenWheel);
  document.getElementById("takenWheelOverlay")?.addEventListener("click", (e) => {
    if (e.target.id === "takenWheelOverlay") hideTakenWheel();
  });

  window.addEventListener("apnatva:elder-notification", (e) => {
    const t = (e.detail && e.detail.notif_type) || "";
    if (t === "medicine_added" || t === "medicine_updated" || t === "draft_approved") fetchMedicines();
  });
  // Keep elderly medicines list live-synced when caregiver sets a dose pending/approved/deleted
  setInterval(() => {
    if (!document.hidden) fetchMedicines();
  }, 5000);

  langButtons.forEach((btn) => {
    btn.addEventListener("click", async () => {
      const lang = btn.dataset.lang;
      if (!lang || !I18N[lang] || lang === state.lang) return;
      stopSpeaking();
      state.lang = lang;
      try {
        localStorage.setItem(STORAGE_KEY, lang);
      } catch (_) {}
      renderAll();
      try {
        await fetch("/api/user/language", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ language_pref: lang }),
        });
      } catch (_) {}
    });
  });

  if (supportsSpeech && typeof window.speechSynthesis.onvoiceschanged !== "undefined") {
    window.speechSynthesis.onvoiceschanged = () => window.speechSynthesis.getVoices();
  }
  window.addEventListener("beforeunload", stopSpeaking);

  renderHeader();
  fetchMedicines();
})();
