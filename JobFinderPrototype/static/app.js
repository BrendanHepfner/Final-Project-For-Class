// JobFinder UI: plain JS, no build step.
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const STATUSES = ["saved", "applied", "interviewing", "offer", "rejected"];

const state = { resumes: [], lastSearch: null, lastResults: [], settings: {} };

async function api(path, opts = {}) {
  const init = { ...opts };
  if (opts.body && !(opts.body instanceof FormData)) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(opts.body);
  }
  const r = await fetch(path, init);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || `Request failed (${r.status})`);
  return data;
}

async function waitTask(taskId, onProgress) {
  for (;;) {
    const t = await api(`/api/tasks/${taskId}`);
    if (t.status === "done") return t.result;
    if (t.status === "error") throw new Error(t.error);
    onProgress?.(t.progress);
    await new Promise((r) => setTimeout(r, 700));
  }
}

function toast(msg, ms = 2600) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.add("hidden"), ms);
}

async function copy(text, btn) {
  try {
    await navigator.clipboard.writeText(text ?? "");
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text ?? "";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }
  if (btn) {
    const old = btn.textContent;
    btn.textContent = "Copied";
    btn.classList.add("done");
    setTimeout(() => { btn.textContent = old; btn.classList.remove("done"); }, 1200);
  }
}
// Any element with data-copy="text" copies on click.
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-copy]");
  if (b) copy(b.dataset.copy, b);
});
const copyBtn = (text, label = "Copy") => `<button type="button" class="copy-btn" data-copy="${esc(text)}">${label}</button>`;

function modal(html) {
  $("#modalBody").innerHTML = html;
  $("#modal").showModal();
}
$("#modalClose").onclick = () => $("#modal").close();

// ---------------------------------------------------------------- tabs
$$("#tabs button").forEach((b) => (b.onclick = () => showTab(b.dataset.tab)));
function showTab(name) {
  $$("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab").forEach((t) => t.classList.toggle("active", t.id === `tab-${name}`));
  ({ alerts: loadAlerts, tracker: loadTracker, kit: loadKit, resumes: loadResumes, settings: loadSettings })[name]?.();
}

// ---------------------------------------------------------------- shared loaders
async function refreshResumes() {
  state.resumes = await api("/api/resumes");
  const opts = state.resumes.length
    ? state.resumes.map((r) => `<option value="${r.id}">${esc(r.name)}</option>`).join("")
    : `<option value="">(no resume uploaded)</option>`;
  for (const sel of [$("#searchResume"), $("#kitResume")]) {
    const prev = sel.value;
    sel.innerHTML = (sel.id === "searchResume" && state.resumes.length ? `<option value="">None (keywords only)</option>` : "") + opts;
    if (prev && [...sel.options].some((o) => o.value === prev)) sel.value = prev;
    else if (state.resumes.length) sel.value = state.resumes[state.resumes.length - 1].id;
  }
}

async function refreshHeader() {
  const meta = await api("/api/meta");
  const p = $("#llmStatus");
  p.textContent = meta.llm ? `AI: ${meta.llm === "anthropic" ? "Claude" : "ChatGPT"}` : "AI: off (heuristics)";
  p.classList.toggle("on", !!meta.llm);
  if (!$("#industryBoxes").children.length) {
    $("#industryBoxes").innerHTML = meta.industries
      .map((i) => `<label class="check"><input type="checkbox" name="industries" value="${esc(i)}"> ${esc(i)}</label>`).join("");
  }
  $("#boardSummary").textContent = `${meta.companies} companies tracked, ${meta.jobs_cached.toLocaleString()} postings cached.` +
    (meta.boards.filter((b) => b.error).length ? ` ${meta.boards.filter((b) => b.error).length} board(s) failed last refresh.` : "");
  const alerts = await api("/api/alerts");
  const badge = $("#alertBadge");
  badge.textContent = alerts.length;
  badge.classList.toggle("hidden", !alerts.length);
}

// ---------------------------------------------------------------- search
function readSearchForm() {
  const f = $("#searchForm");
  const fd = new FormData(f);
  return {
    params: {
      title_keywords: fd.get("title_keywords"),
      description_keywords: fd.get("description_keywords"),
      locations: fd.get("locations"),
      min_salary: fd.get("min_salary"),
      max_yoe: fd.get("max_yoe"),
      degree: fd.get("degree"),
      limit: fd.get("limit") || 20,
      employment_types: fd.getAll("employment_types"),
      industries: fd.getAll("industries"),
      entry_level: f.entry_level.checked,
    },
    resume_id: fd.get("resume_id") ? Number(fd.get("resume_id")) : null,
    use_llm: f.use_llm.checked,
  };
}

