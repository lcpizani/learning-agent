"""Record entities and structured outputs (Build plan, Data model and Structured outputs).

Records are stored as JSON through the storage adapter. Past plan versions are
never mutated; every change produces a new version.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# Vocabularies

Focus = Literal["curiosity", "research", "industry", "conversation"]
Level = Literal["beginner", "intermediate", "advanced"]
Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
ProjectState = Literal["active", "paused", "radar_only", "archived"]
PlanState = Literal["draft", "active", "archived"]
Trigger = Literal["intake", "checkin", "radar", "mastery", "learner", "revert", "extension", "catch_up"]
SessionStatus = Literal["scheduled", "done", "missed", "moved", "skipped"]
ProposalStatus = Literal["pending", "accepted", "edited", "dismissed", "auto_applied"]
Origin = Literal["agent", "learner"]
Role = Literal["core", "optional"]
ItemKind = Literal["paper", "book", "article", "video"]
NotificationType = Literal["auto_applied", "proposal", "checkin", "radar", "goodbye"]
Preset = Literal["ask_everything", "small_stuff", "hands_off"]
OperationName = Literal[
    "move_session", "add_resource", "remove_resource", "swap_resource", "mark_known",
    "extend_module", "add_module", "remove_module", "extend_plan", "restore_version",
]
WEEKDAYS: tuple[Weekday, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


# Plan content


class ResourceRef(Model):
    item_id: str
    origin: Origin = "agent"
    role: Role = "core"
    note: str = ""


class Session(Model):
    id: str
    date: date
    minutes: int = Field(gt=0)
    resource_ids: list[str] = []
    status: SessionStatus = "scheduled"
    moved_from: list[date] = []


class MasteryCheckSpec(Model):
    module_id: str
    situation: str
    persona: str
    points_to_probe: list[str]
    pass_criteria: str
    max_turns: int = Field(default=4, ge=1, le=10)


class Module(Model):
    id: str
    title: str
    goal: str
    order: int
    prerequisites: list[str] = []
    known: bool = False
    resources: list[ResourceRef] = []
    sessions: list[Session] = []
    mastery_check: MasteryCheckSpec | None = None
    rationale: str = ""


class PlanContent(Model):
    modules: list[Module] = []
    timeframe_weeks: int = Field(default=1, ge=1)


# Change operations (the fixed vocabulary for every plan change)


class LearnerItem(Model):
    title: str
    authors: list[str] = []
    url: str = ""
    kind: ItemKind = "book"

    @field_validator("url")
    @classmethod
    def web_link(cls, value: str) -> str:
        value = value.strip()
        if value and not value.lower().startswith(("http://", "https://")):
            raise ValueError("a link must start with http:// or https://")
        return value


class MoveSession(Model):
    op: Literal["move_session"] = "move_session"
    session_id: str
    new_date: date


class AddResource(Model):
    op: Literal["add_resource"] = "add_resource"
    module_id: str
    item_id: str
    role: Role = "optional"
    note: str = ""
    item: LearnerItem | None = Field(default=None, description="Only for learner-added items")


class RemoveResource(Model):
    op: Literal["remove_resource"] = "remove_resource"
    module_id: str
    item_id: str


class SwapResource(Model):
    op: Literal["swap_resource"] = "swap_resource"
    module_id: str
    old_item_id: str
    new_item_id: str


class MarkKnown(Model):
    op: Literal["mark_known"] = "mark_known"
    module_id: str


class ExtendModule(Model):
    op: Literal["extend_module"] = "extend_module"
    module_id: str
    sessions: int = Field(ge=1, le=10)


class NewModule(Model):
    id: str
    title: str
    goal: str
    prerequisites: list[str] = []
    resources: list[ResourceRef] = []
    session_count: int = Field(default=1, ge=1, le=20)
    session_minutes: int | None = None


class AddModule(Model):
    op: Literal["add_module"] = "add_module"
    module: NewModule
    after_module_id: str | None = Field(default=None, description="Place it after this module; its sessions go in free days")
    before_module_id: str | None = Field(default=None, description=(
        "Place it before this module: its sessions take the earliest days from tomorrow and the later modules' "
        "upcoming sessions move back in order. Add extend_plan first when the timeframe has no room left."))


class RemoveModule(Model):
    op: Literal["remove_module"] = "remove_module"
    module_id: str


class ExtendPlan(Model):
    op: Literal["extend_plan"] = "extend_plan"
    weeks: int = Field(ge=1, le=26)


class RestoreVersion(Model):
    op: Literal["restore_version"] = "restore_version"
    version: int = Field(ge=1)


Operation = Annotated[
    Union[
        MoveSession, AddResource, RemoveResource, SwapResource, MarkKnown,
        ExtendModule, AddModule, RemoveModule, ExtendPlan, RestoreVersion,
    ],
    Field(discriminator="op"),
]
STRUCTURAL_OPERATIONS = {"extend_module", "add_module", "remove_module", "extend_plan", "restore_version"}


class ChangeSet(Model):
    ops: list[Operation] = Field(min_length=1)


# Sources


class SourceItem(Model):
    id: str
    kind: ItemKind
    title: str
    authors: list[str] = []
    year: int | None = None
    url: str = ""
    summary: str = ""
    signals: dict[str, object] = {}
    origin: Origin = "agent"
    fetched_at: datetime | None = None


# Learner


class CustomRule(Model):
    name: str
    operation: OperationName
    max_days: int | None = Field(default=None, ge=0)
    role: Role | None = None


class ApprovalRules(Model):
    preset: Preset | None = "ask_everything"
    custom: list[CustomRule] = []


class Pattern(Model):
    id: str
    text: str
    source: str = "journal"
    created_at: datetime


class LearnerSettings(Model):
    timezone: str = "UTC"
    checkin_hour: int = Field(default=9, ge=0, le=23)
    study_time: str = Field(default="18:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")  # for the calendar file


class ProjectIndexEntry(Model):
    id: str
    title: str
    state: ProjectState
    updated_at: datetime


class Learner(Model):
    approval_rules: ApprovalRules = ApprovalRules()
    patterns: list[Pattern] = []
    settings: LearnerSettings = LearnerSettings()
    projects: list[ProjectIndexEntry] = []
    clock_offset_days: int = 0
    intake_defaults: IntakeAnswers | None = None  # the last form, to prefill the next one


# Plan


class Profile(Model):
    topic: str
    breadth: Literal["broad", "specific"] = "specific"
    subtopics: list[str] = []
    focus: Focus
    level: Level
    prior_knowledge: str = ""
    goal: str
    weekly_hours: float = Field(gt=0, le=40)
    timeframe_weeks: int = Field(ge=1, le=52)
    start_date: date
    session_days: list[Weekday] = Field(min_length=1)
    session_minutes: int = Field(ge=10, le=480)


class IntakeAnswers(Model):
    """The intake form as the learner filled it in. Kept on the plan, and as the defaults for the next form."""
    topic: str = Field(min_length=1, max_length=300)
    interests: str = Field(default="", max_length=2000)
    goal: str = Field(min_length=1, max_length=2000)
    focus: Focus
    prior_knowledge: str = Field(default="", max_length=2000)
    timeframe_weeks: int = Field(ge=1, le=52)
    session_days: list[Weekday] = Field(min_length=1)
    session_minutes: int = Field(ge=10, le=480)
    start_date: date
    preset: Preset
    notes: str = Field(default="", max_length=2000)

    @property
    def weekly_hours(self) -> float:
        return round(len(set(self.session_days)) * self.session_minutes / 60, 2)


class PlanVersion(Model):
    number: int
    content: PlanContent
    created_at: datetime
    trigger: Trigger
    approval: str  # accepted, edited, rule:<name>, learner_edit, restore
    summary: str
    reason: str = ""
    change_set: list[Operation] | None = None


class Proposal(Model):
    id: str
    created_at: datetime
    trigger: Trigger
    change_set: list[Operation] = []
    draft: PlanContent | None = None  # the first plan (and rebuilds) propose whole content
    base_version: int | None = None
    reason: str
    status: ProposalStatus = "pending"
    dismissal_reason: str | None = None
    resulting_version: int | None = None
    reviewed: bool = False


class CheckIn(Model):
    id: str
    session_id: str
    asked_at: datetime
    question: str = ""
    answer: str | None = None
    outcome: Literal["done", "partial", "not_done"] | None = None
    proposal_id: str | None = None


class MasteryResult(Model):
    module_id: str
    verdict: Literal["pass", "fail"]
    feedback: str
    graded_at: datetime


class Issue(Model):
    id: str
    severity: Literal["low", "medium", "high"]
    target: str
    text: str


class IssueResponse(Model):
    issue_id: str
    action: Literal["fixed", "kept"]
    reason: str


class ReviewRound(Model):
    round: int
    verdict: Literal["pass", "revise"]
    issues: list[Issue] = []
    planner_responses: list[IssueResponse] = []


class Plan(Model):
    id: str
    project_id: str
    parent_plan_id: str | None = None
    state: PlanState = "draft"
    profile: Profile
    intake: IntakeAnswers | None = None  # the form answers this plan was built from
    versions: list[PlanVersion] = []
    proposals: list[Proposal] = []
    checkins: list[CheckIn] = []
    mastery_results: list[MasteryResult] = []
    review_log: list[ReviewRound] = []
    ending_prompted: bool = False


# Project


class JournalEntry(Model):
    date: date
    discussed: str
    hard_points: str = ""
    pace: str = ""
    written_at: datetime


class Notification(Model):
    id: str
    type: NotificationType
    text: str
    created_at: datetime
    read: bool = False


class ChatMessage(Model):
    role: Literal["learner", "planner", "system"]
    text: str
    at: datetime
    kind: str = "chat"  # chat, intake, checkin, mastery, ending, notice


class ChatSession(Model):
    id: str
    flow: Literal["intake", "chat", "checkin", "mastery", "ending", "rebuild"] = "chat"
    started_at: datetime
    last_message_at: datetime
    messages: list[ChatMessage] = []
    context: dict[str, str] = {}  # flow arguments such as session_id or module_id


class Project(Model):
    id: str
    title: str
    state: ProjectState = "active"
    tracking_on: bool = True
    radar_on: bool = True
    radar_cadence: Literal["weekly", "monthly"] = "weekly"
    last_radar_at: datetime | None = None
    last_learner_activity_at: datetime
    plan_ids: list[str] = []
    active_plan_id: str | None = None
    plans: dict[str, Plan] = {}
    journal: list[JournalEntry] = []
    source_cache: dict[str, SourceItem] = {}
    radar_log: list[str] = []
    notifications: list[Notification] = []
    session: ChatSession | None = None
    paused_toggles: dict[str, bool] | None = None
    awaiting: Literal["updates_choice", "ending_choice"] | None = None
    renamed: bool = False  # the learner chose the title; plan builds keep it
    created_at: datetime


# Structured outputs


class ScopeDecision(Model):
    in_scope: bool
    reason: str
    message: str = Field(description="The decline text when out of scope; empty when in scope")


class ProposedRules(Model):
    preset: Preset | None = None
    custom: list[CustomRule] = []


class IntakeReading(Model):
    """The planner's reading of the intake form. Schedule, focus and rules come from the form itself."""
    topic: str = Field(description="A short title for what they will learn, such as 'History of European football'")
    breadth: Literal["broad", "specific"] = Field(description="broad when the topic is a whole field")
    subtopics: list[str] = Field(default=[], description=(
        "For a broad topic: the parts the plan covers, from their interests, or a sensible overview when they named none"))
    level: Level = Field(description="Judged from what they already know, not only from how they describe themselves")
    prior_knowledge: str = Field(description="One sentence on what they already know")
    goal: str = Field(description="One sentence: what they want to be able to do at the end")
    reply: str = Field(description=(
        "To the learner: a short summary of how you read their answers, any assumption you made, "
        "and that you are now researching their plan"))


