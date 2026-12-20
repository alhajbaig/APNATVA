/**
 * APNATVA ContextMeter — Vanilla JS port of React Bits <ContextMeter />.
 * Features:
 * - Expandable segmented radial SVG dial (16–96 segments) with smooth wave highlight
 * - Hover, focus-visible, and click-to-pin row breakdown
 * - Smooth spring-like width morph, dial resize, chevron flip & grid-row collapse
 * - Escape key to collapse, prefers-reduced-motion respect
 * - Generalized units ('items', 'alerts', 'actions', etc.) + non-destructive update()
 */
(function (window, document) {
  "use strict";

  const PALETTE = ["#1E40AF", "#059669", "#D97706", "#7C3AED", "#E11D48"];
  const clampAmount = (n) => (Number.isFinite(Number(n)) ? Math.max(0, Math.round(Number(n))) : 0);
  const fmt = (n) => clampAmount(n).toLocaleString("en-US");
  const CHEVRON_SVG = `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>`;

  let uidSeq = 0;

  window.createContextMeter = function createContextMeter(container, initialOpts = {}) {
    if (!container) return null;

    const panelId = `apn-cm-panel-${++uidSeq}`;
    let opts = {
      title: initialOpts.title || "Care budget",
      limit: initialOpts.limit ?? 10,
      segments: initialOpts.segments ?? 48,
      defaultOpen: Boolean(initialOpts.defaultOpen),
      showRemaining: initialOpts.showRemaining !== false,
      unit: initialOpts.unit || "items",
      compactSuffix: initialOpts.compactSuffix || "used",
      remainingLabel: initialOpts.remainingLabel || "Available",
      surfaceColor: initialOpts.surfaceColor || "#F6F7F9",
      color: initialOpts.color || "#0A0F1C",
      width: initialOpts.width || 380,
      radius: initialOpts.radius ?? 20,
      duration: initialOpts.duration ?? 360,
      items: Array.isArray(initialOpts.items) ? initialOpts.items : [],
      onSelect: typeof initialOpts.onSelect === "function" ? initialOpts.onSelect : null,
      onOpenChange: typeof initialOpts.onOpenChange === "function" ? initialOpts.onOpenChange : null,
    };

    let open = opts.defaultOpen;
    let hoverIdx = -1;
    let focusIdx = -1;
    let pinnedIdx = -1;

    const reduced = () =>
      window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    function compute() {
      const max = Math.max(1, clampAmount(opts.limit));
      const count = Math.max(16, Math.min(96, clampAmount(opts.segments)));
      const data = opts.items.map((item, i) => ({
        ...item,
        tokens: clampAmount(item.tokens),
        color: item.color || PALETTE[i % PALETTE.length],
      }));
      let total = 0;
      const ends = data.map((item) => {
        total += item.tokens;
        return total / max;
      });
      const current = hoverIdx >= 0 ? hoverIdx : focusIdx >= 0 ? focusIdx : pinnedIdx;
      const chosen = current >= 0 ? data[current] : null;
      const over = total > max;
      const pctText = (val) => {
        const pct = Math.round((val / max) * 100);
        return pct > 999 ? "999%+" : `${pct}%`;
      };
      return { max, count, data, total, ends, current, chosen, over, pctText };
    }

    // Build stable DOM skeleton once so CSS transitions stay silky-smooth
    container.innerHTML = "";
    const root = document.createElement("div");
    root.className = `context-meter ${opts.className || ""}`.trim();
    root.style.setProperty("--cm-ink", opts.color);
    root.style.setProperty("--cm-bg", opts.surfaceColor);
    root.style.setProperty("--cm-radius", `${opts.radius}px`);
    root.style.setProperty("--cm-dur", `${reduced() ? 0 : Math.max(0, opts.duration)}ms`);
    root.style.width = typeof opts.width === "number" ? `${opts.width}px` : opts.width;

    const panel = document.createElement("div");
    panel.className = "context-meter__panel";

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "context-meter__toggle";
    toggleBtn.setAttribute("aria-controls", panelId);

    const dial = document.createElement("span");
    dial.className = "context-meter__dial";
    dial.setAttribute("aria-hidden", "true");
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", "0 0 80 80");
    svg.setAttribute("width", "100%");
    svg.setAttribute("height", "100%");
    const percentEl = document.createElement("span");
    percentEl.className = "context-meter__percent";
    dial.append(svg, percentEl);

    const reading = document.createElement("span");
    reading.className = "context-meter__reading";
    const detail = document.createElement("span");
    detail.className = "context-meter__detail";
    const nameEl = document.createElement("span");
    nameEl.className = "context-meter__name";
    const subEl = document.createElement("span");
    subEl.className = "context-meter__sub";
    detail.append(nameEl, subEl);
    const compactEl = document.createElement("span");
    compactEl.className = "context-meter__name context-meter__compact";
    reading.append(detail, compactEl);

    const chevron = document.createElement("span");
    chevron.className = "context-meter__chevron";
    chevron.innerHTML = CHEVRON_SVG;

    toggleBtn.append(dial, reading, chevron);

    const clip = document.createElement("div");
    clip.className = "context-meter__clip";
    clip.id = panelId;
    const body = document.createElement("div");
    body.className = "context-meter__body";
    const listEl = document.createElement("div");
    listEl.className = "context-meter__list";
    body.appendChild(listEl);
    clip.appendChild(body);

    panel.append(toggleBtn, clip);
    root.appendChild(panel);
    container.appendChild(root);

    let segLines = [];

    function ensureSegments(count) {
      if (segLines.length === count) return;
      svg.innerHTML = "";
      segLines = [];
      for (let i = 0; i < count; i++) {
        const g = document.createElementNS(svgNS, "g");
        g.setAttribute("transform", `rotate(${(360 * i) / count} 40 40)`);
        const line = document.createElementNS(svgNS, "line");
        line.setAttribute("x1", "40");
        line.setAttribute("y1", "3");
        line.setAttribute("x2", "40");
        line.setAttribute("y2", "12");
        line.setAttribute("stroke-width", String(Math.min(5, 138 / count)));
        line.setAttribute("stroke-linecap", "round");
        line.classList.add("context-meter__seg");
        g.appendChild(line);
        svg.appendChild(g);
        segLines.push(line);
      }
    }

    function updateDialVisuals(state) {
      const { count, data, ends, current, chosen, over, total, max, pctText } = state;
      ensureSegments(count);
      const timeMs = reduced() ? 0 : Math.max(0, opts.duration);

      segLines.forEach((line, i) => {
        const owner = ends.findIndex((end) => end > (i + 0.5) / count);
        const seg = owner >= 0 ? data[owner] : null;
        const lit = Boolean(chosen && owner === current);
        const strokeColor = seg ? seg.color : "var(--cm-empty)";
        line.setAttribute("stroke", strokeColor);
        line.setAttribute("y2", lit ? "15.5" : open ? "12" : "14");
        line.style.opacity = chosen && !lit ? "0.22" : "1";
        line.style.transitionDelay = lit && timeMs ? `${Math.round((timeMs * 0.16 * i) / count)}ms` : "0ms";
      });

      root.dataset.open = open ? "true" : "false";
      toggleBtn.setAttribute("aria-expanded", String(open));
      toggleBtn.setAttribute(
        "aria-label",
        `${opts.title}, ${fmt(total)} of ${fmt(max)} ${opts.unit}${over ? ", over limit" : ""}`
      );
      clip.setAttribute("aria-hidden", String(!open));
      if ("inert" in clip) clip.inert = !open;

      percentEl.textContent = pctText(chosen ? chosen.tokens : total);
      percentEl.style.color = over && !chosen ? "var(--cm-alert)" : "";

      nameEl.textContent = chosen ? chosen.label : opts.title;
      subEl.textContent = chosen
        ? `${fmt(chosen.tokens)} ${opts.unit}`
        : `${fmt(total)} / ${fmt(max)} ${opts.unit}`;

      compactEl.textContent = `${pctText(total)} ${opts.compactSuffix}`;
      compactEl.style.color = over ? "var(--cm-alert)" : "";

      // Update row highlights & bar widths
      listEl.querySelectorAll(".context-meter__row").forEach((row, i) => {
        if (current === i) row.setAttribute("data-active", "");
        else row.removeAttribute("data-active");
        row.setAttribute("aria-pressed", String(pinnedIdx === i));
        const fill = row.querySelector(".context-meter__fill");
        if (fill && data[i]) {
          fill.style.width = open ? `${Math.min(100, (data[i].tokens / max) * 100)}%` : "0%";
          fill.style.opacity = chosen && current !== i ? "0.42" : "1";
        }
      });
    }

    function renderList(state) {
      const { data, max, total, over } = state;
      const timeMs = reduced() ? 0 : Math.max(0, opts.duration);
      listEl.innerHTML = "";

      data.forEach((item, i) => {
        const row = document.createElement("button");
        row.type = "button";
        row.className = "context-meter__row";
        row.setAttribute("aria-pressed", String(pinnedIdx === i));

        const swatch = document.createElement("span");
        swatch.className = "context-meter__swatch";
        swatch.style.background = item.color;

        const lbl = document.createElement("span");
        lbl.className = "context-meter__item";
        lbl.textContent = item.label;

        const bar = document.createElement("span");
        bar.className = "context-meter__bar";
        const fill = document.createElement("span");
        fill.className = "context-meter__fill";
        fill.style.background = item.color;
        fill.style.transitionDelay = open && timeMs ? `${Math.round(timeMs * 0.045 * Math.min(i, 5))}ms` : "0ms";
        fill.style.width = open ? `${Math.min(100, (item.tokens / max) * 100)}%` : "0%";
        bar.appendChild(fill);

        const countEl = document.createElement("span");
        countEl.className = "context-meter__count";
        countEl.textContent = fmt(item.tokens);

        row.append(swatch, lbl, bar, countEl);

        row.addEventListener("pointermove", (e) => {
          if (e.pointerType === "mouse" && hoverIdx !== i) {
            hoverIdx = i;
            updateDialVisuals(compute());
          }
        });
        row.addEventListener("focus", (e) => {
          if (e.currentTarget.matches(":focus-visible")) {
            focusIdx = i;
            updateDialVisuals(compute());
          }
        });
        row.addEventListener("blur", () => {
          focusIdx = -1;
          updateDialVisuals(compute());
        });
        row.addEventListener("click", () => {
          const next = pinnedIdx === i ? -1 : i;
          pinnedIdx = next;
          updateDialVisuals(compute());
          opts.onSelect?.(next >= 0 ? opts.items[next] : null);
        });

        listEl.appendChild(row);
      });

      if (!data.length || opts.showRemaining || over) {
        const rem = document.createElement("div");
        rem.className = "context-meter__remaining";
        if (over) rem.style.color = "var(--cm-alert)";
        rem.innerHTML = `<span>${over ? "Over limit" : opts.remainingLabel}</span><span>${fmt(Math.abs(max - total))} ${opts.unit}</span>`;
        rem.addEventListener("pointerenter", () => {
          if (hoverIdx !== -1) {
            hoverIdx = -1;
            updateDialVisuals(compute());
          }
        });
        listEl.appendChild(rem);
      }
    }

    listEl.addEventListener("pointerleave", () => {
      if (hoverIdx !== -1) {
        hoverIdx = -1;
        updateDialVisuals(compute());
      }
    });

    function toggle() {
      if (open) {
        hoverIdx = -1;
        focusIdx = -1;
        if (pinnedIdx !== -1) {
          pinnedIdx = -1;
          opts.onSelect?.(null);
        }
      }
      open = !open;
      updateDialVisuals(compute());
      opts.onOpenChange?.(open);
    }

    toggleBtn.addEventListener("click", toggle);
    root.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && open) {
        e.preventDefault();
        toggle();
        toggleBtn.focus({ preventScroll: true });
      }
    });

    const initialState = compute();
    renderList(initialState);
    updateDialVisuals(initialState);

    return {
      update(nextOpts = {}) {
        opts = {
          ...opts,
          ...nextOpts,
          items: Array.isArray(nextOpts.items) ? nextOpts.items : opts.items,
        };
        if (pinnedIdx >= opts.items.length) pinnedIdx = -1;
        const st = compute();
        renderList(st);
        updateDialVisuals(st);
      },
      setOpen(nextOpen) {
        if (Boolean(nextOpen) !== open) toggle();
      },
      getPinned() {
        return pinnedIdx >= 0 ? opts.items[pinnedIdx] : null;
      },
    };
  };
})(window, document);