function fillSearchForm(params, resumeId) {
  const f = $("#searchForm");
  for (const k of ["title_keywords", "description_keywords", "locations", "min_salary", "max_yoe", "degree", "limit"]) {
    if (f[k]) f[k].value = params[k] ?? "";
  }
  $$("input[name=employment_types]", f).forEach((c) => (c.checked = (params.employment_types || []).includes(c.value)));
  $$("input[name=industries]", f).forEach((c) => (c.checked = (params.industries || []).includes(c.value)));
  f.entry_level.checked = !!params.entry_level;
  if (resumeId) f.resume_id.value = resumeId;
}

$("#searchForm").onsubmit = async (e) => {
  e.preventDefault();
  const req = readSearchForm();
  const btn = $("#searchBtn");
  btn.disabled = true;
  $("#exportBtn").disabled = true;
  $("#results").innerHTML = "";
  $("#searchSummary").textContent = "";
  const prog = $("#searchProgress");
  prog.innerHTML = `<span class="spinner"></span>Starting...`;
  try {
    const { task_id } = await api("/api/search", { method: "POST", body: req });
    const out = await waitTask(task_id, (m) => (prog.innerHTML = `<span class="spinner"></span>${esc(m)}...`));
    state.lastSearch = req;
    state.lastResults = out.results;
    const srcs = Object.entries(out.sources || {}).filter(([, v]) => v !== "not configured").map(([k, v]) => `${k}: ${v}`);
    $("#searchSummary").innerHTML =
      `Showing <b>${out.results.length}</b> of ${out.total_matched} matching postings` +
      (out.llm ? (out.llm.startsWith("LLM unavailable") ? ` · <span class="chip warn">${esc(out.llm)}</span>` : ` · fit rated by ${out.llm === "anthropic" ? "Claude" : "ChatGPT"}`) :
        (req.resume_id ? " · fit estimated locally (add an API key in Settings for AI ratings)" : " · no resume selected, so ranked by keywords and salary")) +
      (srcs.length ? ` · ${esc(srcs.join(", "))}` : "");
    renderResults(out.results);
    $("#exportBtn").disabled = !out.results.length;
  } catch (err) {
    $("#searchSummary").innerHTML = `<span class="chip bad">${esc(err.message)}</span>`;
  } finally {
    btn.disabled = false;
    prog.textContent = "";
  }
};

const money = (v) => (v ? "$" + Math.round(v / 1000) + "k" : "");
function salaryLabel(j) {
  if (j.salary_min || j.salary_max) {
    const lo = money(j.salary_min), hi = money(j.salary_max);
    return lo && hi && lo !== hi ? `${lo} - ${hi}` : lo || hi;
  }
  return j.salary_text || "";
}
function scoreColor(v) { return v >= 75 ? "var(--accent-2)" : v >= 55 ? "var(--accent)" : v >= 40 ? "var(--warn)" : "var(--danger)"; }

function renderResults(list) {
  if (!list.length) {
    $("#results").innerHTML = `<div class="empty">No postings matched. Try broader title keywords or fewer filters.</div>`;
    return;
  }
  $("#results").innerHTML = list.map(jobCard).join("");
}

