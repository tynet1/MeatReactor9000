# Nucleares control mod

A small [BepInEx](https://github.com/BepInEx/BepInEx) mod that lets a program operate controls in the video game Nucleares that its webserver doesn't offer, plus the scripts that used it for a fast startup. It works on the game only.

## Read this first

- **The game's license forbids modifying it.** Tyler chose to accept that risk for this project. Decide for yourself before installing. See [terms](../RESEARCH.md#terms).
- **ControlSwitch 0.6.0 has never been run in the game.** It compiles, and an earlier version (0.5.0) worked. See [what has been tested](#what-has-been-tested).
- **Back up your saves.** With `--live`, the scripts run the plant by themselves and can damage it.
- The source names the game's own classes, fields and controls, found by looking at live objects while it ran. It contains no game code, and there are no game files or built plugins here.

The repository's [client](../docs/ADAPTER.md) in `src/` stays read-only and doesn't use anything in this folder.

## What's here

| File | What it does |
|---|---|
| `ControlSwitch.cs` | Plugin. Operates one allowed control per request |
| `ControlExplorer.cs` | Plugin. Read-only: writes the fields of live objects to a file |
| `build.ps1` | Builds both plugins |
| `nuc.py` | Shared webserver, mod and log code |
| `guard.py` | Separate safety process: puts the rods in when the plant leaves its limits |
| `drive.py` | Takes loop 3 from cold to the grid |
| `power.py` | Holds the running plant and raises output |
| `stop-when-paused.py` | Stops the driver and guard when the game closes or is paused |
| `compare_scans.py` | Shows what changed between two ControlExplorer scans |
| `test_offline.py`, `test_power.py` | Offline tests against a made-up plant |
| `run-2-notes.md` | Timeline and every command of the fast startup |

## Install and undo

1. Close the game and back up your saves.
2. Install BepInEx 5 for 64-bit Mono games (5.4.23.5 was used) in the game folder.
3. Build with `.\build.ps1 -Csc <path to csc.exe>`. The script's header says where to get the compiler. It has not been run yet: the plugins used so far were built by hand with the same options.
4. Copy the two DLLs into `BepInEx\plugins` and start the game.

If Windows blocks a file, remove it. Don't turn protection off for this.

To switch the mod off, close the game and rename `winhttp.dll` in the game folder. To remove it, delete the files BepInEx added.

## Using ControlSwitch

Write `<control> <state>` to a temporary file in `BepInEx\ControlSwitch`, then rename it to `request.txt`. The answer is a JSON file in `BepInEx\ControlSwitch\results`.

| Control | States |
|---|---|
| `REF_INICIAR_CIRCULACION_01` to `_03` (core pumps) | `on`, `off` |
| `CON_INICIAR_CIRCULACION_01` to `_03` (secondary pumps) | `on`, `off` |
| `PRE_CALENTADORES` (pressurizer heating), `PRESURIZADOR_TERMOSTATO` (thermostat) | `on`, `off` |
| `SUMINISTRO_EXTERNO_EN_DISTRIBUCION` (external power) | `on`, `off` |
| `BREAKER_1` to `BREAKER_3` | `open`, `close` |
| `PANEL_REFRIGERANTE`, `PANEL_PRESURIZADOR`, `PANEL_NUCLEO`, `PANEL_CONDENSADOR`, `PANEL_EVAPORADOR`, `PANEL_GENERADOR`, `PANEL_COMBUSTIBLE`, `PANEL_BARRASCONTROL` (panel power) | `on` |
| `RPM_1` to `RPM_3` (generator speed, one press) | `raise`, `lower` |
| `START_OPERATIONS` (needs the tablet's communications screen open, in English) | `request` |

- Closing a breaker waits up to 30 seconds for the generator to be in sync, and doesn't click if that never happens.
- `outcome` is `success`, `no_change`, `refused`, `not_clicked`, `failed`, `unknown` or `error`, with the reason in `detail`.
- Requests are files, so the program has to run on the game's PC. There is no network route yet.

ControlExplorer works the same way in `BepInEx\ControlExplorer`: `request.txt` holds a regular expression matched against object paths and component names, and the result is a `scan-001.tsv` file. A scan can make the game hitch.

## Using the scripts

Python 3 only, no packages (3.12 was used). Keep the files in one folder on the game's PC, with the game open and its webserver started. Set `NUCLEARES_DIR` if the game isn't in Steam's standard folder, and `NUCLEARES_URL` if its webserver isn't on port 8785.

Nothing is sent to the game without `--live`. For a startup from a new game:

1. Run `py -3.12 drive.py`. It lists what differs from the earlier startup.
2. Start `py -3.12 guard.py --live` in its own window and leave it running.
3. Run `py -3.12 drive.py --live`.
4. To let it close the generator breaker, create a file named `close-not-before` after the driver has started. It holds the earliest `TIME_STAMP` (plant time in minutes) at which it may close; `0` allows it at any time.

A file named `stop` makes the driver send nothing more; the guard carries on. Remove leftover `stop`, `guard-tripped`, `guard-test` and `close-not-before` files before the next startup.

`power.py --live` takes over from `drive.py`, so don't run both. It also needs the guard.

## What has been tested

| Part | In the game | Offline only |
|---|---|---|
| ControlSwitch | 0.5.0: core pumps 1 and 3, secondary pump 3, pressurizer heating and thermostat, external power, breaker 3 | 0.6.0 compiles. New in it: panel power, RPM, and the Start Operations fix |
| Same code, untried | | Core pump 2, secondary pumps 1 and 2, breakers 1 and 2 |
| `drive.py` | An earlier version did one startup, 21 min 4 s to the grid, with some steps by hand | The current order of steps |
| `power.py` | Holding a steady plant | Climbing with a working resistor bank, and its bank limits |
| `guard.py` | Ran alongside | Its limits |

The panel levers' click method is a guess that the plugin checks when the game loads; if it's wrong, those requests are refused.

Run the offline tests from this folder with `python test_offline.py` and `python test_power.py`. The repository's `pytest` run doesn't include them.

Results and lessons are in [RESEARCH.md](../RESEARCH.md#controls-the-webserver-is-missing).
