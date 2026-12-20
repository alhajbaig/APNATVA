/**
 * APNATVA ActivityRibbon — Vanilla JS port of React Bits <ActivityRibbon />.
 * Features:
 * - Monotone cubic Hermite spline (never overshoots peaks)
 * - Clipped vertical gradient fill & active scrubber hairline + point
 * - Spring rolling odometer digit Readout
 * - Live delta % pill vs preceding sample
 * - Collision-aware X-axis range ticks + floating active timestamp stamp
 * - Pointer hover/drag scrubbing + full keyboard arrow/Home/End/PageUp/PageDown support
 */
(function (window, document) {
  "use strict";

  const defaultFormat = new Intl.NumberFormat("en-US");
  const compactFormat = new Intl.NumberFormat("en-US", {
    notation: "compact",
    maximumFractionDigits: 2,
  });

  const clampIdx = (i, n) => Math.max(0, Math.min(Math.max(0, n - 1), Math.round(i)));

  function trace(data, rounded) {
    const values = data.map((p) => Math.max(0, Number(p.value) || 0));
    const peak = values.reduce((max, v) => Math.max(v, max), 0) || 1;
    const order = 10 ** Math.floor(Math.log10(peak));
    const top = Math.ceil(peak / order) * order || 1;
    const last = values.length - 1;
    const y = values.map((v) => 100 - (v / top) * 100);
    const tangent = y.map((v, i) => {
      const left = v - y[i - 1];
      const right = y[i + 1] - v;
      if (i === 0) return right;
      if (i === last) return left;
      return left * right > 0 ? (2 * left * right) / (left + right) : 0;
    });
    const step = 1000 / Math.max(1, last);
    const d = y
      .map((v, i) => {
        if (i === 0) return `M0 ${v}`;
        if (!rounded) return `L${i * step} ${v}`;
        return `C${(i - 2 / 3) * step} ${y[i - 1] + tangent[i - 1] / 3} ${(i - 1 / 3) * step} ${v - tangent[i] / 3} ${i * step} ${v}`;
      })
      .join("");

    const sampleY = (f) => {
      if (last < 1) return y[0] ?? 100;
      const i = Math.min(Math.floor(f * last), last - 1);
      const u = f * last - i;
      if (!rounded) return y[i] + (y[i + 1] - y[i]) * u;
      return (
        y[i] +
        (y[i + 1] - y[i]) * u * u * (3 - 2 * u) +
        u * (1 - u) * ((1 - u) * tangent[i] - u * tangent[i + 1])
      );
    };
    return { d: last === 0 ? `M0 ${y[0]}H1000` : d, sampleY, top };
  }

  let uidCounter = 0;

  window.createActivityRibbon = function createActivityRibbon(container, initialOpts = {}) {
    if (!container) return null;

    const gradId = `apn-ribbon-grad-${++uidCounter}`;
    let opts = {
      data: Array.isArray(initialOpts.data) ? initialOpts.data : [],
      label: initialOpts.label || "Care activity",
      unit: initialOpts.unit !== undefined ? initialOpts.unit : "events",
      color: initialOpts.color || "#6366f1",
      height: initialOpts.height || 138,
      strokeWidth: initialOpts.strokeWidth || 2.35,
      rounded: initialOpts.rounded !== false,
      showGrid: initialOpts.showGrid !== false,
      showDelta: initialOpts.showDelta !== false,
      showRange: initialOpts.showRange !== false,
      formatValue: typeof initialOpts.formatValue === "function" ? initialOpts.formatValue : (v) => defaultFormat.format(v),
      onIndexChange: typeof initialOpts.onIndexChange === "function" ? initialOpts.onIndexChange : null,
    };

    let selected = Math.max(0, opts.data.length - 1);
    let graphic = trace(opts.data.length ? opts.data : [{ label: "—", value: 0 }], opts.rounded);
    let progress = opts.data.length > 1 ? selected / (opts.data.length - 1) : 0.5;
    let scrubFrame = 0;
    let readoutFrame = 0;
    let resizeObs = null;
    let layoutLabels = () => {};
    let engaged = false;

    const reduced = () =>
      window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    // Spring odometer Readout state
    const wheel = { from: "", to: "", fromIdx: 0, dir: 1, pos: 0, vel: 0, last: 0 };

    // DOM Structure
    container.classList.add("activity-ribbon");
    container.innerHTML = `
      <div class="activity-ribbon__header">
        <span class="activity-ribbon__label">
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true">
            <path d="M2 12V9m4 3V4m4 8V7m4 5V2" />
          </svg>
          <span data-ar-label></span>
        </span>
        <span class="activity-ribbon__delta" data-ar-delta hidden></span>
      </div>
      <div class="activity-ribbon__line" aria-hidden="true">
        <span class="activity-ribbon__number" data-ar-number data-measure="0">
          <span class="activity-ribbon__digits" data-ar-digits></span>
        </span>
        <span class="activity-ribbon__unit" data-ar-unit></span>
      </div>
      <div class="activity-ribbon__chart">
        <div role="slider" tabindex="0" class="activity-ribbon__plot" data-ar-plot data-engaged="false">
          <div data-ar-guides></div>
          <svg aria-hidden="true" class="activity-ribbon__curve" viewBox="0 0 1000 100" preserveAspectRatio="none" fill="none">
            <defs>
              <linearGradient id="${gradId}" x1="0" x2="0" y1="0" y2="100" gradientUnits="userSpaceOnUse">
                <stop stop-color="var(--ac-ink)" stop-opacity="0.34" />
                <stop offset="1" stop-color="var(--ac-ink)" stop-opacity="0.015" />
              </linearGradient>
            </defs>
            <path data-ar-base-path vector-effect="non-scaling-stroke" stroke="currentColor" opacity="0.16" stroke-linecap="round" stroke-linejoin="round" />
            <g class="activity-ribbon__clip" data-ar-clip>
              <path data-ar-fill-path fill="url(#${gradId})" />
              <path data-ar-active-path vector-effect="non-scaling-stroke" stroke="var(--ac-ink)" stroke-linecap="round" stroke-linejoin="round" />
            </g>
          </svg>
          <div class="activity-ribbon__hairline" aria-hidden="true"></div>
          <div class="activity-ribbon__point" aria-hidden="true"></div>
          <div data-ar-ticks></div>
          <span data-stamp="" class="activity-ribbon__stamp" data-ar-stamp aria-hidden="true"></span>
        </div>
        <div class="activity-ribbon__scale" data-ar-scale aria-hidden="true"></div>
      </div>
    `;

    const labelEl = container.querySelector("[data-ar-label]");
    const deltaEl = container.querySelector("[data-ar-delta]");
    const numEl = container.querySelector("[data-ar-number]");
    const digitsEl = container.querySelector("[data-ar-digits]");
    const unitEl = container.querySelector("[data-ar-unit]");
    const plotEl = container.querySelector("[data-ar-plot]");
    const guidesEl = container.querySelector("[data-ar-guides]");
    const basePath = container.querySelector("[data-ar-base-path]");
    const fillPath = container.querySelector("[data-ar-fill-path]");
    const activePath = container.querySelector("[data-ar-active-path]");
    const ticksEl = container.querySelector("[data-ar-ticks]");
    const stampEl = container.querySelector("[data-ar-stamp]");
    const scaleEl = container.querySelector("[data-ar-scale]");

    function renderDigits() {
      const before = Array.from(wheel.from);
      const after = Array.from(wheel.to);
      const aligned = before.length === after.length;
      const blur = Math.min(1.0, Math.abs(wheel.vel) * 0.068);
      const mkStyle = (offset) => {
        const y = (offset - wheel.pos) * wheel.dir;
        const opacity = Math.max(0, Math.min(1, (1 - Math.abs(y)) * 2.5));
        const blurCss = blur > 0.12 ? `filter:blur(${blur.toFixed(2)}px);` : "";
        return `transform:translateY(${(y * 82).toFixed(2)}%) scaleY(${(1 - y * y * 0.14).toFixed(3)});opacity:${opacity.toFixed(3)};${blurCss}`;
      };
      const items = aligned ? before : [wheel.from];
      digitsEl.innerHTML = items
        .map((ch, i) => {
          const next = aligned ? after[i] : wheel.to;
          if (ch === next) return `<span class="activity-ribbon__glyph">${escapeHtml(ch)}</span>`;
          return `<span class="activity-ribbon__glyph"><span class="activity-ribbon__digit" style="${mkStyle(0)}">${escapeHtml(ch)}</span><span class="activity-ribbon__ghost" style="${mkStyle(1)}" data-in="${escapeAttr(next)}"></span></span>`;
        })
        .join("");
    }

    function escapeHtml(s) {
      return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    }
    function escapeAttr(s) { return escapeHtml(s); }

    function setReadout(text, idx, animate = true) {
      if (!wheel.to || reduced() || !animate) {
        cancelAnimationFrame(readoutFrame);
        readoutFrame = 0;
        wheel.from = wheel.to = text;
        wheel.fromIdx = idx;
        wheel.pos = wheel.vel = 0;
        digitsEl.textContent = text;
        return;
      }
      if (text === wheel.to && readoutFrame) return;
      if (text === wheel.from && !readoutFrame) return;

      wheel.dir = idx >= wheel.fromIdx ? 1 : -1;
      wheel.to = text;
      wheel.fromIdx = idx;
      if (!readoutFrame) {
        wheel.last = performance.now();
        const tick = (now) => {
          const dt = Math.max(0, Math.min((now - wheel.last) / 1000, 0.05));
          wheel.last = now;
          const rate = 26;
          const dist = wheel.pos - 1;
          const slope = wheel.vel + rate * dist;
          const decay = Math.exp(-rate * dt);
          wheel.pos = 1 + (dist + slope * dt) * decay;
          wheel.vel = (wheel.vel - rate * slope * dt) * decay;
          if (Math.abs(1 - wheel.pos) < 0.004 && Math.abs(wheel.vel) < 0.05) {
            wheel.from = wheel.to;
            wheel.pos = wheel.vel = 0;
            digitsEl.textContent = wheel.to;
            readoutFrame = 0;
            return;
          }
          renderDigits();
          readoutFrame = requestAnimationFrame(tick);
        };
        readoutFrame = requestAnimationFrame(tick);
      }
    }

    function updateScrubber(animate = true) {
      const n = opts.data.length;
      const targetFrac = n > 1 ? selected / (n - 1) : 0.5;
      cancelAnimationFrame(scrubFrame);
      const fromFrac = progress;
      const dur = !animate || reduced() ? 0 : Math.min(260, 75 + Math.abs(fromFrac - targetFrac) * 320);
      const start = performance.now();
      const draw = (now) => {
        const t = dur ? Math.max(0, Math.min(1, (now - start) / dur)) : 1;
        const f = targetFrac + (fromFrac - targetFrac) * (1 - t) ** 3;
        progress = f;
        layoutLabels(f);
        plotEl.style.setProperty("--ac-x", `${(f * 100).toFixed(3)}%`);
        plotEl.style.setProperty("--ac-y", `${graphic.sampleY(f).toFixed(3)}%`);
        if (t < 1 && fromFrac !== targetFrac) {
          scrubFrame = requestAnimationFrame(draw);
        }
      };
      draw(start);
    }

    function updateMeta(animateReadout = true) {
      const data = opts.data;
      const pt = data[selected];
      if (!pt) return;
      const valStr = opts.formatValue(pt.value);
      setReadout(valStr, selected, animateReadout);
      stampEl.textContent = pt.label;
      plotEl.setAttribute("aria-valuetext", `${pt.label}, ${valStr} ${opts.unit}`);
      plotEl.setAttribute("aria-valuenow", String(selected));
      plotEl.setAttribute("aria-valuemax", String(Math.max(0, data.length - 1)));

      const prevVal = selected > 0 ? Number(data[selected - 1]?.value) : null;
      if (opts.showDelta && prevVal !== null && prevVal > 0) {
        const delta = ((pt.value - prevVal) / prevVal) * 100;
        const up = delta >= 0;
        deltaEl.hidden = false;
        deltaEl.setAttribute("data-up", String(up));
        deltaEl.title = `${delta.toFixed(1)}% vs previous (${data[selected - 1].label})`;
        const iconPath = delta === 0 ? "M2 8h12" : "M1.5 11.5 6 7l3 3 5.5-6M10 4h4.5v4.5";
        const flip = delta < 0 ? ' style="transform:scaleY(-1)"' : "";
        deltaEl.innerHTML = `<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"${flip}><path d="${iconPath}"/></svg>${delta > 0 ? "+" : ""}${delta.toFixed(1)}%`;
      } else {
        deltaEl.hidden = true;
      }
    }

    function bindRangeLayout() {
      if (resizeObs) resizeObs.disconnect();
      if (!opts.showRange || !opts.data.length) {
        layoutLabels = () => {};
        return;
      }
      const ticks = Array.from(ticksEl.querySelectorAll("[data-tick]"));
      const measure = () => {
        const w = plotEl.clientWidth || 1;
        const half = (stampEl.offsetWidth || 48) / 2;
        const boxes = ticks.map((tick) => {
          const at = Number(tick.dataset.tick);
          const left = at * (w - (tick.offsetWidth || 0));
          return { tick, left, right: left + (tick.offsetWidth || 0) };
        });
        layoutLabels = (f) => {
          const x = Math.min(w - 14, Math.max(14, w * f));
          for (const { tick, left, right } of boxes) {
            const gap = Math.max(left - x, x - right) - half;
            tick.style.opacity = String(Math.max(0, Math.min(1, (gap - 6) / 14)));
          }
        };
        layoutLabels(progress);
      };
      if (typeof ResizeObserver !== "undefined") {
        resizeObs = new ResizeObserver(measure);
        [plotEl, stampEl, ...ticks].forEach((el) => resizeObs.observe(el));
      }
      measure();
    }

    function renderStaticStructure(keepIndex = false) {
      const data = opts.data.length ? opts.data : [{ label: "Today", value: 0 }];
      opts.data = data;
      const n = data.length;
      if (!keepIndex || selected >= n) selected = Math.max(0, n - 1);

      container.style.setProperty("--ac-ink", opts.color);
      labelEl.textContent = opts.label;
      unitEl.textContent = opts.unit;
      unitEl.hidden = !opts.unit;
      plotEl.style.height = `${opts.height}px`;
      plotEl.setAttribute("aria-label", opts.label);

      const widest = data.reduce((w, p) => {
        const s = opts.formatValue(p.value);
        return s.length > w.length ? s : w;
      }, "0");
      numEl.setAttribute("data-measure", widest);

      graphic = trace(data, opts.rounded);
      basePath.setAttribute("d", graphic.d);
      basePath.setAttribute("stroke-width", String(opts.strokeWidth));
      activePath.setAttribute("d", graphic.d);
      activePath.setAttribute("stroke-width", String(opts.strokeWidth));
      fillPath.setAttribute("d", `${graphic.d}L1000 100H0Z`);

      const scaleVals = [graphic.top, graphic.top / 2, 0];
      if (opts.showGrid) {
        guidesEl.innerHTML = scaleVals
          .map((_, i) => `<span aria-hidden="true" class="activity-ribbon__guide" style="top:${i * 50}%"></span>`)
          .join("");
        scaleEl.hidden = false;
        scaleEl.innerHTML = scaleVals.map((v) => `<span>${compactFormat.format(v)}</span>`).join("");
      } else {
        guidesEl.innerHTML = "";
        scaleEl.hidden = true;
      }

      if (opts.showRange) {
        const idxs = [...new Set([0, Math.floor((n - 1) / 2), n - 1])];
        ticksEl.innerHTML = idxs
          .map((i) => {
            const at = n === 1 ? 0.5 : i / (n - 1);
            return `<span aria-hidden="true" data-tick="${at}" class="activity-ribbon__tick" style="left:${at * 100}%;transform:translateX(-${at * 100}%);opacity:0">${escapeHtml(data[i].label)}</span>`;
          })
          .join("");
      } else {
        ticksEl.innerHTML = "";
      }

      updateMeta(false);
      bindRangeLayout();
      updateScrubber(false);
    }

    function choose(i, animate = true) {
      const next = clampIdx(i, opts.data.length);
      if (next === selected) return;
      selected = next;
      updateMeta(animate);
      updateScrubber(animate);
      if (opts.onIndexChange) opts.onIndexChange(selected, opts.data[selected]);
    }

    function pickFromEvent(e) {
      const bounds = plotEl.getBoundingClientRect();
      if (!bounds.width) return;
      choose(((opts.data.length - 1) * (e.clientX - bounds.left)) / bounds.width, true);
    }

    const onKeyDown = (e) => {
      const n = opts.data.length;
      const page = Math.max(1, Math.floor(n / 6));
      const map = {
        ArrowLeft: selected - 1,
        ArrowDown: selected - 1,
        ArrowUp: selected + 1,
        ArrowRight: selected + 1,
        Home: 0,
        End: n - 1,
        PageUp: selected + page,
        PageDown: selected - page,
      };
      if (Object.prototype.hasOwnProperty.call(map, e.key)) {
        e.preventDefault();
        choose(map[e.key], true);
      }
    };
    const onPointerEnter = (e) => {
      if (e.pointerType === "mouse") { engaged = true; plotEl.dataset.engaged = "true"; }
    };
    const onPointerMove = (e) => {
      if (e.pointerType === "mouse" || plotEl.hasPointerCapture(e.pointerId)) pickFromEvent(e);
    };
    const onPointerDown = (e) => {
      if (!e.isPrimary || e.button !== 0) return;
      plotEl.setPointerCapture(e.pointerId);
      plotEl.focus({ preventScroll: true });
      engaged = true;
      plotEl.dataset.engaged = "true";
      pickFromEvent(e);
    };
    const onPointerLeave = (e) => {
      if (!plotEl.hasPointerCapture(e.pointerId)) { engaged = false; plotEl.dataset.engaged = "false"; }
    };
    const onLostCapture = (e) => {
      if (e.pointerType !== "mouse" || !plotEl.matches(":hover")) { engaged = false; plotEl.dataset.engaged = "false"; }
    };
    const onFocus = () => { if (plotEl.matches(":focus-visible")) plotEl.dataset.engaged = "true"; };
    const onBlur = () => { if (!engaged) plotEl.dataset.engaged = "false"; };

    plotEl.addEventListener("keydown", onKeyDown);
    plotEl.addEventListener("pointerenter", onPointerEnter);
    plotEl.addEventListener("pointermove", onPointerMove);
    plotEl.addEventListener("pointerdown", onPointerDown);
    plotEl.addEventListener("pointerleave", onPointerLeave);
    plotEl.addEventListener("lostpointercapture", onLostCapture);
    plotEl.addEventListener("focus", onFocus);
    plotEl.addEventListener("blur", onBlur);

    renderStaticStructure(false);

    return {
      update(nextOpts = {}) {
        opts = { ...opts, ...nextOpts };
        renderStaticStructure(false);
      },
      setIndex(idx) { choose(idx, true); },
      destroy() {
        cancelAnimationFrame(scrubFrame);
        cancelAnimationFrame(readoutFrame);
        if (resizeObs) resizeObs.disconnect();
        plotEl.removeEventListener("keydown", onKeyDown);
        plotEl.removeEventListener("pointerenter", onPointerEnter);
        plotEl.removeEventListener("pointermove", onPointerMove);
        plotEl.removeEventListener("pointerdown", onPointerDown);
        plotEl.removeEventListener("pointerleave", onPointerLeave);
        plotEl.removeEventListener("lostpointercapture", onLostCapture);
        plotEl.removeEventListener("focus", onFocus);
        plotEl.removeEventListener("blur", onBlur);
      },
    };
  };
})(window, document);