function jobCard(j) {
  const sal = salaryLabel(j);
  const chips = [
    j.level && `<span class="chip ${j.level === "entry" || j.level === "intern" ? "good" : ""}">${esc(j.level)}</span>`,
    j.employment_type && `<span class="chip">${esc(j.employment_type)}</span>`,
    j.remote ? `<span class="chip">remote</span>` : "",
    j.industry && `<span class="chip">${esc(j.industry)}</span>`,
    sal && `<span class="chip money">${esc(sal)}</span>`,
    j.min_yoe != null && `<span class="chip">${j.min_yoe}+ yrs</span>`,
    j.degree && `<span class="chip">${esc(j.degree)}${j.degree_required ? " req." : " pref."}</span>`,
    ...(j.flags || []).map((f) => `<span class="chip ${f.startsWith("clearance") ? "bad" : "warn"}">${esc(f)}</span>`),
  ].filter(Boolean).join("");
  const bar = (label, v) => `<div class="bar">${label} ${Math.round(v || 0)}<div><span style="width:${v || 0}%"></span></div></div>`;
  const skills = [
    ...(j.skills_matched || []).slice(0, 8).map((s) => `<span class="chip good">✓ ${esc(s)}</span>`),
    ...(j.skills_missing || []).slice(0, 6).map((s) => `<span class="chip bad">✗ ${esc(s)}</span>`),
  ].join("");
  const statusSel = `<select data-status="${esc(j.id)}">
      <option value="none">Track...</option>
      ${STATUSES.map((s) => `<option value="${s}" ${j.application_status === s ? "selected" : ""}>${s}</option>`).join("")}
    </select>`;
  return `<article class="job" data-id="${esc(j.id)}">
    <div class="score" style="--p:${j.score};--c:${scoreColor(j.score)}" data-v="${Math.round(j.score)}"></div>
    <div>
      <h3 class="job-title"><a href="${esc(j.url)}" target="_blank" rel="noopener">${esc(j.title)}</a></h3>
      <div class="job-meta">${esc(j.company)} · ${esc(j.location || "location not listed")} · <span class="muted">${esc(j.source)}${j.posted_at ? " · posted " + esc(j.posted_at.slice(0, 10)) : ""}</span></div>
      <div class="chips">${chips}</div>
      <div class="bars">${bar("Resume fit", j.resume_score)}${bar("Keywords", j.keyword_score)}${bar("Salary", j.salary_score)}</div>
      ${j.fit_summary ? `<div class="fit">${esc(j.fit_summary)}</div>` : ""}
      ${skills ? `<div class="chips">${skills}</div>` : ""}
      <div class="job-actions">
        <button class="primary small" data-apply="${esc(j.id)}">Open &amp; apply</button>
        ${statusSel}
        <button class="small" data-details="${esc(j.id)}">Description</button>
        <button class="small" data-cover="${esc(j.id)}">Cover letter</button>
        ${copyBtn(j.url, "Copy link")}
      </div>
      <div class="desc hidden"></div>
    </div>
  </article>`;
}

$("#results").addEventListener("click", async (e) => {
  const t = e.target;
  if (t.dataset.apply) {
    const j = state.lastResults.find((x) => x.id === t.dataset.apply);
    window.open(j.url, "_blank", "noopener");
    await setStatus(j.id, "applied");
    const sel = $(`select[data-status="${CSS.escape(j.id)}"]`);
    if (sel) sel.value = "applied";
    toast("Marked as applied. Your Apply Kit tab has copy buttons for the form fields.");
  } else if (t.dataset.details) {
    const box = t.closest(".job").querySelector(".desc");
    if (box.classList.toggle("hidden")) return;
    if (!box.textContent) {
      box.textContent = "Loading...";
      const d = await api(`/api/jobs/${encodeURIComponent(t.dataset.details)}/details`);
      box.textContent = d.description || "No description available. Open the posting to read it.";
    }
  } else if (t.dataset.cover) {
    const rid = $("#searchResume").value;
    if (!rid) return toast("Pick a resume in the search form first.");
    t.disabled = true;
    t.textContent = "Writing...";
    try {
      const out = await api(`/api/jobs/${encodeURIComponent(t.dataset.cover)}/cover_letter`, { method: "POST", body: { resume_id: Number(rid) } });
      modal(`<h2>Cover letter draft</h2><textarea style="min-height:360px;font-family:inherit;font-size:14px">${esc(out.letter)}</textarea>
             <div class="actions">${copyBtn(out.letter, "Copy letter")}</div>`);
    } catch (err) {
      toast(err.message, 4000);
    } finally {
      t.disabled = false;
      t.textContent = "Cover letter";
    }
  }
});
$("#results").addEventListener("change", async (e) => {
  if (e.target.dataset.status) await setStatus(e.target.dataset.status, e.target.value);
});

async function setStatus(jobId, status) {
  await api(`/api/applications/${encodeURIComponent(jobId)}`, { method: "PUT", body: { status, resume_id: Number($("#searchResume").value) || null } });
  const j = state.lastResults.find((x) => x.id === jobId);
  if (j) j.application_status = status === "none" ? null : status;
}

