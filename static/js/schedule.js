/**
 * APNATVA Phase 3 — Elderly Schedule View (/elderly/schedule)
 * Clean chronological timeline of approved daily tasks & upcoming doctor visits.
 * Features big Listen (Web Speech TTS) and Done / Undo toggles for tasks.
 */

(function () {
  "use strict";

  const STORAGE_KEY = "apnatva_language_pref";
  const boot = window.APNATVA_SCHED_BOOT || {};

  const COPY = {
    english: {
      home: "Home",
      title: "Today's Schedule",
      sub: "Your approved daily routine and upcoming doctor visits.",
      listen: "Listen",
      stop: "Stop",
      done: "Done",
      undo: "Undo",
      completed: "Completed ✓",
      visitTag: "Doctor Visit",
      taskTag: "Daily Task",
      emptyTitle: "All clear for now!",
      emptySub: "Your caregiver will add daily tasks and doctor visits here.",
      locale: "en-IN",
    },
    hindi: {
      home: "होम",
      title: "आज की दिनचर्या",
      sub: "आपके स्वीकृत दैनिक कार्य और आगामी डॉक्टर मुलाकातें।",
      listen: "सुनें",
      stop: "रोकें",
      done: "हो गया",
      undo: "वापस बदलें",
      completed: "पूरा हुआ ✓",
      visitTag: "डॉक्टर मुलाकात",
      taskTag: "दैनिक कार्य",
      emptyTitle: "अभी सब खाली और शांत है!",
      emptySub: "आपके देखभालकर्ता यहाँ दैनिक कार्य और डॉक्टर अपॉइंटमेंट जोड़ेंगे।",
      locale: "hi-IN",
    },
    hinglish: {
      home: "Home",
      title: "Today's Schedule",
      sub: "Aapki daily routine aur upcoming doctor visits.",
      listen: "Listen",
      stop: "Stop",
      done: "Done",
      undo: "Undo",
      completed: "Completed ✓",
      visitTag: "Doctor Visit",
      taskTag: "Daily Task",
      emptyTitle: "Abhi koi task add nahi hua hai",
      emptySub: "Aapke caregiver yahan daily tasks aur doctor visits add karenge.",
      locale: "hi-IN",
    },
  };

  let lang = localStorage.getItem(STORAGE_KEY) || boot.defaultLang || "hinglish";
  if (!COPY[lang]) lang = "hinglish";
  let tasks = [];
  let appointments = [];
  let speakingKey = null;

  const schedBackLabel = document.getElementById("schedBackLabel");
  const schedTitle = document.getElementById("schedTitle");
  const schedSubtitle = document.getElementById("schedSubtitle");
  const timeline = document.getElementById("scheduleTimeline");
  const langBtns = document.querySelectorAll(".lang-btn");

  const supportsSpeech =
    typeof window !== "undefined" && "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;

  function c() { return COPY[lang] || COPY.hinglish; }

  function formatWhen(iso) {
    if (!iso) return "Today";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString("en-IN", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: true });
  }

  function stopSpeak() {
    if (supportsSpeech) window.speechSynthesis.cancel();
    speakingKey = null;
    render();
  }

  function speakItem(key, text) {
    if (!supportsSpeech) {
      window.APNATVA_showToast("Voice playback isn't supported in this browser.", "error");
      return;
    }
    if (speakingKey === key) {
      stopSpeak();
      return;
    }
    stopSpeak();
    const u = new SpeechSynthesisUtterance(text);
    u.lang = c().locale;
    u.rate = 0.94;
    const voices = window.speechSynthesis.getVoices() || [];
    const prefix = u.lang.toLowerCase().split("-")[0];
    const match = voices.find((v) => v.lang && v.lang.toLowerCase().startsWith(prefix)) || voices[0];
    if (match) u.voice = match;
    speakingKey = key;
    render();
    u.onend = () => { if (speakingKey === key) { speakingKey = null; render(); } };
    u.onerror = () => { if (speakingKey === key) { speakingKey = null; render(); } };
    window.speechSynthesis.speak(u);
  }

  function render() {
    const copy = c();
    schedBackLabel.textContent = copy.home;
    schedTitle.textContent = copy.title;
    schedSubtitle.textContent = copy.sub;
    langBtns.forEach((b) => {
      const active = b.dataset.lang === lang;
      b.classList.toggle("is-active", active);
      b.setAttribute("aria-pressed", String(active));
    });

    const items = [];
    tasks.forEach((t) => items.push({ kind: "task", sort: t.due_at || "", data: t }));
    appointments.forEach((a) => items.push({ kind: "appointment", sort: a.appointment_at || "", data: a }));
    items.sort((a, b) => a.sort.localeCompare(b.sort));

    if (items.length === 0) {
      timeline.innerHTML = `<div class="surface-card empty-state"><h3>${copy.emptyTitle}</h3><p>${copy.emptySub}</p></div>`;
      return;
    }

    timeline.innerHTML = "";
    items.forEach((entry) => {
      const card = document.createElement("article");
      const key = `${entry.kind}-${entry.data.id}`;
      const isSpeaking = speakingKey === key;

      if (entry.kind === "task") {
        const t = entry.data;
        const isDone = t.status === "completed";
        card.className = `timeline-card ${isDone ? "is-done" : ""}`;
        const speakText = `${t.title}. ${formatWhen(t.due_at)}. ${t.description || ""}`;

        card.innerHTML = `
          <div class="med-top">
            <div class="med-pills">
              <span class="time-pill">🕒 ${formatWhen(t.due_at)}</span>
              <span class="chip chip-unconfirmed">${copy.taskTag}</span>
            </div>
            <button type="button" class="btn-listen ${isSpeaking ? "is-speaking" : ""}">
              ${isSpeaking ? `⏹️ ${copy.stop}` : `🔊 ${copy.listen}`}
            </button>
          </div>
          <h3 class="med-name">${t.title}</h3>
          ${t.description ? `<p class="med-inst">${t.description}</p>` : ""}
          <div class="med-done-bar ${isDone ? "is-confirmed" : ""}" style="margin-top: 18px; border: 1px solid var(--border-hairline);">
            <span class="med-done-title" style="color: ${isDone ? "var(--emerald)" : "var(--text-muted)"};">
              ${isDone ? copy.completed : "Pending today"}
            </span>
            <button type="button" class="${isDone ? "btn-undo" : "btn-med btn-taken"}" style="${isDone ? "" : "min-height: 52px; font-size: 1.05rem; padding: 10px 22px;"}">
              ${isDone ? `↩️ ${copy.undo}` : `✅ ${copy.done}`}
            </button>
          </div>
        `;
        card.querySelector(".btn-listen").addEventListener("click", () => speakItem(key, speakText));
        card.querySelector(".med-done-bar button").addEventListener("click", () => toggleTask(t.id));
      } else {
        const a = entry.data;
        card.className = "timeline-card is-appointment";
        const speakText = `Doctor visit with ${a.doctor_name}, ${a.specialty}, on ${formatWhen(a.appointment_at)}. ${a.clinic_name || ""}. ${a.notes || ""}`;
        card.innerHTML = `
          <div class="med-top">
            <div class="med-pills">
              <span class="time-pill" style="background: var(--lavender-bg); color: var(--lavender);">🩺 ${formatWhen(a.appointment_at)}</span>
              <span class="chip chip-medicine_query">${copy.visitTag}</span>
            </div>
            <button type="button" class="btn-listen ${isSpeaking ? "is-speaking" : ""}">
              ${isSpeaking ? `⏹️ ${copy.stop}` : `🔊 ${copy.listen}`}
            </button>
          </div>
          <h3 class="med-name">${a.doctor_name}</h3>
          <p class="med-purpose">${a.specialty}${a.clinic_name ? ` · ${a.clinic_name}` : ""}</p>
          ${a.notes ? `<p class="med-inst">${a.notes}</p>` : ""}
        `;
        card.querySelector(".btn-listen").addEventListener("click", () => speakItem(key, speakText));
      }
      timeline.appendChild(card);
    });
  }

  async function loadSchedule() {
    try {
      const data = await window.APNATVA_fetchJSON("/api/schedule");
      tasks = data.tasks || [];
      appointments = data.appointments || [];
      render();
    } catch (err) {
      window.APNATVA_showToast(err.message || "Could not load schedule.", "error");
    }
  }

  async function toggleTask(id) {
    try {
      const res = await fetch(`/api/tasks/${id}/toggle`, { method: "POST" });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Failed");
      window.APNATVA_showToast(data.message, "success");
      await loadSchedule();
    } catch (err) {
      window.APNATVA_showToast(err.message, "error");
    }
  }

  langBtns.forEach((btn) => {
    btn.addEventListener("click", async () => {
      const next = btn.dataset.lang;
      if (!COPY[next] || next === lang) return;
      stopSpeak();
      lang = next;
      localStorage.setItem(STORAGE_KEY, next);
      render();
      try {
        await fetch("/api/user/language", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ language_pref: next }),
        });
      } catch (_) {}
    });
  });

  window.addEventListener("beforeunload", stopSpeak);
  window.addEventListener("apnatva:elder-notification", () => loadSchedule());
  render();
  loadSchedule();
})();