class DraftResource(Model):
    item_id: str
    role: Role = "core"
    note: str = ""


class DraftModule(Model):
    id: str = Field(description="Short id such as m1")
    title: str
    goal: str
    prerequisites: list[str] = Field(default=[], description="Ids of modules that must come first")
    known: bool = False
    resources: list[DraftResource] = []
    session_count: int = Field(ge=0, le=20)
    session_minutes: int = Field(ge=10, le=480)
    rationale: str = Field(default="", description="One short sentence")


class DraftPlan(Model):
    modules: list[DraftModule] = Field(min_length=1)
    notes: str = Field(default="", description="Anything the learner should know, such as a missing source")


class ReviewResult(Model):
    verdict: Literal["pass", "revise"]
    issues: list[Issue] = Field(default=[], description="Every problem to fix; required when the verdict is revise")


SourceTool = Literal["search_papers", "search_books", "search_wikipedia", "search_videos",
                     "read_paper", "read_book", "read_wikipedia", "read_video"]


class SourceRequest(Model):
    tool: SourceTool
    args: dict[str, Any] = Field(description="The tool's arguments, such as {\"query\": \"...\"} or {\"item_id\": \"...\"}")


class SourceRequests(Model):
    """One batch of searches and reads; the application runs them all and returns the sources found."""
    requests: list[SourceRequest] = Field(default=[], description="Empty when you have enough")