$("#exportBtn").onclick = async () => {
  if (!state.lastResults.length) return;
  const out = await api("/api/export", { method: "POST", body: { params: state.lastSearch.params, resume_id: state.lastSearch.resume_id, results: state.lastResults } });
  modal(`<h2>Export ready</h2>
    <p>A folder with your resume, these ${state.lastResults.length} postings, and a ready-made prompt:</p>
    <p><code>${esc(out.path)}</code> ${copyBtn(out.path, "Copy path")}</p>
    <p class="muted">Drag its files into ChatGPT, Claude.ai, Gemini, or similar, and paste in the contents of PROMPT.md.</p>
    <div class="actions"><button class="primary" id="openExport">Open folder</button></div>`);
  $("#openExport").onclick = () => api("/api/open_folder", { method: "POST", body: { path: out.path } });
};

$("#saveSearchBtn").onclick = async () => {
  const req = readSearchForm();
  if (!req.params.title_keywords) return toast("Enter job title keywords first.");
  const name = prompt("Name this alert:", req.params.title_keywords);
  if (name === null) return;
  const hours = prompt("Check how often? (hours)", "24");
  await api("/api/searches", { method: "POST", body: { name, params: req.params, resume_id: req.resume_id, interval_hours: Number(hours) || 24 } });
  toast("Saved. It runs automatically and shows new postings in Alerts.");
};

// ---------------------------------------------------------------- alerts
async function loadAlerts() {
  const [alerts, saved] = await Promise.all([api("/api/alerts"), api("/api/searches")]);
  $("#alertList").innerHTML = alerts.length
    ? `<table><tr><th>Job</th><th>Company</th><th>Location</th><th>Salary</th><th>Search</th><th></th></tr>${alerts.map((a) => `
      <tr><td><a href="${esc(a.url)}" target="_blank">${esc(a.title)}</a></td><td>${esc(a.company)}</td><td>${esc(a.location)}</td>
      <td>${esc(salaryLabel(a))}</td><td class="muted">${esc(a.search_name)}</td>
      <td><button class="small" data-seen="${esc(a.job_id)}">Dismiss</button></td></tr>`).join("")}</table>`
    : `<div class="empty">No new matches. Saved searches only alert on postings that appear after their first run.</div>`;
  $("#savedList").innerHTML = saved.length
    ? `<table><tr><th>Name</th><th>Keywords</th><th>Every</th><th>Last run</th><th>Alerts</th><th></th></tr>${saved.map((s) => `
      <tr><td>${esc(s.name)}</td><td class="muted">${esc(s.params.title_keywords)}</td>
      <td><input type="number" min="1" style="width:70px" value="${s.interval_hours}" data-interval="${s.id}"> h</td>
      <td class="muted">${s.last_run ? new Date(s.last_run).toLocaleString() : "never"}</td>
      <td><input type="checkbox" ${s.alert_enabled ? "checked" : ""} data-toggle="${s.id}" style="width:auto"></td>
      <td class="row-wrap"><button class="small" data-load="${s.id}">Load</button><button class="small" data-run="${s.id}">Run now</button>
        <button class="small danger" data-del="${s.id}">Delete</button></td></tr>`).join("")}</table>`
    : `<div class="empty">No saved searches yet. Use "Save as alert" on the Search tab.</div>`;
  state.saved = saved;
  refreshHeader();
}
$("#tab-alerts").addEventListener("click", async (e) => {
  const d = e.target.dataset;
  if (d.seen) { await api("/api/alerts/seen", { method: "POST", body: { job_id: d.seen } }); loadAlerts(); }
  if (d.del && confirm("Delete this saved search?")) { await api(`/api/searches/${d.del}`, { method: "DELETE" }); loadAlerts(); }
  if (d.load) {
    const s = state.saved.find((x) => x.id == d.load);
    fillSearchForm(s.params, s.resume_id);
    showTab("search");
  }
  if (d.run) {
    e.target.disabled = true;
    e.target.textContent = "Running...";
    try {
      const { task_id } = await api(`/api/searches/${d.run}/run`, { method: "POST" });
      const out = await waitTask(task_id);
      toast(`${out.length} new posting(s).`);
    } catch (err) { toast(err.message, 4000); }
    loadAlerts();
  }
});
$("#tab-alerts").addEventListener("change", async (e) => {
  const d = e.target.dataset;
  if (d.toggle) await api(`/api/searches/${d.toggle}`, { method: "PUT", body: { alert_enabled: e.target.checked ? 1 : 0 } });
  if (d.interval) await api(`/api/searches/${d.interval}`, { method: "PUT", body: { interval_hours: Number(e.target.value) || 24 } });
});
$("#markAllSeen").onclick = async () => { await api("/api/alerts/seen", { method: "POST", body: {} }); loadAlerts(); };

