"use strict";

// Learning Agent dashboard: a home page of plans, and a dashboard per plan.
// All text is inserted as text nodes, never as HTML.

const VIEWS = ["home", "plan", "chat", "checkins", "proposals", "activity", "settings", "trace"];
const ACTIVITY_TABS = { updates: "Updates", history: "History", covered: "What we've covered" };
const LEGACY_VIEWS = { projects: "home", away: "activity/updates", history: "activity/history", journal: "activity/covered" };
const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const DAY_LABEL = { mon: "Mon", tue: "Tue", wed: "Wed", thu: "Thu", fri: "Fri", sat: "Sat", sun: "Sun" };
const FLOW_LABEL = { intake: "Interview", chat: "Chat", checkin: "Check-in", mastery: "Mastery check", ending: "Plan wrap-up", rebuild: "Rebuilding" };
const KIND_LABEL = { intake: "Interview", checkin: "Check-in", mastery: "Mastery check", ending: "Plan wrap-up" };
const SESSION_STATUS = { scheduled: "planned", moved: "planned", done: "done ✓", missed: "missed", skipped: "skipped" };
const NOTICE_LABEL = { auto_applied: "Applied by your rules", proposal: "Proposal", checkin: "Check-in", radar: "New material", goodbye: "Paused" };
const TRIGGER_LABEL = { intake: "New plan", checkin: "After a check-in", catch_up: "Catch-up", mastery: "Revisit",
  radar: "New material", extension: "Extension", learner: "Your edit", revert: "Restore" };
const TRIGGER_INTRO = {
  catch_up: "Your dates went stale while you were away. This moves your remaining sessions forward from today, in the same order.",
  mastery: "The mastery check showed this module needs another pass.",
  radar: "I found new material that fits your plan.",
  checkin: "Based on your last check-in.",
  extension: "You asked for more time on this plan.",
};
const RULE_LABEL = { ask_everything: "Ask me everything", small_stuff: "Small stuff is fine", hands_off: "Hands-off" };
const SESSION_MINUTES = [30, 45, 60, 90, 120, 180];
const DISMISS_REASONS = ["already done", "not needed", "prefer the current plan"];
const NEXT_DAY_NEWS = {
  checkin: "A check-in is waiting in Check-ins.",
  mastery: "A mastery check is ready in Chat.",
  plan_end: "Your plan has ended: choose what's next in Chat.",
  radar: "New material was found.",
  silence: "Two quiet weeks: the plan is paused.",
};
const PROGRESS_STEPS = {
  "intake.scope": "Checking the topic", "intake.profile": "Reading your answers", "intake.derived": "Reading your answers",
  "plan.sources": "Searching for sources", "plan.sources.more": "Choosing what to read", "plan.draft": "Drafting your plan", "plan.fix": "Fixing the draft",
  "plan.review": "Checking the plan", "plan.review.read": "Checking the plan", "plan.revise": "Improving the plan",
  "change.review": "Checking the change", "checkin.question": "Preparing a check-in", "checkin.history": "Checking your plan history",
  "checkin.result": "Reading your answer", "mastery.script": "Preparing the check", "mastery.turn": "Thinking",
  "mastery.grade": "Looking at your answers", "journal.write": "Writing your journal", "journal.patterns": "Updating your notes",
  "radar.triage": "Sorting new material", "radar.review": "Checking new material", chat: "Thinking", ending: "Wrapping up",
};
const TOOL_STEPS = {
  search_papers: "Searching papers", read_paper: "Reading a paper", search_books: "Searching books",
  read_book: "Reading a book description", search_wikipedia: "Searching Wikipedia", read_wikipedia: "Reading an article",
  search_videos: "Searching lectures and videos", read_video: "Checking a video's details",
  read_plan_history: "Checking your plan history", read_skill: "Reading instructions",
};
// A plan build's route as the learner sees it. Each stage is a step of the plan-build graph (app/graphs/plan_build.py),
// read from the purpose of its model requests. No stage names the reviewer: the trace is the only place it appears.
const BUILD_STAGES = ["Searching", "Reading", "Drafting", "Checking", "Improving", "Ready"];
const BUILD_STAGE_OF = {
  "plan.sources": 1, "plan.sources.more": 2, "plan.draft": 3, "plan.fix": 3,
  "plan.review.read": 4, "plan.review": 4, "plan.revise": 5,
};
// The graph step a Retry resumes at (plan_build_resumed), as a stage.
const RESUMED_STAGE = { sources: 1, more_sources: 2, draft: 3, fix: 3, review: 4, planner_revise: 5 };
const IMPROVING = 5;
const READY = 6;
const BUILD_STATE_TEXT = { done: ", done", current: ", in progress", stopped: ", stopped" };

const app = {
  state: null,
  view: "home",
  activityTab: "updates",
  projectId: null,
  inProject: false,
  busy: false,
  pending: null, // a chat message on its way
  build: null, // the plan build the current step is running, followed in the trace
  declined: null,
  archivedOpen: false, // the Archived list on the home page, closed on every fresh load
  trace: [],
  traceSeq: 0,
  traceFilter: "all",
};

// Helpers

function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else if (value === true) el.setAttribute(key, "");
    else el.setAttribute(key, value);
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false || child === "") continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

function remember(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key);
    localStorage.setItem(key, value);
  } catch { return null; }
  return value;
}

function fmtDate(iso, long) {
  if (!iso) return "";
  const d = new Date(iso.length === 10 ? iso + "T12:00:00" : iso);
  return d.toLocaleDateString(undefined, long ? { weekday: "long", month: "short", day: "numeric" } : { weekday: "short", month: "short", day: "numeric" });
}

function dayOf(iso) { return iso ? iso.slice(0, 10) : ""; }

function addDays(iso, n) {
  const d = new Date(iso + "T12:00:00Z");
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

function weekday(iso) { return DAYS[(new Date(iso + "T12:00:00Z").getUTCDay() + 6) % 7]; }

function uuid() {
  return (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2)).replace(/-/g, "").slice(0, 12);
}

