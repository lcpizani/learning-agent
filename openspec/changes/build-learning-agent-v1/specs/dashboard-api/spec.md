## ADDED Requirements

### Requirement: JSON API
The app SHALL implement every endpoint in the Build plan's HTTP API table, and every mutating endpoint and `GET /api/state` SHALL first run `evaluate_due(now)`; mutating endpoints also record learner activity.

#### Scenario: Endpoint happy paths
- **WHEN** each endpoint is called with valid input in fixture mode
- **THEN** it returns success and the expected body

#### Scenario: Endpoint errors
- **WHEN** an endpoint gets an unknown id or invalid body (for example, dismiss without a reason)
- **THEN** it returns a 4xx error with a message and changes nothing

### Requirement: Dashboard views
The single-page dashboard SHALL have nine tabs: Projects, Chat, Plan and calendar, Proposals, History, What we've covered, Settings, While you were away, and Trace. The header SHALL show the project title and state, the Next day button, the simulated date when shifted, and a visible Scripted fixture badge in fixture mode.

#### Scenario: New project to accepted plan
- **WHEN** a learner in fixture mode creates a project, completes the intake in Chat and accepts the proposal
- **THEN** Plan and calendar shows the modules, resources marked agent-found or learner-added with links, and a week-by-week calendar, and History shows version 1

### Requirement: Plan edits, proposals and history in the UI
Inline plan edits SHALL create learner versions. Proposals SHALL show before and after with accept, edit and dismiss (dismiss asks for a reason). History SHALL list versions newest first with summary, trigger and approval and a restore button.

#### Scenario: Learner adds their own book
- **WHEN** the learner adds a book with title, author and link
- **THEN** a new version holds it as a learner item, with no review

### Requirement: Trace view
The Trace view SHALL show every model request (role, skills loaded, messages, tools offered), tool call and result, review round with issues and responses, validation failure and rule decision. It SHALL be the only place the reviewer appears.

#### Scenario: Review rounds visible
- **WHEN** a plan build with 2 review rounds finishes
- **THEN** the trace shows both rounds with their issues and the planner's responses

### Requirement: Look
The dashboard SHALL be clean and calm, use Montserrat (with `OFL.txt` kept), and be readable at phone width.

#### Scenario: Phone width
- **WHEN** the page is viewed at 375 px wide
- **THEN** there is no horizontal page scroll

### Requirement: Home dashboard of all plans
Owner addition (Oct 21). The first page SHALL list every project as a card showing its state and lifecycle actions, the next session, progress (sessions and modules done) and what needs attention (pending proposals, an open check-in, unread updates), with archived projects in their own section. Clicking a card SHALL open that project's dashboard.

#### Scenario: Open a plan from home
- **WHEN** the learner has two projects and clicks one card
- **THEN** that project's dashboard opens on Plan and calendar

### Requirement: Module done checkbox
Owner addition (Oct 21). Each module SHALL have a checkbox. Ticking it SHALL mark the module's pending and missed sessions done and record answered check-ins for them, closing an open check-in for one of them; it is tracking, so it creates no plan version. Unticking SHALL undo only what the checkbox did. A ticked module is finished, so its mastery check becomes due when tracking is on.

#### Scenario: Tick a module
- **WHEN** the learner ticks module 1 before its sessions happen
- **THEN** its sessions are done, no check-in is asked for them, and its mastery check is due