// ---------------------------------------------------------------- tracker
async function loadTracker() {
  const apps = await api("/api/applications");
  $("#trackerList").innerHTML = apps.length
    ? `<table><tr><th>Job</th><th>Company</th><th>Status</th><th>Notes</th><th>Updated</th></tr>${apps.map((a) => `
      <tr><td><a href="${esc(a.url)}" target="_blank">${esc(a.title || a.job_id)}</a><br><small>${esc(a.location || "")}</small></td>
      <td>${esc(a.company || "")}</td>
      <td><select data-tstatus="${esc(a.job_id)}"><option value="none">(remove)</option>${STATUSES.map((s) => `<option ${a.status === s ? "selected" : ""}>${s}</option>`).join("")}</select></td>
      <td><input value="${esc(a.notes || "")}" data-notes="${esc(a.job_id)}" data-status-cur="${esc(a.status)}" placeholder="recruiter, referral, follow-up date..."></td>
      <td class="muted">${new Date(a.updated_at).toLocaleDateString()}</td></tr>`).join("")}</table>`
    : `<div class="empty">Nothing tracked yet. Use "Open &amp; apply" or the Track dropdown on a search result.</div>`;
}
$("#trackerList").addEventListener("change", async (e) => {
  const d = e.target.dataset;
  if (d.tstatus) {
    await api(`/api/applications/${encodeURIComponent(d.tstatus)}`, { method: "PUT", body: { status: e.target.value } });
    if (e.target.value === "none") loadTracker();
  }
  if (d.notes) await api(`/api/applications/${encodeURIComponent(d.notes)}`, { method: "PUT", body: { status: d.statusCur, notes: e.target.value } });
});

// ---------------------------------------------------------------- apply kit
const PERSONAL_FIELDS = [
  ["name", "Full name"], ["first_name", "First name"], ["last_name", "Last name"], ["email", "Email"], ["phone", "Phone"],
  ["address", "Street address"], ["city", "City"], ["state", "State"], ["zip", "ZIP"], ["location", "City, State"],
  ["linkedin", "LinkedIn"], ["github", "GitHub"], ["website", "Website / portfolio"],
  ["work_auth", "Work authorization"], ["clearance", "Security clearance"], ["grad_date", "Graduation date"],
  ["pronouns", "Pronouns"],
];

async function loadKit() {
  await refreshResumes();
  const p = await api("/api/personal");
  if (!p.first_name && p.name) p.first_name = p.name.split(" ")[0];
  if (!p.last_name && p.name) p.last_name = p.name.split(" ").slice(1).join(" ");
  if (!p.work_auth) p.work_auth = "U.S. Citizen";
  $("#personalFields").innerHTML = PERSONAL_FIELDS.map(([k, label]) => `
    <div class="copy-row"><label>${label}</label><input data-pkey="${k}" value="${esc(p[k] || "")}">
    <button type="button" class="copy-btn" data-copy-input="${k}">Copy</button></div>`).join("");
  renderKitResume();
  loadAnswers();
}
$("#personalFields").addEventListener("click", (e) => {
  const k = e.target.dataset.copyInput;
  if (k) copy($(`input[data-pkey="${k}"]`).value, e.target);
});
$("#savePersonal").onclick = async () => {
  const body = {};
  $$("#personalFields input").forEach((i) => (body[i.dataset.pkey] = i.value));
  await api("/api/personal", { method: "PUT", body });
  toast("Personal info saved.");
};
$("#kitResume").onchange = renderKitResume;

