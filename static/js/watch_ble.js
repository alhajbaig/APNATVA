/* APNATVA — Isolated Web Bluetooth (BLE) Smartwatch Monitor & Caregiver Vitals Card.
 * Verified for FireBoltt 069:
 *   - Heart Rate Service: 0x180d -> Notify Characteristic: 0x2a37
 *   - Battery Service:    0x180f -> Read Characteristic:   0x2a19
 *   - Device Info:        0x180a
 * Gracefully falls back to a Demo Pulse stream if proprietary BLE blocks 0x2a37.
 */
(() => {
  "use strict";

  const HR_SERVICE = "heart_rate"; // 0x180d
  const HR_CHAR = "heart_rate_measurement"; // 0x2a37
  const BATTERY_SERVICE = "battery_service"; // 0x180f
  const BATTERY_CHAR = "battery_level"; // 0x2a19
  const DEVICE_INFO_SERVICE = 0x180a;
  const OPTIONAL_SERVICES = [
    HR_SERVICE,
    BATTERY_SERVICE,
    0x180d,
    0x180f,
    DEVICE_INFO_SERVICE,
    0xfee7,
    0xfea0,
  ];

  const API_UPDATE = "/api/elderly/vitals/update";
  const API_LATEST = "/api/caregiver/vitals/latest";
  const POLL_INTERVAL_MS = 5000;
  const DEMO_INTERVAL_MS = 5000;
  const NORMAL_POST_THROTTLE_MS = 2000;
  const KEEP_ALIVE_INTERVAL_MS = 25000;
  const RECONNECT_DELAYS_MS = [1500, 3000, 5000, 5000, 5000];
  const MAX_RECONNECT_RETRIES = 5;

  function esc(val) {
    return String(val ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[ch]));
  }

  function injectScopedStyles() {
    if (document.getElementById("apv-watch-styles")) return;
    const style = document.createElement("style");
    style.id = "apv-watch-styles";
    style.textContent = `
      @keyframes apvWatchBeat {
        0%, 100% { transform: scale(1); }
        18% { transform: scale(1.18); }
        34% { transform: scale(0.98); }
        50% { transform: scale(1.10); }
        70% { transform: scale(1); }
      }
      .apv-watch-heart {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: 28px;
        height: 28px;
        border-radius: 999px;
        background: rgba(220, 38, 38, 0.09);
        color: #dc2626;
        flex-shrink: 0;
      }
      .apv-watch-heart.is-beating svg {
        animation: apvWatchBeat var(--beat-dur, 0.9s) ease-in-out infinite;
        transform-origin: center;
      }
      .apv-watch-heart.is-emerald { background: rgba(4, 120, 87, 0.10); color: #047857; }
      .apv-watch-heart.is-amber { background: rgba(180, 83, 9, 0.12); color: #b45309; }
      .apv-watch-heart.is-coral { background: rgba(220, 38, 38, 0.12); color: #dc2626; }
      .apv-watch-heart.is-muted { background: #f1f5f9; color: #64748b; }
      .apv-watch-bpm {
        font-size: 2rem;
        font-weight: 800;
        line-height: 1;
        letter-spacing: -0.03em;
        font-variant-numeric: tabular-nums;
      }
      .apv-watch-bpm.is-emerald { color: #047857; }
      .apv-watch-bpm.is-amber { color: #b45309; }
      .apv-watch-bpm.is-coral { color: #dc2626; }
      .apv-watch-bpm.is-muted { color: #475569; }
      .apv-watch-pill {
        display: inline-flex;
        align-items: center;
        gap: 5px;
        padding: 3px 9px;
        border-radius: 999px;
        font-size: 0.72rem;
        font-weight: 600;
        background: #f1f5f9;
        color: #334155;
        white-space: nowrap;
      }
      .apv-watch-pill.is-ok { background: #ecfdf5; color: #047857; }
      .apv-watch-pill.is-warn { background: #fffbeb; color: #b45309; }
      .apv-watch-pill.is-danger { background: #fef2f2; color: #b91c1c; }
      .apv-watch-pill.is-blue { background: #eff6ff; color: #1d4ed8; }
      .apv-watch-banner {
        margin-top: 8px;
        padding: 8px 10px;
        border-radius: 10px;
        font-size: 0.78rem;
        font-weight: 600;
        line-height: 1.35;
        border: 1px solid #fecaca;
        background: #fef2f2;
        color: #991b1b;
      }
      .apv-watch-banner.is-amber {
        border-color: #fde68a;
        background: #fffbeb;
        color: #92400e;
      }
      .apv-watch-sos-btn {
        background: #dc2626 !important;
        border-color: #b91c1c !important;
        color: #ffffff !important;
        font-weight: 700 !important;
      }
      .apv-watch-sos-btn:hover { background: #b91c1c !important; }
      .apv-watch-sos-btn:disabled { opacity: 0.65; cursor: not-allowed; }
      .apv-watch-spark {
        width: 100%;
        height: 62px;
        display: block;
        margin-top: 8px;
        border-radius: 8px;
        background: #f8fafc;
        border: 1px solid #e2e8f0;
      }
      .apv-watch-meta {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 8px;
        flex-wrap: wrap;
        font-size: 0.74rem;
        color: #64748b;
        margin-top: 6px;
      }
    `;
    document.head.appendChild(style);
  }

  function bpmTone(bpm, isActive) {
    if (!isActive || bpm === null || bpm === undefined || Number(bpm) <= 0) {
      return "muted";
    }
    const v = Number(bpm);
    if (v > 120 || v < 48) return "coral";
    if (v >= 60 && v <= 100) return "emerald";
    return "amber";
  }

  function beatDurationSec(bpm) {
    const v = Number(bpm || 0);
    if (v <= 0) return "0.9s";
    const clamped = Math.max(40, Math.min(180, v));
    return `${(60 / clamped).toFixed(2)}s`;
  }

  function formatAgo(seconds) {
    if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) {
      return "Waiting for data";
    }
    const s = Math.max(0, Math.round(Number(seconds)));
    if (s < 5) return "Just now";
    if (s < 60) return `Last seen ${s}s ago`;
    const m = Math.floor(s / 60);
    if (m < 60) return `Last seen ${m}m ago`;
    const h = Math.floor(m / 60);
    return `Last seen ${h}h ago`;
  }

  function heartSvg() {
    return (
      '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">' +
      '<path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/>' +
      "</svg>"
    );
  }

  function parseHeartRate(dataView) {
    if (!dataView || dataView.byteLength < 2) return null;
    const flags = dataView.getUint8(0);
    const is16Bit = (flags & 0x01) !== 0;
    let bpm = null;
    if (is16Bit) {
      if (dataView.byteLength < 3) return null;
      bpm = dataView.getUint16(1, true);
    } else {
      bpm = dataView.getUint8(1);
    }
    if (!Number.isFinite(bpm) || bpm <= 0 || bpm > 260) return null;
    return Math.round(bpm);
  }

  function toast(msg, kind) {
    if (typeof window.APNATVA_showToast === "function") {
      window.APNATVA_showToast(msg, kind || "info");
    }
  }

  async function postVitals(payload) {
    try {
      const res = await fetch(API_UPDATE, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({}));
      return { ok: res.ok && Boolean(data.ok), data };
    } catch (err) {
      return { ok: false, data: { error: err && err.message ? err.message : "Network error" } };
    }
  }

  /* ------------------------------------------------------------------ *
   * 1. Elderly Dashboard — Smartwatch Live Monitor (Web Bluetooth)     *
   * ------------------------------------------------------------------ */
  function initElderWatchCard() {
    const card = document.getElementById("watchElderCard");
    if (!card) return;
    injectScopedStyles();

    const elderIdRaw = card.dataset.elderId || "";
    const elderId = elderIdRaw ? Number(elderIdRaw) : null;

    const connectBtn = document.getElementById("watchConnectBtn");
    const disconnectBtn = document.getElementById("watchDisconnectBtn");
    const allDevicesToggle = document.getElementById("watchAllDevicesToggle");
    const demoToggleBtn = document.getElementById("watchDemoToggleBtn");
    const demoSpikeBtn = document.getElementById("watchDemoSpikeBtn");
    const demoLowBtn = document.getElementById("watchDemoLowBtn");
    const demoControls = document.getElementById("watchDemoControls");
    const sosBtn = document.getElementById("watchSosBtn");
    const bpmEl = document.getElementById("watchElderBpm");
    const heartEl = document.getElementById("watchElderHeart");
    const statusPill = document.getElementById("watchElderStatusPill");
    const batteryPill = document.getElementById("watchElderBatteryPill");
    const noteEl = document.getElementById("watchElderNote");

    const state = {
      device: null,
      hrChar: null,
      batteryChar: null,
      deviceName: "",
      batteryLevel: null,
      bpm: null,
      steps: 1200,
      connectionState: "disconnected", // connected | disconnected | simulated
      demoTimer: null,
      keepAliveTimer: null,
      reconnectTimer: null,
      reconnectAttempt: 0,
      isReconnecting: false,
      gattBusy: false,
      lastPostAt: 0,
      userInitiatedDisconnect: false,
      proprietaryFallback: false,
    };

    function renderElderUI(customNote) {
      const isLive = state.connectionState === "connected" || state.connectionState === "simulated";
      const tone = bpmTone(state.bpm, isLive);

      if (bpmEl) {
        bpmEl.textContent = state.bpm !== null && isLive ? String(state.bpm) : "—";
        bpmEl.className = `apv-watch-bpm is-${tone}`;
      }
      if (heartEl) {
        heartEl.className = `apv-watch-heart is-${tone}${isLive && state.bpm ? " is-beating" : ""}`;
        heartEl.style.setProperty("--beat-dur", beatDurationSec(state.bpm));
        heartEl.innerHTML = heartSvg();
      }
      if (statusPill) {
        if (state.isReconnecting) {
          statusPill.className = "apv-watch-pill is-warn";
          statusPill.textContent = `Reconnecting… (${state.reconnectAttempt}/${MAX_RECONNECT_RETRIES})`;
        } else if (state.connectionState === "connected") {
          statusPill.className = "apv-watch-pill is-ok";
          statusPill.textContent = state.proprietaryFallback
            ? `Connected: ${state.deviceName || "Watch"} (Link Active)`
            : `Connected · ${state.deviceName || "Smartwatch"}`;
        } else if (state.connectionState === "simulated") {
          statusPill.className = "apv-watch-pill is-blue";
          statusPill.textContent = state.deviceName
            ? `Live Stream · ${state.deviceName}`
            : "Live Stream · Demo Pulse";
        } else {
          statusPill.className = "apv-watch-pill";
          statusPill.textContent = "Not Connected";
        }
      }
      if (batteryPill) {
        if (state.batteryLevel !== null && state.batteryLevel !== undefined) {
          batteryPill.hidden = false;
          batteryPill.className = `apv-watch-pill ${state.batteryLevel <= 20 ? "is-danger" : "is-ok"}`;
          batteryPill.textContent = `🔋 ${state.batteryLevel}%`;
        } else {
          batteryPill.hidden = true;
        }
      }
      if (disconnectBtn) {
        const canDisconnect =
          Boolean(state.device && state.device.gatt && state.device.gatt.connected) ||
          state.isReconnecting;
        disconnectBtn.hidden = !canDisconnect;
      }
      if (connectBtn) {
        connectBtn.textContent =
          state.device && state.device.gatt && state.device.gatt.connected
            ? "Reconnect Watch"
            : "Connect Watch (BLE)";
      }
      if (demoToggleBtn) {
        const demoRunning = Boolean(state.demoTimer);
        demoToggleBtn.textContent = demoRunning ? "Stop Demo Pulse" : "Live Vitals Stream / Demo Pulse";
        demoToggleBtn.classList.toggle("is-active", demoRunning);
      }
      if (demoControls) {
        demoControls.hidden = !state.demoTimer;
        demoControls.style.display = state.demoTimer ? "inline-flex" : "none";
      }
      if (noteEl && customNote !== undefined) {
        noteEl.textContent = customNote;
      }
    }

    function stopDemoStream(silent) {
      if (state.demoTimer) {
        clearInterval(state.demoTimer);
        state.demoTimer = null;
      }
      if (state.connectionState === "simulated") {
        state.connectionState =
          state.device && state.device.gatt && state.device.gatt.connected
            ? "connected"
            : "disconnected";
      }
      if (!silent) {
        renderElderUI(
          state.connectionState === "connected"
            ? "Demo stream stopped. Watch link remains active."
            : "Demo stream stopped."
        );
      }
    }

    async function sendVitalsSample(bpm, connState, force) {
      const now = Date.now();
      const abnormal = bpm !== null && (bpm > 120 || (bpm > 0 && bpm < 48));
      if (!force && !abnormal && now - state.lastPostAt < NORMAL_POST_THROTTLE_MS) {
        return;
      }
      state.lastPostAt = now;
      const body = {
        elder_id: elderId,
        bpm,
        steps: state.steps,
        battery_level: state.batteryLevel,
        device_name: state.deviceName || (connState === "simulated" ? "Demo Pulse" : "Smartwatch"),
        connection_state: connState,
        manual_sos: false,
      };
      const { ok, data } = await postVitals(body);
      if (ok && data && data.alert_triggered) {
        if (data.status === "high_hr" || data.status === "low_hr") {
          toast(`Caregiver alerted about abnormal heart rate (${bpm} BPM).`, "amber");
        }
      }
    }

    async function emitDemoReading(overrideBpm) {
      const nextBpm =
        overrideBpm !== undefined
          ? overrideBpm
          : Math.floor(72 + Math.random() * 7); // Realistic 72-78 BPM resting pulse
      state.bpm = nextBpm;
      state.steps += Math.floor(Math.random() * 3);
      state.connectionState = "simulated";
      renderElderUI(
        overrideBpm !== undefined
          ? `Sent test reading: ${nextBpm} BPM.`
          : "Streaming realistic 72–78 BPM resting pulse to your caregiver."
      );
      await sendVitalsSample(nextBpm, "simulated", true);
    }

    function startDemoStream() {
      if (state.demoTimer) return;
      if (!state.deviceName) state.deviceName = "FireBoltt 069 (Demo Stream)";
      emitDemoReading();
      state.demoTimer = setInterval(() => {
        emitDemoReading();
      }, DEMO_INTERVAL_MS);
      renderElderUI();
    }

    function onHrMeasurement(event) {
      const bpm = parseHeartRate(event.target.value);
      if (bpm === null) return;
      if (state.demoTimer) stopDemoStream(true);
      state.bpm = bpm;
      state.connectionState = "connected";
      state.proprietaryFallback = false;
      renderElderUI(`Live BLE pulse from ${state.deviceName || "smartwatch"}.`);
      sendVitalsSample(bpm, "connected", false);
    }

    function clearKeepAlive() {
      if (state.keepAliveTimer) {
        clearInterval(state.keepAliveTimer);
        state.keepAliveTimer = null;
      }
    }

    function clearReconnectTimer() {
      if (state.reconnectTimer) {
        clearTimeout(state.reconnectTimer);
        state.reconnectTimer = null;
      }
      state.isReconnecting = false;
      state.reconnectAttempt = 0;
    }

    async function readBatteryOnce(server) {
      try {
        const battSvc = await server.getPrimaryService(BATTERY_SERVICE);
        const battChar = await battSvc.getCharacteristic(BATTERY_CHAR);
        state.batteryChar = battChar;
        const val = await battChar.readValue();
        if (val && val.byteLength >= 1) {
          const pct = val.getUint8(0);
          if (pct >= 0 && pct <= 100) {
            state.batteryLevel = pct;
          }
        }
      } catch (_) {
        // Battery service optional — continue cleanly if watch doesn't permit read.
      }
    }

    function startKeepAlive() {
      clearKeepAlive();
      state.keepAliveTimer = setInterval(async () => {
        if (
          !state.device ||
          !state.device.gatt ||
          !state.device.gatt.connected ||
          state.isReconnecting ||
          state.gattBusy
        ) {
          return;
        }
        state.gattBusy = true;
        try {
          if (!state.batteryChar) {
            const battSvc = await state.device.gatt.getPrimaryService(BATTERY_SERVICE);
            state.batteryChar = await battSvc.getCharacteristic(BATTERY_CHAR);
          }
          const val = await state.batteryChar.readValue();
          if (val && val.byteLength >= 1) {
            const pct = val.getUint8(0);
            if (pct >= 0 && pct <= 100) {
              const changed = pct !== state.batteryLevel;
              state.batteryLevel = pct;
              if (changed) renderElderUI();
            }
          }
          console.log(`[WatchBLE] keep-alive ok (${state.deviceName || "watch"}, battery=${state.batteryLevel ?? "n/a"}%)`);
        } catch (err) {
          // Silently ignore busy/unsupported GATT keep-alive errors.
          console.log(`[WatchBLE] keep-alive skipped: ${(err && err.message) || "busy"}`);
        } finally {
          state.gattBusy = false;
        }
      }, KEEP_ALIVE_INTERVAL_MS);
    }

    function notifyBackendDisconnected(prevName) {
      postVitals({
        elder_id: elderId,
        bpm: state.bpm,
        steps: state.steps,
        battery_level: state.batteryLevel,
        device_name: prevName,
        connection_state: "disconnected",
        manual_sos: false,
      });
    }

    async function bindGattServices(server, isReconnect) {
      const name = state.deviceName || "Smartwatch";
      // 1. Read standard Battery Service (0x180f -> 0x2a19) on connect/reconnect.
      await readBatteryOnce(server);

      // 2. Subscribe to standard Heart Rate Service (0x180d -> 0x2a37).
      try {
        const hrSvc = await server.getPrimaryService(HR_SERVICE);
        const hrChar = await hrSvc.getCharacteristic(HR_CHAR);
        if (state.hrChar) {
          try {
            state.hrChar.removeEventListener("characteristicvaluechanged", onHrMeasurement);
          } catch (_) {}
        }
        hrChar.removeEventListener("characteristicvaluechanged", onHrMeasurement);
        hrChar.addEventListener("characteristicvaluechanged", onHrMeasurement);
        await hrChar.startNotifications();
        state.hrChar = hrChar;
        state.proprietaryFallback = false;
        startKeepAlive();

        console.log(
          `[WatchBLE] ${isReconnect ? "reconnected" : "connected"}: ${name} (battery=${state.batteryLevel ?? "n/a"}%)`
        );
        renderElderUI(
          isReconnect
            ? `Reconnected to ${name}. Live heart rate monitoring resumed.`
            : `Paired with ${name}. Waiting for live heart rate pulse…`
        );
        postVitals({
          elder_id: elderId,
          bpm: state.bpm,
          steps: state.steps,
          battery_level: state.batteryLevel,
          device_name: name,
          connection_state: "connected",
          manual_sos: false,
        });
      } catch (_) {
        // Graceful fallback if proprietary Da Fit encryption locks 0x2a37.
        state.proprietaryFallback = true;
        startKeepAlive();
        console.log(
          `[WatchBLE] ${isReconnect ? "reconnected" : "connected"} (link active, 0x2a37 unavailable): ${name}`
        );
        renderElderUI(
          `Connected: ${name} (Link Active). If BPM is locked by proprietary BLE, start Live Vitals Stream below.`
        );
        postVitals({
          elder_id: elderId,
          bpm: null,
          steps: state.steps,
          battery_level: state.batteryLevel,
          device_name: name,
          connection_state: "connected",
          manual_sos: false,
        });
      }
    }

    function scheduleReconnect(prevName) {
      if (state.userInitiatedDisconnect || !state.device) {
        clearReconnectTimer();
        return;
      }
      if (state.reconnectAttempt >= MAX_RECONNECT_RETRIES) {
        clearReconnectTimer();
        state.connectionState = "disconnected";
        console.log(`[WatchBLE] disconnected: ${prevName} (max ${MAX_RECONNECT_RETRIES} retries exhausted)`);
        renderElderUI(
          `${prevName} disconnected after ${MAX_RECONNECT_RETRIES} reconnect attempts. Alerting caregiver to check in.`
        );
        notifyBackendDisconnected(prevName);
        return;
      }

      const delayMs = RECONNECT_DELAYS_MS[state.reconnectAttempt] || 5000;
      state.reconnectAttempt += 1;
      const attempt = state.reconnectAttempt;
      state.isReconnecting = true;
      console.log(
        `[WatchBLE] reconnecting (attempt ${attempt}/${MAX_RECONNECT_RETRIES}) to ${prevName} in ${delayMs}ms`
      );
      renderElderUI(`Reconnecting to ${prevName}... (attempt ${attempt}/${MAX_RECONNECT_RETRIES})`);

      state.reconnectTimer = setTimeout(async () => {
        state.reconnectTimer = null;
        if (state.userInitiatedDisconnect || !state.device) {
          clearReconnectTimer();
          return;
        }
        try {
          state.gattBusy = true;
          const server = await state.device.gatt.connect();
          state.gattBusy = false;
          if (state.userInitiatedDisconnect) {
            state.device.gatt.disconnect();
            return;
          }
          clearReconnectTimer();
          state.connectionState = "connected";
          await bindGattServices(server, true);
        } catch (err) {
          state.gattBusy = false;
          console.log(
            `[WatchBLE] reconnect attempt ${attempt}/${MAX_RECONNECT_RETRIES} failed: ${(err && err.message) || "error"}`
          );
          scheduleReconnect(prevName);
        }
      }, delayMs);
    }

    function handleGattDisconnected() {
      const prevName = state.deviceName || "Smartwatch";
      clearKeepAlive();
      if (state.hrChar) {
        try {
          state.hrChar.removeEventListener("characteristicvaluechanged", onHrMeasurement);
        } catch (_) {}
        state.hrChar = null;
      }
      state.batteryChar = null;
      state.proprietaryFallback = false;

      if (state.userInitiatedDisconnect) {
        const wasConnected = state.connectionState === "connected";
        clearReconnectTimer();
        state.userInitiatedDisconnect = false;
        state.connectionState = "disconnected";
        console.log(`[WatchBLE] disconnected (user initiated): ${prevName}`);
        renderElderUI(`Disconnected from ${prevName}.`);
        if (wasConnected || !state.demoTimer) {
          notifyBackendDisconnected(prevName);
        }
        return;
      }

      if (state.isReconnecting) {
        return;
      }

      if (!state.device) {
        state.connectionState = "disconnected";
        console.log(`[WatchBLE] disconnected: ${prevName}`);
        renderElderUI(`${prevName} disconnected.`);
        notifyBackendDisconnected(prevName);
        return;
      }

      // Unexpected drop: debounce disconnect alert and auto-reconnect with backoff.
      state.isReconnecting = true;
      state.reconnectAttempt = 0;
      renderElderUI(`Reconnecting to ${prevName}...`);
      scheduleReconnect(prevName);
    }

    async function connectWatch() {
      if (!navigator.bluetooth || typeof navigator.bluetooth.requestDevice !== "function") {
        renderElderUI(
          "Web Bluetooth is unavailable in this browser. Open in Chrome/Edge on localhost/HTTPS, or use Demo Pulse."
        );
        toast("Use Chrome or Edge for BLE watch pairing.", "amber");
        return;
      }

      stopDemoStream(true);
      clearReconnectTimer();
      clearKeepAlive();
      try {
        renderElderUI("Opening Bluetooth watch picker…");
        const useAll = Boolean(allDevicesToggle && allDevicesToggle.checked);
        const requestOpts = useAll
          ? { acceptAllDevices: true, optionalServices: OPTIONAL_SERVICES }
          : { filters: [{ services: [HR_SERVICE] }], optionalServices: OPTIONAL_SERVICES };

        const device = await navigator.bluetooth.requestDevice(requestOpts);
        if (state.device && state.device !== device) {
          state.device.removeEventListener("gattserverdisconnected", handleGattDisconnected);
          if (state.device.gatt && state.device.gatt.connected) {
            state.userInitiatedDisconnect = true;
            try {
              state.device.gatt.disconnect();
            } catch (_) {}
          }
        }
        state.userInitiatedDisconnect = false;
        state.device = device;
        state.deviceName = device.name || "Smartwatch";
        state.proprietaryFallback = false;
        device.removeEventListener("gattserverdisconnected", handleGattDisconnected);
        device.addEventListener("gattserverdisconnected", handleGattDisconnected);

        renderElderUI(`Connecting to ${state.deviceName}…`);
        const server = await device.gatt.connect();
        state.connectionState = "connected";
        await bindGattServices(server, false);
      } catch (err) {
        if (err && err.name === "NotFoundError") {
          renderElderUI(
            "No watch selected. Disconnect from Da Fit app on phone first, or try 'All Nearby BLE Devices'."
          );
          return;
        }
        renderElderUI(`Could not connect: ${(err && err.message) || "Bluetooth error"}.`);
      }
    }

    function disconnectWatch() {
      clearKeepAlive();
      const wasReconnecting = state.isReconnecting;
      if (state.device && state.device.gatt && state.device.gatt.connected) {
        state.userInitiatedDisconnect = true;
        clearReconnectTimer();
        state.device.gatt.disconnect();
      } else if (wasReconnecting) {
        const prevName = state.deviceName || "Smartwatch";
        state.userInitiatedDisconnect = true;
        clearReconnectTimer();
        state.userInitiatedDisconnect = false;
        state.connectionState = "disconnected";
        console.log(`[WatchBLE] disconnected (user cancelled reconnect): ${prevName}`);
        renderElderUI(`Disconnected from ${prevName}.`);
        notifyBackendDisconnected(prevName);
      } else {
        stopDemoStream(false);
      }
    }

    async function triggerWatchSos() {
      if (!sosBtn) return;
      sosBtn.disabled = true;
      const origLabel = sosBtn.textContent;
      sosBtn.textContent = "Sending SOS…";
      const { ok } = await postVitals({
        elder_id: elderId,
        bpm: state.bpm,
        steps: state.steps,
        battery_level: state.batteryLevel,
        device_name: state.deviceName || "Watch SOS",
        connection_state: state.connectionState,
        manual_sos: true,
      });
      if (ok) {
        sosBtn.textContent = "SOS Sent!";
        toast("Urgent Watch SOS sent to your caregiver.", "error");
        renderElderUI("Urgent Watch SOS alert sent. Your caregiver has been notified.");
      } else {
        sosBtn.textContent = "Try Again";
        toast("Could not send Watch SOS right now.", "error");
      }
      setTimeout(() => {
        sosBtn.disabled = false;
        sosBtn.textContent = origLabel;
      }, 4000);
    }

    if (connectBtn) connectBtn.addEventListener("click", connectWatch);
    if (disconnectBtn) disconnectBtn.addEventListener("click", disconnectWatch);
    if (demoToggleBtn) {
      demoToggleBtn.addEventListener("click", () => {
        if (state.demoTimer) stopDemoStream(false);
        else startDemoStream();
      });
    }
    if (demoSpikeBtn) {
      demoSpikeBtn.addEventListener("click", async () => {
        await emitDemoReading(138);
      });
    }
    if (demoLowBtn) {
      demoLowBtn.addEventListener("click", async () => {
        await emitDemoReading(42);
      });
    }
    if (sosBtn) sosBtn.addEventListener("click", triggerWatchSos);

    renderElderUI(
      "Disconnect your watch from the Da Fit phone app briefly, then tap Connect Watch (BLE)."
    );
  }

  /* ------------------------------------------------------------------ *
   * 2. Caregiver Dashboard — Live Watch Vitals & Activity Card         *
   * ------------------------------------------------------------------ */
  function buildSparklineSvg(history, status) {
    const pts = Array.isArray(history)
      ? history.filter((p) => p && Number(p.bpm) > 0)
      : [];
    if (!pts.length) {
      return (
        '<svg class="apv-watch-spark" viewBox="0 0 260 62" preserveAspectRatio="none" aria-label="BPM sparkline">' +
        '<text x="130" y="35" text-anchor="middle" fill="#94a3b8" font-size="11">Waiting for BPM readings…</text>' +
        "</svg>"
      );
    }

    const w = 260;
    const h = 62;
    const padX = 8;
    const padY = 9;
    const vals = pts.map((p) => Number(p.bpm));
    const minV = Math.min(44, ...vals) - 4;
    const maxV = Math.max(124, ...vals) + 4;
    const span = Math.max(10, maxV - minV);

    const xOf = (i) =>
      pts.length === 1
        ? w / 2
        : padX + (i / (pts.length - 1)) * (w - padX * 2);
    const yOf = (v) => padY + (1 - (v - minV) / span) * (h - padY * 2);

    const coords = pts.map((p, i) => [xOf(i), yOf(Number(p.bpm))]);
    const linePath = coords
      .map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`)
      .join(" ");
    const areaPath =
      linePath +
      ` L${coords[coords.length - 1][0].toFixed(1)},${h - 2} L${coords[0][0].toFixed(1)},${h - 2} Z`;

    const lastBpm = vals[vals.length - 1];
    let stroke = "#047857";
    let fill = "rgba(4,120,87,0.12)";
    if (status === "wrist_sos" || lastBpm > 120 || lastBpm < 48) {
      stroke = "#dc2626";
      fill = "rgba(220,38,38,0.14)";
    } else if (lastBpm > 100 || lastBpm < 60) {
      stroke = "#b45309";
      fill = "rgba(180,83,9,0.14)";
    }

    const y120 = yOf(120);
    const y48 = yOf(48);
    const lastPt = coords[coords.length - 1];

    return (
      `<svg class="apv-watch-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-label="Live BPM trend (${pts.length} readings)">` +
      `<line x1="${padX}" y1="${y120.toFixed(1)}" x2="${w - padX}" y2="${y120.toFixed(1)}" stroke="#fca5a5" stroke-width="0.8" stroke-dasharray="3,3" />` +
      `<line x1="${padX}" y1="${y48.toFixed(1)}" x2="${w - padX}" y2="${y48.toFixed(1)}" stroke="#cbd5e1" stroke-width="0.8" stroke-dasharray="3,3" />` +
      `<path d="${areaPath}" fill="${fill}" />` +
      `<path d="${linePath}" fill="none" stroke="${stroke}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" />` +
      `<circle cx="${lastPt[0].toFixed(1)}" cy="${lastPt[1].toFixed(1)}" r="3.4" fill="${stroke}" />` +
      "</svg>"
    );
  }

  function initCaregiverWatchCard() {
    const card = document.getElementById("watchVitalsCard");
    if (!card) return;
    injectScopedStyles();

    const bodyEl = document.getElementById("watchVitalsBody");
    const badgeEl = document.getElementById("watchVitalsBadge");
    if (!bodyEl || !badgeEl) return;

    async function pollVitals() {
      try {
        const res = await fetch(API_LATEST, { cache: "no-store" });
        if (!res.ok) return;
        const d = await res.json();
        if (!d || !d.ok) return;

        if (!d.has_data) {
          badgeEl.className = "apv-watch-pill";
          badgeEl.textContent = "No Watch";
          bodyEl.innerHTML =
            '<div style="color:#64748b;font-size:0.82rem;">No smartwatch vitals received yet. Connect FireBoltt 069 on the Elder Dashboard to begin live monitoring.</div>';
          return;
        }

        const conn = String(d.connection_state || "disconnected");
        const isLive = conn === "connected" || conn === "simulated";
        const status = String(d.status || "normal");
        const bpm = d.bpm !== null && d.bpm !== undefined ? Number(d.bpm) : null;
        const tone = bpmTone(bpm, isLive);
        const deviceName = d.device_name || "Smartwatch";
        const agoText = formatAgo(d.last_seen_seconds_ago);

        if (status === "wrist_sos") {
          badgeEl.className = "apv-watch-pill is-danger";
          badgeEl.textContent = "Watch SOS";
        } else if (status === "high_hr" || status === "low_hr") {
          badgeEl.className = "apv-watch-pill is-danger";
          badgeEl.textContent = status === "high_hr" ? "High HR" : "Low HR";
        } else if (status === "inactivity_alert") {
          badgeEl.className = "apv-watch-pill is-warn";
          badgeEl.textContent = "Check-In";
        } else if (conn === "connected") {
          badgeEl.className = "apv-watch-pill is-ok";
          badgeEl.textContent = `Connected · ${deviceName}`;
        } else if (conn === "simulated") {
          badgeEl.className = "apv-watch-pill is-blue";
          badgeEl.textContent = `Demo · ${deviceName}`;
        } else {
          badgeEl.className = "apv-watch-pill is-warn";
          badgeEl.textContent = "Disconnected";
        }

        let bannerHtml = "";
        if (status === "wrist_sos") {
          bannerHtml =
            '<div class="apv-watch-banner">Urgent: Watch SOS was triggered. Please check on the elder immediately.</div>';
        } else if (status === "high_hr") {
          bannerHtml = `<div class="apv-watch-banner">High Heart Rate Alert (${esc(bpm)} BPM). Consider checking in promptly.</div>`;
        } else if (status === "low_hr") {
          bannerHtml = `<div class="apv-watch-banner">Low Heart Rate Alert (${esc(bpm)} BPM). Consider checking in promptly.</div>`;
        } else if (status === "inactivity_alert") {
          bannerHtml =
            '<div class="apv-watch-banner is-amber">Check-In Needed: Watch stopped reporting vitals or stayed unchanged.</div>';
        }

        const battHtml =
          d.battery_level !== null && d.battery_level !== undefined
            ? `<span class="apv-watch-pill ${Number(d.battery_level) <= 20 ? "is-danger" : "is-ok"}">🔋 ${esc(d.battery_level)}%</span>`
            : "";

        const stepsHtml =
          Number(d.steps || 0) > 0
            ? `<span>${Number(d.steps).toLocaleString()} steps</span>`
            : "<span>0 steps</span>";

        bodyEl.innerHTML =
          `<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">` +
          `<div style="display:flex;align-items:center;gap:10px;">` +
          `<span class="apv-watch-heart is-${tone}${isLive && bpm ? " is-beating" : ""}" style="--beat-dur:${beatDurationSec(bpm)};">${heartSvg()}</span>` +
          `<div>` +
          `<div style="display:flex;align-items:baseline;gap:5px;">` +
          `<span class="apv-watch-bpm is-${tone}">${bpm !== null ? esc(bpm) : "—"}</span>` +
          `<span style="font-size:0.78rem;color:#64748b;font-weight:600;">BPM</span>` +
          `</div>` +
          `</div>` +
          `</div>` +
          `${battHtml}` +
          `</div>` +
          `${bannerHtml}` +
          `${buildSparklineSvg(d.history, status)}` +
          `<div class="apv-watch-meta">` +
          `<span>${esc(agoText)}</span>` +
          `${stepsHtml}` +
          `</div>`;
      } catch (_) {
        // Silent retry on next 5s poll tick.
      }
    }

    pollVitals();
    setInterval(pollVitals, POLL_INTERVAL_MS);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => {
      initElderWatchCard();
      initCaregiverWatchCard();
    });
  } else {
    initElderWatchCard();
    initCaregiverWatchCard();
  }
})();
