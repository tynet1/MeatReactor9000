# Architecture

Proposed stack: Python, FastAPI, PostgreSQL, Grafana and Docker Compose. Keep the dashboard optional until the first benchmark works.

Components:
- Game adapter: local Nucleares interface, with a mock adapter for tests.
- Observation service: timestamped game state and freshness checks.
- Agent interface: provider-neutral structured requests and responses.
- Benchmark runner: scenario manifests, run IDs, budgets and reproducible logs.
- Dashboard: game scores, latency, token usage and cost.

The initial adapter is read-only. Any future game actions must be explicitly scoped to the fictional game, validated and isolated from real equipment. Keep credentials out of prompts and logs. Fail closed on invalid responses or stale observations.

Proposed hosting: gaming PC for the game; Meatbox9000 for orchestration. No public exposure of the game API.