async function renderKitResume() {
  const rid = $("#kitResume").value;
  const body = $("#kitResumeBody");
  if (!rid) { body.innerHTML = `<div class="empty">Upload a resume on the Resumes tab.</div>`; return; }
  const r = await api(`/api/resumes/${rid}`);
  const p = r.profile || {};
  const exp = (p.experience || []).map((e) => {
    const dates = [e.start, e.end].filter(Boolean).join(" - ");
    const bullets = (e.bullets || []).map((b) => `• ${b}`).join("\n");
    const whole = `${e.title}\n${e.company}${e.location ? ", " + e.location : ""}\n${dates}\n${bullets}`;
    return `<div class="block">
      <div class="block-head"><div><strong>${esc(e.title)}</strong><span class="muted">${esc(e.company)} · ${esc(dates)}</span></div>${copyBtn(whole, "Copy all")}</div>
      <div class="chips">${copyBtn(e.title, "Title")}${copyBtn(e.company, "Company")}${copyBtn(e.location, "Location")}
        ${copyBtn(e.start, "Start")}${copyBtn(e.end, "End")}${copyBtn((e.bullets || []).join("\n"), "Description")}</div>
      ${(e.bullets || []).map((b) => `<div class="line"><span>${esc(b)}</span>${copyBtn(b)}</div>`).join("")}
    </div>`;
  }).join("");
  const edu = (p.education || []).map((e) => `<div class="block">
      <div class="block-head"><div><strong>${esc(e.school)}</strong><span class="muted">${esc(e.degree)} ${esc(e.field)} · ${esc(e.end)}</span></div></div>
      <div class="chips">${copyBtn(e.school, "School")}${copyBtn(e.degree, "Degree")}${copyBtn(e.field, "Major")}
        ${copyBtn(e.start, "Start")}${copyBtn(e.end, "End / grad")}${e.gpa ? copyBtn(e.gpa, "GPA " + e.gpa) : ""}</div></div>`).join("");
  const proj = (p.projects || []).map((pr) => `<div class="line"><span><b>${esc(pr.name)}</b>: ${esc(pr.description)}</span>
      ${copyBtn(`${pr.name}: ${pr.description}`)}</div>`).join("");
  body.innerHTML = `
    <div class="actions" style="margin-bottom:10px">
      <a href="/api/resumes/${rid}/file" download><button type="button" class="primary small">Download resume file</button></a>
      ${copyBtn(r.raw_text, "Copy full resume text")}
      ${copyBtn((p.skills || []).join(", "), "Copy skills")}
      ${p.summary ? copyBtn(p.summary, "Copy summary") : ""}
    </div>
    <h3>Experience</h3>${exp || `<p class="muted">None parsed. Edit on the Resumes tab.</p>`}
    <h3>Education</h3>${edu || `<p class="muted">None parsed.</p>`}
    ${proj ? `<h3>Projects</h3><div class="block">${proj}</div>` : ""}
    <h3>Skills</h3><div class="chips">${(p.skills || []).map((s) => `<button class="chip" data-copy="${esc(s)}">${esc(s)}</button>`).join("")}</div>`;
}

async function loadAnswers() {
  const list = await api("/api/answers");
  $("#answersList").innerHTML = list.map((a) => `<div class="answer" data-aid="${a.id}">
      <div class="row-between"><input value="${esc(a.label)}" data-alabel style="font-weight:600">
        <div class="row-wrap"><button class="copy-btn" data-copy-answer>Copy</button><button class="small" data-asave>Save</button>
        <button class="small danger" data-adel>✕</button></div></div>
      <textarea data-atext>${esc(a.text)}</textarea></div>`).join("") ||
    `<div class="muted">Store answers to the questions every application asks.</div>`;
}
$("#answersList").addEventListener("click", async (e) => {
  const box = e.target.closest(".answer");
  if (!box) return;
  const id = Number(box.dataset.aid);
  if ("copyAnswer" in e.target.dataset) copy($("[data-atext]", box).value, e.target);
  if ("asave" in e.target.dataset) {
    await api("/api/answers", { method: "POST", body: { id, label: $("[data-alabel]", box).value, text: $("[data-atext]", box).value } });
    toast("Saved.");
  }
  if ("adel" in e.target.dataset && confirm("Delete this answer?")) { await api(`/api/answers/${id}`, { method: "DELETE" }); loadAnswers(); }
});
$("#addAnswer").onclick = async () => {
  await api("/api/answers", { method: "POST", body: { label: "New question", text: "" } });
  loadAnswers();
};

