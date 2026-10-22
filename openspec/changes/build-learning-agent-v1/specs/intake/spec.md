## ADDED Requirements

### Requirement: Scope gate
The intake's first planner turn SHALL return a `ScopeDecision`. Out of scope, the intake SHALL end with a decline message saying the topic is outside what the agent covers for now and suggesting the learner research it on their own, with no alternative plan.

#### Scenario: Government topic declined
- **WHEN** the learner asks to learn about the government of Iran
- **THEN** the intake ends with the decline message and no plan build starts

#### Scenario: Current affairs declined
- **WHEN** the learner asks to learn about today's global economy
- **THEN** it is declined the same way

#### Scenario: Broad history accepted
- **WHEN** the learner asks to learn the history of Europe
- **THEN** the intake continues

### Requirement: Intake form
In scope, the intake SHALL show a form with every interview question at once (`IntakeAnswers`): topic, interests, goal, focus, prior knowledge, weeks, days, session length, start date, approval preset and notes. Code SHALL validate the form before any model call. The planner SHALL read the answers in one call (`IntakeReading`) and judge topic title, breadth, subtopics, level, prior knowledge and goal; focus, schedule and approval rules SHALL come from the form as given. The answers SHALL be kept on the plan and prefill the learner's next form. The plan build then starts.

#### Scenario: Scripted intake
- **WHEN** a scripted intake form for Reinforcement Learning, research focus, 6 weeks, is sent
- **THEN** a valid profile is produced in one planner call, the approval rules are set and the plan build starts

#### Scenario: Broad topic narrowed
- **WHEN** the learner asks for neuroscience and names computational neuroscience under their interests
- **THEN** the profile records `breadth: broad` with that subtopic

#### Scenario: Reading fails
- **WHEN** the planner's reading is invalid twice
- **THEN** the answers are kept and Retry reads them again

### Requirement: Derived plan intake
For a derived plan, the form SHALL open prefilled with the parent's answers and the new focus, and the planner SHALL read it with the parent profile.

#### Scenario: Prefilled form
- **WHEN** a derived plan starts
- **THEN** the form carries over the parent's goal, schedule and rules, and the learner changes only what's different
