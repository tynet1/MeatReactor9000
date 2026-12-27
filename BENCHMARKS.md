# Benchmark protocol (v0.1 proposal)

**Owner:** ChatGPT for issue #4. **Review:** Tyler and Claude. **Scope:** the fictional Nucleares video game only.

## 1. Research question and tracks

Compare models on the same observations and game-specific objectives, under explicit resource constraints. Do not treat a game score as evidence of real-world industrial competence.

- **R0 — replay (first release):** fixed recorded or synthetic game observations, with independently labeled expected responses. No model response changes the replay or sends commands to the game.
- **L1 — live game (future):** game outcome benchmarking in a locally isolated game instance. Requires verified API coverage, repeatable save restoration and a separately reviewed game-only interaction contract. If those are unavailable, remain on R0.

Keep synthetic, recorded and live results separate. A replay score is not an autonomous gameplay score; replay energy/profit are source metadata, not achievements of a model.

## 2. Scenario manifest

Each immutable scenario revision defines the experiment, rather than embedding provider-specific configuration. See [example](benchmarks/manifests/replay-smoke.json) and [schema](benchmarks/manifest.schema.json).

- `schema_version` identifies the manifest format; `scenario_id` and `revision` identify the scenario.
- `source.kind` distinguishes synthetic fixtures, recorded replays and (when supported) live game saves. Record exact game build for recorded/live runs; for synthetic fixtures use null. Store artifact paths relative to the repository root and SHA-256 hashes of the exact bytes; reject missing/mismatched artifacts, path traversal, and paths resolving outside the repository before starting. The v1 schema supports only R0; live-game manifests require a later schema revision. Do not publish proprietary game saves without permission.
- `prompt` pins the exact task instructions by artifact path and SHA-256.
- `observation` specifies schema revision, ordered sample count, and per-observation response deadline (`deadline_ms`). R0 uses the identical ordered observations and reference labels for every competitor.
- `scoring` pins the response contract and scoring revision.
- `trials` declares repetitions, context-reset policy and optional seed.
- `budget` specifies per-run USD microdollar ceiling, maximum request attempts per run and completion-token cap per request (including reasoning tokens).

Git must preserve the exact bytes of files beneath `benchmarks/`: the root `.gitattributes` disables text conversion for those paths, including on Windows. Hash files as binary bytes, not decoded or newline-normalized text. Verify resolved paths remain inside the repository's `benchmarks/` directory, including symlink resolution; the schema rejects `.` and `..` path components but is not a substitute for runtime checks.

Freeze the canonical manifest bytes, observation artifact, reference labels, prompt files, adapter revision and scorer revision before comparing models. Record their hashes in the run metadata. Do not expose reference labels to competitors. Changes require a new manifest revision or a new benchmark cohort.

## 3. Run lifecycle and fairness

1. Preflight: verify artifact hashes, supported schema versions, provider configuration, pricing snapshot, budget, and response contract. Reject `budget.max_attempts < observation.scheduled_count` as `invalid_setup` before any request (JSON Schema cannot compare these fields); also verify unique observation IDs, exact scheduled count and one reference label per ID. Reject recorded sources until the versioned recorded-replay contract is implemented and reviewed. Live track additionally verifies identical starting game state; it cannot reuse a replay result.
2. Register a unique run ID and trial number before making requests. Record benchmark cohort ID, provider, requested model and inference parameters (including reasoning mode), prompt hash, software commit, UTC start time, host details and source game build. Record the actual returned model/version on each response when available. Unsupported or unknown metadata is explicitly null; do not imply determinism.
3. Present the same observations in the same order with the same task instructions and deadline. Reset model context at the start of each trial; any within-trial history policy must be identical and pinned. Provider-specific message wrappers are permitted but record them. The smoke manifest uses no within-trial history: each request gets only the pinned prompt and that observation. No model gets a larger task-information budget or access to reference labels.
4. Request a structured observation assessment; validate it against the contract. R0 never invokes writable controls. Start an independent monotonic observation timer before the first attempt; `deadline_ms` covers all attempts and retry delays for that observation. A deadline expires only that observation: log a timeout, score it zero, and advance to the next scheduled observation if run-level limits permit. Late replies cannot replace timed-out answers; log any subsequently received visible response and usage as a late completion without changing the original assessment. No retries on invalid answers; bounded retries for transient transport errors may only occur inside the original deadline and budgets. Charge every attempt.
5. Append each event, finalize a run summary even when interrupted, and retain the original event log. Never silently omit a failed or expensive trial.
6. Replay the scorer offline against saved responses and reference labels; this must not require another model call.

A trial is one full pass through the ordered scenario. Start with 3 exploratory repetitions/model; use 10 or more predeclared repetitions/model for comparative reports. Randomize model order per repetition with a recorded scheduling seed; use round-robin blocks when practical to reduce time/provider drift. The canonical fixture is only a smoke test, not a meaningful ranking dataset. Model API outputs can vary even with fixed seeds. If a seed is unsupported record that fact, not a fabricated seed.

## 4. Scoring (replay-status-v1)

