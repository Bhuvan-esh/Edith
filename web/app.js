const API = "";
let currentJobId = localStorage.getItem("edith_job_id") || null;
let pollTimer = null;
let lastJobState = null;

const el = (id) => document.getElementById(id);

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

function updateOnlineStatus() {
  el("offline-banner").classList.toggle("hidden", navigator.onLine);
}
window.addEventListener("online", updateOnlineStatus);
window.addEventListener("offline", updateOnlineStatus);
updateOnlineStatus();

// Tabs
document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    const target = btn.dataset.tab;
    el("tab-job").classList.toggle("hidden", target !== "job");
    el("tab-log").classList.toggle("hidden", target !== "log");
    el("tab-info").classList.toggle("hidden", target !== "info");
    if (target === "log" && currentJobId) fetchLog(currentJobId);
  });
});

// Example goal chips
document.querySelectorAll(".chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    el("goal-input").value = chip.dataset.goal;
  });
});

function showError(msg) {
  el("error-text").textContent = msg;
  el("error-banner").classList.remove("hidden");
}

function clearError() {
  el("error-banner").classList.add("hidden");
}

el("retry-btn").addEventListener("click", () => {
  clearError();
  if (currentJobId) pollJob(currentJobId);
});

el("run-btn").addEventListener("click", async () => {
  const goal = el("goal-input").value.trim();
  if (!goal) {
    showError("Please enter a procurement goal.");
    return;
  }
  clearError();
  el("run-btn").disabled = true;
  el("job-empty").classList.add("hidden");
  el("job-view").classList.add("hidden");
  el("job-loading").classList.remove("hidden");

  try {
    const resp = await fetch(`${API}/jobs`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ goal }),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    currentJobId = data.job_id;
    localStorage.setItem("edith_job_id", currentJobId);
    startPolling(currentJobId);
  } catch (err) {
    el("job-loading").classList.add("hidden");
    showError(`Failed to start job: ${err.message}`);
  } finally {
    el("run-btn").disabled = false;
  }
});

function startPolling(jobId) {
  if (pollTimer) clearInterval(pollTimer);
  pollJob(jobId);
  pollTimer = setInterval(() => pollJob(jobId), 1500);
}

