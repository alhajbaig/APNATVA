/**
 * APNATVA — Prescription OCR Studio & Clinical Doctor PDF Wiring
 * Prefix: ALL CSS classes use .apv-ocr-* (zero bleed into existing styles).
 *
 * ZERO modifications to talk.js, caregiver_voice.js, saathi_api.py, SOS,
 * or caregiver.js.
 */
(function () {
  "use strict";

  const root = document.getElementById("apvOcrModalRoot");
  const scanBtn = document.getElementById("apvScanRxBtn");
  const pdfBtn = document.getElementById("apvDownloadPdfBtn");
  const pdfDaysSelect = document.getElementById("apvPdfDaysSelect");

  // Shared toast fallback
  function notify(msg, type = "success") {
    if (typeof window.APNATVA_showToast === "function") {
      window.APNATVA_showToast(msg, type);
    } else {
      window.alert(msg);
    }
  }

  // ---- FEATURE 1: Download Doctor Report (PDF) ----
  if (pdfBtn) {
    pdfBtn.addEventListener("click", async () => {
      const days = pdfDaysSelect ? pdfDaysSelect.value : "30";
      const origHtml = pdfBtn.innerHTML;
      pdfBtn.disabled = true;
      pdfBtn.innerHTML = `<span class="apv-ocr-spinner" aria-hidden="true"></span> Generating PDF…`;
      try {
        const res = await fetch(`/api/caregiver/report/pdf?days=${encodeURIComponent(days)}`, {
          cache: "no-store",
        });
        if (!res.ok) {
          let errMsg = "Could not generate report.";
          try {
            const j = await res.json();
            if (j && j.error) errMsg = j.error;
          } catch (_) {}
          throw new Error(errMsg);
        }
        const blob = await res.blob();
        const disp = res.headers.get("Content-Disposition") || "";
        const m = disp.match(/filename="?([^";]+)"?/i);
        const filename = m ? m[1] : `APNATVA_Clinical_Report_${days}d.pdf`;
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 4000);
        notify("Clinical PDF report downloaded.", "success");
      } catch (err) {
        notify(err.message || "PDF export failed.", "error");
      } finally {
        pdfBtn.disabled = false;
        pdfBtn.innerHTML = origHtml;
      }
    });
  }

  if (!root || !scanBtn) return;

  // ---- Scoped .apv-ocr-* Styles ----
  const STYLE_ID = "apvOcrScopedStyle";
  if (!document.getElementById(STYLE_ID)) {
    const style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = `
      .apv-ocr-spinner {
        display: inline-block; width: 13px; height: 13px; border-radius: 50%;
        border: 2px solid currentColor; border-top-color: transparent;
        animation: apvOcrSpin 0.7s linear infinite; vertical-align: middle; margin-right: 4px;
      }
      @keyframes apvOcrSpin { to { transform: rotate(360deg); } }

      .apv-ocr-backdrop {
        position: fixed; inset: 0; z-index: 990;
        background: rgba(15, 23, 42, 0.56);
        backdrop-filter: blur(8px);
        display: flex; align-items: center; justify-content: center;
        padding: 18px;
      }
      .apv-ocr-modal {
        width: min(1140px, 100%);
        height: min(86vh, 780px);
        background: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-radius: 20px;
        box-shadow: 0 36px 80px -24px rgba(15, 23, 42, 0.45);
        display: flex; flex-direction: column; overflow: hidden;
      }
      .apv-ocr-header {
        display: flex; align-items: center; justify-content: space-between; gap: 14px;
        padding: 14px 20px; border-bottom: 1px solid #E2E8F0; background: #0F172A; color: #FFFFFF;
      }
      .apv-ocr-brand { display: flex; align-items: center; gap: 12px; }
      .apv-ocr-title { font-size: 1rem; font-weight: 700; letter-spacing: -0.02em; }
      .apv-ocr-sub { font-size: 0.74rem; color: #94A3B8; }
      .apv-ocr-close {
        width: 34px; height: 34px; border-radius: 999px; border: 1px solid rgba(255,255,255,0.2);
        background: transparent; color: #FFFFFF; font-size: 1.25rem; cursor: pointer;
      }
      .apv-ocr-close:hover { background: rgba(255,255,255,0.14); }

      .apv-ocr-body {
        flex: 1; display: grid; grid-template-columns: 44% 56%; min-height: 0; overflow: hidden;
      }
      .apv-ocr-left {
        background: #F8FAFC; border-right: 1px solid #E2E8F0;
        display: flex; flex-direction: column; min-height: 0;
      }
      .apv-ocr-viewer-bar {
        display: flex; align-items: center; justify-content: space-between; gap: 8px;
        padding: 10px 14px; border-bottom: 1px solid #E2E8F0; background: #FFFFFF; flex-wrap: wrap;
      }
      .apv-ocr-tool-btn {
        height: 28px; padding: 0 10px; border-radius: 8px; border: 1px solid #CBD5E1;
        background: #FFFFFF; color: #0F172A; font-size: 0.74rem; font-weight: 600; cursor: pointer;
      }
      .apv-ocr-tool-btn:hover { background: #F1F5F9; border-color: #2563EB; }
      .apv-ocr-canvas-wrap {
        flex: 1; overflow: auto; display: flex; align-items: center; justify-content: center; padding: 16px;
      }
      .apv-ocr-preview-img {
        max-width: 100%; max-height: 100%; border-radius: 10px;
        box-shadow: 0 8px 24px -10px rgba(15, 23, 42, 0.22);
        transition: transform 180ms ease; transform-origin: center center;
      }
      .apv-ocr-drop {
        border: 2px dashed #CBD5E1; border-radius: 16px; padding: 34px 24px;
        text-align: center; background: #FFFFFF; max-width: 340px;
      }
      .apv-ocr-drop h3 { margin: 0 0 8px; font-size: 1rem; color: #0F172A; }
      .apv-ocr-drop p { margin: 0 0 16px; font-size: 0.82rem; color: #64748B; }

      .apv-ocr-right {
        display: flex; flex-direction: column; min-height: 0; background: #FFFFFF;
      }
      .apv-ocr-meta-bar {
        padding: 12px 18px; border-bottom: 1px solid #E2E8F0; background: #F8FAFC;
        display: flex; flex-wrap: wrap; gap: 10px; align-items: center; font-size: 0.78rem; color: #0F172A;
      }
      .apv-ocr-disclaimer {
        margin: 12px 18px 0; padding: 9px 12px; border-radius: 10px;
        background: #FFFBEB; border: 1px solid #FDE68A; color: #92400E;
        font-size: 0.76rem; font-weight: 600;
      }
      .apv-ocr-warn {
        margin: 8px 18px 0; padding: 9px 12px; border-radius: 10px;
        background: #FFF1F2; border: 1px solid #FECDD3; color: #BE123C;
        font-size: 0.76rem; font-weight: 600;
      }
      .apv-ocr-list {
        flex: 1; overflow-y: auto; padding: 14px 18px; display: flex; flex-direction: column; gap: 12px;
      }
      .apv-ocr-card {
        border: 1px solid #E2E8F0; border-radius: 14px; padding: 12px 14px; background: #FFFFFF;
        display: flex; flex-direction: column; gap: 8px;
      }
      .apv-ocr-card.is-dup { border-color: #FDE68A; background: #FFFDF5; }
      .apv-ocr-card-top {
        display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
      }
      .apv-ocr-badges { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
      .apv-ocr-pill {
        font-size: 0.68rem; font-weight: 700; padding: 2px 8px; border-radius: 999px; border: 1px solid transparent;
      }
      .apv-ocr-pill-high { background: #ECFDF5; color: #047857; border-color: #A7F3D0; }
      .apv-ocr-pill-medium { background: #FFFBEB; color: #B45309; border-color: #FDE68A; }
      .apv-ocr-pill-low { background: #FFF1F2; color: #BE123C; border-color: #FECDD3; }
      .apv-ocr-pill-dup { background: #FFFBEB; color: #92400E; border-color: #FCD34D; }
      .apv-ocr-grid {
        display: grid; grid-template-columns: 1.4fr 1fr; gap: 8px;
      }
      .apv-ocr-field label {
        display: block; font-size: 0.66rem; font-weight: 700; color: #64748B;
        text-transform: uppercase; letter-spacing: 0.04em; margin-bottom: 3px;
      }
      .apv-ocr-input {
        width: 100%; height: 32px; border: 1px solid #CBD5E1; border-radius: 8px;
        padding: 0 9px; font-size: 0.82rem; font-family: inherit; color: #0F172A;
      }
      .apv-ocr-input:focus { outline: 2px solid #BFDBFE; border-color: #2563EB; }
      .apv-ocr-shorthand { font-size: 0.72rem; color: #2563EB; font-weight: 600; }
      .apv-ocr-uncertain { font-size: 0.72rem; color: #BE123C; font-weight: 600; }
      .apv-ocr-del {
        border: none; background: transparent; color: #94A3B8; font-size: 0.76rem; font-weight: 600; cursor: pointer;
      }
      .apv-ocr-del:hover { color: #F43F5E; }

      .apv-ocr-footer {
        display: flex; align-items: center; justify-content: space-between; gap: 10px;
        padding: 12px 18px; border-top: 1px solid #E2E8F0; background: #F8FAFC; flex-wrap: wrap;
      }
      @media (max-width: 860px) {
        .apv-ocr-modal { height: 94vh; }
        .apv-ocr-body { grid-template-columns: 1fr; grid-template-rows: 38% 62%; }
        .apv-ocr-left { border-right: none; border-bottom: 1px solid #E2E8F0; }
        .apv-ocr-grid { grid-template-columns: 1fr; }
      }
    `;
    document.head.appendChild(style);
  }

  let zoom = 1;
  let rotation = 0;
  let previewUrl = null;
  let meds = [];

  function esc(v) {
    const d = document.createElement("div");
    d.textContent = v == null ? "" : String(v);
    return d.innerHTML;
  }

  function closeModal() {
    root.innerHTML = "";
    if (previewUrl) {
      URL.revokeObjectURL(previewUrl);
      previewUrl = null;
    }
    zoom = 1;
    rotation = 0;
    meds = [];
  }

  function applyImgTransform() {
    const img = document.getElementById("apvOcrPreviewImg");
    if (img) img.style.transform = `scale(${zoom}) rotate(${rotation}deg)`;
  }

  function renderMeds() {
    const list = document.getElementById("apvOcrList");
    const countEl = document.getElementById("apvOcrSelCount");
    if (!list) return;

    const selectedCount = meds.filter((m) => m.selected).length;
    if (countEl) countEl.textContent = `${selectedCount} selected`;

    if (meds.length === 0) {
      list.innerHTML = `<div style="text-align:center; padding: 36px 16px; color:#64748B; font-size:0.86rem;">
        No medicines extracted yet. Upload a prescription photo or click <strong>+ Add Missing Medicine</strong>.
      </div>`;
      return;
    }

    list.innerHTML = "";
    meds.forEach((m, idx) => {
      const conf = m.confidence || "medium";
      const pillCls = conf === "high" ? "apv-ocr-pill-high" : conf === "low" ? "apv-ocr-pill-low" : "apv-ocr-pill-medium";
      const card = document.createElement("div");
      card.className = "apv-ocr-card" + (m.is_duplicate ? " is-dup" : "");
      card.innerHTML = `
        <div class="apv-ocr-card-top">
          <label style="display:flex; align-items:center; gap:8px; font-size:0.8rem; font-weight:700; color:#0F172A; cursor:pointer;">
            <input type="checkbox" data-role="sel" ${m.selected ? "checked" : ""} />
            Include in schedule
          </label>
          <div class="apv-ocr-badges">
            <span class="apv-ocr-pill ${pillCls}">${conf.toUpperCase()}</span>
            ${m.is_duplicate ? `<span class="apv-ocr-pill apv-ocr-pill-dup">Duplicate: ${esc(m.matched_existing_name || "exists")}</span>` : ""}
            <button type="button" class="apv-ocr-del" data-role="del">Remove</button>
          </div>
        </div>
        <div class="apv-ocr-grid">
          <div class="apv-ocr-field">
            <label>Medicine Name</label>
            <input class="apv-ocr-input" data-field="name" value="${esc(m.name)}" placeholder="e.g. Paracetamol" />
          </div>
          <div class="apv-ocr-field">
            <label>Strength &amp; Dosage</label>
            <input class="apv-ocr-input" data-field="dosage" value="${esc([m.strength, m.dosage].filter(Boolean).join(' · '))}" placeholder="500 mg · 1 tablet" />
          </div>
          <div class="apv-ocr-field">
            <label>Time(s) (24h HH:MM, comma-sep)</label>
            <input class="apv-ocr-input" data-field="times" value="${esc((m.suggested_times || []).join(', '))}" placeholder="09:00, 21:00" />
          </div>
          <div class="apv-ocr-field">
            <label>Timing / Notes</label>
            <input class="apv-ocr-input" data-field="notes" value="${esc(m.notes || m.timing || '')}" placeholder="After meal" />
          </div>
        </div>
        ${m.shorthand_expansion ? `<div class="apv-ocr-shorthand">Rx shorthand: ${esc(m.shorthand_expansion)}</div>` : ""}
        ${m.uncertainty_note ? `<div class="apv-ocr-uncertain">⚠ Verify handwriting: ${esc(m.uncertainty_note)}</div>` : ""}
        ${(m.sanity_flags || []).length ? `<div class="apv-ocr-uncertain">⚠ ${esc(m.sanity_flags.join(" · "))}</div>` : ""}
      `;

      card.querySelector('[data-role="sel"]').addEventListener("change", (e) => {
        meds[idx].selected = e.target.checked;
        if (countEl) countEl.textContent = `${meds.filter((x) => x.selected).length} selected`;
      });
      card.querySelector('[data-role="del"]').addEventListener("click", () => {
        meds.splice(idx, 1);
        renderMeds();
      });
      card.querySelectorAll("[data-field]").forEach((inp) => {
        inp.addEventListener("input", () => {
          const f = inp.dataset.field;
          if (f === "times") {
            meds[idx].suggested_times = inp.value.split(",").map((s) => s.trim()).filter(Boolean);
          } else if (f === "dosage") {
            meds[idx].strength = "";
            meds[idx].dosage = inp.value.trim();
          } else {
            meds[idx][f] = inp.value;
          }
        });
      });

      list.appendChild(card);
    });
  }

  function openModal() {
    zoom = 1;
    rotation = 0;
    meds = [];
    root.innerHTML = `
      <div class="apv-ocr-backdrop" id="apvOcrBackdrop" role="dialog" aria-modal="true" aria-label="Prescription OCR Studio">
        <div class="apv-ocr-modal">
          <div class="apv-ocr-header">
            <div class="apv-ocr-brand">
              <div>
                <div class="apv-ocr-title">APNATVA Prescription OCR Studio</div>
                <div class="apv-ocr-sub">AI extracts · Caregiver verifies · SQLite &amp; SAATHI sync</div>
              </div>
            </div>
            <button type="button" class="apv-ocr-close" id="apvOcrCloseBtn" aria-label="Close">×</button>
          </div>

          <div class="apv-ocr-body">
            <div class="apv-ocr-left">
              <div class="apv-ocr-viewer-bar">
                <div style="display:flex; gap:6px;">
                  <button type="button" class="apv-ocr-tool-btn" id="apvZoomIn">Zoom +</button>
                  <button type="button" class="apv-ocr-tool-btn" id="apvZoomOut">Zoom −</button>
                  <button type="button" class="apv-ocr-tool-btn" id="apvRotate">Rotate 90°</button>
                  <button type="button" class="apv-ocr-tool-btn" id="apvReset">Reset</button>
                </div>
                <label class="apv-ocr-tool-btn" style="cursor:pointer;">
                  Change Photo
                  <input type="file" id="apvOcrFileInput" accept="image/jpeg,image/png,image/webp" capture="environment" hidden />
                </label>
              </div>
              <div class="apv-ocr-canvas-wrap" id="apvOcrCanvasWrap">
                <div class="apv-ocr-drop">
                  <h3>Upload or Capture Prescription</h3>
                  <p>JPG, PNG, or WEBP up to 10 MB. Bright, flat photos give the highest accuracy.</p>
                  <label class="btn btn-primary btn-sm" style="cursor:pointer;">
                    Choose Photo
                    <input type="file" id="apvOcrInitialInput" accept="image/jpeg,image/png,image/webp" capture="environment" hidden />
                  </label>
                </div>
              </div>
            </div>

            <div class="apv-ocr-right">
              <div class="apv-ocr-meta-bar" id="apvOcrMetaBar">
                <span>Upload a prescription image to begin clinical extraction.</span>
              </div>
              <div class="apv-ocr-disclaimer">
                Always verify scanned medicines against the physical prescription before saving.
              </div>
              <div class="apv-ocr-warn" id="apvOcrWarn" hidden></div>
              <div class="apv-ocr-list" id="apvOcrList"></div>
              <div class="apv-ocr-footer">
                <button type="button" class="apv-ocr-tool-btn" id="apvAddMissingBtn">+ Add Missing Medicine</button>
                <div style="display:flex; align-items:center; gap:10px;">
                  <span id="apvOcrSelCount" style="font-size:0.76rem; color:#64748B; font-weight:600;">0 selected</span>
                  <button type="button" class="btn btn-outline btn-sm" id="apvOcrCancelBtn">Cancel</button>
                  <button type="button" class="btn btn-primary btn-sm" id="apvOcrConfirmBtn">Confirm &amp; Add Selected</button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    `;

    document.getElementById("apvOcrCloseBtn").addEventListener("click", closeModal);
    document.getElementById("apvOcrCancelBtn").addEventListener("click", closeModal);
    document.getElementById("apvOcrBackdrop").addEventListener("click", (e) => {
      if (e.target.id === "apvOcrBackdrop") closeModal();
    });
    document.getElementById("apvZoomIn").addEventListener("click", () => { zoom = Math.min(3, zoom + 0.25); applyImgTransform(); });
    document.getElementById("apvZoomOut").addEventListener("click", () => { zoom = Math.max(0.5, zoom - 0.25); applyImgTransform(); });
    document.getElementById("apvRotate").addEventListener("click", () => { rotation = (rotation + 90) % 360; applyImgTransform(); });
    document.getElementById("apvReset").addEventListener("click", () => { zoom = 1; rotation = 0; applyImgTransform(); });

    const onFile = (e) => {
      const f = e.target.files && e.target.files[0];
      if (f) handleScanFile(f);
    };
    document.getElementById("apvOcrFileInput").addEventListener("change", onFile);
    document.getElementById("apvOcrInitialInput").addEventListener("change", onFile);

    document.getElementById("apvAddMissingBtn").addEventListener("click", () => {
      meds.push({
        name: "",
        strength: "",
        dosage: "1 tablet",
        suggested_times: ["09:00"],
        notes: "After meal",
        confidence: "high",
        uncertainty_note: "",
        is_duplicate: false,
        sanity_flags: [],
        selected: true,
      });
      renderMeds();
    });

    document.getElementById("apvOcrConfirmBtn").addEventListener("click", handleConfirm);
    renderMeds();
  }

  async function handleScanFile(file) {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = URL.createObjectURL(file);
    zoom = 1;
    rotation = 0;
    const wrap = document.getElementById("apvOcrCanvasWrap");
    if (wrap) {
      wrap.innerHTML = `<img id="apvOcrPreviewImg" class="apv-ocr-preview-img" src="${previewUrl}" alt="Prescription preview" />`;
    }
    const meta = document.getElementById("apvOcrMetaBar");
    const warn = document.getElementById("apvOcrWarn");
    if (meta) meta.innerHTML = `<span class="apv-ocr-spinner"></span> Enhancing photo &amp; reading prescription…`;
    if (warn) warn.hidden = true;

    const fd = new FormData();
    fd.append("image", file);
    try {
      const res = await fetch("/api/caregiver/prescription/scan", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        if (meta) meta.textContent = "Scan failed.";
        if (warn) { warn.textContent = data.error || "Could not scan image."; warn.hidden = false; }
        return;
      }

      if (meta) {
        const parts = [];
        if (data.doctor_name) parts.push(`<strong>Doctor:</strong> ${esc(data.doctor_name)}`);
        if (data.clinic_name) parts.push(`<strong>Clinic:</strong> ${esc(data.clinic_name)}`);
        if (data.prescription_date) parts.push(`<strong>Date:</strong> ${esc(data.prescription_date)}`);
        parts.push(`<strong>Extracted:</strong> ${(data.medicines || []).length} medicine(s)`);
        meta.innerHTML = parts.join(" &nbsp;·&nbsp; ");
      }
      if (data.quality_warning && warn) {
        warn.textContent = `⚠ ${data.quality_warning}`;
        warn.hidden = false;
      }

      meds = (data.medicines || []).map((m) => ({
        ...m,
        selected: !m.is_duplicate, // Uncheck duplicates by default for clinical safety
      }));
      renderMeds();
    } catch (_) {
      if (meta) meta.textContent = "Network error while scanning.";
      if (warn) { warn.textContent = "Could not reach server. Please retry."; warn.hidden = false; }
    }
  }

  async function handleConfirm() {
    const chosen = meds.filter((m) => m.selected && String(m.name || "").trim().length >= 2);
    if (chosen.length === 0) {
      notify("Select at least one valid medicine with a name.", "error");
      return;
    }
    const btn = document.getElementById("apvOcrConfirmBtn");
    const orig = btn.textContent;
    btn.disabled = true;
    btn.innerHTML = `<span class="apv-ocr-spinner"></span> Saving…`;
    try {
      const res = await fetch("/api/caregiver/prescription/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ medicines: chosen }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Save failed");
      notify(data.message || "Medicines added!", "success");
      closeModal();
      document.getElementById("refreshBtn")?.click();
    } catch (err) {
      notify(err.message || "Could not save medicines.", "error");
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = orig; }
    }
  }

  scanBtn.addEventListener("click", openModal);
})();
