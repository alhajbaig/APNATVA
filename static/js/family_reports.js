/**
 * APNATVA Phase 6 — Family Access Control, Shift Handovers & Grounded Daily Reports
 * Runs on all caregiver pages to keep the live #navFamilyBadge count synced,
 * and powers the full /caregiver/family and /caregiver/reports workspace pages.
 */
(function () {
  "use strict";

  const activeSection = (document.getElementById("overview")?.dataset.activeSection || "overview").toLowerCase();
  const navFamilyBadge = document.getElementById("navFamilyBadge");

  // Family DOM
  const incomingWrap = document.getElementById("incomingRequestsList");
  const incomingCount = document.getElementById("incomingRequestsCount");
  const incomingSection = document.getElementById("incomingRequestsCard");
  const teamWrap = document.getElementById("careTeamList");
  const teamCount = document.getElementById("careTeamCount");
  const joinForm = document.getElementById("joinRequestForm");
  const joinCodeInput = document.getElementById("joinLoginCodeInput");
  const joinRelInput = document.getElementById("joinRelationshipInput");
  const joinSubmitBtn = document.getElementById("joinRequestSubmitBtn");
  const outgoingWrap = document.getElementById("outgoingRequestsList");

  const handoverForm = document.getElementById("handoverForm");
  const handoverToSelect = document.getElementById("handoverToSelect");
  const handoverSummaryInput = document.getElementById("handoverSummaryInput");
  const handoverNextInput = document.getElementById("handoverNextInput");
  const handoverSubmitBtn = document.getElementById("handoverSubmitBtn");
  const handoversList = document.getElementById("handoversList");

  // Reports DOM
  const reportDateInput = document.getElementById("reportDateInput");
  const generateReportBtn = document.getElementById("generateReportBtn");
  const reportLatestCard = document.getElementById("reportLatestCard");
  const reportArchiveList = document.getElementById("reportArchiveList");

  function esc(val) {
    const d = document.createElement("div");
    d.textContent = val == null ? "" : String(val);
    return d.innerHTML;
  }

  function fmtDateTime(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  }

  async function loadRequests() {
    try {
      const res = await fetch("/api/family/requests", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (!data.ok) return;

      const incoming = data.incoming || [];
      const outgoing = data.outgoing || [];

      if (navFamilyBadge) {
        navFamilyBadge.hidden = incoming.length <= 0;
        navFamilyBadge.textContent = String(incoming.length);
      }

      // Priority 3 Banner (below SOS & Missed-Dose banners) across all caregiver pages
      const joinBanner = document.getElementById("incomingJoinBanner");
      const joinBannerText = document.getElementById("incomingJoinBannerText");
      const joinApproveBtn = document.getElementById("joinBannerApproveBtn");
      const joinDeclineBtn = document.getElementById("joinBannerDeclineBtn");
      if (joinBanner) {
        if (incoming.length === 0) {
          joinBanner.hidden = true;
        } else {
          const first = incoming[0];
          joinBanner.hidden = false;
          if (joinBannerText) {
            joinBannerText.textContent = `${first.requester_name} (${first.relationship}) requested access to ${first.elder_display_name} (${first.elder_login_code}).`;
          }
          const handleQuickDecision = async (decision, btn) => {
            if (btn) btn.disabled = true;
            try {
              const rr = await fetch(`/api/family/requests/${first.id}/respond`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ decision }),
              });
              const rd = await rr.json();
              if (!rr.ok || !rd.ok) throw new Error(rd.error || "Action failed.");
              window.APNATVA_showToast(rd.message, decision === "approve" ? "success" : "neutral");
              await loadRequests();
              if (activeSection === "family") await loadFamilyPage();
              if (activeSection === "overview") await loadMiniTeam();
            } catch (err) {
              window.APNATVA_showToast(err.message, "error");
            } finally {
              if (btn) btn.disabled = false;
            }
          };
          if (joinApproveBtn) joinApproveBtn.onclick = () => handleQuickDecision("approve", joinApproveBtn);
          if (joinDeclineBtn) joinDeclineBtn.onclick = () => handleQuickDecision("decline", joinDeclineBtn);
        }
      }

      if (activeSection !== "family") return;

      if (incomingSection) incomingSection.hidden = incoming.length === 0;
      if (incomingCount) incomingCount.textContent = `${incoming.length} pending`;
      if (incomingWrap) {
        if (incoming.length === 0) {
          incomingWrap.innerHTML = `<div class="empty-state"><p>No pending join requests.</p></div>`;
        } else {
          incomingWrap.innerHTML = incoming
            .map(
              (r) => `
                <div class="family-row">
                  <div>
                    <div class="notif-title">${esc(r.requester_name)} <span class="chip">${esc(r.relationship)}</span></div>
                    <div class="med-cell-sub">
                      ${esc(r.requester_email)}${r.requester_phone ? ` · ${esc(r.requester_phone)}` : ""} · requesting access to
                      <strong>${esc(r.elder_display_name)} (${esc(r.elder_login_code)})</strong>
                    </div>
                  </div>
                  <div class="row-actions">
                    <button type="button" class="btn btn-primary btn-sm" data-req-action="approve" data-req-id="${r.id}">Approve</button>
                    <button type="button" class="btn btn-danger-outline btn-sm" data-req-action="decline" data-req-id="${r.id}">Decline</button>
                  </div>
                </div>
              `
            )
            .join("");

          incomingWrap.querySelectorAll("[data-req-action]").forEach((btn) => {
            btn.addEventListener("click", async () => {
              const id = Number(btn.dataset.reqId);
              const decision = btn.dataset.reqAction;
              btn.disabled = true;
              try {
                const rr = await fetch(`/api/family/requests/${id}/respond`, {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ decision }),
                });
                const rd = await rr.json();
                if (!rr.ok || !rd.ok) throw new Error(rd.error || "Action failed.");
                window.APNATVA_showToast(rd.message, decision === "approve" ? "success" : "neutral");
                await loadFamilyPage();
              } catch (err) {
                window.APNATVA_showToast(err.message, "error");
                btn.disabled = false;
              }
            });
          });
        }
      }

      if (outgoingWrap) {
        if (outgoing.length === 0) {
          outgoingWrap.innerHTML = `<p class="notif-msg" style="margin:6px 0 0;">No outgoing requests.</p>`;
        } else {
          outgoingWrap.innerHTML = outgoing
            .map((o) => {
              const chip = o.status === "pending" ? "chip-warn" : o.status === "declined" ? "chip-err" : "chip";
              return `
                <div class="family-row" style="margin-top:8px;">
                  <div>
                    <strong class="tabular">${esc(o.elder_login_code)}</strong>
                    <span class="med-cell-sub"> · ${esc(o.relationship)} · ${esc(fmtDateTime(o.requested_at))}</span>
                  </div>
                  <span class="chip ${chip}">${esc(o.status)}</span>
                </div>
              `;
            })
            .join("");
        }
      }
    } catch (_) {}
  }

  async function loadTeam() {
    if (activeSection !== "family" || !teamWrap) return;
    try {
      const res = await fetch("/api/family/members", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (!data.ok) return;
      const members = data.members || [];
      const isPrimary = Boolean(data.is_primary);

      if (teamCount) teamCount.textContent = `${members.length} approved`;
      if (handoverToSelect) {
        handoverToSelect.innerHTML = `<option value="all">All approved caregivers</option>` +
          members.map((m) => `<option value="${m.caregiver_id}">${esc(m.full_name)} (${esc(m.relationship)})</option>`).join("");
      }

      if (members.length === 0) {
        teamWrap.innerHTML = `<div class="empty-state"><p>No elder selected yet. Request access via an APN-XXXX ID below or click <strong>+ Register New Elder</strong>.</p></div>`;
        return;
      }

      teamWrap.innerHTML = members
        .map(
          (m) => `
            <div class="family-row">
              <div>
                <div class="notif-title">
                  ${esc(m.full_name)}
                  <span class="chip ${m.role === "primary" ? "chip-blue" : "chip-ok"}">${m.role === "primary" ? "Primary" : "Co-Caregiver"}</span>
                </div>
                <div class="med-cell-sub">${esc(m.relationship)} · ${esc(m.email)}${m.phone ? ` · ${esc(m.phone)}` : ""}</div>
              </div>
              ${
                isPrimary && m.role !== "primary"
                  ? `<button type="button" class="btn btn-danger-outline btn-sm" data-remove-member="${m.membership_id}">Remove</button>`
                  : ""
              }
            </div>
          `
        )
        .join("");

      teamWrap.querySelectorAll("[data-remove-member]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!window.confirm("Remove this co-caregiver's access?")) return;
          try {
            const rr = await fetch(`/api/family/members/${btn.dataset.removeMember}/remove`, { method: "POST" });
            const rd = await rr.json();
            if (!rr.ok || !rd.ok) throw new Error(rd.error || "Failed.");
            window.APNATVA_showToast(rd.message, "neutral");
            await loadFamilyPage();
          } catch (err) {
            window.APNATVA_showToast(err.message, "error");
          }
        });
      });
    } catch (_) {}
  }

  async function loadHandovers() {
    if (activeSection !== "family" || !handoversList) return;
    try {
      const res = await fetch("/api/family/handovers", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (!data.ok) return;
      const rows = data.handovers || [];
      if (rows.length === 0) {
        handoversList.innerHTML = `<div class="empty-state"><p>No shift handovers posted yet for this elder.</p></div>`;
        return;
      }
      handoversList.innerHTML = rows
        .map((h) => {
          const chip = h.status === "completed" ? "chip-ok" : h.status === "acknowledged" ? "chip-blue" : "chip-warn";
          return `
            <article class="handover-item">
              <div class="notif-top">
                <span class="notif-title">${esc(h.from_name)} (${esc(h.from_rel)})${h.to_name ? ` → ${esc(h.to_name)}` : " → Family Team"}</span>
                <span class="chip ${chip}">${esc(h.status)}</span>
              </div>
              <p class="notif-msg" style="margin:6px 0;">${esc(h.summary)}</p>
              ${h.next_actions ? `<p class="med-cell-sub"><strong>Next:</strong> ${esc(h.next_actions)}</p>` : ""}
              <div class="notif-foot" style="margin-top:8px;">
                <span class="meta-time tabular">${esc(fmtDateTime(h.handed_over_at))}</span>
                <div class="row-actions">
                  ${h.status === "open" ? `<button type="button" class="btn btn-outline btn-sm" data-ho-action="acknowledge" data-ho-id="${h.id}">Acknowledge</button>` : ""}
                  ${h.status !== "completed" ? `<button type="button" class="btn btn-primary btn-sm" data-ho-action="complete" data-ho-id="${h.id}">Complete</button>` : ""}
                </div>
              </div>
            </article>
          `;
        })
        .join("");

      handoversList.querySelectorAll("[data-ho-action]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            const rr = await fetch(`/api/family/handovers/${btn.dataset.hoId}/${btn.dataset.hoAction}`, { method: "POST" });
            const rd = await rr.json();
            if (!rr.ok || !rd.ok) throw new Error(rd.error || "Failed.");
            window.APNATVA_showToast(rd.message, "success");
            await loadHandovers();
          } catch (err) {
            window.APNATVA_showToast(err.message, "error");
          }
        });
      });
    } catch (_) {}
  }

  async function loadFamilyPage() {
    await Promise.all([loadRequests(), loadTeam(), loadHandovers()]);
  }

  joinForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const code = (joinCodeInput?.value || "").trim().toUpperCase();
    const rel = (joinRelInput?.value || "Family Member").trim();
    if (!code) {
      window.APNATVA_showToast("Enter the elder's APN-XXXX Login ID.", "amber");
      return;
    }
    if (joinSubmitBtn) joinSubmitBtn.disabled = true;
    try {
      const res = await fetch("/api/family/request-join", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ login_code: code, relationship: rel }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Request failed.");
      window.APNATVA_showToast(data.message, "success");
      if (joinCodeInput) joinCodeInput.value = "";
      await loadRequests();
    } catch (err) {
      window.APNATVA_showToast(err.message, "error");
    } finally {
      if (joinSubmitBtn) joinSubmitBtn.disabled = false;
    }
  });

  handoverForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const summary = (handoverSummaryInput?.value || "").trim();
    const next_actions = (handoverNextInput?.value || "").trim();
    const to_caregiver_id = handoverToSelect?.value || "all";
    if (summary.length < 3) {
      window.APNATVA_showToast("Please write a short handover summary.", "amber");
      return;
    }
    if (handoverSubmitBtn) handoverSubmitBtn.disabled = true;
    try {
      const res = await fetch("/api/family/handovers", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ summary, next_actions, to_caregiver_id }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Could not post handover.");
      window.APNATVA_showToast(data.message, "success");
      if (handoverSummaryInput) handoverSummaryInput.value = "";
      if (handoverNextInput) handoverNextInput.value = "";
      await loadHandovers();
    } catch (err) {
      window.APNATVA_showToast(err.message, "error");
    } finally {
      if (handoverSubmitBtn) handoverSubmitBtn.disabled = false;
    }
  });

  // Grounded AI Daily Care Reports
  function renderReportCard(r) {
    if (!reportLatestCard) return;
    if (!r) {
      reportLatestCard.innerHTML = `<div class="empty-state"><p>No daily care reports generated yet for this elder. Click <strong>Generate Report</strong> above.</p></div>`;
      return;
    }
    const s = r.stats || {};
    const isAi = r.model_used && r.model_used !== "deterministic_fallback";
    reportLatestCard.innerHTML = `
      <div class="report-head">
        <div>
          <span class="cred-label tabular">Report Date · ${esc(r.report_date)}</span>
          <h3 class="panel-title" style="font-size:1.12rem; margin-top:2px;">${esc(s.elder_name || "Daily Care Summary")}</h3>
        </div>
        <span class="chip ${isAi ? "chip-blue" : "chip-ok"}">${isAi ? "Groq AI · Grounded" : "Factual Snapshot"}</span>
      </div>
      <div class="report-stats-row tabular">
        <div class="report-stat"><span>Adherence</span><strong>${esc(s.adherence_percent ?? 0)}%</strong></div>
        <div class="report-stat"><span>Medicines</span><strong>${esc(s.medicines_confirmed ?? 0)} / ${esc(s.medicines_total ?? 0)}</strong></div>
        <div class="report-stat"><span>Tasks Done</span><strong>${esc(s.tasks_completed ?? 0)}</strong></div>
        <div class="report-stat"><span>Escalations</span><strong>${esc(s.reminders_missed ?? 0)}</strong></div>
        <div class="report-stat"><span>SOS Alerts</span><strong>${esc(s.sos_count ?? 0)}</strong></div>
      </div>
      <p class="report-summary-text">${esc(r.summary_text)}</p>
      <div class="med-cell-sub tabular">Generated ${esc(fmtDateTime(r.created_at))}${r.generated_by_name ? ` by ${esc(r.generated_by_name)}` : ""}</div>
    `;
  }

  async function loadReports() {
    if (activeSection !== "reports") return;
    try {
      const res = await fetch("/api/reports/daily", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (!data.ok) return;
      const reports = data.reports || [];
      renderReportCard(reports[0] || null);
      if (reportArchiveList) {
        if (reports.length <= 1) {
          reportArchiveList.innerHTML = `<p class="notif-msg">Additional past reports will appear here as you generate them.</p>`;
        } else {
          reportArchiveList.innerHTML = reports
            .slice(1)
            .map(
              (r) => `
                <button type="button" class="report-archive-row" data-report-idx="${reports.indexOf(r)}">
                  <span class="tabular" style="font-weight:700;">${esc(r.report_date)}</span>
                  <span class="med-cell-sub">${esc((r.summary_text || "").slice(0, 96))}…</span>
                  <span class="chip tabular">${esc((r.stats || {}).adherence_percent ?? 0)}%</span>
                </button>
              `
            )
            .join("");
          reportArchiveList.querySelectorAll("[data-report-idx]").forEach((btn) => {
            btn.addEventListener("click", () => renderReportCard(reports[Number(btn.dataset.reportIdx)]));
          });
        }
      }
    } catch (_) {}
  }

  generateReportBtn?.addEventListener("click", async () => {
    const dt = reportDateInput?.value || "";
    generateReportBtn.disabled = true;
    generateReportBtn.textContent = "Generating…";
    try {
      const res = await fetch("/api/reports/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ report_date: dt || undefined }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Could not generate report.");
      window.APNATVA_showToast("Daily report generated from live SQLite data.", "success");
      await loadReports();
    } catch (err) {
      window.APNATVA_showToast(err.message, "error");
    } finally {
      generateReportBtn.disabled = false;
      generateReportBtn.textContent = "Generate Report";
    }
  });

  if (reportDateInput && !reportDateInput.value) {
    const now = new Date();
    reportDateInput.value = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  }

  async function loadMiniTeam() {
    const mini = document.getElementById("overviewCareTeamMini");
    if (!mini) return;
    try {
      const res = await fetch("/api/family/members", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      const members = data.members || [];
      if (members.length === 0) {
        mini.innerHTML = `<span class="med-cell-sub">No approved care team members yet.</span>`;
        return;
      }
      mini.innerHTML = members
        .slice(0, 4)
        .map(
          (m) => `
            <div class="ov-team-chip">
              <strong style="color:var(--ink);">${esc(m.full_name)}</strong>
              <span class="chip ${m.role === "primary" ? "chip-blue" : "chip-ok"}">${m.role === "primary" ? "Primary" : "Co-Caregiver"}</span>
            </div>
          `
        )
        .join("");
    } catch (_) {}
  }

  loadRequests();
  loadMiniTeam();
  setInterval(loadRequests, 12000);
  if (activeSection === "family") loadFamilyPage();
  if (activeSection === "reports") loadReports();
})();
