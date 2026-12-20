/**
 * APNATVA Caregiver 4-Step Setup Wizard — Strict Inline Validation
 * Enforces every required field per step, highlights invalid inputs in rose
 * (#BE123C), scrolls smoothly to the first error, and shows a spinner during submit.
 */

(function () {
  "use strict";

  const form = document.getElementById("onboardingForm");
  if (!form) return;

  let step = 1;
  const LABELS = {
    1: "Step 1 of 4 · Caregiver details (all required)",
    2: "Step 2 of 4 · Elder profile (all required)",
    3: "Step 3 of 4 · Initial approved medicines (at least 1)",
    4: "Step 4 of 4 · Initial daily routine tasks",
  };
  const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

  const subtitle = document.getElementById("onboardSubtitle");
  const stepperTrack = document.getElementById("stepperTrack");
  const stepperGlider = document.getElementById("stepperGlider");
  const stepperViewport = document.getElementById("stepperViewport");
  const prevBtn = document.getElementById("obPrevBtn");
  const nextBtn = document.getElementById("obNextBtn");
  const submitBtn = document.getElementById("obSubmitBtn");
  const medsWrap = document.getElementById("obMedsWrap");
  const tasksWrap = document.getElementById("obTasksWrap");
  const addMedBtn = document.getElementById("obAddMedBtn");
  const addTaskBtn = document.getElementById("obAddTaskBtn");
  const wizardContainer = document.getElementById("wizardContainer");
  const doneCard = document.getElementById("onboardingDoneCard");
  const doneLoginCode = document.getElementById("doneLoginCode");
  const donePin = document.getElementById("donePin");
  const doneCopyCodeBtn = document.getElementById("doneCopyCodeBtn");
  const doneCopyPinBtn = document.getElementById("doneCopyPinBtn");

  const SPRING =
    "linear(0, 0.0603, 0.2033, 0.3821, 0.5633, 0.7258, 0.8584, 0.9574, 1.0242, 1.0634, 1.0809, 1.0828, 1.0747, 1.0613, 1.046, 1.0313, 1.0186, 1.0085, 1.0012, 0.9965, 0.994, 0.9931, 0.9933, 0.9941, 0.9953, 0.9966, 0.9978, 0.9988, 1)";
  const SETTLE = "cubic-bezier(0.22, 1, 0.36, 1)";
  const springEase = () =>
    typeof CSS !== "undefined" && CSS.supports && CSS.supports("transition-timing-function", "linear(0, 1)")
      ? SPRING
      : "cubic-bezier(0.34, 1.4, 0.64, 1)";
  const prefersReduced = () =>
    window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const CHECK_SVG = `<span class="stepper__check"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 13l4 4L19 7"/></svg></span>`;
  let reached = 1;
  let gliderPlaced = false;
  let prevStepNum = 1;

  function esc(val) {
    const d = document.createElement("div");
    d.textContent = val == null ? "" : String(val);
    return d.innerHTML;
  }

  function clearErrors(scope = form) {
    scope.querySelectorAll(".is-invalid").forEach((el) => el.classList.remove("is-invalid"));
    scope.querySelectorAll(".field-error").forEach((el) => { el.textContent = ""; });
  }

  function setFieldError(id, msg) {
    const input = document.getElementById(id);
    const errEl = form.querySelector(`[data-err-for="${id}"]`);
    if (input) input.classList.add("is-invalid");
    if (errEl) errEl.textContent = msg;
    return input || errEl;
  }

  function setGroupError(key, msg) {
    const errEl = form.querySelector(`[data-err-for="${key}"]`);
    if (errEl) errEl.textContent = msg;
    return errEl;
  }

  function scrollToEl(el) {
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
      if (typeof el.focus === "function") el.focus({ preventScroll: true });
    }
  }

  function addMedRow(preset = {}) {
    const row = document.createElement("div");
    row.className = "dynamic-row";
    row.innerHTML = `
      <input class="form-input" data-field="medication_name" type="text" placeholder="Medicine name *" value="${esc(preset.name || "")}" />
      <input class="form-input" data-field="dosage" type="text" placeholder="Dosage *" value="${esc(preset.dosage || "")}" />
      <input class="form-input" data-field="scheduled_time" type="time" value="${esc(preset.time || "08:00")}" />
      <input class="form-input" data-field="instructions" type="text" placeholder="Instructions *" value="${esc(preset.inst || "")}" />
      <button type="button" class="btn-row-remove" aria-label="Remove medicine">×</button>
    `;
    row.querySelectorAll("input").forEach((inp) => {
      inp.addEventListener("input", () => inp.classList.remove("is-invalid"));
    });
    row.querySelector(".btn-row-remove").addEventListener("click", () => row.remove());
    medsWrap.appendChild(row);
  }

  function addTaskRow(preset = {}) {
    const row = document.createElement("div");
    row.className = "dynamic-row dynamic-row-task";
    row.innerHTML = `
      <input class="form-input" data-field="title" type="text" placeholder="Task title (e.g., Evening walk)" value="${esc(preset.title || "")}" />
      <input class="form-input" data-field="scheduled_time" type="time" value="${esc(preset.time || "")}" />
      <input class="form-input" data-field="notes" type="text" placeholder="Notes (optional)" value="${esc(preset.notes || "")}" />
      <button type="button" class="btn-row-remove" aria-label="Remove task">×</button>
    `;
    row.querySelectorAll("input").forEach((inp) => {
      inp.addEventListener("input", () => inp.classList.remove("is-invalid"));
    });
    row.querySelector(".btn-row-remove").addEventListener("click", () => row.remove());
    tasksWrap.appendChild(row);
  }

  function positionGlider(animate = true) {
    if (!stepperTrack || !stepperGlider) return;
    const activeSeg = document.querySelector(`[data-ob-dot="${step}"]`);
    if (!activeSeg) return;
    const ease = springEase();
    stepperGlider.style.transition =
      animate && !prefersReduced()
        ? `transform 520ms ${ease}, width 520ms ${ease}, height 520ms ${ease}, opacity 200ms ease`
        : "opacity 180ms ease";
    stepperGlider.style.transform = `translate3d(${activeSeg.offsetLeft}px, ${activeSeg.offsetTop}px, 0)`;
    stepperGlider.style.width = `${activeSeg.offsetWidth}px`;
    stepperGlider.style.height = `${activeSeg.offsetHeight}px`;
    stepperGlider.style.opacity = "1";
    gliderPlaced = true;
  }

  function animateCheck(badgeEl) {
    const path = badgeEl && badgeEl.querySelector("path");
    if (!path || typeof path.animate !== "function" || prefersReduced()) return;
    path.style.strokeDasharray = "24";
    path.animate([{ strokeDashoffset: 24 }, { strokeDashoffset: 0 }], {
      duration: 340,
      easing: SETTLE,
    });
  }

  function setStep(next, animate = true) {
    const direction = next >= prevStepNum ? 1 : -1;
    const leavingEl = document.querySelector(`.ob-step[data-ob-step="${prevStepNum}"]`);
    const incomingEl = document.querySelector(`.ob-step[data-ob-step="${next}"]`);
    const fromHeight = stepperViewport ? stepperViewport.offsetHeight : 0;

    step = next;
    if (step > reached) reached = step;
    subtitle.textContent = LABELS[step];

    document.querySelectorAll(".ob-step").forEach((el) => {
      el.hidden = Number(el.dataset.obStep) !== step;
    });

    if (animate && incomingEl && prevStepNum !== step && !prefersReduced() && typeof incomingEl.animate === "function") {
      const toHeight = stepperViewport ? stepperViewport.offsetHeight : 0;
      const ease = springEase();
      if (stepperViewport && Math.abs(fromHeight - toHeight) > 0.5) {
        stepperViewport.animate([{ height: `${fromHeight}px` }, { height: `${toHeight}px` }], {
          duration: 480,
          easing: ease,
        });
      }
      incomingEl.animate(
        [
          { transform: `translateX(${direction * 30}px)`, opacity: 0 },
          { transform: "none", opacity: 1 },
        ],
        { duration: 420, easing: SETTLE }
      );
      void leavingEl;
    }

    document.querySelectorAll("[data-ob-dot]").forEach((seg) => {
      const n = Number(seg.dataset.obDot);
      const status = n < step ? "complete" : n === step ? "active" : "upcoming";
      const prevStatus = seg.dataset.status;
      seg.dataset.status = status;
      seg.disabled = n > reached;
      if (n === step) seg.setAttribute("aria-current", "step");
      else seg.removeAttribute("aria-current");

      const badge = seg.querySelector(".stepper__badge");
      if (badge) {
        badge.dataset.status = status;
        if (status === "complete") {
          if (prevStatus !== "complete") {
            badge.innerHTML = CHECK_SVG;
            animateCheck(badge);
          }
        } else {
          badge.textContent = String(n);
        }
      }
      const title = seg.querySelector(".stepper__title");
      if (title) title.dataset.status = status;
    });

    if (prevBtn) {
      if (step <= 1) prevBtn.setAttribute("data-hidden", "");
      else prevBtn.removeAttribute("data-hidden");
      prevBtn.disabled = step <= 1;
    }
    nextBtn.hidden = step === 4;
    submitBtn.hidden = step !== 4;

    positionGlider(gliderPlaced && animate);
    prevStepNum = step;
  }

  // Allow clicking any reached indicator pill to jump back smoothly
  document.querySelectorAll("[data-ob-dot]").forEach((seg) => {
    seg.addEventListener("click", () => {
      const target = Number(seg.dataset.obDot);
      if (target === step || target > reached) return;
      clearErrors();
      setStep(target);
    });
  });

  if (stepperTrack && typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => positionGlider(false)).observe(stepperTrack);
  }

  function validateStep(n) {
    let firstErr = null;
    const mark = (el) => { if (!firstErr && el) firstErr = el; };

    if (n === 1) {
      const name = document.getElementById("cgName").value.trim();
      const email = document.getElementById("cgEmail").value.trim();
      const pass = document.getElementById("cgPassword").value;
      const rel = document.getElementById("cgRel").value.trim();
      const phone = document.getElementById("cgPhone").value.replace(/\D+/g, "");

      if (name.length < 2) mark(setFieldError("cgName", "Full name must be at least 2 characters."));
      if (!EMAIL_RE.test(email)) mark(setFieldError("cgEmail", "Enter a valid email address."));
      if (pass.length < 6) mark(setFieldError("cgPassword", "Password must be at least 6 characters."));
      if (!rel) mark(setFieldError("cgRel", "Relationship is required."));
      if (phone.length !== 10) mark(setFieldError("cgPhone", "Enter an exact 10-digit phone number."));
    }

    if (n === 2) {
      const elName = document.getElementById("elName").value.trim();
      const ageRaw = document.getElementById("elAge").value.trim();
      const ageNum = Number(ageRaw);
      const blood = document.getElementById("elBlood").value;
      const lang = document.getElementById("elLang").value;
      const emergency = document.getElementById("elEmergency").value.replace(/\D+/g, "");
      const pin = document.getElementById("elPin").value.trim();

      if (elName.length < 2) mark(setFieldError("elName", "Elder's full name must be at least 2 characters."));
      if (!ageRaw || !Number.isInteger(ageNum) || ageNum < 40 || ageNum > 120) {
        mark(setFieldError("elAge", "Age must be an integer between 40 and 120."));
      }
      if (!blood) mark(setFieldError("elBlood", "Select a blood group."));
      if (!lang) mark(setFieldError("elLang", "Select a language preference."));
      if (emergency.length !== 10) mark(setFieldError("elEmergency", "Enter an exact 10-digit emergency number."));
      if (pin && !/^\d{4}$/.test(pin)) mark(setFieldError("elPin", "Custom PIN must be exactly 4 numeric digits (0–9)."));
    }

    if (n === 3) {
      const rows = Array.from(medsWrap.querySelectorAll(".dynamic-row"));
      if (rows.length === 0) {
        mark(setGroupError("medicines", "Add at least 1 complete medicine."));
      } else {
        rows.forEach((row) => {
          const fName = row.querySelector('[data-field="medication_name"]');
          const fDose = row.querySelector('[data-field="dosage"]');
          const fTime = row.querySelector('[data-field="scheduled_time"]');
          const fInst = row.querySelector('[data-field="instructions"]');
          [fName, fDose, fTime, fInst].forEach((inp) => {
            if (!inp.value.trim()) {
              inp.classList.add("is-invalid");
              mark(inp);
            }
          });
        });
        if (firstErr) {
          setGroupError("medicines", "Every medicine row must include Name, Dosage, Time, and Instructions.");
        }
      }
    }

    if (n === 4) {
      const rows = Array.from(tasksWrap.querySelectorAll(".dynamic-row"));
      rows.forEach((row) => {
        const fTitle = row.querySelector('[data-field="title"]');
        const fTime = row.querySelector('[data-field="scheduled_time"]');
        const fNotes = row.querySelector('[data-field="notes"]');
        const hasAny = fTitle.value.trim() || fTime.value.trim() || fNotes.value.trim();
        if (hasAny) {
          if (!fTitle.value.trim()) { fTitle.classList.add("is-invalid"); mark(fTitle); }
          if (!fTime.value.trim()) { fTime.classList.add("is-invalid"); mark(fTime); }
        }
      });
      if (firstErr) {
        setGroupError("tasks", "Any added task row must include both Title and Scheduled Time.");
      }
    }

    if (firstErr) {
      scrollToEl(firstErr);
      return false;
    }
    return true;
  }

  // Clear inline error as soon as user edits field
  form.querySelectorAll("input, select").forEach((el) => {
    el.addEventListener("input", () => {
      el.classList.remove("is-invalid");
      const err = form.querySelector(`[data-err-for="${el.id}"]`);
      if (err) err.textContent = "";
    });
  });

  async function copy(val, label) {
    try {
      await navigator.clipboard.writeText(val);
      window.APNATVA_showToast(`${label} copied: ${val}`, "success");
    } catch (_) {
      window.APNATVA_showToast(`${label}: ${val}`, "neutral");
    }
  }

  nextBtn.addEventListener("click", () => {
    clearErrors();
    if (!validateStep(step)) return;
    setStep(Math.min(4, step + 1));
  });
  prevBtn.addEventListener("click", () => {
    clearErrors();
    setStep(Math.max(1, step - 1));
  });
  addMedBtn.addEventListener("click", () => addMedRow());
  addTaskBtn.addEventListener("click", () => addTaskRow());

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearErrors();
    for (const s of [1, 2, 3, 4]) {
      if (!validateStep(s)) {
        setStep(s);
        return;
      }
    }

    submitBtn.disabled = true;
    submitBtn.innerHTML = `<span class="btn-spinner" aria-hidden="true"></span><span>Creating…</span>`;

    const medicines = Array.from(medsWrap.querySelectorAll(".dynamic-row")).map((row) => ({
      medication_name: row.querySelector('[data-field="medication_name"]').value.trim(),
      dosage: row.querySelector('[data-field="dosage"]').value.trim(),
      scheduled_time: row.querySelector('[data-field="scheduled_time"]').value,
      instructions: row.querySelector('[data-field="instructions"]').value.trim(),
    }));

    const tasks = Array.from(tasksWrap.querySelectorAll(".dynamic-row"))
      .map((row) => ({
        title: row.querySelector('[data-field="title"]').value.trim(),
        scheduled_time: row.querySelector('[data-field="scheduled_time"]').value,
        notes: row.querySelector('[data-field="notes"]').value.trim(),
      }))
      .filter((t) => t.title && t.scheduled_time);

    const payload = {
      caregiver: {
        full_name: document.getElementById("cgName").value.trim(),
        email: document.getElementById("cgEmail").value.trim(),
        password: document.getElementById("cgPassword").value,
        relationship: document.getElementById("cgRel").value.trim(),
        phone: document.getElementById("cgPhone").value.replace(/\D+/g, ""),
      },
      elder: {
        full_name: document.getElementById("elName").value.trim(),
        display_name: document.getElementById("elNick").value.trim(),
        age: Number(document.getElementById("elAge").value),
        blood_group: document.getElementById("elBlood").value,
        language_pref: document.getElementById("elLang").value,
        emergency_contact_phone: document.getElementById("elEmergency").value.replace(/\D+/g, ""),
        pin: document.getElementById("elPin").value.trim(),
        medical_conditions: document.getElementById("elMedical").value.trim(),
      },
      medicines,
      tasks,
    };

    try {
      const res = await fetch("/api/caregiver/onboarding", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        if (data.field_errors) {
          let first = null;
          Object.entries(data.field_errors).forEach(([k, msg]) => {
            first = first || setFieldError(k, msg) || setGroupError(k, msg);
          });
          scrollToEl(first);
        }
        throw new Error(data.error || "Setup failed");
      }

      doneLoginCode.textContent = data.login_code;
      donePin.textContent = data.temp_password;
      doneCopyCodeBtn.onclick = () => copy(data.login_code, "Login ID");
      doneCopyPinBtn.onclick = () => copy(data.temp_password, "PIN");
      wizardContainer.hidden = true;
      doneCard.hidden = false;
      window.APNATVA_showToast("Family Account Ready!", "success");
    } catch (err) {
      window.APNATVA_showToast(err.message, "error");
    } finally {
      submitBtn.disabled = false;
      submitBtn.innerHTML = `<span>Complete Setup</span><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 13l4 4L19 7"/></svg>`;
    }
  });

  addMedRow({ name: "", dosage: "", time: "08:00", inst: "" });
  addTaskRow({ title: "", time: "", notes: "" });
  setStep(1, false);
})();
