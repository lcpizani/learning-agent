"use strict";

// Learning Agent dashboard: one page, nine views, a small JSON API.
// All text is inserted as text nodes, never as HTML.

const VIEWS = ["home", "chat", "plan", "proposals", "history", "journal", "away", "settings", "trace"];
const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const DAY_LABEL = { mon: "Mon", tue: "Tue", wed: "Wed", thu: "Thu", fri: "Fri", sat: "Sat", sun: "Sun" };
const FLOW_LABEL = { intake: "Intake interview", chat: "Chat", checkin: "Check-in", mastery: "Mastery check", ending: "Plan wrap-up", rebuild: "Rebuilding" };
const TRIGGER_LABEL = { intake: "New plan", checkin: "After a check-in", catch_up: "Catch-up", mastery: "Revisit",
  radar: "New material", extension: "Extension", learner: "Your request", revert: "Undo" };
const TRIGGER_INTRO = {
  catch_up: "Your dates went stale while you were away. This moves your remaining sessions forward from today, in the same order.",
  mastery: "The mastery check showed this module needs another pass.",
  radar: "I found new material that fits your plan.",
  checkin: "Based on your last check-in.",
  extension: "You asked for more time on this plan.",
};
const DISMISS_REASONS = ["already done", "not needed", "prefer the current plan"];

const app = {
  state: null,
  view: "home",
  projectId: null,
  busy: false,
  trace: [],
  traceSeq: 0,
  traceFilter: "all",
  editing: {},
};

// Extension points filled in by later sections of this file.
const hooks = { lifecycleActions: null, endSessionButton: null, chatChoices: null, planActions: null };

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
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

function remember(key, value) {
  try { if (value === undefined) return localStorage.getItem(key); localStorage.setItem(key, value); } catch { return null; }
  return value;
}

