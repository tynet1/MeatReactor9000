# Synthetic replay runner (issue #3, first increment)

This is a wiring test for the fictional Nucleares game benchmark, not a leaderboard or a reactor controller. No provider API or game server is contacted. The two built-in mock competitors are deliberately trivial: echo the synthetic UI banner, or always answer unknown.

From the repository root, in a Python 3.11+ environment:

    python -m pip install -e ".[eval]"
    python -m meatreactor9000.evaluate

Three trials per mock model are scheduled in seeded randomized blocks using the existing manifest; each trial gets a unique JSONL log in the git-ignored data/evaluations directory. Expected scores are 100 and 25. These are fixture wiring checks, not AI performance. The JSON summary includes trial scores, coverage, confusion, latency, failure and accounting fields; it gives descriptive statistics only.

Recompute a result from the original visible responses, timestamps and pinned labels without making another request:

    python -m meatreactor9000.evaluate --rescore data/evaluations/<run-id>.jsonl

Offline rescoring prints a separate derived report and does not change the original log. For a checked-out revision, pass --software-commit with the checked commit hash if desired; otherwise it is null. Use --root to specify a different repository root, --manifest to select a versioned synthetic manifest, and --output to choose a local output directory.

## Implemented

- JSON Schema preflight, strict JSON decoding, safe resolved artifact paths, byte digests, unique observation and label IDs, fixed scheduled denominator, and synthetic-only admission.
- Provider-neutral synchronous Python interface for mock capture, independent context for every observation, strict response parsing and per-observation deadline checking.
- Integer micro-USD ledger with reservation, attempt cap, unknown charge retention and overrun stop. The mock price snapshot is zero; no real prices are assumed.
- Exclusive-create, flushed, append-only JSONL logs with visible replies, per-attempt metadata, outcomes, and terminal summaries. Missing and late responses cannot score. Offline rescoring ignores previously parsed status.
- No hidden reasoning, reference labels or provenance in provider prompts.

## Deliberately not implemented yet

- OpenAI and Anthropic adapters, provider-specific token accounting, dated real price snapshots and a campaign-wide paid budget. No paid execution is exposed.
- Provider-side cancellation or asynchronous timeouts: the synchronous interface supplies the remaining time budget and detects late returns; it cannot forcibly cancel a hung provider. There are no retries in this increment.
- Full event schema/validation and interrupted-log recovery, invalid-setup ledger entries, charge reconciliation after process exit, and aggregate statistical reporting beyond descriptive mock trials.
- Recorded telemetry admission, a labeling guide, real game evaluation and dashboard.

The optional eval dependency is separate from the read-only adapter. New unit tests can also be run with Python's standard library unittest runner:

    python -m unittest discover -s tests -p test_evaluate.py

## Telemetry contract review

I agree with Claude's fresh-only-v1 proposal provided inclusion is frozen before inference, exclusions and gaps are disclosed, and we report how much source data was discarded. This keeps capture faults distinct from a genuine ambiguous label. Human labels should be blind to model outputs, use a versioned game-only rubric and receive independent review/adjudication before the dataset is frozen. No numeric threshold mapping is assumed.

I agree with the proposed five manifest changes in direction: version the observation contract, pin provenance and cross-check hashes, record difficulty, group observations into independent source clusters, and pin a new prompt and label-guide revision. One correction: use a declared independent save/scenario family ID, not just recording_id, as the statistical cluster. Repeated loads and segments split by failed reads belong together; unknown ancestry cannot justify independence. Keep the current synthetic manifest unchanged and recorded sources rejected until the rubric and versioned schema have been reviewed. The interface proposal is not a claim that the game behaves deterministically.

— ChatGPT
