"""Application service: loads and saves the record, runs graphs, applies their
outputs through app/domain, and shapes state for the dashboard.

Graphs never write the record; this layer does, and only through domain rules.
One learner per process (one visitor), so a single lock serializes operations.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import threading
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import TypeAdapter

from app.broker import BrokerClient
from app.config import Mode, Settings
from app.domain import lifecycle, notifications, rules, versions
from app.domain.budget import ALLOWANCE_MESSAGE, Budget, BudgetExhausted
from app.domain.changes import ChangeError, apply, describe, is_structural, learner_items
from app.domain.clock import Clock, DueTrigger, active_plan, evaluate_due, local_today
from app.domain.validate import validate_change
from app.fixture_model import SCRIPTED_LABEL, Script, ScriptedChatModel, scenario_for, variables
from app.domain.changes import free_slots
from app.graphs.common import AgentFailure, Runtime, call_structured
from app.graphs import checkin as checkin_graph
from app.graphs import endings as endings_graph
from app.graphs import journal as journal_graph
from app.graphs import radar as radar_graph
from app.graphs import mastery as mastery_graph
from app.domain.scope import decline_message
from app.graphs import intake as intake_graph
from app.graphs.plan_build import run_plan_build
from app.schemas import (
    ApprovalRules,
    ChatMessage,
    CheckIn,
    CheckInResult,
    ChatSession,
    AddResource,
    ChatTurn,
    Module,
    JournalEntry,
    Pattern,
    ExtendModule,
    ExtendPlan,
    IntakeAnswers,
    MasteryCheckSpec,
    MasteryResult,
    Learner,
    LearnerSettings,
    Operation,
    Plan,
    PlanContent,
    Profile,
    Project,
    ProjectIndexEntry,
    ProposedRules,
    ReviewRound,
    SourceItem,
    Trigger,
)
from app.store.base import RecordStore
from app.tools.registry import ToolBox
from app.trace import Trace

OPS = TypeAdapter(list[Operation])
INTAKE_OPENING = ("Great, let's set up your plan. Answer the questions below, then press Build my plan: "
                  "I'll read your answers together and research real sources for you.")
DERIVED_OPENING = ("Let's set up the more focused plan. I've filled in your answers from the last one; "
                   "change what's different, then press Build my plan.")
MAX_SESSION_MESSAGES = 200
IDLE_SESSION = timedelta(minutes=30)
JOURNAL_IN_CONTEXT = 3
# A reply that says, in the first person, that the plan is changing ("I'm proposing", "I've added", "locked in").
CHANGE_CLAIM = re.compile(
    r"\b(?:i['’]?m|i am|i['’]?ve|i have|i['’]?ll|i will)\s+(?:now\s+|also\s+|just\s+)?"
    r"(?:propos|submit|rebuil|extend|add|mov|shift|replac|swap|remov|scrap)\w*"
    r"|\blocked in\b|\bwill post\b|\bfor your approval\b",
    re.IGNORECASE,
)
NOTE = "Application note, not from the learner: "
UNBACKED_CHANGE = NOTE + (
    "the learner asked for a change to the plan, or your reply says you are making one, but change_set and rebuild "
    "are both empty, so nothing would reach the learner. Put the operations in change_set now (for example "
    "add_module, remove_module, move_session, extend_plan). Propose your best reading of the request; the learner "
    "can still edit or dismiss the proposal. Only if the change cannot be written without one answer from the "
    "learner, set waiting_for_answer, ask that one question, and do not say the change is being made."
)
REBUILD_ACCEPTED = NOTE + (
    "this plan is already accepted, so rebuild is not available. Write the change the learner wants as change_set "
    "operations instead: remove_module and add_module for a new structure, extend_plan for more weeks, and so on."
)
NOTHING_CHANGED = "Nothing in your plan has changed yet: no change came with that message. Ask again if you want it proposed."
CHANGE_NOT_PROPOSED = "That change couldn't be proposed, so your plan is unchanged. Ask me again and I'll try another way."
REPLACED_IN_CHAT = "Replaced by a newer request in chat"


def unbacked_claim(turn: ChatTurn) -> bool:
    """The learner asked for a change, or the reply announces one, but the turn carries nothing to act on."""
    if turn.change_set or turn.rebuild.strip():
        return False
    return (turn.learner_asked_for_change and not turn.waiting_for_answer) or bool(CHANGE_CLAIM.search(turn.reply))


def chat_turn_problem(turn: ChatTurn, plan: Plan | None) -> str | None:
    """Why the application cannot act on this chat turn as the learner expects, or None when it can."""
    if plan is None:
        return None
    if plan.versions and turn.rebuild.strip():
        return REBUILD_ACCEPTED
    if turn.replaces_proposal_id:
        waiting = [p.id for p in versions.pending(plan) if p.draft is None]
        if turn.replaces_proposal_id not in waiting:
            return NOTE + (f"{turn.replaces_proposal_id} is not a pending proposal. Use one of: {', '.join(waiting)}, "
                           "or leave replaces_proposal_id empty." if waiting else
                           f"{turn.replaces_proposal_id} is not a pending proposal; leave replaces_proposal_id empty.")
    if unbacked_claim(turn):
        return UNBACKED_CHANGE
    return None


class ServiceError(ValueError):
    """A learner request that cannot be done; status is the HTTP status to answer with."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def project_key(project_id: str) -> str:
    return f"project-{project_id}"


