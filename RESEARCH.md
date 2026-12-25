# Research: Nucleares interface and libraries

Findings for [issue #1](https://github.com/tynet1/MeatReactor9000/issues/1), checked 2026-12-21.

Findings come from published pages and from reading other projects' source, except for the [live results](#live-results), which this project measured. The checks still needed are at the end.

## Summary

- The game has a built-in local webserver that returns plant state over HTTP, including a batch read that returns many variables in one request. That is enough to design a read-only adapter.
- Recommendation: write a small HTTP client of our own in Python instead of depending on an existing library.
- Use a difficulty below Advanced for the first benchmarks. Another project reports that Advanced randomizes part of the core model.
- A reloaded save gives a near-identical start, not an exact replay. With the reactor running, two loads stayed close but drifted slightly apart, so live comparisons need repeated trials.

## Game

| Item | Finding | Source |
|---|---|---|
| Latest version found | V 2.2.26.227, 13 December 2026 | [SteamDB](https://steamdb.info/patchnotes/27367321/) |
| Recent major update | 25 November 2026: Playground and Advanced modes, rebuilt interface | [SteamDB](https://steamdb.info/patchnotes/26907916/) |
| Platform | Windows; no headless mode found | [Steam](https://store.steampowered.com/app/1428420/Nucleares/) |
| Saves | `%USERPROFILE%\AppData\LocalLow\Aerilian\Nucleares\Savegames`; each save is an `.xml` plus an `.xml.sqlite` file, copy both | [Steam FAQ](https://steamcommunity.com/app/1428420/discussions/4/4027969835239431892/) |

The game is patched often, and the December patches changed plant behavior. Every run must record `GAME_VERSION`, and results from different versions should not be compared.

## Webserver

Started in game from the tablet: Status, then "Start webserver". The developer calls it experimental ([developer's page](https://nuclearesgame.blogspot.com/2023/11/webserver.html)).

- **Address:** the developer's 2023 page says port 8080. Current community clients use `http://localhost:8785`. Make it configurable and default to 8785.
- **Read one:** `GET /?variable=CORE_TEMP` returns plain text.
- **Read many:** `GET /?variable=WEBSERVER_BATCH_GET&value=<patterns>` returns JSON with a `values` object. Patterns are comma-separated and accept `*`.
- **List variables:** `WEBSERVER_LIST_VARIABLES` and `WEBSERVER_VIEW_VARIABLES` are reported by a [Steam user](https://steamcommunity.com/app/1428420/discussions/6/4027969835239457287/). NuCon uses the first one and also names `WEBSERVER_LIST_VARIABLES_JSON`.
- **Write:** `POST /?variable=NAME&value=VALUE` with an empty body, as used by auto_nuke. **Out of scope for the read-only adapter**, which must only ever send GET.

### Coverage

nuclearesOA-API's schema lists 276 fields: core, control rods, primary and secondary coolant, steam generators, turbines, condenser, chemistry, fuel, resistor banks, power and weather. Useful for this project:

- Run identity: `GAME_VERSION`, `GAME_DIFFICULTY` (-1 Apprentice, 0 Easy, 1 Normal, 2 Advanced, per auto_nuke; a Sandbox game also read 0)
- Freshness: `TIME_STAMP`, `TIME`, `TIME_DAY`, `GAME_SIM_SPEED` (auto_nuke treats 0 as paused)
- Scoring candidates: `GENERATOR_n_KW`, `POWER_DEMAND_MW`, `CORE_INTEGRITY`, `CORE_WEAR`, `ALARMS_ACTIVE`

No profit or money variable turned up in the sources read. `BENCHMARKS.md` proposes profit as a metric, so check the live variable list before relying on it.

### Parsing traps

- Some locales return decimal commas (`62,3`).
- Booleans are `True`/`False` text in single reads. Missing values can be the text `null`. Batch values can be JSON encoded as a string.
- `GENERATOR_n_BREAKER` is true when the breaker is **open** (not connected).
- `CORE_STATE_CRITICALITY` is a temperature trend: about how many °C the core gains per real second at normal speed. The game's Reactor Power Board on Advanced calls the same number reactivity; one comparison matched.
- Under Wine/Proton, a localhost-only server was found listening on IPv6 only.
- The game clock moves backwards when a save is loaded, so treat that as a new run.

## Libraries

| Project | Language | License | Last commit seen | Notes |
|---|---|---|---|---|
| [NuCon](https://git.dominik-roth.eu/dodox/nucon) | Python | MIT, declared in `pyproject.toml` only; no license file | 2026-03-15 | Reads and writes, defaults to port 8785, supports batch reads. States compatibility with V 2.2.25.213, which predates the November update. Its requests set no timeout. Includes a simulator that needs a trained model. |
| [LibNuclearesWeb](https://github.com/ggppjj/LibNuclearesWeb) | C# | MIT | 2025-05-26 | Self-described work in progress. References about 46 variable names and fetches one per request. |
| [nuclearesOA-API](https://github.com/Marcinosky/nuclearesOA-API) | Python | No license file | 2025-09-14 | Forwards a full batch read to a cloud API for a GPT assistant. Its `variables.json` is a good reference for names. |
| [auto_nuke](https://github.com/Eden7600/auto_nuke) (new lead) | Elixir | No license file | 2026-12-12 | Plays the game automatically. The most current evidence of how the API behaves. |
| [nucleares-eva-dashboard](https://github.com/chenshaoju/nucleares-eva-dashboard) (new lead) | TypeScript | MIT | 2026-12-17 | Read-only, polls a batch read every second. Includes a mock webserver and a sample feed. |

Without a license there is no permission to reuse code, so treat nuclearesOA-API and auto_nuke as references only. NuCon and the MIT dashboard are the best places to borrow from, keeping their attribution. Ask NuCon's author to add a license file before copying a substantial part of it. The dashboard's sample feed is demo data, so our test fixtures should come from a real capture.

NuCon is the closest fit and the fallback if our own client proves harder than expected. We still prefer our own because the read path is a couple of GET requests, a client with no write code cannot change the game by accident, and we need timeouts and freshness checks that NuCon lacks.

## Reproducibility

- auto_nuke's [core model notes](https://github.com/Eden7600/auto_nuke/blob/main/lib/auto_nuke/core_model.ex) say Advanced uses random iodine and xenon lifetimes, while lower difficulties use fixed ones. Those notes cover only the core model. Weather, demand and events may still vary.
- No random seed setting was found.
- `FUN_*` variables trigger events such as pump jams after an in-game confirmation. They could make repeatable scenarios later, but they are writes, so not before v0.4.

If replays diverge, compare models on recorded observations first (already planned for v0.3), and use repeated trials with reported spread for live play.

## Terms

The [game's license agreement](https://store.steampowered.com//eula/1428420_eula_0) limits use to personal, non-commercial purposes and forbids decompiling or modifying the game. No clause on automation or benchmarking was found. This is a reading, not legal advice.

- Do not decompile the game. auto_nuke's formulas came from decompiled code, so do not copy them.
- Ask the developer before anything commercial, or if the public leaderboard (v0.7) raises doubts.
- **Modding:** on 2026-12-22 (UTC) Tyler decided to try a small mod for the missing controls, and later to publish it in [`mod/`](mod/README.md), accepting the license risk. The developer's [pinned post](https://steamcommunity.com/app/1428420/discussions/6/4027969835239450537/) says modding is at the user's own risk, but the license still forbids modifying the game. The controls were found by looking at live objects while the game ran, not by decompiling. No game files are in this repository.

## Live results

Checked on 2026-12-22 with this project's client, from another computer on the same private network.

| Question | Result |
|---|---|
| Version and difficulty | V 2.2.26.229, difficulty 1 (Normal) |
| Port | 8785 |
| Reachable from another computer | Yes, with no relay needed |
| Readable variables | 330 names in `WEBSERVER_LIST_VARIABLES` |
| Batch format | JSON with `values` and `errors` objects; numbers and booleans are real JSON types |
| `TIME_STAMP` | Whole game minutes (549 at 09:09), ticking about every 10 real seconds at speed 1 |
| Decimal separator | Point on this PC. Single reads are rounded slightly more than batch reads |
| Text variables | Some become numeric codes in a batch, such as `CORE_STATE`; some state text is in Spanish |
| Money, profit or save slot | No variable name mentions any of them |
| Median read time | 72 ms for 325 variables, 14 ms for a 15-variable batch |

The batch was read with name prefixes, not a bare `*`, to avoid matching `FUN_IS_ENABLED`. Captured data is kept off this public repo.

**Pause:** `GAME_SIM_SPEED` is 0 and `TIME_STAMP` stops. In the first one-minute recording the speed also switched between 1 and 0 in 17 of 60 readings, for a reason we don't know.

**Alarms:** `ALARMS_ACTIVE` gives the same text in single and batch reads, such as `PRESSURIZER - PRESSURIZER HIGH PRESSURE`. Several alarms come as one line, separated by a comma with no space: `TRANSFORMER ROOM - NO RESISTOR BANK,TRANSFORMER ROOM - RESISTOR BANK OVERHEATED`.

**Loading a save:** the server stops answering for about 10 to 15 seconds.

### Does a reloaded save repeat?

**For a shut-down reactor, yes, over 18 game minutes.** The same save was loaded twice on Normal and left alone, and 14 variables were compared at the first reading of each game minute.

- Both runs started from identical values, and 13 of the 14 variables matched at every minute. Twelve of those never changed in either run.
- Core temperature matched at all 19 points. Core pressure matched at 18; the one difference fits readings landing at slightly different moments, and it was gone a minute later.
- The same alarm appeared at the same game time in both runs.

**For a running reactor, closely but not exactly.** A save making about 24 MW, with demand at 20 MW throughout, was loaded twice and left alone. 325 variables were compared at the first reading of each game minute, over 31 readings (13:12 to 13:42, about 5 real minutes).

- 286 variables matched every time, but 283 of those never changed. The other 39 differed at least once.
- The runs tracked closely for about four real minutes. Then the pressurizer heater fired one extra burst in the first run, and core pressure stayed about 2 bar (1.3%) apart until that run ended.
- Reading times don't explain this: shifting one run by up to 4 seconds doesn't remove the gap, and the runs shared few exact pressure values.

| Variable | Exact matches of 31 | Largest difference |
|---|---|---|
| `CORE_PRESSURE` | 2 | 2.15 bar |
| `CORE_TEMP` | 2 | 0.19 °C |
| `GENERATOR_2_KW` | 1 | 69 kW of about 23,600 |
| `CORE_WEAR` | 30 | 0.3, only just after loading |
| Pressurizer temperature | 1 | 1.09 °C |
| Steam generator water | 0 | 8.1 L of about 35,600 |

What this suggests for live comparisons:

- Run each model several times per save and compare averages. Don't read a pressure difference of about 2 bar as skill.
- Start scoring about 30 seconds after a load. Core coolant flow read as low as 0 just after loading and took about 15 seconds to recover.

These are one pair of runs in each state, on Normal. The usual spread, longer stretches, changing demand or weather, and Advanced difficulty are all unmeasured.

### Starting the reactor through the webserver

At Tyler's request, the reactor was started once by sending commands to the webserver, outside this repository's read-only client. It reached a steady 24 MW. These steps had no matching command in the game's own list and were done by hand:

- Pressurizer heating and thermostat
- Switching on the core and secondary circulation pumps (their speed can be set remotely)
- Closing the generator breaker
- Requesting to start operations in the tablet's communications app, which may not be required

[Later that night](#controls-the-webserver-is-missing) a mod added most of these.

The server answers 200 even when a command does nothing, so any future control code must read back the result. `PRESSURIZER_HEATERS_ON` kept reading true after the heating was turned off by hand.

### Controls the webserver is missing

No webserver command was found for the controls below. "Works" means the [mod](mod/README.md) operated that control in the running game on V 2.2.26.229.

| Control | With the mod |
|---|---|
| Core and secondary circulation pumps on and off | Works on core pumps 1 and 3 and secondary pump 3; the others are untried |
| Pressurizer heating and thermostat | Works |
| Generator breakers | Works on breaker 3, open and close; 1 and 2 are untried |
| External power supply switch | Works |
| Panel power levers, off in a new game | Works |
| Generator RPM raise and lower | In the script for the hands-free start below; not checked separately |
| Start Operations in the communications app | Works |

On 2026-12-23 the mod was extended to nearly everything else a player touches: the webserver's own start button, the tablet, switches, selectors, keypads, doors, walking, items and the crane. It fitted resistor blocks and swapped a fuel block without hands. The [mod's readme](mod/README.md#what-has-been-tested) lists what works and what doesn't.

- **Resistor bank slots are deadly while the bank is connected.** Touching one killed the player. The control room switch `RESISTOR_01` disconnects the bank, and a slot touched after that did no harm.
- **The repair robot's resistor bank job is locked** behind a one-time 50,000 prestige points, plus 1,500 for each start.
- **"Continue" doesn't always load the newest save.** Load the save by name.
- **A new game links only one rod bank.** An order for all rods moves that bank alone until the all-banks key is on.
- **Stopping the turbine cuts the plant's own power** until a small backup diesel starts, unless external power is on first.
- **The secondary pump can fail on a long unattended run.** Loop 3's blew after more than a day of plant time, with earlier alarms unanswered. The cause isn't known.

### Fast startup in a new game

On 2026-12-22 a new Normal game was taken from cold to the grid through the webserver and mod 0.5.0, at normal game speed. This was one run.

| Milestone | Time from the first command |
|---|---|
| Fuel loaded | 6 min 35 s |
| Reactor running | 6 min 42 s |
| Turbine turning | 13 min 8 s |
| On the grid, in sync | 21 min 4 s |

It then held 23.7 to 23.8 MW for five minutes with no alarms. The core peaked at 316 °C and 166 bar. The first startup took about 26.5 minutes from its first command, with panel and external power already on.

Hands were needed for eight panel power levers, Start Operations, and the last few rpm on the generator. A breaker closed by hand out of sync cost the generator about 4% of its condition. It was reopened, and the mod made the lasting close.

What we learned about control:

- **A new game starts on emergency generator 1.** External power reads 0 kW after its switch is on, until that generator is set to automatic.
- **Pumps switched on while their panel has no power don't start later.** Switch them off and on again.
- **A pump recovers slowly.** Switching secondary pump 3 off for 2 seconds cost about a minute of reduced flow.
- **The turbine started turning at about 30 bar,** with its main steam valve throttled to 20%.
- **Sync:** the pointer is the light on the synchroscope's ring. A close at the top, at 3061 rpm, turned the sync light green both times and cost no generator condition.
- **The main steam valve takes whole numbers only.** Each 1% is about 5.9 MW, so 3% gives 17.7 MW and 4% about 23.7 MW.
- **Rods are very strong.** Moving from 93 to 92 with the core at 297 °C raised it to 330 °C in 27 real seconds at 4x game speed.

### First start without hands

On 2026-12-23 a new Sandbox game went from cold to the grid through the mod and the webserver only, in 23 min 44 s from the first command. Nobody touched the game. It wasn't one clean run: the scripts were stopped and fixed three times.

- **Rod banks:** this plant had three, and the script waited for nine.
- **Fuel:** its core has three bays. With one block it didn't start; with three it started at rod position 96.
- **Overheating:** with three blocks a rod step does about three times as much. The core reached 371 °C, and the separate guard script put the rods in. Core integrity stayed at 100%.

It then ran for five minutes without alarms, between about 17 and 24 MW, because the steam valve only takes whole percents. `drive.py` has not done a start in one go since. The faster script below has.

An earlier try, on a plant with three complete loops and nine fuel bays, loaded one block and the core didn't start. The number of blocks is the likely reason. `GAME_DIFFICULTY` read 2 there and the tablet's checklist said Advanced. It read 0 in the Sandbox game above, so 0 doesn't always mean Easy, and 1 in the 2026-12-22 Normal game. The two start times come from different modes and plants, so don't compare them directly. Plants differ between new games, so a benchmark should compare AI players on the same save.

### Power within 10 minutes

On 2026-12-25 (UTC) `fast.py` took a new Sandbox game with three fuel bays to the grid in one go. Tyler had asked for power within 10 minutes. The startup was hands-free, and Tyler fitted resistor banks meanwhile. This was one run.

| Milestone | Real time since the new game appeared |
|---|---|
| Fuel loaded | 1 min 43 s |
| Reactor running | 1 min 49 s |
| Turbine turning | 5 min 25 s |
| First megawatt | 5 min 31 s |
| On the grid, in sync | 9 min 42 s |

- **4x game speed heated the pressurizer four times as fast,** which saved about two minutes. It was used only while the core had no fuel.
- **Rods were set by the heating rate that was wanted,** not by fixed positions. The core peaked at 314 °C, and reactivity at 2.94.
- **What took longest:** 3 min 36 s from the reactor running to the turbine turning, then about 3 minutes to bring the turbine up to speed.
- **Limits it came near:** resistor bank 1 took up to 52 MW and reached 47.6 °C. The guard stops the run at 50 °C.

The game crashed about 90 seconds after the breaker closed, with the plant steady at 24 MW. It was a memory access error in one of the Unity engine's worker threads, with no errors logged before it. The cause isn't known; a bug in the game or the engine is the most likely, but the mods can't be ruled out. The plant hadn't been saved.

### What an Advanced plant showed

On 2026-12-24 Tyler started an Advanced plant by hand while the readings were recorded.

- **Rods sat much further out** than on Sandbox or Normal: 76 to 88, against 91 to 95.
- **Rod steps were weak and slow.** At normal speed, one more point out added a lasting reactivity of about 0.01. Most of each step's jump faded within about 30 seconds.
- **Rods fully out at 4x speed** took the core from 334 to 445 °C. It shut down with integrity at 100.
- **A generator was destroyed** when steam turned its stopped turbine again. The likely cause is that its breaker was still closed.
- **Starting a second loop** on the hot plant dropped the core by 50 °C in 20 seconds. Both turbines then ran on the grid, at up to about 237 MW.

### Resistor bank limit

The bank burns whatever is generated above demand. Bank 1 reads 90 MW of capacity, but it failed on 2026-12-22 with about 74 MW going into it, when total output reached 100.5 MW.

- Capacity fell from 90 to 68, 34 and then 0 MW in about 90 seconds. That matches losing its four 34 MW blocks one at a time.
- The first drop came with the bank at only 62 °C, before the overheat alarm at 73.6 °C.
- Backing off by one step was not enough. Output has to go below demand at the first drop.
- The in-game repair bot restored the bank, but the player has to refit its resistor blocks.

On 2026-12-23, with two new blocks, it took 22 MW at 34 to 36 °C for several minutes, at 40 MW total output, and kept its 68 MW capacity. On 2026-12-24 one bank took about 89 MW for a short time and lost capacity, and four banks, listed at 818 MW, saw the first one overheat at about 200 MW. The game lists 400 MW as this one-loop plant's maximum, so without more banks or demand it can't get close to that.

## Live checks still needed

1. Repeat the running-reactor reload several more times, and for longer, to measure the usual spread.
2. See what `TIME_STAMP` does at midnight.
3. Repeat the fast startup to see whether the time and the crash repeat, then start an Advanced plant and one with three loops.
4. Find how much more than 22 MW the resistor bank can hold.
5. Find out how fast the game can run with control scripts attached. 2x and 4x worked apart from the rod move above.