class PlannerRevision(Model):
    """A patch to the current draft: only what changed. The application merges it into the draft."""
    responses: list[IssueResponse]
    changed_modules: list[DraftModule] = Field(default=[], description=(
        "Only the modules you changed or added, each complete with its id. Leave out every module you did not change."))
    removed_modules: list[str] = Field(default=[], description="Ids of modules you removed")
    module_order: list[str] = Field(default=[], description="Only when the order changed: every module id, in the new order")
    notes: str | None = Field(default=None, description="New notes for the learner; leave out to keep the current notes")


class CheckInQuestion(Model):
    message: str


class CheckInResult(Model):
    outcome: Literal["done", "partial", "not_done"]
    needs_change: bool = False
    change_set: list[Operation] = []
    reason: str = ""
    reply: str
    plan_change_request: str = Field(default="", description=(
        "Only when the learner explicitly asks to change their plan in a way this turn does not already cover: "
        "their request, in their own words. The application hands it to the plan chat, which proposes it."))


class MasteryScript(MasteryCheckSpec):
    pass


class MasteryTurn(Model):
    reply: str
    done: bool = False
    plan_change_request: str = Field(default="", description=(
        "Only when the learner explicitly asks to change their plan in a way this turn does not already cover: "
        "their request, in their own words. The application hands it to the plan chat, which proposes it."))


