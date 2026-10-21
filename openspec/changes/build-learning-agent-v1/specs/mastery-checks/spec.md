## ADDED Requirements

### Requirement: Scripted check at module end
When a module's last session passes and tracking is on, the reviewer SHALL write a `MasteryScript` (situation, persona, points to probe, pass criteria, max turns) matching the plan's focus; the planner SHALL deliver it turn by turn in chat (`MasteryTurn`, interrupts, `max_turns`); the reviewer SHALL grade the transcript (`MasteryGrade`).

#### Scenario: Module end triggers a check
- **WHEN** Next day passes a module's last session
- **THEN** the planner opens the mastery check in chat in one voice, with no mention of the reviewer

### Requirement: Pass and fail outcomes
A pass SHALL record a `MasteryResult`. A fail SHALL record it and produce an `extend_module` change set, which as a structural change goes through review and the rules, and becomes a revisit proposal.

#### Scenario: Fail to revisit
- **WHEN** the scripted grade is a fail
- **THEN** a `MasteryResult` with verdict `fail` is saved and a pending revisit proposal exists