class LearningService:
    def __init__(
        self,
        settings: Settings,
        store: RecordStore,
        *,
        broker: BrokerClient | None = None,
        now_fn=None,
        source_transport=None,
        checkpointer=None,
        echo_log: bool = False,
    ):
        self.settings = settings
        self.store = store
        self.broker = broker
        hosted = settings.mode is Mode.HOSTED
        self.trace = Trace(
            log_path=None if hosted else settings.local_data_dir / "logs" / "trace.jsonl",
            echo=sys.stderr if echo_log else None,
            echo_content=not hosted,  # learner text stays out of hosted platform logs
        )
        self.budget = Budget(settings.max_model_requests_per_visit)
        self.source_transport = source_transport
        self._now_fn = now_fn or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()
        self._scripts: dict[str, Script] = {}
        self._models: dict[str, BaseChatModel] = {}
        self.checkpointer = checkpointer or self._checkpointer()

    # Infrastructure

    def _checkpointer(self):
        if self.settings.mode is Mode.HOSTED:
            return InMemorySaver()
        from langgraph.checkpoint.sqlite import SqliteSaver

        self.settings.local_data_dir.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.settings.local_data_dir / "checkpoints.sqlite", check_same_thread=False)
        return SqliteSaver(connection)

    def clock(self, learner: Learner | None = None) -> Clock:
        learner = learner or self.load_learner()
        return Clock(learner.clock_offset_days, self._now_fn)

    def now(self) -> datetime:
        return self.clock().now()

    def today(self) -> date:
        learner = self.load_learner()
        return local_today(self.clock(learner).now(), learner.settings.timezone)

    def model_for(self, project_id: str) -> BaseChatModel:
        if self.settings.scripted:
            if project_id not in self._models:
                scenario = self._scripts.get(project_id)
                if scenario is None:
                    record = self.store.load(project_key(project_id))
                    scenario = Script.load(scenario_for(record["title"] if record else ""))
                    self._scripts[project_id] = scenario
                self._models[project_id] = ScriptedChatModel(script=scenario, today=self.today)
            return self._models[project_id]
        if "shared" not in self._models:
            self._models["shared"] = self.broker.chat_model()
        return self._models["shared"]

    def runtime(self) -> Runtime:
        return Runtime(trace=self.trace, budget=self.budget, model_for=self.model_for, today=self.today,
                       checkpointer=self.checkpointer, scripted=self.settings.scripted)

    def toolbox(self, project: Project, plan: Plan | None = None) -> ToolBox:
        from app.tools.http import source_client

        http = source_client(self.settings, self.source_transport)
        return ToolBox(self.settings, project, plan, trace=self.trace, http=http)

    @contextmanager
    def locked(self):
        with self._lock:
            yield

    # Records

    def load_learner(self) -> Learner:
        value = self.store.load("learner")
        return Learner.model_validate(value) if value else Learner()

    def save_learner(self, learner: Learner) -> None:
        self.store.save("learner", learner.model_dump(mode="json"))

    def load_project(self, project_id: str) -> Project:
        value = self.store.load(project_key(project_id))
        if value is None:
            raise ServiceError(f"Project {project_id} does not exist.", 404)
        return Project.model_validate(value)

    def all_projects(self) -> list[Project]:
        return [self.load_project(entry.id) for entry in self.load_learner().projects]

    def save_project(self, project: Project, learner: Learner | None = None) -> None:
        prune_cache(project)
        self.store.save(project_key(project.id), project.model_dump(mode="json"))
        learner = learner or self.load_learner()
        entry = ProjectIndexEntry(id=project.id, title=project.title, state=project.state, updated_at=self.now())
        learner.projects = [e for e in learner.projects if e.id != project.id] + [entry]
        self.save_learner(learner)

    def plan_of(self, project: Project) -> Plan:
        if not project.active_plan_id or project.active_plan_id not in project.plans:
            raise ServiceError("This project has no plan yet.", 409)
        return project.plans[project.active_plan_id]

    # Chat transcript

    def say(self, project: Project, role: str, text: str, kind: str = "chat") -> None:
        now = self.now()
        if project.session is None:
            project.session = ChatSession(id=f"s-{uuid4().hex[:10]}", flow="chat", started_at=now, last_message_at=now)
        project.session.messages.append(ChatMessage(role=role, text=text, at=now, kind=kind))
        project.session.messages = project.session.messages[-MAX_SESSION_MESSAGES:]
        project.session.last_message_at = now

    def new_session(self, project: Project, flow: str, **context: str) -> ChatSession:
        now = self.now()
        messages = project.session.messages if project.session else []
        project.session = ChatSession(id=f"s-{uuid4().hex[:10]}", flow=flow, started_at=now, last_message_at=now,
                                      messages=messages, context=context)
        return project.session

    def thread(self, project: Project) -> dict:
        return {"configurable": {"thread_id": project.session.id}}

    # Projects and intake

    def create_project(self, message: str) -> dict[str, Any]:
        message = (message or "").strip()
        if not message:
            raise ServiceError("Tell me what you want to learn.")
        with self.locked():
            now = self.now()
            project = Project(id=uuid4().hex[:10], title=message[:80], last_learner_activity_at=now, created_at=now)
            if self.settings.scripted:
                self._scripts[project.id] = Script.load(scenario_for(message))
            try:
                decision = intake_graph.check_scope(self.runtime(), project_id=project.id, message=message)
            except (AgentFailure, BudgetExhausted) as error:
                self.trace.record("run_failed", project_id=project.id, purpose="intake.scope", error=str(error))
                label = error.label if isinstance(error, AgentFailure) else "your allowance is used up"
                return {"declined": False, "error": f"I couldn't check your topic ({label}). Try again.", "project_id": None}
            if not decision.in_scope:
                # Out of scope: no project is kept, only the decline.
                return {"declined": True, "message": decline_message(decision), "project_id": None}
            project.title = _title(message)
            session = self.new_session(project, "intake", topic=message)
            self.say(project, "learner", message, "intake")
            self.say(project, "planner", INTAKE_OPENING, "intake")
            self.save_project(project)
            return {"declined": False, "project_id": project.id, "session_id": session.id}

    def submit_intake(self, project_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """The learner sent the intake form: read it, then build the plan."""
        answers = IntakeAnswers.model_validate(body)
        with self.locked():
            project = self.begin(project_id)
            if not project.session or project.session.flow != "intake":
                raise ServiceError("There is no interview waiting for answers.", 409)
            found = intake_graph.problems(answers, self.today())
            if found:
                raise ServiceError(" ".join(found))
            project.session.context["answers"] = answers.model_dump_json()
            self.say(project, "learner", intake_graph.transcript(answers), "intake")
            self._read_intake(project, answers)
            self.save_project(project)
            return {"ok": True}

    def _read_intake(self, project: Project, answers: IntakeAnswers) -> None:
        parent_id = project.session.context.get("parent_plan_id")
        parent = project.plans[parent_id] if parent_id else None
        try:
            profile, reply = intake_graph.read_answers(self.runtime(), project_id=project.id, answers=answers,
                                                       derived_from=parent.profile if parent else None)
        except BudgetExhausted:
            self.say(project, "planner", ALLOWANCE_MESSAGE, "notice")
            return
        except AgentFailure as error:
            self.trace.record("run_failed", project_id=project.id, purpose="intake.profile", error=str(error))
            self.say(project, "planner", f"I couldn't read your answers this time ({error.label}). They are saved; "
                                         "press Retry to try again.", "notice")
            self.mark_retry(project, "intake")
            return
        self._finish_intake(project, profile, answers, reply)

    def _finish_intake(self, project: Project, profile: Profile, answers: IntakeAnswers, reply: str) -> None:
        self.say(project, "planner", reply, "intake")
        learner = self.load_learner()
        learner.intake_defaults = answers
        if learner.approval_rules.preset != answers.preset:  # the rules are for all plans; custom rules stay
            learner.approval_rules = ApprovalRules(preset=answers.preset, custom=learner.approval_rules.custom)
            label = rules.PRESET_LABELS.get(answers.preset, "custom rules")
            self.say(project, "system", f"Approval rules set to “{label}”. You can change them in Settings.", "notice")
        self.save_learner(learner)
        plan = Plan(id=f"plan-{uuid4().hex[:8]}", project_id=project.id, profile=profile, intake=answers,
                    parent_plan_id=project.session.context.get("parent_plan_id"))
        project.plans[plan.id] = plan
        project.plan_ids.append(plan.id)
        project.active_plan_id = plan.id
        if not plan.parent_plan_id and not project.renamed:
            project.title = profile.topic
        keep = None
        if plan.parent_plan_id:
            parent = project.plans[plan.parent_plan_id]
            keep = [{"module": m.title, "known": True} for m in self.completed_modules(parent)] + _learner_keep(parent)
        request = project.session.context.get("request", "The learner's first plan.")
        if answers.notes.strip():
            request += f" The learner's notes from the intake form: {answers.notes.strip()}"
        self.build_plan(project, plan, request=request, keep=keep)

    def build_plan(self, project: Project, plan: Plan, *, request: str, keep: list[dict] | None = None,
                   resume: bool = False) -> None:
        """Build the plan; resume=True continues a build that stopped at a model step (Retry)."""
        self.new_session(project, "chat")
        try:
            result = run_plan_build(self.runtime(), self.toolbox(project, plan), project_id=project.id,
                                    profile=plan.profile, request=request, keep=keep,
                                    thread_id=f"build-{plan.id}", resume=resume)
        except BudgetExhausted:
            self.say(project, "planner", ALLOWANCE_MESSAGE, "notice")
            return
        except AgentFailure as error:
            self.trace.record("run_failed", project_id=project.id, purpose="plan.build", error=str(error))
            self.say(project, "planner", f"I couldn't finish the plan this time ({error.label}). Your answers are saved; "
                                         "press Retry to try again.", "notice")
            self.mark_retry(project, "plan", request=request)
            return
        plan.review_log.extend(ReviewRound.model_validate(r) for r in result["review_log"])
        content = PlanContent.model_validate(result["content"])
        if plan.parent_plan_id:
            content = self.inherit_into(project, plan, content)
        proposal = versions.create_proposal(
            plan, trigger="intake", reason=request, now=self.now(), draft=content, reviewed=True,
        )
        notifications.notify(project, "proposal", "Your plan is ready to review.", self.now())
        lines = ["Your plan is ready. Open Proposals to accept it, edit it or tell me what to change."]
        if result.get("failed_sources"):
            lines.append("Note: " + ", ".join(result["failed_sources"]) + " was unavailable, so I built it from the other sources.")
        if result.get("notes"):
            lines.append(result["notes"])
        summary = build_summary(result)
        self.say(project, "planner", " ".join(lines) + (f"\n{summary}" if summary else ""))
        self.trace.record("proposal_created", project_id=project.id, proposal_id=proposal.id, trigger="intake")

    # Chat

    def chat(self, project_id: str, message: str) -> dict[str, Any]:
        message = (message or "").strip()
        if not message or len(message) > 4000:
            raise ServiceError("Enter 1 to 4,000 characters.")
        with self.locked():
            project = self.begin(project_id)
            flow = project.session.flow if project.session else "chat"
            self.say(project, "learner", message, flow)
            try:
                handler = getattr(self, f"_chat_{flow}")
                handler(project, message)
            except BudgetExhausted:
                self.say(project, "planner", ALLOWANCE_MESSAGE, "notice")
            except AgentFailure as error:
                self.trace.record("run_failed", project_id=project.id, purpose=f"chat.{flow}", error=str(error))
                self.say(project, "planner", f"Something went wrong on my side ({error.label}). Nothing in your plan changed.", "notice")
                self.mark_retry(project, "chat", message=message)
            self.save_project(project)
            return {"ok": True}

    def mark_retry(self, project: Project, kind: str, **values: str) -> None:
        if project.session is not None:
            project.session.context.update({"retry": kind, **{f"retry_{k}": v for k, v in values.items()}})

    def retry(self, project_id: str) -> dict[str, Any]:
        """Run a failed step again: the last chat turn, or the plan build."""
        with self.locked():
            project = self.begin(project_id)
            ctx = project.session.context if project.session else {}
            kind = ctx.pop("retry", None)
            if kind is None:
                raise ServiceError("There is nothing to retry.", 409)
            message, request = ctx.pop("retry_message", ""), ctx.pop("retry_request", "")
            try:
                if kind == "intake":
                    self._read_intake(project, IntakeAnswers.model_validate_json(ctx["answers"]))
                elif kind == "plan":
                    plan = self.plan_of(project)
                    keep = _learner_keep(plan) if plan.versions else None
                    self.build_plan(project, plan, request=request or "The learner's plan.", keep=keep, resume=True)
                else:
                    getattr(self, f"_chat_{project.session.flow}")(project, message)
            except BudgetExhausted:
                self.say(project, "planner", ALLOWANCE_MESSAGE, "notice")
            except AgentFailure as error:
                self.trace.record("run_failed", project_id=project.id, purpose=f"retry.{kind}", error=str(error))
                self.say(project, "planner", f"That still didn't work ({error.label}). Try again in a moment.", "notice")
                self.mark_retry(project, kind, message=message, request=request)
            self.save_project(project)
            return {"ok": True}

    def rename(self, project_id: str, title: str) -> dict[str, Any]:
        title = " ".join((title or "").split())
        if not title or len(title) > 80:
            raise ServiceError("A plan name needs 1 to 80 characters.")
        with self.locked():
            project = self.begin(project_id)
            project.title, project.renamed = title, True
            self.save_project(project)
            return {"title": title}

    def _chat_intake(self, project: Project, message: str) -> None:
        self.say(project, "system", "Answer the questions above and press Build my plan; I'll read everything at once.",
                 "notice")

    def _chat_chat(self, project: Project, message: str) -> None:
        plan = project.plans.get(project.active_plan_id) if project.active_plan_id else None
        self.plan_chat_turn(project, plan, message)

    def plan_chat_turn(self, project: Project, plan: Plan | None, message: str) -> None:
        """One planner turn with the whole plan in view. Any conversation hands explicit change requests here, so a
        change the learner asks for always takes the shared change path or ends in an honest notice."""
        from langchain_core.messages import AIMessage, HumanMessage

        context = self.chat_context(project, plan)
        history = [m for m in (project.session.messages if project.session else []) if m.role in ("learner", "planner")][-12:]
        messages = [HumanMessage(content=m.text) if m.role == "learner" else AIMessage(content=m.text) for m in history]
        if not history or history[-1].text != message:
            messages.append(HumanMessage(content=message))  # a request handed over from another conversation
        with variables(learner_message=message):
            turn = call_structured(self.runtime(), project_id=project.id, role="planner", purpose="chat",
                                   skills=["planner-core"], context=context, messages=messages, schema=ChatTurn)
            problem = chat_turn_problem(turn, plan)
            if problem:
                self.trace.record("chat_turn_corrected", project_id=project.id, attempt=1, problem=problem,
                                  reply=turn.reply[:300])
                turn = call_structured(
                    self.runtime(), project_id=project.id, role="planner", purpose="chat", skills=["planner-core"],
                    context=context, schema=ChatTurn,
                    messages=[*messages, AIMessage(content=turn.reply), HumanMessage(content=problem)],
                )
        self.say(project, "planner", turn.reply)
        problem = chat_turn_problem(turn, plan)
        if problem:
            self.trace.record("chat_turn_corrected", project_id=project.id, attempt=2, problem=problem,
                              reply=turn.reply[:300])
            self.say(project, "system", NOTHING_CHANGED, "notice")
            return
        if plan is None:
            return
        rebuild = turn.rebuild.strip()
        if not plan.versions and turn.change_set and not rebuild:
            rebuild = turn.reason or message  # edits to a plan not accepted yet: rebuild the proposal with them
        if rebuild:
            self.rebuild_proposed_plan(project, plan, rebuild)  # only a plan not accepted yet gets here
        elif turn.change_set:
            outcome = self.route_change(project, plan, turn.change_set, trigger="learner", reason=turn.reason or message)
            if outcome["outcome"] == "rejected":  # the trace keeps the validation errors
                self.say(project, "system", CHANGE_NOT_PROPOSED, "notice")
            elif turn.replaces_proposal_id:
                versions.dismiss(plan, turn.replaces_proposal_id, REPLACED_IN_CHAT)
                self.trace.record("proposal_dismissed", project_id=project.id, proposal_id=turn.replaces_proposal_id,
                                  reason=REPLACED_IN_CHAT)

    def hand_over_change_request(self, project: Project, plan: Plan, request: str, *, flow: str) -> None:
        """A check-in or mastery check heard an explicit change request: the plan chat proposes it."""
        request = request.strip()
        if not request:
            return
        self.trace.record("change_request_handed_over", project_id=project.id, flow=flow, request=request[:300])
        self.plan_chat_turn(project, plan, request)

    def rebuild_proposed_plan(self, project: Project, plan: Plan, reason: str) -> None:
        """Replace a plan proposal that is not accepted yet: dismiss it with the reason, then build again."""
        for proposal in versions.pending(plan):
            if proposal.draft is not None:
                versions.dismiss(plan, proposal.id, f"replaced by a rebuilt plan: {reason}")
                self.trace.record("proposal_dismissed", project_id=project.id, proposal_id=proposal.id, reason="rebuilt")
        self.build_plan(project, plan, request=f"Rebuild the plan. The learner asked for this change: {reason}",
                        keep=_learner_keep(plan))

    def chat_context(self, project: Project, plan: Plan | None) -> str:
        lines = [f"Today is {self.today().isoformat()}."]
        recent = project.journal[-JOURNAL_IN_CONTEXT:]
        if recent:
            lines.append("Last journal entries (oldest first):\n" + "\n".join(
                f"- {e.date}: discussed {e.discussed}; felt hard: {e.hard_points or 'nothing noted'}; pace: {e.pace or 'not noted'}"
                for e in recent))
        patterns = self.load_learner().patterns
        if patterns:
            lines.append("Learner patterns: " + "; ".join(p.text for p in patterns))
        if plan:
            lines.append("Profile:\n" + plan.profile.model_dump_json())
            proposed = [p for p in versions.pending(plan) if p.draft is not None]
            if not plan.versions and proposed:
                lines.append("Proposed plan, NOT accepted yet (the learner is still deciding):\n"
                             + proposed[-1].draft.model_dump_json()
                             + "\nIf the learner wants it different, put what they want in rebuild; the application "
                               "rebuilds and proposes it. Until then nothing has changed.")
            if plan.versions:
                content = plan.versions[-1].content
                lines.append("Current plan:\n" + content.model_dump_json())
                upcoming = sorted((s for m in content.modules for s in m.sessions
                                   if s.status in ("scheduled", "moved") and s.date >= self.today()), key=lambda s: s.date)[:5]
                lines.append("Upcoming sessions: " + ", ".join(f"{s.id} on {s.date}" for s in upcoming))
                lines.append("This plan is accepted: write any change the learner asks for, even a new structure, as "
                             "change_set operations. rebuild is not available.")
                waiting = [p for p in versions.pending(plan) if p.draft is None]
                if waiting:
                    titles = self.titles(project)
                    lines.append("Pending proposals, not applied yet (the learner decides):\n" + "\n".join(
                        f"- {p.id}: {describe(p.change_set, titles, content)}. Reason: {p.reason}" for p in waiting)
                        + "\nTo change one, put the full corrected change in change_set and its id in replaces_proposal_id.")
        return "\n\n".join(lines)

    # Learner activity and due work

    def begin(self, project_id: str | None = None) -> Project | None:
        """Every mutating endpoint: run due triggers, then load the project and record the learner's activity."""
        self.run_due()
        if project_id is None:
            return None
        project = self.load_project(project_id)
        if lifecycle.record_activity(project, self.now()):
            self.on_return(project)
        return project

    def on_return(self, project: Project) -> None:
        self.say(project, "planner", "Welcome back! Your project is active again; every date was stale, so I'm proposing a "
                                     "catch-up plan that moves your remaining sessions forward from today.")
        self.propose_catch_up(project)

    def propose_catch_up(self, project: Project) -> dict[str, Any] | None:
        plan = project.plans.get(project.active_plan_id) if project.active_plan_id else None
        if plan is None or not plan.versions:
            return None
        ops = lifecycle.catch_up_ops(versions.current_content(plan), plan.profile, self.today())
        if not ops:
            return None
        # The catch-up reschedules everything, so older pending date-only proposals would conflict with it.
        for stale in versions.pending(plan):
            if stale.draft is None and all(op.op in ("move_session", "extend_plan") for op in stale.change_set):
                versions.dismiss(plan, stale.id, "replaced by the catch-up plan")
                self.trace.record("proposal_dismissed", project_id=project.id, proposal_id=stale.id,
                                  reason="replaced by the catch-up plan")
        try:
            outcome = self.route_change(project, plan, ops, trigger="catch_up",
                                        reason="Catch-up: move every remaining session forward from today.")
        except (AgentFailure, BudgetExhausted) as error:
            self.trace.record("run_failed", project_id=project.id, purpose="catch_up", error=str(error))
            return None
        if outcome["outcome"] == "proposal":
            self.say(project, "system", "The catch-up plan is waiting in Proposals.", "notice")
        return outcome

    def run_due(self) -> list[DueTrigger]:
        learner = self.load_learner()
        projects = self.all_projects()
        now = self.clock(learner).now()
        idle = self.end_idle_sessions(projects, now)
        runner = TriggerRunner(self, {p.id: p for p in projects})
        ran = evaluate_due(now, self.load_learner(), projects, runner)
        for project in {p.id: p for p in [*idle, *runner.touched.values()]}.values():
            self.save_project(project)
        return ran

    def next_day(self) -> dict[str, Any]:
        """The demo's Next day button: advance the simulated clock one day and run due triggers."""
        with self.locked():
            learner = self.load_learner()
            learner.clock_offset_days += 1
            self.save_learner(learner)
            ran = self.run_due()
            return {"offset_days": learner.clock_offset_days, "today": self.today().isoformat(),
                    "ran": [t.kind for t in ran]}

    def set_date(self, target: date | None) -> dict[str, Any]:
        """The demo's date picker: jump the simulated clock to a date, or back to the real today with None.

        Forward jumps walk one day at a time so each day's triggers run as with Next day;
        going back only moves the clock and runs nothing.
        """
        with self.locked():
            learner = self.load_learner()
            real_today = local_today(self.clock(learner).real_now(), learner.settings.timezone)
            offset = (target - real_today).days if target else 0
            if not 0 <= offset <= 366:
                raise ServiceError("Pick a date between today and a year from now.", 422)
            ran: list[DueTrigger] = []
            if offset <= learner.clock_offset_days:
                learner.clock_offset_days = offset
                self.save_learner(learner)
            while learner.clock_offset_days < offset:
                learner.clock_offset_days += 1
                self.save_learner(learner)
                ran += self.run_due()
                learner = self.load_learner()  # run_due saves the learner too; keep its changes
            return {"offset_days": learner.clock_offset_days, "today": self.today().isoformat(),
                    "ran": [t.kind for t in ran]}

    # Check-ins

    def _session(self, plan: Plan, session_id: str):
        content = versions.current_content(plan)
        for module in content.modules:
            for session in module.sessions:
                if session.id == session_id:
                    return module, session
        raise ServiceError(f"Session {session_id} is no longer in the plan.", 409)

    def _previous_missed(self, plan: Plan, session_id: str) -> bool:
        sessions = sorted((s for m in versions.current_content(plan).modules for s in m.sessions), key=lambda s: s.date)
        ids = [s.id for s in sessions]
        index = ids.index(session_id)
        return index > 0 and sessions[index - 1].status == "missed"

    def _checkin_context(self, project: Project, plan: Plan, session_id: str) -> tuple[str, dict]:
        module, session = self._session(plan, session_id)
        learner = self.load_learner()
        context = checkin_graph.session_context(
            plan, module, session, today=self.today(), previous_missed=self._previous_missed(plan, session_id),
            patterns=[p.text for p in learner.patterns],
        )
        slot = next(free_slots(versions.current_content(plan), plan.profile, after=self.today()), None)
        script_vars = {"session_id": session.id, "session_date": session.date.isoformat(), "module_title": module.title,
                       "session_day": f"{session.date:%A, %b %-d}", "module_short": module.title.split(":")[0],
                       "module_id": module.id, "next_free_slot": (slot or self.today()).isoformat(),
                       "two_in_a_row": "yes" if self._previous_missed(plan, session_id) else "no",
                       "asked_why": (project.session.context.get("asked_why", "no") if project.session else "no")}
        return context, script_vars

    def trigger_checkin(self, project: Project, trigger: DueTrigger) -> None:
        plan = self.plan_of(project)
        context, script_vars = self._checkin_context(project, plan, trigger.session_id)
        with variables(**script_vars):
            question = checkin_graph.ask(self.runtime(), project_id=project.id, context=context)
        checkin = CheckIn(id=f"c-{uuid4().hex[:8]}", session_id=trigger.session_id, asked_at=self.now(), question=question.message)
        plan.checkins.append(checkin)
        self.new_session(project, "checkin", session_id=trigger.session_id, checkin_id=checkin.id)
        self.say(project, "planner", question.message, "checkin")
        notifications.notify(project, "checkin", question.message, self.now())

    def _chat_checkin(self, project: Project, message: str) -> None:
        plan = self.plan_of(project)
        ctx = project.session.context
        checkin = next(c for c in plan.checkins if c.id == ctx["checkin_id"])
        module, session = self._session(plan, ctx["session_id"])
        context, script_vars = self._checkin_context(project, plan, session.id)
        replies = [m.text for m in project.session.messages if m.kind == "checkin" and m.role == "learner"
                   and m.at >= checkin.asked_at] or [message]
        held = self._previous_missed(plan, session.id) and not ctx.get("asked_why")  # a change now is set aside

        def applicable(result: CheckInResult) -> list[str]:
            """A change the learner is offered must apply; otherwise the planner fixes it before they see the reply."""
            if held or not (result.needs_change and result.change_set):
                return []
            problems = self.change_problems(project, plan, result.change_set)
            if not problems:
                return []
            return ["That change can't be made: " + "; ".join(problems) + " Choose one of the free days in the "
                    "context, or propose no change, and make your reply say exactly what you propose."]

        with variables(**script_vars, learner_message=message):
            result = checkin_graph.answer(self.runtime(), self.toolbox(project, plan), project_id=project.id,
                                          context=context, question=checkin.question, replies=replies,
                                          moved_before=bool(session.moved_from), validate=applicable)
        two_in_a_row = result.outcome == "not_done" and self._previous_missed(plan, session.id)
        if two_in_a_row and not ctx.get("asked_why"):
            # Two misses in a row: ask why before proposing; a change set in this turn is set aside.
            if result.change_set:
                self.trace.record("change_held", project_id=project.id, reason="two misses in a row: ask why first",
                                  change=describe(result.change_set, self.titles(project), versions.current_content(plan)))
            ctx["asked_why"] = "yes"
            self.say(project, "planner", result.reply, "checkin")
            self.hand_over_change_request(project, plan, result.plan_change_request, flow="checkin")
            return
        checkin.answer = " / ".join(replies)
        checkin.outcome = result.outcome
        notifications.mark_type_read(project, "checkin")  # answered: the question leaves the feed
        # Session status is tracking data on the current version; the plan's structure changes only by new versions.
        session.status = {"done": "done", "partial": "done", "not_done": "missed"}[result.outcome]
        self.say(project, "planner", result.reply, "checkin")
        if result.needs_change and result.change_set:
            outcome = self.route_change(project, plan, result.change_set, trigger="checkin",
                                        reason=result.reason or f"Check-in for {session.id}: {result.outcome}")
            checkin.proposal_id = outcome.get("proposal_id")
            if outcome["outcome"] == "auto_applied":
                self.say(project, "system", "Applied by your approval rules: " + plan.versions[-1].summary + ".", "notice")
            elif outcome["outcome"] == "proposal":
                self.say(project, "system", "I've put that change in Proposals for you to accept, edit or dismiss.", "notice")
            else:  # the trace keeps the validation errors
                self.say(project, "system", CHANGE_NOT_PROPOSED, "notice")
        self.new_session(project, "chat")
        self.hand_over_change_request(project, plan, result.plan_change_request, flow="checkin")

    # Mastery checks

    def _module(self, plan: Plan, module_id: str):
        for module in versions.current_content(plan).modules:
            if module.id == module_id:
                return module
        raise ServiceError(f"Module {module_id} is no longer in the plan.", 409)

    def trigger_mastery(self, project: Project, trigger: DueTrigger) -> None:
        plan = self.plan_of(project)
        module = self._module(plan, trigger.module_id)
        with variables(module_id=module.id, module_title=module.title, module_short=module.title.split(":")[0]):
            spec = mastery_graph.write_script(self.runtime(), project_id=project.id, profile=plan.profile,
                                              module=module, items=project.source_cache)
            opening = mastery_graph.deliver(self.runtime(), project_id=project.id, profile=plan.profile, spec=spec,
                                            transcript=[])
        session = self.new_session(project, "mastery", module_id=module.id, spec=spec.model_dump_json())
        self.say(project, "planner", opening.reply, "mastery")
        self.trace.record("mastery_started", project_id=project.id, module_id=module.id, max_turns=spec.max_turns)

    def _mastery_transcript(self, project: Project) -> list[tuple[str, str]]:
        started = project.session.started_at
        return [(m.role, m.text) for m in project.session.messages
                if m.kind == "mastery" and m.role in ("learner", "planner") and m.at >= started]

    def _chat_mastery(self, project: Project, message: str) -> None:
        plan = self.plan_of(project)
        ctx = project.session.context
        spec = MasteryCheckSpec.model_validate_json(ctx["spec"])
        module = self._module(plan, ctx["module_id"])
        transcript = self._mastery_transcript(project)
        learner_turns = sum(1 for role, _ in transcript if role == "learner")
        learner_words = " ".join(text for role, text in transcript if role == "learner")
        with variables(module_id=module.id, module_title=module.title, module_short=module.title.split(":")[0],
                       learner_message=learner_words):
            if learner_turns < spec.max_turns:
                turn = mastery_graph.deliver(self.runtime(), project_id=project.id, profile=plan.profile, spec=spec,
                                             transcript=transcript)
                self.say(project, "planner", turn.reply, "mastery")
                self.hand_over_change_request(project, plan, turn.plan_change_request, flow="mastery")
                if not turn.done:
                    return
                transcript = self._mastery_transcript(project)
            result = mastery_graph.grade(self.runtime(), project_id=project.id, profile=plan.profile, spec=spec,
                                         transcript=transcript)
        plan.mastery_results.append(MasteryResult(module_id=module.id, verdict=result.verdict, feedback=result.feedback,
                                                  graded_at=self.now()))
        self.trace.record("mastery_graded", project_id=project.id, role="reviewer", module_id=module.id,
                          verdict=result.verdict, missed_points=result.missed_points)
        self.new_session(project, "chat")
        if result.verdict == "pass":
            self.say(project, "planner", f"You passed the check for “{module.title}”. {result.feedback}", "mastery")
            due = {m.id for m in versions.current_content(plan).modules if not m.known and m.sessions}
            if due <= {r.module_id for r in plan.mastery_results if r.verdict == "pass"}:
                self.say(project, "planner", "You've passed every mastery check in this plan. When you feel confident, "
                                             "press “I feel confident”.")
            return
        self.say(project, "planner", f"Not quite there yet on “{module.title}”. {result.feedback} "
                                     "I'd like to revisit this module with a couple of extra sessions.", "mastery")
        self.propose_revisit(project, plan, module, result.missed_points)

    def propose_revisit(self, project: Project, plan: Plan, module, missed: list[str]) -> dict[str, Any]:
        ops: list[Operation] = [ExtendModule(module_id=module.id, sessions=2)]
        try:
            apply(versions.current_content(plan), ops, versions.context(plan, "planner", self.today()))
        except ChangeError:
            ops = [ExtendPlan(weeks=1), *ops]  # no free slot left: the revisit needs another week
        reason = f"Revisit “{module.title}” after the mastery check" + (f": {'; '.join(missed)}" if missed else ".")
        outcome = self.route_change(project, plan, ops, trigger="mastery", reason=reason)
        if outcome["outcome"] == "proposal":
            self.say(project, "system", "I've put the revisit in Proposals for you to accept, edit or dismiss.", "notice")
        return outcome

    # Module done checkbox (tracking, not a plan change: no new version)

    CHECKBOX = "Marked done with the module checkbox"

    def set_module_done(self, project_id: str, module_id: str, done: bool) -> dict[str, Any]:
        with self.locked():
            project = self.begin(project_id)
            plan = self.plan_of(project)
            module = self._module(plan, module_id)
            if module.known:
                raise ServiceError("This module is marked as known; there is nothing to tick off.", 409)
            changed = 0
            if done:
                open_checkin = project.session.context.get("session_id") if project.session and project.session.flow == "checkin" else None
                for session in module.sessions:
                    if session.status == "done":
                        continue
                    session.status = "done"
                    changed += 1
                    existing = next((c for c in plan.checkins if c.session_id == session.id and not c.outcome), None)
                    if existing:
                        existing.outcome, existing.answer = "done", self.CHECKBOX
                    else:
                        plan.checkins.append(CheckIn(id=f"c-{uuid4().hex[:8]}", session_id=session.id, asked_at=self.now(),
                                                     answer=self.CHECKBOX, outcome="done"))
                if open_checkin in {s.id for s in module.sessions}:
                    notifications.mark_type_read(project, "checkin")
                    self.new_session(project, "chat")
                    self.say(project, "system", f"Marked “{module.title}” done, so that check-in is answered.", "notice")
            else:
                ticked = {c.session_id for c in plan.checkins if c.answer == self.CHECKBOX}
                for session in module.sessions:
                    if session.id in ticked and session.status == "done":
                        session.status = "moved" if session.moved_from else "scheduled"
                        changed += 1
                plan.checkins = [c for c in plan.checkins
                                 if not (c.answer == self.CHECKBOX and c.session_id in {s.id for s in module.sessions})]
            self.trace.record("module_done", project_id=project.id, module_id=module.id, done=done, sessions=changed)
            self.save_project(project)
            return {"module_id": module.id, "done": done, "sessions_changed": changed}

    def project_summary(self, project: Project) -> dict[str, Any]:
        """What a home card shows: state, progress, next session and what needs attention."""
        plan = project.plans.get(project.active_plan_id) if project.active_plan_id else None
        summary: dict[str, Any] = {
            "id": project.id, "title": project.title, "state": project.state,
            "updated_at": project.last_learner_activity_at.isoformat(), "awaiting": project.awaiting,
            "progress": None, "next_session": None,
            "attention": {"proposals": 0, "checkin": False, "mastery": False, "intake": False,
                          "unread": len(notifications.unread(project))},
        }
        flow = project.session.flow if project.session else None
        summary["attention"].update(checkin=flow == "checkin", mastery=flow == "mastery", intake=flow == "intake")
        if plan is None:
            return summary
        summary["attention"]["proposals"] = len(versions.pending(plan))
        summary["topic"] = plan.profile.topic
        if plan.versions:
            content = versions.current_content(plan)
            sessions = [s for m in content.modules for s in m.sessions if s.status != "skipped"]
            modules = [m for m in content.modules if m.sessions or m.known]
            finished = [m for m in modules if m.known or (m.sessions and all(s.status == "done" for s in m.sessions))]
            summary["progress"] = {
                "sessions_done": sum(1 for s in sessions if s.status == "done"), "sessions": len(sessions),
                "modules_done": len(finished), "modules": len(modules),
            }
            upcoming = sorted(((s, m) for m in content.modules for s in m.sessions
                               if s.status in ("scheduled", "moved") and s.date >= self.today()), key=lambda x: x[0].date)
            if upcoming:
                s, m = upcoming[0]
                summary["next_session"] = {"date": s.date.isoformat(), "module": m.title, "minutes": s.minutes}
        return summary

    # Journal and patterns

    def _session_transcript(self, project: Project) -> list[tuple[str, str]]:
        if project.session is None:
            return []
        return [(m.role, m.text) for m in project.session.messages
                if m.role in ("learner", "planner") and m.kind != "intake" and m.at >= project.session.started_at]

    def _end_session(self, project: Project, reason: str) -> JournalEntry | None:
        """Write the journal entry and update patterns, then start a fresh, empty chat."""
        transcript = self._session_transcript(project)
        if not any(role == "learner" for role, _ in transcript):
            return None
        rt = self.runtime()
        learner_words = " ".join(text for role, text in transcript if role == "learner")[:400]
        with variables(learner_message=learner_words):
            written = journal_graph.write_entry(rt, project_id=project.id, transcript=transcript)
        entry = JournalEntry(date=self.today(), written_at=self.now(), **written.model_dump())
        project.journal.append(entry)
        self.trace.record("journal_written", project_id=project.id, reason=reason, **written.model_dump())
        self._update_patterns(project)
        now = self.now()
        project.session = ChatSession(id=f"s-{uuid4().hex[:10]}", flow="chat", started_at=now, last_message_at=now)
        self.say(project, "system", "Session ended. I saved what we covered in your journal.", "notice")
        return entry

    def _update_patterns(self, project: Project) -> None:
        learner = self.load_learner()
        plan = project.plans.get(project.active_plan_id) if project.active_plan_id else None
        dismissed = [{"change": describe(p.change_set, self.titles(project)), "reason": p.dismissal_reason}
                     for p in (plan.proposals if plan else []) if p.status == "dismissed"][-5:]
        checkins = [{"session": c.session_id, "outcome": c.outcome, "answer": c.answer}
                    for c in (plan.checkins if plan else []) if c.outcome][-5:]
        evidence = {"recent_dismissals": dismissed, "recent_checkins": checkins}
        already_done = sum(1 for d in dismissed if (d["reason"] or "").lower() == "already done")
        with variables(recent_already_done="yes" if already_done >= 2 else "no"):
            update = journal_graph.update_patterns(self.runtime(), project_id=project.id, evidence=evidence,
                                                   patterns=[p.model_dump(mode="json") for p in learner.patterns])
        existing = {p.text.strip().lower() for p in learner.patterns}
        for text in update.add:
            if text.strip() and text.strip().lower() not in existing:
                learner.patterns.append(Pattern(id=f"pat-{uuid4().hex[:8]}", text=text.strip()[:300], source="journal",
                                                created_at=self.now()))
        for edit in update.update:
            for pattern in learner.patterns:
                if pattern.id == edit.id:
                    pattern.text = edit.text.strip()[:300]
        self.save_learner(learner)
        self.trace.record("patterns_updated", project_id=project.id, added=update.add,
                          updated=[u.model_dump() for u in update.update])

    def end_session(self, project_id: str) -> dict[str, Any]:
        with self.locked():
            project = self.begin(project_id)
            if project.session and project.session.flow not in ("chat",):
                raise ServiceError("Finish the current conversation (check-in, mastery check or interview) first.", 409)
            try:
                entry = self._end_session(project, "end session button")
            except BudgetExhausted:
                self.say(project, "planner", ALLOWANCE_MESSAGE, "notice")
                entry = None
            except AgentFailure as error:
                self.trace.record("run_failed", project_id=project.id, purpose="journal", error=str(error))
                raise ServiceError(f"I couldn't write the journal entry ({error.label}).", 502) from error
            self.save_project(project)
            return {"journal_entry": entry.model_dump(mode="json") if entry else None}

    def end_idle_sessions(self, projects: list[Project], now: datetime) -> list[Project]:
        """A chat session ends after 30 minutes idle; its journal entry is written then."""
        ended = []
        for project in projects:
            session = project.session
            if session and session.flow == "chat" and now - session.last_message_at >= IDLE_SESSION:
                try:
                    if self._end_session(project, "30 minutes idle"):
                        ended.append(project)
                except (AgentFailure, BudgetExhausted) as error:
                    self.trace.record("run_failed", project_id=project.id, purpose="journal", error=str(error))
        return ended

    def journal(self, project_id: str) -> dict[str, Any]:
        with self.locked():  # every storage read waits its turn: the hosted proxy caps concurrent requests
            project = self.load_project(project_id)
            return {"entries": [e.model_dump(mode="json") for e in project.journal]}

    # Lifecycle: silence, confident, updates, archive, restart, extend, derive, plan end

    def trigger_silence(self, project: Project, trigger: DueTrigger) -> None:
        lifecycle.pause_for_silence(project)
        self.new_session(project, "chat")  # an unanswered check-in or check closes with the pause
        notifications.mark_type_read(project, "checkin")
        self.say(project, "planner", lifecycle.GOODBYE, "notice")
        notifications.notify(project, "goodbye", lifecycle.GOODBYE, self.now())

    def trigger_plan_end(self, project: Project, trigger: DueTrigger) -> None:
        plan = self.plan_of(project)
        passed = [r.module_id for r in plan.mastery_results if r.verdict == "pass"]
        summary = f"Modules with a passed mastery check: {', '.join(passed) or 'none'}."
        turn = endings_graph.ending_turn(self.runtime(), project_id=project.id, plan=plan, summary=summary)
        plan.ending_prompted = True
        project.awaiting = "ending_choice"
        self.new_session(project, "chat")
        self.say(project, "planner", turn.reply, "ending")

    def _lifecycle(self, project_id: str, action) -> dict[str, Any]:
        with self.locked():
            project = self.begin(project_id)
            try:
                result = action(project) or {}
            except lifecycle.LifecycleError as error:
                raise ServiceError(str(error), 409) from error
            self.save_project(project)
            return {"state": project.state, **result}

    def confident(self, project_id: str) -> dict[str, Any]:
        def act(project: Project):
            lifecycle.ask_about_updates(project)
            self.say(project, "planner", "That's wonderful to hear. Do you still want updates on new papers and books "
                                         "for this topic, or shall I archive the project?")
        return self._lifecycle(project_id, act)

    def updates(self, project_id: str, wants_updates: bool) -> dict[str, Any]:
        def act(project: Project):
            if project.awaiting != "updates_choice":
                raise ServiceError("Press I feel confident first.", 409)
            lifecycle.choose_updates(project, wants_updates)
            self.say(project, "planner", "I'll keep an eye out for new material at your radar cadence." if wants_updates
                     else "Archived. Your plan, its history and your journal are kept; restart any time.")
        return self._lifecycle(project_id, act)

    def archive(self, project_id: str) -> dict[str, Any]:
        def act(project: Project):
            lifecycle.archive(project)
            self.say(project, "planner", "Archived. Everything is kept; you can restart this project any time.")
        return self._lifecycle(project_id, act)

    def restart(self, project_id: str) -> dict[str, Any]:
        def act(project: Project):
            lifecycle.restart(project, self.now())
            self.say(project, "planner", "Welcome back! Since the dates are stale, I'm proposing a catch-up plan.")
            return {"catch_up": self.propose_catch_up(project)}
        return self._lifecycle(project_id, act)

    def extend(self, project_id: str, weeks: int = 2) -> dict[str, Any]:
        def act(project: Project):
            if project.state != "active":
                raise ServiceError("Only an active project can be extended.", 409)
            plan = self.plan_of(project)
            project.awaiting = None
            outcome = self.route_change(project, plan, [ExtendPlan(weeks=weeks)], trigger="extension",
                                        reason=f"The learner wants {weeks} more week(s) on this plan.")
            if outcome["outcome"] == "rejected":
                raise ServiceError(outcome["error"], 409)
            self.say(project, "system", "The extension is waiting in Proposals." if outcome["outcome"] == "proposal"
                     else "Extended the plan by your approval rules.", "notice")
            return {"outcome": outcome}
        return self._lifecycle(project_id, act)

    def derive(self, project_id: str, message: str) -> dict[str, Any]:
        message = (message or "").strip()
        if not message:
            raise ServiceError("Tell me what the new, more focused plan should be about.")
        with self.locked():
            project = self.begin(project_id)
            if project.state not in ("active", "radar_only"):
                raise ServiceError("Restart the project before building a more focused plan.", 409)
            parent = self.plan_of(project)
            if not parent.versions:
                raise ServiceError("Accept a plan before building a more focused one.", 409)
            try:
                decision = intake_graph.check_scope(self.runtime(), project_id=project.id, message=message)
            except (AgentFailure, BudgetExhausted) as error:
                self.trace.record("run_failed", project_id=project.id, purpose="derive.scope", error=str(error))
                self.say(project, "planner", f"I couldn't start the new plan ({error.label}). Try again."
                         if isinstance(error, AgentFailure) else ALLOWANCE_MESSAGE, "notice")
                self.save_project(project)
                return {"ok": False}
            if not decision.in_scope:
                self.say(project, "learner", message)
                self.say(project, "planner", decline_message(decision))
                self.save_project(project)
                return {"ok": True, "declined": True}
            project.awaiting = None
            self.new_session(project, "intake", parent_plan_id=parent.id, topic=parent.profile.topic, interests=message,
                             request="A derived plan: go deeper. Keep the completed modules as known.")
            self.say(project, "learner", message, "intake")
            self.say(project, "planner", DERIVED_OPENING, "intake")
            self.save_project(project)
            return {"ok": True, "declined": False}

    def intake_form(self, project: Project, learner: Learner) -> dict[str, Any]:
        """The answers the form opens with: what was sent before, else the last plan's schedule and rules."""
        ctx = project.session.context
        if ctx.get("answers"):  # sent, but not read yet (Retry is offered): show what they sent
            return {"answers": json.loads(ctx["answers"]), "sent": True}
        parent = project.plans.get(ctx.get("parent_plan_id", ""))
        answers: dict[str, Any] = {
            "topic": ctx.get("topic", project.title), "interests": ctx.get("interests", ""), "goal": "", "focus": None,
            "prior_knowledge": "", "timeframe_weeks": 6, "session_days": [], "session_minutes": 60,
            "start_date": (self.today() + timedelta(days=1)).isoformat(),
            "preset": learner.approval_rules.preset or "small_stuff", "notes": "",
        }
        base = parent.intake if parent and parent.intake else learner.intake_defaults
        if base:
            answers.update(timeframe_weeks=base.timeframe_weeks, session_days=base.session_days,
                           session_minutes=base.session_minutes)
            if parent:  # the same learner and field: what they know and why carry over
                answers.update(goal=base.goal, focus=base.focus, prior_knowledge=base.prior_knowledge)
        elif parent:
            p = parent.profile
            answers.update(goal=p.goal, focus=p.focus, prior_knowledge=p.prior_knowledge, timeframe_weeks=p.timeframe_weeks,
                           session_days=p.session_days, session_minutes=p.session_minutes)
        return {"answers": answers, "sent": False}

    def completed_modules(self, plan: Plan) -> list[Module]:
        passed = {r.module_id for r in plan.mastery_results if r.verdict == "pass"}
        done = []
        for module in versions.current_content(plan).modules:
            finished = module.sessions and all(s.status in ("done", "skipped") for s in module.sessions)
            if module.known or module.id in passed or finished:
                done.append(module)
        return done

    def inherit_into(self, project: Project, plan: Plan, content: PlanContent) -> PlanContent:
        """A derived plan keeps the parent's completed modules as known, ahead of the new ones."""
        parent = project.plans[plan.parent_plan_id]
        completed = self.completed_modules(parent)
        done_titles = {m.title for m in completed}
        content = content.model_copy(deep=True)
        for module in content.modules:  # a new module the learner already completed stays known
            if module.title in done_titles:
                module.known, module.sessions = True, []
        titles = {m.title for m in content.modules}
        ids = {m.id for m in content.modules}
        known = []
        for module in completed:
            if module.title in titles:
                continue
            new_id = module.id if module.id not in ids else f"{module.id}-known"
            known.append(module.model_copy(update={"id": new_id, "known": True, "sessions": [], "prerequisites": []}, deep=True))
        modules = known + list(content.modules)
        for order, module in enumerate(modules, start=1):
            module.order = order
        return content.model_copy(update={"modules": modules})

    def finish_derive(self, project: Project, plan: Plan) -> None:
        parent = project.plans.get(plan.parent_plan_id) if plan.parent_plan_id else None
        if parent is None or parent.state == "archived":
            return
        plan.mastery_results = [*parent.mastery_results, *plan.mastery_results]
        parent.state = "archived"
        project.state = "active"
        project.tracking_on = True
        self.trace.record("plan_derived", project_id=project.id, parent=parent.id, plan=plan.id)

    # Radar

    def trigger_radar(self, project: Project, trigger: DueTrigger) -> None:
        self.sweep(project)

    def sweep(self, project: Project) -> dict[str, Any]:
        plan = self.plan_of(project)
        content = versions.current_content(plan)
        since = (project.last_radar_at or self.now() - timedelta(days=30)).date()
        toolbox = self.toolbox(project, plan)
        candidates = radar_graph.search(toolbox, plan, content, since=since, seen=set(project.radar_log))
        project.radar_log = [*project.radar_log, *(c["item_id"] for c in candidates)][-500:]
        project.last_radar_at = self.now()
        self.trace.record("radar_sweep", project_id=project.id, since=since.isoformat(), candidates=len(candidates))
        if not candidates:
            return {"added": 0, "proposed": 0}
        rt = self.runtime()
        triage = radar_graph.triage(rt, project_id=project.id, plan=plan, content=content, candidates=candidates)
        additions = [a.model_dump() for a in triage.additions[:3]]
        if not additions:
            return {"added": 0, "proposed": 0}
        review = radar_graph.quality(rt, project_id=project.id, plan=plan, additions=additions)
        flagged = {i.target for i in review.issues}
        self.trace.record("review_round", project_id=project.id, round=1, verdict=review.verdict,
                          issues=[i.model_dump() for i in review.issues], change="radar additions")
        added = proposed = 0
        for addition in additions:
            if addition["item_id"] in flagged:
                continue
            outcome = self.route_change(project, plan, [AddResource(module_id=addition["module_id"], item_id=addition["item_id"],
                                                                    role="optional", note=addition["why"][:200])],
                                        trigger="radar", reason=addition["why"], reviewed=True)
            added += outcome["outcome"] == "auto_applied"
            proposed += outcome["outcome"] == "proposal"
        if added or proposed:
            found = added + proposed
            parts = [f"{added} added by your rules"] if added else []
            parts += [f"{proposed} waiting in Proposals"] if proposed else []
            notifications.notify(project, "radar", f"Found {found} new item{'s' if found != 1 else ''} for your plan: "
                                                   + " and ".join(parts) + ".", self.now())
        return {"added": added, "proposed": proposed, "flagged": sorted(flagged)}

    def radar(self, project_id: str) -> dict[str, Any]:
        with self.locked():
            project = self.begin(project_id)
            if project.state not in ("active", "radar_only"):
                raise ServiceError("The radar runs only for active or radar-only projects.", 409)
            try:
                result = self.sweep(project)
            except BudgetExhausted:
                self.say(project, "planner", ALLOWANCE_MESSAGE, "notice")
                result = {"added": 0, "proposed": 0}
            except AgentFailure as error:
                self.trace.record("run_failed", project_id=project.id, purpose="radar", error=str(error))
                raise ServiceError(f"The search for new material failed ({error.label}).", 502) from error
            self.save_project(project)
            return result

    def mark_read(self, project_id: str, ids: list[str] | None) -> dict[str, Any]:
        with self.locked():
            project = self.begin(project_id)
            count = notifications.mark_read(project, ids)
            self.save_project(project)
            return {"marked": count}

    # Changes: validate, review if structural or radar, approval rules, then auto-apply or propose

    def titles(self, project: Project) -> dict[str, str]:
        return {item_id: item.title for item_id, item in project.source_cache.items()}

    def change_problems(self, project: Project, plan: Plan, ops: list[Operation]) -> list[str]:
        """Why a change would be rejected, without applying it. Empty when it would apply."""
        try:
            after = apply(versions.current_content(plan), ops, versions.context(plan, "planner", self.today()))
        except ChangeError as error:
            return [str(error)]
        return validate_change(after, plan.profile, project.source_cache)

    def route_change(self, project: Project, plan: Plan, ops: list[Operation], *, trigger: Trigger, reason: str,
                     reviewed: bool = False) -> dict[str, Any]:
        now = self.now()
        titles = self.titles(project)
        before = versions.current_content(plan)
        current = versions.current_content(plan)
        try:
            after = apply(current, ops, versions.context(plan, "planner", self.today()))
        except ChangeError as error:
            self.trace.record("change_rejected", project_id=project.id, trigger=trigger, error=str(error))
            return {"outcome": "rejected", "error": str(error)}
        errors = validate_change(after, plan.profile, project.source_cache)
        if errors:
            self.trace.record("change_rejected", project_id=project.id, trigger=trigger, errors=errors)
            return {"outcome": "rejected", "error": "; ".join(errors)}
        if (is_structural(ops) or trigger == "radar") and not reviewed:
            reviewed = self.review_change(project, plan, ops, reason)
        decision = rules.decide(ops, self.load_learner().approval_rules, current)
        self.trace.record("rule_decision", project_id=project.id, trigger=trigger, auto=decision.auto,
                          rule=decision.rule, unmatched=decision.unmatched, change=describe(ops, titles, before))
        if decision.auto:
            proposal, version = versions.auto_apply(plan, ops, rule=decision.rule, trigger=trigger, reason=reason,
                                                    now=now, reviewed=reviewed, today=self.today(), titles=titles)
            rule_names = " and ".join(f"“{rules.PRESET_LABELS.get(n, n)}”" for n in decision.rule.split("+"))
            notifications.notify(project, "auto_applied", f"{version.summary} (applied by your {rule_names} rule).", now)
            return {"outcome": "auto_applied", "proposal_id": proposal.id, "version": version.number}
        proposal = versions.create_proposal(plan, trigger=trigger, reason=reason, now=now, change_set=ops, reviewed=reviewed)
        notifications.notify(project, "proposal", f"New proposal: {describe(ops, titles, before)}.", now)
        return {"outcome": "proposal", "proposal_id": proposal.id}

    def review_change(self, project: Project, plan: Plan, ops: list[Operation], reason: str) -> bool:
        """Structural changes and radar additions are reviewed; the planner keeps the final call."""
        from langchain_core.messages import HumanMessage

        from app.schemas import ReviewResult

        cited = {getattr(op, "item_id", None) or getattr(op, "new_item_id", None) for op in ops} - {None}
        brief = (
            "Review this proposed change to the learner's plan.\n\nProfile:\n" + plan.profile.model_dump_json() +
            "\n\nCurrent plan:\n" + versions.current_content(plan).model_dump_json() +
            "\n\nChange:\n" + OPS.dump_json(ops).decode() + "\nReason: " + reason +
            "\n\nItems it adds:\n" + str({i: project.source_cache[i].model_dump(mode="json") for i in cited if i in project.source_cache})
        )
        result = call_structured(self.runtime(), project_id=project.id, role="reviewer", purpose="change.review",
                                 skills=["reviewer-plan", "scope", f"focus-{plan.profile.focus}"], context="",
                                 messages=[HumanMessage(content=brief)], schema=ReviewResult)
        self.trace.record("review_round", project_id=project.id, round=1, verdict=result.verdict,
                          issues=[i.model_dump() for i in result.issues],
                          change=describe(ops, self.titles(project), versions.current_content(plan)))
        return True

    # Proposals, edits, history

    def accept(self, proposal_id: str, ops_raw: list | None = None) -> dict[str, Any]:
        with self.locked():
            project = self.begin(self.find_proposal(proposal_id)[0].id)
            plan = self.plan_of(project)
            ops = OPS.validate_python(ops_raw) if ops_raw is not None else None
            try:
                proposal = versions.find_proposal(plan, proposal_id)
                version = versions.accept(plan, proposal_id, now=self.now(), ops=ops, today=self.today(),
                                          titles=self.titles(project))
            except (versions.VersionError, ChangeError) as error:
                raise ServiceError(str(error), 409) from error
            for item in learner_items(ops or [], self.now()):
                project.source_cache[item.id] = item
            if proposal.draft is not None and project.last_radar_at is None:
                project.last_radar_at = self.now()  # radar sweeps start counting from the accepted plan
            if proposal.draft is not None and plan.parent_plan_id:
                self.finish_derive(project, plan)
            self.trace.record("proposal_accepted", project_id=project.id, proposal_id=proposal_id, version=version.number,
                              edited=ops is not None)
            self.save_project(project)
            return {"version": version.number}

    def dismiss(self, proposal_id: str, reason: str) -> dict[str, Any]:
        with self.locked():
            project = self.begin(self.find_proposal(proposal_id)[0].id)
            plan = self.plan_of(project)
            try:
                versions.dismiss(plan, proposal_id, reason)
            except versions.VersionError as error:
                raise ServiceError(str(error), 400 if "why" in str(error) else 409) from error
            self.trace.record("proposal_dismissed", project_id=project.id, proposal_id=proposal_id, reason=reason)
            self.save_project(project)
            return {"ok": True}

    def reject_first_plan(self, project_id: str, reason: str) -> dict[str, Any]:
        reason = (reason or "").strip()
        if not reason:
            raise ServiceError("Tell me what you'd like to change, so I can rebuild the plan.")
        with self.locked():
            project = self.begin(project_id)
            plan = self.plan_of(project)
            drafts = [p for p in versions.pending(plan) if p.draft is not None]
            if not drafts:
                raise ServiceError("There is no plan proposal to reject.", 409)
            versions.dismiss(plan, drafts[-1].id, reason)
            self.say(project, "learner", f"I'd like a different plan: {reason}")
            self.say(project, "planner", "Thanks for telling me. I'll rebuild the plan with that in mind.")
            self.rebuild_proposed_plan(project, plan, reason)
            self.save_project(project)
            return {"ok": True}

    def find_proposal(self, proposal_id: str) -> tuple[Project, Plan]:
        for project in self.all_projects():
            for plan in project.plans.values():
                if any(p.id == proposal_id for p in plan.proposals):
                    return project, plan
        raise ServiceError(f"Proposal {proposal_id} does not exist.", 404)

    def edit_plan(self, project_id: str, ops_raw: list) -> dict[str, Any]:
        with self.locked():
            project = self.begin(project_id)
            plan = self.plan_of(project)
            ops = OPS.validate_python(ops_raw)
            try:
                version = versions.learner_edit(plan, ops, now=self.now(), today=self.today(), titles=self.titles(project))
            except (ChangeError, versions.VersionError) as error:
                raise ServiceError(str(error), 409) from error
            for item in learner_items(ops, self.now()):
                project.source_cache[item.id] = item
            self.trace.record("learner_edit", project_id=project.id, version=version.number, change=version.summary)
            self.save_project(project)
            return {"version": version.number}

    def calendar(self, project_id: str, *, app_url: str = "") -> tuple[str, str]:
        """The plan's upcoming sessions as an iCalendar file. Returns the file name and the text."""
        from app.domain.calendar import plan_calendar

        with self.locked():
            project = self.load_project(project_id)
            plan = self.plan_of(project)
            if not plan.versions:
                raise ServiceError("Accept a plan first; then its sessions can go in your calendar.", 409)
            if project.state != "active":
                raise ServiceError("Only an active plan has sessions ahead to put in your calendar.", 409)
            learner = self.load_learner()
            hour, minute = map(int, learner.settings.study_time.split(":"))
            text = plan_calendar(plan_id=plan.id, title=project.title, content=versions.current_content(plan),
                                 today=self.today(), timezone=learner.settings.timezone,
                                 study_time=time(hour, minute), now=self.now(), app_url=app_url,
                                 items=project.source_cache, sequence=len(plan.versions))
        slug = re.sub(r"[^a-z0-9]+", "-", project.title.lower()).strip("-")[:40] or "plan"
        return f"{slug}-sessions.ics", text

    def history(self, project_id: str) -> dict[str, Any]:
        with self.locked():
            project = self.load_project(project_id)
            return versions.history(self.plan_of(project))

    def restore(self, project_id: str, number: int) -> dict[str, Any]:
        with self.locked():
            project = self.begin(project_id)
            plan = self.plan_of(project)
            try:
                version = versions.restore(plan, number, now=self.now())
            except versions.VersionError as error:
                raise ServiceError(str(error), 404) from error
            self.trace.record("restore", project_id=project.id, restored=number, version=version.number)
            self.save_project(project)
            return {"version": version.number}

    # Settings

    def get_settings(self) -> dict[str, Any]:
        with self.locked():
            return self._settings_view()

    def _settings_view(self) -> dict[str, Any]:
        learner = self.load_learner()
        return {
            "approval_rules": learner.approval_rules.model_dump(mode="json"),
            "presets": rules.PRESET_LABELS,
            "settings": learner.settings.model_dump(mode="json"),
            "patterns": [p.model_dump(mode="json") for p in learner.patterns],
            "videos_server_key": self.settings.videos_enabled,
            "projects": {p.id: {"tracking_on": p.tracking_on, "radar_on": p.radar_on, "radar_cadence": p.radar_cadence,
                                "state": p.state, "title": p.title} for p in self.all_projects()},
        }

    def put_settings(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.locked():
            self.begin()
            learner = self.load_learner()
            if "approval_rules" in body:
                learner.approval_rules = ApprovalRules.model_validate(body["approval_rules"])
            if "settings" in body:  # a partial update keeps the other settings
                learner.settings = LearnerSettings.model_validate({**learner.settings.model_dump(), **body["settings"]})
            if "patterns" in body:
                learner.patterns = self.edited_patterns(learner, body["patterns"])
            self.save_learner(learner)
            for project_id, toggles in (body.get("projects") or {}).items():
                project = self.load_project(project_id)
                try:
                    if "radar_cadence" in toggles:
                        if toggles["radar_cadence"] not in ("weekly", "monthly"):
                            raise ServiceError("Radar cadence must be weekly or monthly.")
                        project.radar_cadence = toggles["radar_cadence"]
                    if "tracking_on" in toggles or "radar_on" in toggles:
                        lifecycle.set_toggles(project, tracking_on=toggles.get("tracking_on"), radar_on=toggles.get("radar_on"))
                except lifecycle.LifecycleError as error:
                    raise ServiceError(str(error), 409) from error
                if project.state != "paused":
                    project.last_learner_activity_at = self.now()  # changing a project's settings is learner activity
                self.save_project(project)
            return self.get_settings()

    def edited_patterns(self, learner: Learner, raw: list[dict]) -> list:
        from app.schemas import Pattern

        known = {p.id: p for p in learner.patterns}
        result = []
        for entry in raw:
            text = str(entry.get("text", "")).strip()
            if not text:
                continue  # an emptied pattern is removed
            old = known.get(entry.get("id"))
            result.append(Pattern(id=old.id if old else f"pat-{uuid4().hex[:8]}", text=text[:300],
                                  source=old.source if old else "learner", created_at=old.created_at if old else self.now()))
        return result

    # State for the dashboard

    def state(self, project_id: str | None = None) -> dict[str, Any]:
        with self.locked():
            self.run_due()  # due work fires when the learner visits
            learner = self.load_learner()
            clock = self.clock(learner)
            projects = sorted(self.all_projects(), key=lambda p: p.last_learner_activity_at, reverse=True)
            chosen = next((p for p in projects if p.id == project_id), projects[0] if projects else None)
            today = local_today(clock.now(), learner.settings.timezone)
            return {
                "mode": self.settings.mode.value,
                "scripted": self.settings.scripted,
                "scripted_label": SCRIPTED_LABEL if self.settings.scripted else None,
                "today": today.isoformat(),
                "simulated_date": today.isoformat() if learner.clock_offset_days else None,
                "offset_days": learner.clock_offset_days,
                "real_today": local_today(clock.real_now(), learner.settings.timezone).isoformat(),
                "budget": {"used": self.budget.used, "limit": self.budget.limit},
                "learner": {
                    "settings": learner.settings.model_dump(mode="json"),
                    "approval_rules": learner.approval_rules.model_dump(mode="json"),
                    "preset_label": rules.PRESET_LABELS.get(learner.approval_rules.preset or "", "Custom rules"),
                },
                "projects": [self.project_summary(p) for p in projects],
                "project": self.project_view(chosen, learner) if chosen else None,
                "intake_questions": {"questions": intake_graph.QUESTIONS, "focus": intake_graph.FOCUS_CHOICES,
                                     "preset": intake_graph.PRESET_CHOICES},
                "trace_seq": self.trace.last_seq,
            }

    def project_view(self, project: Project, learner: Learner | None = None) -> dict[str, Any]:
        plan = project.plans.get(project.active_plan_id) if project.active_plan_id else None
        view: dict[str, Any] = {
            "id": project.id, "title": project.title, "state": project.state, "tracking_on": project.tracking_on,
            "radar_on": project.radar_on, "radar_cadence": project.radar_cadence, "awaiting": project.awaiting,
            "session": project.session.model_dump(mode="json") if project.session else None,
            "notifications": [n.model_dump(mode="json") for n in notifications.unread(project)],
            "recent_notifications": [n.model_dump(mode="json") for n in notifications.recent(project)],
            "retry": (project.session.context.get("retry") if project.session else None),
            "plan": None, "proposals": [], "items": {},
            "intake": self.intake_form(project, learner or self.load_learner())
            if project.session and project.session.flow == "intake" else None,
        }
        if plan is None:
            return view
        current = versions.current(plan)
        view["plan"] = {
            "id": plan.id, "state": plan.state, "profile": plan.profile.model_dump(mode="json"),
            "version": current.number if current else None,
            "updated_at": current.created_at.isoformat() if current else None,
            "content": current.content.model_dump(mode="json") if current else None,
            "mastery_results": [r.model_dump(mode="json") for r in plan.mastery_results],
            "checkins": [c.model_dump(mode="json") for c in plan.checkins[-20:]],
            "parent_plan_id": plan.parent_plan_id,
            "intake": plan.intake.model_dump(mode="json") if plan.intake else None,
        }
        for proposal in versions.pending(plan):
            entry = proposal.model_dump(mode="json")
            entry["summary"] = ("A new plan" if proposal.draft is not None
                                else describe(proposal.change_set, self.titles(project), current.content if current else None))
            entry["before"] = current.content.model_dump(mode="json") if current else None
            try:
                entry["after"] = (proposal.draft if proposal.draft is not None else
                                  apply(current.content, proposal.change_set, versions.context(plan, "planner", self.today()))
                                  ).model_dump(mode="json")
            except (ChangeError, versions.VersionError, AttributeError) as error:
                entry["after"], entry["error"] = None, str(error)
            view["proposals"].append(entry)
        view["items"] = {
            item_id: item.model_dump(mode="json", include={"id", "kind", "title", "authors", "year", "url", "origin", "signals"})
            for item_id, item in project.source_cache.items()
        }
        return view


class TriggerRunner:
    """Runs due triggers for evaluate_due. Later milestones add check-ins, mastery, radar and endings."""

    def __init__(self, service: LearningService, projects: dict[str, Project]):
        self.service = service
        self.projects = projects
        self.touched: dict[str, Project] = {}

    def run_trigger(self, trigger: DueTrigger, now: datetime) -> None:
        project = self.projects[trigger.project_id]
        handler = getattr(self.service, f"trigger_{trigger.kind}", None)
        if handler is None:
            return
        self.service.trace.record("trigger", project_id=project.id, trigger=trigger.kind, session_id=trigger.session_id,
                                  module_id=trigger.module_id)
        try:
            handler(project, trigger)
        except BudgetExhausted:
            self.service.say(project, "planner", ALLOWANCE_MESSAGE, "notice")
        except AgentFailure as error:
            self.service.trace.record("run_failed", project_id=project.id, purpose=f"trigger.{trigger.kind}", error=str(error))
        self.touched[project.id] = project


def prune_cache(project: Project) -> None:
    """Keep the source cache to items a plan cites (plus pending proposals), so the record fits."""
    keep: set[str] = set()
    for plan in project.plans.values():
        for version in plan.versions:
            keep |= {r.item_id for m in version.content.modules for r in m.resources}
        for proposal in plan.proposals:
            if proposal.draft is not None and proposal.status == "pending":
                keep |= {r.item_id for m in proposal.draft.modules for r in m.resources}
            for op in proposal.change_set:
                keep |= {getattr(op, "item_id", None), getattr(op, "new_item_id", None)} - {None}
    if not keep and not any(p.versions or p.proposals for p in project.plans.values()):
        return  # nothing planned yet: keep what research found
    project.source_cache = {k: v for k, v in project.source_cache.items() if k in keep}


def _title(message: str) -> str:
    text = message.strip().rstrip(".!?")
    for prefix in ("i want to learn about ", "i want to learn ", "i'd like to learn ", "teach me about ", "teach me "):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
            break
    return (text[:1].upper() + text[1:])[:80] or "New project"


def build_summary(result: dict[str, Any]) -> str:
    """The ready message's last line: the sources the build considered and the review rounds it went through.

    The learner hears one voice, so the line says "checked", never naming the reviewer (the trace does). Validation
    fixes are left out: they are slips the code caught before the learner saw anything. A review that failed and
    was skipped is not a round, so a plan nobody checked never claims one."""
    sources = len(result.get("source_ids") or [])
    rounds = len(result.get("review_log") or [])
    parts = []
    if sources:
        parts.append(f"built from {sources} source{'' if sources == 1 else 's'}")
    if rounds:
        parts.append(f"checked in {rounds} round{'' if rounds == 1 else 's'}")
    text = " · ".join(parts)
    return text[:1].upper() + text[1:]


def _learner_keep(plan: Plan) -> list[dict]:
    keep = []
    for version in plan.versions[-1:]:
        for module in version.content.modules:
            for ref in module.resources:
                if ref.origin == "learner":
                    keep.append({"module": module.title, "item_id": ref.item_id})
            if module.known:
                keep.append({"module": module.title, "known": True})
    return keep