class MasteryGrade(Model):
    verdict: Literal["pass", "fail"]
    feedback: str
    missed_points: list[str] = []


class RadarAddition(Model):
    item_id: str
    module_id: str
    why: str


class RadarTriage(Model):
    additions: list[RadarAddition] = Field(default=[], max_length=3)


class ChatTurn(Model):
    reply: str = Field(description="Your message to the learner. Never say a change is already made; the application posts the result.")
    learner_asked_for_change: bool = Field(default=False, description=(
        "True when the learner's latest message explicitly asks you to change the plan (add, remove, move, extend, "
        "replace or restructure something). Then the change goes in change_set, or rebuild, in this same turn."))
    waiting_for_answer: bool = Field(default=False, description=(
        "True only when you cannot write the requested change without one answer from the learner; ask exactly that "
        "question in reply. Otherwise propose your best reading: the learner can still edit or dismiss it."))
    change_set: list[Operation] = Field(default=[], description=(
        "Edits to the accepted plan, proposed for approval. Any change to an accepted plan, even a new structure, is "
        "written here as operations. Required in the same turn whenever the learner asks for a change or your reply "
        "says you are proposing one; the application only acts on what is here."))
    reason: str = ""
    replaces_proposal_id: str = Field(default="", description=(
        "To change a pending proposal: its id. Put the full corrected change in change_set; the application "
        "dismisses the old proposal once the new one is in."))
    rebuild: str = Field(default="", description=(
        "Only for a plan the learner has NOT accepted yet: what they want, in their words. The application rebuilds "
        "the whole plan and proposes it. Leave empty otherwise."))


class JournalWrite(Model):
    discussed: str
    hard_points: str = ""
    pace: str = ""


class PatternEdit(Model):
    id: str
    text: str


class PatternUpdate(Model):
    add: list[str] = []
    update: list[PatternEdit] = []


class EndingTurn(Model):
    reply: str
