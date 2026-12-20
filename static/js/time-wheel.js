/**
 * APNATVA TimeWheel — Vanilla JS port of React Bits <TimeWheel />.
 * Features:
 * - 3D cylindrical barrel perspective (sin/cos curve + rotateX + power opacity falloff)
 * - Spring-settled animation with velocity inertia drag, tap-to-jump, wheel & keyboard support
 * - 12h (Hour, Minute, bounded AM/PM) and 24h modes
 * - Public API: setValue("HH:MM", { animate: true/false }), getValue(), setDisabled(bool), destroy()
 * - Perfect for both interactive time picking and smooth "Medicine Taken" roll animations.
 */
(function (window, document) {
  "use strict";

  const wrap = (n, count) => ((n % count) + count) % count;
  const pad = (n) => String(n).padStart(2, "0");
  const clamp = (n, min, max) => Math.max(min, Math.min(n, max));

  function parseHHMM(raw, step) {
    const parts = String(raw || "09:00").split(":").map(Number);
    const h = clamp(Math.trunc(Number.isFinite(parts[0]) ? parts[0] : 9), 0, 23);
    const mRaw = Number.isFinite(parts[1]) ? parts[1] : 0;
    const m = clamp(Math.round(mRaw / step), 0, Math.floor(59 / step)) * step;
    return [h, m];
  }

  window.createTimeWheel = function createTimeWheel(container, initialOpts = {}) {
    if (!container) return null;

    const opts = {
      format: initialOpts.format === "24h" ? "24h" : "12h",
      minuteStep: clamp(Math.round(initialOpts.minuteStep || 1), 1, 59),
      visibleRows: clamp(Math.round(initialOpts.visibleRows || 5), 3, 7),
      rowHeight: clamp(Number(initialOpts.rowHeight || 40), 28, 72),
      fontSize: Number(initialOpts.fontSize || 22),
      inertia: Number.isFinite(initialOpts.inertia) ? initialOpts.inertia : 0.15,
      settle: Number.isFinite(initialOpts.settle) ? initialOpts.settle : 0.36,
      surfaceColor: initialOpts.surfaceColor || "#F6F7F9",
      selectionColor: initialOpts.selectionColor || "#FFFFFF",
      inkColor: initialOpts.inkColor || "#0A0F1C",
      disabled: Boolean(initialOpts.disabled),
      ariaLabel: initialOpts.ariaLabel || "Time",
      className: initialOpts.className || "",
      onChange: typeof initialOpts.onChange === "function" ? initialOpts.onChange : null,
    };

    const twelve = opts.format === "12h";
    const step = opts.minuteStep;
    let [hour, minute] = parseHHMM(initialOpts.value ?? initialOpts.defaultValue ?? "09:00", step);

    const reduced = () =>
      window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    // Build root
    container.innerHTML = "";
    const root = document.createElement("div");
    root.setAttribute("role", "group");
    root.setAttribute("aria-label", opts.ariaLabel);
    root.className = `time-wheel ${opts.className}`.trim();
    root.style.height = `${opts.rowHeight * opts.visibleRows + 12}px`;
    root.style.width = `${twelve ? 252 : 188}px`;
    root.style.background = opts.surfaceColor;
    root.style.color = opts.inkColor;
    root.style.fontSize = `${opts.fontSize}px`;
    root.style.opacity = opts.disabled ? "0.78" : "1";

    const sel = document.createElement("div");
    sel.className = "tw-selection";
    sel.style.height = `${opts.rowHeight}px`;
    sel.style.background = opts.selectionColor;
    root.appendChild(sel);

    function createColumn(cfg) {
      const col = document.createElement("div");
      col.className = "tw-column";
      col.setAttribute("role", "spinbutton");
      col.setAttribute("aria-label", cfg.label);
      col.setAttribute("aria-disabled", String(opts.disabled));
      col.tabIndex = opts.disabled ? -1 : 0;

      const count = cfg.count;
      const bounded = Boolean(cfg.bounded);
      const rows = opts.visibleRows;
      const height = opts.rowHeight;
      let index = cfg.getIndex();
      let position = index;
      let velocity = 0;
      let rafId = 0;
      let lastTs = 0;
      let targetPos = index;
      let drag = null;
      let wheelDelta = 0;
      let wheelAt = 0;

      // Keep fixed pool of digit spans for 60fps smooth spring rolls
      const slotSpan = rows + 4;
      const digits = [];
      for (let i = 0; i < slotSpan; i++) {
        const span = document.createElement("span");
        span.setAttribute("aria-hidden", "true");
        span.className = "tw-digit";
        span.style.height = `${height}px`;
        span.style.marginTop = `${-height / 2}px`;
        col.appendChild(span);
        digits.push(span);
      }

      const valid = (n) => (bounded ? clamp(n, 0, count - 1) : wrap(n, count));
      const shortestTarget = (n) =>
        bounded ? n : position + wrap(n - position + count / 2, count) - count / 2;

      function updateAria() {
        const idx = cfg.getIndex();
        col.setAttribute("aria-valuemin", String(cfg.label === "Hour" && count === 12 ? 1 : 0));
        col.setAttribute("aria-valuemax", String(cfg.label === "Hour" && count === 12 ? 12 : bounded ? 1 : Number(cfg.text(count - 1))));
        col.setAttribute("aria-valuenow", String(bounded ? idx : Number(cfg.text(idx))));
        col.setAttribute("aria-valuetext", cfg.text(idx));
        col.setAttribute("aria-disabled", String(opts.disabled));
        col.tabIndex = opts.disabled ? -1 : 0;
      }

      function paint() {
        const center = Math.round(position);
        const startSlot = center - Math.floor(rows / 2) - 2;
        for (let i = 0; i < slotSpan; i++) {
          const slot = startSlot + i;
          const el = digits[i];
          if (bounded && (slot < 0 || slot >= count)) {
            el.style.opacity = "0";
            el.textContent = "";
            continue;
          }
          const delta = slot - position;
          const angle = clamp(delta / (rows * 0.49), -1.6, 1.6);
          const y = Math.sin(angle) * height * rows * 0.49;
          const sc = 0.81 + 0.19 * Math.cos(angle);
          const rotX = -angle * 47;
          const op = Math.pow(Math.max(0, 1 - Math.abs(delta) / (rows / 2 + 0.4)), 1.6);
          el.textContent = cfg.text(valid(slot));
          el.style.transform = `translateY(${y.toFixed(2)}px) scale(${sc.toFixed(3)}) rotateX(${rotX.toFixed(1)}deg)`;
          el.style.opacity = op.toFixed(3);
        }
      }

      function stopAnim() {
        if (rafId) {
          cancelAnimationFrame(rafId);
          rafId = 0;
        }
      }

      function animateTo(dest, durOverride) {
        stopAnim();
        const dur = durOverride !== undefined ? durOverride : opts.settle;
        if (reduced() || dur <= 0) {
          position = dest;
          velocity = 0;
          paint();
          return;
        }
        targetPos = dest;
        // Critically-slightly-underdamped spring matched to settle duration
        const omega = 6.2 / Math.max(0.12, dur);
        const zeta = 0.84;
        lastTs = performance.now();

        const stepFrame = (now) => {
          const dt = Math.min(0.05, Math.max(0.001, (now - lastTs) / 1000));
          lastTs = now;
          const disp = position - targetPos;
          const acc = -omega * omega * disp - 2 * zeta * omega * velocity;
          velocity += acc * dt;
          position += velocity * dt;
          if (Math.abs(disp) < 0.003 && Math.abs(velocity) < 0.01) {
            position = targetPos;
            velocity = 0;
            paint();
            rafId = 0;
            return;
          }
          paint();
          rafId = requestAnimationFrame(stepFrame);
        };
        rafId = requestAnimationFrame(stepFrame);
      }

      function choose(rawIdx) {
        const next = valid(Math.round(rawIdx));
        if (next !== cfg.getIndex()) {
          cfg.onSelect(next);
          index = cfg.getIndex();
        }
        updateAria();
        animateTo(shortestTarget(index));
      }

      // Pointer drag & click-to-jump
      col.addEventListener("pointerdown", (e) => {
        if (opts.disabled || !e.isPrimary || e.button !== 0) return;
        col.setPointerCapture(e.pointerId);
        stopAnim();
        drag = {
          id: e.pointerId,
          start: e.clientY,
          last: e.clientY,
          from: position,
          at: e.timeStamp,
          vel: 0,
        };
      });

      col.addEventListener("pointermove", (e) => {
        if (!drag || opts.disabled || drag.id !== e.pointerId) return;
        const rect = col.getBoundingClientRect();
        const pitch = Math.max(10, rect.height / rows);
        const next = drag.from + (drag.start - e.clientY) / pitch;
        const interval = Math.max(8, e.timeStamp - drag.at);
        const speed = (((drag.last - e.clientY) / pitch) * 1000) / interval;
        drag.vel = interval > 90 ? 0 : drag.vel * 0.45 + speed * 0.55;
        drag.at = e.timeStamp;
        drag.last = e.clientY;
        position = bounded ? clamp(next, -0.18, count - 0.82) : next;
        paint();
      });

      function endDrag(e, cancel) {
        if (!drag || e.pointerId !== drag.id) return;
        const d = drag;
        drag = null;
        if (cancel || opts.disabled) {
          animateTo(shortestTarget(cfg.getIndex()));
          return;
        }
        if (Math.abs(d.start - e.clientY) < 4) {
          const rect = col.getBoundingClientRect();
          const offset = ((e.clientY - rect.top - rect.height / 2) / rect.height) * rows;
          choose(d.from + offset);
        } else {
          const carry =
            reduced() || e.timeStamp - d.at > 85
              ? 0
              : clamp(d.vel * opts.inertia, -Math.min(count / 2 - 0.1, 7), Math.min(count / 2 - 0.1, 7));
          choose(position + carry);
        }
      }

      col.addEventListener("pointerup", (e) => endDrag(e, false));
      col.addEventListener("lostpointercapture", (e) => endDrag(e, true));

      // Wheel scrolling
      const onWheel = (e) => {
        if (opts.disabled || e.ctrlKey || !e.deltaY || drag) return;
        e.preventDefault();
        if (e.timeStamp - wheelAt > 130) wheelDelta = 0;
        wheelAt = e.timeStamp;
        wheelDelta += e.deltaY * (e.deltaMode === 0 ? 1 : height);
        if (Math.abs(wheelDelta) >= height * 0.6) {
          choose(cfg.getIndex() + Math.sign(wheelDelta));
          wheelDelta = 0;
        }
      };
      col.addEventListener("wheel", onWheel, { passive: false });

      // Keyboard navigation
      col.addEventListener("keydown", (e) => {
        if (opts.disabled) return;
        const cur = cfg.getIndex();
        const map = {
          ArrowDown: cur + 1,
          ArrowUp: cur - 1,
          PageDown: cur + 5,
          PageUp: cur - 5,
          Home: 0,
          End: count - 1,
        };
        if (!Object.prototype.hasOwnProperty.call(map, e.key)) return;
        e.preventDefault();
        drag = null;
        choose(map[e.key]);
      });

      paint();
      updateAria();

      return {
        el: col,
        sync({ animate = true, dur } = {}) {
          index = cfg.getIndex();
          updateAria();
          if (animate) animateTo(shortestTarget(index), dur);
          else {
            stopAnim();
            position = index;
            velocity = 0;
            paint();
          }
        },
        destroy() {
          stopAnim();
          col.removeEventListener("wheel", onWheel);
        },
      };
    }

    function emitChange() {
      const hhmm = `${pad(hour)}:${pad(minute)}`;
      opts.onChange?.(hhmm);
    }

    const hourCol = createColumn({
      label: "Hour",
      count: twelve ? 12 : 24,
      getIndex: () => (twelve ? hour % 12 : hour),
      text: (i) => pad(twelve && i === 0 ? 12 : i),
      onSelect: (i) => {
        hour = i + (twelve && hour >= 12 ? 12 : 0);
        emitChange();
      },
    });
    root.appendChild(hourCol.el);

    const colon = document.createElement("span");
    colon.setAttribute("aria-hidden", "true");
    colon.className = "tw-colon";
    colon.textContent = ":";
    root.appendChild(colon);

    const minCol = createColumn({
      label: "Minute",
      count: Math.ceil(60 / step),
      getIndex: () => minute / step,
      text: (i) => pad(i * step),
      onSelect: (i) => {
        minute = i * step;
        emitChange();
      },
    });
    root.appendChild(minCol.el);

    let periodCol = null;
    if (twelve) {
      periodCol = createColumn({
        label: "Period",
        count: 2,
        bounded: true,
        getIndex: () => (hour >= 12 ? 1 : 0),
        text: (i) => (i ? "PM" : "AM"),
        onSelect: (i) => {
          hour = (hour % 12) + i * 12;
          emitChange();
        },
      });
      root.appendChild(periodCol.el);
    }

    container.appendChild(root);

    return {
      getValue() {
        return `${pad(hour)}:${pad(minute)}`;
      },
      setValue(rawHHMM, { animate = true, dur } = {}) {
        [hour, minute] = parseHHMM(rawHHMM, step);
        hourCol.sync({ animate, dur });
        minCol.sync({ animate, dur });
        if (periodCol) periodCol.sync({ animate, dur });
      },
      setDisabled(nextDisabled) {
        opts.disabled = Boolean(nextDisabled);
        root.style.opacity = opts.disabled ? "0.78" : "1";
        hourCol.sync({ animate: false });
        minCol.sync({ animate: false });
        if (periodCol) periodCol.sync({ animate: false });
      },
      destroy() {
        hourCol.destroy();
        minCol.destroy();
        if (periodCol) periodCol.destroy();
        container.innerHTML = "";
      },
    };
  };
})(window, document);
