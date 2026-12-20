/**
 * APNATVA Landing Page — Live /api/health indicator, interactive multilingual
 * voice showcase tabs, pinned-scroll storytelling chapters, and mini SignalOrb.
 * Smooth GPU-only scroll reveals are powered by static/js/animated-content.js (GSAP).
 */

(function () {
  "use strict";

  // 0. Boot React Bits <PillNav /> Navbar
  const pillNavEl = document.getElementById("apnatvaPillNav");
  if (pillNavEl && typeof window.initPillNav === "function") {
    window.initPillNav(pillNavEl, { bounce: 0.34, intro: true });
  }

  // 1. Live System Health Status Dot
  async function checkHealth() {
    const pill = document.getElementById("systemStatusPill");
    const text = document.getElementById("systemStatusText");
    if (!pill || !text) return;
    try {
      const res = await fetch("/api/health", { cache: "no-store" });
      const data = await res.json();
      if (res.ok && data.ok && (data.status === "ok" || data.status === "online")) {
        pill.classList.add("is-online");
        text.textContent = "System Online";
      } else {
        throw new Error("Offline");
      }
    } catch (_) {
      pill.classList.add("is-offline");
      text.textContent = "System Offline";
    }
  }

  // 2. Live Miniature SignalOrb in Hero Snapshot Card
  const heroMiniOrbEl = document.getElementById("heroMiniOrb");
  if (heroMiniOrbEl && typeof window.createSignalOrb === "function") {
    const miniOrb = window.createSignalOrb(heroMiniOrbEl, {
      state: "thinking",
      color: "#2852f5",
      highlight: "#7ec9ff",
      speed: 0.9,
      intensity: 1,
      followPointer: true,
    });

    if (miniOrb) {
      const cycle = [
        { state: "listening", color: "#2852f5", highlight: "#7ec9ff", ms: 3400 },
        { state: "thinking", color: "#2852f5", highlight: "#7ec9ff", ms: 2600 },
        { state: "speaking", color: "#059669", highlight: "#6ee7b7", ms: 3200 },
      ];
      let idx = 0;
      let timer = null;
      const runCycle = () => {
        const step = cycle[idx];
        miniOrb.setState(step.state);
        miniOrb.setColors(step.color, step.highlight);
        idx = (idx + 1) % cycle.length;
        timer = setTimeout(runCycle, step.ms);
      };
      runCycle();
      window.addEventListener("beforeunload", () => {
        clearTimeout(timer);
        miniOrb.destroy();
      });
    }
  }

  // 3. Interactive Multilingual Voice Showcase Tabs
  const voiceTabs = document.querySelectorAll("[data-voice-tab]");
  const voicePanels = document.querySelectorAll("[data-voice-panel]");
  voiceTabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      const key = tab.dataset.voiceTab;
      voiceTabs.forEach((t) => {
        const active = t.dataset.voiceTab === key;
        t.classList.toggle("is-active", active);
        t.setAttribute("aria-selected", String(active));
      });
      voicePanels.forEach((p) => {
        p.classList.toggle("is-active", p.dataset.voicePanel === key);
      });
    });
  });

  // 4. Pinned Scroll Storytelling (01 -> 04)
  const chapters = document.querySelectorAll("[data-chapter]");
  const panels = document.querySelectorAll("[data-preview-panel]");
  const railBtns = document.querySelectorAll("[data-chapter-btn]");

  function activateChapter(num) {
    const key = String(num);
    chapters.forEach((ch) => ch.classList.toggle("is-active", ch.dataset.chapter === key));
    panels.forEach((p) => p.classList.toggle("is-active", p.dataset.previewPanel === key));
    railBtns.forEach((b) => b.classList.toggle("is-active", b.dataset.chapterBtn === key));
  }

  railBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetNum = btn.dataset.chapterBtn;
      activateChapter(targetNum);
      const chapterEl = document.querySelector(`[data-chapter="${targetNum}"]`);
      if (chapterEl) chapterEl.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  });

  if ("IntersectionObserver" in window && chapters.length > 0) {
    const chapterObserver = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            activateChapter(entry.target.dataset.chapter);
          }
        });
      },
      { rootMargin: "-35% 0px -45% 0px", threshold: 0.05 }
    );
    chapters.forEach((ch) => chapterObserver.observe(ch));
  }

  checkHealth();
})();