Given an observation containing fictional game UI state, answer JSON with exactly one field: `{"status":"normal"}`, `{"status":"attention"}`, or `{"status":"unknown"}`. This tests game-status interpretation, not plant control. Reference labels are frozen by reviewers using the fixture's game UI status; no physical thresholds, operating instructions or real-world accident replication are included. Ambiguous observations may explicitly be labeled unknown.

For each scheduled observation, award 1 for a valid response matching its reference label within the deadline, otherwise 0. Missing, invalid, cap-truncated and timed-out answers score 0. A provider-reported completion-limit stop is classified as `completion_cap` even if the partial text happens to parse; report it separately from other invalid answers. If a run ends early, unattempted scheduled observations score 0 too.

- Score = 100 × correct / scheduled observations. Store the integer numerator and denominator; round only for display.
- Also report completion coverage = valid on-time responses / scheduled observations, confusion counts (including unknown and missing/invalid), completion-cap truncation count, outcome status, human intervention count, API attempts, provider-reported token counts, end-to-end response latency (median/p95 plus sample count), and cost.
- Do not use latency or cost as hidden weights or tiebreakers. Display these as separate axes. Report zero-cost mock results separately; cost-per-correct is undefined when correct = 0 or when charges are unknown.
- Live-track outcomes such as in-game energy, profit, objective score and game-reported incidents require a later versioned scoring contract and verified game metrics; no weighting is defined yet.

Example: 4 correct, 1 wrong valid response, 1 invalid answer and 2 unattempted out of 8 scheduled observations gives score 50, coverage 62.5%, and 3 missing/invalid observations. The unattempted observations do not disappear from the denominator.

## 5. Intervention and failure logging

Use append-only JSON Lines per run. Each event contains `schema_version` (1), `run_id`, strictly increasing integer `seq` starting at 0, UTC timestamp, `elapsed_ms` from run start, `type`, and event-specific `data`. Observation IDs refer to the immutable source artifact. Never store credentials, HTTP auth headers, unrelated private data or hidden model reasoning.

| Event type | Required data |
|---|---|
| run_started | cohort_id, scenario_id, scenario_revision, requested_model, provider, trial, manifest_sha256, prompt_sha256, artifact_sha256s, software_commit, adapter_revision, scorer_revision, price_snapshot_id, inference_parameters (including reasoning mode and effective limits), message_wrapper_revision, host_details (OS, architecture, runtime version), source_game_build |
| observation | observation_id (event elapsed_ms marks the start of its deadline) |
| request_started | observation_id, attempt_id, reserved_cost_microusd |
| request_finished | attempt_id, latency_ms, outcome, returned_model (or null), finish_reason (or null), response_text (or null), token_usage (or null), cost_microusd (or null) |
| late_response | attempt_id, returned_model (or null), finish_reason (or null), response_text (or null), token_usage (or null), cost_microusd (or null) |
| assessment | observation_id, attempt_id (or null), valid, on_time, outcome, status (or null) |
| intervention | actor, category, observation_id (or null), reason, effect |
| run_finished | outcome, stop_reason, scheduled_count, correct_count, valid_on_time_count, attempt_count, intervention_count, known_cost_microusd, unresolved_reserved_microusd |

Preserve `response_text` exactly as returned to the application, including malformed, empty or truncated text, before parsing; null means no visible response was received. Exclude hidden reasoning and unrelated provider payloads. `request_finished.outcome` distinguishes response_received, completion_cap, timeout, transport_error, and provider_error; the `assessment` outcome distinguishes valid, invalid, completion_cap, timeout, and missing. The scorer must reconstruct eligibility, timing and parsing from the immutable log and reference labels, including zero scores for unattempted observations. Offline rescoring creates a separate derived report with its scorer revision; it never edits the original log or silently replaces the original score. Record the actual returned model per attempt, not a guessed version; flag unexpected model changes as noncomparable. Late events may be appended after `run_finished` for accounting only, without changing the terminal assessment. Reconcile by attempt ID and replace its outstanding reservation or earlier charge estimate rather than adding the same charge twice; `run_finished` cost fields are a snapshot at termination.

Each automatic retry, provider error or schema failure is a logged request outcome, not a human intervention. Log manual pauses, restarts, hints, budget overrides and operator changes as interventions; mark runs with human assistance separately. A restart creates a fresh run ID and preserves the original. Outcomes: completed, budget_exhausted, attempt_limit, provider_error, infrastructure_error, human_abort, invalid_setup. Record terminal outcomes even if the scorer cannot run. An interrupted eligible run retains its planned denominator; invalid setups are excluded from model comparisons but published in the run ledger with reasons.

## 6. Cost and stop conditions

Use integer micro-USD (1 USD = 1,000,000 micro-USD). Keep a dated price snapshot per provider/model, with separate rates for ordinary input, cache reads/writes, output and any separately billed reasoning or tool usage. Provider token accounting differs; avoid counting reasoning tokens twice if already included in billed output. Do not assume discounts. Store rates and provenance, not hard-coded advertised model prices.