async function pollJob(jobId) {
  try {
    const resp = await fetch(`${API}/jobs/${jobId}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const state = await resp.json();
    lastJobState = state;
    renderJob(state);
    fetchLog(jobId);
    if (["done", "failed", "awaiting_approval", "needs_human"].includes(state.status)) {
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    }
  } catch (err) {
    showError(`Could not load job ${jobId}: ${err.message}`);
  }
}

async function fetchLog(jobId) {
  try {
    const resp = await fetch(`${API}/jobs/${jobId}/log`);
    if (!resp.ok) return;
    const data = await resp.json();
    renderLog(data.log || []);
  } catch (_) {}
}

function confColor(c) {
  if (c >= 0.75) return "var(--ok)";
  if (c >= 0.5) return "var(--warn)";
  return "var(--bad)";
}

function statusBadgeClass(status) {
  if (["done", "approved"].includes(status)) return "badge-ok";
  if (["awaiting_approval", "needs_human"].includes(status)) return "badge-warn";
  if (["failed", "rejected"].includes(status)) return "badge-bad";
  return "";
}

function renderJob(state) {
  el("job-loading").classList.add("hidden");
  el("job-empty").classList.add("hidden");
  el("job-view").classList.remove("hidden");

  const badge = el("job-status-badge");
  badge.textContent = state.status;
  badge.className = `badge ${statusBadgeClass(state.status)}`;

  const stepper = el("stepper");
  stepper.innerHTML = "";

  (state.plan || []).forEach((step) => {
    const card = document.createElement("div");
    card.className = "card";

    const env = step.envelope;
    const conf = env ? Number(env.confidence ?? 0) : null;
    const needsHuman = env ? Boolean(env.needs_human) : false;
    const sources = env ? env.sources || [] : [];

    let html = `
      <div class="step-head">
        <div>
          <div class="step-title">${escapeHtml(step.title)}</div>
          <div class="step-spec">${escapeHtml(step.specialist)}</div>
        </div>
        <span class="badge ${statusBadgeClass(step.status)}">${escapeHtml(step.status)}</span>
      </div>
    `;

    if (needsHuman) {
      html += `<div style="margin-top:8px;"><span class="badge badge-warn">Needs review</span></div>`;
    }

    if (conf !== null) {
      const pct = Math.round(conf * 100);
      html += `
        <div class="conf-row">
          <div class="conf-track">
            <div class="conf-fill" style="width:${pct}%; background:${confColor(conf)};"></div>
          </div>
          <div class="conf-num">${conf.toFixed(2)}</div>
        </div>
      `;
    }

    if (env && env.notes) {
      html += `<div style="margin-top:8px; font-size:13px; color:var(--muted);">${escapeHtml(env.notes)}</div>`;
    }

    if (sources.length > 0) {
      html += `<details class="sources"><summary>Sources (${sources.length})</summary>`;
      sources.forEach((s) => {
        html += `
          <div class="source-item">
            <div class="source-meta">${escapeHtml(s.document)} · ${escapeHtml(s.location)}</div>
            <div class="source-quote">"${escapeHtml(s.quote)}"</div>
          </div>
        `;
      });
      html += `</details>`;
    }

    card.innerHTML = html;
    stepper.appendChild(card);
  });

  // Approval / Needs-Human Bottom Sheet
  const pausedStep = (state.plan || []).find((s) =>
    ["awaiting_approval", "needs_human"].includes(s.status)
  );
  if (pausedStep && ["awaiting_approval", "needs_human"].includes(state.status)) {
    el("sheet-title").textContent = pausedStep.title;
    let desc = pausedStep.approval_summary || `Review output from ${pausedStep.specialist}`;
    if (state.status === "needs_human") {
      const ccText = (state.cross_checks || []).map((c) => c.detail).join(" ");
      desc = ccText || (pausedStep.envelope && pausedStep.envelope.notes) || desc;
      el("sheet-badge").textContent = "Needs Review";
    } else {
      el("sheet-badge").textContent = "Irreversible Action";
    }
    el("sheet-desc").textContent = desc;
    el("approval-backdrop").classList.remove("hidden");
    el("approve-btn").onclick = () => sendDecision(state.job_id, pausedStep.step_id, true);
    el("reject-btn").onclick = () => sendDecision(state.job_id, pausedStep.step_id, false);
  } else {
    el("approval-backdrop").classList.add("hidden");
  }

  // Result Summary
  const resSec = el("result-section");
  const resCard = el("result-card");
  if (state.status === "done" && state.final_summary) {
    resSec.classList.remove("hidden");
    resCard.innerHTML = "";
    const sum = state.final_summary;
    renderResultGroup(resCard, "Recommendations", sum.recommendations || []);
    renderResultGroup(resCard, "Risks", sum.risks || []);
    renderResultGroup(resCard, "Compliance Gaps", sum.compliance_gaps || []);
  } else {
    resSec.classList.add("hidden");
  }

  // Run Info
  renderRunInfo(state.run_info);
}

function renderResultGroup(container, title, items) {
  if (!items.length) return;
  const h = document.createElement("div");
  h.style.fontWeight = "700";
  h.style.marginTop = "10px";
  h.textContent = title;
  container.appendChild(h);

  items.forEach((item) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "result-line";
    const srcs = item.sources || [];
    let srcHtml = "";
    if (srcs.length) {
      srcHtml = `<div class="result-line-sources hidden">` +
        srcs.map((s) => `<div><strong>${escapeHtml(s.document)}</strong> (${escapeHtml(s.location)}): "${escapeHtml(s.quote)}"</div>`).join("") +
        `</div>`;
    }
    btn.innerHTML = `<div>${escapeHtml(item.text)}</div>${srcHtml}`;
    btn.addEventListener("click", () => {
      const box = btn.querySelector(".result-line-sources");
      if (box) box.classList.toggle("hidden");
    });
    container.appendChild(btn);
  });
}

async function sendDecision(jobId, stepId, approve) {
  el("approve-btn").disabled = true;
  el("reject-btn").disabled = true;
  try {
    const endpoint = approve ? "approve" : "reject";
    const resp = await fetch(`${API}/jobs/${jobId}/${endpoint}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ step_id: stepId }),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    el("approval-backdrop").classList.add("hidden");
    startPolling(jobId);
  } catch (err) {
    showError(`Decision failed: ${err.message}`);
  } finally {
    el("approve-btn").disabled = false;
    el("reject-btn").disabled = false;
  }
}

function renderLog(entries) {
  if (!entries.length) {
    el("log-empty").classList.remove("hidden");
    el("log-list").classList.add("hidden");
    return;
  }
  el("log-empty").classList.add("hidden");
  const list = el("log-list");
  list.classList.remove("hidden");
  list.innerHTML = entries
    .map(
      (e) => `
      <div class="log-row">
        <span class="log-time">${escapeHtml(e.ts)} · ${escapeHtml(e.event)}</span>
        <span>${escapeHtml(e.detail)}</span>
      </div>`
    )
    .join("");
}

function renderRunInfo(ri) {
  if (!ri) return;
  el("info-empty").classList.add("hidden");
  const card = el("info-card");
  card.classList.remove("hidden");
  card.innerHTML = `
    <div class="kv-row"><span class="kv-label">Model</span><span class="kv-val">${escapeHtml(ri.model)}</span></div>
    <div class="kv-row"><span class="kv-label">Total seconds</span><span class="kv-val">${ri.total_seconds}s</span></div>
    <div class="kv-row"><span class="kv-label">Approx. cost</span><span class="kv-val">$${Number(ri.approx_cost_usd).toFixed(6)}</span></div>
    <div class="kv-row"><span class="kv-label">Specialist calls</span><span class="kv-val">${ri.specialist_calls}</span></div>
    <div class="kv-row"><span class="kv-label">LLM calls</span><span class="kv-val">${ri.llm_calls}</span></div>
  `;
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

if (currentJobId) {
  startPolling(currentJobId);
}
