"""The topic scope gate. Judgment lives in the planner's and reviewer's skills
(skills/scope.md) and in the test cases, never in a keyword list here."""

from __future__ import annotations

from app.schemas import ScopeDecision

DECLINE = (
    "That topic is outside what I cover for now, so I can't build a plan for it. "
    "I'd suggest researching it on your own."
)


def decline_message(decision: ScopeDecision) -> str:
    """The text shown when a topic is out of scope. It never offers an alternative plan."""
    return decision.message.strip() or DECLINE
