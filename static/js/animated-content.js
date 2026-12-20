/**
 * APNATVA AnimatedContent — Bulletproof 60/120fps GSAP scroll reveals.
 * Guarantees NO section can ever get stuck invisible (`opacity: 0`) when jumping
 * via PillNav anchor links, reloading mid-page, or scrolling fast:
 * - Elements already in or above the viewport reveal immediately.
 * - Uses native IntersectionObserver + GSAP GPU-only tweens (translate3d / scale / opacity).
 * - Adds a lightweight scroll-position sweep on scroll/hashchange/load to catch fast jumps.
 */
(function (window, document) {
  "use strict";

  function num(el, attr, fallback) {
    const raw = el.getAttribute(attr);
    if (raw === null || raw === "") return fallback;
    const parsed = Number(raw);
    return Number.isFinite(parsed) ? parsed : fallback;
  }

  function bool(el, attr, fallback) {
    const raw = el.getAttribute(attr);
    if (raw === null || raw === "") return fallback;
    if (raw === "false" || raw === "0") return false;
    return true;
  }

  function showNow(el) {
    el.style.visibility = "visible";
    el.style.opacity = "1";
    el.style.transform = "none";
    el.dataset.acDone = "1";
  }

  function initAnimatedContent() {
    const nodes = Array.from(document.querySelectorAll("[data-ac]"));
    if (!nodes.length) return;

    const gsap = window.gsap;
    const reduce =
      window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    if (!gsap || reduce) {
      nodes.forEach(showNow);
      return;
    }

    gsap.defaults({ force3D: true, overwrite: "auto" });

    const pending = new Set();

    function revealNode(el, instant = false) {
      if (el.dataset.acDone === "1") return;
      el.dataset.acDone = "1";
      pending.delete(el);

      const stagger = num(el, "data-ac-stagger", 0);
      const targets = stagger > 0 && el.children.length ? Array.from(el.children) : [el];
      const duration = Math.min(num(el, "data-ac-duration", 0.55), 0.72);
      const ease = el.getAttribute("data-ac-ease") || "power2.out";
      const delay = num(el, "data-ac-delay", 0);

      el.style.visibility = "visible";

      if (instant) {
        gsap.set(targets, { opacity: 1, x: 0, y: 0, scale: 1, clearProps: "transform,willChange" });
        return;
      }

      const toVars = {
        x: 0,
        y: 0,
        scale: 1,
        opacity: 1,
        duration,
        delay: Math.max(delay, 0),
        ease,
        force3D: true,
        onComplete: () => gsap.set(targets, { clearProps: "transform,willChange" }),
      };
      if (stagger > 0) {
        toVars.stagger = { each: Math.min(stagger, 0.08), from: el.getAttribute("data-ac-stagger-from") || "start" };
      }
      gsap.to(targets, toVars);
    }

    function sweepViewport() {
      const triggerY = window.innerHeight * 0.96;
      Array.from(pending).forEach((el) => {
        const rect = el.getBoundingClientRect();
        // Reveal if inside viewport OR already scrolled past above the viewport!
        if (rect.top <= triggerY) {
          const alreadyAbove = rect.bottom < 0;
          revealNode(el, alreadyAbove);
        }
      });
    }

    nodes.forEach((el) => {
      const distance = Math.min(num(el, "data-ac-distance", 24), 40);
      const direction = el.getAttribute("data-ac-direction") || "vertical";
      const reverse = bool(el, "data-ac-reverse", false);
      const scale = Math.max(0.96, num(el, "data-ac-scale", 1));
      const stagger = num(el, "data-ac-stagger", 0);
      const trigger = el.getAttribute("data-ac-trigger") || "scroll";
      const targets = stagger > 0 && el.children.length ? Array.from(el.children) : [el];
      const axis = direction === "horizontal" ? "x" : "y";
      const sign = reverse ? -1 : 1;

      el.style.visibility = "visible";

      const rect = el.getBoundingClientRect();
      const inViewOrAbove = rect.top <= window.innerHeight * 0.95;

      // Elements mounted above/in viewport animate immediately — never wait for scroll
      if (trigger === "mount" || inViewOrAbove) {
        if (rect.bottom < 0) {
          revealNode(el, true);
        } else {
          gsap.set(targets, { [axis]: distance * sign, scale, opacity: 0.01, willChange: "transform, opacity" });
          pending.add(el);
          requestAnimationFrame(() => revealNode(el, false));
        }
        return;
      }

      gsap.set(targets, { [axis]: distance * sign, scale, opacity: 0, willChange: "transform, opacity" });
      pending.add(el);
    });

    // Native IntersectionObserver (zero ScrollTrigger jump-skip bugs!)
    if ("IntersectionObserver" in window && pending.size > 0) {
      const io = new IntersectionObserver(
        (entries) => {
          entries.forEach((entry) => {
            if (entry.isIntersecting || entry.boundingClientRect.top <= window.innerHeight * 0.96) {
              revealNode(entry.target, false);
              io.unobserve(entry.target);
            }
          });
        },
        { rootMargin: "0px 0px -4% 0px", threshold: 0.01 }
      );
      pending.forEach((el) => io.observe(el));
    }

    // Extra safety sweeps for PillNav anchor jumps, fast wheel flings, & reload-at-scroll
    let ticking = false;
    const onScroll = () => {
      if (ticking || pending.size === 0) return;
      ticking = true;
      requestAnimationFrame(() => {
        sweepViewport();
        ticking = false;
      });
    };

    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", sweepViewport, { passive: true });
    window.addEventListener("hashchange", () => setTimeout(sweepViewport, 120));
    window.addEventListener("load", () => {
      sweepViewport();
      // Final fail-safe: after animations settle, reveal anything scrolled past
      setTimeout(sweepViewport, 400);
    });
  }

  window.APNATVA_initAnimatedContent = initAnimatedContent;

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initAnimatedContent);
  } else {
    initAnimatedContent();
  }
})(window, document);
