## ADDED Requirements

### Requirement: Stage card while a plan builds
While a request runs the plan-build graph, the chat SHALL show a planner card listing six stages in order: Searching, Reading, Drafting, Checking, Improving and Ready. Improving SHALL be marked as happening only if needed. The current stage SHALL be highlighted, earlier stages SHALL be marked done, and later stages SHALL be shown as upcoming. The card SHALL NOT show a time estimate.

#### Scenario: Build starts after the interview
- **WHEN** the learner submits the intake form and the trace records a model request with purpose `plan.sources`
- **THEN** the chat shows the stage card with Searching as the current stage and the other five stages listed as upcoming

#### Scenario: No card for other flows
- **WHEN** a chat message, check-in or mastery check runs without any `plan.*` model request
- **THEN** no stage card is shown and the busy bar behaves as before

### Requirement: Stages follow the graph and never move backwards
The current stage SHALL be the highest stage evidenced by trace events of the running build: `plan.sources` for Searching, `plan.sources.more` for Reading, `plan.draft` or `plan.fix` for Drafting, `plan.review.read` or `plan.review` for Checking, `plan.revise` for Improving, and `proposal_created` for Ready. A later event that maps to a lower stage SHALL NOT lower the current stage.

#### Scenario: Reviewer sends the plan back
- **WHEN** the build reaches Checking, then records `plan.revise`, then records `plan.review` again
- **THEN** the card shows Improving as the current stage throughout, with Checking marked done

#### Scenario: Review passes on the first round
- **WHEN** the build records `proposal_created` without any `plan.revise`
- **THEN** Improving is shown as skipped and Ready as reached

#### Scenario: Unknown purpose
- **WHEN** the trace records a model request with a `plan.` purpose not in the stage map
- **THEN** the current stage is unchanged

### Requirement: Live activity line
Below the stages, the card SHALL show one line describing the latest step of the build in plain words, using the tool or model step and, when the event has one, the title or query it acted on. The line SHALL be inserted as text, never as HTML.

#### Scenario: Reading a source
- **WHEN** the trace records a `read_book` tool call during the build
- **THEN** the live line reads "Reading a book description" followed by the book's title when the call's arguments name it

### Requirement: Resumed builds start at their stage
When the trace records `plan_build_resumed`, the card SHALL mark every stage before the resumed step as done and show the resumed step's stage as current.

#### Scenario: Retry after a timeout during review
- **WHEN** the learner presses Retry and the trace records `plan_build_resumed` with step `review`
- **THEN** the card shows Searching, Reading and Drafting as done and Checking as current

### Requirement: End of the build
When the build succeeds, the card SHALL be replaced by the planner's ready message, which SHALL include a one-line summary with the number of sources considered and the number of review rounds. When the build fails, the card SHALL remain and show the stage it stopped at, next to the existing Retry action.

#### Scenario: Successful build
- **WHEN** the build finishes with 23 sources and 2 review rounds
- **THEN** the stage card disappears and the ready message includes "Built from 23 sources · checked in 2 rounds"

#### Scenario: Build fails while drafting
- **WHEN** the build stops with an agent failure during Drafting
- **THEN** the card shows Drafting as stopped and the chat offers Retry

### Requirement: The reviewer is never named
The stage card, its live line and the build summary SHALL NOT name the reviewer or use the word "review" in their own wording. A source title or search query the live line quotes is shown as it is. The trace SHALL remain the only place the reviewer appears.

#### Scenario: Build with two review rounds
- **WHEN** a build goes through Checking, Improving and a second check, and the learner reads the chat
- **THEN** neither the card's stage names, live line wording nor the ready message contains "review" or "reviewer"

### Requirement: Stage in the busy bar
During a plan build, the bottom busy bar SHALL show the current stage's name and number out of six instead of an open-ended step count.

#### Scenario: Learner leaves the chat during a build
- **WHEN** the learner opens the Plan view while the build is drafting
- **THEN** the busy bar reads "Building your plan · Drafting (3 of 6)"

### Requirement: Accessible progress
The stage card SHALL be a status region, SHALL list the stages as an ordered list with `aria-current="step"` on the current stage, and SHALL announce only stage changes, not every live-line update.

#### Scenario: Stage change announced
- **WHEN** the current stage changes from Reading to Drafting
- **THEN** assistive technology announces "Drafting" once
