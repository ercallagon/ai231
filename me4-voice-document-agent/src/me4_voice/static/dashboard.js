"use strict";
// Swift ME4 dashboard: one conversation (typed + voice), background tasks, and service status.
// Talks only to its own server: /api/turn, /api/research, /api/jobs*, /api/status and /ws.

const $ = (id) => document.getElementById(id);
const VIEWS = ["conversation", "documents", "tasks", "system"];
const ACTIVE = new Set(["queued", "running", "awaiting_approval"]);
const ATTENTION = new Set(["interrupted", "failed", "cancelled"]);
const JOB_LABELS = { queued: "Queued", running: "Running", completed: "Completed", failed: "Failed",
  interrupted: "Interrupted: provider outcome unknown", cancelled: "Cancelled", awaiting_approval: "Needs your approval" };
const KIND_LABELS = { web_research: "Web research", site_task: "Site task", github_task: "GitHub task" };

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) if (child !== null && child !== undefined && child !== false) node.append(child);
  return node;
}

function store(fn) { try { return fn(window.localStorage); } catch { return null; } }
function ms(value) { return value === null || value === undefined ? "—" : `${Math.round(value)} ms`; }
function ago(seconds) {
  if (seconds < 60) return `${Math.max(0, Math.round(seconds))} s ago`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`;
  return `${Math.round(seconds / 3600)} h ago`;
}

async function api(url, body) {
  const options = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body) };
  const response = await fetch(url, options);
  let data = {};
  try { data = await response.json(); } catch { /* empty body */ }
  if (!response.ok) {
    const error = new Error(data.error || `Request failed (HTTP ${response.status}).`);
    error.status = response.status;
    throw error;
  }
  return data;
}

let speakerBusy = false;
async function refreshSpeaker(change) {
  if (speakerBusy) return;
  speakerBusy = true;
  const slider = $("speaker-volume"), mute = $("speaker-mute"), message = $("speaker-status");
  slider.disabled = mute.disabled = true;
  try {
    const state = await api("/api/speaker", change);
    slider.value = state.volume;
    $("speaker-level").textContent = state.volume + "%";
    mute.textContent = state.muted ? "Unmute" : "Mute";
    mute.dataset.muted = String(state.muted);
    slider.disabled = mute.disabled = false;
    message.textContent = state.muted ? "Speaker muted" : "";
  } catch (error) {
    slider.disabled = mute.disabled = true;
    message.textContent = error.message;
  } finally {
    speakerBusy = false;
  }
}
$("speaker-volume").addEventListener("change", (event) => refreshSpeaker({volume: Number(event.target.value)}));
$("speaker-mute").addEventListener("click", () => refreshSpeaker({muted: $("speaker-mute").dataset.muted !== "true"}));

/* ---------- Theme and navigation ---------- */
const theme = $("theme");
theme.value = store((s) => s.getItem("me4-theme")) || "system";
document.documentElement.dataset.theme = theme.value;
theme.addEventListener("change", () => {
  document.documentElement.dataset.theme = theme.value;
  store((s) => s.setItem("me4-theme", theme.value));
});

let currentView = "conversation";
function route(focus) {
  const wanted = location.hash.slice(1);
  currentView = VIEWS.includes(wanted) ? wanted : "conversation";
  for (const view of VIEWS) $(`view-${view}`).hidden = view !== currentView;
  for (const link of document.querySelectorAll("nav a[data-view]")) {
    if (link.dataset.view === currentView) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (currentView === "tasks") refreshJobs();
  if (currentView === "documents" || currentView === "system") refreshStatus();
  if (currentView === "documents") pollUpload();
  if (currentView === "system") refreshSpeaker();
  if (focus) {
    window.scrollTo(0, 0);
    $("main").focus({ preventScroll: true });
  }
}
window.addEventListener("hashchange", () => route(true));

/* ---------- Conversation log ---------- */
const log = $("log");

function showLog() {
  $("welcome").hidden = true;
  $("clear-log").hidden = false;
}

function scrollToLatest(node) { node.scrollIntoView({ block: "nearest" }); }

function userTurn(text, via) {
  showLog();
  const body = el("p", { class: "text", text });
  const li = el("li", { class: "turn user", "data-via": via },
    el("div", { class: "bubble" }, el("span", { class: "via", text: { voice: "Voice", earlier: "Earlier" }[via] || "Typed" }), body));
  log.append(li);
  scrollToLatest(li);
  return { li, set(textValue, interim) { body.textContent = textValue; body.classList.toggle("interim", Boolean(interim)); } };
}

const SOURCE_LABELS = { auto: "Swift", direct: "Swift", utility: "Local utility", documents: "Documents",
  web: "Web", combined: "Documents + web", clarify: "Swift", background: "Background · Web", task: "Task", data: "Table" };

function assistantTurn(source) {
  showLog();
  const status = el("span", { class: "status pending", text: "Working…" });
  const answer = el("p", { class: "answer" });
  const sources = el("div", { class: "sources" });
  const meta = el("div", { class: "meta" });
  const pill = el("span", { class: "pill", text: SOURCE_LABELS[source] });
  const li = el("li", { class: "turn assistant", "data-source": source },
    el("div", { class: "card" }, el("div", { class: "turn-head" }, pill, status),
      answer, sources, meta));
  log.append(li);
  scrollToLatest(li);
  return {
    li, pill, status, answer, sources, meta,
    pending(text) { status.className = "status pending"; status.textContent = text; },
    error(text) { status.className = "status error"; status.textContent = "Unavailable"; answer.textContent = text; },
    done() { scrollToLatest(li); },
  };
}

function statusText(kind, status) {
  if (status === "answered") {
    if (kind === "web") return "Verified web answer";
    if (kind === "data") return "Calculated from the source data";
    return kind === "direct" || kind === "utility" ? "Answered" : "Verified answer";
  }
  if (status === "abstained") return kind === "web" ? "No verified web answer" : "No verified answer";
  if (status === "no_speech") return "No speech recognised";
  if (status === "control") return "Voice control";
  return status === "error" ? "Unavailable" : status;
}

function docCitation(source) {
  const name = String(source.path || "").split("/").pop();
  const kind = { pixels: "visual reading of the original image", ocr: "text read by OCR" }[source.evidence_kind];
  return el("div", { class: "cite" }, el("div", { class: "loc", text: `${name} · ${source.locator}${kind ? ` · ${kind}` : ""}` }),
    source.quote ? el("blockquote", { text: source.quote }) : null);
}

function webCitation(source) {
  let url;
  try { url = new URL(source.url); } catch { return null; }
  if (url.protocol !== "https:" && url.protocol !== "http:") return null;
  const basis = { published: "Published", updated: "Updated", event: "Event date in the quote" }[source.date_basis] || "Dated";
  const when = source.date ? `${basis} ${source.date}` : "Undated source";
  return el("div", { class: "cite" }, el("a", { href: source.url, target: "_blank", rel: "noopener noreferrer", text: url.hostname, title: source.url }),
    el("div", { class: "ids", text: when }), el("blockquote", { text: source.quote }));
}

function citationList(sources) {
  const cards = (sources || []).map(source => source.url ? webCitation(source) : docCitation(source)).filter(Boolean);
  if (!cards.length) return null;
  return el("details", { class: "citation-list" },
    el("summary", { text: `${cards.length} source${cards.length === 1 ? "" : "s"}` }), ...cards);
}

function analysisDownload(label, filename, makeBlob) {
  const button = el("button", { class: "button", type: "button", text: label });
  button.addEventListener("click", () => {
    const url = URL.createObjectURL(makeBlob());
    const link = el("a", { href: url, download: filename });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  return button;
}

function renderAnswer(turn, kind, result) {
  kind = result.route || kind;
  turn.li.dataset.source = kind;
  turn.pill.textContent = SOURCE_LABELS[kind] || "Swift";
  turn.status.className = `status ${result.status}`;
  turn.status.textContent = result.status === "answered" && result.sources?.some(source => source.evidence_kind === "pixels")
    ? "Read from the original image" : statusText(kind, result.status);
  if (result.partial) turn.status.textContent = "Partially verified answer";
  turn.answer.textContent = result.answer || "";
  turn.sources.replaceChildren();
  const citations = citationList(result.sources);
  if (citations) turn.sources.append(citations);
  if (result.analysis_csv) {
    turn.sources.append(analysisDownload("Download complete CSV", "swift-analysis.csv",
      () => new Blob([result.analysis_csv], { type: "text/csv;charset=utf-8" })));
  }
  if (result.analysis_workbook) {
    turn.sources.append(analysisDownload("Download Excel workbook", "swift-analysis.xlsx",
      () => new Blob([Uint8Array.from(atob(result.analysis_workbook), c => c.charCodeAt(0))],
        { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" })));
  }
  for (const [format, content] of Object.entries(result.analysis_exports || {})) {
    const pdf = format === "pdf";
    if (!pdf && format !== "json") continue;
    turn.sources.append(analysisDownload(`Download ${format.toUpperCase()}`, `swift-analysis.${format}`,
      () => new Blob([pdf ? Uint8Array.from(atob(content), c => c.charCodeAt(0)) : content],
        { type: pdf ? "application/pdf" : "application/json" })));
  }
  if (result.task) {
    turn.sources.append(el("div", { class: "cite" }, el("a", { href: "#tasks", text: `Follow task ${result.task.id} in Tasks` })));
    if (result.task.kind === "web_research") watchResearch(turn, result.task);
    refreshJobs();
  }
}

function externalLink(href) {
  try {
    const url = new URL(href);
    if (url.protocol === "https:" || url.protocol === "http:") return el("a", { href, target: "_blank", rel: "noopener noreferrer", text: href });
  } catch { /* not a URL */ }
  return null;
}

// A consequential plan waits here: the person sees every write before it happens.
function approvalPanel(job) {
  const plan = job.approval.plan;
  const panel = el("div", { class: "approval" }, el("span", { class: "small-label", text: "APPROVAL NEEDED" }),
    el("p", { text: `GitHub account ${plan.owner} · ${plan.visibility} repository ${plan.repository}` }),
    el("ul", {}, ...plan.actions.map((action) => el("li", { text: action }))),
    el("p", { class: "ids", text: `Files: ${plan.files.join(", ")}` }));
  const decide = (approve) => async () => {
    for (const b of panel.querySelectorAll("button")) b.disabled = true;
    try {
      await api(`/api/jobs/${encodeURIComponent(job.id)}/approval`, { approval_id: job.approval.id, approve });
      $("jobs-err").textContent = "";
    } catch (error) { $("jobs-err").textContent = error.message; }
    refreshJobs();
  };
  const approve = el("button", { class: "button primary", type: "button", text: "Approve and publish" });
  const reject = el("button", { class: "button", type: "button", text: "Reject" });
  approve.addEventListener("click", decide(true));
  reject.addEventListener("click", decide(false));
  panel.append(el("div", { class: "actions" }, approve, reject));
  return panel;
}

/* ---------- Server-held conversation context ---------- */
// The server keeps the last turns per conversation; this page only remembers the ID, so a reload or a
// reconnect resumes the same follow-up context, including corrected and interrupted turns.
function newConversationId() {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}
let conversationId = store((s) => s.getItem("me4-conversation"));
if (!/^[0-9a-f]{32}$/.test(conversationId || "")) {
  conversationId = newConversationId();
  store((s) => s.setItem("me4-conversation", conversationId));
}

function usageCost(result) {
  if (typeof result.cost_usd === "number") {  // the server's total over every model call of the turn
    const credits = result.search_credits
      ? `${result.search_credits} search credit${result.search_credits === 1 ? "" : "s"}` : "";
    return [result.cost_usd ? `$${result.cost_usd.toFixed(5)}` : "", credits].filter(Boolean).join(" · ");
  }
  const costs = [result.routing_usage?.cost, result.usage?.cost, result.usage?.openrouter?.cost];
  const total = costs.filter((c) => typeof c === "number").reduce((a, b) => a + b, 0);
  return total ? `$${total.toFixed(5)}` : "";
}

// Route, server latency, local evidence and provider usage for one answer.
function turnMeta(result, prefix) {
  const t = result.timings || {};
  return [prefix, result.route ? `route ${result.route}` : "",
    t.answer_ms != null ? `${ms(t.answer_ms)} on the server` : "",
    t.routing_ms != null ? `routing ${ms(t.routing_ms)}` : "",
    result.document_matches ? `${result.document_matches} matching file${result.document_matches === 1 ? "" : "s"}` : "",
    result.fallback ? "answered from documents (web unavailable)" : "",
    result.escalated_from ? `retried in steps after ${result.escalated_from}` : "",
    Array.isArray(result.tools) && result.tools.length
      ? "tools " + result.tools.map((t) => t.name.replaceAll("_", " ") + (t.ok ? "" : " (refused)")).join(", ")
      : "",
    result.web_available === false && (result.route === "web" || result.route === "combined")
      ? "web research not configured" : "",
    usageCost(result)].filter(Boolean).join(" · ");
}

async function restoreConversation() {
  try {
    const view = await api(`/api/conversations/${conversationId}`);
    for (const turn of view.turns) {
      userTurn(turn.user, "earlier");
      const reply = assistantTurn(turn.route || "auto");
      reply.status.className = `status ${turn.status === "answered" ? "answered" : "abstained"}`;
      reply.status.textContent = turn.status === "interrupted" ? "Interrupted" : statusText(turn.route, turn.status);
      reply.answer.textContent = turn.swift || (turn.status === "interrupted" ? "Interrupted before the reply was heard." : "");
      reply.meta.textContent = "Restored from the server · follow-ups use this context";
      if (turn.task?.kind === "web_research") {
        watchResearch(reply, turn.task);
        api(`/api/jobs/${encodeURIComponent(turn.task.id)}`).then((job) => followJob(reply, job)).catch(() => {});
      }
    }
  } catch { /* the conversation starts fresh */ }
}

$("clear-log").addEventListener("click", () => {
  fetch(`/api/conversations/${conversationId}`, { method: "DELETE" }).catch(() => {});
  conversationId = newConversationId();
  store((s) => s.setItem("me4-conversation", conversationId));
  log.replaceChildren();
  jobTurns.clear();
  $("welcome").hidden = false;
  $("clear-log").hidden = true;
});

/* ---------- Typed questions ---------- */
const question = $("question"), domain = $("domain"), webButton = $("web-mode");
let webResearch = false, composerBusy = false;

webButton.addEventListener("click", () => {
  webResearch = !webResearch;
  webButton.setAttribute("aria-pressed", String(webResearch));
  $("web-options").hidden = !webResearch;
  question.placeholder = webResearch ? "Ask a public web question…" : "Ask Swift…";
  question.focus();
});

question.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  $("composer").requestSubmit();
});

function setBusy(busy) {
  composerBusy = busy;
  $("ask").disabled = busy;
  webButton.disabled = busy;
  $("ask-background").disabled = busy || !jobsEnabled;
}

function readQuestion() {
  const text = question.value.trim();
  if (!text) {
    $("err").textContent = "Type a question first.";
    question.focus();
    return null;
  }
  $("err").textContent = "";
  return text;
}

$("composer").addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = readQuestion();
  if (text === null || $("ask").disabled) return;
  const web = webResearch;
  userTurn(text, "typed");
  const turn = assistantTurn(web ? "web" : "auto");
  turn.pending(web ? "Searching the web…" : "Answering…");
  question.value = "";
  setBusy(true);
  const started = performance.now();
  try {
    const result = web
      ? await api("/api/research", { question: text, domain: domain.value.trim() })
      : await api("/api/turn", { question: text, conversation_id: conversationId });
    renderAnswer(turn, web ? "web" : "auto", result);
    turn.meta.textContent = turnMeta(result, `Typed · ${ms(performance.now() - started)} in browser`);
  } catch (error) {
    turn.error(error.message);
  } finally {
    setBusy(false);
    turn.done();
    question.focus();
  }
});

/* ---------- Background jobs ---------- */
const jobTurns = new Map(); // job id -> conversation turn that is following it
let jobs = [], jobFilter = "all", jobsTimer = null, jobsEnabled = true;

$("ask-background").addEventListener("click", async () => {
  const text = readQuestion();
  if (text === null || $("ask-background").disabled) return;
  userTurn(text, "typed");
  const turn = assistantTurn("background");
  turn.pending("Submitting…");
  question.value = "";
  setBusy(true);
  try {
    const job = await api("/api/jobs", { question: text, domain: domain.value.trim() });
    watchResearch(turn, job);
  } catch (error) {
    turn.error(error.message);
  } finally {
    setBusy(false);
    refreshJobs();
  }
});

function watchResearch(turn, job) {
  jobTurns.set(job.id, turn);
  turn.li.dataset.jobRef = job.id;
  followJob(turn, job);
}

function followJob(turn, job) {
  if (job.updated_at != null) {
    if (turn.jobUpdated >= job.updated_at) return;
    turn.jobUpdated = job.updated_at;
  }
  if (job.status === "completed" && job.result) {
    renderAnswer(turn, "web", job.result);
  } else {
    turn.status.className = `status ${job.status}`;
    turn.status.textContent = JOB_LABELS[job.status] || job.status;
    if (ATTENTION.has(job.status)) turn.answer.textContent = "Open Tasks to inspect or retry this job.";
  }
  turn.meta.replaceChildren(`Background job ${job.id} · `, el("a", { href: "#tasks", text: "View in Tasks" }));
}

function jobCard(job) {
  const status = el("span", { class: `pill ${job.status === "completed" ? "ok" : ATTENTION.has(job.status) ? "bad" : "active"}`,
    text: JOB_LABELS[job.status] || job.status });
  const ids = [job.id, job.request.repository ? `repo ${job.request.repository}${job.request.publish ? " · publish" : " · local"}` : "",
    job.request.base_task ? `edits ${job.request.base_task}` : "", job.request.domains && job.request.domains.length ? `domain ${job.request.domains.join(", ")}` : "",
    job.reason || "", job.runs > 1 ? `${job.runs} runs` : "", job.search_stored && job.status !== "completed" ? "search stored" : ""]
    .filter(Boolean).join(" · ");
  const card = el("article", { class: "job", "data-id": job.id, "data-status": job.status, "data-updated": String(job.updated_at) },
    el("div", { class: "turn-head" }, el("span", { class: "small-label", text: (KIND_LABELS[job.kind] || job.kind).toUpperCase() }), status),
    el("p", { class: "question", text: job.title || job.request.question || job.request.goal || "" }),
    el("div", { class: "ids", text: ids }));
  if (job.steps && job.steps.length) {
    card.append(el("ol", { class: "steps" }, ...job.steps.map((step) =>
      el("li", { "data-status": step.status, text: [step.step.replaceAll("_", " "), step.status,
        step.elapsed_ms != null ? ms(step.elapsed_ms) : "", step.attempts > 1 ? `${step.attempts} attempts` : ""]
        .filter(Boolean).join(" · ") }))));
  }
  if (job.error && job.status !== "completed") {
    card.append(el("p", { class: "job-error", text: `${job.error.code.replaceAll("_", " ")}${job.error.step ? ` at ${job.error.step}` : ""}: ${job.error.message}` }));
  }
  if (job.status === "awaiting_approval" && job.approval) card.append(approvalPanel(job));
  if (job.result && job.kind === "site_task") {
    const r = job.result;
    const result = el("div", { class: "result" },
      el("div", { class: "status answered", text: r.url ? "Published and verified" : "Built and tested" }),
      el("p", { class: "answer", text: r.answer || "" }),
      r.url ? el("div", { class: "sources" }, el("div", { class: "cite" }, externalLink(r.url))) : null,
      el("div", { class: "ids", text: [r.tests ? `${r.tests.files} file(s) · checks ${r.tests.passed ? "passed" : "failed"}`
        + (r.tests.checks_run ? ` · ${r.tests.checks_passed}/${r.tests.checks_run} behaviour checks` : "")
        + (r.tests.browser ? " · loaded in headless Chromium" : " · browser check not configured") : "",
        r.source ? `edited ${r.source.repository} from ${String(r.source.commit).slice(0, 7)} (read via ${r.source.backend}; ${r.source.kept.length} other file(s) left as they are)` : "",
        r.receipts ? `writes via ${[r.receipts.repository.backend, r.receipts.push.backend].join(" / ")} · commit ${String(r.receipts.push.commit).slice(0, 7)}`
          + (r.receipts.push.changed ? ` · changed ${r.receipts.push.changed.join(", ") || "nothing"}` : "") : ""]
        .filter(Boolean).join(" · ") }));
    if (Array.isArray(r.artifacts) && r.artifacts.length) result.append(artifactList(r.artifacts));
    card.append(result);
  } else if (job.result) {
    const result = el("div", { class: "result" },
      el("div", { class: `status ${job.result.status}`, text: statusText("web", job.result.status) }),
      el("p", { class: "answer", text: job.result.answer || "" }),
      citationList(job.result.sources));
    if (Array.isArray(job.result.artifacts) && job.result.artifacts.length) result.append(artifactList(job.result.artifacts));
    card.append(result);
  }
  const actions = el("div", { class: "actions" });
  if (ATTENTION.has(job.status)) {
    const retry = el("button", { class: "button", type: "button", text: "Retry" });
    retry.addEventListener("click", async () => {
      retry.disabled = true;
      try { await api(`/api/jobs/${encodeURIComponent(job.id)}/retry`, {}); $("jobs-err").textContent = ""; }
      catch (error) { $("jobs-err").textContent = error.message; }
      refreshJobs();
    });
    actions.append(retry);
  }
  if (ACTIVE.has(job.status)) {
    const cancel = el("button", { class: "button", type: "button",
      text: job.cancel_requested ? "Cancelling at the next step…" : "Cancel" });
    cancel.disabled = job.cancel_requested;
    cancel.addEventListener("click", async () => {
      cancel.disabled = true;
      try { await api(`/api/jobs/${encodeURIComponent(job.id)}/cancel`, {}); $("jobs-err").textContent = ""; }
      catch (error) { $("jobs-err").textContent = error.message; }
      refreshJobs();
    });
    actions.append(cancel);
  }
  if (job.status === "completed" || ATTENTION.has(job.status)) {
    const action = job.archived_at ? "restore" : "archive";
    const button = el("button", { class: "button", type: "button", text: job.archived_at ? "Restore" : "Archive" });
    button.addEventListener("click", async () => {
      button.disabled = true;
      try { await api(`/api/jobs/${encodeURIComponent(job.id)}/${action}`, {}); }
      catch (error) { $("jobs-err").textContent = error.message; button.disabled = false; return; }
      refreshJobs();
    });
    actions.append(button);
  }
  if (actions.childElementCount) card.append(actions);
  const events = el("details", { class: "events" }, el("summary", { text: "Event log" }), el("ol"));
  events.addEventListener("toggle", async () => {
    if (!events.open) return;
    try {
      const full = await api(`/api/jobs/${encodeURIComponent(job.id)}`);
      const start = full.created_at;
      events.querySelector("ol").replaceChildren(...full.events.map((e) =>
        el("li", { text: `${e.event.replaceAll("_", " ")} · +${(e.at - start).toFixed(1)} s` })));
    } catch (error) { events.querySelector("ol").replaceChildren(el("li", { text: error.message })); }
  });
  card.append(events);
  return card;
}

// Coding tasks (next milestone) will return artifacts; render them generically when present.
function artifactList(artifacts) {
  return el("div", { class: "artifacts" }, el("span", { class: "small-label", text: "ARTIFACTS" }),
    el("ul", {}, ...artifacts.map((a) => el("li", {}, a.url && a.url.startsWith("/")
      ? el("a", { href: a.url, target: "_blank", rel: "noopener noreferrer", text: a.name || a.url })
      : el("span", { text: a.name || "artifact" })))));
}

function matchesFilter(job) {
  if (jobFilter === "active") return ACTIVE.has(job.status);
  if (jobFilter === "attention") return ATTENTION.has(job.status);
  if (jobFilter === "done") return job.status === "completed";
  return true;
}

function renderJobs() {
  const container = $("jobs");
  const visible = (jobFilter === "archived" ? archivedJobs : jobs).filter(matchesFilter);
  const existing = new Map([...container.children].map((card) => [card.dataset.id, card]));
  const cards = visible.map((job) => {
    const card = existing.get(job.id);
    return card && card.dataset.updated === String(job.updated_at) ? card : jobCard(job); // keep open event logs
  });
  container.replaceChildren(...cards);
  $("jobs-empty").hidden = visible.length > 0 || !jobsEnabled;

  const active = jobs.filter((job) => ACTIVE.has(job.status)).length;
  $("nav-active").hidden = active === 0;
  $("nav-active").textContent = String(active);
  const recent = jobs.slice(0, 6);
  $("activity-list").replaceChildren(...recent.map((job) => el("li", {},
    el("span", { class: `dot ${job.status}`, "aria-hidden": "true" }),
    el("span", { class: "q", text: job.title || job.request.question || job.id, title: job.request.question || job.request.goal || "" }),
    el("span", { class: "s", text: `${KIND_LABELS[job.kind] || job.kind} · ${JOB_LABELS[job.status] || job.status}` }))));
  $("activity-empty").hidden = recent.length > 0;
  for (const job of jobs) if (jobTurns.has(job.id)) followJob(jobTurns.get(job.id), job);
}

function disableJobs(message) {
  jobsEnabled = false;
  $("clear-finished-tasks").disabled = true;
  clearTimeout(jobsTimer);
  $("ask-background").disabled = true;
  $("ask-background").title = message;
  $("jobs-err").textContent = message;
  $("activity-empty").textContent = "Background tasks are not enabled on this server.";
  $("activity-empty").hidden = false;
}

let archivedJobs = [];

async function refreshJobs() {
  clearTimeout(jobsTimer);
  if (!jobsEnabled) return;
  try {
    const [current, archive] = await Promise.all([
      api("/api/jobs"), jobFilter === "archived" ? api("/api/jobs?archived=1") : Promise.resolve(null)
    ]);
    jobs = current.jobs;
    if (archive) archivedJobs = archive.jobs;
    jobsEnabled = true;
    $("jobs-err").textContent = "";
    $("ask-background").disabled = composerBusy;
    renderJobs();
  } catch (error) {
    if (error.status === 503) return disableJobs(error.message); // not enabled: stop polling
    $("jobs-err").textContent = "Tasks unavailable. Retrying…";
  }
  const busy = jobs.some((job) => ACTIVE.has(job.status));
  jobsTimer = setTimeout(refreshJobs, busy ? 1000 : 5000);
}

$("clear-finished-tasks").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    await api("/api/jobs/archive-finished", {});
    await refreshJobs();
  } catch (error) {
    $("jobs-err").textContent = error.message;
  } finally {
    button.disabled = !jobsEnabled;
  }
});

for (const chip of document.querySelectorAll(".chip[data-filter]")) {
  chip.addEventListener("click", () => {
    jobFilter = chip.dataset.filter;
    for (const other of document.querySelectorAll(".chip[data-filter]")) other.setAttribute("aria-pressed", String(other === chip));
    if (jobFilter === "archived") refreshJobs();
    else renderJobs();
  });
}

/* ---------- Service status ---------- */
let lastStatus = null, statusCurrent = false, socketState = "connecting", lastDevices = null;

function setDot(service, level, text) {
  const item = document.querySelector(`.service-dots [data-service="${service}"]`);
  item.querySelector(".dot").className = `dot ${level}`;
  item.querySelector(".state").textContent = `: ${text}`;
  item.title = text;
}

function serviceCard(title, level, label, rows) {
  return el("section", { class: "panel service", "data-service": title },
    el("h2", {}, el("span", { text: title }), el("span", { class: `pill ${level}`, text: label })),
    el("dl", {}, ...rows.flatMap(([k, v]) => [el("dt", { text: k }), el("dd", { text: String(v) })])));
}

function renderStatus() {
  const s = lastStatus;
  setDot("voice", socketState === "connected" ? "ok" : socketState === "connecting" ? "" : "warn",
    socketState === "connected" ? "voice controls connected" : `voice controls ${socketState}`);
  $("status-note").textContent = statusCurrent ? "Provider configuration shows whether a key is present."
    : s ? "Status request failed. Showing the last successful check." : "Waiting for server status.";
  if (!statusCurrent) {
    setDot("documents", "warn", "document status unavailable");
    setDot("worker", "warn", "worker status unavailable");
    $("index-state").textContent = s ? "Last known" : "Waiting for server";
    $("index-state").className = "pill warn";
  }
  if (!s) return;
  const docs = s.documents;
  const worker = s.jobs.worker;
  const indexState = docs.available ? docs.state.charAt(0).toUpperCase() + docs.state.slice(1) : "Unavailable";
  const coverage = docs.available && docs.passages ? "ok" : "bad";
  if (statusCurrent) {
    setDot("documents", coverage, docs.available ? `${docs.passages} passages from ${docs.files} files` : "index unavailable");
    setDot("worker", !s.jobs.enabled ? "" : worker && worker.running ? "ok" : "warn",
      !s.jobs.enabled ? "background jobs disabled" : worker && worker.running ? "worker running" : "worker not running");
    $("index-state").textContent = indexState;
    $("index-state").className = `pill ${coverage}`;
  }
  $("index-files").textContent = docs.available ? docs.files : "—";
  $("index-passages").textContent = docs.available ? docs.passages : "—";
  $("index-name").textContent = docs.available ? docs.name : "—";
  $("index-archive").textContent = docs.available ? docs.archive || "Initial index" : "—";
  $("index-retrieval").textContent = docs.available
    ? `Text search: ${docs.text_ready ? "ready" : "not ready"} · Hybrid: ${docs.hybrid_ready ? "ready" : "indexing / unavailable"}` : "—";

  const counts = s.jobs.counts || {};
  $("services").replaceChildren(
    serviceCard("Documents", coverage, indexState,
      docs.available ? [["Index", docs.name], ["Files", docs.files], ["Passages", docs.passages], ["Retrieval", docs.retrieval.toUpperCase()]]
        : [["Index", "Could not be read"]]),
    serviceCard("Voice", socketState === "connected" ? "ok" : "warn", socketState === "connected" ? "Connected" : socketState,
      [["Speech", `${s.speech.provider} · ${s.speech.stt} / ${s.speech.tts}`], ["Keyterms", s.speech.keyterms],
        ["ASR MCP", s.speech.mcp?.asr.state || "—"], ["TTS MCP", s.speech.mcp?.tts.state || "—"],
        ["Hey Swift", s.speech.handsfree?.available ? s.speech.handsfree.state : "Unconfigured"],
        ["Voice clients", s.speech.voice_clients],
        ["Audio", s.speech.mode !== "pi" ? "Browser devices" : s.speech.handsfree?.duplex
          ? "Pi microphone with echo control · speech interrupts replies" : "Pi USB microphone and speaker"]]),
    serviceCard("Document answers", s.answers.configured ? "ok" : "bad", s.answers.configured ? "Configured" : "Missing key",
      [["Model", s.answers.model], ["Route", "OpenRouter"]]),
    serviceCard("Web research", s.web.configured ? "ok" : "bad", s.web.configured ? "Configured" : "Missing key",
      [["Search", s.web.provider], ["Quotes", "Verified against retrieved text"],
        ["Without a key", "Swift says so, or answers from cited documents"]]),
    serviceCard("Provider spend", s.spend ? "ok" : "", s.spend ? `$${s.spend.today.cost_usd.toFixed(4)} today` : "Unavailable",
      s.spend ? [["Turns today", s.spend.today.turns], ["Search credits today", s.spend.today.search_credits],
        ["Last 7 days", `$${s.spend.last_7_days.cost_usd.toFixed(4)} · ${s.spend.last_7_days.search_credits} credits · ${s.spend.last_7_days.turns} turns`],
        ["Counted", "OpenRouter and Tavily usage each answer reports"]] : [["Spend", "Unavailable"]]),
    serviceCard("Conversation context", s.context ? "ok" : "", s.context?.durable ? "Durable" : "This server run",
      s.context ? [["Conversations", s.context.conversations], ["Turns held", s.context.turns],
        ["Kept per conversation", s.context.keep_turns], ["Expires after", `${Math.round(s.context.ttl_s / 3600)} h`]]
        : [["Context", "Unavailable"]]),
    serviceCard("Background worker", !s.jobs.enabled ? "" : worker && worker.running ? "ok" : "warn",
      !s.jobs.enabled ? "Disabled" : worker && worker.running ? "Running" : "Not running",
      s.jobs.enabled ? [["Last heartbeat", worker && worker.last_heartbeat_s !== null ? ago(worker.last_heartbeat_s) : "never"],
        ["Active", (counts.queued || 0) + (counts.running || 0)], ["Completed", counts.completed || 0],
        ["Needs attention", (counts.interrupted || 0) + (counts.failed || 0)], ["Cancelled", counts.cancelled || 0]]
        : [["Enable", "Start the server with --jobs-db and run the worker"]]),
    serviceCard("Actions", !s.actions?.enabled ? "" : s.actions.github.configured ? "ok" : "warn",
      !s.actions?.enabled ? "Disabled" : s.actions.github.configured ? "GitHub ready" : "Local only",
      s.actions ? [["GitHub", s.actions.github.configured ? `Configured · writes via ${s.actions.github.writes === "mcp" ? "GitHub MCP" : "REST"}`
          : s.actions.github.error ? s.actions.github.error.replaceAll("_", " ") : "No credential: sites stay local"],
        ["Approval", s.access.token_required ? "A signed-in typed request authorizes its own steps; spoken requests and deletions wait for one approval in Tasks"
          : "Every repository, commit or Pages write waits for approval in Tasks"],
        ["Browser check", s.actions.chromium ? "Headless Chromium, no network" : "Static checks only"],
        ["Tools", s.actions.tools.filter((t) => t.available).length + " of " + s.actions.tools.length + " available"]]
        : [["Actions", "Unavailable"]]),
    devicesCard(lastDevices),
    servicesCard(s.services),
    serviceCard("Access", s.access.token_required ? "ok" : "", s.access.token_required ? "Token required" : "Local only",
      [["Clients", s.access.token_required ? "Every request needs the shared token" : "Bound to this computer"]]),
  );
}

function servicesCard(v) {
  if (!v || (!v.configured && !v.error)) {
    return serviceCard("Connected services", "", "None", [["Add", "List MCP services (for example Home Assistant) in ~/ai231/me4-voice-document-agent/var/config/mcp-services.json"]]);
  }
  if (v.error) return serviceCard("Connected services", "warn", "Config error", [["File", v.error]]);
  const up = v.services.filter((x) => x.connected).length;
  return serviceCard("Connected services", up === v.services.length ? "ok" : "warn", `${up} of ${v.services.length} connected`,
    v.services.map((x) => [x.label, x.connected ? `${x.tools.length} tool(s) via MCP ${x.transport}` : `Unavailable${x.error ? ` (${x.error})` : ""}`]));
}

function devicesCard(d) {
  if (!d) return serviceCard("Devices", "", "Unknown", [["State", "Not reported by this server"]]);
  const unavailable = d.backend.includes("unavailable");
  const timers = d.schedules.map((t) => t.kind === "timer" ? `Timer, ${ago(t.left_s).replace(" ago", "")} left` : `Alarm ${t.label}`);
  const last = d.recent[0];
  return serviceCard("Devices", unavailable ? "bad" : d.backend === "pi" ? "ok" : "",
    unavailable ? "Pi unavailable" : d.backend === "pi" ? "Pi GPIO" : "Simulated",
    [["Light", d.light.on ? `${d.light.color} · ${d.light.brightness}%` : "Off"], ["Display", d.display === null ? "—" : d.display.trim() ? d.display.slice(0, 2) + ":" + d.display.slice(2) : "blank"],
      ["Timers and alarms", timers.join("; ") || "None"],
      ...(d.missed.length ? [["Missed while stopped", d.missed.map((m) => `${m.label} ${m.kind}`).join("; ")]] : []),
      ...(d.fired.length ? [["Finished", d.fired.at(-1).text]] : []),
      ["Reminders", d.reminders.length ? d.reminders.map((r) => r.text).join("; ") : "None"],
      ["Music", d.media.configured ? "Spotify Connect" : "Not configured"],
      ["Calls, messages", "Not set up"],
      ["Last action", last ? (last.status === "done" ? last.summary : `Failed: ${last.summary}`) : "None yet"]]);
}

async function refreshStatus() {
  try {
    lastStatus = await api("/api/status");
    lastDevices = await api("/api/devices").catch(() => null);
    statusCurrent = true;
    $("upload-panel").hidden = !lastStatus.documents.uploads_enabled;
    $("document-manager").hidden = !lastStatus.documents.inventory_enabled;
    const captionBudget = lastStatus.documents.caption_budget_usd || 0;
    $("visual-caption-option").hidden = !captionBudget;
    $("visual-caption-budget").textContent = `$${captionBudget}`;
    if (currentView === "documents" && !uploadTimer && !uploadPolling) pollUpload();
    if (currentView === "documents") pollManagedDocuments();
    const mode = lastStatus.speech.mode || "browser";
    handsfreeButton.hidden = mode !== "pi" || !lastStatus.speech.handsfree?.available;
    if (voiceMode === null) {
      voiceMode = mode;
      $("voice-hint").textContent = mode === "pi"
        ? "Wait for Listening, then speak near the Pi."
        : "Hold to ask Swift. Release when finished.";
      connect();
    } else if (voiceMode !== mode) {
      location.reload();
    }
  } catch (error) {
    statusCurrent = false;
    if (error.status === 401) location.assign("/");
  }
  renderStatus();
}
$("refresh-status").addEventListener("click", () => { refreshStatus(); refreshSpeaker(); });
$("refresh-documents").addEventListener("click", () => { refreshStatus(); pollUpload(); });

/* ---------- Incremental per-file document management ---------- */
const managedFile = $("document-file");
let managedTimer = null, managedPolling = false, managedBusy = false;
function formatBytes(bytes) {
  if (bytes === null || bytes === undefined) return "Unavailable";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KiB", "MiB", "GiB"];
  let size = bytes, unit = -1;
  do { size /= 1024; unit++; } while (size >= 1024 && unit < units.length - 1);
  return `${size.toFixed(size >= 10 ? 0 : 1)} ${units[unit]}`;
}

function renderManagedDocuments(data) {
  const files = data.files || [], task = data.task || {}, summary = data.summary || {};
  $("document-add").hidden = !data.can_add;
  $("document-action").hidden = !data.can_remove;
  const busy = ["receiving", "running"].includes(task.state) || managedBusy;
  $("add-document").disabled = busy || !data.can_add || !managedFile.files.length;
  $("document-operation").textContent = task.state === "running" || task.state === "receiving"
    ? `${task.operation === "remove" ? "Removing" : "Indexing"} ${task.name || "documents"} · ` +
      `native ${summary.native_done || 0}/${summary.native_total || 0} · ` +
      `OCR ${summary.ocr_done || 0}/${summary.files || 0} complete · ` +
      `vectors ${summary.vectors || 0}/${summary.embeddable || 0} (${summary.vector_percent || 0}%)`
    : `${files.length} file${files.length === 1 ? "" : "s"} · ` +
      `Text search ${summary.text_ready ? "ready" : "not ready"} · ` +
      `Hybrid search ${summary.hybrid_ready ? "ready" : "not ready"}`;
  const progress = $("document-progress");
  progress.hidden = !busy;
  if (busy) {
    const native = summary.native_total
      ? (summary.native_total - summary.native_pending) / summary.native_total : 1;
    const ocr = summary.files ? (summary.files - summary.ocr_pending) / summary.files : 1;
    const vectors = (summary.vector_percent || 0) / 100;
    progress.value = task.state === "receiving" ? 0
      : summary.native_pending > 0 ? Math.round(33 * native)
      : summary.ocr_pending > 0 ? Math.round(33 + 33 * ocr)
        : Math.round(66 + 34 * vectors);
  }
  const taskError = task.error;
  $("document-manager-error").textContent = taskError || data.error || "";
  const rows = files.map((file) => {
    const detail = file.error ? el("div", { class: "document-error", text: `Error: ${file.error}` }) : null;
    const remove = el("button", { class: "button", type: "button", text: "Remove", disabled: busy,
      "aria-label": `Remove ${file.name}` });
    remove.addEventListener("click", () => removeManagedDocument(file.name));
    return el("tr", {},
      el("td", {}, el("strong", { text: file.name }), detail),
      el("td", { text: formatBytes(file.size) }),
      el("td", { text: file.status }),
      data.can_remove ? el("td", {}, remove) : null);
  });
  if (!rows.length) rows.push(el("tr", {}, el("td", { colspan: "4", class: "muted", text: "No indexed files." })));
  $("document-list").replaceChildren(...rows);
}

async function pollManagedDocuments() {
  if (managedPolling || currentView !== "documents" || !lastStatus?.documents.inventory_enabled) return;
  managedPolling = true;
  try {
    const response = await fetch("/api/documents");
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `Document list unavailable (HTTP ${response.status}).`);
    renderManagedDocuments(data);
    const busy = ["receiving", "running"].includes(data.task?.state);
    clearTimeout(managedTimer);
    managedTimer = busy ? setTimeout(pollManagedDocuments, 900) : null;
  } catch (error) {
    $("document-operation").textContent = "Document list unavailable.";
    $("document-manager-error").textContent = error.message;
    $("add-document").disabled = true;
  } finally {
    managedPolling = false;
  }
}

async function removeManagedDocument(name) {
  if (managedBusy) return;
  if (!window.confirm(`Remove ${name} from this index and its local corpus?`)) return;
  managedBusy = true;
  $("add-document").disabled = true;
  for (const button of document.querySelectorAll(".document-table button")) button.disabled = true;
  $("document-manager-error").textContent = "";
  try {
    const response = await fetch("/api/documents", { method: "DELETE", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }) });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `Remove failed (HTTP ${response.status}).`);
    renderManagedDocuments(result);
    refreshStatus();
  } catch (error) {
    $("document-manager-error").textContent = error.message;
  } finally {
    managedBusy = false;
    pollManagedDocuments();
  }
}

managedFile.addEventListener("change", () => {
  $("add-document").disabled = !managedFile.files.length || managedBusy;
});
$("add-document").addEventListener("click", () => {
  const file = managedFile.files[0];
  if (!file || managedBusy) return;
  managedBusy = true;
  $("document-manager-error").textContent = "";
  $("document-operation").textContent = `Uploading ${file.name}…`;
  const xhr = new XMLHttpRequest();
  xhr.upload.addEventListener("progress", (event) => {
    if (event.lengthComputable) {
      const bar = $("document-progress");
      bar.hidden = false;
      bar.value = Math.round(100 * event.loaded / event.total);
      $("document-operation").textContent = `Uploading ${file.name} · ${formatBytes(event.loaded)} of ${formatBytes(event.total)}`;
    }
  });
  xhr.addEventListener("load", () => {
    managedBusy = false;
    if (xhr.status < 200 || xhr.status >= 300) {
      let error = "Document upload failed.";
      try { error = JSON.parse(xhr.responseText).error || error; } catch { /* server returned no JSON */ }
      $("document-manager-error").textContent = error;
    } else {
      managedFile.value = "";
      refreshStatus();
    }
    pollManagedDocuments();
  });
  xhr.addEventListener("error", () => {
    managedBusy = false;
    $("document-manager-error").textContent = "Upload connection failed.";
    pollManagedDocuments();
  });
  xhr.open("POST", "/api/documents");
  xhr.setRequestHeader("X-Document-Name", encodeURIComponent(file.name));
  xhr.send(file);
});

/* ---------- Professor ZIP intake ---------- */
const zipInput = $("file-zip"), zipDrop = $("choose-zip");
const uploadPath = "/api/documents/upload";
const uploadPhases = { receiving: "Receiving", extracting: "Checking archive", indexing: "Indexing",
  complete: "Complete", failed: "Needs attention" };
let pickedZip = null, transfer = null, uploadRecord = null, uploadPolling = false, uploadTimer = null;

function importRunning(record) {
  return ["receiving", "extracting", "indexing"].includes(record?.phase);
}

function uploadControls() {
  const busy = !!transfer || importRunning(uploadRecord);
  zipDrop.disabled = busy;
  $("upload-zip").disabled = busy || !pickedZip;
  $("visual-captions").disabled = busy;
  $("cancel-zip").hidden = !transfer;
}

function chooseZip(file) {
  if (transfer || importRunning(uploadRecord) || !file) return;
  $("upload-error").textContent = "";
  pickedZip = null;
  if (!/\.zip$/i.test(file.name) || !file.size || file.size > 2 * 1024 ** 3) {
    $("upload-error").textContent = "Choose a nonempty ZIP file up to 2 GiB.";
  } else {
    pickedZip = file;
  }
  $("selected-zip").textContent = pickedZip
    ? `${pickedZip.name} · ${(pickedZip.size / 1024 ** 2).toFixed(2)} MiB` : "No file selected";
  uploadControls();
}

zipDrop.addEventListener("click", () => zipInput.click());
zipInput.addEventListener("change", () => { chooseZip(zipInput.files[0]); zipInput.value = ""; });
for (const event of ["dragenter", "dragover"]) zipDrop.addEventListener(event, (e) => {
  e.preventDefault();
  if (!zipDrop.disabled) zipDrop.classList.add("drag-over");
});
for (const event of ["dragleave", "drop"]) zipDrop.addEventListener(event, (e) => {
  e.preventDefault();
  zipDrop.classList.remove("drag-over");
  if (event === "drop") chooseZip(e.dataTransfer.files[0]);
});

function renderUpload(record) {
  uploadRecord = record;
  uploadControls();
  $("upload-status").hidden = !record;
  if (!record) return;
  const snapshot = record.coverage;
  $("upload-name").textContent = record.name;
  $("upload-phase").textContent = uploadPhases[record.phase] || record.phase;
  $("upload-phase").className = `pill ${record.phase === "failed" ? "warn" : record.phase === "complete" ? "ok" : "active"}`;
  const progress = $("upload-progress");
  progress.hidden = !importRunning(record);
  if (importRunning(record)) progress.removeAttribute("value");
  $("resume-zip").hidden = !record.can_resume;
  const messages = [];
  if (snapshot) {
    messages.push(`${snapshot.indexed_files} of ${record.formats?.ready_for_ingest ?? snapshot.files} files searchable · ${snapshot.passages} passages.`);
    if (record.active && record.phase === "indexing") {
      messages.push(`You can ask questions now. ${snapshot.vectors} of ${snapshot.embeddable} passages embedded.`);
      messages.push(`OCR pending on ${snapshot.ocr_pending} files.`);
      if (snapshot.ocr) {
        messages.push(`OCR checkpoints cover ${snapshot.ocr.examined} pages or files, with ${snapshot.ocr.attempted} images processed.`);
      }
    }
    if (snapshot.native_pending > 0) {
      messages.push(`Read ${snapshot.native_total - snapshot.native_pending} of ${snapshot.native_total} files.`);
    }
  } else if (importRunning(record)) {
    messages.push("The previous index stays available until the new archive has searchable passages.");
  }
  if (record.reused) messages.push("Identical ZIP. Reopened the existing index.");
  if (record.visual?.state === "running") messages.push("Indexing selected visuals. Published evidence stays searchable.");
  else if (record.visual?.state === "complete") messages.push(`${snapshot?.visual_pages ?? 0} visual pages searchable.`);
  else if (record.visual) messages.push(`Visual indexing stopped (${record.visual.state.replaceAll("_", " ")}). Published evidence stays searchable.`);
  if (record.package === "ignored_unapproved") messages.push("The embedded knowledge package was not approved. The Pi processes the originals locally.");
  if (record.package === "approved") messages.push("Approved knowledge package checked for reusable enrichment.");
  const skipped = Object.entries(record.formats || {}).filter(([key]) => !key.startsWith("ready_") && key !== "knowledge_package")
    .reduce((total, [, count]) => total + count, 0);
  if (skipped) messages.push(`${skipped} skipped.`);
  if (snapshot?.failure_count) messages.push(`${snapshot.failure_count} indexing issues.`);
  if (record.error) messages.push(record.error);
  const summary = messages.join(" ");
  if ($("upload-summary").textContent !== summary) $("upload-summary").textContent = summary;
  const issues = [
    ...(record.skipped || []).filter((row) => row.status !== "knowledge_package")
      .map((row) => `${row.path} · ${row.status === "skipped_hidden" ? "Hidden file" : "Unsupported format"}`),
    ...(snapshot?.failures || []).map((row) => `${row.path} · ${row.native_error || row.ocr_error}`),
  ];
  $("upload-details").hidden = !issues.length;
  if (issues.join("\n") !== Array.from($("upload-issues").children, (item) => item.textContent).join("\n")) {
    $("upload-issues").replaceChildren(...issues.map((line) => el("li", { text: line })));
  }
}

async function pollUpload() {
  clearTimeout(uploadTimer);
  uploadTimer = null;
  if (uploadPolling || transfer || !lastStatus?.documents.uploads_enabled || currentView !== "documents") return;
  uploadPolling = true;
  try {
    const { upload } = await api(uploadPath);
    const activated = upload?.active && (!uploadRecord?.active || uploadRecord.id !== upload.id
      || uploadRecord.phase !== upload.phase);
    if (!transfer) renderUpload(upload);
    if (upload?.active && importRunning(upload)) pollManagedDocuments();
    if (activated) refreshStatus();
  } catch (error) {
    $("upload-error").textContent = error.message;
  } finally {
    uploadPolling = false;
    if (!transfer && currentView === "documents") {
      uploadTimer = setTimeout(pollUpload, importRunning(uploadRecord) ? 500 : 2500);
    }
  }
}

$("upload-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if ($("upload-zip").disabled) return;
  const file = pickedZip;
  const xhr = new XMLHttpRequest();
  transfer = xhr;
  uploadControls();
  $("upload-error").textContent = "";
  $("upload-status").hidden = false;
  $("upload-name").textContent = file.name;
  $("upload-phase").className = "pill active";
  $("upload-phase").textContent = "Uploading";
  $("upload-details").hidden = true;
  $("resume-zip").hidden = true;
  $("upload-summary").textContent = "Transferring the ZIP to the Pi…";
  const progress = $("upload-progress");
  progress.hidden = false;
  progress.value = 0;
  xhr.upload.addEventListener("progress", (e) => {
    if (e.lengthComputable) progress.value = Math.round(e.loaded * 100 / e.total);
  });
  xhr.addEventListener("loadend", () => {
    transfer = null;
    if (xhr.status === 202) {
      pickedZip = null;
      $("visual-captions").checked = false;
      $("selected-zip").textContent = "No file selected";
      $("upload-phase").textContent = "Checking archive";
    } else {
      $("upload-error").textContent = xhr.response?.error || "Upload did not finish. You can try again.";
    }
    uploadControls();
    pollUpload();
  });
  xhr.open("POST", uploadPath);
  xhr.responseType = "json";
  xhr.setRequestHeader("Content-Type", "application/zip");
  xhr.setRequestHeader("X-ME4-Filename", encodeURIComponent(file.name));
  if (!$("visual-caption-option").hidden && $("visual-captions").checked) {
    xhr.setRequestHeader("X-ME4-Visual-Captions", "1");
  }
  xhr.send(file);
});
$("cancel-zip").addEventListener("click", () => transfer?.abort());
$("resume-zip").addEventListener("click", async () => {
  $("resume-zip").disabled = true;
  try {
    await api(`${uploadPath}/retry`, {});
    $("upload-error").textContent = "";
  } catch (error) {
    $("upload-error").textContent = error.message;
  } finally {
    $("resume-zip").disabled = false;
    pollUpload();
  }
});

/* ---------- Voice: push-to-talk over /ws ---------- */
const talk = $("talk");
let voiceMode = null, handsfreeState = "idle";
const handsfreeButton = $("handsfree");
let ws, micCtx, micNode, micStream, playCtx, playAt = 0, holding = false, releasedAt = 0, voiceTurn = null;

function startVoice() {
  const command = { type: "start", conversation_id: conversationId };
  ws.send(JSON.stringify(command));
}

function setSocket(stateName) {
  socketState = stateName;
  $("voice-state").textContent = stateName === "connected" ? "Voice connected" : stateName === "connecting" ? "Voice connecting" : "Voice reconnecting…";
  renderStatus();
}

function connect() {
  ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  ws.onopen = () => {
    setSocket("connected");
    talk.disabled = false;
    handsfreeButton.disabled = false;
    $("talk-label").textContent = voiceMode === "pi" ? "Start voice" : "Hold to talk";
  };
  ws.onclose = () => {
    if (voiceMode === "pi" && voiceTurn) {
      voiceTurn.assistant.error("Voice connection lost. Start a new question after reconnecting.");
      voiceTurn = null;
    }
    setSocket("reconnecting");
    if (voiceMode === "pi") showHandsfree("idle");
    talk.disabled = handsfreeButton.disabled = true;
    $("talk-label").textContent = "Reconnecting…";
    setTimeout(connect, 1500);
  };
  ws.onmessage = (event) => {
    if (voiceMode === "pi") {
      if (typeof event.data === "string") onPiVoice(JSON.parse(event.data));
    } else if (typeof event.data === "string") onVoiceJson(JSON.parse(event.data));
    else onVoiceAudio(event.data);
  };
}

function showHandsfree(state) {
  handsfreeState = state;
  const active = state !== "idle";
  const busy = state === "arming" || state === "disarming";
  handsfreeButton.disabled = busy || ws?.readyState !== WebSocket.OPEN;
  handsfreeButton.textContent = active ? "Disarm Hey Swift" : "Arm Hey Swift";
  handsfreeButton.setAttribute("aria-pressed", String(active));
  talk.disabled = active || ws?.readyState !== WebSocket.OPEN;
  $("voice-hint").textContent = {
    idle: "Wait for Listening, then speak near the Pi.",
    arming: "Opening the Pi microphone…",
    wake: "Pi microphone armed. Say “Hey Swift”.",
    speech: "Listening on the Pi. Ask follow-ups without “Hey Swift”; say “goodbye” to end.",
    answering: lastStatus?.speech?.handsfree?.duplex
      ? "Answering on the Pi. Speak to interrupt."
      : "Answering on the Pi…",
    disarming: "Releasing the Pi microphone…",
  }[state];
}

handsfreeButton.addEventListener("click", () => {
  if (voiceMode !== "pi" || ws?.readyState !== WebSocket.OPEN || handsfreeButton.disabled) return;
  $("err").textContent = "";
  const arm = handsfreeState === "idle";
  showHandsfree(arm ? "arming" : "disarming");
  ws.send(JSON.stringify({ type: arm ? "arm" : "disarm" }));
});

talk.addEventListener("click", () => {
  if (voiceMode !== "pi" || handsfreeState !== "idle" || ws?.readyState !== WebSocket.OPEN) return;
  handsfreeButton.disabled = true;
  if (voiceTurn) {
    talk.disabled = true;
    talk.setAttribute("aria-pressed", "false");
    $("talk-label").textContent = "Answering…";
    ws.send(JSON.stringify({ type: "stop" }));
  } else {
    $("err").textContent = "";
    talk.disabled = true;
    $("talk-label").textContent = "Starting…";
    voiceTurn = { user: userTurn("Starting Pi microphone…", "voice"), assistant: assistantTurn("auto") };
    voiceTurn.assistant.pending("Opening Pi microphone…");
    startVoice();
  }
});

function onPiVoice(message) {
  const turn = voiceTurn;
  if (message.type === "pi_handsfree") {
    if (handsfreeState === "disarming" && message.state !== "idle") return;
    showHandsfree(message.state);
    if (message.reason === "speech_timeout") {
      $("err").textContent = "Voice turn timed out. Say “Hey Swift” to try again.";
      if (voiceTurn) { voiceTurn.assistant.error("Voice turn timed out."); voiceTurn = null; }
    }
    if (message.reason === "idle_timeout" || message.reason === "session_ended") {
      $("voice-hint").textContent = message.reason === "session_ended"
        ? "Session ended. Say “Hey Swift” to start again."
        : "Session idle. Say “Hey Swift” to start again.";
    }
    if (message.reason === "barge_in" && voiceTurn) {
      const { status, meta } = voiceTurn.assistant;
      if (status.classList.contains("pending")) { status.className = "status"; status.textContent = "Interrupted"; }
      meta.textContent = "Voice · reply interrupted by your speech";
      voiceTurn.assistant.done();
      voiceTurn = null;
    }
    if (message.reason === "speech_started" && !voiceTurn) {
      // Speech streams from its onset: live transcripts fill this bubble while the user talks.
      voiceTurn = { user: userTurn("Listening…", "voice"), assistant: assistantTurn("auto") };
      voiceTurn.user.set("Listening…", true);
    }
    if (message.state === "answering") {
      if (!voiceTurn) voiceTurn = { user: userTurn("Transcribing Pi speech…", "voice"), assistant: assistantTurn("auto") };
    } else if (message.state === "idle" && voiceTurn) {
      voiceTurn.assistant.error("Hands-free turn stopped.");
      voiceTurn = null;
    }
    return;
  }
  if (handsfreeState !== "idle" && message.type === "error") {
    $("err").textContent = `Pi voice is unavailable (${voiceError(message)}).`;
    if (message.stage === "pi_busy" || message.stage === "wake_unconfigured") showHandsfree("idle");
    if (turn) turn.assistant.error($("err").textContent);
    voiceTurn = null;
    return;
  }
  if (message.type === "pi_idle" || (message.type === "error" && message.stage === "pi_busy")) {
    if (turn && message.stage === "pi_busy") turn.assistant.error("The Pi is already answering another voice question.");
    talk.disabled = false;
    handsfreeButton.disabled = false;
    talk.setAttribute("aria-pressed", "false");
    $("talk-label").textContent = "Start voice";
    voiceTurn = null;
  } else if (turn && message.type === "pi_listening") {
    turn.user.set("Listening…", true);
    turn.assistant.pending("Listening on the Pi…");
    talk.disabled = false;
    talk.setAttribute("aria-pressed", "true");
    $("talk-label").textContent = "Stop voice";
  } else if (turn && message.type === "pi_answering") {
    talk.disabled = true;
    talk.setAttribute("aria-pressed", "false");
    $("talk-label").textContent = "Answering…";
    turn.assistant.pending("Answering…");
  } else if (turn && (message.type === "interim" || message.type === "transcript")) {
    turn.user.set(message.text || "(no speech recognised)", message.type === "interim");
    if (message.type === "transcript") turn.transcript = message.text;
  } else if (turn && message.type === "answer") {
    renderAnswer(turn.assistant, "auto", message.result);
    turn.assistant.meta.textContent = turnMeta(message.result, "Voice");
  } else if (turn && message.type === "done") {
    renderTimings(message.timings, {}, message.request_id);
    if (message.errors?.length) $("err").textContent = `Voice errors: ${message.errors.map(voiceError).join(", ")}`;
    else if (message.timings.playback_drain_ms != null) turn.assistant.meta.textContent = "Voice · playback completed on the Pi";
    turn.assistant.done();
    voiceTurn = null;
  } else if (turn && message.type === "error") {
    turn.assistant.error(`Pi voice is unavailable (${voiceError(message)}).`);
  }
}

function finishVoiceTurn() {
  talk.disabled = ws.readyState !== WebSocket.OPEN;
  $("talk-label").textContent = "Hold to talk";
  if (voiceTurn && voiceTurn.assistant) voiceTurn.assistant.done();
  voiceTurn = null; // the server sends "done" after the last audio chunk
}

function onVoiceJson(m) {
  const t = voiceTurn;
  if (!t) return;
  if (m.type === "interim") t.user.set(m.text, true);
  else if (m.type === "transcript") {
    t.user.set(m.text || "(no speech recognised)", false);
    t.transcript = m.text;
    t.browser["Release → transcript (browser)"] = performance.now() - releasedAt;
  } else if (m.type === "answer") {
    renderAnswer(t.assistant, "auto", m.result);
    t.assistant.meta.textContent = turnMeta(m.result, "Voice");
  } else if (m.type === "done") {
    renderTimings(m.timings, t.browser, m.request_id);
    const first = t.browser["Release → playback scheduled (browser)"];
    t.assistant.meta.textContent = `Voice · ${t.audioBytes ? `spoken reply, playback scheduled ${ms(first)} after release` : "no spoken reply"}`;
    if (m.errors && m.errors.length) $("err").textContent = `Voice errors: ${m.errors.map(voiceError).join(", ")}`;
    finishVoiceTurn();
  } else if (m.type === "error") {
    t.assistant.error(`Voice is unavailable (${voiceError(m)}).`);
    finishVoiceTurn();
  }
}

function voiceError(error) {
  return `${error.stage}${error.error ? ` · ${error.error}` : ""}`;
}

function onVoiceAudio(buffer) {
  if (!voiceTurn) return;
  if (!playCtx) playCtx = new AudioContext({ sampleRate: 24000 });
  const pcm = new Int16Array(buffer), samples = new Float32Array(pcm.length);
  for (let i = 0; i < pcm.length; i++) samples[i] = pcm[i] / 32768;
  const audio = playCtx.createBuffer(1, samples.length, 24000);
  audio.copyToChannel(samples, 0);
  const node = playCtx.createBufferSource();
  node.buffer = audio;
  node.connect(playCtx.destination);
  const at = Math.max(playCtx.currentTime + 0.02, playAt);
  node.start(at);
  playAt = at + audio.duration;
  if (!voiceTurn.audioBytes) {
    voiceTurn.browser["Release → playback scheduled (browser)"] = performance.now() + (at - playCtx.currentTime) * 1000 - releasedAt;
  }
  voiceTurn.audioBytes += buffer.byteLength;
}

function renderTimings(server, browser, requestId) {
  const rows = { "ASR MCP open": server.mcp_asr_open_ms, "ASR MCP finalize": server.mcp_asr_finish_ms,
    "STT finalize (provider)": server.stt_finalize_ms, "Agent (server)": server.qa_ms,
    "TTS MCP open": server.mcp_tts_open_ms, "TTS first byte (provider)": server.tts_provider_first_byte_ms,
    "TTS first byte (server)": server.tts_first_byte_ms, "Stop → first audio sent (server)": server.first_audio_sent_ms,
    "Stop → last audio sent (server)": voiceMode === "pi" ? null : server.total_ms,
    "Stop → Pi playback drain": server.playback_drain_ms, ...browser };
  const identity = requestId ? [el("tr", {}, el("td", { text: "Voice request ID" }), el("td", { text: requestId }))] : [];
  $("timings").replaceChildren(el("tbody", {}, ...identity, ...Object.entries(rows).filter(([, v]) => v !== null && v !== undefined)
    .map(([k, v]) => el("tr", {}, el("td", { text: k }), el("td", { text: ms(v) })))));
}

async function startTalk() {
  if (voiceMode !== "browser" || holding || talk.disabled) return;
  holding = true;
  voiceTurn = null;
  $("err").textContent = "";
  try {
    if (!micCtx) {
      micStream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
      micCtx = new AudioContext({ sampleRate: 16000 });
      await micCtx.audioWorklet.addModule("/static/capture-worklet.js");
      micNode = new AudioWorkletNode(micCtx, "capture");
      micCtx.createMediaStreamSource(micStream).connect(micNode);
      micNode.port.onmessage = (event) => { if (holding && ws.readyState === WebSocket.OPEN) ws.send(event.data); };
    }
    await micCtx.resume();
    if (playCtx) await playCtx.resume();
    if (!holding) return; // released while the microphone was opening
    playAt = 0;
    voiceTurn = { user: userTurn("Listening…", "voice"), assistant: null, browser: {}, audioBytes: 0 };
    voiceTurn.user.set("Listening…", true);
    startVoice();
    talk.setAttribute("aria-pressed", "true");
    $("talk-label").textContent = "Listening… release to ask";
  } catch (error) {
    holding = false;
    $("err").textContent = `Microphone unavailable: ${error.message}`;
  }
}

function stopTalk() {
  if (!holding) return;
  holding = false;
  talk.setAttribute("aria-pressed", "false");
  if (!voiceTurn || voiceTurn.assistant) return; // released before the microphone opened
  releasedAt = performance.now();
  talk.disabled = true;
  $("talk-label").textContent = "Answering…";
  voiceTurn.assistant = assistantTurn("auto");
  voiceTurn.assistant.pending("Answering…");
  setTimeout(() => ws.send(JSON.stringify({ type: "stop" })), 120); // let the last microphone frames flush
}

talk.addEventListener("pointerdown", (event) => { event.preventDefault(); startTalk(); });
window.addEventListener("pointerup", stopTalk);
window.addEventListener("pointercancel", stopTalk);
const typingTarget = (target) => target !== talk && target.closest && target.closest("input, textarea, select, button, a, [contenteditable]");
window.addEventListener("keydown", (event) => {
  if (voiceMode !== "browser" || event.code !== "Space" || event.repeat || currentView !== "conversation" || typingTarget(event.target)) return;
  event.preventDefault();
  startTalk();
});
window.addEventListener("keyup", (event) => {
  if (event.code === "Space" && holding) { event.preventDefault(); stopTalk(); }
});

/* ---------- Start ---------- */
// Keep new turns clear of the sticky composer when they scroll into view.
const dock = document.querySelector(".dock");
new ResizeObserver(() => document.documentElement.style.setProperty("--dock-height", `${dock.offsetHeight}px`)).observe(dock);
route(false);
restoreConversation();
// Status says whether this server runs background jobs; only then poll /api/jobs.
refreshStatus().then(() => {
  if (lastStatus && !lastStatus.jobs.enabled) disableJobs("Background tasks are not enabled. Start the server with --jobs-db and run the worker.");
  else refreshJobs();
});
setInterval(refreshStatus, 10000);
