# Requirements Document

## Introduction

Playground agents can reply in OpenUI, generated interactive UI built from a fixed component library. When a reply has problems, the renderer shows what it can and lists the rest as "N parts were skipped", so content the model meant to show never reaches the user.

There are two kinds of problem:
- **Syntax errors.** One broken line, such as a stray quote, makes the parser lose its place. Every statement after it is lost; in one real case a single bad `ListItem` line cost 7 parts.
- **Meaning errors.** Well-formed lines can reference parts that were never written, pass the wrong argument kind, or pass too many arguments. The parser drops the bad piece and that content is gone.

Industry practice (OpenUI's Gateway and Autofix, the A2UI spec's prompt-generate-validate loop, CopilotKit, Instructor, the AI SDK) is to repair automatically with a bounded number of attempts. A manual retry is offered only when the automatic repair fails. Mokinjay builds its own repair rather than calling a third-party autofix service.

## Requirements

### Requirement 1: Local repair without a model call

**User Story:** As a Playground user, I want syntax damage repaired instantly and for free, so that one broken line does not hide the rest of the reply.

#### Acceptance Criteria

1. WHEN a finished OpenUI reply contains a statement with an unmatched quote or unbalanced brackets THEN the system SHALL try the program without that statement.
2. WHEN the program without the suspect statement still has a root and resolves more statements with fewer unresolved names THEN the system SHALL use it; otherwise it SHALL keep the original program.
3. WHEN a statement is left out THEN the issue list SHALL say it was malformed and left out, rather than calling it undefined.
4. WHILE a reply is streaming THE system SHALL NOT run local repair.

### Requirement 2: Model repair

**User Story:** As a Playground user, I want the agent's own model to fix what local repair cannot, so that I see everything the model meant to show.

#### Acceptance Criteria

1. WHEN a completed OpenUI reply still has issues after local repair THEN the system SHALL ask the agent's own model, once, for corrected statements, without tools.
2. THE repair call SHALL return only corrected or new statements named as in the original program, and it MAY remove a dangling reference by returning its parent without it.
3. WHEN a reply finishes streaming in this browser and qualifies THEN the system SHALL start one repair automatically.
4. WHEN a session is reopened THEN the system SHALL NOT start a repair automatically and SHALL offer a Retry repair button instead.
5. THE system SHALL allow at most 3 repair attempts per message.
6. IF an attempt is already running for the message THEN the system SHALL answer 409 `repair_in_progress`; IF attempts are exhausted THEN 409 `repair_attempts_exhausted`; IF the message is not a completed OpenUI assistant reply THEN 409 `not_repairable`.
7. WHEN a running attempt is older than 120 seconds THEN the system SHALL treat it as stale.
8. THE issue strings sent by the browser SHALL be treated as untrusted data: capped at 50 issues of up to 300 characters each and placed only in the user message.

### Requirement 3: Safe merge and the original kept intact

**User Story:** As a Playground user, I want a repair that only ever makes the reply better, so that I can trust what I see.

#### Acceptance Criteria

1. THE system SHALL merge returned statements by name: a returned statement replaces the one with the same name, and a new one is placed after the last statement it references.
2. WHEN a merged result has fewer issues AND every statement that rendered before still renders THEN the system SHALL show the merged result; otherwise it SHALL show the unrepaired result.
3. THE system SHALL never modify the stored message content, and the Raw view SHALL show the model's original text.
4. WHEN a session is reloaded THEN the system SHALL show the same merged result from stored data without another model call.

### Requirement 4: Visible cost and status

**User Story:** As a workspace owner, I want repair calls counted honestly, so that there is no hidden spend.

#### Acceptance Criteria

1. THE system SHALL record each repair as its own execution with `trigger_type = "openui_repair"` and source `playground`.
2. THE dashboard SHALL include repair tokens and cost in token volume, spend, caching and the by-tokens and by-cost rankings, and SHALL exclude repairs from request counts, success rate, outcomes, latency and time to first token.
3. Activity Logs SHALL label repair runs "Repair" and link to the repaired reply's session.
4. WHEN a provider reports no usage or a repair fails THEN the system SHALL leave tokens and cost empty rather than zero.
5. WHILE a repair runs THE reply SHALL show a light "Fixing N parts…" note; WHEN it succeeds THEN a light "N parts were repaired" note; WHEN it fails or does not improve the reply THEN the skipped-parts note and a Retry repair button while attempts remain.
