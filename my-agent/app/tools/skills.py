"""read_skill: role, focus and scope instructions from skills/<name>.md, names limited to an enum."""

from __future__ import annotations

from typing import Literal, get_args

from app.config import APP_ROOT

SKILLS_DIR = APP_ROOT / "skills"
SkillName = Literal[
    "planner-core", "planner-intake", "planner-research", "planner-checkin", "planner-radar", "planner-journal",
    "reviewer-plan", "reviewer-examiner",
    "focus-curiosity", "focus-research", "focus-industry", "focus-conversation",
    "scope",
]
SKILL_NAMES: tuple[str, ...] = get_args(SkillName)


class UnknownSkill(ValueError):
    pass


def read_skill(name: str) -> str:
    if name not in SKILL_NAMES:
        raise UnknownSkill(f"Unknown skill {name!r}. Choose one of: {', '.join(SKILL_NAMES)}.")
    return (SKILLS_DIR / f"{name}.md").read_text()
