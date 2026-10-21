## ADDED Requirements

### Requirement: Radar sweep
While radar is on, at the learner's cadence (weekly or monthly) or on the What's new button, code SHALL search each module's topic since `last_radar_at` with a small page size, skip items in the radar log, and the planner SHALL return a `RadarTriage` of at most 3 additions, which the reviewer checks for quality. Additions become `add_resource` change sets. The radar never surfaces news.

#### Scenario: Radar dedupe
- **WHEN** a sweep returns an item already in the radar log
- **THEN** it is not offered again

### Requirement: Silence
When `now - last_learner_activity_at` reaches 14 days on an `active` project, the app SHALL post one goodbye notification and message and move the project to `paused`. Silence SHALL never pause a `radar_only` project.

#### Scenario: Two weeks of silence, then a return
- **WHEN** the clock advances 14 days with no activity, then the learner acts
- **THEN** the project is paused after a goodbye, then returns to `active` with a `catch_up` change set moving every future session forward from today

### Requirement: Endings
The I feel confident button (suggested by the planner after all mastery checks pass) SHALL ask about updates: yes moves to `radar_only`, no moves to `archived`. Turning updates off in `radar_only` moves to `archived`. Giving up archives. Restart reactivates with a catch-up re-plan. When the last session passes without confidence, `EndingTurn` SHALL offer extend (an `extend_plan` change set, reviewed) or derive. Tracking off stops check-ins and mastery triggers; radar off stops sweeps.

#### Scenario: Every Duration transition
- **WHEN** each transition in the Duration diagram is exercised
- **THEN** the project reaches the expected state and nothing is deleted

### Requirement: Derived plans and multiple projects
Derive SHALL create a plan with `parent_plan_id`, copy completed modules as `known`, keep mastery results, patterns and rules, run the short intake, then archive the parent, so one plan stays active per project. A learner SHALL be able to hold multiple projects.

#### Scenario: Derived plan inherits progress
- **WHEN** a learner derives a plan after completing 2 modules
- **THEN** the new plan marks those modules known, keeps mastery results and rules, and the parent plan is archived