function fmtDate(iso) {
  if (!iso) return "";
  const d = new Date(iso.length === 10 ? iso + "T12:00:00" : iso);
  return d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

function addDays(iso, n) {
  const d = new Date(iso + "T12:00:00Z");
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

function weekday(iso) {
  return DAYS[(new Date(iso + "T12:00:00Z").getUTCDay() + 6) % 7];
}

function uuid() {
  return (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2)).slice(0, 12);
}

function setStatus(text, kind) {
  const el = document.getElementById("status");
  if (!text) { el.hidden = true; return; }
  el.hidden = false;
  el.className = "status" + (kind === "error" ? " error" : "");
  el.textContent = text;
}

async function api(method, path, body) {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = {};
  try { data = await response.json(); } catch { data = {}; }
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status}).`);
  return data;
}

async function act(label, fn) {
  if (app.busy) return;
  app.busy = true;
  document.body.setAttribute("aria-busy", "true");
  document.querySelectorAll("button").forEach((b) => { b.disabled = true; });
  setStatus(label + "…");
  try {
    const result = await fn();
    setStatus("");
    await refresh();
    return result;
  } catch (error) {
    setStatus(error.message, "error");
    await refresh().catch(() => {});
  } finally {
    app.busy = false;
    document.body.removeAttribute("aria-busy");
    document.querySelectorAll("button").forEach((b) => { b.disabled = false; });
  }
}

function project() { return app.state && app.state.project; }
function plan() { return project() && project().plan; }
function itemOf(id) { return (project() && project().items[id]) || { title: id, url: "", origin: id.startsWith("learner:") ? "learner" : "agent" }; }

// Data

async function refresh() {
  const query = app.projectId ? `?project_id=${encodeURIComponent(app.projectId)}` : "";
  app.state = await api("GET", "/api/state" + query);
  if (app.state.project) {
    app.projectId = app.state.project.id;
    remember("project", app.projectId);
  }
  render();
}

function select(view) {
  app.view = VIEWS.includes(view) ? view : "home";
  if (app.view !== "home" && !project() && !["settings", "trace"].includes(app.view)) app.view = "home";
  remember("view", app.view);
  if (location.hash !== "#" + app.view) history.replaceState(null, "", "#" + app.view);
  render();
  if (app.view === "trace") loadTrace();
  if (app.view === "history") loadHistory();
  if (app.view === "journal") loadJournal();
  if (app.view === "settings") loadSettings();
}

// Header and tabs

function renderHeader() {
  const s = app.state;
  const inside = app.view !== "home";
  const p = inside ? project() : null;
  document.getElementById("project-title").textContent = p ? p.title : "All plans";
  document.getElementById("project-tabs").hidden = !inside;
  const chip = document.getElementById("project-state");
  chip.hidden = !p;
  if (p) { chip.textContent = p.state.replace("_", " "); chip.className = "chip " + p.state; }
  document.getElementById("mode-badge").hidden = !s.scripted;
  const sim = document.getElementById("sim-date");
  sim.hidden = !s.simulated_date;
  sim.textContent = s.simulated_date ? `Simulated: ${fmtDate(s.simulated_date)}` : "";
  const proposals = p ? p.proposals.length : 0;
  const away = p ? p.notifications.length : 0;
  const cp = document.getElementById("count-proposals");
  cp.hidden = !proposals; cp.textContent = proposals;
  const ca = document.getElementById("count-away");
  ca.hidden = !away; ca.textContent = away;
  document.querySelectorAll(".tabs button").forEach((b) => {
    if (b.dataset.view === app.view) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  });
}

function render() {
  if (!app.state) return;
  renderHeader();
  for (const view of VIEWS) {
    const el = document.getElementById("view-" + view);
    el.classList.toggle("shown", view === app.view);
  }
  const renderers = { home: renderHome, chat: renderChat, plan: renderPlan, proposals: renderProposals,
    away: renderAway, trace: renderTrace };
  if (renderers[app.view]) renderers[app.view](document.getElementById("view-" + app.view));
}

function noProject(el, text) {
  el.replaceChildren(h("div", { class: "card" }, h("p", {}, text || "Start a project first."),
    h("button", { class: "button", onclick: () => select("home") }, "Go to all plans")));
}

// Home: every plan as a card; clicking one opens its dashboard

async function openProject(id, view) {
  app.projectId = id;
  await refresh();
  select(view || (plan() && plan().content ? "plan" : "chat"));
}

function planCard(entry) {
  const progress = entry.progress;
  const pct = progress && progress.sessions ? Math.round((100 * progress.sessions_done) / progress.sessions) : 0;
  const a = entry.attention;
  const chips = [];
  const jump = (label, view) => h("button", { onclick: (e) => { e.stopPropagation(); openProject(entry.id, view); } }, label);
  if (a.intake) chips.push(jump("Interview in progress", "chat"));
  if (a.checkin) chips.push(jump("Check-in waiting", "chat"));
  if (a.mastery) chips.push(jump("Mastery check open", "chat"));
  if (entry.awaiting) chips.push(jump(entry.awaiting === "updates_choice" ? "Choose updates" : "Plan ended: what next?", "chat"));
  if (a.proposals) chips.push(jump(`${a.proposals} proposal${a.proposals > 1 ? "s" : ""}`, "proposals"));
  if (a.unread) chips.push(jump(`${a.unread} update${a.unread > 1 ? "s" : ""}`, "away"));
  const actions = h("div", { class: "row", onclick: (e) => e.stopPropagation() }, lifecycleButtons(entry, false));
  const card = h("article", { class: "card plan-card", tabindex: 0, role: "link", "aria-label": `Open ${entry.title}`,
      onclick: () => openProject(entry.id),
      onkeydown: (e) => { if (e.key === "Enter" && e.target === card) openProject(entry.id); } },
    h("div", { class: "row spread" }, h("h3", {}, entry.title), h("span", { class: "chip " + entry.state }, entry.state.replace("_", " "))),
    progress ? h("div", { class: "stack" },
      h("div", { class: "bar", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 }, h("span", { style: `width:${pct}%` })),
      h("p", { class: "small muted" }, `${progress.sessions_done}/${progress.sessions} sessions · ${progress.modules_done}/${progress.modules} modules done`))
      : h("p", { class: "small muted" }, a.proposals ? "Plan ready to review" : "Setting up the plan"),
    h("p", { class: "small" }, entry.next_session
      ? [h("strong", {}, "Next: "), `${fmtDate(entry.next_session.date)} · ${entry.next_session.module}`]
      : h("span", { class: "muted" }, entry.state === "active" && progress ? "No upcoming sessions" : "")),
    chips.length ? h("div", { class: "attention" }, chips) : null,
    actions);
  return card;
}

function renderHome(el) {
  const s = app.state;
  const input = h("textarea", { id: "new-topic", placeholder: "I want to learn reinforcement learning, to read research papers…", rows: 3 });
  const start = async () => {
    const message = input.value.trim();
    if (!message) return input.focus();
    const result = await act("Starting your plan", () => api("POST", "/api/projects", { message }));
    if (!result) return;
    if (result.declined) {
      app.declined = { message, reply: result.message };
      render();
    } else if (result.project_id) {
      app.declined = null;
      await openProject(result.project_id, "chat");
    } else if (result.error) {
      setStatus(result.error, "error");
    }
  };
  const live = s.projects.filter((p) => p.state !== "archived");
  const archived = s.projects.filter((p) => p.state === "archived");
  const children = [
    h("div", { class: "row spread home-head" },
      h("div", {}, h("h2", {}, "Your plans"), h("p", { class: "muted" }, "Open a plan to see its chat, calendar, proposals and history.")),
      h("div", { class: "row" },
        h("button", { class: "button small quiet", onclick: () => select("settings") }, "Settings"),
        h("button", { class: "button small quiet", onclick: () => select("trace") }, "Trace"))),
  ];
  if (live.length) children.push(h("div", { class: "plans" }, live.map(planCard)));
  else children.push(h("div", { class: "card" }, h("p", { class: "muted" }, "No plans yet. Start one below.")));
  children.push(h("div", { class: "card stack" },
    h("h2", {}, "Start a new plan"),
    h("p", { class: "muted" }, "Tell me what you want to learn and why. I'll ask a few questions, research real sources and propose a plan."),
    input,
    h("div", { class: "row" }, h("button", { class: "button", onclick: start }, "Start"))));
  if (app.declined) {
    children.push(h("div", { class: "card stack" },
      h("div", { class: "msg learner" }, app.declined.message),
      h("div", { class: "msg planner" }, h("span", { class: "who" }, "Planner"), app.declined.reply)));
  }
  if (archived.length) {
    children.push(h("h2", { style: "margin-top:8px" }, "Archived"), h("div", { class: "plans" }, archived.map(planCard)));
  }
  el.replaceChildren(...children);
}

function lifecycleButtons(entry, current) {
  return hooks.lifecycleActions ? hooks.lifecycleActions(entry, current) : null;
}

// Chat

function renderChat(el) {
  const p = project();
  if (!p) return noProject(el);
  const session = p.session;
  const log = h("div", { class: "chat", id: "chat-log" });
  for (const m of (session ? session.messages : [])) {
    const who = m.role === "learner" ? "You" : m.role === "planner" ? "Planner" : "";
    log.append(h("div", { class: "msg " + m.role }, who && m.role !== "learner" ? h("span", { class: "who" }, who) : null, m.text));
  }
  if (!session || !session.messages.length) log.append(h("p", { class: "muted" }, "No messages yet."));
  const box = h("textarea", { placeholder: "Write to your planner…", rows: 2, "aria-label": "Message" });
  const send = async () => {
    const message = box.value.trim();
    if (!message) return box.focus();
    box.value = "";
    await act("The planner is thinking", () => api("POST", "/api/chat", { project_id: p.id, message }));
  };
  box.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
  const flow = session ? FLOW_LABEL[session.flow] || session.flow : "Chat";
  el.replaceChildren(h("div", { class: "card" },
    h("div", { class: "row spread" }, h("h2", {}, "Chat"), h("div", { class: "row" }, h("span", { class: "chip" }, flow), endSessionButton(p))),
    log,
    hooks.chatChoices ? hooks.chatChoices(p) : null,
    h("div", { class: "composer" }, box, h("button", { class: "button", onclick: send }, "Send"))));
  log.scrollTop = log.scrollHeight;
}

function endSessionButton(p) {
  return hooks.endSessionButton ? hooks.endSessionButton(p) : null;
}

// Plan and calendar

function renderPlan(el) {
  const p = project();
  if (!p) return noProject(el);
  const pl = plan();
  if (!pl || !pl.content) {
    const waiting = p.proposals.some((x) => x.draft);
    return el.replaceChildren(h("div", { class: "card" },
      h("p", {}, waiting ? "Your plan is ready to review." : "Your plan will appear here once the intake is done."),
      waiting ? h("button", { class: "button", onclick: () => select("proposals") }, "Review it in Proposals") : null));
  }
  const prof = pl.profile;
  const head = h("div", { class: "card stack" },
    h("div", { class: "row spread" }, h("h2", {}, prof.topic), h("span", { class: "chip" }, `Version ${pl.version}`)),
    h("p", { class: "muted" },
      `${cap(prof.focus)} focus · ${prof.level} · ${prof.weekly_hours} h/week for ${pl.content.timeframe_weeks} weeks · `,
      `${prof.session_days.map((d) => DAY_LABEL[d]).join(", ")}, ${prof.session_minutes} min · from ${fmtDate(prof.start_date)}`),
    h("p", {}, prof.goal));
  const modules = pl.content.modules.map((m) => moduleCard(p, pl, m));
  el.replaceChildren(head, hooks.planActions ? hooks.planActions(p) : "", ...modules, calendarCard(pl));
}

function cap(s) { return s ? s[0].toUpperCase() + s.slice(1) : s; }

function edit(ops, label) {
  return act(label || "Saving your change", () => api("POST", `/api/projects/${project().id}/plan/edit`, { ops }));
}

function moduleCard(p, pl, m) {
  const titleOf = (id) => (pl.content.modules.find((x) => x.id === id) || { title: id }).title;
  const result = (pl.mastery_results || []).filter((r) => r.module_id === m.id).pop();
  const resources = h("ul", { class: "resources" });
  for (const ref of m.resources) {
    const item = itemOf(ref.item_id);
    const label = item.title + (item.authors && item.authors.length ? ` · ${item.authors.slice(0, 2).join(", ")}` : "") + (item.year ? ` (${item.year})` : "");
    resources.append(h("li", {},
      item.url ? h("a", { href: item.url, target: "_blank", rel: "noopener noreferrer" }, label) : h("span", { class: "title" }, label),
      h("span", { class: "tag " + ref.origin }, ref.origin === "learner" ? "learner-added" : "agent-found"),
      ref.role === "optional" ? h("span", { class: "tag optional" }, "optional") : null,
      ref.note ? h("span", { class: "muted small" }, ref.note) : null,
      h("button", { class: "button small quiet", title: "Remove from this module",
        onclick: () => edit([{ op: "remove_resource", module_id: m.id, item_id: ref.item_id }], "Removing it") }, "Remove")));
  }
  const add = addOwnForm(m);
  const done = m.sessions.filter((s) => s.status === "done").length;
  const allDone = m.sessions.length > 0 && done === m.sessions.length;
  const box = m.known ? null : h("label", { class: "module-done", title: "Tick when you've finished this module" },
    h("input", { type: "checkbox", checked: allDone, "aria-label": `Mark ${m.title} done`,
      onchange: (e) => act(e.target.checked ? "Marking it done" : "Undoing", () =>
        api("POST", `/api/projects/${p.id}/modules/${m.id}/done`, { done: e.target.checked })) }),
    "Done");
  return h("div", { class: "card module" + (m.known ? " known" : "") },
    h("div", { class: "row spread" },
      h("div", { class: "row" }, box, h("span", { class: "module-number" }, m.order), h("h3", {}, m.title)),
      h("div", { class: "row" },
        m.known ? h("span", { class: "tag" }, "known") : h("span", { class: "muted small" }, `${done}/${m.sessions.length} sessions done`),
        result ? h("span", { class: "tag " + (result.verdict === "pass" ? "agent" : "") }, `mastery: ${result.verdict}`) : null)),
    h("p", { class: "muted" }, m.goal),
    m.prerequisites.length ? h("p", { class: "small muted" }, "After: " + m.prerequisites.map(titleOf).join(", ")) : null,
    resources,
    h("div", { class: "row" },
      m.known ? null : h("button", { class: "button small quiet", onclick: () => edit([{ op: "mark_known", module_id: m.id }], "Marking it known") }, "I already know this"),
      add));
}

function addOwnForm(m) {
  const wrap = h("details", {});
  const title = h("input", { placeholder: "Title", "aria-label": "Title" });
  const author = h("input", { placeholder: "Author", "aria-label": "Author" });
  const url = h("input", { placeholder: "Link (optional)", "aria-label": "Link" });
  const kind = h("select", { "aria-label": "Kind" }, h("option", { value: "book" }, "Book"), h("option", { value: "paper" }, "Paper"), h("option", { value: "article" }, "Article"));
  const role = h("select", { "aria-label": "Role" }, h("option", { value: "core" }, "Core"), h("option", { value: "optional" }, "Optional"));
  const save = () => {
    if (!title.value.trim()) return title.focus();
    const op = { op: "add_resource", module_id: m.id, item_id: "learner:" + uuid(), role: role.value, note: "",
      item: { title: title.value.trim(), authors: author.value.trim() ? [author.value.trim()] : [], url: url.value.trim(), kind: kind.value } };
    edit([op], "Adding your resource");
  };
  wrap.append(h("summary", { class: "small" }, "Add my own resource"),
    h("div", { class: "row", style: "margin-top:8px" }, title, author, url, kind, role, h("button", { class: "button small", onclick: save }, "Add")));
  return wrap;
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
    h("thead", {}, h("tr", {}, h("th", {}, "Week"), columns.map((d) => h("th", {}, DAY_LABEL[d])))));
  const body = h("tbody", {});
  for (let w = 0; w < weeks; w++) {
    const row = h("tr", {}, h("th", {}, `${w + 1}`));
    for (const d of columns) {
      const date = addDays(monday, w * 7 + DAYS.indexOf(d));
      const here = sessions.filter((s) => s.date === date);
      const cell = h("td", { class: (here.length ? here[0].status : "empty") + (date === today ? " today" : ""), title: date });
      cell.append(h("div", { class: "muted" }, fmtDate(date)));
      for (const s of here) cell.append(sessionChip(s));
      row.append(cell);
    }
    body.append(row);
  }
  table.append(body);
  return h("div", { class: "card" }, h("h2", {}, "Calendar"),
    h("p", { class: "muted small" }, "Each session shows its module and status. Choose a session to move it."),
    h("div", { class: "scroll-x" }, table));
}

function sessionChip(s) {
  const wrap = h("details", {});
  const date = h("input", { type: "date", value: s.date, "aria-label": "New date" });
  wrap.append(
    h("summary", {}, `${s.module.order}. ${s.module.title.split(":")[0]}`, h("br"), h("span", { class: "muted" }, `${s.minutes} min · ${s.status}`)),
    s.status === "done" ? null : h("div", { class: "row", style: "margin-top:6px" }, date,
      h("button", { class: "button small", onclick: () => edit([{ op: "move_session", session_id: s.id, new_date: date.value }], "Moving the session") }, "Move")));
  return wrap;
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
    const a = moduleSummary(before, id), b = moduleSummary(after, id);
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
    sides[0].append(h("p", {}, `${before.timeframe_weeks} weeks`));
    sides[1].append(h("p", { class: "changed" }, `${after.timeframe_weeks} weeks`));
  }
  if (!changes) return h("p", { class: "muted" }, "No visible difference.");
  return h("div", { class: "diff" }, sides);
}

function draftView(content) {
  return h("div", { class: "stack" }, content.modules.map((m) =>
    h("div", { class: "card" },
      h("div", { class: "row" }, h("span", { class: "module-number" }, m.order), h("h3", {}, m.title)),
      h("p", { class: "muted" }, m.goal, m.rationale ? ` — ${m.rationale}` : ""),
      h("p", { class: "small" }, m.known ? "Already known" : `${m.sessions.length} sessions, from ${fmtDate(m.sessions[0] && m.sessions[0].date)}`),
      h("ul", { class: "ops" }, m.resources.map((r) => {
        const item = itemOf(r.item_id);
        return h("li", {}, item.url ? h("a", { href: item.url, target: "_blank", rel: "noopener noreferrer" }, item.title) : item.title,
          " ", h("span", { class: "tag " + r.origin }, r.origin === "learner" ? "learner-added" : "agent-found"),
          r.role === "optional" ? " (optional)" : "");
      })))));
}

function renderProposals(el) {
  const p = project();
  if (!p) return noProject(el);
  if (!p.proposals.length) return el.replaceChildren(h("div", { class: "card" }, h("p", { class: "muted" }, "No pending proposals.")));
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
    card.append(draftView(x.after),
      h("div", { class: "row" },
        h("button", { class: "button", onclick: () => act("Accepting your plan", () => api("POST", `/api/proposals/${x.id}/accept`)) }, "Accept this plan")),
      h("details", {}, h("summary", {}, "Ask for a different plan"),
        h("div", { class: "stack", style: "margin-top:8px" }, why,
          h("button", { class: "button quiet", onclick: () => {
            if (!why.value.trim()) return why.focus();
            return act("Rebuilding your plan", () => api("POST", `/api/projects/${p.id}/plan/reject`, { reason: why.value.trim() }));
          } }, "Rebuild with this"))));
    return card;
  }
  const onlyDates = x.change_set.every((op) => ["move_session", "extend_plan"].includes(op.op));
  const details = [h("ul", { class: "ops" }, x.change_set.map((op) => h("li", {}, opText(op, x.before)))),
    onlyDates ? null : diffView(x.before, x.after)];
  if (x.change_set.length > 3) {
    card.append(h("details", {}, h("summary", {}, `See all ${x.change_set.length} changes`), h("div", { class: "stack", style: "margin-top:8px" }, details)));
  } else {
    card.append(...details);
  }
  const reason = h("select", { "aria-label": "Reason" }, DISMISS_REASONS.map((r) => h("option", { value: r }, r)), h("option", { value: "" }, "other…"));
  const other = h("input", { placeholder: "Your reason", "aria-label": "Your reason" });
  const edit = editForm(x);
  const dismiss = h("div", { class: "row panel", hidden: true }, h("span", { class: "small muted" }, "Why?"), reason, other,
    h("button", { class: "button quiet small", onclick: () => {
      const why = reason.value || other.value.trim();
      if (!why) return other.focus();
      return act("Dismissing", () => api("POST", `/api/proposals/${x.id}/dismiss`, { reason: why }));
    } }, "Dismiss proposal"));
  const toggle = (panel, other_) => () => { panel.hidden = !panel.hidden; other_.hidden = true; };
  card.append(
    h("div", { class: "row" },
      h("button", { class: "button", onclick: () => act("Applying the change", () => api("POST", `/api/proposals/${x.id}/accept`)) }, "Accept"),
      h("button", { class: "button quiet", onclick: toggle(edit, dismiss) }, "Edit…"),
      h("button", { class: "button quiet", onclick: toggle(dismiss, edit) }, "Dismiss…")),
    edit, dismiss);
  return card;
}

function moduleTitle(content, id) {
  const m = content && content.modules.find((x) => x.id === id);
  return m ? m.title.split(":")[0] : id;
}

function sessionLabel(content, sessionId) {
  for (const m of (content ? content.modules : [])) {
    const i = m.sessions.findIndex((s) => s.id === sessionId);
    if (i >= 0) return { text: `${m.title.split(":")[0]}, session ${i + 1}`, date: m.sessions[i].date };
  }
  return { text: "A session", date: null };
}

function opText(op, content) {
  const title = (id) => itemOf(id).title;
  const mod = (id) => moduleTitle(content || (plan() && plan().content), id);
  switch (op.op) {
    case "move_session": {
      const s = sessionLabel(content || (plan() && plan().content), op.session_id);
      return s.date ? `${s.text}: ${fmtDate(s.date)} → ${fmtDate(op.new_date)}` : `${s.text} → ${fmtDate(op.new_date)}`;
    }
    case "add_resource": return `Add ${op.item ? op.item.title : title(op.item_id)} to ${mod(op.module_id)}${op.role === "optional" ? " (optional)" : ""}`;
    case "remove_resource": return `Remove ${title(op.item_id)} from ${mod(op.module_id)}`;
    case "swap_resource": return `Replace ${title(op.old_item_id)} with ${title(op.new_item_id)} in ${mod(op.module_id)}`;
    case "mark_known": return `Mark ${mod(op.module_id)} as already known`;
    case "extend_module": return `Add ${op.sessions} session${op.sessions > 1 ? "s" : ""} to ${mod(op.module_id)}`;
    case "add_module": return `Add the module “${op.module.title}”`;
    case "remove_module": return `Remove the module ${mod(op.module_id)}`;
    case "extend_plan": return `Extend the plan by ${op.weeks} week${op.weeks > 1 ? "s" : ""}`;
    case "restore_version": return `Restore version ${op.version}`;
    default: return op.op;
  }
}

function editForm(x) {
  const rows = x.change_set.map((op) => {
    const keep = h("input", { type: "checkbox", checked: true });
    const date = op.op === "move_session" ? h("input", { type: "date", value: op.new_date, "aria-label": "New date" }) : null;
    return { op, keep, date, el: h("label", {}, keep, opText(op, x.before), date) };
  });
  const save = () => {
    const ops = rows.filter((r) => r.keep.checked).map((r) => (r.date ? { ...r.op, new_date: r.date.value } : r.op));
    if (!ops.length) return setStatus("Keep at least one change, or dismiss the proposal instead.", "error");
    return act("Applying your edited change", () => api("POST", `/api/proposals/${x.id}/edit`, { ops }));
  };
  return h("div", { class: "stack panel", hidden: true },
    h("p", { class: "small muted" }, "Untick what you don't want, or change a date, then accept."),
    rows.map((r) => r.el), h("button", { class: "button small", onclick: save }, "Accept with my edits"));
}

// History

async function loadHistory() {
  const el = document.getElementById("view-history");
  const p = project();
  if (!p || !plan()) return noProject(el, "History appears once you have a plan.");
  let data;
  try { data = await api("GET", `/api/projects/${p.id}/history`); } catch (error) { return el.replaceChildren(h("p", { class: "status error" }, error.message)); }
  const current = plan().version;
  const versions = data.versions.map((v) => h("div", { class: "card stack" },
    h("div", { class: "row spread" },
      h("h3", {}, `Version ${v.number}: ${v.summary}`),
      v.number === current ? h("span", { class: "chip active" }, "current") :
        h("button", { class: "button small ghost", onclick: () => act(`Restoring version ${v.number}`, () => api("POST", `/api/projects/${p.id}/history/${v.number}/restore`)).then(loadHistory) }, "Restore")),
    h("p", { class: "muted small" }, `${fmtDate(v.created_at)} · triggered by ${v.trigger.replace("_", " ")} · ${approvalText(v.approval)}`),
    v.reason ? h("p", {}, v.reason) : null));
  const dismissed = data.dismissed.length ? h("div", { class: "card stack" }, h("h2", {}, "Dismissed proposals"),
    data.dismissed.map((d) => h("p", {}, h("strong", {}, d.change_set.length ? d.change_set.map(opText).join("; ") : "A plan"), ` — ${d.dismissal_reason}`))) : null;
  el.replaceChildren(h("h2", {}, "Plan history"), h("p", { class: "muted" }, "Every version is kept. Restoring creates a new version."), ...versions, ...(dismissed ? [dismissed] : []));
}

function approvalText(a) {
  if (a.startsWith("rule:")) return `applied by your “${a.slice(5).replace("_", " ")}” rule`;
  return { accepted: "accepted", edited: "accepted with edits", learner_edit: "your edit", restore: "restored" }[a] || a;
}

// Journal

async function loadJournal() {
  const el = document.getElementById("view-journal");
  const p = project();
  if (!p) return noProject(el);
  let data;
  try { data = await api("GET", `/api/projects/${p.id}/journal`); } catch {
    return el.replaceChildren(h("div", { class: "card" }, h("p", { class: "muted" }, "Journal entries appear after you end a chat session.")));
  }
  if (!data.entries.length) return el.replaceChildren(h("div", { class: "card" }, h("p", { class: "muted" }, "No entries yet. End a chat session to write one.")));
  el.replaceChildren(h("h2", {}, "What we've covered"), ...data.entries.slice().reverse().map((e) => h("div", { class: "card stack" },
    h("h3", {}, fmtDate(e.date)),
    h("p", {}, e.discussed),
    e.hard_points ? h("p", {}, h("strong", {}, "Felt hard: "), e.hard_points) : null,
    e.pace ? h("p", { class: "muted" }, h("strong", {}, "Pace: "), e.pace) : null)));
}

// While you were away

function renderAway(el) {
  const p = project();
  if (!p) return noProject(el);
  const items = p.notifications;
  const pending = p.proposals.length;
  const checkin = p.session && p.session.flow === "checkin" ? p.session.messages.filter((m) => m.role === "planner").pop() : null;
  const cards = [];
  if (checkin) cards.push(h("div", { class: "card stack" }, h("h3", {}, "Latest check-in question"), h("p", {}, checkin.text),
    h("button", { class: "button small", onclick: () => select("chat") }, "Answer in Chat")));
  if (pending) cards.push(h("div", { class: "card row spread" }, h("p", {}, `${pending} pending proposal${pending > 1 ? "s" : ""}.`),
    h("button", { class: "button small ghost", onclick: () => select("proposals") }, "Review")));
  if (!items.length && !cards.length) return el.replaceChildren(h("div", { class: "card" }, h("p", { class: "muted" }, "Nothing new.")));
  const list = h("div", { class: "card stack" }, h("div", { class: "row spread" }, h("h2", {}, "Updates"),
    items.length ? h("button", { class: "button small quiet", onclick: () => act("Marking as read", () => api("POST", "/api/notifications/read", { project_id: p.id })) }, "Mark all read") : null),
    items.length ? items.slice().reverse().map((n) => h("p", {}, h("span", { class: "tag" }, n.type.replace("_", " ")), " ", n.text, h("span", { class: "muted small" }, ` · ${fmtDate(n.created_at)}`)))
      : h("p", { class: "muted" }, "No unread updates."));
  el.replaceChildren(...cards, list);
}

// Settings

async function loadSettings() {
  const el = document.getElementById("view-settings");
  let s;
  try { s = await api("GET", "/api/settings"); } catch (error) { return el.replaceChildren(h("p", { class: "status error" }, error.message)); }
  const rules = s.approval_rules;
  const presets = Object.entries(s.presets).map(([value, label]) =>
    h("label", {}, h("input", { type: "radio", name: "preset", value, checked: rules.preset === value }), label));
  presets.push(h("label", {}, h("input", { type: "radio", name: "preset", value: "", checked: !rules.preset }), "Only my custom rules"));
  const custom = h("div", { class: "stack" });
  const addRule = (rule) => {
    const name = h("input", { value: rule.name || "", placeholder: "Rule name", "aria-label": "Rule name" });
    const operation = h("select", { "aria-label": "Operation" },
      ["move_session", "add_resource", "remove_resource", "swap_resource", "mark_known", "extend_module", "add_module", "remove_module", "extend_plan", "restore_version"]
        .map((o) => h("option", { value: o, selected: rule.operation === o }, o.replace("_", " "))));
    const days = h("input", { type: "number", min: 0, value: rule.max_days ?? "", placeholder: "max days", style: "width:110px", "aria-label": "Max days" });
    const role = h("select", { "aria-label": "Role" }, h("option", { value: "" }, "any role"),
      h("option", { value: "optional", selected: rule.role === "optional" }, "optional only"), h("option", { value: "core", selected: rule.role === "core" }, "core only"));
    const row = h("div", { class: "row rule" }, name, operation, days, role, h("button", { class: "button small quiet", onclick: () => row.remove() }, "Remove"));
    row.read = () => ({ name: name.value.trim() || operation.value, operation: operation.value,
      max_days: days.value === "" ? null : Number(days.value), role: role.value || null });
    custom.append(row);
  };
  rules.custom.forEach(addRule);
  const tz = h("input", { value: s.settings.timezone, "aria-label": "Time zone" });
  const hour = h("input", { type: "number", min: 0, max: 23, value: s.settings.checkin_hour, style: "width:80px", "aria-label": "Check-in hour" });
  const projects = Object.entries(s.projects).map(([id, p]) => {
    const tracking = h("input", { type: "checkbox", checked: p.tracking_on });
    const radar = h("input", { type: "checkbox", checked: p.radar_on });
    const cadence = h("select", {}, h("option", { value: "weekly", selected: p.radar_cadence === "weekly" }, "weekly"),
      h("option", { value: "monthly", selected: p.radar_cadence === "monthly" }, "monthly"));
    const el = h("div", { class: "row" }, h("strong", {}, p.title), h("span", { class: "chip " + p.state }, p.state.replace("_", " ")),
      h("label", {}, tracking, "Tracking"), h("label", {}, radar, "Radar"), h("label", {}, "Radar cadence", cadence));
    el.read = () => [id, { tracking_on: tracking.checked, radar_on: radar.checked, radar_cadence: cadence.value }];
    el.original = p;
    return el;
  });
  const patterns = h("div", { class: "stack" });
  const addPattern = (pat) => {
    const text = h("input", { value: pat.text || "", style: "flex:1 1 260px", "aria-label": "Pattern" });
    const row = h("div", { class: "row" }, text, pat.source ? h("span", { class: "muted small" }, `from ${pat.source}`) : null,
      h("button", { class: "button small quiet", onclick: () => row.remove() }, "Delete"));
    row.read = () => ({ id: pat.id, text: text.value });
    patterns.append(row);
  };
  s.patterns.forEach(addPattern);
  const save = () => {
    const chosen = el.querySelector("input[name=preset]:checked");
    const body = {
      approval_rules: { preset: chosen && chosen.value ? chosen.value : null, custom: [...custom.children].map((r) => r.read()) },
      settings: { timezone: tz.value.trim() || "UTC", checkin_hour: Number(hour.value) },
      patterns: [...patterns.children].map((r) => r.read()),
      projects: Object.fromEntries(projects.map((p) => p.read()).filter(([id, t]) => {
        const o = s.projects[id];
        return o.tracking_on !== t.tracking_on || o.radar_on !== t.radar_on || o.radar_cadence !== t.radar_cadence;
      }).map(([id, t]) => {
        const o = s.projects[id], diff = {};
        for (const k of Object.keys(t)) if (o[k] !== t[k]) diff[k] = t[k];
        return [id, diff];
      })),
    };
    return act("Saving settings", () => api("PUT", "/api/settings", body)).then(loadSettings);
  };
  el.replaceChildren(
    h("div", { class: "card stack" }, h("h2", {}, "Approval rules"),
      h("p", { class: "muted" }, "Changes that match your rules apply on their own and show up in While you were away. Everything else waits for you in Proposals."),
      h("fieldset", { class: "stack" }, h("legend", {}, "Preset"), presets),
      h("fieldset", { class: "stack" }, h("legend", {}, "Custom rules"), custom,
        h("button", { class: "button small ghost", onclick: () => addRule({ operation: "move_session", max_days: 1 }) }, "Add a rule"))),
    h("div", { class: "card stack" }, h("h2", {}, "Check-ins"),
      h("div", { class: "row" }, h("label", {}, "Time zone", tz), h("label", {}, "Check-in hour", hour))),
    h("div", { class: "card stack" }, h("h2", {}, "Tracking and radar"),
      h("p", { class: "muted" }, "Tracking checks in after sessions and runs mastery checks. Radar looks for new papers and books."),
      projects.length ? projects : h("p", { class: "muted" }, "No projects yet.")),
    h("div", { class: "card stack" }, h("h2", {}, "What I've noticed about you"),
      h("p", { class: "muted" }, "Patterns I learn from check-ins and dismissals. Correct or delete anything that's wrong."),
      patterns, h("button", { class: "button small ghost", onclick: () => addPattern({}) }, "Add a note")),
    h("div", { class: "row" }, h("button", { class: "button", onclick: save }, "Save settings")));
}

// Trace

async function loadTrace() {
  try {
    const data = await api("GET", `/api/trace?since=${app.traceSeq}`);
    app.trace.push(...data.events);
    app.trace = app.trace.slice(-1500);
    app.traceSeq = data.last_seq;
  } catch (error) { setStatus(error.message, "error"); }
  if (app.view === "trace") renderTrace(document.getElementById("view-trace"));
}

const TRACE_GROUPS = {
  all: () => true,
  model: (e) => e.kind.startsWith("model_"),
  tools: (e) => e.kind.startsWith("tool"),
  review: (e) => e.role === "reviewer" || ["review_round", "planner_responses"].includes(e.kind),
  rules: (e) => ["rule_decision", "change_rejected", "proposal_created", "proposal_accepted", "proposal_dismissed", "learner_edit", "restore", "trigger"].includes(e.kind),
  problems: (e) => ["validation_failure", "change_rejected", "run_failed", "model_error", "tool_limit"].includes(e.kind) || e.error === true,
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
    case "model_response": return `${e.role} response · ${e.purpose}` + (e.tool_calls && e.tool_calls.length ? ` · calls ${e.tool_calls.map((c) => c.name).join(", ")}` : "") + (e.errors && e.errors.length ? " · invalid" : "");
    case "tool_call": return `${e.tool}(${JSON.stringify(e.args)})` + (e.error ? " · error" : "");
    case "review_round": return `review round ${e.round}: ${e.verdict}, ${e.issues.length} issue(s)`;
    case "planner_responses": return `planner responses to round ${e.round}` + (e.final ? " (final call)" : "");
    case "validation_failure": return `validation failed · ${e.purpose}`;
    case "rule_decision": return `rules: ${e.auto ? "auto-applied by " + e.rule : "needs the learner"} · ${e.change}`;
    default: return e.kind.replace(/_/g, " ") + (e.purpose ? ` · ${e.purpose}` : "");
  }
}

function renderTrace(el) {
  const filter = h("select", { "aria-label": "Filter", onchange: (ev) => { app.traceFilter = ev.target.value; renderTrace(el); } },
    Object.keys(TRACE_GROUPS).map((k) => h("option", { value: k, selected: app.traceFilter === k }, k)));
  const events = app.trace.filter(TRACE_GROUPS[app.traceFilter]).slice().reverse().slice(0, 400);
  el.replaceChildren(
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
    }) : [h("p", { class: "muted" }, "No events yet.")]));
}

// End session (writes the journal entry)

hooks.endSessionButton = (p) => {
  const s = p.session;
  if (!s || s.flow !== "chat" || !s.messages.some((m) => m.role === "learner" && m.at >= s.started_at)) return null;
  return h("button", { class: "button small quiet", onclick: () => act("Saving what we covered",
    () => api("POST", "/api/chat/end", { project_id: p.id })) }, "End session");
};

// Lifecycle: confident, updates, archive, restart, extend, derive, radar

const post = (path, body, label) => act(label, () => api("POST", path, body));

function deriveForm(p) {
  const box = h("textarea", { rows: 2, placeholder: "What should the new, more focused plan be about?", "aria-label": "Focus of the new plan" });
  return h("details", {}, h("summary", {}, "Derive a more focused plan"),
    h("div", { class: "stack", style: "margin-top:8px" }, box,
      h("button", { class: "button small", onclick: async () => {
        if (!box.value.trim()) return box.focus();
        await post(`/api/projects/${p.id}/derive`, { message: box.value.trim() }, "Starting the new plan");
        select("chat");
      } }, "Start the interview")));
}

hooks.lifecycleActions = (entry, current) => {
  const id = entry.id;
  const use = async (fn) => { app.projectId = id; await fn(); };
  const buttons = [];
  const hasPlan = entry.progress !== undefined ? Boolean(entry.progress) : true;
  if (entry.state === "active") {
    if (hasPlan) buttons.push(h("button", { class: "button small ghost", onclick: () => use(async () => { await post(`/api/projects/${id}/confident`, undefined, "Saving"); await openProject(id, "chat"); }) }, "I feel confident"));
    buttons.push(h("button", { class: "button small quiet", onclick: () => use(() => {
      if (confirm("Archive this project? Its plan, history and journal are kept, and you can restart it any time.")) return post(`/api/projects/${id}/archive`, undefined, "Archiving");
    }) }, "Archive"));
  } else if (entry.state === "paused") {
    buttons.push(h("button", { class: "button small", onclick: () => use(async () => { await post("/api/chat", { project_id: id, message: "I'm back!" }, "Welcome back"); await openProject(id, "chat"); }) }, "I'm back"));
  } else if (entry.state === "radar_only") {
    buttons.push(h("button", { class: "button small ghost", onclick: () => use(() => post(`/api/projects/${id}/radar`, undefined, "Looking for new material")) }, "What's new"));
    buttons.push(h("button", { class: "button small quiet", onclick: () => use(() => act("Turning updates off", () => api("PUT", "/api/settings", { projects: { [id]: { radar_on: false } } }))) }, "Turn updates off"));
  } else if (entry.state === "archived") {
    buttons.push(h("button", { class: "button small", onclick: () => use(async () => { await post(`/api/projects/${id}/restart`, undefined, "Restarting"); await openProject(id); }) }, "Restart"));
  }
  return buttons;
};

hooks.chatChoices = (p) => {
  if (p.awaiting === "updates_choice") {
    return h("div", { class: "card stack" }, h("h3", {}, "Keep receiving updates?"),
      h("div", { class: "row" },
        h("button", { class: "button", onclick: () => post(`/api/projects/${p.id}/updates`, { wants_updates: true }, "Saving") }, "Yes, keep me updated"),
        h("button", { class: "button quiet", onclick: () => post(`/api/projects/${p.id}/updates`, { wants_updates: false }, "Archiving") }, "No, archive it")));
  }
  if (p.awaiting === "ending_choice") {
    return h("div", { class: "card stack" }, h("h3", {}, "Your plan has ended. What next?"),
      h("div", { class: "row" },
        h("button", { class: "button", onclick: () => post(`/api/projects/${p.id}/confident`, undefined, "Saving") }, "I feel confident"),
        h("button", { class: "button ghost", onclick: () => post(`/api/projects/${p.id}/extend`, { weeks: 2 }, "Extending") }, "Extend by 2 weeks")),
      deriveForm(p));
  }
  return null;
};

hooks.planActions = (p) => {
  if (!["active", "radar_only"].includes(p.state)) return "";
  return h("div", { class: "card row spread" },
    h("div", { class: "row" },
      h("button", { class: "button small ghost", onclick: () => post(`/api/projects/${p.id}/radar`, undefined, "Looking for new material").then(() => select("away")) }, "What's new"),
      p.state === "active" ? h("button", { class: "button small quiet", onclick: () => post(`/api/projects/${p.id}/extend`, { weeks: 2 }, "Proposing an extension") }, "Extend by 2 weeks") : null),
    deriveForm(p));
};

// Start

document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => select(b.dataset.view)));
document.getElementById("next-day").addEventListener("click", async () => {
  const result = await act("Advancing one day", () => api("POST", "/api/clock/next-day"));
  if (result) {
    const ran = result.ran.length ? `Ran: ${[...new Set(result.ran)].join(", ").replace(/_/g, " ")}.` : "Nothing was due.";
    setStatus(`It's now ${fmtDate(result.today)}. ${ran}`);
    if (app.view !== "home" && result.ran.some((k) => ["checkin", "mastery", "plan_end"].includes(k))) select("chat");
  }
});
window.addEventListener("hashchange", () => select(location.hash.slice(1)));

(async function start() {
  app.projectId = remember("project");
  try { await refresh(); } catch (error) { setStatus(error.message, "error"); return; }
  const saved = location.hash.slice(1) || remember("view");
  select(saved && saved !== "projects" ? saved : "home");
})();
