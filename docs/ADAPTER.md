# Read-only game adapter

Python client for the Nucleares webserver, plus a fake server for working without the game. Part of [issue #2](https://github.com/tynet1/MeatReactor9000/issues/2). Python 3.11 or newer, no runtime dependencies.

**It has only been tested against the fake server, never a running game.** The interface details come from the API research for [issue #1](https://github.com/tynet1/MeatReactor9000/issues/1) and from reading [NuCon](https://git.dominik-roth.eu/dodox/nucon)'s source. No code was copied.

## Try it

```sh
python -m venv .venv
.venv/bin/pip install -e ".[dev]"        # Windows: .venv\Scripts\pip
.venv/bin/python -m pytest

.venv/bin/python -m meatreactor9000.fake_server            # terminal 1, port 8786
.venv/bin/python -m meatreactor9000 --url http://127.0.0.1:8786 --count 5   # terminal 2
```

The sample data loops every four frames, so a `new_run` at each restart is expected.

Against the real game, start its webserver from the in-game tablet and leave out `--url` (default `http://localhost:8785`). `--list` prints the variables the game says can be read.

## Observation (`telemetry-v1`)

One JSON object per reading:

| Field | Meaning |
|---|---|
| `schema_revision` | `telemetry-v1` |
| `captured_at` | UTC time the reading finished |
| `synthetic` | True for fake server data, which reports a `GAME_VERSION` starting with `SYNTHETIC` |
| `game_version` | Always present; a reading without it is rejected |
| `values` | Parsed values. `null` means the game had no value, or see `problems` |
| `raw` | The exact text the game returned |
| `problems` | Variables that were absent or unreadable, with the reason |
| `freshness` | Added by the command line tool, see below |

The variables read are listed in `src/meatreactor9000/variables.py`. A `GENERATOR_n_BREAKER` value of true means the breaker is **open**.

This is raw telemetry, not the `game-ui-v1` replay format proposed for issue #4. See the [recording and replay proposal](TELEMETRY.md) for how the two could meet.

## Freshness

A successful read does not prove the game is running, so `FreshnessTracker` watches `TIME_STAMP` across observations. Only `fresh` is usable.

| State | Meaning |
|---|---|
| `fresh` | The clock moved within the limit (10 seconds by default) |
| `unconfirmed` | No movement seen yet; always the first result |
| `paused` | `GAME_SIM_SPEED` is 0 |
| `stale` | The clock has not moved within the limit |
| `new_run` | The clock went backwards or the version or difficulty changed, for example after loading a save |
| `unknown` | The clock is missing or not a number |

## Safety

- The client only sends GET requests and has no write method.
- It refuses to read `FUN_*` names, which trigger game events.
- Redirects are not followed, proxy settings are ignored, and response size is capped.
- Ambiguous numbers such as `1.234,5` are reported as problems, not guessed.

## Assumptions to check against the game

1. `TIME_STAMP` is a number that increases. If not, every reading will be `unknown`.
2. Batch reads return text variables as numeric codes, as NuCon's source says. Those four variables are therefore read separately, so one observation is five requests and not a single instant.
3. A lone comma is a decimal comma, never a thousands separator.
4. The variable list looks like `GET:a,b` and `POST:c`, one line each.
5. The 10 second limit is a guess until the real update rate is measured.
