## ADDED Requirements

### Requirement: Research then draft
The plan build SHALL research in two batches: the planner names searches (`SourceRequests`, at most 10, at most 4 video searches), code runs them and gives the planner a compact source list; one more batch names reads or one broader search, with at most 16 tool calls in all. Later planner calls SHALL see the source list, never the raw tool output. The planner then drafts a `DraftPlan` citing only `item_id`s from the source cache.

#### Scenario: Tool call cap
- **WHEN** the planner names more requests than the limits allow
- **THEN** the extra requests are dropped, the trace records it, and the graph moves on to draft

#### Scenario: Retry resumes
- **WHEN** a build stops at a model step, for example on a gateway timeout, and the learner presses Retry
- **THEN** the build resumes at that step without repeating the searches or the draft

### Requirement: Validation with one corrective request
Code SHALL validate the draft; on failure the planner SHALL get one corrective request quoting the errors; if that also fails, the run SHALL fail honestly and keep prior work.

#### Scenario: Cited book no tool returned
- **WHEN** the scripted planner cites a book no tool returned, then fixes it
- **THEN** the first draft is rejected, the corrective request quotes the error, and the fixed draft goes to review

### Requirement: Independent review loop
The reviewer SHALL receive the profile, the draft and the cited items' metadata, never the planner's messages or rationale, may call its read tools, and returns a `ReviewResult`. On `revise`, the planner SHALL answer every issue in a `PlannerRevision` and return only the modules it changed, added or removed; code merges the patch into the draft. After at most 2 review rounds, the latest plan goes forward with each open concern's recorded response.

#### Scenario: Zero, one and two rounds
- **WHEN** scripted runs have the reviewer pass at once, revise once, and revise twice
- **THEN** each produces a proposal, with 1, 2 and 2 review rounds in the log, and the trace shows each round

#### Scenario: Reviewer isolation
- **WHEN** the reviewer node is called
- **THEN** its messages contain none of the planner's messages

#### Scenario: Retracted paper flagged
- **WHEN** the planner proposes a retracted paper
- **THEN** validation or the reviewer flags it and the planner replaces it

### Requirement: Finalize as a proposal
Finalize SHALL schedule sessions, store the review log, and create a pending proposal with trigger `intake`. A rejection SHALL ask why in the chat and run the graph again with the reason.

#### Scenario: Learner rejects first plan
- **WHEN** the learner rejects the first plan with a reason
- **THEN** a new plan build runs with that reason and a new proposal is created

### Requirement: Degraded sources
When a source is down, the plan SHALL be built from the others and the learner told which was missing. A niche topic SHALL broaden the search once, then tell the learner the plan is thin.

#### Scenario: One source down
- **WHEN** Open Library is down in fixture mode
- **THEN** the proposal is built from OpenAlex and Wikipedia and the reply names Open Library as missing
