/**
 * APNATVA Caregiver Command Center — Multi-Elder Edition (Max 3)
 * Handles:
 * - Elderly Family Switcher bar & active_elderly_id session persistence
 * - "+ Register New Elder (X/3)" 3-step wizard with dynamic med/task rows
 * - Celebratory Credentials Handoff modal with one-click Copy buttons
 * - Active Elder Access card with Copy Login ID & PIN reset
 * - Strictly scoped KPIs, Medication Schedule CRUD, Tasks/Appointments,
 *   elder-tagged Notifications, Voice & Agent Activity Audit Log, & 15s polling
 */

(function () {
  "use strict";

  const POLL_INTERVAL_MS = 10000; // 10s live two-way sync

  const state = {
    elders: [],
    activeElderId: null,
    activeElder: null,
    maxLimit: 3,
    wizardStep: 1,
    analytics: null,
    activeMetric: "hourly",
  };

  // DOM Elements
  const activeElderHeading = document.getElementById("activeElderHeading");
  const lastUpdatedLabel = document.getElementById("lastUpdatedLabel");
  const elderPillsWrap = document.getElementById("elderPillsWrap");
  const openRegisterElderBtn = document.getElementById("openRegisterElderBtn");
  const elderCountLabel = document.getElementById("elderCountLabel");

  const topLoginCode = document.getElementById("topLoginCode");
  const topCopyCodeBtn = document.getElementById("topCopyCodeBtn");
  const kpiAdherenceBar = document.getElementById("kpiAdherenceBar");
  const kpiTakenBar = document.getElementById("kpiTakenBar");
  const kpiAdherence = document.getElementById("kpiAdherence");
  const kpiApprovedMeta = document.getElementById("kpiApprovedMeta");
  const kpiTaken = document.getElementById("kpiTaken");
  const kpiRemaining = document.getElementById("kpiRemaining");
  const kpiPendingApprovalMeta = document.getElementById("kpiPendingApprovalMeta");
  const kpiSkipped = document.getElementById("kpiSkipped");
  const kpiUnreadMeta = document.getElementById("kpiUnreadMeta");

  const medTableBody = document.getElementById("medTableBody");
  const medTableCount = document.getElementById("medTableCount");
  const routineList = document.getElementById("routineList");
  const routineCount = document.getElementById("routineCount");
  const draftsBanner = document.getElementById("draftsBanner");
  const draftsList = document.getElementById("draftsList");
  const draftsCountBadge = document.getElementById("draftsCountBadge");
  const openAddTaskBtn = document.getElementById("openAddTaskBtn");
  const openAddApptBtn = document.getElementById("openAddApptBtn");
  const addTaskModal = document.getElementById("addTaskModal");
  const closeTaskModalBtn = document.getElementById("closeTaskModalBtn");
  const cancelTaskModalBtn = document.getElementById("cancelTaskModalBtn");
  const addTaskForm = document.getElementById("addTaskForm");
  const addApptModal = document.getElementById("addApptModal");
  const closeApptModalBtn = document.getElementById("closeApptModalBtn");
  const cancelApptModalBtn = document.getElementById("cancelApptModalBtn");
  const addApptForm = document.getElementById("addApptForm");
  const elderAccessBody = document.getElementById("elderAccessBody");
  const accessCodeBadge = document.getElementById("accessCodeBadge");
  const notificationsList = document.getElementById("notificationsList");
  const notifUnreadCount = document.getElementById("notifUnreadCount");
  const auditList = document.getElementById("auditList");
  const arContainer = document.getElementById("caregiverActivityRibbon");
  const arSelectedLabel = document.getElementById("arSelectedLabel");
  const arPeakVal = document.getElementById("arPeakVal");
  const arAvgVal = document.getElementById("arAvgVal");
  const arTotalVal = document.getElementById("arTotalVal");
  const arElderBadge = document.getElementById("arElderBadge");
  const arTabs = document.querySelectorAll("[data-ar-tab]");
  let activityRibbon = null;

  // React Bits <ContextMeter /> mounts inside /caregiver/analytics
  const cmCompletionMount = document.getElementById("cmCompletionMount");
  const cmRemindersMount = document.getElementById("cmRemindersMount");
  const cmAgentsMount = document.getElementById("cmAgentsMount");
  const cmElderChip = document.getElementById("cmElderChip");
  const cmInspSwatch = document.getElementById("cmInspSwatch");
  const cmInspLabel = document.getElementById("cmInspLabel");
  const cmInspSource = document.getElementById("cmInspSource");
  const cmInspValue = document.getElementById("cmInspValue");
  const cmInspNote = document.getElementById("cmInspNote");
  const cmInspCta = document.getElementById("cmInspCta");
  let cmCompletion = null;
  let cmReminders = null;
  let cmAgents = null;
  let cmPinnedSource = null;

  const refreshBtn = document.getElementById("refreshBtn");
  const openAddModalBtn = document.getElementById("openAddModalBtn");
  const addMedModal = document.getElementById("addMedModal");
  const closeAddModalBtn = document.getElementById("closeAddModalBtn");
  const cancelAddModalBtn = document.getElementById("cancelAddModalBtn");
  const addMedForm = document.getElementById("addMedForm");
  const submitAddMedBtn = document.getElementById("submitAddMedBtn");
  const medTimeInput = document.getElementById("medTimeInput");
  const medTimeWheelMount = document.getElementById("medTimeWheelMount");
  const medTimeWheelReadout = document.getElementById("medTimeWheelReadout");
  let medTimeWheel = null;

  function fmt12h(hhmm) {
    const [hStr, mStr] = String(hhmm || "15:00").split(":");
    const h = Number(hStr) || 0;
    const m = String(Number(mStr) || 0).padStart(2, "0");
    const mer = h >= 12 ? "PM" : "AM";
    const h12 = h % 12 === 0 ? 12 : h % 12;
    return `${String(h12).padStart(2, "0")}:${m} ${mer}`;
  }

  function ensureMedTimeWheel() {
    if (!medTimeWheelMount || typeof window.createTimeWheel !== "function") return;
    if (!medTimeWheel) {
      medTimeWheel = window.createTimeWheel(medTimeWheelMount, {
        defaultValue: (medTimeInput && medTimeInput.value) || "15:00",
        format: "12h",
        minuteStep: 1,
        visibleRows: 5,
        rowHeight: 36,
        fontSize: 21,
        surfaceColor: "#F6F7F9",
        selectionColor: "#FFFFFF",
        inkColor: "#0A0F1C",
        ariaLabel: "Medicine scheduled time",
        onChange: (hhmm) => {
          if (medTimeInput) medTimeInput.value = hhmm;
          if (medTimeWheelReadout) medTimeWheelReadout.textContent = `Selected: ${fmt12h(hhmm)}`;
        },
      });
    }
    if (medTimeWheelReadout) {
      medTimeWheelReadout.textContent = `Selected: ${fmt12h(medTimeWheel.getValue())}`;
    }
  }

  // Wizard Modal
  const registerElderModal = document.getElementById("registerElderModal");
  const registerElderForm = document.getElementById("registerElderForm");
  const closeWizardBtn = document.getElementById("closeWizardBtn");
  const wizardCancelBtn = document.getElementById("wizardCancelBtn");
  const wizardPrevBtn = document.getElementById("wizardPrevBtn");
  const wizardNextBtn = document.getElementById("wizardNextBtn");
  const wizardSubmitBtn = document.getElementById("wizardSubmitBtn");
  const wizardStepSubtitle = document.getElementById("wizardStepSubtitle");
  const wizardMedsWrap = document.getElementById("wizardMedsWrap");
  const wizardTasksWrap = document.getElementById("wizardTasksWrap");
  const addWizardMedRowBtn = document.getElementById("addWizardMedRowBtn");
  const addWizardTaskRowBtn = document.getElementById("addWizardTaskRowBtn");

  // Handoff Modal
  const handoffModal = document.getElementById("handoffModal");
  const handoffSubtitle = document.getElementById("handoffSubtitle");
  const handoffLoginCode = document.getElementById("handoffLoginCode");
  const handoffPin = document.getElementById("handoffPin");
  const copyCodeBtn = document.getElementById("copyCodeBtn");
  const copyPinBtn = document.getElementById("copyPinBtn");
  const closeHandoffBtn = document.getElementById("closeHandoffBtn");
  const handoffDoneBtn = document.getElementById("handoffDoneBtn");

  // Mobile sidebar
  const mobileMenuBtn = document.getElementById("mobileMenuBtn");
  const cgSidebar = document.getElementById("cgSidebar");
  const sidebarBackdrop = document.getElementById("sidebarBackdrop");

  function esc(text) {
    const div = document.createElement("div");
    div.textContent = text == null ? "" : String(text);
    return div.innerHTML;
  }

  function formatShortTime(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString("en-IN", {
      hour: "2-digit",
      minute: "2-digit",
      day: "numeric",
      month: "short",
    });
  }

  async function copyText(val, label) {
    try {
      await navigator.clipboard.writeText(val);
      window.APNATVA_showToast(`${label} copied: ${val}`, "success");
    } catch (_) {
      window.APNATVA_showToast(`${label}: ${val}`, "neutral");
    }
  }

  function toggleMobileSidebar(open) {
    cgSidebar?.classList.toggle("is-open", open);
    sidebarBackdrop?.classList.toggle("is-open", open);
  }

  function toggleAddMedModal(open) {
    if (!addMedModal) return;
    if (open && !state.activeElderId) {
      window.APNATVA_showToast("Please register an elder first.", "amber");
      return;
    }
    addMedModal.hidden = !open;
    if (open) {
      ensureMedTimeWheel();
      document.getElementById("medNameInput")?.focus();
    }
  }

  // ------------------------------------------------------------------
  // Elder Family Switcher Bar
  // ------------------------------------------------------------------
  function renderElderSwitcher() {
    if (!elderPillsWrap) return;
    const count = state.elders.length;
    const limit = state.maxLimit || 3;
    const limitReached = count >= limit;

    if (elderCountLabel) elderCountLabel.textContent = `${count}/${limit}`;
    if (openRegisterElderBtn) {
      openRegisterElderBtn.disabled = limitReached;
      openRegisterElderBtn.textContent = limitReached
        ? `Limit reached (${count}/${limit})`
        : `+ Register New Elder`;
    }

    elderPillsWrap.innerHTML = "";
    if (count === 0) {
      elderPillsWrap.innerHTML = `<span class="notif-msg">No elders linked yet — click Register New Elder to get started.</span>`;
      return;
    }

    state.elders.forEach((el) => {
      const btn = document.createElement("button");
      btn.type = "button";
      const isActive = el.id === state.activeElderId;
      btn.className = `elder-pill ${isActive ? "is-active" : ""}`;
      btn.setAttribute("aria-pressed", String(isActive));

      const alertBadge =
        el.unread_notifications > 0
          ? `<span class="elder-pill-alert" title="${el.unread_notifications} unread alerts">${el.unread_notifications}</span>`
          : el.pending_meds_count > 0
          ? `<span class="elder-pill-pending">${el.pending_meds_count} left</span>`
          : `<span class="elder-pill-done">✓</span>`;

      btn.innerHTML = `
        <span class="elder-pill-left">
          <span class="elder-pill-name">${esc(el.display_name)}</span>
          <span class="elder-pill-code">${esc(el.login_code)}</span>
        </span>
        ${alertBadge}
      `;
      btn.addEventListener("click", () => switchActiveElder(el.id));
      elderPillsWrap.appendChild(btn);
    });
  }

  async function switchActiveElder(elderlyId) {
    if (elderlyId === state.activeElderId) return;
    try {
      const res = await fetch("/api/caregiver/active-elder", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ elderly_id: elderlyId }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Could not switch elder");
      state.activeElderId = elderlyId;
      await refreshAll(false);
      window.APNATVA_showToast(`Switched to ${data.elder?.display_name || "elder"}.`, "success");
    } catch (err) {
      window.APNATVA_showToast(err.message || "Switch failed.", "error");
    }
  }

  // ------------------------------------------------------------------
  // KPIs, Schedule, Tasks/Appointments, Elder Access, Alerts, Audit Log
  // ------------------------------------------------------------------
  function renderKpis(kpis, draftsCount = 0) {
    if (!kpis) return;
    const totalMeds = Number(kpis.total_approved || 0);
    const takenMeds = Number(kpis.taken || 0);
    const pct = Number(kpis.adherence_percent || 0);
    const tasksDone = Number(kpis.tasks_completed || 0);
    const tasksTotal = Number(kpis.tasks_total || 0);
    const missed = Number(kpis.missed_escalations || 0);
    const skipped = Number(kpis.skipped || 0);
    const pendingApprovals = Number(kpis.pending_approval || 0) + Number(draftsCount || 0) + Number(kpis.pending_join_requests || 0);

    // 1. Medicines Taken Today (X / Y)
    if (kpiAdherence) kpiAdherence.textContent = totalMeds > 0 ? `${takenMeds} / ${totalMeds}` : "0 / 0";
    if (kpiAdherenceBar) kpiAdherenceBar.style.width = `${pct}%`;
    if (kpiApprovedMeta) kpiApprovedMeta.textContent = totalMeds > 0 ? `${pct}% adherence today` : "No approved doses yet";

    // 2. Missed / Escalated (N)
    if (kpiSkipped) kpiSkipped.textContent = String(missed > 0 ? missed : skipped);
    if (kpiUnreadMeta) {
      kpiUnreadMeta.textContent = missed > 0
        ? `${missed} escalated · ${skipped} skipped`
        : `${skipped} skipped · ${kpis.unread_notifications} unread`;
    }

    // 3. Tasks Completed (X / Y)
    if (kpiTaken) kpiTaken.textContent = `${tasksDone} / ${tasksTotal}`;
    if (kpiTakenBar) {
      kpiTakenBar.style.width = `${tasksTotal > 0 ? Math.round((tasksDone / tasksTotal) * 100) : 0}%`;
    }
    const kpiTasksMeta = document.getElementById("kpiTasksMeta");
    if (kpiTasksMeta) kpiTasksMeta.textContent = tasksTotal > 0 ? `${tasksTotal - tasksDone} remaining` : "No routine tasks yet";

    // 4. Pending Approvals (drafts + pending meds + join requests)
    if (kpiRemaining) kpiRemaining.textContent = String(pendingApprovals);
    if (kpiPendingApprovalMeta) {
      kpiPendingApprovalMeta.textContent = pendingApprovals > 0
        ? "Drafts, meds & join requests"
        : "All caught up";
    }

    const cnt = Number(kpis.unread_notifications || 0);
    const navNotifBadge = document.getElementById("navNotifBadge");
    if (navNotifBadge) {
      navNotifBadge.hidden = cnt <= 0;
      navNotifBadge.textContent = String(cnt);
    }
    const topNotifBadge = document.getElementById("topNotifBadge");
    if (topNotifBadge) {
      topNotifBadge.hidden = cnt <= 0;
      topNotifBadge.textContent = String(cnt);
    }
  }

  function renderOverviewWidgets(medicines, tasks, logs) {
    const tlEl = document.getElementById("overviewTimelineList");
    if (tlEl) {
      const items = [];
      (medicines || []).filter((m) => m.approval_status === "approved").forEach((m) => {
        const hasStock = m.stock_count !== null && m.stock_count !== undefined;
        const stockText = hasStock
          ? ` · ${Number(m.stock_count)} left`
          : "";
        items.push({
          sort: m.scheduled_time || "99:99",
          time: m.scheduled_time_label || m.scheduled_time,
          title: `${m.medication_name} (${m.dosage})${stockText}`,
          chip: m.last_taken_status === "confirmed" ? "chip-ok" : m.last_taken_status === "skipped" ? "chip-err" : "chip-blue",
          label: m.last_taken_status === "confirmed" ? "Taken" : m.last_taken_status === "skipped" ? "Skipped" : "Due",
        });
      });
      (tasks || []).filter((t) => t.status !== "draft" && t.status !== "cancelled").forEach((t) => {
        const tm = t.due_at ? formatShortTime(t.due_at) : "Today";
        items.push({
          sort: (t.due_at || "").slice(11, 16) || "23:59",
          time: tm,
          title: t.title,
          chip: t.status === "completed" ? "chip-ok" : "chip-warn",
          label: t.status === "completed" ? "Done" : "Task",
        });
      });
      items.sort((a, b) => a.sort.localeCompare(b.sort));
      if (items.length === 0) {
        tlEl.innerHTML = `<div class="empty-state"><p>No medicines or tasks scheduled yet.</p></div>`;
      } else {
        tlEl.innerHTML = items
          .slice(0, 8)
          .map(
            (it) => `
              <div class="ov-tl-row">
                <div class="ov-tl-left">
                  <span class="ov-tl-time tabular">${esc(it.time)}</span>
                  <span class="ov-tl-name">${esc(it.title)}</span>
                </div>
                <span class="chip ${it.chip}">${esc(it.label)}</span>
              </div>
            `
          )
          .join("");
      }
    }

    const recentEl = document.getElementById("overviewRecentStrip");
    if (recentEl) {
      const latest = (logs || []).slice(0, 5);
      if (latest.length === 0) {
        recentEl.innerHTML = `<p class="notif-msg">No recent activity logged yet.</p>`;
      } else {
        recentEl.innerHTML = latest
          .map(
            (l) => `
              <div class="ov-recent-row">
                <span>${esc(l.summary)}</span>
                <span class="meta-time tabular" style="white-space:nowrap;">${esc(formatShortTime(l.created_at))}</span>
              </div>
            `
          )
          .join("");
      }
    }
  }

  function renderLowStockBanner(medicines) {
    let el = document.getElementById("apvLowStockBanner");
    const host = document.getElementById("overview");
    if (!host) return;
    const low = (medicines || []).filter(
      (m) => m.stock_count !== null && m.stock_count !== undefined && Number(m.stock_count) <= Number(m.low_stock_threshold ?? 3)
    );
    if (low.length === 0) {
      if (el) el.remove();
      return;
    }
    if (!el) {
      el = document.createElement("div");
      el.id = "apvLowStockBanner";
      el.style.cssText =
        "margin-bottom:14px;padding:11px 16px;border-radius:12px;border:1px solid #FECDD3;" +
        "background:#FFF1F2;color:#BE123C;display:flex;align-items:center;justify-content:space-between;" +
        "gap:12px;flex-wrap:wrap;font-size:0.86rem;font-weight:600;";
      host.insertBefore(el, host.children[1] || host.firstChild);
    }
    const itemsText = low.map((m) => `${esc(m.medication_name)} (${Number(m.stock_count)} left)`).join(" · ");
    el.innerHTML = `<span>💊 Low-Stock / Refill Alert (${esc(state.activeElder?.display_name || "Elder")}): ${itemsText}</span>
      <button type="button" class="btn btn-outline btn-sm" id="apvQuickRefillJumpBtn" style="border-color:#FDA4AF;color:#BE123C;">Restock</button>`;
    el.querySelector("#apvQuickRefillJumpBtn")?.addEventListener("click", () => {
      const target = document.getElementById("medTableBody");
      if (target) target.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  }

  function renderMedicines(medicines) {
    medTableCount.textContent = `${medicines.length} item${medicines.length === 1 ? "" : "s"}`;
    if (!state.activeElderId) {
      medTableBody.innerHTML = `<tr><td colspan="5" class="empty-state">Register an elder to manage medicines.</td></tr>`;
      return;
    }
    if (medicines.length === 0) {
      medTableBody.innerHTML = `<tr><td colspan="5" class="empty-state">No medicines scheduled for ${esc(state.activeElder?.display_name || "this elder")}. Click <strong>+ Add Medicine</strong>.</td></tr>`;
      return;
    }

    medTableBody.innerHTML = "";
    medicines.forEach((med) => {
      const tr = document.createElement("tr");
      const approvalClass = med.approval_status === "approved" ? "chip-approved" : "chip-pending";
      const approvalText = med.approval_status === "approved" ? "Approved" : "Pending";
      const toggleLabel = med.approval_status === "approved" ? "Set Pending" : "Approve";
      const todayClass =
        med.last_taken_status === "confirmed"
          ? "chip-confirmed"
          : med.last_taken_status === "skipped"
          ? "chip-skipped"
          : "chip-unconfirmed";
      const todayText =
        med.last_taken_status === "confirmed"
          ? "Taken ✓"
          : med.last_taken_status === "skipped"
          ? "Skipped"
          : "Pending";

      const canRemind = med.approval_status === "approved" && med.last_taken_status !== "confirmed";
      const hasStock = med.stock_count !== null && med.stock_count !== undefined;
      const stockNum = hasStock ? Number(med.stock_count) : null;
      const thresh = Number(med.low_stock_threshold ?? 3);
      const isLow = hasStock && stockNum <= thresh;
      const stockBadgeHtml = hasStock
        ? `<span class="chip ${isLow ? "chip-skipped" : "chip-confirmed"} tabular" style="margin-left:6px; font-size:0.7rem;" title="Remaining tablets">${stockNum} left</span>`
        : `<button type="button" class="chip chip-unconfirmed" data-action="refill-chip" style="margin-left:6px; font-size:0.7rem; cursor:pointer; border:1px dashed #CBD5E1;" title="Click to set current tablet count">Set stock</button>`;
      tr.innerHTML = `
        <td>
          <div class="med-cell-name">${esc(med.medication_name)}${stockBadgeHtml}</div>
          <div class="med-cell-sub">${esc(med.dosage)} · ${esc(med.instructions)}</div>
        </td>
        <td style="white-space: nowrap;">${esc(med.scheduled_time_label)}</td>
        <td><span class="chip ${approvalClass}">${approvalText}</span></td>
        <td><span class="chip ${todayClass}">${todayText}</span></td>
        <td>
          <div class="row-actions">
            ${canRemind ? `<button type="button" class="btn btn-primary btn-sm" data-action="remind">🔔 Remind</button>` : ""}
            <button type="button" class="btn btn-outline btn-sm" data-action="refill">+ Refill</button>
            <button type="button" class="btn btn-outline btn-sm" data-action="toggle">${toggleLabel}</button>
            <button type="button" class="btn btn-danger-outline btn-sm" data-action="delete">Delete</button>
          </div>
        </td>
      `;
      tr.querySelector('[data-action="remind"]')?.addEventListener("click", (e) =>
        sendManualReminder(med.id, e.currentTarget)
      );
      const openRefillPrompt = async () => {
        const curTxt = hasStock ? `${stockNum}` : "not set yet";
        const ans = window.prompt(
          hasStock
            ? `Add tablets to ${med.medication_name} (currently ${curTxt} left):`
            : `Set current tablet count for ${med.medication_name}:`,
          "10"
        );
        if (ans === null) return;
        const qty = parseInt(String(ans).trim(), 10);
        if (Number.isNaN(qty) || qty < 0) {
          window.APNATVA_showToast("Enter a valid number of tablets.", "error");
          return;
        }
        try {
          const res = await fetch("/api/refill/stock", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              elderly_id: state.activeElderId,
              medicine_id: med.id,
              quantity: qty,
              mode: hasStock ? "add" : "set",
            }),
          });
          const data = await res.json();
          if (!res.ok || !data.ok) throw new Error(data.error || "Refill failed");
          window.APNATVA_showToast(data.message || "Stock updated!", "success");
          await refreshAll(false);
        } catch (err) {
          window.APNATVA_showToast(err.message, "error");
        }
      };
      tr.querySelector('[data-action="refill"]')?.addEventListener("click", openRefillPrompt);
      tr.querySelector('[data-action="refill-chip"]')?.addEventListener("click", openRefillPrompt);
      tr.querySelector('[data-action="toggle"]').addEventListener("click", () => toggleApproval(med.id));
      tr.querySelector('[data-action="delete"]').addEventListener("click", () =>
        deleteMedicine(med.id, med.medication_name)
      );
      medTableBody.appendChild(tr);
    });
  }

  function renderDrafts(drafts) {
    if (!draftsBanner || !draftsList || !draftsCountBadge) return;
    const activeSection = (document.getElementById("overview")?.dataset.activeSection || "overview").toLowerCase();
    if (activeSection !== "overview" && activeSection !== "routine") {
      draftsBanner.hidden = true;
      return;
    }
    const list = drafts || [];
    if (list.length === 0) {
      draftsBanner.hidden = true;
      return;
    }
    draftsBanner.hidden = false;
    draftsCountBadge.textContent = `${list.length} draft${list.length === 1 ? "" : "s"}`;
    draftsList.innerHTML = "";
    list.forEach((d) => {
      const card = document.createElement("div");
      card.className = "draft-item";
      const icon = d.kind === "appointment" ? "🩺" : "📅";
      card.innerHTML = `
        <div>
          <div class="notif-title">${icon} ${esc(d.title)} <span class="chip chip-pending">Draft ${esc(d.kind)}</span></div>
          <p class="notif-msg">${esc(formatShortTime(d.when))}${d.notes ? ` · ${esc(d.notes)}` : ""}</p>
        </div>
        <div class="row-actions">
          <button type="button" class="btn btn-primary btn-sm" data-draft-approve>Approve ✓</button>
          <button type="button" class="btn btn-danger-outline btn-sm" data-draft-dismiss>Dismiss</button>
        </div>
      `;
      card.querySelector("[data-draft-approve]").addEventListener("click", async () => {
        const url = d.kind === "appointment" ? `/api/appointments/${d.id}/approve` : `/api/tasks/${d.id}/approve`;
        try {
          const data = await window.APNATVA_fetchJSON(url, { method: "PATCH" });
          window.APNATVA_showToast(data.message, "success");
          await refreshAll(false);
        } catch (err) {
          window.APNATVA_showToast(err.message, "error");
        }
      });
      card.querySelector("[data-draft-dismiss]").addEventListener("click", async () => {
        const url = d.kind === "appointment" ? `/api/appointments/${d.id}` : `/api/tasks/${d.id}`;
        try {
          const data = await window.APNATVA_fetchJSON(url, { method: "DELETE" });
          window.APNATVA_showToast(data.message, "neutral");
          await refreshAll(false);
        } catch (err) {
          window.APNATVA_showToast(err.message, "error");
        }
      });
      draftsList.appendChild(card);
    });
  }

  function renderRoutine(tasks, appointments) {
    const activeTasks = (tasks || []).filter((t) => t.status !== "draft");
    const activeAppts = (appointments || []).filter((a) => a.status !== "draft");
    const total = activeTasks.length + activeAppts.length;
    routineCount.textContent = `${total} item${total === 1 ? "" : "s"}`;
    if (total === 0) {
      routineList.innerHTML = `<div class="empty-state"><p>No routine tasks or appointments for this elder yet.</p></div>`;
      return;
    }

    routineList.innerHTML = "";
    activeTasks.forEach((t) => {
      const card = document.createElement("div");
      card.className = "notif-item";
      const isDone = t.status === "completed";
      card.innerHTML = `
        <div class="notif-top">
          <span class="notif-title">${isDone ? "✅" : "🕒"} ${esc(t.title)}</span>
          <span class="chip ${isDone ? "chip-confirmed" : "chip-unconfirmed"}">${esc(t.status)}</span>
        </div>
        ${t.description ? `<p class="notif-msg">${esc(t.description)}</p>` : ""}
        <div class="notif-foot">
          <span class="meta-time">${esc(formatShortTime(t.due_at))}</span>
          <div class="row-actions">
            <button type="button" class="btn btn-outline btn-sm" data-task-toggle>${isDone ? "Reopen" : "Complete"}</button>
            <button type="button" class="btn btn-danger-outline btn-sm" data-task-del>Delete</button>
          </div>
        </div>
      `;
      card.querySelector("[data-task-toggle]").addEventListener("click", async () => {
        try {
          await window.APNATVA_fetchJSON(`/api/tasks/${t.id}/toggle`, { method: "POST" });
          await refreshAll(false);
        } catch (err) { window.APNATVA_showToast(err.message, "error"); }
      });
      card.querySelector("[data-task-del]").addEventListener("click", async () => {
        if (!window.confirm(`Delete task "${t.title}"?`)) return;
        try {
          await window.APNATVA_fetchJSON(`/api/tasks/${t.id}`, { method: "DELETE" });
          await refreshAll(false);
        } catch (err) { window.APNATVA_showToast(err.message, "error"); }
      });
      routineList.appendChild(card);
    });

    activeAppts.forEach((a) => {
      const card = document.createElement("div");
      card.className = "notif-item";
      card.innerHTML = `
        <div class="notif-top">
          <span class="notif-title">🩺 ${esc(a.doctor_name)} (${esc(a.specialty)})</span>
          <span class="chip ${a.status === "completed" ? "chip-confirmed" : "chip-medicine_query"}">${esc(a.status)}</span>
        </div>
        <p class="notif-msg">${esc(a.clinic_name || "")}${a.notes ? ` · ${esc(a.notes)}` : ""}</p>
        <div class="notif-foot">
          <span class="meta-time">${esc(formatShortTime(a.appointment_at))}</span>
          <div class="row-actions">
            ${a.status !== "completed" ? `<button type="button" class="btn btn-outline btn-sm" data-appt-done>Done</button>` : ""}
            <button type="button" class="btn btn-danger-outline btn-sm" data-appt-del>Delete</button>
          </div>
        </div>
      `;
      card.querySelector("[data-appt-done]")?.addEventListener("click", async () => {
        try {
          await window.APNATVA_fetchJSON(`/api/appointments/${a.id}/status`, {
            method: "PATCH", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: "completed" }),
          });
          await refreshAll(false);
        } catch (err) { window.APNATVA_showToast(err.message, "error"); }
      });
      card.querySelector("[data-appt-del]").addEventListener("click", async () => {
        if (!window.confirm(`Delete appointment with "${a.doctor_name}"?`)) return;
        try {
          await window.APNATVA_fetchJSON(`/api/appointments/${a.id}`, { method: "DELETE" });
          await refreshAll(false);
        } catch (err) { window.APNATVA_showToast(err.message, "error"); }
      });
      routineList.appendChild(card);
    });
  }

  function renderElderAccess(elder) {
    if (!elderAccessBody || !accessCodeBadge) return;
    if (!elder) {
      accessCodeBadge.textContent = "—";
      elderAccessBody.innerHTML = `<p class="notif-msg">No elder selected yet.</p>`;
      return;
    }

    accessCodeBadge.textContent = elder.login_code;
    elderAccessBody.innerHTML = `
      <div class="access-meta">
        <div><strong>${esc(elder.full_name)}</strong></div>
        <div class="med-cell-sub">
          ${elder.age ? `Age ${elder.age} · ` : ""}${elder.blood_group ? `${esc(elder.blood_group)} · ` : ""}Language: ${esc(elder.language_pref)}
        </div>
      </div>
      <div class="access-id-row">
        <div>
          <span class="cred-label">Unique Login ID</span>
          <div class="access-code tabular">${esc(elder.login_code)}</div>
        </div>
        <button type="button" class="btn btn-outline btn-sm" id="copyActiveCodeBtn">Copy ID</button>
      </div>
      <div class="pin-reset-row">
        <input type="text" id="resetPinInput" class="form-input tabular" maxlength="4" inputmode="numeric" pattern="[0-9]*" placeholder="4-digit PIN (blank = unique auto)" style="min-height: 36px; padding: 6px 12px; font-size: 0.86rem;" />
        <button type="button" class="btn btn-dark btn-sm" id="resetPinBtn">Reset PIN</button>
      </div>
      <div class="rem-settings-box">
        <div class="rem-settings-head">
          <span class="cred-label">Smart Reminder Timing (IST)</span>
          <span class="med-cell-sub">Max 2 snoozes before escalation</span>
        </div>
        <div class="form-row-2" style="margin-top:8px;">
          <div class="form-group" style="margin-bottom:0;">
            <label class="form-label" for="remNudgeInput" style="font-size:0.78rem;">First Nudge (1–30 min)</label>
            <input type="number" id="remNudgeInput" class="form-input tabular" min="1" max="30" value="${Number(elder.nudge_delay_mins || 5)}" style="min-height:36px; padding:6px 10px;" />
          </div>
          <div class="form-group" style="margin-bottom:0;">
            <label class="form-label" for="remEscalateInput" style="font-size:0.78rem;">Escalate After (2–60 min)</label>
            <input type="number" id="remEscalateInput" class="form-input tabular" min="2" max="60" value="${Number(elder.escalate_delay_mins || 10)}" style="min-height:36px; padding:6px 10px;" />
          </div>
        </div>
        <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap; margin-top:10px;">
          <button type="button" class="btn btn-outline btn-sm" id="accessRemindMedBtn">🔔 Remind Medicine Now</button>
          <button type="button" class="btn btn-primary btn-sm" id="saveRemSettingsBtn">Save Timing</button>
        </div>
      </div>
    `;
    document.getElementById("accessRemindMedBtn")?.addEventListener("click", (e) =>
      sendManualReminder(null, e.currentTarget)
    );
    document.getElementById("copyActiveCodeBtn")?.addEventListener("click", () =>
      copyText(elder.login_code, "Login ID")
    );
    document.getElementById("saveRemSettingsBtn")?.addEventListener("click", async () => {
      const nudgeVal = Number(document.getElementById("remNudgeInput")?.value);
      const escVal = Number(document.getElementById("remEscalateInput")?.value);
      if (!Number.isInteger(nudgeVal) || nudgeVal < 1 || nudgeVal > 30) {
        window.APNATVA_showToast("First nudge must be 1–30 minutes.", "error");
        return;
      }
      if (!Number.isInteger(escVal) || escVal < 2 || escVal > 60 || escVal <= nudgeVal) {
        window.APNATVA_showToast("Escalation delay must be 2–60 min and greater than nudge.", "error");
        return;
      }
      try {
        const res = await fetch("/api/caregiver/elder-reminder-settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            elderly_id: elder.id,
            nudge_delay_mins: nudgeVal,
            escalate_delay_mins: escVal,
          }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) throw new Error(data.error || "Could not save timing.");
        window.APNATVA_showToast(data.message, "success");
        await refreshAll(false);
      } catch (err) {
        window.APNATVA_showToast(err.message, "error");
      }
    });
    document.getElementById("resetPinBtn")?.addEventListener("click", async () => {
      const customPin = (document.getElementById("resetPinInput")?.value || "").trim();
      try {
        const res = await fetch("/api/caregiver/elder-pin", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ elderly_id: elder.id, new_pin: customPin }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) throw new Error(data.error || "Reset failed");
        openHandoffModal(elder.display_name, data.login_code, data.new_pin, "PIN updated successfully!");
        await refreshAll(false);
      } catch (err) {
        window.APNATVA_showToast(err.message, "error");
      }
    });
  }

  function renderNotifications(notifications) {
    const unread = notifications.filter((n) => !n.is_read).length;
    notifUnreadCount.textContent = `${unread} unread`;
    if (notifications.length === 0) {
      notificationsList.innerHTML = `<div class="empty-state"><p>All calm! Skip alerts for this elder appear here automatically.</p></div>`;
      return;
    }

    notificationsList.innerHTML = "";
    notifications.forEach((n) => {
      const item = document.createElement("div");
      item.className = `notif-item ${n.is_read ? "" : "is-unread"}`;
      item.innerHTML = `
        <div class="notif-top">
          <span class="notif-title">${n.is_read ? "" : "● "}${esc(n.title)}</span>
          <span class="chip ${n.is_read ? "chip-unconfirmed" : "chip-skipped"}">${esc(n.elder_name || "Elder")}</span>
        </div>
        <p class="notif-msg">${esc(n.message)}</p>
        <div class="notif-foot">
          <span class="meta-time">${esc(formatShortTime(n.created_at))}</span>
          ${n.is_read ? "" : `<button type="button" class="btn btn-outline btn-sm" data-read-id="${n.id}">Mark Read</button>`}
        </div>
      `;
      const btn = item.querySelector("[data-read-id]");
      if (btn) btn.addEventListener("click", () => markNotificationRead(n.id));
      notificationsList.appendChild(item);
    });
  }

  function intentChipClass(intent, status) {
    const key = (intent || "").toLowerCase();
    if (
      key === "medicine_query" ||
      key === "schedule_query" ||
      key === "casual_chat" ||
      key === "medical_safety_refusal" ||
      key === "emergency_hint"
    ) {
      return `chip-${key}`;
    }
    return status === "escalated" ? "chip-escalated" : "chip-unconfirmed";
  }

  function renderAnalytics(analytics) {
    state.analytics = analytics || state.analytics;
    if (!arContainer || typeof window.createActivityRibbon !== "function") return;
    const key = state.activeMetric || "hourly";
    const series = state.analytics && state.analytics[key];
    if (!series) return;

    const unitSuffix = series.unit === "%" ? "%" : ` ${series.unit}`;
    const formatVal = (v) => (series.unit === "%" ? `${Math.round(v)}` : String(Math.round(v)));

    if (arElderBadge) {
      arElderBadge.textContent = state.activeElder ? state.activeElder.display_name : "No elder";
    }
    if (arPeakVal) arPeakVal.textContent = `${series.peak}${unitSuffix}`;
    if (arAvgVal) arAvgVal.textContent = `${series.avg}${unitSuffix}`;
    if (arTotalVal) arTotalVal.textContent = key === "adherence" ? `${series.total}% today` : `${series.total}${unitSuffix}`;

    const pts = series.points || [];
    const lastPt = pts[pts.length - 1];
    if (arSelectedLabel && lastPt) {
      arSelectedLabel.textContent = `${lastPt.label} · ${lastPt.value}${unitSuffix}`;
    }

    const onChange = (_idx, pt) => {
      if (arSelectedLabel && pt) {
        arSelectedLabel.textContent = `${pt.label} · ${pt.value}${unitSuffix}`;
      }
    };

    if (!activityRibbon) {
      activityRibbon = window.createActivityRibbon(arContainer, {
        label: series.label,
        unit: series.unit,
        color: series.color,
        height: 132,
        data: pts,
        formatValue: formatVal,
        onIndexChange: onChange,
      });
    } else {
      activityRibbon.update({
        label: series.label,
        unit: series.unit,
        color: series.color,
        data: pts,
        formatValue: formatVal,
        onIndexChange: onChange,
      });
    }
    renderCareMeters(state.analytics && state.analytics.care_meters);
  }

  function updateDialInspector(item, sourceLabel, meters) {
    if (!cmInspLabel || !cmInspValue || !cmInspNote) return;
    if (item) {
      if (cmInspSwatch) cmInspSwatch.style.background = item.color || "#1E40AF";
      cmInspLabel.textContent = item.label || "Selected Category";
      if (cmInspSource) cmInspSource.textContent = sourceLabel || "Pinned";
      cmInspValue.textContent = `${Number(item.tokens || 0).toLocaleString("en-US")}`;
      cmInspNote.textContent = item.note || "Live SQLite metric for the active elder.";
      if (cmInspCta && item.href) {
        cmInspCta.href = item.href;
        cmInspCta.textContent = item.cta || "Open →";
        cmInspCta.hidden = false;
      }
      return;
    }

    // Default calm summary when nothing is pinned
    const comp = meters && meters.completion;
    const totalItems = comp ? comp.items.reduce((s, it) => s + Number(it.tokens || 0), 0) : 0;
    const doneItem = comp ? comp.items.find((it) => it.key === "taken") : null;
    const doneCount = doneItem ? Number(doneItem.tokens || 0) : 0;
    const pct = totalItems > 0 ? Math.round((doneCount / totalItems) * 100) : 0;
    if (cmInspSwatch) cmInspSwatch.style.background = "#059669";
    cmInspLabel.textContent = state.activeElder ? `${state.activeElder.display_name} · Daily Progress` : "Today's Care Overview";
    if (cmInspSource) cmInspSource.textContent = "Daily Budget";
    cmInspValue.textContent = totalItems > 0 ? `${pct}%` : "0%";
    cmInspNote.textContent = totalItems > 0
      ? `${doneCount} of ${totalItems} scheduled care item(s) completed today. Click any dial row to inspect a specific category.`
      : "No medicines or tasks scheduled yet for this elder. Add items to see live radial progress.";
    if (cmInspCta) {
      cmInspCta.href = "/caregiver/medicines";
      cmInspCta.textContent = "View medicines →";
      cmInspCta.hidden = false;
    }
  }

  function renderCareMeters(meters) {
    if (!meters || typeof window.createContextMeter !== "function") return;
    if (cmElderChip) {
      cmElderChip.textContent = state.activeElder ? `${state.activeElder.display_name} · Live` : "Live SQLite";
    }

    const bind = (instanceRef, mount, cfg, opts, sourceName) => {
      if (!mount || !cfg) return instanceRef;
      const onSelect = (item) => {
        cmPinnedSource = item ? sourceName : null;
        updateDialInspector(item, sourceName, meters);
      };
      if (!instanceRef) {
        return window.createContextMeter(mount, {
          ...cfg,
          ...opts,
          onSelect,
        });
      }
      instanceRef.update({
        title: cfg.title,
        limit: cfg.limit,
        unit: cfg.unit,
        compactSuffix: cfg.compactSuffix,
        remainingLabel: cfg.remainingLabel,
        items: cfg.items,
        onSelect,
      });
      return instanceRef;
    };

    cmCompletion = bind(
      cmCompletion,
      cmCompletionMount,
      meters.completion,
      { defaultOpen: true, width: 420, segments: 48, showRemaining: false, radius: 22, surfaceColor: "#F6F7F9", color: "#0A0F1C" },
      "Daily Budget"
    );
    cmReminders = bind(
      cmReminders,
      cmRemindersMount,
      meters.reminders,
      { defaultOpen: false, width: 320, segments: 40, showRemaining: true, radius: 20, surfaceColor: "#F6F7F9", color: "#0A0F1C" },
      "Reminders"
    );
    cmAgents = bind(
      cmAgents,
      cmAgentsMount,
      meters.agents,
      { defaultOpen: false, width: 320, segments: 48, showRemaining: true, radius: 20, surfaceColor: "#F6F7F9", color: "#0A0F1C" },
      "Agent Load"
    );

    // Keep inspector synced with live pinned selection or fallback overview
    const activePin =
      (cmPinnedSource === "Daily Budget" && cmCompletion?.getPinned()) ||
      (cmPinnedSource === "Reminders" && cmReminders?.getPinned()) ||
      (cmPinnedSource === "Agent Load" && cmAgents?.getPinned()) ||
      null;
    updateDialInspector(activePin, cmPinnedSource, meters);
  }

  arTabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      const nextKey = tab.dataset.arTab;
      if (!nextKey || nextKey === state.activeMetric) return;
      state.activeMetric = nextKey;
      arTabs.forEach((t) => {
        const active = t.dataset.arTab === nextKey;
        t.classList.toggle("is-active", active);
        t.setAttribute("aria-selected", String(active));
      });
      renderAnalytics(state.analytics);
    });
  });

  function renderAuditLogs(logs) {
    if (!logs || logs.length === 0) {
      auditList.innerHTML = `<div class="empty-state"><p>No voice or agent activity for this elder yet.</p></div>`;
      return;
    }
    auditList.innerHTML = "";
    logs.forEach((log) => {
      const card = document.createElement("div");
      card.className = "audit-item";
      const badgeKey = log.intent || log.action_type || "activity";
      card.innerHTML = `
        <div class="audit-top">
          <span class="notif-title">[${esc(log.elder_name || "Elder")}] ${esc(log.agent_name)}</span>
          <span class="chip ${intentChipClass(badgeKey, log.status)}">${esc(badgeKey.replace(/_/g, " "))}</span>
        </div>
        <p class="audit-summary">${esc(log.summary)}</p>
        <div class="audit-foot">
          <span class="meta-time">${esc(formatShortTime(log.created_at))}</span>
          ${log.requires_approval ? `<span class="chip chip-escalated">Review</span>` : ""}
        </div>
      `;
      auditList.appendChild(card);
    });
  }

  async function refreshAll(showToast = false) {
    try {
      const query = state.activeElderId ? `?elderly_id=${encodeURIComponent(state.activeElderId)}` : "";
      const medQuery = state.activeElderId
        ? `?all=true&elderly_id=${encodeURIComponent(state.activeElderId)}`
        : "?all=true";

      const [overviewRes, medsRes] = await Promise.all([
        fetch(`/api/caregiver/overview${query}`, { cache: "no-store" }),
        fetch(`/api/medicines${medQuery}`, { cache: "no-store" }),
      ]);
      const overview = await overviewRes.json();
      const medsData = await medsRes.json();
      if (!overviewRes.ok || !overview.ok) throw new Error(overview.error || "Overview failed");
      if (!medsRes.ok || !medsData.ok) throw new Error(medsData.error || "Medicines failed");

      state.elders = overview.elders || [];
      state.maxLimit = overview.max_limit || 3;
      state.activeElder = overview.elderly || null;
      state.activeElderId = overview.elderly ? overview.elderly.id : null;

      if (activeElderHeading) {
        activeElderHeading.textContent = state.activeElder
          ? state.activeElder.full_name
          : "No elder registered yet";
      }
      const qnHeading = document.getElementById("quickNoteHeading");
      if (qnHeading) {
        qnHeading.textContent = `Send Quick Update to ${state.activeElder ? state.activeElder.display_name : "Elder"}`;
      }
      if (topLoginCode) {
        topLoginCode.textContent = state.activeElder ? state.activeElder.login_code : "—";
      }
      if (topCopyCodeBtn) {
        topCopyCodeBtn.onclick = () => {
          if (state.activeElder?.login_code) copyText(state.activeElder.login_code, "Login ID");
        };
      }

      renderElderSwitcher();
      renderDrafts(overview.drafts || []);
      renderKpis(overview.kpis, (overview.drafts || []).length);
      renderOverviewWidgets(medsData.medicines || [], overview.tasks || [], overview.audit_logs || []);
      renderAnalytics(overview.analytics);
      renderMedicines(medsData.medicines || []);
      renderLowStockBanner(medsData.medicines || []);
      renderRoutine(overview.tasks || [], overview.appointments || []);
      renderElderAccess(state.activeElder);
      renderNotifications(overview.notifications || []);
      renderAuditLogs(overview.audit_logs || []);

      const nowStr = new Date().toLocaleTimeString("en-IN", {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      });
      lastUpdatedLabel.textContent = `Updated ${nowStr}`;
      if (showToast) window.APNATVA_showToast("Dashboard refreshed.", "success");
    } catch (err) {
      console.error("Refresh error:", err);
      lastUpdatedLabel.textContent = "Sync paused";
    }
  }

  // ------------------------------------------------------------------
  // Medicine CRUD & Notification Read
  // ------------------------------------------------------------------
  async function sendManualReminder(medId = null, btnEl = null) {
    if (!state.activeElderId) {
      window.APNATVA_showToast("Please select or register an elder first.", "amber");
      return;
    }
    const prevLabel = btnEl ? btnEl.textContent : "";
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = "Sending…";
    }
    try {
      const body = { elderly_id: state.activeElderId };
      if (medId) body.med_id = medId;
      const res = await fetch("/api/reminders/send-now", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Could not send reminder.");
      window.APNATVA_showToast(data.message || "Reminder sent live!", "success");
      await refreshAll(false);
    } catch (err) {
      window.APNATVA_showToast(err.message || "Could not send reminder.", "error");
    } finally {
      if (btnEl) {
        btnEl.disabled = false;
        btnEl.textContent = prevLabel || "🔔 Remind Medicine";
      }
    }
  }

  document.getElementById("ovRemindMedBtn")?.addEventListener("click", (e) =>
    sendManualReminder(null, e.currentTarget)
  );

  async function toggleApproval(medId) {
    try {
      const res = await fetch(`/api/medicines/${medId}/approve`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Failed");
      window.APNATVA_showToast(data.message, "success");
      await refreshAll(false);
    } catch (err) {
      window.APNATVA_showToast(err.message, "error");
    }
  }

  async function deleteMedicine(medId, name) {
    if (!window.confirm(`Remove "${name}" from the schedule?`)) return;
    try {
      const res = await fetch(`/api/medicines/${medId}`, { method: "DELETE" });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Delete failed");
      window.APNATVA_showToast(data.message, "neutral");
      await refreshAll(false);
    } catch (err) {
      window.APNATVA_showToast(err.message, "error");
    }
  }

  async function markNotificationRead(notifId) {
    try {
      const res = await fetch(`/api/notifications/${notifId}/read`, { method: "POST" });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Failed");
      window.APNATVA_showToast("Marked as read.", "success");
      await refreshAll(false);
    } catch (_) {
      window.APNATVA_showToast("Could not update notification.", "error");
    }
  }

  addMedForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    submitAddMedBtn.disabled = true;
    submitAddMedBtn.textContent = "Saving…";
    const fd = new FormData(addMedForm);
    try {
      const res = await fetch("/api/medicines", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          elderly_id: state.activeElderId,
          medication_name: fd.get("medication_name"),
          dosage: fd.get("dosage"),
          scheduled_time: fd.get("scheduled_time"),
          purpose: fd.get("purpose") || "Daily Care",
          instructions: fd.get("instructions"),
          approval_status: fd.get("approval_status") || "pending",
        }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Could not add medicine");
      addMedForm.reset();
      if (medTimeInput) medTimeInput.value = "15:00";
      if (medTimeWheel) medTimeWheel.setValue("15:00", { animate: false });
      if (medTimeWheelReadout) medTimeWheelReadout.textContent = "Selected: 03:00 PM";
      toggleAddMedModal(false);
      window.APNATVA_showToast(data.message, "success");
      await refreshAll(false);
    } catch (err) {
      window.APNATVA_showToast(err.message, "error");
    } finally {
      submitAddMedBtn.disabled = false;
      submitAddMedBtn.textContent = "Save Medicine";
    }
  });

  // ------------------------------------------------------------------
  // Multi-Step "Register New Elder" Wizard
  // ------------------------------------------------------------------
  function addMedRow(preset = {}) {
    const row = document.createElement("div");
    row.className = "dynamic-row";
    row.innerHTML = `
      <input class="form-input" data-field="medication_name" type="text" placeholder="Medicine name (e.g., Losartan 50mg)" value="${esc(preset.name || "")}" />
      <input class="form-input" data-field="dosage" type="text" placeholder="Dosage (1 tab)" value="${esc(preset.dosage || "")}" />
      <input class="form-input" data-field="scheduled_time" type="time" value="${esc(preset.time || "08:30")}" />
      <input class="form-input" data-field="instructions" type="text" placeholder="Instructions (After breakfast)" value="${esc(preset.inst || "")}" />
      <button type="button" class="btn-row-remove" aria-label="Remove medicine">×</button>
    `;
    row.querySelector(".btn-row-remove").addEventListener("click", () => row.remove());
    wizardMedsWrap.appendChild(row);
  }

  function addTaskRow(preset = {}) {
    const row = document.createElement("div");
    row.className = "dynamic-row dynamic-row-task";
    row.innerHTML = `
      <input class="form-input" data-field="title" type="text" placeholder="Task title (e.g., Morning walk)" value="${esc(preset.title || "")}" />
      <input class="form-input" data-field="scheduled_time" type="time" value="${esc(preset.time || "07:30")}" />
      <input class="form-input" data-field="notes" type="text" placeholder="Notes (optional)" value="${esc(preset.notes || "")}" />
      <button type="button" class="btn-row-remove" aria-label="Remove task">×</button>
    `;
    row.querySelector(".btn-row-remove").addEventListener("click", () => row.remove());
    wizardTasksWrap.appendChild(row);
  }

  function setWizardStep(step) {
    state.wizardStep = step;
    const labels = {
      1: "Step 1 of 3 · Profile Details",
      2: "Step 2 of 3 · Initial Approved Medicines",
      3: "Step 3 of 3 · Initial Daily Routine Tasks",
    };
    wizardStepSubtitle.textContent = labels[step];
    document.querySelectorAll(".wizard-step").forEach((el) => {
      el.hidden = Number(el.dataset.step) !== step;
    });
    document.querySelectorAll("[data-step-dot]").forEach((dot) => {
      const n = Number(dot.dataset.stepDot);
      dot.classList.toggle("is-active", n === step);
      dot.classList.toggle("is-done", n < step);
    });
    wizardPrevBtn.hidden = step === 1;
    wizardNextBtn.hidden = step === 3;
    wizardSubmitBtn.hidden = step !== 3;
  }

  function openWizard() {
    if (state.elders.length >= state.maxLimit) {
      window.APNATVA_showToast(`Limit reached (${state.maxLimit}/${state.maxLimit}).`, "amber");
      return;
    }
    registerElderForm.reset();
    document.getElementById("elRelationship").value = "Son";
    wizardMedsWrap.innerHTML = "";
    wizardTasksWrap.innerHTML = "";
    addMedRow();
    addTaskRow();
    setWizardStep(1);
    registerElderModal.hidden = false;
    document.getElementById("elFullName")?.focus();
  }

  function closeWizard() {
    registerElderModal.hidden = true;
  }

  function openHandoffModal(name, code, pin, subtitleText) {
    handoffLoginCode.textContent = code;
    handoffPin.textContent = pin;
    handoffSubtitle.innerHTML = subtitleText
      ? `${esc(subtitleText)} Share these details for <strong>/auth/elderly/login</strong>.`
      : `Share these simple login details so <strong>${esc(name)}</strong> can sign in at <strong>/auth/elderly/login</strong>.`;
    copyCodeBtn.onclick = () => copyText(code, "Login ID");
    copyPinBtn.onclick = () => copyText(pin, "PIN");
    handoffModal.hidden = false;
  }

  function clearWizardErrors() {
    registerElderForm.querySelectorAll(".is-invalid").forEach((el) => el.classList.remove("is-invalid"));
    registerElderForm.querySelectorAll(".field-error").forEach((el) => { el.textContent = ""; });
  }

  function setWizardError(id, msg) {
    const inp = document.getElementById(id);
    const err = registerElderForm.querySelector(`[data-werr-for="${id}"]`);
    if (inp) inp.classList.add("is-invalid");
    if (err) err.textContent = msg;
    return inp || err;
  }

  function validateWizardStep(n) {
    let firstErr = null;
    const mark = (el) => { if (!firstErr && el) firstErr = el; };

    if (n === 1) {
      const fullName = document.getElementById("elFullName").value.trim();
      const nick = document.getElementById("elDisplayName").value.trim();
      const ageRaw = document.getElementById("elAge").value.trim();
      const ageNum = Number(ageRaw);
      const blood = document.getElementById("elBlood").value;
      const lang = document.getElementById("elLang").value;
      const phone = document.getElementById("elPhone").value.replace(/\D+/g, "");
      const rel = document.getElementById("elRelationship").value.trim();
      const pin = document.getElementById("elPin").value.trim();

      if (fullName.length < 2) mark(setWizardError("elFullName", "Full name must be at least 2 characters."));
      if (nick.length < 2) mark(setWizardError("elDisplayName", "Nickname is required."));
      if (!ageRaw || !Number.isInteger(ageNum) || ageNum < 40 || ageNum > 120) mark(setWizardError("elAge", "Age must be between 40 and 120."));
      if (!blood) mark(setWizardError("elBlood", "Select a blood group."));
      if (!lang) mark(setWizardError("elLang", "Select a language."));
      if (phone.length !== 10) mark(setWizardError("elPhone", "Enter an exact 10-digit number."));
      if (!rel) mark(setWizardError("elRelationship", "Relationship is required."));
      if (pin && !/^\d{4}$/.test(pin)) mark(setWizardError("elPin", "PIN must be exactly 4 numeric digits (0–9)."));
    }

    if (n === 2) {
      const rows = Array.from(wizardMedsWrap.querySelectorAll(".dynamic-row"));
      if (rows.length === 0) {
        mark(setWizardError("medicines", "Add at least 1 complete medicine."));
      } else {
        rows.forEach((row) => {
          ["medication_name", "dosage", "scheduled_time", "instructions"].forEach((f) => {
            const inp = row.querySelector(`[data-field="${f}"]`);
            if (!inp.value.trim()) { inp.classList.add("is-invalid"); mark(inp); }
          });
        });
        if (firstErr) setWizardError("medicines", "Every medicine row needs Name, Dosage, Time, and Instructions.");
      }
    }

    if (n === 3) {
      const rows = Array.from(wizardTasksWrap.querySelectorAll(".dynamic-row"));
      rows.forEach((row) => {
        const ft = row.querySelector('[data-field="title"]');
        const fm = row.querySelector('[data-field="scheduled_time"]');
        const fn = row.querySelector('[data-field="notes"]');
        if (ft.value.trim() || fm.value.trim() || fn.value.trim()) {
          if (!ft.value.trim()) { ft.classList.add("is-invalid"); mark(ft); }
          if (!fm.value.trim()) { fm.classList.add("is-invalid"); mark(fm); }
        }
      });
      if (firstErr) setWizardError("tasks", "Added task rows must include both Title and Scheduled Time.");
    }

    if (firstErr) {
      firstErr.scrollIntoView({ behavior: "smooth", block: "center" });
      if (typeof firstErr.focus === "function") firstErr.focus({ preventScroll: true });
      return false;
    }
    return true;
  }

  registerElderForm?.querySelectorAll("input, select").forEach((el) => {
    el.addEventListener("input", () => {
      el.classList.remove("is-invalid");
      const err = registerElderForm.querySelector(`[data-werr-for="${el.id}"]`);
      if (err) err.textContent = "";
    });
  });

  wizardNextBtn?.addEventListener("click", () => {
    clearWizardErrors();
    if (!validateWizardStep(state.wizardStep)) return;
    setWizardStep(Math.min(3, state.wizardStep + 1));
  });

  wizardPrevBtn?.addEventListener("click", () => setWizardStep(Math.max(1, state.wizardStep - 1)));
  openRegisterElderBtn?.addEventListener("click", openWizard);
  closeWizardBtn?.addEventListener("click", closeWizard);
  wizardCancelBtn?.addEventListener("click", closeWizard);
  addWizardMedRowBtn?.addEventListener("click", () => addMedRow());
  addWizardTaskRowBtn?.addEventListener("click", () => addTaskRow());

  registerElderForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearWizardErrors();
    for (const s of [1, 2, 3]) {
      if (!validateWizardStep(s)) { setWizardStep(s); return; }
    }
    wizardSubmitBtn.disabled = true;
    wizardSubmitBtn.innerHTML = `<span class="btn-spinner" aria-hidden="true"></span><span>Creating…</span>`;

    const medicines = Array.from(wizardMedsWrap.querySelectorAll(".dynamic-row")).map((row) => ({
      medication_name: row.querySelector('[data-field="medication_name"]').value.trim(),
      dosage: row.querySelector('[data-field="dosage"]').value.trim(),
      scheduled_time: row.querySelector('[data-field="scheduled_time"]').value,
      instructions: row.querySelector('[data-field="instructions"]').value.trim(),
    }));

    const tasks = Array.from(wizardTasksWrap.querySelectorAll(".dynamic-row"))
      .map((row) => ({
        title: row.querySelector('[data-field="title"]').value.trim(),
        scheduled_time: row.querySelector('[data-field="scheduled_time"]').value,
        notes: row.querySelector('[data-field="notes"]').value.trim(),
      }))
      .filter((t) => t.title && t.scheduled_time);

    const payload = {
      full_name: document.getElementById("elFullName").value.trim(),
      display_name: document.getElementById("elDisplayName").value.trim(),
      age: Number(document.getElementById("elAge").value),
      blood_group: document.getElementById("elBlood").value,
      language_pref: document.getElementById("elLang").value,
      emergency_contact_phone: document.getElementById("elPhone").value.replace(/\D+/g, ""),
      pin: document.getElementById("elPin").value.trim(),
      relationship: document.getElementById("elRelationship").value.trim(),
      medical_conditions: document.getElementById("elMedical").value.trim(),
      medicines,
      tasks,
    };

    try {
      const res = await fetch("/api/caregiver/elders", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Could not register elder");

      state.activeElderId = data.elder.id;
      closeWizard();
      await refreshAll(false);
      openHandoffModal(data.elder.display_name, data.login_code, data.temp_password);
    } catch (err) {
      window.APNATVA_showToast(err.message, "error");
    } finally {
      wizardSubmitBtn.disabled = false;
      wizardSubmitBtn.textContent = "Create Elder Account";
    }
  });

  // Other modal & UI events
  closeHandoffBtn?.addEventListener("click", () => (handoffModal.hidden = true));
  handoffDoneBtn?.addEventListener("click", () => (handoffModal.hidden = true));
  // Task & Appointment modal wiring
  openAddTaskBtn?.addEventListener("click", () => {
    if (!state.activeElderId) return window.APNATVA_showToast("Select an elder first.", "amber");
    addTaskModal.hidden = false;
  });
  closeTaskModalBtn?.addEventListener("click", () => (addTaskModal.hidden = true));
  cancelTaskModalBtn?.addEventListener("click", () => (addTaskModal.hidden = true));
  addTaskForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(addTaskForm);
    try {
      const data = await window.APNATVA_fetchJSON("/api/tasks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          elderly_id: state.activeElderId,
          title: fd.get("title"),
          due_at: fd.get("due_at"),
          description: fd.get("description"),
        }),
      });
      addTaskForm.reset();
      addTaskModal.hidden = true;
      window.APNATVA_showToast(data.message, "success");
      await refreshAll(false);
    } catch (err) { window.APNATVA_showToast(err.message, "error"); }
  });

  openAddApptBtn?.addEventListener("click", () => {
    if (!state.activeElderId) return window.APNATVA_showToast("Select an elder first.", "amber");
    const dtInput = document.getElementById("apptDateTimeInput");
    if (dtInput && !dtInput.value) {
      const tomorrow = new Date(Date.now() + 86400000);
      tomorrow.setHours(10, 0, 0, 0);
      dtInput.value = new Date(tomorrow.getTime() - tomorrow.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    }
    addApptModal.hidden = false;
  });
  closeApptModalBtn?.addEventListener("click", () => (addApptModal.hidden = true));
  cancelApptModalBtn?.addEventListener("click", () => (addApptModal.hidden = true));
  addApptForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(addApptForm);
    try {
      const data = await window.APNATVA_fetchJSON("/api/appointments", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          elderly_id: state.activeElderId,
          doctor_name: fd.get("doctor_name"),
          specialty: fd.get("specialty"),
          appointment_at: fd.get("appointment_at"),
          clinic_name: fd.get("clinic_name"),
          notes: fd.get("notes"),
        }),
      });
      addApptForm.reset();
      addApptModal.hidden = true;
      window.APNATVA_showToast(data.message, "success");
      await refreshAll(false);
    } catch (err) { window.APNATVA_showToast(err.message, "error"); }
  });

  refreshBtn?.addEventListener("click", () => refreshAll(true));
  openAddModalBtn?.addEventListener("click", () => toggleAddMedModal(true));
  closeAddModalBtn?.addEventListener("click", () => toggleAddMedModal(false));
  cancelAddModalBtn?.addEventListener("click", () => toggleAddMedModal(false));
  addMedModal?.addEventListener("click", (e) => {
    if (e.target === addMedModal) toggleAddMedModal(false);
  });
  mobileMenuBtn?.addEventListener("click", () => toggleMobileSidebar(true));
  sidebarBackdrop?.addEventListener("click", () => toggleMobileSidebar(false));
  cgSidebar?.querySelectorAll(".cg-nav-link").forEach((link) => {
    link.addEventListener("click", () => toggleMobileSidebar(false));
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      // Phase 4: Escape MUST NEVER close an active SOS emergency overlay!
      const sosOverlay = document.getElementById("sosOverlay");
      if (sosOverlay && !sosOverlay.hidden) {
        e.preventDefault();
        e.stopPropagation();
        return;
      }
      toggleAddMedModal(false);
      closeWizard();
      handoffModal.hidden = true;
      toggleMobileSidebar(false);
    }
  });

  // ==================================================================
  // PHASE 4: Unignorable Global Emergency SOS Controller (2s Polling)
  // ==================================================================
  const SOS_POLL_MS = 2000;
  const BASE_DOC_TITLE = document.title;
  const sosState = {
    allAlerts: [],      // active + acknowledged across ALL linked elders
    activeAlerts: [],   // status === 'active'
    ackAlerts: [],      // status === 'acknowledged'
    currentIndex: 0,
    muted: false,
    audioCtx: null,
    sirenInterval: null,
    flashInterval: null,
    flashToggle: false,
  };

  const sosOverlay = document.getElementById("sosOverlay");
  const sosOverlayTitle = document.getElementById("sosOverlayTitle");
  const sosOverlaySource = document.getElementById("sosOverlaySource");
  const sosOverlayPagerBadge = document.getElementById("sosOverlayPagerBadge");
  const sosPagerControls = document.getElementById("sosPagerControls");
  const sosPrevAlertBtn = document.getElementById("sosPrevAlertBtn");
  const sosNextAlertBtn = document.getElementById("sosNextAlertBtn");
  const sosMuteBtn = document.getElementById("sosMuteBtn");
  const sosOverlayCode = document.getElementById("sosOverlayCode");
  const sosOverlayTriggeredAt = document.getElementById("sosOverlayTriggeredAt");
  const sosOverlayElapsed = document.getElementById("sosOverlayElapsed");
  const sosOverlayMessage = document.getElementById("sosOverlayMessage");
  const sosOverlayAge = document.getElementById("sosOverlayAge");
  const sosOverlayBlood = document.getElementById("sosOverlayBlood");
  const sosOverlayNotes = document.getElementById("sosOverlayNotes");
  const sosOverlayPhoneLink = document.getElementById("sosOverlayPhoneLink");
  const sosOverlayNoteInput = document.getElementById("sosOverlayNoteInput");
  const sosOverlayError = document.getElementById("sosOverlayError");
  const sosOverlayAckBtn = document.getElementById("sosOverlayAckBtn");
  const sosOverlayResolveBtn = document.getElementById("sosOverlayResolveBtn");

  const sosAckBanner = document.getElementById("sosAckBanner");
  const sosAckBannerText = document.getElementById("sosAckBannerText");
  const sosAckResolveNote = document.getElementById("sosAckResolveNote");
  const sosAckResolveBtn = document.getElementById("sosAckResolveBtn");
  const sosHistoryBody = document.getElementById("sosHistoryBody");
  const sosHistoryCount = document.getElementById("sosHistoryCount");

  function unlockAudio() {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      if (!sosState.audioCtx) sosState.audioCtx = new AudioCtx();
      if (sosState.audioCtx.state === "suspended") {
        sosState.audioCtx.resume().catch(() => {});
      }
    } catch (_) {}
  }
  document.addEventListener("pointerdown", unlockAudio, { once: true, passive: true });
  document.addEventListener("keydown", unlockAudio, { once: true, passive: true });

  function playMedicalChime() {
    if (sosState.muted) return;
    unlockAudio();
    const ctx = sosState.audioCtx;
    if (!ctx || ctx.state !== "running") return;
    try {
      const now = ctx.currentTime;
      // Clean medical-grade two-tone chime (880 Hz -> 660 Hz)
      [
        { freq: 880, start: 0, dur: 0.22 },
        { freq: 660, start: 0.26, dur: 0.26 },
      ].forEach(({ freq, start, dur }) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now + start);
        gain.gain.setValueAtTime(0.0001, now + start);
        gain.gain.exponentialRampToValueAtTime(0.18, now + start + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + start + dur);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + start);
        osc.stop(now + start + dur + 0.02);
      });
    } catch (_) {}
  }

  function startSirenAndFlash(elderName) {
    if (!sosState.sirenInterval) {
      playMedicalChime();
      sosState.sirenInterval = setInterval(playMedicalChime, 2200);
    }
    if (!sosState.flashInterval) {
      sosState.flashToggle = false;
      sosState.flashInterval = setInterval(() => {
        sosState.flashToggle = !sosState.flashToggle;
        document.title = sosState.flashToggle
          ? `🚨 SOS — ${elderName}`
          : "ACTION REQUIRED — APNATVA";
      }, 950);
    }
  }

  function stopSirenAndFlash() {
    if (sosState.sirenInterval) {
      clearInterval(sosState.sirenInterval);
      sosState.sirenInterval = null;
    }
    if (sosState.flashInterval) {
      clearInterval(sosState.flashInterval);
      sosState.flashInterval = null;
    }
    document.title = BASE_DOC_TITLE;
  }

  function formatElapsedTimer(iso) {
    if (!iso) return "00:00";
    const startMs = new Date(iso).getTime();
    if (Number.isNaN(startMs)) return "00:00";
    const totalSec = Math.max(0, Math.floor((Date.now() - startMs) / 1000));
    const mm = String(Math.floor(totalSec / 60)).padStart(2, "0");
    const ss = String(totalSec % 60).padStart(2, "0");
    return `${mm}:${ss}`;
  }

  function renderSosOverlay() {
    if (!sosOverlay) return;
    const actives = sosState.activeAlerts;

    if (actives.length === 0) {
      sosOverlay.hidden = true;
      document.body.style.overflow = "";
      sosState.muted = false;
      if (sosMuteBtn) sosMuteBtn.textContent = "Mute Sound";
      stopSirenAndFlash();
      return;
    }

    if (sosState.currentIndex >= actives.length) sosState.currentIndex = 0;
    if (sosState.currentIndex < 0) sosState.currentIndex = actives.length - 1;
    const a = actives[sosState.currentIndex];

    sosOverlay.hidden = false;
    document.body.style.overflow = "hidden";

    if (actives.length > 1) {
      sosOverlayPagerBadge.hidden = false;
      sosOverlayPagerBadge.textContent = `Alert ${sosState.currentIndex + 1} of ${actives.length}`;
      sosPagerControls.hidden = false;
    } else {
      sosOverlayPagerBadge.hidden = true;
      sosPagerControls.hidden = true;
    }

    sosOverlayTitle.textContent = a.elder_name || a.elder_display_name || "Emergency Alert";
    sosOverlaySource.textContent = a.source_label || "SOS Button";
    sosOverlayCode.textContent = a.elder_login_code || "—";
    sosOverlayTriggeredAt.textContent = formatShortTime(a.triggered_at);
    sosOverlayElapsed.textContent = `Active for ${formatElapsedTimer(a.triggered_at)}`;
    sosOverlayMessage.textContent = a.message || "Emergency help requested";
    sosOverlayAge.textContent = a.elder_age ? `${a.elder_age} yrs` : "Not set";
    sosOverlayBlood.textContent = a.elder_blood_group || "Not set";
    sosOverlayNotes.textContent = a.medical_notes || "None recorded";

    const phone = a.emergency_contact || "";
    if (phone) {
      sosOverlayPhoneLink.textContent = phone;
      sosOverlayPhoneLink.href = `tel:${phone}`;
    } else {
      sosOverlayPhoneLink.textContent = "No phone saved";
      sosOverlayPhoneLink.removeAttribute("href");
    }

    sosOverlayAckBtn.dataset.alertId = String(a.id);
    sosOverlayResolveBtn.dataset.alertId = String(a.id);
    startSirenAndFlash(a.elder_display_name || a.elder_name || "Elder");
  }

  function renderAckBanner() {
    if (!sosAckBanner) return;
    const acks = sosState.ackAlerts;
    if (sosState.activeAlerts.length > 0 || acks.length === 0) {
      sosAckBanner.hidden = true;
      return;
    }
    const first = acks[0];
    sosAckBanner.hidden = false;
    const extra = acks.length > 1 ? ` (+${acks.length - 1} more)` : "";
    sosAckBannerText.textContent = `${first.elder_display_name || first.elder_name} (${first.elder_login_code}) — ${first.source_label}: ${first.message}${extra}`;
    sosAckResolveBtn.dataset.alertId = String(first.id);
  }

  function renderSosHistory(rows) {
    if (!sosHistoryBody) return;
    if (sosHistoryCount) sosHistoryCount.textContent = `${rows.length} ${rows.length === 1 ? "alert" : "alerts"}`;
    if (!rows || rows.length === 0) {
      sosHistoryBody.innerHTML = `<tr><td colspan="7" class="empty-state">No emergency alerts recorded.</td></tr>`;
      return;
    }
    sosHistoryBody.innerHTML = rows
      .map((r) => {
        const statusChip =
          r.status === "active"
            ? "chip-err"
            : r.status === "acknowledged"
            ? "chip-warn"
            : "chip-ok";
        const sevChip = r.severity === "critical" || r.severity === "high" ? "chip-err" : "chip-warn";
        const noteHtml = r.resolution_notes ? `<div class="med-cell-sub">${esc(r.resolution_notes)}</div>` : "";
        return `
          <tr>
            <td class="tabular">${esc(formatShortTime(r.triggered_at))}</td>
            <td>
              <div class="med-cell-name">${esc(r.elder_name || r.elder_display_name)}</div>
              <div class="med-cell-sub tabular">${esc(r.elder_login_code || "")}</div>
            </td>
            <td><span class="chip">${esc(r.source_label || r.source)}</span></td>
            <td>
              <div>${esc(r.message)}</div>
              ${noteHtml}
            </td>
            <td><span class="chip ${sevChip}">${esc(r.severity)}</span></td>
            <td>${esc(r.acknowledged_by_name || "—")}</td>
            <td><span class="chip ${statusChip}">${esc(r.status)}</span></td>
          </tr>
        `;
      })
      .join("");
  }

  async function pollEmergencyHistory() {
    if (!sosHistoryBody) return;
    try {
      const res = await fetch("/api/emergency/history?limit=50", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (data.ok) renderSosHistory(data.history || []);
    } catch (_) {}
  }

  async function pollActiveEmergencies() {
    try {
      const res = await fetch("/api/emergency/active", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (!data.ok) return;
      const prevSig = `${sosState.activeAlerts.length}:${sosState.ackAlerts.length}:${(sosState.activeAlerts[0] || {}).id || 0}`;
      sosState.allAlerts = data.alerts || [];
      sosState.activeAlerts = sosState.allAlerts.filter((a) => a.status === "active");
      sosState.ackAlerts = sosState.allAlerts.filter((a) => a.status === "acknowledged");
      const nextSig = `${sosState.activeAlerts.length}:${sosState.ackAlerts.length}:${(sosState.activeAlerts[0] || {}).id || 0}`;

      renderSosOverlay();
      renderAckBanner();
      if (typeof renderEscalations === "function") renderEscalations();
      if (prevSig !== nextSig) pollEmergencyHistory();
    } catch (_) {}
  }

  sosMuteBtn?.addEventListener("click", () => {
    sosState.muted = !sosState.muted;
    sosMuteBtn.textContent = sosState.muted ? "Unmute Sound" : "Mute Sound";
  });

  sosPrevAlertBtn?.addEventListener("click", () => {
    sosState.currentIndex -= 1;
    renderSosOverlay();
  });
  sosNextAlertBtn?.addEventListener("click", () => {
    sosState.currentIndex += 1;
    renderSosOverlay();
  });

  // Never allow backdrop click to dismiss SOS overlay
  sosOverlay?.addEventListener("click", (e) => {
    if (e.target === sosOverlay) {
      e.preventDefault();
      e.stopPropagation();
    }
  });

  sosOverlayAckBtn?.addEventListener("click", async () => {
    const id = Number(sosOverlayAckBtn.dataset.alertId);
    if (!id) return;
    sosOverlayError.hidden = true;
    sosOverlayAckBtn.disabled = true;
    try {
      const res = await fetch(`/api/emergency/${id}/acknowledge`, { method: "POST" });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Could not acknowledge alert.");
      window.APNATVA_showToast("Alert acknowledged — elder screen updated.", "success");
      await pollActiveEmergencies();
      await pollEmergencyHistory();
    } catch (err) {
      sosOverlayError.textContent = err.message;
      sosOverlayError.hidden = false;
    } finally {
      sosOverlayAckBtn.disabled = false;
    }
  });

  async function performResolve(alertId, note, btnEl) {
    if (!alertId) return;
    if (sosOverlayError) sosOverlayError.hidden = true;
    if (btnEl) btnEl.disabled = true;
    try {
      const res = await fetch(`/api/emergency/${alertId}/resolve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ note: note || "" }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Could not resolve alert.");
      if (sosOverlayNoteInput) sosOverlayNoteInput.value = "";
      if (sosAckResolveNote) sosAckResolveNote.value = "";
      window.APNATVA_showToast("Emergency alert marked resolved.", "success");
      await pollActiveEmergencies();
      await pollEmergencyHistory();
      await refreshAll(false);
    } catch (err) {
      if (sosOverlayError && sosOverlay && !sosOverlay.hidden) {
        sosOverlayError.textContent = err.message;
        sosOverlayError.hidden = false;
      } else {
        window.APNATVA_showToast(err.message, "error");
      }
    } finally {
      if (btnEl) btnEl.disabled = false;
    }
  }

  sosOverlayResolveBtn?.addEventListener("click", () => {
    performResolve(Number(sosOverlayResolveBtn.dataset.alertId), sosOverlayNoteInput?.value, sosOverlayResolveBtn);
  });
  sosAckResolveBtn?.addEventListener("click", () => {
    performResolve(Number(sosAckResolveBtn.dataset.alertId), sosAckResolveNote?.value, sosAckResolveBtn);
  });

  // Live 1s elapsed timer inside active overlay
  setInterval(() => {
    if (sosOverlay && !sosOverlay.hidden && sosState.activeAlerts.length > 0) {
      const a = sosState.activeAlerts[Math.min(sosState.currentIndex, sosState.activeAlerts.length - 1)];
      if (a && sosOverlayElapsed) {
        sosOverlayElapsed.textContent = `Active for ${formatElapsedTimer(a.triggered_at)}`;
      }
    }
  }, 1000);

  // ==================================================================
  // PHASE 5: Persistent Missed-Dose Escalation Banner (5s Polling)
  // Visually distinct amber banner — hidden whenever full-screen SOS is active
  // ==================================================================
  const ESC_POLL_MS = 5000;
  const escBanner = document.getElementById("missedEscalationBanner");
  const escBannerHeading = document.getElementById("escBannerHeading");
  const escCountBadge = document.getElementById("escCountBadge");
  const escCardsList = document.getElementById("escCardsList");
  let lastEscalationIds = new Set();
  let currentEscalations = [];

  function playGentleWarningChime() {
    if (sosState.muted) return;
    unlockAudio();
    const ctx = sosState.audioCtx;
    if (!ctx || ctx.state !== "running") return;
    try {
      const now = ctx.currentTime;
      [
        { freq: 523.25, start: 0, dur: 0.18 },
        { freq: 440.0, start: 0.21, dur: 0.24 },
      ].forEach(({ freq, start, dur }) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "triangle";
        osc.frequency.setValueAtTime(freq, now + start);
        gain.gain.setValueAtTime(0.0001, now + start);
        gain.gain.exponentialRampToValueAtTime(0.11, now + start + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + start + dur);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + start);
        osc.stop(now + start + dur + 0.02);
      });
    } catch (_) {}
  }

  function renderEscalations() {
    if (!escBanner || !escCardsList) return;
    // SOS ALWAYS WINS: hide amber banner while red SOS overlay is open
    if (sosState.activeAlerts.length > 0 || currentEscalations.length === 0) {
      escBanner.hidden = true;
      return;
    }

    escBanner.hidden = false;
    if (escCountBadge) escCountBadge.textContent = String(currentEscalations.length);
    if (escBannerHeading) {
      escBannerHeading.textContent =
        currentEscalations.length === 1
          ? "1 unanswered reminder needs attention"
          : `${currentEscalations.length} unanswered reminders need attention`;
    }

    escCardsList.innerHTML = currentEscalations
      .map((item) => {
        const elderLabel = item.elder_display_name || item.elder_name || "Elder";
        const first = elderLabel.split(/\s+/)[0];
        const metaPart = item.item_meta ? ` (${esc(item.item_meta)})` : "";
        const callBtn = item.phone
          ? `<a href="tel:${esc(item.phone)}" class="btn btn-outline btn-sm">Call ${esc(first)}</a>`
          : "";
        return `
          <div class="esc-item">
            <div class="esc-item-info">
              <div class="esc-item-title">
                <span class="chip chip-blue tabular">${esc(item.elder_login_code || "")}</span>
                <strong>${esc(elderLabel)}</strong> — ${esc(item.item_title)}${metaPart}
              </div>
              <div class="med-cell-sub tabular">
                Scheduled ${esc(item.scheduled_time_label)} · Unanswered for ${esc(item.overdue_mins)} min
              </div>
            </div>
            <div class="row-actions">
              ${callBtn}
              <button type="button" class="btn btn-primary btn-sm" data-assist-id="${item.id}">Mark Assisted / Taken</button>
            </div>
          </div>
        `;
      })
      .join("");

    escCardsList.querySelectorAll("[data-assist-id]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = Number(btn.dataset.assistId);
        if (!id) return;
        btn.disabled = true;
        try {
          const res = await fetch(`/api/reminders/${id}/assist`, { method: "POST" });
          const data = await res.json();
          if (!res.ok || !data.ok) throw new Error(data.error || "Could not resolve escalation.");
          window.APNATVA_showToast(data.message || "Marked assisted / taken.", "success");
          await pollEscalations();
          await refreshAll(false);
        } catch (err) {
          window.APNATVA_showToast(err.message, "error");
          btn.disabled = false;
        }
      });
    });
  }

  async function pollEscalations() {
    try {
      const res = await fetch("/api/reminders/caregiver-escalations", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (!data.ok) return;
      const next = data.escalations || [];
      const nextIds = new Set(next.map((e) => e.id));
      let hasNew = false;
      nextIds.forEach((id) => {
        if (!lastEscalationIds.has(id)) hasNew = true;
      });
      lastEscalationIds = nextIds;
      currentEscalations = next;
      renderEscalations();
      if (hasNew && sosState.activeAlerts.length === 0) {
        playGentleWarningChime();
      }
    } catch (_) {}
  }

  refreshAll(false);
  pollActiveEmergencies();
  pollEmergencyHistory();
  pollEscalations();
  setInterval(() => refreshAll(false), POLL_INTERVAL_MS);
  setInterval(pollActiveEmergencies, SOS_POLL_MS);
  setInterval(pollEscalations, ESC_POLL_MS);

  // Two-Way Live Update Composer (POST /api/caregiver/send-note)
  const quickNoteForm = document.getElementById("quickNoteForm");
  const quickNoteInput = document.getElementById("quickNoteInput");
  const quickNoteSendBtn = document.getElementById("quickNoteSendBtn");
  const quickNoteCharCount = document.getElementById("quickNoteCharCount");

  function updateNoteCounter() {
    if (quickNoteCharCount && quickNoteInput) {
      quickNoteCharCount.textContent = `${quickNoteInput.value.length} / 240`;
    }
  }
  quickNoteInput?.addEventListener("input", updateNoteCounter);
  document.querySelectorAll("[data-note-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!quickNoteInput) return;
      quickNoteInput.value = btn.dataset.notePreset || "";
      updateNoteCounter();
      quickNoteInput.focus();
    });
  });

  quickNoteForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeElderId) {
      window.APNATVA_showToast("Please register or select an elder first.", "amber");
      return;
    }
    const msg = (quickNoteInput?.value || "").trim();
    if (!msg) {
      window.APNATVA_showToast("Please enter a short message.", "amber");
      return;
    }
    if (quickNoteSendBtn) {
      quickNoteSendBtn.disabled = true;
      quickNoteSendBtn.textContent = "Sending…";
    }
    try {
      const res = await fetch("/api/caregiver/send-note", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ elderly_id: state.activeElderId, message: msg }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Could not send update.");
      if (quickNoteInput) quickNoteInput.value = "";
      updateNoteCounter();
      window.APNATVA_showToast(data.message || `Update sent to ${state.activeElder?.display_name || "elder"}.`, "success");
      await refreshAll(false);
    } catch (err) {
      window.APNATVA_showToast(err.message || "Could not send update.", "error");
    } finally {
      if (quickNoteSendBtn) {
        quickNoteSendBtn.disabled = false;
        quickNoteSendBtn.textContent = "Send Update →";
      }
    }
  });
})();
