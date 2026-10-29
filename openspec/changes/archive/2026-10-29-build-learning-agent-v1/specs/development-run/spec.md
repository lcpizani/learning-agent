## ADDED Requirements

### Requirement: Approved paid run
No real model call, development token allowance or upload SHALL be used without the owner's explicit approval. With approval, one complete run from intake to a check-in SHALL work through the development gateway on real models and live sources.

#### Scenario: Approval gate
- **WHEN** milestone 12 is reached
- **THEN** the owner is asked before the first paid request

#### Scenario: End-to-end development run
- **WHEN** the owner approves and the app runs with `.env` holding the gateway URL and token
- **THEN** a project goes from intake to plan proposal, acceptance, Next day and a check-in, and the report states that this was a development-gateway run
