/**
 * APNATVA CodeSlots — Vanilla JS port of React Bits <CodeSlots />.
 * Features:
 * - Spring-animated digit landing & staggered cascade (paste / auto-fill / drain)
 * - Active blinking caret gliding smoothly across empty slots
 * - status='error': horizontal shake + right-to-left cascade drain & auto-reset
 * - status='success': slots merge smoothly into an emerald wash with animated checkmark
 * - Full keyboard (0-9, Backspace, Delete, ArrowLeft/Right, Home, End), paste & mask toggle
 * - Elderly-friendly high-contrast numeric keypad (inputMode='numeric')
 */
(function (window, document) {
  "use strict";

  const clamp01 = (v) => Math.min(1, Math.max(0, v));
  const digitsOf = (raw) => String(raw ?? "").replace(/\D/g, "");
  const firstEmpty = (arr) => {
    const i = arr.indexOf("");
    return i === -1 ? arr.length - 1 : i;
  };
  const isFull = (arr) => arr.every(Boolean);

  const TICK_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 13l4 4L19 7"/></svg>`;

  let uidSeq = 0;

  window.createCodeSlots = function createCodeSlots(container, initialOpts = {}) {
    if (!container) return null;

    const uid = `apn-cs-${++uidSeq}`;
    const opts = {
      length: Math.max(2, Math.min(8, Math.round(initialOpts.length || 4))),
      mask: Boolean(initialOpts.mask),
      caret: initialOpts.caret !== false,
      disabled: Boolean(initialOpts.disabled),
      autoFocus: Boolean(initialOpts.autoFocus),
      accentColor: initialOpts.accentColor || "#059669",
      inkColor: initialOpts.inkColor || "#1E40AF",
      slotColor: initialOpts.slotColor || "#FFFFFF",
      digitColor: initialOpts.digitColor || "#0A0F1C",
      dangerColor: initialOpts.dangerColor || "#BE123C",
      slotSize: Number(initialOpts.slotSize || 58),
      gap: Number(initialOpts.gap || 10),
      radius: Number(initialOpts.radius || 14),
      rise: Number(initialOpts.rise ?? 10),
      cascade: Number(initialOpts.cascade ?? 26),
      ariaLabel: initialOpts.ariaLabel || "4-digit numeric PIN",
      className: initialOpts.className || "",
      onChange: typeof initialOpts.onChange === "function" ? initialOpts.onChange : null,
      onComplete: typeof initialOpts.onComplete === "function" ? initialOpts.onComplete : null,
    };

    const len = opts.length;
    const height = Math.round(opts.slotSize * 1.18);
    const pitch = opts.slotSize + opts.gap;

    let slots = Array.from({ length: len }, () => "");
    let active = 0;
    let focused = false;
    let status = "idle"; // idle | error | success
    let draining = false;
    let timers = [];

    const reduced = () =>
      window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    function clearTimers() {
      timers.forEach((id) => clearTimeout(id));
      timers = [];
    }

    function later(fn, ms) {
      const id = setTimeout(fn, ms);
      timers.push(id);
      return id;
    }

    // Build DOM structure
    container.innerHTML = "";
    const root = document.createElement("div");
    root.className = `code-slots ${opts.className}`.trim();
    root.style.width = `${len * pitch - opts.gap + 12}px`;
    root.style.setProperty("--cs-accent", opts.accentColor);
    root.style.setProperty("--cs-ink", opts.inkColor);
    root.style.setProperty("--cs-slot", opts.slotColor);
    root.style.setProperty("--cs-digit", opts.digitColor);
    root.style.setProperty("--cs-danger", opts.dangerColor);
    root.style.setProperty("--cs-height", `${height}px`);
    root.style.setProperty("--cs-gap", `${opts.gap}px`);
    root.style.setProperty("--cs-radius", `${Math.min(opts.radius, opts.slotSize / 2)}px`);
    root.style.setProperty("--cs-font", `${Math.round(opts.slotSize * 0.48)}px`);
    root.style.setProperty("--cs-rise", `${opts.rise}px`);

    const row = document.createElement("div");
    row.className = "code-slots__row";
    row.dataset.status = "idle";

    const hiddenInput = document.createElement("input");
    hiddenInput.className = "code-slots__input";
    hiddenInput.type = opts.mask ? "password" : "text";
    hiddenInput.inputMode = "numeric";
    hiddenInput.autocomplete = "one-time-code";
    hiddenInput.pattern = "[0-9]*";
    hiddenInput.setAttribute("aria-label", opts.ariaLabel);
    hiddenInput.setAttribute("aria-describedby", `${uid}-sr`);
    hiddenInput.disabled = opts.disabled;

    const cellsWrap = document.createElement("div");
    cellsWrap.className = "code-slots__cells";

    const slotEls = [];
    const digitEls = [];
    const dashEls = [];
    for (let i = 0; i < len; i++) {
      const cell = document.createElement("span");
      cell.className = "code-slots__slot";
      cell.setAttribute("aria-hidden", "true");
      const dash = document.createElement("span");
      dash.className = "code-slots__dash";
      const digit = document.createElement("span");
      digit.className = "code-slots__digit";
      cell.append(dash, digit);
      cellsWrap.appendChild(cell);
      slotEls.push(cell);
      digitEls.push(digit);
      dashEls.push(dash);
    }

    const wash = document.createElement("span");
    wash.className = "code-slots__wash";
    wash.setAttribute("aria-hidden", "true");
    const check = document.createElement("span");
    check.className = "code-slots__check";
    check.innerHTML = TICK_SVG;
    const svgIcon = check.querySelector("svg");
    if (svgIcon) {
      svgIcon.setAttribute("width", String(Math.round(opts.slotSize * 0.56)));
      svgIcon.setAttribute("height", String(Math.round(opts.slotSize * 0.56)));
    }
    wash.appendChild(check);

    const caretWrap = document.createElement("span");
    caretWrap.className = "code-slots__caret";
    caretWrap.setAttribute("aria-hidden", "true");
    const caretLine = document.createElement("span");
    caretLine.className = "code-slots__caret-line";
    caretWrap.appendChild(caretLine);

    const sr = document.createElement("span");
    sr.id = `${uid}-sr`;
    sr.className = "code-slots__sr";
    sr.setAttribute("aria-live", "polite");

    row.append(hiddenInput, cellsWrap, wash, caretWrap);
    root.append(row, sr);
    container.appendChild(root);

    function syncVisuals({ animatedIdx = -1, leavingIdx = -1, delayMs = 0 } = {}) {
      const editing = focused && !opts.disabled && status === "idle";
      root.toggleAttribute("data-focused", editing);
      root.toggleAttribute("data-disabled", opts.disabled);
      row.dataset.status = status;
      hiddenInput.value = slots.join("");
      hiddenInput.readOnly = status === "success" || isFull(slots);
      hiddenInput.setAttribute("aria-invalid", String(status === "error"));
      hiddenInput.disabled = opts.disabled;

      for (let i = 0; i < len; i++) {
        const ch = slots[i];
        const cell = slotEls[i];
        const dEl = digitEls[i];
        const dash = dashEls[i];
        const isActive = editing && i === active;

        cell.toggleAttribute("data-active", isActive);
        cell.toggleAttribute("data-filled", Boolean(ch && !isActive));
        dash.style.opacity = !isActive && !ch ? "" : "0";

        if (ch) {
          dEl.textContent = opts.mask ? "•" : ch;
          dEl.classList.remove("is-leaving");
          if (i === animatedIdx && !reduced()) {
            dEl.classList.remove("is-landed");
            dEl.style.transitionDelay = `${delayMs}ms`;
            void dEl.offsetWidth;
            dEl.classList.add("is-landed");
          } else {
            dEl.style.transitionDelay = `${delayMs}ms`;
            dEl.classList.add("is-landed");
          }
        } else {
          if (i === leavingIdx && !reduced()) {
            dEl.style.transitionDelay = `${delayMs}ms`;
            dEl.classList.remove("is-landed");
            dEl.classList.add("is-leaving");
          } else {
            dEl.style.transitionDelay = "0ms";
            dEl.classList.remove("is-landed", "is-leaving");
            dEl.textContent = "";
          }
        }
      }

      // Smoothly position blinking caret over active empty slot
      const showCaret = opts.caret && editing && !slots[active];
      caretWrap.toggleAttribute("data-show", showCaret);
      caretWrap.style.left = `calc((100% + var(--cs-gap)) * ${(active + 0.5) / len} - var(--cs-gap) / 2 - 1px)`;

      // Screen-reader status
      if (status === "success") sr.textContent = "PIN accepted";
      else if (status === "error") sr.textContent = "Incorrect PIN. Please try again.";
      else sr.textContent = `${slots.filter(Boolean).length} of ${len} digits entered`;
    }

    function commit(next, optsAnim = {}) {
      const prev = slots;
      slots = next;
      const code = slots.join("");
      syncVisuals(optsAnim);
      opts.onChange?.(code);
      if (!isFull(prev) && isFull(next)) {
        opts.onComplete?.(code);
      }
    }

    function insert(raw, fromIdx = active) {
      if (opts.disabled || status === "success" || draining || isFull(slots)) return;
      const clean = digitsOf(raw);
      if (!clean) return;
      const next = [...slots];
      let i = fromIdx;
      const step = reduced() ? 0 : opts.cascade;
      let count = 0;
      for (const ch of clean) {
        if (i >= len) break;
        next[i] = ch;
        i += 1;
        count += 1;
      }
      if (!count) return;
      active = Math.min(i, len - 1);
      slots = next;
      // Trigger staggered rise-in animation for every newly inserted digit
      for (let k = 0; k < count; k++) {
        const idx = fromIdx + k;
        digitEls[idx].classList.remove("is-landed", "is-leaving");
        digitEls[idx].textContent = opts.mask ? "•" : next[idx];
        digitEls[idx].style.transitionDelay = `${k * step}ms`;
      }
      void root.offsetWidth;
      for (let k = 0; k < count; k++) {
        digitEls[fromIdx + k].classList.add("is-landed");
      }
      syncVisuals();
      const code = slots.join("");
      opts.onChange?.(code);
      if (isFull(slots)) opts.onComplete?.(code);
    }

    function clearAt(i, stepBack = false) {
      if (opts.disabled || status === "success" || draining) return;
      if (!slots[i]) {
        if (stepBack) {
          active = i;
          syncVisuals();
        }
        return;
      }
      const next = [...slots];
      next[i] = "";
      if (stepBack) active = i;
      commit(next, { leavingIdx: i });
    }

    function setStatus(nextStatus) {
      clearTimers();
      if (nextStatus === status && nextStatus !== "error") return;
      status = nextStatus;

      if (nextStatus === "success") {
        draining = false;
        syncVisuals();
        return;
      }

      if (nextStatus === "idle") {
        draining = false;
        root.classList.remove("is-shaking");
        syncVisuals();
        return;
      }

      if (nextStatus === "error") {
        const filledIndices = slots
          .map((c, i) => (c ? i : -1))
          .filter((i) => i >= 0)
          .reverse();
        syncVisuals();
        if (!filledIndices.length) return;

        draining = true;
        const holdMs = reduced() ? 260 : 190;
        const step = reduced() ? 0 : Math.max(24, opts.cascade);

        if (!reduced()) {
          root.classList.remove("is-shaking");
          void root.offsetWidth;
          root.classList.add("is-shaking");
        }

        // Right-to-left staggered drain
        filledIndices.forEach((idx, k) => {
          later(() => {
            digitEls[idx].style.transitionDelay = "0ms";
            digitEls[idx].classList.remove("is-landed");
            digitEls[idx].classList.add("is-leaving");
          }, holdMs + k * step);
        });

        const totalClearMs = holdMs + filledIndices.length * step + (reduced() ? 0 : 220);
        later(() => {
          draining = false;
          root.classList.remove("is-shaking");
          slots = Array.from({ length: len }, () => "");
          active = 0;
          status = "idle";
          digitEls.forEach((el) => {
            el.classList.remove("is-landed", "is-leaving");
            el.textContent = "";
          });
          syncVisuals();
          opts.onChange?.("");
          hiddenInput.focus({ preventScroll: true });
        }, totalClearMs);
      }
    }

    // Event bindings
    hiddenInput.addEventListener("keydown", (e) => {
      if (opts.disabled || status === "success" || draining || e.metaKey || e.ctrlKey || e.altKey) return;
      const k = e.key;
      if (/^[0-9]$/.test(k)) {
        e.preventDefault();
        insert(k, active);
      } else if (k === "Backspace") {
        e.preventDefault();
        if (slots[active]) clearAt(active, false);
        else if (active > 0) clearAt(active - 1, true);
      } else if (k === "Delete") {
        e.preventDefault();
        clearAt(active, false);
      } else if (k === "ArrowLeft") {
        e.preventDefault();
        active = Math.max(0, active - 1);
        syncVisuals();
      } else if (k === "ArrowRight") {
        e.preventDefault();
        active = Math.min(len - 1, active + 1);
        syncVisuals();
      } else if (k === "Home") {
        e.preventDefault();
        active = 0;
        syncVisuals();
      } else if (k === "End") {
        e.preventDefault();
        active = len - 1;
        syncVisuals();
      }
    });

    hiddenInput.addEventListener("paste", (e) => {
      if (opts.disabled || status === "success" || draining) return;
      e.preventDefault();
      const d = digitsOf(e.clipboardData?.getData("text") || "");
      insert(d, d.length >= len ? 0 : active);
    });

    hiddenInput.addEventListener("input", (e) => {
      if (opts.disabled || status === "success" || draining) {
        hiddenInput.value = slots.join("");
        return;
      }
      const it = e.inputType || "";
      if (it === "deleteContentBackward") {
        if (slots[active]) clearAt(active, false);
        else if (active > 0) clearAt(active - 1, true);
        return;
      }
      if (it === "deleteContentForward") {
        clearAt(active, false);
        return;
      }
      const incoming = digitsOf(e.data ?? hiddenInput.value);
      hiddenInput.value = slots.join("");
      if (incoming) insert(incoming, incoming.length >= len ? 0 : active);
    });

    hiddenInput.addEventListener("focus", () => {
      focused = true;
      syncVisuals();
    });
    hiddenInput.addEventListener("blur", () => {
      focused = false;
      syncVisuals();
    });

    row.addEventListener("mousedown", (e) => {
      if (opts.disabled) return;
      e.preventDefault();
      if (!draining && status !== "success") {
        const rect = row.getBoundingClientRect();
        const slotPitch = (rect.width + opts.gap) / len;
        const idx = Math.floor((e.clientX - rect.left + opts.gap / 2) / slotPitch);
        active = clamp01(idx / Math.max(1, len - 1)) * 0 + Math.max(0, Math.min(idx, firstEmpty(slots)));
        syncVisuals();
      }
      hiddenInput.focus();
    });

    syncVisuals();
    if (opts.autoFocus) {
      later(() => hiddenInput.focus(), 60);
    }

    return {
      getValue: () => slots.join(""),
      setStatus,
      setMask(nextMask) {
        opts.mask = Boolean(nextMask);
        hiddenInput.type = opts.mask ? "password" : "text";
        syncVisuals();
      },
      focus() {
        hiddenInput.focus();
      },
      clear() {
        clearTimers();
        draining = false;
        status = "idle";
        slots = Array.from({ length: len }, () => "");
        active = 0;
        root.classList.remove("is-shaking");
        digitEls.forEach((el) => {
          el.classList.remove("is-landed", "is-leaving");
          el.textContent = "";
        });
        syncVisuals();
        opts.onChange?.("");
      },
      destroy() {
        clearTimers();
        container.innerHTML = "";
      },
    };
  };
})(window, document);
