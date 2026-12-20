/**
 * APNATVA PillNav — Vanilla JS port of React Bits <PillNav />.
 * Features:
 * - Split layout: spinning round logo bubble + frosted glass capsule bar
 * - Rising circular fill hover effect with rolling dual label faces
 * - Spring-animated sliding active dot indicator (with stretch physics)
 * - Auto-collapsing burger-to-X mobile menu with clip-path morph panel
 * - Mount intro pop/unroll + optional scroll-spy for section anchors
 */
(function (window, document) {
  "use strict";

  const EASE_OUT = "cubic-bezier(0.22, 1, 0.36, 1)";
  const clamp = (v, min, max) => Math.min(max, Math.max(min, v));

  window.initPillNav = function initPillNav(root, options = {}) {
    if (!root) return null;

    const bounce = clamp(typeof options.bounce === "number" ? options.bounce : 0.32, 0, 1);
    const track = root.querySelector(".pill-nav__track");
    const bar = root.querySelector(".pill-nav__bar");
    const logoWrap = root.querySelector(".pill-nav__logo");
    const logoLink = root.querySelector(".pill-nav__logo-link");
    const mark = root.querySelector(".pill-nav__mark");
    const dot = root.querySelector(".pill-nav__dot");
    const slots = Array.from(root.querySelectorAll(".pill-nav__slot"));
    const links = slots.map((s) => s.querySelector(".pill-nav__item"));
    const toggleBtn = root.querySelector(".pill-nav__toggle");
    const panel = root.querySelector(".pill-nav__panel");
    const rows = panel ? Array.from(panel.querySelectorAll(".pill-nav__row")) : [];

    const reduce =
      window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    let activeIndex = 0;
    let hoverIndex = -1;
    let open = false;
    let panelShown = false;
    let dotX = 0;
    let dotV = 0;
    let dotAlpha = 0;
    let raf = 0;
    let last = 0;
    const rects = [];

    function measure() {
      if (!track) return;
      slots.forEach((slot, i) => {
        if (!slot) return;
        rects[i] = { left: slot.offsetLeft, width: slot.offsetWidth };
        const reach = Math.ceil(2 * Math.sqrt((slot.offsetWidth / 2) ** 2 + slot.offsetHeight ** 2)) + 2;
        slot.style.setProperty("--pn-fill", `${reach}px`);
      });
    }

    function syncVisuals() {
      slots.forEach((slot, i) => {
        const hovered = hoverIndex === i;
        slot.toggleAttribute("data-lit", hovered);
        slot.toggleAttribute("data-hover", hovered);
        const item = links[i];
        if (item) {
          if (i === activeIndex) item.setAttribute("aria-current", "page");
          else item.removeAttribute("aria-current");
        }
      });
      rows.forEach((row, i) => {
        if (i === activeIndex) row.setAttribute("aria-current", "page");
        else row.removeAttribute("aria-current");
      });
      root.toggleAttribute("data-dot-lit", hoverIndex >= 0 && hoverIndex === activeIndex);
    }

    function renderDot() {
      if (!dot) return;
      const pull = clamp(Math.abs(dotV) / 700, 0, 2.1);
      dot.style.transform = `translate3d(${dotX.toFixed(2)}px, 0, 0) scaleX(${(1 + pull).toFixed(3)})`;
      dot.style.opacity = `${dotAlpha.toFixed(3)}`;
    }

    function tick(now) {
      raf = 0;
      const dt = last ? Math.min(0.05, (now - last) / 1000) : 1 / 60;
      last = now;
      const target = rects[activeIndex];
      let busy = false;

      if (target) {
        const center = target.left + target.width / 2;
        if (dotAlpha < 0.02) {
          dotX = center;
          dotV = 0;
        }
        if (reduce) {
          dotX = center;
          dotV = 0;
          dotAlpha = 1;
        } else {
          const k = 360;
          const zeta = 1 - 0.5 * bounce;
          const steps = Math.ceil(dt / (1 / 240));
          const h = dt / steps;
          for (let i = 0; i < steps; i++) {
            dotV += (-k * (dotX - center) - 2 * zeta * Math.sqrt(k) * dotV) * h;
            dotX += dotV * h;
          }
          dotAlpha += (1 - dotAlpha) * (1 - Math.exp(-dt / 0.1));
          if (Math.abs(dotX - center) > 0.08 || Math.abs(dotV) > 0.5 || dotAlpha < 0.998) {
            busy = true;
          }
        }
      }
      renderDot();
      if (busy) raf = requestAnimationFrame(tick);
    }

    function wake() {
      if (!raf) {
        last = 0;
        raf = requestAnimationFrame(tick);
      }
    }

    function setActive(index) {
      if (index < 0 || index >= slots.length || index === activeIndex) return;
      activeIndex = index;
      syncVisuals();
      wake();
    }

    // Hover & click listeners on pill slots
    slots.forEach((slot, i) => {
      slot.addEventListener("pointerenter", (e) => {
        if (e.pointerType === "touch") return;
        hoverIndex = i;
        syncVisuals();
      });
      slot.addEventListener("focusin", () => {
        hoverIndex = i;
        syncVisuals();
      });
      slot.addEventListener("focusout", () => {
        hoverIndex = -1;
        syncVisuals();
      });
      const item = links[i];
      if (item) {
        item.addEventListener("click", () => setActive(i));
      }
    });
    if (track) {
      track.addEventListener("pointerleave", () => {
        hoverIndex = -1;
        syncVisuals();
      });
    }

    // Logo hover spin
    if (logoLink && mark) {
      logoLink.addEventListener("pointerenter", (e) => {
        if (reduce || e.pointerType === "touch" || mark.getAnimations().length) return;
        mark.animate([{ transform: "rotate(0deg)" }, { transform: "rotate(360deg)" }], {
          duration: 850,
          easing: "cubic-bezier(0.65, 0, 0.25, 1)",
        });
      });
    }

    // Mobile morph panel toggle
    function setMenuOpen(next) {
      if (!toggleBtn || !panel) return;
      open = next;
      root.toggleAttribute("data-open", open);
      toggleBtn.setAttribute("aria-expanded", String(open));
      toggleBtn.setAttribute("aria-label", open ? "Close menu" : "Open menu");

      const h = toggleBtn.offsetHeight || 42;
      const w = panel.offsetWidth || 260;
      const ph = panel.offsetHeight || 260;
      const start = `inset(0px 0px ${Math.max(0, ph - h)}px ${Math.max(0, w - h)}px round ${h / 2}px)`;
      const end = "inset(0px 0px 0px 0px round 22px)";
      const menuRows = panel.querySelectorAll("li");

      if (open) {
        panelShown = true;
        panel.hidden = false;
        root.toggleAttribute("data-panel", true);
        if (!reduce) {
          const curPh = panel.offsetHeight || ph;
          const sClip = `inset(0px 0px ${Math.max(0, curPh - h)}px ${Math.max(0, (panel.offsetWidth || w) - h)}px round ${h / 2}px)`;
          panel.animate([{ clipPath: sClip }, { clipPath: end }], { duration: 480, easing: EASE_OUT });
          menuRows.forEach((li, idx) => {
            li.animate(
              [
                { opacity: 0, transform: "translateY(-8px)" },
                { opacity: 1, transform: "translateY(0)" },
              ],
              { duration: 360, delay: 70 + idx * 35, easing: EASE_OUT, fill: "backwards" }
            );
          });
        }
      } else if (panelShown) {
        if (reduce) {
          panel.hidden = true;
          panelShown = false;
          root.toggleAttribute("data-panel", false);
          return;
        }
        const morph = panel.animate([{ clipPath: end }, { clipPath: start }], {
          duration: 320,
          easing: "cubic-bezier(0.4, 0, 0.2, 1)",
          fill: "forwards",
        });
        menuRows.forEach((li) => li.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 130, fill: "forwards" }));
        morph.onfinish = () => {
          if (!open) {
            panel.hidden = true;
            panelShown = false;
            root.toggleAttribute("data-panel", false);
          }
        };
      }
    }

    if (toggleBtn) {
      toggleBtn.addEventListener("click", () => setMenuOpen(!open));
    }
    rows.forEach((row, i) => {
      row.addEventListener("click", () => {
        setActive(i);
        setMenuOpen(false);
      });
    });
    document.addEventListener("pointerdown", (e) => {
      if (open && !root.contains(e.target)) setMenuOpen(false);
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && open) {
        setMenuOpen(false);
        toggleBtn?.focus();
      }
    });

    // Intro pop & unroll on mount
    if (!reduce && options.intro !== false) {
      if (logoWrap) {
        logoWrap.animate(
          [
            { opacity: 0, transform: "scale(0.68)" },
            { opacity: 1, transform: "scale(1)" },
          ],
          { duration: 600, easing: "cubic-bezier(0.34, 1.56, 0.64, 1)", fill: "backwards" }
        );
      }
      if (bar && bar.offsetWidth > 0) {
        const bw = bar.offsetWidth;
        const bh = bar.offsetHeight;
        bar.animate(
          [
            { clipPath: `inset(0px ${Math.max(0, bw - bh)}px 0px 0px round ${bh / 2}px)` },
            { clipPath: `inset(0px 0px 0px 0px round ${bh / 2}px)` },
          ],
          { duration: 640, delay: 70, easing: EASE_OUT, fill: "backwards" }
        );
      }
      slots.forEach((slot, idx) => {
        slot.animate(
          [
            { opacity: 0, transform: "translateX(-8px)" },
            { opacity: 1, transform: "translateX(0)" },
          ],
          { duration: 480, delay: 140 + idx * 40, easing: EASE_OUT, fill: "backwards" }
        );
      });
    }

    // Section scroll-spy keeps the active dot synced seamlessly
    const anchors = links
      .map((a, idx) => {
        const href = a && a.getAttribute("href");
        if (!href || !href.startsWith("#") || href.length < 2) return null;
        const target = document.querySelector(href);
        return target ? { target, idx } : null;
      })
      .filter(Boolean);

    if (anchors.length && "IntersectionObserver" in window) {
      const spy = new IntersectionObserver(
        (entries) => {
          entries.forEach((entry) => {
            if (!entry.isIntersecting) return;
            const found = anchors.find((item) => item.target === entry.target);
            if (found) setActive(found.idx);
          });
        },
        { rootMargin: "-30% 0px -55% 0px", threshold: 0.01 }
      );
      anchors.forEach((item) => spy.observe(item.target));
    }

    if (typeof ResizeObserver !== "undefined" && track) {
      new ResizeObserver(() => {
        measure();
        wake();
      }).observe(track);
    }
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(() => {
        measure();
        wake();
      });
    }

    measure();
    syncVisuals();
    wake();

    return { setActive };
  };
})(window, document);
