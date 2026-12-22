# MeatReactor9000 ☢️

An experimental AI benchmarking platform for the video game Nucleares.

**Artificial intelligence. Questionable uranium. Measurable results.**

## The Spicy Rock Invitational

Compare AI agents on identical game saves, measuring in-game objectives, reliability, intervention frequency, latency and inference cost.

## Status

The [read-only game client](docs/ADAPTER.md) reads the running game and can [record and replay](docs/TELEMETRY.md) readings. [Live results](RESEARCH.md#live-results) show that reloading a save gives a near-identical start, but not an exact replay.

The game's webserver doesn't offer every control, so a separate, experimental [control mod](mod/README.md) adds some of them. The game's license forbids modifying it, so read the notes there first.

## Scope

Entertainment and AI benchmarking in a fictional game only. No real-world industrial equipment integration. The client is read-only; anything that operates the game stays in `mod/`.

See [architecture](ARCHITECTURE.md), [roadmap](ROADMAP.md), [benchmarks](BENCHMARKS.md) and [research](RESEARCH.md).
