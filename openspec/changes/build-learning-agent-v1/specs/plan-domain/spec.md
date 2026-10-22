## ADDED Requirements

### Requirement: Record schemas
`app/schemas.py` SHALL define as Pydantic v2 models every entity in the Build plan's data model (Learner, Project, Plan, Profile, PlanVersion, Module, ResourceRef, Session, Proposal, SourceItem, CheckIn, MasteryCheckSpec, MasteryResult, ReviewRound, JournalEntry, Notification, IntakeAnswers) and every structured output (ScopeDecision, IntakeReading, DraftPlan, ReviewResult, PlannerRevision, CheckInQuestion, CheckInResult, MasteryScript, MasteryTurn, MasteryGrade, RadarTriage, ChatTurn, JournalWrite, PatternUpdate, EndingTurn). The Learner record SHALL also persist the clock's day offset.

#### Scenario: Round trip
- **WHEN** a project record is serialized to JSON and loaded back
- **THEN** it equals the original

### Requirement: Change operations
`apply(content, change_set)` SHALL be a pure function supporting `move_session`, `add_resource`, `remove_resource`, `swap_resource`, `mark_known`, `extend_module`, `add_module`, `remove_module`, `extend_plan` and `restore_version`; an invalid operation SHALL reject the whole change set. `extend_module`, `add_module`, `remove_module`, `extend_plan` and `restore_version` are structural.

#### Scenario: Invalid operation rejects all
- **WHEN** a change set moves a valid session and also moves a session that does not exist
- **THEN** the whole change set is rejected and the content is unchanged

#### Scenario: Learner items protected
- **WHEN** a planner change set removes a resource whose origin is `learner`
- **THEN** it is rejected

### Requirement: Validation
Validation SHALL check that every agent item exists in the source cache, no paper is retracted, prerequisites are acyclic, the weekly load fits `weekly_hours`, and sessions land on `session_days` from `start_date` within `timeframe_weeks`. Learner-origin items SHALL skip the source check.

#### Scenario: Uncached citation
- **WHEN** a draft cites an `item_id` that no tool returned
- **THEN** validation fails naming that item

### Requirement: Versions and restore
Accepting, editing, auto-applying, learner edits and restores SHALL each create a new `PlanVersion` with its trigger and approval; past versions SHALL never change. Dismissal SHALL require a reason and create no version. Restore SHALL create a new version whose content equals the chosen version.

#### Scenario: Restore keeps history
- **WHEN** the learner restores version 2 of a plan at version 5
- **THEN** version 6 exists with version 2's content and approval `restore`, and versions 1 to 5 are unchanged

### Requirement: Approval rules
A change set SHALL apply automatically only if every operation matches a rule; otherwise it SHALL become a pending proposal. Presets: `ask_everything` (none), `small_stuff` (`move_session` by 1 day or less, `add_resource` with role `optional`), `hands_off` (every operation except `remove_module` and `extend_plan`). Custom rules are `{name, operation, max_days?, role?}`. Auto-applied changes SHALL record `rule:<name>` and create a notification.

#### Scenario: Small stuff
- **WHEN** the preset is `small_stuff` and a change set moves one session by 1 day
- **THEN** it is auto-applied with approval `rule:small_stuff` and a notification is created

#### Scenario: Mixed change set
- **WHEN** the preset is `small_stuff` and a change set moves a session by 1 day and adds a core resource
- **THEN** the whole change set becomes a pending proposal

### Requirement: Clock
The app SHALL read time only through a clock with a day offset. `evaluate_due(now)` SHALL find and run due check-ins, mastery checks, plan-end prompts, radar sweeps and silence. Advancing the clock SHALL add one day to the persisted offset and call `evaluate_due`.

#### Scenario: Next day finds a check-in
- **WHEN** a session is dated today and the clock advances one day
- **THEN** `evaluate_due` reports a check-in due for that session

### Requirement: Budget
One counter of model requests per visit, shared by planner and reviewer, SHALL be capped by `MAX_MODEL_REQUESTS_PER_VISIT` (default 60). When it runs out, progress so far SHALL be saved and the learner told.

#### Scenario: Budget exhausted
- **WHEN** the counter reaches its cap during a plan build
- **THEN** the run stops, the work so far is saved and the reply says the allowance ran out

### Requirement: Notifications
Auto-applied changes, new proposals, check-in questions, radar additions and the goodbye message SHALL create notifications that stay unread until marked read.

#### Scenario: Mark read
- **WHEN** notifications are marked read
- **THEN** they no longer appear in the unread list
