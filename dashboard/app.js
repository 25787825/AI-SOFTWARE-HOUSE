(function () {
  let latestPayload = null;
  let apiMode = false;

  const KPI_DEFS = [
    { key: "total_leads", label: "Total Leads Discovered" },
    { key: "qualified_leads", label: "Qualified Leads" },
    { key: "proposals_generated", label: "Proposals Generated" },
    { key: "pending_approvals", label: "Pending Approvals" },
    { key: "interested_clients", label: "Interested Clients" },
    { key: "active_projects", label: "Active Projects" },
    { key: "completed_projects", label: "Completed Projects" },
    { key: "monthly_revenue", label: "Monthly Revenue", money: true },
    { key: "outstanding_invoices", label: "Outstanding Invoices", money: true },
    { key: "expenses", label: "Expenses", money: true },
    { key: "estimated_profit", label: "Estimated Profit", money: true },
    { key: "agent_performance_count", label: "Active Tracked Agents" }
  ];

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtMoney(val, currency) {
    const num = Number(val || 0);
    return `${currency || "USD"} ${num.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }

  function buildQuery() {
    const params = new URLSearchParams();
    const s = document.getElementById("startDate").value;
    const e = document.getElementById("endDate").value;
    const ind = document.getElementById("industryFilter").value;
    const st = document.getElementById("stageFilter").value;
    if (s) params.set("start_date", s);
    if (e) params.set("end_date", e);
    if (ind) params.set("industry", ind);
    if (st) params.set("stage", st);
    return params.toString();
  }

  async function loadData() {
    const qs = buildQuery();
    try {
      const apiResp = await fetch(`/api/dashboard${qs ? "?" + qs : ""}`);
      if (apiResp.ok) {
        apiMode = true;
        latestPayload = await apiResp.json();
        render(latestPayload);
        return;
      }
    } catch (_) {
      // Static file fallback below
    }

    apiMode = false;
    const staticResp = await fetch("data/dashboard_data.json");
    latestPayload = await staticResp.json();
    render(applyClientFilters(latestPayload));
  }

  function applyClientFilters(payload) {
    const s = document.getElementById("startDate").value;
    const e = document.getElementById("endDate").value;
    const ind = document.getElementById("industryFilter").value;
    const st = document.getElementById("stageFilter").value;
    if (!s && !e && !ind && !st) return payload;

    const cloned = JSON.parse(JSON.stringify(payload));
    const filteredLeads = (cloned.tables.leads || []).filter((l) => {
      const day = String(l.created_at || "").slice(0, 10);
      if (s && day < s) return false;
      if (e && day > e) return false;
      if (ind && l.industry !== ind) return false;
      if (st && l.stage !== st) return false;
      return true;
    });
    cloned.tables.leads = filteredLeads;
    cloned.kpis.total_leads = filteredLeads.length;
    return cloned;
  }

  function populateSelect(id, options, defaultLabel) {
    const sel = document.getElementById(id);
    const current = sel.value;
    sel.innerHTML = `<option value="">${esc(defaultLabel)}</option>` +
      options.map((o) => `<option value="${esc(o)}">${esc(o)}</option>`).join("");
    if (options.includes(current)) sel.value = current;
  }

  function renderBars(containerId, rows, labelKey, valKey, moneyCurrency) {
    const box = document.getElementById(containerId);
    if (!rows || rows.length === 0) {
      box.innerHTML = `<p class="empty-note">No records in selected filter range.</p>`;
      return;
    }
    const maxVal = Math.max(1, ...rows.map((r) => Math.abs(Number(r[valKey] || 0))));
    box.innerHTML = rows.map((r) => {
      const raw = Number(r[valKey] || 0);
      const pct = Math.min(100, Math.round((Math.abs(raw) / maxVal) * 100));
      const valText = moneyCurrency ? fmtMoney(raw, moneyCurrency) : String(raw);
      return `
        <div class="bar-row">
          <span>${esc(r[labelKey])}</span>
          <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>
          <span>${esc(valText)}</span>
        </div>
      `;
    }).join("");
  }

  function render(payload) {
    document.getElementById("companyTitle").textContent = payload.company_name || "Desi AI Software House";
    const status = payload.system_status || {};
    const db = status.database || {};

    const dbBadge = document.getElementById("dbBadge");
    dbBadge.textContent = db.live_postgres_connected ? "DB: PostgreSQL (Live)" : `DB: ${db.backend || "sqlite"} (PG schema ready)`;

    const stopBadge = document.getElementById("stopBadge");
    stopBadge.textContent = status.emergency_stop ? "EMERGENCY STOP ACTIVE" : "System: Active";
    stopBadge.className = "badge " + (status.emergency_stop ? "badge-danger" : "badge-ok");

    const dispatchBadge = document.getElementById("dispatchBadge");
    dispatchBadge.textContent = status.allow_external_dispatch ? "External Dispatch: Approved Gate" : "External Dispatch: Blocked";

    document.getElementById("revenueBanner").textContent = status.revenue_disclaimer || "";

    const currency = payload.currency || "USD";
    const kpis = payload.kpis || {};
    document.getElementById("kpiGrid").innerHTML = KPI_DEFS.map((def) => {
      const val = def.money ? fmtMoney(kpis[def.key], currency) : (kpis[def.key] ?? 0);
      return `<div class="kpi-card"><div class="kpi-label">${esc(def.label)}</div><div class="kpi-value">${esc(val)}</div></div>`;
    }).join("");

    const charts = payload.charts || {};
    renderBars("pipelineChart", charts.pipeline_stages || [], "stage", "count");
    renderBars("industryChart", charts.leads_by_industry || [], "industry", "count");

    const fin = charts.financial_summary || {};
    renderBars(
      "financeChart",
      [
        { metric: "Verified Revenue", amount: fin.verified_revenue || 0 },
        { metric: "Outstanding Invoices", amount: fin.outstanding_invoices || 0 },
        { metric: "Expenses", amount: fin.expenses || 0 },
        { metric: "Est. Profit", amount: fin.estimated_profit || 0 }
      ],
      "metric",
      "amount",
      currency
    );
    renderBars("agentChart", charts.agent_performance || [], "agent_name", "runs");

    const stages = (charts.pipeline_stages || []).map((s) => s.stage);
    const industries = Array.from(new Set((payload.tables?.leads || []).map((l) => l.industry).filter(Boolean)));
    populateSelect("stageFilter", stages, "All Stages");
    populateSelect("industryFilter", industries, "All Industries");

    const approvals = payload.tables?.approvals || [];
    document.getElementById("approvalsBody").innerHTML = approvals.length
      ? approvals.map((a) => `
          <tr>
            <td>#${esc(a.id)}</td>
            <td>${esc(a.requested_by)}</td>
            <td>${esc(a.action_type)}</td>
            <td>${esc(a.title)}</td>
            <td>${esc(a.status)}</td>
            <td>${a.status === "pending" && apiMode
              ? `<button class="btn-approve" data-act="approve" data-id="${esc(a.id)}">Approve</button>
                 <button class="btn-reject" data-act="reject" data-id="${esc(a.id)}">Reject</button>`
              : esc(a.reviewed_by || "—")}</td>
          </tr>
        `).join("")
      : `<tr><td colspan="6" class="empty-note">No approvals queued yet.</td></tr>`;

    const leads = payload.tables?.leads || [];
    document.getElementById("leadsBody").innerHTML = leads.length
      ? leads.slice(0, 50).map((l) => `
          <tr>
            <td>${esc(l.business_name)}</td>
            <td>${esc(l.industry)}</td>
            <td>${esc([l.city, l.country].filter(Boolean).join(", ") || "—")}</td>
            <td>${esc(l.website_status)}</td>
            <td>${esc(l.lead_score)}</td>
            <td>${esc(l.stage)}</td>
          </tr>
        `).join("")
      : `<tr><td colspan="6" class="empty-note">No leads discovered yet.</td></tr>`;

    const reports = payload.tables?.department_reports || [];
    document.getElementById("reportsBody").innerHTML = reports.length
      ? reports.map((r) => `
          <tr>
            <td>${esc(r.department)}</td>
            <td>${esc(r.report_type)}</td>
            <td>${esc(r.title)}</td>
            <td>${esc(r.summary)}</td>
            <td>${esc(String(r.created_at || "").slice(0, 19))}</td>
          </tr>
        `).join("")
      : `<tr><td colspan="5" class="empty-note">No department reports yet.</td></tr>`;

    renderStorageMonitoring(payload.storage_monitoring || {});
  }

  function fmtBytes(bytes) {
    const n = Number(bytes || 0);
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(2)} MB`;
    return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  }

  function renderStorageMonitoring(storage) {
    const kpis = storage.kpis || {};
    const sites = (storage.sites || []).map((s) => s.slug).filter(Boolean);
    populateSelect("storageSiteFilter", sites, "All Websites");

    const cards = [
      { label: "Total Consumers", value: kpis.total_consumers ?? 0 },
      { label: "Total Uploaded Photos", value: kpis.total_uploaded_photos ?? 0 },
      { label: "Local Storage Usage", value: fmtBytes(kpis.local_storage_bytes) },
      { label: "Cloud Storage Usage", value: fmtBytes(kpis.cloud_storage_bytes) },
      { label: "Pending Sync Jobs", value: kpis.pending_sync_jobs ?? 0 },
      { label: "Synced Photos", value: kpis.synced_photos ?? 0 },
      { label: "Failed Uploads", value: kpis.failed_uploads ?? 0 },
      { label: "Last Successful Sync", value: kpis.last_successful_sync ? String(kpis.last_successful_sync).slice(0, 19) : "Never" },
      {
        label: "Windows Agent Status",
        html: `<span class="status-pill ${kpis.windows_agent_status === "online" ? "status-online" : "status-offline"}">${esc((kpis.windows_agent_status || "offline").toUpperCase())}</span>`
      },
      { label: "Backup Status", value: kpis.backup_status || "not_run" }
    ];

    const grid = document.getElementById("storageKpiGrid");
    if (grid) {
      grid.innerHTML = cards.map((c) => `
        <div class="kpi-card">
          <div class="kpi-label">${esc(c.label)}</div>
          <div class="kpi-value">${c.html ? c.html : esc(c.value)}</div>
        </div>
      `).join("");
    }

    const jobs = storage.recent_sync_jobs || [];
    const jobsBody = document.getElementById("syncJobsBody");
    if (jobsBody) {
      jobsBody.innerHTML = jobs.length
        ? jobs.map((j) => `
            <tr>
              <td>${esc(j.site_slug)}</td>
              <td>${esc(j.original_filename)}</td>
              <td>${esc(j.direction)}</td>
              <td>${esc(j.status)}</td>
              <td>${esc(j.attempt_count)}</td>
              <td>${esc(j.completed_at ? String(j.completed_at).slice(0, 19) : "—")}</td>
            </tr>
          `).join("")
        : `<tr><td colspan="6" class="empty-note">No synchronization jobs recorded yet.</td></tr>`;
    }

    const backups = storage.recent_backups || [];
    const backupsBody = document.getElementById("backupRunsBody");
    if (backupsBody) {
      backupsBody.innerHTML = backups.length
        ? backups.map((b) => `
            <tr>
              <td>${esc(b.backup_type)}</td>
              <td>${esc(b.status)}</td>
              <td>${esc(b.file_count)}</td>
              <td>${b.recovery_verified ? "Verified" : "Pending"}</td>
              <td>${esc(String(b.created_at || "").slice(0, 19))}</td>
            </tr>
          `).join("")
        : `<tr><td colspan="5" class="empty-note">No backups recorded yet.</td></tr>`;
    }
  }

  async function loadStorageFiltered() {
    const siteSlug = document.getElementById("storageSiteFilter")?.value || "";
    const s = document.getElementById("storageStartDate")?.value || "";
    const e = document.getElementById("storageEndDate")?.value || "";
    const params = new URLSearchParams();
    if (siteSlug) params.set("site_id", siteSlug);
    if (s) params.set("start_date", s);
    if (e) params.set("end_date", e);
    const qs = params.toString();

    if (apiMode) {
      try {
        const resp = await fetch(`/api/storage/dashboard${qs ? "?" + qs : ""}`);
        if (resp.ok) {
          const data = await resp.json();
          renderStorageMonitoring(data);
          return;
        }
      } catch (_) {
        // Fallback below
      }
    }

    if (latestPayload && latestPayload.storage_monitoring) {
      renderStorageMonitoring(latestPayload.storage_monitoring);
    }
  }

  const storageApplyBtn = document.getElementById("applyStorageFiltersBtn");
  if (storageApplyBtn) {
    storageApplyBtn.addEventListener("click", loadStorageFiltered);
  }

  document.getElementById("applyFiltersBtn").addEventListener("click", loadData);

  document.querySelectorAll(".quick-ranges button").forEach((btn) => {
    btn.addEventListener("click", () => {
      const days = btn.getAttribute("data-days");
      const startEl = document.getElementById("startDate");
      const endEl = document.getElementById("endDate");
      if (days === "all") {
        startEl.value = "";
        endEl.value = "";
      } else {
        const end = new Date();
        const start = new Date();
        start.setDate(end.getDate() - Number(days));
        startEl.value = start.toISOString().slice(0, 10);
        endEl.value = end.toISOString().slice(0, 10);
      }
      loadData();
    });
  });

  document.getElementById("approvalsBody").addEventListener("click", async (ev) => {
    const btn = ev.target.closest("button[data-act]");
    if (!btn || !apiMode) return;
    const id = btn.getAttribute("data-id");
    const act = btn.getAttribute("data-act");
    await fetch(`/api/approvals/${id}/${act}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reviewed_by: "Owner", notes: `Decided via dashboard (${act})` })
    });
    loadData();
  });

  function triggerDownload(filename, content, mime) {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  }

  document.getElementById("downloadJsonBtn").addEventListener("click", () => {
    const qs = buildQuery();
    if (apiMode) {
      window.location.href = `/api/export?type=executive&format=json${qs ? "&" + qs : ""}`;
    } else if (latestPayload) {
      triggerDownload("executive_report.json", JSON.stringify(latestPayload, null, 2), "application/json");
    }
  });

  document.getElementById("downloadCsvBtn").addEventListener("click", () => {
    const qs = buildQuery();
    if (apiMode) {
      window.location.href = `/api/export?type=leads&format=csv${qs ? "&" + qs : ""}`;
    } else if (latestPayload) {
      const leads = latestPayload.tables?.leads || [];
      const header = ["id", "business_name", "industry", "city", "country", "website_status", "lead_score", "stage"];
      const rows = [header.join(",")].concat(
        leads.map((l) => header.map((h) => JSON.stringify(l[h] ?? "")).join(","))
      );
      triggerDownload("leads_report.csv", rows.join("\n"), "text/csv");
    }
  });

  loadData();
})();