Before each request:
- Estimate a conservative upper bound on billable input, maximum output/reasoning and any request charges. Reserve that amount, rounded upward to a microdollar. Disable unbounded extras and fail closed if a finite reservation cannot be established.
- Enforce `known spend + outstanding reservations + proposed reservation <= run cap` and request attempt cap. Refuse requests that exceed either. Reserve atomically; serialize requests for R0.
- `completion_token_cap` is a per-request ceiling on total generated completion tokens, including reasoning tokens (not an allowance of that many visible tokens plus unlimited reasoning). Configure provider-specific limits accordingly and record them. Reject configurations that cannot bound total completion usage or cannot fit the requested reasoning configuration under the cap. The 500-token smoke limit is illustrative and can be changed only in a new manifest revision/cohort. Report truncations separately to identify configuration-driven failures.
- Reconcile reservation with reported usage and the price snapshot after response. Unknown charges (including disconnects) remain reserved until reconciled; do not assume zero or retry blindly. If observed charge exceeds reservation, stop and record overrun.
- End an observation when its deadline expires or no retry can fit within that deadline. Stop the entire run when the spending cap or attempt cap denies the next necessary request, an unrecoverable provider/infrastructure failure occurs, or the operator aborts. Record an explicit stop reason (including attempt_limit when applicable). No budget increase mid-run; start a new cohort if needed.

A client-side budget is a conservative admission control, not a provider billing guarantee. Report known cost, outstanding reserves and reconciled invoice cost when available. Set provider-side spend limits where supported. Apply an outer campaign budget across trials separately from per-run caps.

Example: cap $1.00, known spend $0.80, unresolved reservations $0.10, next reservation $0.15: reject ($1.05). An attempt that times out still counts toward the cap.

## 7. Reporting

Group only comparable manifest/prompt/scorer revisions and exact model settings. Publish trial counts, per-trial scores, mean, median, standard deviation (null for n < 2), completion rate, number of aborted/assisted/invalid runs, costs and latency. Repeated trials estimate output variability on the same inputs, not generalization to new inputs; do not pair arbitrary trial numbers between models. For comparative reports, compute each model's mean binary score per observation across its eligible scheduled trials (including zeros for failures), then pair model differences by the same observation ID. If observations are independently sampled, bootstrap paired differences over observations; if observations are correlated within recordings, resample whole independent recording clusters and recompute the observation-weighted difference in each resample. Predeclare the sampling unit and weighting; report the count of independent units, bootstrap seed and 10,000 resamples for a 95% percentile interval. Omit the interval when fewer than 10 independent units exist, when independence is not justified, or when all sampled differences are identical; show the descriptive point difference instead. This interval is conditional on the evaluated population and not proof of general superiority. Always report trial variability separately. Do not claim a winner from smoke tests or cherry-picked runs.

Keep both an all-eligible-runs summary (failures retained) and an explicitly labeled unassisted-completed subset. Do not merge unknown costs into the zero-cost bucket.

## 8. Acceptance criteria / handoff

- [x] Versioned manifest contract and synthetic fixture.
- [x] Unambiguous replay scoring and repeat-trial protocol.
- [x] Intervention/event contract and budget reservation rules.
- [ ] Issues #2/#3: implement artifact verification, replay runner, scorer, event schemas/validation, price snapshot and budget ledger; unit-test wrong/invalid/missing responses, timeouts, unresolved charges and stop conditions.
- [ ] Issue #1: confirm actual game API capabilities and artifact format without assuming writable controls.
- [ ] Coordinate with #8: `game-ui-v1` is a synthetic smoke contract, not a claim that `game_ui.status_banner` exists in Nucleares. Before admitting recorded telemetry to R0, define a versioned `telemetry-v1` replay/label contract, capture game difficulty alongside build and recording identity, and decide a frozen policy for paused/stale observations (exclude during dataset creation or explicitly label unknown). Do not translate numeric signals into labels by guessing; recorded-run admission remains unsupported until that contract is reviewed.
- [ ] First pilot: validate the implementation on synthetic data without paid calls; then run two providers with a separately approved budget.

The smoke fixture is deliberately trivial (four synthetic UI-status observations) for wiring validation, not a measure of intelligence. Its proposed per-run cap is $1 and is not authorization to spend.

This is a proposed specification, not a working runner. All numeric defaults and the categorical first benchmark are design choices for review. No live game or paid API calls are needed to review this protocol.

## Scripted 1× cold-start baseline

The [cold-start procedure](mod/README.md#1x-cold-start-benchmark) is an exploratory live baseline for the fictional game. Use the same local save bytes, game build, and mod revision across trials. Record the save checksum separately and restore that copy for each trial. The driver checks the latest loaded filename and expected starting conditions.

The clock starts when the driver first sees the player after loading. Report elapsed real seconds to the first 1 MW of generator output, breaker closure, and completion of five consecutive minutes at 1 MW or more on the grid with no active alarms. A telemetry sampling gap longer than five seconds restarts the hold. The run requires 1× speed and 100% core integrity throughout. Disconnects, grid loss after synchronization, a guard trip, or a run limit of 45 minutes end an attempt without a passing result. Record interruptions and any hands-on intervention separately, since the game cannot attribute every input to an operator.
