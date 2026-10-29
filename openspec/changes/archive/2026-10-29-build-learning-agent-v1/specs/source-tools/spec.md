## ADDED Requirements

### Requirement: Eight read-only tools
The app SHALL provide `search_papers`, `read_paper`, `search_books`, `read_book`, `search_wikipedia`, `read_wikipedia`, `read_plan_history` and `read_skill`, each a deterministic call with no model inside, using the exact requests in the Build plan, `httpx` with 15-second timeouts, `User-Agent: LearningAgent/0.1 (+<OPENALEX_MAILTO>)`, and `mailto=<OPENALEX_MAILTO>` on OpenAlex requests. The planner gets all eight; the reviewer gets `read_paper`, `read_book`, `read_wikipedia` and `read_skill` only.

#### Scenario: Reviewer tool set
- **WHEN** the reviewer's tools are listed
- **THEN** they are exactly `read_paper`, `read_book`, `read_wikipedia` and `read_skill`

### Requirement: Compact capped results written to the cache
Each source tool SHALL return compact JSON, cap its results (`limit≤10` for papers and books, `≤5` for Wikipedia), and write every returned item into the project's source cache with ids `openalex:W…`, `openlibrary:/works/OL…W` or `wikipedia:<Title>`.

#### Scenario: Search fills cache
- **WHEN** `search_papers` returns 5 works from a recorded response
- **THEN** all 5 are in the source cache with title, year, citations, venue, first 3 authors and retracted flag

### Requirement: Parsing edge cases
`read_paper` SHALL rebuild the abstract from `abstract_inverted_index`. `read_book` SHALL accept a description as a string or `{type, value}`, follow redirects, and treat tables of contents as optional. Ratings SHALL be optional. `read_wikipedia` SHALL return the summary, section names and type, reporting disambiguation pages instead of using them. Keyword searches SHALL use relevance order, never citation sort.

#### Scenario: Disambiguation page
- **WHEN** `read_wikipedia` reads a recorded disambiguation page
- **THEN** it reports the page as a disambiguation and returns no summary to use

### Requirement: Errors become observations
Network errors and invalid arguments SHALL return an error observation to the model, not raise.

#### Scenario: Source down
- **WHEN** Open Library times out
- **THEN** `search_books` returns an error observation naming the source

### Requirement: Recorded fixtures
API responses SHALL be recorded once from the live endpoints (free, no model calls), committed under `fixtures/`, and used by the tools in fixture mode.

#### Scenario: Offline tools
- **WHEN** tools run in fixture mode
- **THEN** they answer from recorded responses and make no network call

### Requirement: History and skills tools
`read_plan_history(limit?)` SHALL return versions with summary, trigger, approval and reason, plus dismissed proposals with reasons. `read_skill(name)` SHALL return `skills/<name>.md`, with names limited to an enum.

#### Scenario: Unknown skill
- **WHEN** `read_skill` is called with a name outside the enum
- **THEN** it returns an error observation