// Only web links become links: a stored "javascript:" URL must never run when clicked.
function safeHref(url) { return /^https?:\/\//i.test(url || "") ? url : null; }

// Web links in a message become links that open in a new tab; the rest stays text.
// A Markdown link, [title](https://…), shows its title.
function linkify(text) {
  const source = String(text || "");
  const parts = [];
  let last = 0;
  // A URL may hold balanced parentheses, as Wikipedia's do: .../Python_(programming_language)
  for (const match of source.matchAll(/\[([^\]\n]+)\]\((https?:\/\/(?:[^\s()]|\([^\s()]*\))+)\)|https?:\/\/[^\s<>"]+/gi)) {
    let [whole, label, url] = match;
    if (!url) {
      url = whole.replace(/[.,;:!?'*]+$/, "");
      if (url.endsWith(")") && !url.includes("(")) url = url.replace(/\)+$/, ""); // "(see https://…)"
      whole = url;
    }
    parts.push(source.slice(last, match.index), h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, label || url));
    last = match.index + whole.length;
  }
  parts.push(source.slice(last));
  return parts;
}
function plural(n, word) { return `${n} ${word}${n === 1 ? "" : "s"}`; }
function shortTitle(title) { return (title || "").split(":")[0]; }
function cap(s) { return s ? s[0].toUpperCase() + s.slice(1) : s; }
function project() { return app.state && app.state.project; }
function plan() { return project() && project().plan; }
function itemOf(id) {
  return (project() && project().items[id]) || { title: id, url: "", origin: id.startsWith("learner:") ? "learner" : "agent" };
}
function devTrace() {
  const saved = remember("devTrace");
  return saved !== "off"; // on by default everywhere; Settings can turn it off
}

// Toasts and progress

function toast(text, opts = {}) {
  const box = document.getElementById("toasts");
  const error = opts.kind === "error";
  // One info message at a time: a newer one replaces the last. Errors stay until closed.
  if (!error) box.querySelectorAll(".toast:not(.error)").forEach((old) => old.remove());
  const el = h("div", { class: "toast" + (error ? " error" : ""), role: error ? "alert" : "status" });
  const close = () => el.remove();
  const parts = [h("span", {}, text)];
  if (opts.action) parts.push(h("button", { class: "toast-action", onclick: () => { close(); opts.action.fn(); } }, opts.action.label));
  parts.push(h("button", { class: "toast-close", "aria-label": "Close", onclick: close }, "×"));
  el.append(...parts);
  box.append(el);
  if (opts.kind !== "error") setTimeout(close, opts.action ? 9000 : 5000);
  return el;
}

function setBusy(text) {
  const bar = document.getElementById("busy");
  document.getElementById("watch-toggle").classList.toggle("live", Boolean(text));
  if (!text) { bar.hidden = true; return; }
  bar.hidden = false;
  bar.querySelector("span").textContent = text;
}

function stepFor(event) {
  if (event.kind === "tool_call") return TOOL_STEPS[event.tool];
  if (event.kind === "model_request") return PROGRESS_STEPS[event.purpose];
  return null;
}

// Plan build stages

// Follows a plan build through one step's trace events. A build starts at its first model request, or where a
// Retry resumes it; the stage only moves forward, so a second check after Improving stays on Improving.
// Returns whether the event belongs to the build.
function followBuild(event) {
  let stage;
  if (event.kind === "model_request") stage = BUILD_STAGE_OF[event.purpose];
  else if (event.kind === "plan_build_resumed") {
    const resumed = (event.step || []).map((step) => RESUMED_STAGE[step]).filter(Boolean);
    if (resumed.length) stage = Math.min(...resumed);
  } else if (event.kind === "proposal_created" && app.build) stage = READY;
  let b = app.build;
  if (!b) {
    if (!stage) return false;
    b = app.build = { projectId: event.project_id, stage, revised: false, resumed: event.kind === "plan_build_resumed",
      stopped: false, line: "" };
  }
  if (event.project_id !== b.projectId) return false;
  if (event.kind === "run_failed") b.failed = true;
  if (stage > b.stage) b.stage = stage;
  if (stage === IMPROVING) b.revised = true;
  const line = buildLine(event, b);
  if (line) b.line = line;
  return true;
}

// The live line: the build's latest step in words, with the query or title it acted on.
function buildLine(event, b) {
  if (event.kind === "tool_call") {
    const step = TOOL_STEPS[event.tool];
    if (!step) return null;
    const args = event.args && typeof event.args === "object" ? event.args : {};
    const detail = [args.query, args.title].find((v) => typeof v === "string" && v.trim());
    if (!detail) return step;
    const text = detail.trim();
    return `${step}: “${text.length > 70 ? text.slice(0, 69) + "…" : text}”`;
  }
  if (event.kind === "model_request") {
    if (b.revised && BUILD_STAGE_OF[event.purpose] === 4) return "Checking the changes";
    return PROGRESS_STEPS[event.purpose] || null;
  }
  if (event.kind === "plan_build_resumed") return "Picking up where the last try stopped";
  if (event.kind === "proposal_created") return "Your plan is ready";
  return null;
}

function buildLabel(b) { return `Building your plan · ${BUILD_STAGES[b.stage - 1]} (${b.stage} of ${READY})`; }

// When the step is done: a build stopped only on proof, a failed request or a run_failed event. Otherwise the card
// gives way to the chat, even if a lost trace read never showed Ready.
function endBuild(requestFailed) {
  const b = app.build;
  if (!b) return;
  if (b.stage === READY || !(requestFailed || b.failed)) { app.build = null; return; }
  b.stopped = true;
  b.line = `Stopped while ${BUILD_STAGES[b.stage - 1].toLowerCase()}`;
}

function stageState(b, n) {
  if (n < b.stage) {
    if (n === IMPROVING && !b.revised) return b.resumed ? "optional" : "skipped"; // a resumed build may have improved before
    return "done";
  }
  if (n === b.stage) return b.stopped ? "stopped" : n === READY ? "done" : "current";
  return n === IMPROVING ? "optional" : "upcoming";
}

// The stage card, a planner message at the end of the chat. Only the stage name is announced: the stage list and
// the live line change quietly.
function buildCard(b) {
  const card = h("div", { class: "msg planner build-card", id: "build-card", role: "status", "data-project": b.projectId },
    h("span", { class: "who" }, "Planner"),
    h("strong", { class: "build-title" }, "Building your plan"),
    h("ol", { class: "build-stages", "aria-live": "off" }, BUILD_STAGES.map((name, i) => h("li", {},
      h("span", { class: "build-mark", "aria-hidden": "true" }),
      h("span", { class: "build-name" }, name, h("span", { class: "visually-hidden" })),
      i + 1 === IMPROVING ? h("span", { class: "build-note" }) : null))),
    h("p", { class: "build-line", "aria-live": "off" }),
    h("span", { class: "visually-hidden build-announce" }));
  paintBuild(card, b);
  return card;
}

function paintBuild(card, b) {
  card.classList.toggle("stopped", b.stopped);
  card.querySelectorAll(".build-stages > li").forEach((li, i) => {
    const n = i + 1;
    const state = stageState(b, n);
    li.className = state;
    if (n === b.stage) li.setAttribute("aria-current", "step"); else li.removeAttribute("aria-current");
    li.querySelector(".visually-hidden").textContent = BUILD_STATE_TEXT[state] || "";
    const note = li.querySelector(".build-note");
    if (note) note.textContent = state === "optional" ? "if needed" : state === "skipped" ? "not needed" : "";
  });
  card.querySelector(".build-line").textContent = b.line ? b.line + (b.stopped || b.stage === READY ? "." : "…") : "";
  const announce = card.querySelector(".build-announce");
  const name = BUILD_STAGES[b.stage - 1];
  if (announce.textContent !== name) announce.textContent = name;
}

// Updates the card in place, or adds it to the chat when the build has just started.
function showBuild() {
  const b = app.build;
  if (!b) return;
  const card = document.getElementById("build-card");
  if (card && card.dataset.project === b.projectId) { paintBuild(card, b); return; }
  const log = document.getElementById("chat-log");
  const p = project();
  if (card || !log || app.view !== "chat" || !p || p.id !== b.projectId) return;
  log.querySelectorAll(".typing").forEach((el) => el.remove());
  const added = buildCard(b);
  log.append(added);
  log.scrollTop = log.scrollHeight;
  added.scrollIntoView({ block: "center" }); // after Build my plan, the learner is at the bottom of the form
}

// The visitor's own YouTube key stays in this browser and goes with each request; the server never saves it.
const YOUTUBE_KEY = "youtubeKey";

async function api(method, path, body, youtubeKey = remember(YOUTUBE_KEY)) {
  const headers = body === undefined ? {} : { "Content-Type": "application/json" };
  if (youtubeKey) headers["X-YouTube-Key"] = youtubeKey;
  const response = await fetch(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = {};
  try { data = await response.json(); } catch { data = {}; }
  if (!response.ok) throw new Error(errorText(response.status, data, `Request failed (${response.status}).`));
  return data;
}

// The app sends { error: "text" }; the workshop platform, answering in its place, sends
// { error: { message } }. A 502 or 504 means the platform gave up waiting on a long step.
function errorText(status, data, fallback) {
  if (status === 502 || status === 504) return "That step took too long to finish, so the connection timed out. Try again.";
  const error = data && data.error;
  if (typeof error === "string" && error) return error;
  if (error && typeof error.message === "string" && error.message) return error.message;
  return fallback;
}

async function act(label, fn) {
  if (app.busy) {
    toast("Still working on the last step. Try again when it's done.");
    render(); // puts back anything the click changed, such as a checkbox
    return undefined;
  }
  app.busy = true;
  document.body.setAttribute("aria-busy", "true");
  document.querySelectorAll("main button, .top button").forEach((b) => { b.disabled = true; });
  setBusy(label + "…");
  app.build = null;
  let seq = app.state ? app.state.trace_seq : 0;
  let steps = 0;
  let reading = null; // one trace read at a time, so no event is counted twice
  const readTrace = () => reading || (reading = (async () => {
    try {
      const data = await api("GET", `/api/trace?since=${seq}`);
      seq = data.last_seq;
      for (const event of data.events) {
        if (followBuild(event)) continue;
        const step = stepFor(event);
        if (step) { steps += 1; setBusy(`${step}… (step ${steps})`); }
      }
      if (app.build) { setBusy(buildLabel(app.build)); showBuild(); }
    } catch { /* progress is best effort */ }
  })().finally(() => { reading = null; }));
  const poll = setInterval(readTrace, 700);
  // Once the request is done, the build's last events (Ready, or where it stopped) are read before the chat is drawn.
  let settled = false;
  const settle = async (requestFailed) => {
    if (settled) return;
    settled = true;
    clearInterval(poll);
    if (reading) await reading;
    await readTrace();
    endBuild(requestFailed);
  };
  try {
    const result = await fn();
    await settle(false);
    await refresh();
    return result;
  } catch (error) {
    await settle(true);
    toast(error.message, { kind: "error" });
    await refresh().catch(() => {});
    return undefined;
  } finally {
    clearInterval(poll);
    setBusy("");
    app.busy = false;
    app.pending = null;
    document.body.removeAttribute("aria-busy");
    document.querySelectorAll("button").forEach((b) => { b.disabled = false; });
    render();
  }
}

// Data and navigation

async function refresh() {
  const query = app.projectId ? `?project_id=${encodeURIComponent(app.projectId)}` : "";
  app.state = await api("GET", "/api/state" + query);
  if (app.state.project && app.inProject) {
    app.projectId = app.state.project.id;
    remember("project", app.projectId);
  }
  render();
}

function select(view, sub) {
  let target = view || "home";
  if (LEGACY_VIEWS[target]) target = LEGACY_VIEWS[target];
  if (target.includes("/")) [target, sub] = target.split("/");
  if (!VIEWS.includes(target)) target = "home";
  if (target === "trace" && !devTrace()) target = "home";
  if (["plan", "chat", "checkins", "proposals", "activity"].includes(target) && !(app.inProject && project())) target = "home";
  if (target === "home") app.inProject = false;
  remember("inProject", app.inProject ? "yes" : "no");
  if (target === "activity" && sub && ACTIVITY_TABS[sub]) app.activityTab = sub;
  if (target !== "chat" && app.build && app.build.stopped) app.build = null; // a stopped card stays only in the chat
  app.view = target;
  const hash = "#" + target + (target === "activity" ? "/" + app.activityTab : "");
  remember("view", hash.slice(1));
  if (location.hash !== hash) history.replaceState(null, "", hash);
  render();
  window.scrollTo(0, 0);
  if (target === "trace") loadTrace();
  if (target === "settings") loadSettings();
}

async function openProject(id, view) {
  app.projectId = id;
  app.inProject = true;
  remember("project", id);
  await refresh();
  select(view || (plan() && plan().content ? "plan" : "chat"));
}

// Header and tabs

function renderHeader() {
  const s = app.state;
  const p = app.inProject ? project() : null;
  document.getElementById("project-title").textContent = p ? p.title : "All plans";
  const chip = document.getElementById("project-state");
  chip.hidden = !p;
  if (p) { chip.textContent = p.state.replace("_", " "); chip.className = "chip " + p.state; }
  document.getElementById("mode-badge").hidden = !s.scripted;
  const sim = document.getElementById("sim-date");
  if (document.activeElement !== sim) sim.value = s.today;
  sim.min = s.real_today;
  sim.max = s.real_today && addDays(s.real_today, 366);
  sim.classList.toggle("simulated", !!s.simulated_date);
  document.getElementById("reset-date").hidden = !s.simulated_date;
  const tabs = document.getElementById("project-tabs");
  tabs.hidden = !(p && app.view !== "home");
  tabs.querySelector("[data-view=trace]").hidden = !devTrace();
  document.getElementById("watch-toggle").hidden = !devTrace();
  if (!devTrace() && watch.open) setWatch(false);
  const proposals = p ? p.proposals.length : 0;
  const unread = p ? p.notifications.length : 0;
  const cp = document.getElementById("count-proposals");
  cp.hidden = !proposals; cp.textContent = proposals;
  const ca = document.getElementById("count-activity");
  ca.hidden = !unread; ca.textContent = unread;
  const waiting = p && p.session && p.session.flow === "checkin" ? 1 : 0;
  const cc = document.getElementById("count-checkins");
  cc.hidden = !waiting; cc.textContent = waiting;
  tabs.querySelectorAll("button").forEach((b) => {
    if (b.dataset.view === app.view) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  });
}

function render() {
  if (!app.state) return;
  renderHeader();
  for (const view of VIEWS) document.getElementById("view-" + view).classList.toggle("shown", view === app.view);
  const renderers = { home: renderHome, plan: renderPlan, chat: renderChat, checkins: renderCheckins, proposals: renderProposals,
    activity: renderActivity, trace: renderTrace };
  if (renderers[app.view]) renderers[app.view](document.getElementById("view-" + app.view));
  // A view drawn while a step runs gets fresh buttons: keep them disabled until the step is done.
  if (app.busy) document.querySelectorAll("main button, .top button").forEach((b) => { b.disabled = true; });
}

function backHome() {
  return app.inProject ? null : h("button", { class: "link-button", onclick: () => select("home") }, "← All plans");
}

// Home

function planCard(entry) {
  const progress = entry.progress;
  const pct = progress && progress.sessions ? Math.round((100 * progress.sessions_done) / progress.sessions) : 0;
  const a = entry.attention;
  const chips = [];
  const jump = (label, view) => h("button", { class: "attention-chip", onclick: () => openProject(entry.id, view) }, label);
  if (a.intake) chips.push(jump("Interview in progress", "chat"));
  if (a.checkin) chips.push(jump("Check-in waiting", "checkins"));
  if (a.mastery) chips.push(jump("Mastery check open", "chat"));
  if (entry.awaiting) chips.push(jump(entry.awaiting === "updates_choice" ? "Choose updates" : "Plan ended: what next?", "chat"));
  if (a.proposals) chips.push(jump(plural(a.proposals, "proposal"), "proposals"));
  if (a.unread) chips.push(jump(plural(a.unread, "update"), "activity/updates"));
  const renameBox = h("div", { class: "row panel", hidden: true });
  const input = h("input", { value: entry.title, "aria-label": "Plan name", maxlength: 80 });
  const saveName = () => act("Renaming", () => api("POST", `/api/projects/${entry.id}/rename`, { title: input.value }));
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") saveName(); });
  renameBox.append(input, h("button", { class: "button small", onclick: saveName }, "Save"),
    h("button", { class: "button small quiet", onclick: () => { renameBox.hidden = true; } }, "Cancel"));
  const menu = h("details", { class: "menu" }, h("summary", { "aria-label": `More for ${entry.title}` }, "⋯"),
    h("div", { class: "menu-panel" },
      h("button", { onclick: (e) => { e.target.closest("details").open = false; renameBox.hidden = false; input.focus(); } }, "Rename")));
  return h("article", { class: "card plan-card" },
    h("div", { class: "row spread nowrap" },
      h("h3", {}, h("button", { class: "title-link", onclick: () => openProject(entry.id) }, entry.title)),
      h("div", { class: "row nowrap" }, h("span", { class: "chip " + entry.state }, entry.state.replace("_", " ")), menu)),
    renameBox,
    progress ? h("div", { class: "stack-sm" },
      h("div", { class: "bar", role: "progressbar", "aria-label": "Sessions done", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 },
        h("span", { style: `width:${pct}%` })),
      h("p", { class: "small muted" }, `${progress.sessions_done}/${progress.sessions} sessions · ${progress.modules_done}/${progress.modules} modules finished`))
      : h("p", { class: "small muted" }, a.proposals ? "Your plan is ready to review" : "Setting up your plan"),
    entry.next_session ? h("p", { class: "small" }, h("strong", {}, "Next: "), `${fmtDate(entry.next_session.date)} · ${shortTitle(entry.next_session.module)}`) : null,
    chips.length ? h("div", { class: "attention" }, chips) : null,
    h("div", { class: "row spread" },
      h("div", { class: "row" }, lifecycleButtons(entry)),
      h("button", { class: "button small", onclick: () => openProject(entry.id) }, "Open plan →")));
}

function renderHome(el) {
  const s = app.state;
  const input = h("textarea", { id: "new-topic", placeholder: "I want to learn reinforcement learning, to read research papers…", rows: 3, "aria-label": "What do you want to learn?" });
  const start = async () => {
    const message = input.value.trim();
    if (!message) return input.focus();
    app.declined = null;
    const result = await act("Starting your plan", () => api("POST", "/api/projects", { message }));
    if (!result) return undefined;
    if (result.declined) {
      app.declined = { message, reply: result.message };
      render();
    } else if (result.project_id) {
      await openProject(result.project_id, "chat");
    } else if (result.error) {
      toast(result.error, { kind: "error", action: { label: "Retry", fn: start } });
    }
    return undefined;
  };
  const live = s.projects.filter((p) => p.state !== "archived");
  const archived = s.projects.filter((p) => p.state === "archived");
  const decline = app.declined ? h("div", { class: "decline" },
    h("div", { class: "row spread nowrap" }, h("strong", { class: "small" }, "Planner"),
      h("button", { class: "toast-close", "aria-label": "Close", onclick: () => { app.declined = null; render(); } }, "×")),
    h("p", {}, app.declined.reply)) : null;
  el.replaceChildren(...[
    h("div", { class: "row spread home-head" },
      h("div", {}, h("h2", {}, "Your plans"), h("p", { class: "muted" }, "Open a plan to see its chat, calendar, proposals and activity.")),
      h("div", { class: "row" },
        h("button", { class: "button small quiet", onclick: () => select("settings") }, "Settings"),
        devTrace() ? h("button", { class: "button small quiet", onclick: () => select("trace") }, "Trace") : null)),
    live.length ? h("div", { class: "plans" }, live.map(planCard)) : null,
    h("div", { class: "card stack" },
      h("h2", {}, live.length ? "Start another plan" : "Start your first plan"),
      h("p", { class: "muted" }, "Tell me what you want to learn and why. I'll ask a few questions, research real sources and propose a plan."),
      input,
      decline,
      h("div", { class: "row" }, h("button", { class: "button", onclick: start }, "Start"))),
    archived.length ? archivedList(archived) : null,
  ].filter(Boolean));
}

function archivedList(archived) {
  const box = h("details", { class: "archived", open: app.archivedOpen },
    h("summary", {}, h("h2", {}, `Archived (${archived.length})`)),
    h("ul", { class: "archived-list" }, archived.map((entry) => {
      const progress = entry.progress;
      return h("li", { class: "row spread nowrap" },
        h("div", { class: "row archived-name" },
          h("button", { class: "title-link", onclick: () => openProject(entry.id) }, entry.title),
          progress ? h("span", { class: "small muted" },
            `${progress.sessions_done}/${progress.sessions} sessions · ${progress.modules_done}/${progress.modules} modules`) : null),
        lifecycleButtons(entry));
    })));
  box.addEventListener("toggle", () => { app.archivedOpen = box.open; });
  return box;
}

// Lifecycle

function post(path, body, label) { return act(label, () => api("POST", path, body)); }

// An in-page yes/no question. The browser's confirm() is blocked in embedded browsers
// (the editor's preview pane, for one), where it answers "Cancel" without showing anything.
function confirmAction(message, yesLabel) {
  return new Promise((resolve) => {
    const dialog = h("dialog", { class: "confirm" },
      h("p", {}, message),
      h("form", { method: "dialog", class: "row" },
        h("button", { class: "button quiet", value: "no" }, "Cancel"),
        h("button", { class: "button", value: "yes" }, yesLabel)));
    dialog.addEventListener("close", () => { dialog.remove(); resolve(dialog.returnValue === "yes"); });
    document.body.append(dialog);
    dialog.showModal();
  });
}

function lifecycleButtons(entry) {
  const id = entry.id;
  const buttons = [];
  if (entry.state === "active") {
    if (entry.progress) buttons.push(h("button", { class: "button small ghost", onclick: async () => {
      if (await post(`/api/projects/${id}/confident`, undefined, "Saving")) await openProject(id, "chat");
    } }, "I feel confident"));
    buttons.push(h("button", { class: "button small quiet", onclick: async () => {
      if (await confirmAction(`Archive “${entry.title}”? Its plan, history and journal are kept, and you can restart it any time.`, "Archive")) {
        post(`/api/projects/${id}/archive`, undefined, "Archiving");
      }
    } }, "Archive"));
  } else if (entry.state === "paused") {
    buttons.push(h("button", { class: "button small", onclick: async () => {
      if (await post("/api/chat", { project_id: id, message: "I'm back!" }, "Welcome back")) await openProject(id, "chat");
    } }, "I'm back"));
  } else if (entry.state === "radar_only") {
    buttons.push(h("button", { class: "button small ghost", onclick: () => whatsNew(id) }, "What's new"));
    buttons.push(h("button", { class: "button small quiet", onclick: async () => {
      if (await confirmAction("Turning updates off archives this plan. Everything is kept.", "Turn updates off")) {
        act("Turning updates off", () => api("PUT", "/api/settings", { projects: { [id]: { radar_on: false } } }));
      }
    } }, "Turn updates off"));
  } else if (entry.state === "archived") {
    buttons.push(h("button", { class: "button small", onclick: async () => {
      if (await post(`/api/projects/${id}/restart`, undefined, "Restarting")) await openProject(id);
    } }, "Restart"));
  }
  return buttons;
}

async function whatsNew(id, open) {
  const result = await post(`/api/projects/${id}/radar`, undefined, "Looking for new material");
  if (!result) return;
  const found = (result.added || 0) + (result.proposed || 0);
  if (!found) { toast("Nothing new that fits your plan right now."); return; }
  const parts = [result.added ? `Added ${plural(result.added, "new item")} by your rules.` : "",
    result.proposed ? `${plural(result.proposed, "suggestion")} waiting in Proposals.` : ""].filter(Boolean);
  toast(parts.join(" "), { action: result.proposed ? { label: "Review", fn: () => select("proposals") } : undefined });
  if (open) select(result.proposed ? "proposals" : "activity", "updates");
}

async function extendPlan(id) {
  const result = await post(`/api/projects/${id}/extend`, { weeks: 2 }, "Proposing an extension");
  if (!result) return;
  if (result.outcome && result.outcome.outcome === "proposal") {
    toast("The extension is waiting in Proposals.", { action: { label: "Review", fn: () => select("proposals") } });
  } else {
    toast("Extended the plan by 2 weeks, by your approval rules.");
  }
}

function deriveForm(p) {
  const box = h("textarea", { rows: 2, placeholder: "What should the new, more focused plan be about?", "aria-label": "Focus of the new plan" });
  return h("details", { class: "inline-details" }, h("summary", {}, "Build a more focused plan instead"),
    h("div", { class: "stack panel" }, box,
      h("button", { class: "button small", onclick: async () => {
        if (!box.value.trim()) return box.focus();
        const result = await post(`/api/projects/${p.id}/derive`, { message: box.value.trim() }, "Starting the new plan");
        if (result && result.ok) select("chat");
        return undefined;
      } }, "Start the interview")));
}

// Chat

function renderChat(el) {
  const p = project();
  const session = p.session;
  const log = h("div", { class: "chat", id: "chat-log", "aria-live": "polite" });
  let lastDay = null;
  const messages = session ? session.messages.slice() : [];
  for (const m of messages) {
    const day = dayOf(m.at);
    if (day !== lastDay) {
      log.append(h("div", { class: "day-divider" }, h("span", {}, fmtDate(day, true))));
      lastDay = day;
    }
    if (m.role === "system") { log.append(h("div", { class: "msg system" }, linkify(m.text))); continue; }
    const label = KIND_LABEL[m.kind];
    log.append(h("div", { class: "msg " + m.role },
      m.role === "planner" ? h("span", { class: "who" }, "Planner", label ? ` · ${label}` : "") : null,
      linkify(m.text)));
  }
  const building = app.build && app.build.projectId === p.id;
  if (app.pending) {
    log.append(h("div", { class: "msg learner" }, app.pending));
    if (!building) {
      log.append(h("div", { class: "msg planner typing", role: "status", "aria-label": "The planner is replying" }, h("span"), h("span"), h("span")));
    }
  }
  if (building) log.append(buildCard(app.build));
  if (!messages.length && !app.pending) log.append(h("p", { class: "muted" }, "No messages yet. Say hello, or ask about your plan."));
  const box = h("textarea", { placeholder: "Write to your planner…", rows: 2, "aria-label": "Message" });
  const send = async () => {
    const message = box.value.trim();
    if (!message) return box.focus();
    box.value = "";
    app.pending = message;
    render();
    await act("The planner is thinking", () => api("POST", "/api/chat", { project_id: p.id, message }));
    return undefined;
  };
  box.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
  const flow = session ? FLOW_LABEL[session.flow] || session.flow : "Chat";
  const canEnd = session && session.flow === "chat" && session.messages.some((m) => m.role === "learner" && m.at >= session.started_at);
  el.replaceChildren(...[h("div", { class: "card" },
    h("div", { class: "row spread" }, h("h2", {}, "Chat"),
      h("div", { class: "row" }, h("span", { class: "chip" }, flow),
        canEnd ? h("button", { class: "button small quiet", title: "Save what we covered to your journal", onclick: () =>
          act("Saving what we covered", () => api("POST", "/api/chat/end", { project_id: p.id })) }, "End session") : null)),
    log,
    p.retry ? h("div", { class: "retry row spread" }, h("span", {}, "That step didn't finish."),
      h("button", { class: "button small", onclick: () => act("Trying again", () => api("POST", "/api/chat/retry", { project_id: p.id })) }, "Retry")) : null,
    chatChoices(p),
    p.intake ? null : h("div", { class: "composer" }, box, h("button", { class: "button", onclick: send }, "Send"))),
    p.intake ? intakeForm(p) : null].filter(Boolean)); // replaceChildren would show a null as the text "null"
  log.scrollTop = log.scrollHeight;
}

function chatChoices(p) {
  if (p.awaiting === "updates_choice") {
    return h("div", { class: "panel stack" }, h("h3", {}, "Keep receiving updates?"),
      h("div", { class: "row" },
        h("button", { class: "button", onclick: () => post(`/api/projects/${p.id}/updates`, { wants_updates: true }, "Saving") }, "Yes, keep me updated"),
        h("button", { class: "button quiet", onclick: () => post(`/api/projects/${p.id}/updates`, { wants_updates: false }, "Archiving") }, "No, archive it")));
  }
  if (p.awaiting === "ending_choice") {
    return h("div", { class: "panel stack" }, h("h3", {}, "Your plan has ended. What next?"),
      h("div", { class: "row" },
        h("button", { class: "button", onclick: () => post(`/api/projects/${p.id}/confident`, undefined, "Saving") }, "I feel confident"),
        h("button", { class: "button ghost", onclick: () => extendPlan(p.id) }, "Extend by 2 weeks")),
      deriveForm(p));
  }
  return null;
}

// Intake form: the whole interview at once

function intakeDraft(p) {
  try { return JSON.parse(remember("intake:" + p.session.id) || "null"); } catch { return null; }
}

function intakeForm(p) {
  const q = app.state.intake_questions;
  const draftKey = "intake:" + p.session.id;
  const a = { ...p.intake.answers, ...(p.intake.sent ? {} : intakeDraft(p) || {}) };
  let number = 0;
  // The answers `missing` checks below; session length always has a value, so it needs no mark.
  const REQUIRED = new Set(["topic", "goal", "focus", "timeframe_weeks", "session_days", "start_date", "preset"]);
  const label = (field) => [`${++number}. ${q.questions[field]}`,
    REQUIRED.has(field) ? h("span", { class: "required", "aria-hidden": "true" }, " *") : null,
    REQUIRED.has(field) ? h("span", { class: "visually-hidden" }, " (required)") : null];
  const ask = (field, control) => h("div", { class: "question" },
    h("label", { class: "question-label", for: "q-" + field }, label(field)),
    REQUIRED.has(field) ? (control.setAttribute("aria-required", "true"), control) : control);
  const choose = (field, controls) => h("fieldset", { class: "question" },
    h("legend", { class: "question-label" }, label(field)), h("div", { class: "choices" }, controls));
  const text = (field, rows, placeholder) => (rows
    ? h("textarea", { id: "q-" + field, rows, placeholder, maxlength: 2000 })
    : h("input", { id: "q-" + field, placeholder, maxlength: 300 }));
  const radios = (field, options) => Object.entries(options).map(([value, text_]) =>
    h("label", {}, h("input", { type: "radio", name: "q-" + field, value, checked: a[field] === value }), text_));

  const topic = text("topic", 0, "Reinforcement learning");
  const interests = text("interests", 2, "For example: deep RL for robotics, or the theory behind it");
  const goal = text("goal", 2, "For example: I want to follow the papers my team discusses");
  const prior = text("prior_knowledge", 2, "For example: probability and Python, no machine learning yet");
  const notes = text("notes", 2, "For example: I prefer videos, or I travel in March");
  [[topic, "topic"], [interests, "interests"], [goal, "goal"], [prior, "prior_knowledge"], [notes, "notes"]]
    .forEach(([el, field]) => { el.value = a[field] || ""; });
  const weeks = h("input", { id: "q-timeframe_weeks", type: "number", min: 1, max: 52, value: a.timeframe_weeks, class: "narrow" });
  const minutes = h("select", { id: "q-session_minutes" },
    [...new Set([...SESSION_MINUTES, Number(a.session_minutes)])].sort((x, y) => x - y)
      .map((m) => h("option", { value: m, selected: Number(a.session_minutes) === m }, `${m} minutes`)));
  const start = h("input", { id: "q-start_date", type: "date", min: app.state.today, value: a.start_date });
  const days = DAYS.map((d) => h("label", { class: "day" },
    h("input", { type: "checkbox", value: d, checked: (a.session_days || []).includes(d) }), DAY_LABEL[d]));
  const load = h("p", { class: "small muted", "aria-live": "polite" });
  const error = h("p", { class: "status error", role: "alert", hidden: true });
  const form = h("form", { class: "card stack intake", novalidate: true });

  const read = () => ({
    topic: topic.value.trim(), interests: interests.value.trim(), goal: goal.value.trim(),
    focus: (form.querySelector("input[name=q-focus]:checked") || {}).value || null,
    prior_knowledge: prior.value.trim(), timeframe_weeks: Number(weeks.value),
    session_days: days.map((l) => l.querySelector("input")).filter((i) => i.checked).map((i) => i.value),
    session_minutes: Number(minutes.value), start_date: start.value,
    preset: (form.querySelector("input[name=q-preset]:checked") || {}).value || null, notes: notes.value.trim(),
  });
  const update = () => {
    const r = read();
    const hours = Math.round((r.session_days.length * r.session_minutes / 60) * 10) / 10;
    load.textContent = r.session_days.length
      ? `That's about ${hours} hours a week, ${plural(r.session_days.length * r.timeframe_weeks, "session")} in all.`
      : "Pick at least one day.";
    remember(draftKey, JSON.stringify(r));
  };
  const missing = (r) => {
    if (!r.topic) return [topic, "Tell me what you want to learn."];
    if (!r.goal) return [goal, "Tell me why you want to learn it."];
    if (!r.focus) return [form.querySelector("input[name=q-focus]"), "Choose what you'd like to be able to do at the end."];
    if (!(r.timeframe_weeks >= 1 && r.timeframe_weeks <= 52)) return [weeks, "Choose 1 to 52 weeks."];
    if (!r.session_days.length) return [days[0].querySelector("input"), "Pick at least one day to study."];
    if (!r.start_date || r.start_date < app.state.today) return [start, "Pick a start date from today on."];
    if (!r.preset) return [form.querySelector("input[name=q-preset]"), "Choose how hands-on you want to be."];
    return null;
  };
  form.addEventListener("input", update);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const r = read();
    const problem = missing(r);
    error.hidden = !problem;
    if (problem) { error.textContent = problem[1]; problem[0].focus(); return; }
    const result = await act("Reading your answers", () => api("POST", `/api/projects/${p.id}/intake`, r));
    if (result) { try { localStorage.removeItem(draftKey); } catch { /* storage is optional */ } }
  });

  form.append(
    h("div", {}, h("h2", {}, p.intake.sent ? "Your answers" : "A few questions before I research your plan"),
      h("p", { class: "muted small" }, p.intake.sent
        ? "These didn't go through. Change anything you like and send them again, or press Retry."
        : "Answer in your own words. I'll read everything together, so you don't need to be precise."),
      h("p", { class: "muted small" }, "Your answers and chats are saved so your plan is here next time. Leave out anything private, like passwords or health or financial details."),
      h("p", { class: "muted small" }, h("span", { class: "required", "aria-hidden": "true" }, "*"), " marks a required answer.")),
    h("h3", {}, "Your topic"),
    ask("topic", topic), ask("interests", interests), ask("goal", goal),
    choose("focus", radios("focus", q.focus)), ask("prior_knowledge", prior),
    h("h3", {}, "Your time"),
    h("div", { class: "row question-row" }, ask("timeframe_weeks", weeks), ask("session_minutes", minutes), ask("start_date", start)),
    choose("session_days", days), load,
    h("h3", {}, "Working together"),
    choose("preset", radios("preset", q.preset)), ask("notes", notes),
    error,
    h("div", { class: "row" }, h("button", { class: "button", type: "submit" }, "Build my plan")));
  update();
  return form;
}

function answerText(field, value) {
  const q = app.state.intake_questions;
  if (field === "focus") return q.focus[value] || value;
  if (field === "preset") return q.preset[value] || value;
  if (field === "session_days") return value.map((d) => DAY_LABEL[d]).join(", ");
  if (field === "session_minutes") return `${value} minutes`;
  if (field === "start_date") return fmtDate(value, true);
  return String(value || "").trim();
}

function intakeAnswersView(answers) {
  const q = app.state.intake_questions.questions;
  return h("details", { class: "inline-details" }, h("summary", {}, "Your interview answers"),
    h("dl", { class: "answers" }, Object.keys(q).filter((f) => answerText(f, answers[f]))
      .map((f) => [h("dt", {}, q[f]), h("dd", {}, answerText(f, answers[f]))])));
}

// Check-ins: the one waiting, the ones coming up, reminders in the learner's calendar, and the past ones

function hourText(hour) { return `${String(hour).padStart(2, "0")}:00`; }

function sessionsByDate(content) {
  const all = [];
  for (const m of content.modules) m.sessions.forEach((s, i) => all.push({ ...s, module: m, number: i + 1 }));
  return all.sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
}

function checkinWaiting(p) {
  const session = p.session;
  const thread = h("div", { class: "chat thread", "aria-live": "polite" },
    session.messages.filter((m) => m.kind === "checkin" && m.at >= session.started_at && m.role !== "system")
      .map((m) => h("div", { class: "msg " + m.role }, m.role === "planner" ? h("span", { class: "who" }, "Planner") : null, linkify(m.text))));
  const box = h("textarea", { rows: 2, placeholder: "For example: done, or I only got halfway", "aria-label": "Your answer" });
  const send = async () => {
    const message = box.value.trim();
    if (!message) return box.focus();
    await act("Reading your answer", () => api("POST", "/api/chat", { project_id: p.id, message }));
    return undefined;
  };
  box.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
  return h("div", { class: "card stack checkin-waiting" },
    h("h2", {}, "Your check-in"),
    thread,
    h("div", { class: "composer" }, box, h("button", { class: "button", onclick: send }, "Send")));
}

function upcomingCard(p, pl, settings) {
  const today = app.state.today;
  const next = sessionsByDate(pl.content).filter((s) => ["scheduled", "moved"].includes(s.status) && s.date >= today).slice(0, 5);
  const tracking = p.tracking_on;
  return h("div", { class: "card stack" },
    h("h2", {}, "Coming up"),
    tracking ? h("p", { class: "muted small" }, `The day after each session, from ${hourText(settings.checkin_hour)}, I ask how it went.`) : null,
    next.length ? h("ul", { class: "checkin-list" }, next.map((s) => h("li", {},
      h("div", {}, h("strong", {}, fmtDate(s.date)), ` · ${shortTitle(s.module.title)}, session ${s.number} · ${s.minutes} min`),
      tracking ? h("div", { class: "small muted" }, `Check-in ${fmtDate(addDays(s.date, 1))} from ${hourText(settings.checkin_hour)}`) : null)))
      : h("p", { class: "muted" }, "No sessions left in this plan."));
}

// The calendar file opens in Apple Calendar (and Google or Outlook). Events keep their IDs, so adding
// it again after the plan changes updates them. The plan version added is remembered to offer that update.
// The file is fetched first, so a refusal shows as a message instead of replacing the app with raw JSON,
// and the version is remembered only once the file is in hand.
async function addToCalendar(projectId) {
  const version = String(plan() ? plan().version : "");
  try {
    const response = await fetch(`/api/projects/${encodeURIComponent(projectId)}/calendar.ics`);
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      toast(errorText(response.status, body, "I couldn't make the calendar file. Try again."), { kind: "error" });
      return;
    }
    const name = (/filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") || "") || [])[1] || "plan-sessions.ics";
    const link = h("a", { href: URL.createObjectURL(await response.blob()), download: name, hidden: true });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    remember(`calendarVersion:${projectId}`, version);
    toast("Calendar file ready. Open it to add your sessions to Apple Calendar.");
    render();
  } catch {
    toast("I couldn't download the calendar file. Check your connection and try again.", { kind: "error" });
  }
}

function calendarStale(projectId) {
  const added = remember(`calendarVersion:${projectId}`);
  return Boolean(added) && Boolean(plan()) && added !== String(plan().version);
}

function calendarButton(p) {
  const stale = calendarStale(p.id);
  return h("button", { class: "button small" + (stale ? "" : " ghost"), title: "Puts every upcoming session in your calendar, with a reminder and its links",
    onclick: () => addToCalendar(p.id) }, stale ? "Update Apple Calendar" : "Add to Apple Calendar");
}

function reminderCard(p, settings) {
  const time = h("input", { type: "time", value: settings.study_time, "aria-label": "Study time", class: "narrow-time" });
  const download = async () => {
    if (!time.value) return time.focus();
    if (time.value !== settings.study_time && !(await saveSettings({ settings: { study_time: time.value } }, "Study time saved."))) return undefined;
    addToCalendar(p.id);
    return undefined;
  };
  time.addEventListener("change", () => { if (time.value) saveSettings({ settings: { study_time: time.value } }, "Study time saved."); });
  return h("div", { class: "card stack" },
    h("h2", {}, "Reminders in your calendar"),
    h("p", { class: "muted" }, "I can't send you emails or messages, but your calendar can remind you. Add your upcoming "
      + "sessions to Apple Calendar: each one gets a reminder 15 minutes before it starts, with links to what to watch or read."),
    h("div", { class: "row" }, h("label", {}, "I study at", time),
      h("button", { class: "button small", onclick: download }, calendarStale(p.id) ? "Update Apple Calendar" : "Add to Apple Calendar")),
    h("p", { class: "small muted" }, `Times use your time zone, ${settings.timezone} (change it in Settings). `
      + "On a Mac or iPhone the file opens in Calendar; Google Calendar and Outlook can import it too. "
      + "If your plan changes, add it again: moved sessions are updated and skipped ones cancelled. "
      + "A session removed from the plan stays in your calendar until you delete it."));
}

function pastCard(pl) {
  const sessions = Object.fromEntries(sessionsByDate(pl.content).map((s) => [s.id, s]));
  const past = (pl.checkins || []).slice().reverse();
  const OUTCOME = { done: ["done ✓", "pass"], partial: ["partly done", "pass"], not_done: ["missed", "fail"] };
  return h("div", { class: "card stack" },
    h("h2", {}, "Past check-ins"),
    past.length ? h("ul", { class: "checkin-list" }, past.map((c) => {
      const s = sessions[c.session_id];
      const [label, tone] = OUTCOME[c.outcome] || ["waiting for you", ""];
      return h("li", {},
        h("div", { class: "row spread nowrap" },
          h("strong", {}, s ? `${shortTitle(s.module.title)}, session ${s.number} (${fmtDate(s.date)})` : "A session"),
          h("span", { class: "tag " + tone }, label)),
        h("p", { class: "small muted" }, c.question),
        c.answer ? h("p", { class: "small" }, h("strong", {}, "You: "), c.answer) : null);
    })) : h("p", { class: "muted" }, "No check-ins yet. The first comes the day after your first session."));
}

function renderCheckins(el) {
  const p = project();
  const pl = plan();
  const settings = app.state.learner.settings;
  if (!pl || !pl.content) {
    el.replaceChildren(h("div", { class: "card stack" },
      h("p", {}, "Check-ins start once you've accepted a plan."),
      h("div", { class: "row" }, h("button", { class: "button", onclick: () => select(p.proposals.length ? "proposals" : "chat") },
        p.proposals.length ? "Review your plan" : "Answer the interview"))));
    return;
  }
  if (p.state !== "active") {
    // Only an active plan has sessions ahead: no "coming up" list and no calendar file for the others.
    const why = {
      archived: "This plan is archived, so there are no check-ins. Restart it from All plans to pick it up again.",
      paused: "This plan is paused after two quiet weeks. Tell me you're back (in Chat, or I'm back on All plans) and I'll propose a catch-up plan; check-ins start again from there.",
      radar_only: "You feel confident with this topic, so check-ins have stopped. New material still arrives in Activity.",
    }[p.state];
    el.replaceChildren(h("div", { class: "card" }, h("p", {}, why)), pastCard(pl));
    return;
  }
  const session = p.session;
  const cards = [];
  if (session && session.flow === "checkin") cards.push(checkinWaiting(p));
  else if (session && session.flow === "mastery") {
    cards.push(h("div", { class: "card row spread" }, h("p", {}, "A mastery check is open."),
      h("button", { class: "button small", onclick: () => select("chat") }, "Go to Chat")));
  }
  if (!p.tracking_on) {
    cards.push(h("div", { class: "card row spread" }, h("p", {}, "Check-ins are off for this plan."),
      h("button", { class: "button small ghost", onclick: async () => {
        if (await saveSettings({ projects: { [p.id]: { tracking_on: true } } }, "Check-ins on.")) render();
      } }, "Turn them on")));
  }
  cards.push(upcomingCard(p, pl, settings), reminderCard(p, settings), pastCard(pl));
  el.replaceChildren(...cards);
  const thread = el.querySelector(".thread");
  if (thread) thread.scrollTop = thread.scrollHeight;
}

// Plan and calendar

function renderPlan(el) {
  const p = project();
  const pl = plan();
  if (!pl || !pl.content) {
    const waiting = p.proposals.some((x) => x.draft);
    el.replaceChildren(h("div", { class: "card stack" },
      h("p", {}, waiting ? "Your plan is ready to review." : "Your plan will appear here once the interview is done."),
      h("div", { class: "row" }, h("button", { class: "button", onclick: () => select(waiting ? "proposals" : "chat") }, waiting ? "Review it in Proposals" : "Answer the interview"))));
    return;
  }
  const prof = pl.profile;
  const head = h("div", { class: "card stack" },
    h("div", { class: "row spread" }, h("h2", {}, prof.topic),
      h("button", { class: "link-button small", onclick: () => select("activity", "history") }, `Updated ${fmtDate(pl.updated_at)} · History`)),
    h("p", { class: "muted" },
      `${cap(prof.focus)} focus · ${prof.level} · ${prof.weekly_hours} h/week for ${plural(pl.content.timeframe_weeks, "week")} · `,
      `${prof.session_days.map((d) => DAY_LABEL[d]).join(", ")}, ${prof.session_minutes} min`),
    h("p", {}, prof.goal),
    pl.intake ? intakeAnswersView(pl.intake) : null);
  const actions = ["active", "radar_only"].includes(p.state) ? h("div", { class: "card row spread" },
    h("div", { class: "row" },
      h("button", { class: "button small ghost", onclick: () => whatsNew(p.id, true) }, "What's new"),
      p.state === "active" && !calendarStale(p.id) ? calendarButton(p) : null,
      p.state === "active" ? h("button", { class: "button small quiet", onclick: () => extendPlan(p.id) }, "Extend by 2 weeks") : null),
    deriveForm(p)) : null;
  const stale = p.state === "active" && calendarStale(p.id) ? h("div", { class: "card row spread" },
    h("span", {}, "Your plan changed since you added it to your calendar."), calendarButton(p)) : null;
  el.replaceChildren(...[head, stale, actions, ...pl.content.modules.map((m) => moduleCard(p, pl, m)), calendarCard(pl)].filter(Boolean));
}

function edit(ops, label) {
  return act(label || "Saving your change", () => api("POST", `/api/projects/${project().id}/plan/edit`, { ops }));
}

async function removeResource(m, ref) {
  const before = plan().version;
  const title = itemOf(ref.item_id).title;
  const done = await edit([{ op: "remove_resource", module_id: m.id, item_id: ref.item_id }], "Removing it");
  if (done) {
    toast(`Removed “${title}”.`, { action: { label: "Undo", fn: () =>
      act("Undoing", () => api("POST", `/api/projects/${project().id}/history/${before}/restore`)) } });
  }
}

function moduleCard(p, pl, m) {
  const titleOf = (id) => shortTitle((pl.content.modules.find((x) => x.id === id) || { title: id }).title);
  const result = (pl.mastery_results || []).filter((r) => r.module_id === m.id).pop();
  const done = m.sessions.filter((s) => s.status === "done").length;
  const finished = m.sessions.length > 0 && done === m.sessions.length;
  const resources = h("ul", { class: "resources" });
  for (const ref of m.resources) {
    const item = itemOf(ref.item_id);
    const minutes = item.kind === "video" && item.signals ? item.signals.duration_minutes : null;
    const meta = [item.authors && item.authors.length ? item.authors.slice(0, 2).join(", ") : "", item.year || "",
      minutes ? `${minutes} min video` : ""].filter(Boolean).join(" · ");
    resources.append(h("li", {},
      h("div", { class: "resource-main" },
        safeHref(item.url) ? h("a", { href: safeHref(item.url), target: "_blank", rel: "noopener noreferrer" }, item.title) : h("span", {}, item.title),
        meta ? h("span", { class: "small muted" }, " · " + meta) : null,
        ref.note ? h("p", { class: "small muted note" }, ref.note) : null),
      h("div", { class: "resource-side" },
        ref.origin === "learner" ? h("span", { class: "tag learner" }, "your addition") : null,
        ref.role === "optional" ? h("span", { class: "tag optional" }, "optional") : null,
        h("button", { class: "button small quiet", "aria-label": `Remove ${item.title}`, onclick: () => removeResource(m, ref) }, "Remove"))));
  }
  const addForm = addOwnForm(m);
  const menu = m.known ? null : h("details", { class: "menu" }, h("summary", { "aria-label": `More for ${m.title}` }, "⋯"),
    h("div", { class: "menu-panel" },
      h("button", { onclick: (e) => { e.target.closest("details").open = false; addForm.hidden = false; addForm.querySelector("input").focus(); } }, "Add my own resource"),
      h("button", { title: "Skips this module's sessions and saves a new plan version", onclick: (e) => {
        e.target.closest("details").open = false; edit([{ op: "mark_known", module_id: m.id }], "Skipping it");
      } }, "Skip: I already know this")));
  const box = m.known ? null : h("label", { class: "module-done", title: "Tick when you've worked through this module" },
    h("input", { type: "checkbox", checked: finished, "aria-label": `Finished ${m.title}`,
      onchange: (e) => act(e.target.checked ? "Marking it finished" : "Undoing", () =>
        api("POST", `/api/projects/${p.id}/modules/${m.id}/done`, { done: e.target.checked })) }),
    "Finished");
  return h("div", { class: "card module" + (m.known ? " known" : "") },
    h("div", { class: "row spread nowrap" },
      h("div", { class: "row nowrap module-title" }, h("span", { class: "module-number" }, m.order), h("h3", {}, m.title)),
      h("div", { class: "row nowrap" }, box, menu)),
    h("div", { class: "row" },
      m.known ? h("span", { class: "tag" }, "skipped: already known") : h("span", { class: "small muted" }, `${done}/${m.sessions.length} sessions done`),
      result ? h("span", { class: "tag " + (result.verdict === "pass" ? "pass" : "fail") }, result.verdict === "pass" ? "mastery check passed" : "mastery check: revisit") : null),
    h("p", { class: "muted" }, m.goal),
    m.prerequisites.length ? h("p", { class: "small muted" }, "After: " + m.prerequisites.map(titleOf).join(", ")) : null,
    resources,
    addForm);
}

function addOwnForm(m) {
  const title = h("input", { placeholder: "Title", "aria-label": "Title" });
  const author = h("input", { placeholder: "Author", "aria-label": "Author" });
  const url = h("input", { placeholder: "Link (optional)", "aria-label": "Link" });
  const kind = h("select", { "aria-label": "Kind" }, h("option", { value: "book" }, "Book"), h("option", { value: "paper" }, "Paper"), h("option", { value: "article" }, "Article"), h("option", { value: "video" }, "Video"));
  const role = h("select", { "aria-label": "Role" }, h("option", { value: "core" }, "Core"), h("option", { value: "optional" }, "Optional"));
  const form = h("div", { class: "panel stack", hidden: true });
  const save = () => {
    if (!title.value.trim()) return title.focus();
    return edit([{ op: "add_resource", module_id: m.id, item_id: "learner:" + uuid(), role: role.value, note: "",
      item: { title: title.value.trim(), authors: author.value.trim() ? [author.value.trim()] : [], url: url.value.trim(), kind: kind.value } }],
    "Adding your resource");
  };
  form.append(h("h3", {}, "Add your own resource"), h("p", { class: "small muted" }, "Your additions are kept as they are."),
    h("div", { class: "row" }, title, author, url, kind, role),
    h("div", { class: "row" }, h("button", { class: "button small", onclick: save }, "Add"),
      h("button", { class: "button small quiet", onclick: () => { form.hidden = true; } }, "Cancel")));
  return form;
}

function calendarCard(pl) {
  const content = pl.content;
  const sessions = [];
  for (const m of content.modules) for (const s of m.sessions) sessions.push({ ...s, module: m });
  const days = new Set(pl.profile.session_days);
  sessions.forEach((s) => days.add(weekday(s.date)));
  const columns = DAYS.filter((d) => days.has(d));
  const start = pl.profile.start_date;
  const monday = addDays(start, -DAYS.indexOf(weekday(start)));
  const lastDate = sessions.reduce((a, s) => (s.date > a ? s.date : a), addDays(start, content.timeframe_weeks * 7 - 1));
  const weeks = Math.floor((Date.parse(lastDate) - Date.parse(monday)) / 86400000 / 7) + 1;
  const today = app.state.today;
  const table = h("table", { class: "calendar" },
    h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Week"), columns.map((d) => h("th", { scope: "col" }, DAY_LABEL[d])))));
  const body = h("tbody", {});
  let hiddenPast = 0;
  for (let w = 0; w < weeks; w++) {
    const weekStart = addDays(monday, w * 7);
    const weekSessions = sessions.filter((s) => s.date >= weekStart && s.date <= addDays(weekStart, 6));
    if (!weekSessions.length && addDays(weekStart, 6) < today) { hiddenPast += 1; continue; }
    const row = h("tr", {}, h("th", { scope: "row" }, `${w + 1}`));
    for (const d of columns) {
      const date = addDays(monday, w * 7 + DAYS.indexOf(d));
      const here = sessions.filter((s) => s.date === date);
      const isToday = date === today;
      const cell = h("td", { class: (here.length ? here[0].status : "empty") + (isToday ? " today" : "") + (date < today && !here.length ? " past" : "") },
        h("div", { class: "cell-date" }, fmtDate(date), isToday ? h("span", { class: "today-tag" }, "Today") : null));
      for (const s of here) cell.append(sessionChip(s));
      row.append(cell);
    }
    body.append(row);
  }
  table.append(body);
  return h("div", { class: "card" }, h("h2", {}, "Calendar"),
    h("p", { class: "muted small" }, "Choose a planned session to move it." + (hiddenPast ? ` ${plural(hiddenPast, "past week")} without sessions hidden.` : "")),
    h("div", { class: "legend small" }, h("span", { class: "dot planned" }), "planned", h("span", { class: "dot done" }), "done", h("span", { class: "dot missed" }), "missed"),
    h("div", { class: "scroll-x" }, table));
}

function sessionChip(s) {
  const label = `${s.module.order}. ${shortTitle(s.module.title)}`;
  const status = SESSION_STATUS[s.status] || s.status;
  if (s.status === "done" || s.status === "skipped") {
    return h("div", { class: "session" }, label, h("br"), h("span", { class: "muted" }, `${s.minutes} min · ${status}`));
  }
  const date = h("input", { type: "date", value: s.date, "aria-label": `New date for ${label}` });
  return h("details", { class: "session" },
    h("summary", {}, label, h("br"), h("span", { class: "muted" }, `${s.minutes} min · ${status}`)),
    h("div", { class: "row move" }, date,
      h("button", { class: "button small", onclick: () => edit([{ op: "move_session", session_id: s.id, new_date: date.value }], "Moving the session") }, "Move")));
}

// Proposals

function moduleSummary(content, id) {
  const m = content && content.modules.find((x) => x.id === id);
  if (!m) return null;
  return {
    title: m.title,
    known: m.known,
    sessions: m.sessions.filter((s) => s.status !== "skipped").map((s, i) => `Session ${i + 1}: ${fmtDate(s.date)}`),
    resources: m.resources.map((r) => itemOf(r.item_id).title + (r.role === "optional" ? " (optional)" : "")),
  };
}

function diffView(before, after) {
  const ids = [];
  for (const c of [before, after]) if (c) for (const m of c.modules) if (!ids.includes(m.id)) ids.push(m.id);
  const sides = [h("div", {}, h("h4", {}, "Before")), h("div", {}, h("h4", {}, "After"))];
  let changes = 0;
  for (const id of ids) {
    const a = moduleSummary(before, id);
    const b = moduleSummary(after, id);
    if (JSON.stringify(a) === JSON.stringify(b)) continue;
    changes++;
    [a, b].forEach((m, i) => {
      const other = i === 0 ? b : a;
      if (!m) { sides[i].append(h("p", { class: "muted" }, "—")); return; }
      sides[i].append(h("p", {}, h("strong", {}, m.title), m.known ? " (known)" : ""),
        h("ul", { class: "ops" },
          m.sessions.map((s) => h("li", { class: other && !other.sessions.includes(s) ? "changed" : "" }, s)),
          m.resources.map((r) => h("li", { class: other && !other.resources.includes(r) ? "changed" : "" }, r))));
    });
  }
  if (before && after && before.timeframe_weeks !== after.timeframe_weeks) {
    changes++;
    sides[0].append(h("p", {}, plural(before.timeframe_weeks, "week")));
    sides[1].append(h("p", { class: "changed" }, plural(after.timeframe_weeks, "week")));
  }
  if (!changes) return h("p", { class: "muted" }, "No visible difference.");
  return h("div", { class: "diff" }, sides);
}

function draftView(content) {
  return h("div", { class: "stack" }, content.modules.map((m) =>
    h("div", { class: "card" },
      h("div", { class: "row nowrap" }, h("span", { class: "module-number" }, m.order), h("h3", {}, m.title)),
      h("p", { class: "muted" }, m.goal, m.rationale ? ` — ${m.rationale}` : ""),
      h("p", { class: "small" }, m.known ? "Already known" : `${plural(m.sessions.length, "session")}, from ${fmtDate(m.sessions[0] && m.sessions[0].date)}`),
      h("ul", { class: "ops" }, m.resources.map((r) => {
        const item = itemOf(r.item_id);
        return h("li", {}, safeHref(item.url) ? h("a", { href: safeHref(item.url), target: "_blank", rel: "noopener noreferrer" }, item.title) : item.title,
          r.origin === "learner" ? [" ", h("span", { class: "tag learner" }, "your addition")] : null,
          r.role === "optional" ? " (optional)" : "");
      })))));
}

function renderProposals(el) {
  const p = project();
  if (!p.proposals.length) {
    el.replaceChildren(h("div", { class: "card" }, h("p", { class: "muted" }, "No pending proposals. Changes I suggest will wait here for you.")));
    return;
  }
  el.replaceChildren(...p.proposals.map((x) => proposalCard(p, x)));
}

function proposalCard(p, x) {
  const intro = TRIGGER_INTRO[x.trigger] || x.reason;
  const card = h("div", { class: "card stack" },
    h("div", { class: "row spread" }, h("h2", {}, x.summary), h("span", { class: "chip" }, TRIGGER_LABEL[x.trigger] || x.trigger)),
    intro ? h("p", { class: "muted" }, intro) : null,
    x.error ? h("p", { class: "status error" }, x.error) : null);
  if (x.draft) {
    const why = h("textarea", { placeholder: "What should be different?", rows: 2, "aria-label": "What should be different" });
    const ask = h("div", { class: "stack panel", hidden: true }, why,
      h("div", { class: "row" }, h("button", { class: "button small", onclick: () => {
        if (!why.value.trim()) return why.focus();
        return act("Rebuilding your plan", () => api("POST", `/api/projects/${p.id}/plan/reject`, { reason: why.value.trim() }));
      } }, "Rebuild with this")));
    card.append(draftView(x.after),
      h("div", { class: "row" },
        h("button", { class: "button", onclick: async () => {
          if (!(await act("Accepting your plan", () => api("POST", `/api/proposals/${x.id}/accept`)))) return;
          if (!project() || project().state !== "active") return; // no sessions ahead to add
          toast("Your plan is ready. Want its sessions in your calendar?", { action: { label: "Add to Apple Calendar", fn: () => addToCalendar(p.id) } });
        } }, "Accept this plan"),
        h("button", { class: "button quiet", onclick: () => { ask.hidden = !ask.hidden; } }, "Ask for a different plan…")),
      ask);
    return card;
  }
  const onlyDates = x.change_set.every((op) => ["move_session", "extend_plan"].includes(op.op));
  const details = [h("ul", { class: "ops" }, x.change_set.map((op) => h("li", {}, opText(op, x.before)))),
    onlyDates ? null : diffView(x.before, x.after)].filter(Boolean);
  if (x.change_set.length > 3) {
    card.append(h("details", {}, h("summary", {}, `See all ${x.change_set.length} changes`), h("div", { class: "stack", style: "margin-top:8px" }, details)));
  } else {
    card.append(...details);
  }
  const reason = h("select", { "aria-label": "Reason" }, DISMISS_REASONS.map((r) => h("option", { value: r }, r)), h("option", { value: "" }, "other…"));
  const other = h("input", { placeholder: "Your reason", "aria-label": "Your reason" });
  const editPanel = editForm(x);
  const dismissPanel = h("div", { class: "row panel", hidden: true }, h("span", { class: "small muted" }, "Why?"), reason, other,
    h("button", { class: "button quiet small", onclick: () => {
      const whyText = reason.value || other.value.trim();
      if (!whyText) return other.focus();
      return act("Dismissing", () => api("POST", `/api/proposals/${x.id}/dismiss`, { reason: whyText }));
    } }, "Dismiss proposal"));
  const toggle = (panel, otherPanel) => () => { panel.hidden = !panel.hidden; otherPanel.hidden = true; };
  card.append(
    h("div", { class: "row" },
      h("button", { class: "button", onclick: () => act("Applying the change", () => api("POST", `/api/proposals/${x.id}/accept`)) }, "Accept"),
      h("button", { class: "button quiet", onclick: toggle(editPanel, dismissPanel) }, "Edit…"),
      h("button", { class: "button quiet", onclick: toggle(dismissPanel, editPanel) }, "Dismiss…")),
    editPanel, dismissPanel);
  return card;
}

function moduleTitle(content, id) {
  const m = content && content.modules.find((x) => x.id === id);
  return m ? shortTitle(m.title) : id;
}

function sessionLabel(content, sessionId) {
  for (const m of (content ? content.modules : [])) {
    const i = m.sessions.findIndex((s) => s.id === sessionId);
    if (i >= 0) return { text: `${shortTitle(m.title)}, session ${i + 1}`, date: m.sessions[i].date };
  }
  return { text: "A session", date: null };
}

function opText(op, content) {
  const base = content || (plan() && plan().content);
  const title = (id) => itemOf(id).title;
  const mod = (id) => moduleTitle(base, id);
  switch (op.op) {
    case "move_session": {
      const s = sessionLabel(base, op.session_id);
      return s.date ? `${s.text}: ${fmtDate(s.date)} → ${fmtDate(op.new_date)}` : `${s.text} → ${fmtDate(op.new_date)}`;
    }
    case "add_resource": return `Add ${op.item ? op.item.title : title(op.item_id)} to ${mod(op.module_id)}${op.role === "optional" ? " (optional)" : ""}`;
    case "remove_resource": return `Remove ${title(op.item_id)} from ${mod(op.module_id)}`;
    case "swap_resource": return `Replace ${title(op.old_item_id)} with ${title(op.new_item_id)} in ${mod(op.module_id)}`;
    case "mark_known": return `Mark ${mod(op.module_id)} as already known`;
    case "extend_module": return `Add ${plural(op.sessions, "session")} to ${mod(op.module_id)}`;
    case "add_module": return `Add the module “${op.module.title}”` + (op.before_module_id ? ` before ${mod(op.before_module_id)}` : "");
    case "remove_module": return `Remove the module ${mod(op.module_id)}`;
    case "extend_plan": return `Extend the plan by ${plural(op.weeks, "week")}`;
    case "restore_version": return `Restore version ${op.version}`;
    default: return op.op;
  }
}

function editForm(x) {
  const rows = x.change_set.map((op) => {
    const keep = h("input", { type: "checkbox", checked: true });
    const date = op.op === "move_session" ? h("input", { type: "date", value: op.new_date, "aria-label": "New date" }) : null;
    return { op, keep, date, el: h("label", { class: "edit-row" }, keep, opText(op, x.before), date) };
  });
  const save = () => {
    const ops = rows.filter((r) => r.keep.checked).map((r) => (r.date ? { ...r.op, new_date: r.date.value } : r.op));
    if (!ops.length) return toast("Keep at least one change, or dismiss the proposal instead.", { kind: "error" });
    return act("Applying your edited change", () => api("POST", `/api/proposals/${x.id}/edit`, { ops }));
  };
  return h("div", { class: "stack panel", hidden: true },
    h("p", { class: "small muted" }, "Untick what you don't want, or change a date, then accept."),
    rows.map((r) => r.el), h("div", { class: "row" }, h("button", { class: "button small", onclick: save }, "Accept with my edits")));
}

// Activity: updates, history, what we've covered

function renderActivity(el) {
  const unread = project().notifications.length;
  const tabs = h("div", { class: "segmented", role: "tablist", "aria-label": "Activity" },
    Object.entries(ACTIVITY_TABS).map(([key, label]) => h("button", {
      role: "tab", "aria-selected": String(app.activityTab === key), class: app.activityTab === key ? "selected" : "",
      onclick: () => select("activity", key),
    }, label, key === "updates" && unread ? h("span", { class: "count" }, unread) : null)));
  const body = h("div", { id: "activity-body" });
  el.replaceChildren(tabs, body);
  if (app.activityTab === "updates") renderUpdates(body);
  else body.append(h("p", { class: "muted" }, "Loading…"));
  if (app.activityTab !== "updates" && !app.loadingActivity) {
    app.loadingActivity = true;
    loadActivity().finally(() => { app.loadingActivity = false; });
  }
}

async function loadActivity() {
  const body = document.getElementById("activity-body");
  if (!body) return;
  if (app.activityTab === "history") await loadHistory(body);
  if (app.activityTab === "covered") await loadJournal(body);
}

function groupByDay(items) {
  const groups = [];
  for (const n of items) {
    const day = dayOf(n.created_at);
    if (!groups.length || groups[groups.length - 1].day !== day) groups.push({ day, items: [] });
    groups[groups.length - 1].items.push(n);
  }
  return groups;
}

function noticeList(items) {
  return groupByDay(items).map((g) => h("div", { class: "notice-day" },
    h("h4", {}, fmtDate(g.day, true)),
    g.items.map((n) => h("p", { class: "notice" }, h("span", { class: "tag" }, NOTICE_LABEL[n.type] || n.type), " ", n.text))));
}

function renderUpdates(el) {
  const p = project();
  const unread = p.notifications.slice().reverse();
  const read = p.recent_notifications.filter((n) => n.read);
  const cards = [];
  const question = p.session && p.session.flow === "checkin" ? p.session.messages.filter((m) => m.role === "planner").pop() : null;
  if (question) cards.push(h("div", { class: "card stack" }, h("h3", {}, "Check-in waiting"), h("p", {}, question.text),
    h("div", { class: "row" }, h("button", { class: "button small", onclick: () => select("checkins") }, "Answer it"))));
  if (p.proposals.length) cards.push(h("div", { class: "card row spread" }, h("p", {}, `${plural(p.proposals.length, "proposal")} waiting for you.`),
    h("button", { class: "button small ghost", onclick: () => select("proposals") }, "Review")));
  const list = h("div", { class: "card stack" },
    h("div", { class: "row spread" }, h("h2", {}, "New"),
      unread.length ? h("button", { class: "button small quiet", onclick: () => act("Marking as read", () => api("POST", "/api/notifications/read", { project_id: p.id })) }, "Mark all as read") : null),
    unread.length ? noticeList(unread) : h("p", { class: "muted" }, "You're all caught up."));
  const earlier = read.length ? h("details", { class: "card" }, h("summary", {}, `Earlier (${read.length})`), h("div", { class: "stack", style: "margin-top:8px" }, noticeList(read))) : null;
  el.replaceChildren(...[...cards, list, earlier].filter(Boolean));
}

async function loadHistory(el) {
  const p = project();
  if (!plan() || !plan().content) { el.replaceChildren(h("p", { class: "muted" }, "History appears once you've accepted a plan.")); return; }
  let data;
  try { data = await api("GET", `/api/projects/${p.id}/history`); } catch (error) { el.replaceChildren(h("p", { class: "status error" }, error.message)); return; }
  const current = plan().version;
  const versions = data.versions.map((v) => h("div", { class: "card stack" },
    h("div", { class: "row spread nowrap" },
      h("h3", {}, v.summary),
      v.number === current ? h("span", { class: "chip active" }, "current") :
        h("button", { class: "button small ghost", onclick: () => act("Restoring", () => api("POST", `/api/projects/${p.id}/history/${v.number}/restore`)) }, "Restore")),
    h("p", { class: "muted small" }, [`Version ${v.number}`, fmtDate(v.created_at),
      ["learner", "revert"].includes(v.trigger) ? null : TRIGGER_LABEL[v.trigger] || v.trigger, approvalText(v.approval)].filter(Boolean).join(" · ")),
    v.reason && v.reason !== v.summary ? h("p", {}, v.reason) : null));
  const dismissed = data.dismissed.length ? h("div", { class: "card stack" }, h("h2", {}, "Dismissed proposals"),
    data.dismissed.map((d) => h("p", {}, h("strong", {}, d.change_set.length ? d.change_set.map((op) => opText(op)).join("; ") : "A plan"), ` — ${d.dismissal_reason}`))) : null;
  el.replaceChildren(...[h("p", { class: "muted" }, "Every version is kept. Restoring creates a new version, so nothing is lost."),
    ...versions, dismissed].filter(Boolean));
}

function approvalText(a) {
  if (a.startsWith("rule:")) {
    const names = a.slice(5).split("+").map((n) => RULE_LABEL[n] || n.replace(/_/g, " "));
    return `applied by your “${names.join("” and “")}” rule${names.length > 1 ? "s" : ""}`;
  }
  return { accepted: "you accepted it", edited: "you accepted it with edits", learner_edit: "your edit", restore: "you restored it" }[a] || a;
}

async function loadJournal(el) {
  const p = project();
  let data;
  try { data = await api("GET", `/api/projects/${p.id}/journal`); } catch (error) { el.replaceChildren(h("p", { class: "status error" }, error.message)); return; }
  if (!data.entries.length) {
    el.replaceChildren(h("div", { class: "card" }, h("p", { class: "muted" }, "No entries yet. When you end a chat session, I'll note what we covered here.")));
    return;
  }
  el.replaceChildren(...data.entries.slice().reverse().map((e) => h("div", { class: "card stack" },
    h("h3", {}, fmtDate(e.date, true)),
    h("p", {}, e.discussed),
    e.hard_points ? h("p", {}, h("strong", {}, "Felt hard: "), e.hard_points) : null,
    e.pace ? h("p", { class: "muted" }, h("strong", {}, "Pace: "), e.pace) : null)));
}

// Settings: every change saves on its own

function videoKeyCard(serverKey) {
  const saved = remember(YOUTUBE_KEY);
  const input = h("input", { type: "password", class: "grow", autocomplete: "off", spellcheck: "false",
    placeholder: saved ? "Paste a new key to replace yours" : "Paste your YouTube Data API key", "aria-label": "YouTube API key" });
  const status = h("p", { class: "small muted", role: "status" },
    saved ? "Your key is saved in this browser. Plans you build here include videos." : "No key saved in this browser.");
  const save = h("button", { class: "button small", type: "button" }, "Save and test");
  const remove = saved ? h("button", { class: "button small quiet", type: "button" }, "Remove my key") : null;
  save.addEventListener("click", async () => {
    const key = input.value.trim();
    if (!key) { input.focus(); return; }
    save.disabled = true;
    status.textContent = "Testing the key with YouTube…";
    try {
      const result = await api("POST", "/api/videos/check", undefined, key);
      if (!result.ok) { status.textContent = result.error; toast(result.error, { kind: "error" }); return; }
      remember(YOUTUBE_KEY, key);
      toast("YouTube key saved. Plans you build now include videos.");
      loadSettings();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      save.disabled = false;
    }
  });
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") save.click(); });
  if (remove) remove.addEventListener("click", () => {
    try { localStorage.removeItem(YOUTUBE_KEY); } catch { /* storage is optional */ }
    toast("Your YouTube key was removed from this browser.");
    loadSettings();
  });
  return h("div", { class: "card stack" }, h("h2", {}, "Video search"),
    h("p", { class: "muted small" }, serverKey
      ? "This app already searches YouTube for lectures. You can use your own YouTube key instead."
      : "Plans include YouTube lectures only with your own YouTube Data API key. Without one, plans use papers, books and Wikipedia."),
    h("p", { class: "muted small" }, "Your key stays in this browser. It goes with each request to this app, which uses it to search YouTube and never saves it. ",
      h("a", { href: "https://developers.google.com/youtube/v3/getting-started", target: "_blank", rel: "noopener" }, "How to get a key")),
    h("div", { class: "row" }, input, save, remove),
    status);
}

async function saveSettings(body, label) {
  try {
    await api("PUT", "/api/settings", body);
    toast(label || "Saved.");
    app.state = await api("GET", "/api/state" + (app.projectId ? `?project_id=${encodeURIComponent(app.projectId)}` : ""));
    renderHeader();
    return true;
  } catch (error) {
    toast(error.message, { kind: "error" });
    loadSettings();
    return false;
  }
}

async function loadSettings() {
  const el = document.getElementById("view-settings");
  let s;
  try { s = await api("GET", "/api/settings"); } catch (error) { el.replaceChildren(h("p", { class: "status error" }, error.message)); return; }
  const rules = s.approval_rules;
  const custom = h("div", { class: "stack" });
  const saveRules = () => {
    const chosen = el.querySelector("input[name=preset]:checked");
    return saveSettings({ approval_rules: { preset: chosen && chosen.value ? chosen.value : null, custom: [...custom.children].map((r) => r.read()) } },
      "Approval rules saved.");
  };
  const presets = Object.entries(s.presets).map(([value, label]) =>
    h("label", {}, h("input", { type: "radio", name: "preset", value, checked: rules.preset === value, onchange: saveRules }), label));
  presets.push(h("label", {}, h("input", { type: "radio", name: "preset", value: "", checked: !rules.preset, onchange: saveRules }), "Only my custom rules"));
  const addRule = (rule, save) => {
    const name = h("input", { value: rule.name || "", placeholder: "Rule name", "aria-label": "Rule name", onchange: saveRules });
    const operation = h("select", { "aria-label": "Change", onchange: saveRules },
      ["move_session", "add_resource", "remove_resource", "swap_resource", "mark_known", "extend_module", "add_module", "remove_module", "extend_plan", "restore_version"]
        .map((o) => h("option", { value: o, selected: rule.operation === o }, o.replace(/_/g, " "))));
    const days = h("input", { type: "number", min: 0, value: rule.max_days ?? "", placeholder: "max days", class: "narrow", "aria-label": "Max days", onchange: saveRules });
    const role = h("select", { "aria-label": "Role", onchange: saveRules }, h("option", { value: "" }, "any role"),
      h("option", { value: "optional", selected: rule.role === "optional" }, "optional only"), h("option", { value: "core", selected: rule.role === "core" }, "core only"));
    const row = h("div", { class: "row rule" }, name, operation, days, role,
      h("button", { class: "button small quiet", onclick: () => { row.remove(); saveRules(); } }, "Remove"));
    row.read = () => ({ name: name.value.trim() || operation.value.replace(/_/g, " "), operation: operation.value,
      max_days: days.value === "" ? null : Number(days.value), role: role.value || null });
    custom.append(row);
    if (save) saveRules();
  };
  rules.custom.forEach((r) => addRule(r, false));
  const tz = h("input", { value: s.settings.timezone, "aria-label": "Time zone" });
  const hour = h("input", { type: "number", min: 0, max: 23, value: s.settings.checkin_hour, class: "narrow", "aria-label": "Check-in hour" });
  const saveTime = () => saveSettings({ settings: { timezone: tz.value.trim() || "UTC", checkin_hour: Number(hour.value) } }, "Check-in time saved.");
  tz.addEventListener("change", saveTime);
  hour.addEventListener("change", saveTime);
  const projects = Object.entries(s.projects).map(([id, p]) => {
    const tracking = h("input", { type: "checkbox", checked: p.tracking_on, disabled: p.state !== "active" });
    const radar = h("input", { type: "checkbox", checked: p.radar_on, disabled: !["active", "radar_only"].includes(p.state) });
    const cadence = h("select", { "aria-label": `Radar cadence for ${p.title}` }, h("option", { value: "weekly", selected: p.radar_cadence === "weekly" }, "week"),
      h("option", { value: "monthly", selected: p.radar_cadence === "monthly" }, "month"));
    tracking.addEventListener("change", () => saveSettings({ projects: { [id]: { tracking_on: tracking.checked } } }, tracking.checked ? "Check-ins on." : "Check-ins off."));
    radar.addEventListener("change", async () => {
      if (!radar.checked && p.state === "radar_only" && !(await confirmAction("Turning updates off archives this plan. Everything is kept.", "Turn updates off"))) { radar.checked = true; return; }
      if (await saveSettings({ projects: { [id]: { radar_on: radar.checked } } }, radar.checked ? "Radar on." : "Radar off.")) loadSettings();
    });
    cadence.addEventListener("change", () => saveSettings({ projects: { [id]: { radar_cadence: cadence.value } } }, "Radar cadence saved."));
    return h("div", { class: "plan-setting" }, h("div", { class: "row" }, h("strong", {}, p.title), h("span", { class: "chip " + p.state }, p.state.replace("_", " "))),
      h("div", { class: "row" }, h("label", {}, tracking, "Check-ins and mastery checks"), h("label", {}, radar, "Radar"), h("label", {}, "every", cadence)));
  });
  const patterns = h("div", { class: "stack" });
  const readPatterns = () => [...patterns.children].map((r) => r.read()).filter((p) => p.text.trim());
  const savePatterns = () => saveSettings({ patterns: readPatterns() }, "Notes saved.");
  const addPattern = (pat) => {
    const text = h("input", { value: pat.text || "", class: "grow", "aria-label": "Note about you", placeholder: "Something I should know about how you learn", onchange: savePatterns });
    const row = h("div", { class: "row" }, text, pat.source ? h("span", { class: "muted small" }, pat.source === "learner" ? "added by you" : "learned from our chats") : null,
      h("button", { class: "button small quiet", onclick: () => { row.remove(); savePatterns(); } }, "Delete"));
    row.read = () => ({ id: pat.id, text: text.value });
    patterns.append(row);
    return text;
  };
  s.patterns.forEach(addPattern);
  const videos = videoKeyCard(s.videos_server_key);
  const dev = h("input", { type: "checkbox", checked: devTrace(), onchange: (e) => {
    remember("devTrace", e.target.checked ? "on" : "off"); renderHeader(); toast(e.target.checked ? "Trace shown." : "Trace hidden.");
  } });
  el.replaceChildren(...[
    backHome(),
    h("p", { class: "muted" }, "Changes save as you make them."),
    h("div", { class: "card stack" }, h("h2", {}, "Approval rules"), h("p", { class: "muted small" }, "For all your plans. Changes that match a rule apply on their own; everything else waits in Proposals."),
      h("fieldset", { class: "stack" }, h("legend", {}, "Preset"), presets),
      h("fieldset", { class: "stack" }, h("legend", {}, "Custom rules"), custom,
        h("div", { class: "row" }, h("button", { class: "button small ghost", onclick: () => addRule({ operation: "move_session", max_days: 1 }, true) }, "Add a rule")))),
    h("div", { class: "card stack" }, h("h2", {}, "Check-in time"), h("p", { class: "muted small" }, "For all your plans."),
      h("div", { class: "row" }, h("label", {}, "Time zone", tz), h("label", {}, "Hour", hour))),
    h("div", { class: "card stack" }, h("h2", {}, "Each plan"),
      projects.length ? projects : h("p", { class: "muted" }, "No plans yet.")),
    h("div", { class: "card stack" }, h("h2", {}, "What I've noticed about you"),
      h("p", { class: "muted small" }, "Notes I learn from check-ins and dismissals. Correct or delete anything that's wrong."),
      patterns, h("div", { class: "row" }, h("button", { class: "button small ghost", onclick: () => addPattern({}).focus() }, "Add a note"))),
    videos,
    h("div", { class: "card stack" }, h("h2", {}, "Developer"),
      h("label", {}, dev, "Show the Trace view (every model request, tool call and review round)")),
  ].filter(Boolean));
}

// Trace

async function loadTrace() {
  try {
    const data = await api("GET", `/api/trace?since=${app.traceSeq}`);
    app.trace.push(...data.events);
    app.trace = app.trace.slice(-1500);
    app.traceSeq = data.last_seq;
  } catch (error) { toast(error.message, { kind: "error" }); }
  if (app.view === "trace") renderTrace(document.getElementById("view-trace"));
}

const TRACE_GROUPS = {
  all: () => true,
  model: (e) => e.kind.startsWith("model_"),
  tools: (e) => e.kind.startsWith("tool"),
  review: (e) => e.role === "reviewer" || ["review_round", "planner_responses"].includes(e.kind),
  rules: (e) => ["rule_decision", "change_rejected", "proposal_created", "proposal_accepted", "proposal_dismissed", "learner_edit", "restore", "trigger"].includes(e.kind),
  problems: (e) => ["validation_failure", "change_rejected", "chat_turn_corrected", "run_failed", "model_error", "tool_limit"].includes(e.kind) || e.error === true,
};

function traceKind(e) {
  if (e.role === "reviewer" || e.kind === "review_round") return "reviewer";
  if (e.kind.startsWith("tool")) return "tool";
  if (TRACE_GROUPS.problems(e)) return "problem";
  return "";
}

function traceLine(e) {
  switch (e.kind) {
    case "model_request": return `${e.role} request · ${e.purpose} · skills: ${e.skills.join(", ")} · tools offered: ${e.tools_offered.join(", ")}`;
    case "model_response": return `${e.role} response · ${e.purpose}` + (e.tool_calls && e.tool_calls.length ? ` · calls ${e.tool_calls.map((c) => c.name).join(", ")}` : "") + (e.errors && e.errors.length ? " · invalid" : "") + (e.repairs ? " · format fixed in code" : "");
    case "tool_call": return `${e.tool}(${JSON.stringify(e.args)})` + (e.error ? " · error" : "");
    case "review_round": return `review round ${e.round}: ${e.verdict}, ${plural(e.issues.length, "issue")}`;
    case "planner_responses": return `planner responses to round ${e.round}` + (e.final ? " (final call)" : "");
    case "validation_failure": return `validation failed · ${e.purpose}`;
    case "rule_decision": return `rules: ${e.auto ? "auto-applied by " + e.rule : "needs the learner"} · ${e.change}`;
    case "trigger": return `trigger · ${e.trigger}`;
    default: return e.kind.replace(/_/g, " ") + (e.purpose ? ` · ${e.purpose}` : "");
  }
}

function renderTrace(el) {
  const filter = h("select", { "aria-label": "Filter", onchange: (ev) => { app.traceFilter = ev.target.value; renderTrace(el); } },
    Object.keys(TRACE_GROUPS).map((k) => h("option", { value: k, selected: app.traceFilter === k }, k)));
  const events = app.trace.filter(TRACE_GROUPS[app.traceFilter]).slice().reverse().slice(0, 400);
  el.replaceChildren(...[
    backHome(),
    h("div", { class: "row spread" }, h("div", {}, h("h2", {}, "Trace"),
      h("p", { class: "muted small" }, "Every model request, tool call, review round, validation failure and rule decision. For development and Demo Day.")),
      h("div", { class: "row" }, filter, h("button", { class: "button small ghost", onclick: loadTrace }, "Refresh"))),
    ...(events.length ? events.map((e) => {
      const detail = { ...e };
      delete detail.seq; delete detail.at; delete detail.kind;
      return h("details", { class: "trace-event" },
        h("summary", {}, h("span", { class: "kind " + traceKind(e) }, e.role || e.kind.split("_")[0]), " ", traceLine(e),
          e.scripted ? h("span", { class: "muted small" }, " · scripted") : null,
          h("span", { class: "muted small" }, ` · #${e.seq}`)),
        h("pre", {}, JSON.stringify(detail, null, 2)));
    }) : [h("p", { class: "muted" }, "No events yet.")]),
  ].filter(Boolean));
}

// Live model requests: a drawer that rolls in from the right and follows the trace while it is open.

const watch = { open: false, events: [], seq: 0, timer: null, follow: true, expanded: new Set() };

function setWatch(open) {
  watch.open = open;
  remember("watch", open ? "open" : "closed");
  document.body.classList.toggle("watching", open);
  document.getElementById("watch").inert = !open;
  document.getElementById("watch-toggle").setAttribute("aria-expanded", String(open));
  clearInterval(watch.timer);
  if (open) {
    pollWatch();
    watch.timer = setInterval(pollWatch, 800);
  }
}

async function pollWatch() {
  let data;
  try { data = await api("GET", `/api/trace?since=${watch.seq}`); } catch { return; } // best effort, like progress
  if (data.last_seq < watch.seq) watch.events = []; // the server restarted
  watch.seq = data.last_seq;
  if (!data.events.length && watch.events.length) return;
  watch.events.push(...data.events);
  watch.events = watch.events.slice(-1500);
  renderWatch();
}

// Pairs each request with its reply and the tools that reply asked for; every other event is its own row.
function watchItems() {
  const items = [];
  let last = null;
  for (const e of watch.events) {
    if (e.kind === "model_request") {
      last = { id: e.seq, req: e, res: null, tools: [] };
      items.push(last);
    } else if ((e.kind === "model_response" || e.kind === "model_error") && last && !last.res && last.req.purpose === e.purpose) {
      last.res = e;
    } else if (e.kind === "tool_call" && last && last.res) {
      last.tools.push(e);
    } else {
      items.push({ id: e.seq, event: e });
    }
  }
  return items;
}

function callStatus(call) {
  if (!call.res) return ["pending", "waiting…"];
  if (call.res.kind === "model_error") return ["failed", "failed"];
  if (call.res.errors && call.res.errors.length) return ["failed", "invalid"];
  if (call.res.repairs) return ["", "ok · fixed"];
  return ["", "ok"];
}

function seconds(from, to) {
  return ((new Date(to) - new Date(from)) / 1000).toFixed(1) + "s";
}

function messageBlock(m) {
  const calls = (m.tool_calls || []).map((c) => `→ ${c.name}(${JSON.stringify(c.args)})`).join("\n");
  return h("div", { class: "msg-block " + m.type }, h("span", { class: "who" }, m.type),
    m.content ? h("pre", {}, m.content) : null, calls ? h("pre", {}, calls) : null);
}

function renderCall(call) {
  const { req, res } = call;
  const [state, label] = callStatus(call);
  const usage = res && res.usage;
  const asked = res && res.tool_calls && res.tool_calls.length ? " → " + res.tool_calls.map((c) => c.name).join(", ") : "";
  const messages = req.messages || [];
  const recent = messages.slice(-6);
  const earlier = messages.slice(0, -6);
  const reply = !res ? [h("p", { class: "muted" }, "Waiting for the model…")]
    : res.kind === "model_error" ? [h("pre", {}, res.error)]
    : [
      res.output ? h("pre", {}, JSON.stringify(res.output, null, 2)) : null,
      res.content ? messageBlock({ type: "ai", content: res.content, tool_calls: res.tool_calls }) : null,
      !res.content && res.tool_calls && res.tool_calls.length ? messageBlock({ type: "ai", content: "", tool_calls: res.tool_calls }) : null,
      res.errors && res.errors.length ? h("pre", { class: "status error" }, res.errors.join("\n")) : null,
      res.repairs ? h("p", { class: "muted small" }, "Format fixed in code, with no extra request:") : null,
      res.repairs ? h("pre", {}, res.repairs.join("\n")) : null,
      res.finish_reason ? h("p", { class: "muted small" }, `finish: ${res.finish_reason}`) : null,
    ];
  const details = h("details", { class: "call " + state, open: watch.expanded.has(call.id) },
    h("summary", {},
      h("span", { class: "call-status " + state }, label),
      h("span", { class: "kind " + (req.role === "reviewer" ? "reviewer" : "") }, req.role),
      h("strong", {}, req.purpose), res && res.attempt > 1 ? h("span", { class: "muted" }, `try ${res.attempt}`) : null,
      asked ? h("span", { class: "muted" }, asked) : null,
      req.scripted ? h("span", { class: "muted small" }, "scripted") : null,
      h("span", { class: "call-meta" }, [
        req.at.slice(11, 19),
        res ? seconds(req.at, res.at) : null,
        usage ? `${usage.input_tokens ?? "?"} in / ${usage.output_tokens ?? "?"} out` : null,
      ].filter(Boolean).join(" · "))),
    h("div", { class: "call-body" },
      h("p", { class: "muted small" }, `Skills: ${(req.skills || []).join(", ") || "none"} · Tools offered: ${(req.tools_offered || []).join(", ") || "none"}`),
      h("h4", {}, `Sent · ${plural(messages.length, "message")}`),
      earlier.length ? h("details", { class: "inline-details" }, h("summary", {}, `${plural(earlier.length, "earlier message")}`), earlier.map(messageBlock)) : null,
      recent.map(messageBlock),
      h("h4", {}, "Reply"), reply,
      call.tools.length ? [h("h4", {}, "Tools run"), call.tools.map((t) =>
        h("details", { class: "tool-run" + (t.error ? " error" : "") },
          h("summary", {}, `${t.tool}(${JSON.stringify(t.args)})${t.error ? " · error" : ""}`), h("pre", {}, t.result || "")))] : null));
  details.addEventListener("toggle", () => {
    if (details.open) watch.expanded.add(call.id); else watch.expanded.delete(call.id);
  });
  return details;
}

// The same detail the server terminal prints: the event's own fields, compacted.
function watchEventLine(e) {
  const extras = { ...e };
  for (const key of ["seq", "at", "kind", "project_id", "messages", "scripted"]) delete extras[key];
  const text = Object.keys(extras).length ? JSON.stringify(extras) : "";
  return text.length > 220 ? text.slice(0, 219) + "…" : text;
}

function renderWatchEvent(e) {
  const detail = { ...e };
  delete detail.seq; delete detail.at; delete detail.kind;
  const row = h("details", { class: "watch-event " + traceKind(e), open: watch.expanded.has(e.seq) },
    h("summary", {}, h("span", { class: "call-meta" }, e.at.slice(11, 19)), " ",
      h("span", { class: "kind " + traceKind(e) }, e.kind.replace(/_/g, " ")), " ", watchEventLine(e)),
    h("pre", {}, JSON.stringify(detail, null, 2)));
  row.addEventListener("toggle", () => {
    if (row.open) watch.expanded.add(e.seq); else watch.expanded.delete(e.seq);
  });
  return row;
}

function renderWatch() {
  const list = document.getElementById("watch-list");
  const items = watchItems();
  const calls = items.filter((i) => i.req);
  const tokens = calls.reduce((sum, c) => sum + ((c.res && c.res.usage && c.res.usage.input_tokens) || 0) + ((c.res && c.res.usage && c.res.usage.output_tokens) || 0), 0);
  document.getElementById("watch-summary").textContent = calls.length
    ? `${plural(calls.length, "request")}${tokens ? ` · ${tokens.toLocaleString()} tokens` : ""}${calls.some((c) => !c.res) ? " · one in flight" : ""}`
    : "Live: every model request, tool call and event, as the terminal prints them.";
  const nearBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 40;
  list.replaceChildren(...(items.length ? items.slice(-400).map((i) => i.req ? renderCall(i) : renderWatchEvent(i.event))
    : [h("p", { class: "muted" }, "Nothing yet. Start something in the app and every model request and event appears here as it happens.")]));
  if (watch.follow && (nearBottom || !list.dataset.drawn)) list.scrollTop = list.scrollHeight;
  list.dataset.drawn = "yes";
}

document.getElementById("watch-toggle").addEventListener("click", () => setWatch(!watch.open));
document.getElementById("watch-close").addEventListener("click", () => setWatch(false));
document.getElementById("watch-follow").addEventListener("change", (e) => { watch.follow = e.target.checked; renderWatch(); });
document.getElementById("watch-clear").addEventListener("click", () => { watch.events = []; watch.expanded.clear(); renderWatch(); });
document.addEventListener("keydown", (e) => {
  if (e.key !== "`" || e.metaKey || e.ctrlKey || e.altKey || !devTrace()) return;
  if (e.target.closest("input, textarea, select, [contenteditable]")) return;
  e.preventDefault();
  setWatch(!watch.open);
});

// Start

document.querySelectorAll("#project-tabs button").forEach((b) => b.addEventListener("click", () => select(b.dataset.view)));
async function moveClock(label, fn) {
  const result = await act(label, fn);
  if (!result) return;
  const news = [...new Set(result.ran)].map((k) => NEXT_DAY_NEWS[k]).filter(Boolean);
  toast(`It's now ${fmtDate(result.today, true)}. ${news.length ? news.join(" ") : "Nothing was due."}`);
  if (app.inProject && result.ran.includes("checkin") && project() && project().session && project().session.flow === "checkin") select("checkins");
  else if (app.inProject && app.view !== "chat" && result.ran.some((k) => ["mastery", "plan_end"].includes(k))) select("chat");
}
document.getElementById("next-day").addEventListener("click", () => moveClock("Moving one day forward", () => api("POST", "/api/clock/next-day")));
document.getElementById("reset-date").addEventListener("click", () => moveClock("Going back to today", () => api("POST", "/api/clock/set", { date: null })));
// Applied on Enter or leaving the field: Chrome fires change on every typed segment, such as year 0002.
const simDate = document.getElementById("sim-date");
function applySimDate() {
  const value = simDate.value;
  if (!value || value === app.state.today) return;
  if (value < simDate.min || value > simDate.max) { simDate.value = app.state.today; toast("Pick a date between today and a year from now."); return; }
  moveClock("Moving the clock", () => api("POST", "/api/clock/set", { date: value })).then(() => { simDate.value = app.state.today; });
}
simDate.addEventListener("blur", applySimDate);
simDate.addEventListener("keydown", (e) => { if (e.key === "Enter") simDate.blur(); });
document.addEventListener("click", (e) => {
  document.querySelectorAll("details.menu[open], details.session[open]").forEach((d) => { if (!d.contains(e.target)) d.open = false; });
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") document.querySelectorAll("details.menu[open], details.session[open]").forEach((d) => { d.open = false; });
});
window.addEventListener("hashchange", () => {
  const target = location.hash.slice(1);
  if (target && !target.startsWith(app.view)) select(target);
});

(async function start() {
  app.projectId = remember("project");
  try { await refresh(); } catch (error) { toast(error.message, { kind: "error" }); return; }
  if (devTrace() && remember("watch") === "open") setWatch(true);
  const saved = location.hash.slice(1) || remember("view") || "home";
  const target = LEGACY_VIEWS[saved] || saved;
  const area = target.split("/")[0];
  const wasInside = remember("inProject") === "yes";
  if (app.projectId && project() && area !== "home" && (wasInside || !["settings", "trace"].includes(area))) app.inProject = true;
  select(target);
})();
