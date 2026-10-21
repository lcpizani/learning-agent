"""Learner approval rules, checked by code, never by the model.

A change set applies automatically only if every operation in it matches a
rule; otherwise it becomes a pending proposal.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.domain.changes import ChangeError
from app.schemas import AddResource, ApprovalRules, CustomRule, MoveSession, Operation, PlanContent

ALL_OPERATIONS = (
    "move_session", "add_resource", "remove_resource", "swap_resource", "mark_known",
    "extend_module", "add_module", "remove_module", "extend_plan", "restore_version",
)
PRESET_RULES: dict[str, list[CustomRule]] = {
    "ask_everything": [],
    "small_stuff": [
        CustomRule(name="small_stuff", operation="move_session", max_days=1),
        CustomRule(name="small_stuff", operation="add_resource", role="optional"),
    ],
    "hands_off": [
        CustomRule(name="hands_off", operation=op)
        for op in ALL_OPERATIONS
        if op not in ("remove_module", "extend_plan")
    ],
}
PRESET_LABELS = {
    "ask_everything": "Ask me everything",
    "small_stuff": "Small stuff is fine",
    "hands_off": "Hands-off",
}


@dataclass
class RuleDecision:
    auto: bool
    rule: str | None = None
    unmatched: list[str] = field(default_factory=list)

    @property
    def approval(self) -> str | None:
        return f"rule:{self.rule}" if self.auto else None


def active_rules(rules: ApprovalRules) -> list[CustomRule]:
    return [*PRESET_RULES.get(rules.preset or "", []), *rules.custom]


def _session_date(content: PlanContent, session_id: str):
    for module in content.modules:
        for session in module.sessions:
            if session.id == session_id:
                return session.date
    raise ChangeError(f"Session {session_id} does not exist.")


def matches(op: Operation, rule: CustomRule, content: PlanContent) -> bool:
    if op.op != rule.operation:
        return False
    if rule.max_days is not None and isinstance(op, MoveSession):
        if abs((op.new_date - _session_date(content, op.session_id)).days) > rule.max_days:
            return False
    if rule.role is not None and isinstance(op, AddResource) and op.role != rule.role:
        return False
    return True


def decide(ops: list[Operation], rules: ApprovalRules, content: PlanContent) -> RuleDecision:
    """content is the plan before the change, so distances are measured from the current dates."""
    names: list[str] = []
    unmatched: list[str] = []
    candidates = active_rules(rules)
    for op in ops:
        rule = next((r for r in candidates if matches(op, r, content)), None)
        if rule is None:
            unmatched.append(op.op)
        elif rule.name not in names:
            names.append(rule.name)
    if unmatched or not ops:
        return RuleDecision(auto=False, unmatched=unmatched)
    return RuleDecision(auto=True, rule="+".join(names))
