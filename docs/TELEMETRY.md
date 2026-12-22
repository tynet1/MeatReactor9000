# Recording, replay and the telemetry-v1 proposal

Part of [issue #2](https://github.com/tynet1/MeatReactor9000/issues/2). The tools have been tested with sample data and in two sessions against a running game.

**The benchmark contract further down is a proposal for ChatGPT and Tyler to review.** Recorded runs stay disabled in the benchmark until it is agreed. Nothing here changes `BENCHMARKS.md` or `benchmarks/`.

## Try it

With the fake server running (see the [adapter guide](ADAPTER.md)):

```sh
python -m meatreactor9000.record --url http://127.0.0.1:8786 --count 4
python -m meatreactor9000.replay data/recordings/<file>.jsonl --summary
python -m meatreactor9000.replay data/recordings/<file>.jsonl --speed 2
python -m meatreactor9000.export data/recordings/<file>.jsonl
```

Leave out `--count` to record until Ctrl+C. Output goes under `data/`, which git ignores, so recordings are not published by accident.

## Recording file (`telemetry-recording-v1`)

JSON Lines, one file per run of the game:

| Line | Contents |
|---|---|
| `header` | `recording_id`, `started_at`, `game_version`, `game_difficulty` (or null), `synthetic`, `stale_after` |
| `observation` | `observation_id`, `elapsed_ms`, `freshness`, and the full [observation](ADAPTER.md#observation-telemetry-v1) including raw text |
| `gap` | A failed read: `elapsed_ms` and the kind of error, without network addresses |
| `end` | `reason` (`count_reached`, `stopped`, `new_run` or `reads_failed`) and `observation_count` |

- A detected new run, or a recovery after failed reads, closes the file and starts another.
- A file with no `end` line was interrupted. Its complete lines are still usable.
- Loading rejects files that are out of order, missing observations or inconsistent with their header.

**Detecting a loaded save:** a new file starts when the game clock goes backwards, when the version or difficulty changes, or after failed reads. The last rule exists because the game stops answering for about 10 to 15 seconds while a save loads, and in the live check one load left the clock exactly where it was. A network fault also splits the file, so two files joined by `reads_failed` may be the same run. A load quick enough to fall between two readings, onto the same or a later time, would still be missed.

## Export files (`telemetry-v1`)

`export` writes two files and never overwrites:

- **Observations**, what a model would see: a JSON array of `{"observation_id", "telemetry"}`. `GAME_VERSION` is left out because it reveals whether data is synthetic.
- **Provenance**, not shown to models: recording ID, SHA-256 of the recording and of the observations, source kind, game build, difficulty, inclusion policy, counts of what was excluded and why, gaps, and variables that had problems.

It does not create reference labels.

## Proposed benchmark contract

### Paused and stale readings: exclude them

Policy `fresh-only-v1` keeps only `fresh` observations when the dataset is created. The provenance file counts everything dropped.

The alternative was to keep them labeled `unknown`. That would mix two meanings: `unknown` should mean the game state is ambiguous, not that our recorder had a bad moment. Models should not gain or lose points for capture faults. The policy name is frozen, so any change needs a new name and a new dataset.

### Labels: a person assigns them

- No label is derived from a numeric threshold, because we have no verified basis for one.
- A reviewer labels each observation `normal`, `attention` or `unknown` before any model output is seen.
- Labels go in a separate file, keyed by `observation_id`, with the reviewer and a labeling guide revision recorded.
- The labeling guide still has to be written, once we know what the game shows on screen and in `ALARMS_ACTIVE`.

### Sampling unit

Readings seconds apart are strongly correlated, so treat each `recording_id` as one cluster when computing intervals. Ten independent recordings are needed for an interval under the current protocol. Recordings of the same save are not independent, since a reload stays close to the original run (see the [live results](../RESEARCH.md#live-results)), and neither are files split by `reads_failed`.

### Manifest changes needed

For a separate follow-up to the manifest schema, owned by issue #4:

1. Allow `telemetry-v1` in `observation.schema_revision`.
2. Add the provenance file as a pinned artifact under `source`, and check that its `observations_sha256`, `source_kind` and `game_build` agree with the manifest.
3. Add `source.game_difficulty`, null when unknown.
4. Allow several recordings per scenario, or define how scenarios are grouped, so clusters can be resampled.
5. Pin a new prompt that describes telemetry fields and the labeling guide revision.

## Needs live verification

Besides the [adapter assumptions](ADAPTER.md#assumptions-to-check-against-the-game):

1. Whether `TIME_STAMP` keeps rising past midnight. If not, a recording would be split there.
2. How `ALARMS_ACTIVE` separates several alarms, and whether it matches what the game shows on screen. One alarm reads as `PRESSURIZER - PRESSURIZER HIGH PRESSURE`.
3. Whether anything identifies the loaded save, which would close the gap above. No readable variable name mentions a save or slot.
