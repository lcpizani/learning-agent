## ADDED Requirements

### Requirement: Journal at session end
When a chat session ends (End session button or 30 minutes idle), the `journal` graph SHALL write a `JournalEntry` (date, discussed, hard points, pace) to the project.

#### Scenario: End session writes an entry
- **WHEN** the learner presses End session after chatting
- **THEN** a journal entry exists and appears in What we've covered

### Requirement: Chat context
At the start of each chat, the planner SHALL receive the current plan, the profile, the upcoming sessions and the last 3 journal entries.

#### Scenario: Last three entries
- **WHEN** a chat starts with 5 journal entries
- **THEN** only the 3 most recent are in the planner's context

### Requirement: Learner patterns
After each journal write, a `PatternUpdate` from recent dismissals and check-ins SHALL add or update learner patterns automatically. Patterns SHALL appear in Settings, where the learner can edit or delete them.

#### Scenario: Pattern edited
- **WHEN** the learner edits a pattern in Settings
- **THEN** the edited text is saved on the learner record