// ---------------------------------------------------------------- resumes
async function loadResumes() {
  await refreshResumes();
  const full = await Promise.all(state.resumes.map((r) => api(`/api/resumes/${r.id}`)));
  $("#resumeList").innerHTML = full.length ? full.map((r) => `<div class="card resume-card" data-rid="${r.id}">
      <div class="row-between"><div><h2 style="margin:0">${esc(r.name)}</h2>
        <small>${esc(r.filename)} · parsed by ${esc(r.parsed_by)} · ${(r.profile.experience || []).length} jobs,
        ${(r.profile.skills || []).length} skills, ${r.profile.total_yoe || 0} yrs experience</small></div>
        <input data-rname value="${esc(r.name)}" style="width:200px"></div>
      <details><summary class="muted">Edit parsed profile (JSON)</summary>
        <textarea data-rjson style="min-height:300px">${esc(JSON.stringify(r.profile, null, 2))}</textarea></details>
      <div class="actions">
        <button class="primary small" data-rsave>Save changes</button>
        <button class="small" data-rreparse>Re-parse${state.settings.llm_active ? " with AI" : ""}</button>
        <button class="small" data-rexport>Export for any LLM to parse</button>
        <button class="small danger" data-rdel>Delete</button>
      </div></div>`).join("") : `<div class="empty">No resumes yet. Upload one for each kind of role you're targeting.</div>`;
}
$("#uploadForm").onsubmit = async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  $("#uploadStatus").innerHTML = `<span class="spinner"></span>Parsing...`;
  try {
    await api("/api/resumes", { method: "POST", body: fd });
    e.target.reset();
    $("#uploadStatus").textContent = "Done. Check the parsed profile below.";
    loadResumes();
  } catch (err) {
    $("#uploadStatus").innerHTML = `<span class="chip bad">${esc(err.message)}</span>`;
  }
};
$("#resumeList").addEventListener("click", async (e) => {
  const card = e.target.closest(".resume-card");
  if (!card) return;
  const rid = card.dataset.rid, d = e.target.dataset;
  try {
    if ("rsave" in d) {
      let profile;
      try { profile = JSON.parse($("[data-rjson]", card).value); } catch { return toast("That JSON isn't valid. Check for a missing comma or quote."); }
      await api(`/api/resumes/${rid}`, { method: "PUT", body: { name: $("[data-rname]", card).value, profile, parsed_by: "edited" } });
      toast("Saved.");
      loadResumes();
    }
    if ("rreparse" in d) {
      e.target.textContent = "Parsing...";
      await api(`/api/resumes/${rid}/reparse`, { method: "POST" });
      loadResumes();
    }
    if ("rexport" in d) {
      const out = await api(`/api/resumes/${rid}/export`, { method: "POST" });
      modal(`<h2>Resume export</h2><p><code>${esc(out.path)}</code> ${copyBtn(out.path, "Copy path")}</p>
        <p class="muted">Give <b>resume.txt</b> and <b>PROMPT.md</b> to your chatbot, then paste the JSON it returns into
        "Edit parsed profile" and save.</p><div class="actions"><button class="primary" id="openExport">Open folder</button></div>`);
      $("#openExport").onclick = () => api("/api/open_folder", { method: "POST", body: { path: out.path } });
    }
    if ("rdel" in d && confirm("Delete this resume?")) {
      await api(`/api/resumes/${rid}`, { method: "DELETE" });
      loadResumes();
    }
  } catch (err) { toast(err.message, 4000); }
});

// ---------------------------------------------------------------- settings
async function loadSettings() {
  const s = await api("/api/settings");
  state.settings = s;
  const f = $("#settingsForm");
  for (const [k, v] of Object.entries(s)) {
    const el = f.elements[k];
    if (!el) continue;
    if (el.type === "password") {
      el.value = "";
      el.placeholder = s[`${k}_set`] ? "•••••••• saved (leave blank to keep)" : "";
    } else el.value = v;
  }
  refreshHeader();
}
$("#settingsForm").onsubmit = async (e) => {
  e.preventDefault();
  const body = Object.fromEntries(new FormData(e.target).entries());
  await api("/api/settings", { method: "PUT", body });
  $("#settingsStatus").textContent = "Saved.";
  setTimeout(() => ($("#settingsStatus").textContent = ""), 2000);
  loadSettings();
};
$("#refreshBoards").onclick = async (e) => {
  e.target.disabled = true;
  e.target.textContent = "Refreshing...";
  try {
    const { task_id } = await api("/api/refresh", { method: "POST" });
    await waitTask(task_id);
    toast("Company boards refreshed.");
  } finally {
    e.target.disabled = false;
    e.target.textContent = "Refresh now";
    refreshHeader();
  }
};

// ---------------------------------------------------------------- boot
(async function boot() {
  await Promise.all([refreshResumes(), refreshHeader()]);
  state.settings = await api("/api/settings");
  setInterval(refreshHeader, 120000);
})();
