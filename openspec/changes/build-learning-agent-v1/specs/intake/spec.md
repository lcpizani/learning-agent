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

### Requirement: One question per turn
In scope, the planner SHALL ask one question per turn (`IntakeTurn`), pausing with `interrupt()` for each answer and resuming with `Command(resume=...)` on the chat session's thread, until code finds every required profile field. It ends with a `Profile` and proposed approval rules, then starts the plan build.

#### Scenario: Scripted intake
- **WHEN** a scripted intake for Reinforcement Learning, research focus, 6 weeks, completes
- **THEN** a valid profile and proposed rules are produced and the plan build starts

#### Scenario: Broad topic narrowed
- **WHEN** the learner asks for neuroscience
- **THEN** the intake asks which part before the profile is complete, recording `breadth` and subtopics

### Requirement: Derived plan intake
For a derived plan, the intake SHALL ask only what changed.

#### Scenario: Short intake
- **WHEN** a derived plan starts
- **THEN** the intake reuses the parent profile and asks only about changes
