## ADDED Requirements

### Requirement: Day-after check-in
While tracking is on, the day after each scheduled session the `checkin` graph SHALL post a `CheckInQuestion` to chat and notifications, wait for the answer, and return a `CheckInResult` with a session status update and an optional change set.

#### Scenario: Next day posts a check-in
- **WHEN** the learner presses Next day after a session date
- **THEN** a check-in question appears in chat and in While you were away

### Requirement: Misses become changes per the rules
A missed session SHALL produce a change set that goes through validation and the approval rules: auto-applied when a rule covers it, otherwise a pending proposal. Before moving a session that already moved, the planner may call `read_plan_history`. Two misses in a row SHALL make the planner ask why before proposing.

#### Scenario: Miss auto-applied
- **WHEN** the preset is `small_stuff` and a missed session is moved by 1 day
- **THEN** the change is auto-applied with a notification

#### Scenario: Miss then dismissed proposal
- **WHEN** the preset is `ask_everything`, the learner misses a session and dismisses the proposal with "already done"
- **THEN** no version is created and the dismissal reason is recorded

#### Scenario: Two misses
- **WHEN** a second session in a row is missed
- **THEN** the planner asks why and proposes nothing in that turn

### Requirement: While you were away panel
The panel SHALL show auto-applied changes, pending proposals and the latest check-in question until read.

#### Scenario: Panel contents
- **WHEN** an auto-applied change and a pending proposal exist
- **THEN** both appear in the panel
