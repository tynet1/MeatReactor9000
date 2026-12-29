# Nucleares control mod

A small [BepInEx](https://github.com/BepInEx/BepInEx) mod that lets a program operate controls in the video game Nucleares that its webserver doesn't offer, plus the scripts that used it for a fast startup. It works on the game only.

## Read this first

- **The game's license forbids modifying it.** Tyler chose to accept that risk for this project. Decide for yourself before installing. See [terms](../RESEARCH.md#terms).
- **Back up your saves.** Requests act on the running plant and can damage it, and they can kill the player.
- The source names the game's own classes, fields and controls, found by looking at live objects and names while it ran. It contains no game code, and there are no game files or built plugins here.

The repository's [client](../docs/ADAPTER.md) in `src/` stays read-only and doesn't use anything in this folder.

## What's here

| File | What it does |
|---|---|
| `ControlSwitch.cs` | Plugin. Takes requests and carries them out one at a time |
| `AnyControl.cs` | Part of ControlSwitch: finds every control, item and tablet button and gives it an id |
| `Walking.cs` | Part of ControlSwitch: walks the player to a control or item |
| `ControlServer.cs` | Part of ControlSwitch: the same requests over HTTP |
| `ControlExplorer.cs` | Plugin. Read-only: writes the fields of live objects to a file |
| `ClaudeChat.cs`, `ChatMailbox.cs` | Plugin. A window in the game for chatting with Claude |
| `chat_helper.py`, `start-chat.cmd` | Carries the chat to Claude, with the plant's readings |
| `AutopilotPanel.cs`, `PanelState.cs` | Plugin. A window in the game for the autopilot |
| `autopanel.py`, `start-autopilot.cmd` | Starts and stops the autopilot and the hot startup for that window, and passes targets on |
| `build.ps1` | Builds the plugins |
| `nuc.py` | Shared webserver, mod and log code |
| `guard.py` | Separate safety process: puts the rods in when the plant leaves its limits |
| `web_start.py`, `city_answer.py` | Start the webserver, and read the approved time, through the tablet |
| `drive.py` | Takes loop 3 from cold to the grid |
| `fast.py`, `fastguard.py` | The fast startup of a new Sandbox game, and its own safety process |
| `hot.py` | A hotter, faster start than `fast.py`, with its own guard. Hands the plant to the autopilot |
| `fast_sim.py` | The made-up plant that the tests of `fast.py` and `hot.py` run on |
| `power.py` | Brings the running plant to a chosen output and holds it |
| `autopilot.py`, `autoguard.py` | Holds a running plant at targets you set, on every running loop, and its own safety process |
| `pilot.py` | Reads the plant and sends single commands to the webserver, for AI players and by hand |
| `CHATGPT.md` | Guide for ChatGPT and other AI players: setup, rules, commands and plant lessons |
| `stop-when-paused.py` | Stops the driver and guard when the game closes or is paused |
| `control.py` | Client for ControlSwitch, for AI players and by hand |
| `compare_scans.py` | Shows what changed between two ControlExplorer scans |
| `test_*.py` | Offline tests against a made-up plant |
| `wait_event.py` | Waits for an event in the fast startup's log |
| `run-2-notes.md` | Timeline and every command of the fast startup |

## Install and undo

1. Close the game and back up your saves.
2. Install BepInEx 5 for 64-bit Mono games (5.4.23.5 was used) in the game folder.
3. Build with `.\build.ps1 -Csc <path to csc.exe>`. The script's header says where to get the compiler.
4. Copy the DLLs into `BepInEx\plugins` and start the game.

If Windows blocks a file, remove it. Don't turn protection off for this.

To switch the mod off, close the game and rename `winhttp.dll` in the game folder. To remove it, delete the files BepInEx added.

## Using ControlSwitch

A request is one line, `<control> <state>`, sent one of two ways:

- **HTTP:** `POST http://127.0.0.1:8787/request` with the line as the body and the token in an `X-Token` header. The answer is the result as JSON. The token is made on first start, in `BepInEx\config\local.controlswitch.cfg`. Keep it secret.
- **File:** write the line to a temporary file in `BepInEx\ControlSwitch` and rename it to `request.txt`. The result appears in `BepInEx\ControlSwitch\results`.

Get ids from a list. Don't make them up:

| Request | Gives |
|---|---|
| `LIST controls` | Switches, levers, buttons, selectors, dials, keypads |
| `LIST things` | Items, part slots, doors, crane buttons |
| `LIST tablet`, `LIST backpack`, `LIST dialog` | What is on the open tablet page, backpack or confirmation window |
| `LIST text` | What the open tablet page says |
| `LIST player` | Where the player is, and what they hold and carry |

| Request | Does |
|---|---|
| `KEY/<id> on`, `LEVER/<id> off`, `TOGGLE/<id> on` | Sets a switch |
| `BUTTON/<id> press`, `TABLET/<id> press`, `BACKPACK/<id> press` | Presses a button |
| `SELECTOR/<id> 2`, `KNOB/<id> 40` | Turns a selector or dial |
| `ITEM/<id> press`, `PARTSLOT/<id> press`, `DOOR/<id> press` | Clicks a thing. The player must be close to items and slots |
| `GO/<any id> near` | Walks there, at the game's walking speed. `PLAYER/stop press` ends it |
| `PLAYER/tablet on`, `PLAYER/backpack on`, `PLAYER/speed FAST` | Opens the tablet or backpack, sets the game speed |
| `DIALOG/text <value>`, `DIALOG/accept press` | Answers a confirmation window, only one that a request opened |

These named controls have extra checks and should be used instead of the general ids:

| Control | States |
|---|---|
| `BREAKER_1` to `BREAKER_3` | `open`, `close`. Closing waits up to 30 seconds for the generator to be in sync |
| `RPM_1` to `RPM_3` (generator speed, one press) | `raise`, `lower` |
| `START_OPERATIONS` (needs the tablet's communications screen open, in English) | `request` |

`outcome` is `success`, `clicked` (pressed, but read the plant to see what it did), `no_change`, `refused`, `not_clicked`, `failed`, `unknown` or `error`, with the reason in `detail`.

**Refused on purpose:** saving, loading, multiplayer and difficulty; parts of a resistor bank that is still connected, because touching one kills the player; fuses and electrical panel boxes, whose state can't be read safely yet; and keypads with a decimal digit. The `Blocked` setting refuses more ids, for example for a benchmark run.

**Reaching it from another computer:** the server listens on this PC only until `Address` in the settings file is changed, for example to `127.0.0.1, <this PC's address on a trusted network>`. The token travels unencrypted, so use it only on a network you trust.

[`control.py`](control.py) sends requests from Python or the command line, on this PC or another one. Another computer has reached it over Tailscale.

### Fitting a resistor block

The bank must read disconnected (`_isConectado` false) before every press on a slot.

1. From the control room: `KEY/RESISTOR_01 off`
2. `GO/ITEM/<block> near`, then `ITEM/<block> press`: it goes into the backpack
3. `GO/PARTSLOT/<slot> near`, then `HATCH/<bank door> press`
4. `PLAYER/backpack on`, `BACKPACK/<block> press`, `BACKPACK/Take_in_hand press`
5. `PARTSLOT/<slot> press`
6. Walk away, close the door by hand (the mod can't yet), then `KEY/RESISTOR_01 on`

### Swapping the fuel

Done once, in a session that wasn't saved. Bay 1 was already selected on the fuel panel.

1. External power on: `KEY/SUMINISTRO_EXTERNO_EN_DISTRIBUCION on`. Without it, stopping the turbine cuts the plant's own power.
2. Rods to 100, then open the turbine bypass bit by bit. The core cooled from 309 to 60 °C in about 10 minutes.
3. `SELECTOR/SEL_NUC_REF_EXTERNO 1` drains the pool, `2` stops. It was drained from 150,000 to 70,500 L.
4. `SELECTOR/SEL_REACTOR_MODO 1` (shutdown), `BUTTON/AISLAR_COM_SELECCIONADO press` (piston up), `BUTTON/COM_ABRIR_ESCOTILLA press` (hatch open)
5. Tablet, `TABLET/TAREAS_OPERATIVAS press`: `Discard_fuel`, bay, waste bay, `Confirm`. Then `Insert_fuel`, bay, block, `Confirm`. Wait for the crane each time.
6. `BUTTON/COM_CERRAR_ESCOTILLA press`, then `SELECTOR/SEL_REACTOR_MODO 2` (nominal). The piston doesn't move in shutdown mode.
7. `BUTTON/REINTRODUCIR_COM_SELECCIONADO press` (piston down), then `SELECTOR/SEL_NUC_REF_EXTERNO 3` to refill and `2` to stop

### Moving the crane

`PLAYER/tablet on`, `TABLET/TAREAS_OPERATIVAS press`, `TABLET/Operate_crane_remotely press`, `TABLET/Turn_on press`, then for example `TABLET/Up press`. One press runs a whole movement, not a small step.

ControlExplorer works with files in `BepInEx\ControlExplorer`: `request.txt` holds a regular expression matched against object paths and component names, and the result is a `scan-001.tsv` file. A scan can make the game hitch.

## Chatting with Claude in the game

Used in the game since 2026-12-24. `ClaudeChat.dll` works on its own, with or without ControlSwitch.

1. On the game's PC, install [Claude Code](https://code.claude.com/docs/en/setup), run `claude` once and sign in with your Claude plan.
2. Install `ClaudeChat.dll` as above. Keep `chat_helper.py`, `nuc.py` and `start-chat.cmd` together in one folder.
3. Start the game and its webserver, then double-click `start-chat.cmd` and leave it open.
4. Press **F8** in the game, type, and press Enter. F8 closes the window. An answer that comes while it is closed shows for 20 seconds. `/new` starts over.

- **It only advises.** The helper reads the webserver and refuses to send commands, Claude runs without tools, and the plugin only shows the answer as text.
- **What Claude gets:** the last 12 questions with their answers, the current readings and how the main ones moved over the last ten minutes.
- **Its history:** put notes on your plant and what happened before in `plant-history.md`, next to the helper. Claude gets them with every question, and an edit counts from the next one. Git ignores the file.
- **Cost:** chats [count toward the plan's usage limits](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan). API keys in the environment are not passed on. `CHAT_MODEL` (default `opus`) and `CHAT_EFFORT` (default `low`) change the model.
- **Settings:** the key, the text size and how long answers show are in `BepInEx\config\local.claudechat.cfg`.

## Using the scripts

Python 3 only, no packages (3.12 was used). Keep the files in one folder on the game's PC, with the game open and its webserver started. Set `NUCLEARES_DIR` if the game isn't in Steam's standard folder, and `NUCLEARES_URL` if its webserver isn't on port 8785.

Nothing is sent to the game without `--live`. For a startup from a new game:

1. Run `py -3.12 web_start.py --live` to start the webserver, then `py -3.12 drive.py`. It lists what differs from the earlier startup.
2. Start `py -3.12 guard.py --live` in its own window and leave it running.
3. Run `py -3.12 drive.py --live`.
4. It asks the city for permission on the tablet, reads the approved time and writes it to `close-not-before`. If the answer isn't clear it waits: write the earliest `TIME_STAMP` (plant time in minutes) into that file yourself.

It refuses a plant it wasn't built for, unless you add `--any-plant`. It was built for one complete loop, loop 3.

A file named `stop` makes the driver send nothing more; the guard carries on. Remove leftover `stop`, `guard-tripped`, `guard-test` and `close-not-before` files before the next startup.

### Fast startup

For a new **Sandbox** game with only loop 3 complete and fuel in three bays. It refuses anything else, and a loaded save.

1. At the game's main menu, start `py -3.12 fastguard.py --live`, then `py -3.12 fast.py --live` in another window.
2. Start the new game and leave it alone. The script opens the tablet and starts the webserver by itself.
3. Back up your saves first, and save to an empty slot once it's on the grid. It never saves.

It runs at 4x only while the core has no fuel, and at 2x while the core is steady and the rods don't move. If the guard trips, the run is over. Before the next one, move `fast-run/guard-tripped` away.

### Hot startup

`hot.py` starts the same kind of plant as `fast.py`, with thinner margins: a brand-new Sandbox game with only loop 3 complete and fuel in three bays. It refuses loaded saves and anything else. **It hasn't run in the game yet.** On the made-up plant it is on the grid after 6 min 30 s, where `fast.py` needs 11 min 15 s; in the game `fast.py` took 9 min 42 s.

1. Keep `hot.py`, `fast.py`, `fastguard.py`, `drive.py`, `guard.py`, `nuc.py`, `web_start.py`, `autopilot.py`, `autoguard.py` and `pilot.py` in one folder.
2. At the main menu, run `py -3.12 hot.py --live`. It opens its guard in a second window.
3. Start the new game and leave it alone. A new game that is already open works too, if it is still cold.
4. When the plant has been steady on the grid for about a minute, it starts the autopilot and ends. If the autopilot refuses, it holds the plant itself and tries again.

What it does differently: the fuel goes in early, the core heats at up to 5 °C a second and soaks at 335 °C, vacuum is made before there is steam, and the game runs at 4x while the hot core soaks and the turbine spins up. Rods still come out at 1x only. Its guard puts the rods in above 368 °C, at a rise of over 8 °C a second, or when the resistor bank passes 55 °C.

A file `stop` in `hot-run` ends the run: rods in, valve shut, breaker open, and watched until the core is below 150 °C. After a real trip, delete `hot-run/guard-tripped` before the next run.

### Holding an output

`power.py 40 --live` takes over from `drive.py`, so don't run both. It also needs the guard.

### 1× cold-start benchmark

Use a fixed cold Sandbox save on the Windows game PC with only loop 3 complete, three fuel blocks still unloaded, and all breakers open. Back up the starting save and restore the same copy for each attempt. Use the exact XML filename from the game's `Player.log` in the command below. Set the saved game to 1× and arrange for a single pilot as described in [CHATGPT.md](CHATGPT.md).

1. At the main menu, start `py -3.12 fastguard.py --live` in one terminal.
2. In another terminal, run `py -3.12 fast.py --live --benchmark-save YOUR_SAVE.xml`, then load that save in the game. The driver starts the webserver if needed and checks the cold plant before startup.
3. Leave the controls alone. In `fast-run/fast-log-*.jsonl`, `FIRST_MEGAWATT` and `BREAKER_CLOSED` give the elapsed times. `BENCHMARK_PASSED` records the five-minute hold result. On a pass both scripts finish with the game running at its last settings. The startup driver controls the hold.

For another attempt, remove `fast-run/guard-stop` after the guard has exited. If a run fails, check both logs and the game before rearming. See the [benchmark protocol](../BENCHMARKS.md) for the scoring details. This mode has been tested against the offline game model.

### Autopilot

Holds a plant that is already on the grid, with one to three loops. It doesn't start one, and it never saves or loads. It has flown one three-loop plant twice. Try it without `--live` first: it then only says what it would do.

```
py -3.12 autopilot.py run            watch only
py -3.12 autopilot.py run --live     fly the plant; its guard opens in a second window
py -3.12 autopilot.py set steam 65   from another window, any time
```

You set targets, and it moves the controls that govern them. Without a target it holds what it finds when it starts. `power` starts as `hold`, so it never raises the output unless you ask.

| Target | Moves | Range |
|---|---|---|
| `core_temp` | All rods | 290 to 350 °C |
| `steam`, or `steam.1` to `steam.3` | Turbine bypass of each loop | 45 to 85 bar |
| `water`, or `water.1` to `water.3` | Feed pump of each loop | 30,000 to 39,000 L |
| `power` | Main steam valves of the loops on the grid | 15 to 400 MW in total, `demand` for the city's demand plus 5 MW, or `hold`: only down, when steam or the resistor banks need it |
| `tank` | Operational ejector | 700 to 1,800. It aims for 1,250 unless told otherwise |
| `pumps`, or `pumps.1` to `pumps.3` | Core (primary) pump of each loop | 15 to 100 %. It leaves them where they are unless you ask |
| `efficiency` | All of the above but the feed pumps and the ejector | 3 to 35 %, or `off`, which is the start setting |
| `speed` | The game speed ("Fast forward" in the F7 panel) | 2 or 4, the fastest it may go, or `off`, which is the start setting |

- **Your hands win.** Move a control and it lets go of that one, and keeps the others. `set` its target again to give it back, or `set <target> off` to take it yourself. With the rods in your hands, it warns when the core heats up past its target. Dials that are linked at the panel, or stand alike when it starts, are turned together; a target for one loop, such as `steam.2`, separates the bypasses. Three main valves turned together move about 18 MW a step.
- **Rods** come out only at 1x, by 0.5 at most, 45 plant seconds apart, and no more than 3 points past where it took them, or past the last place where the core factor showed that the core stands still. Setting `core_temp` again allows 3 more. It starts with steps of 0.05, doubles them up to 0.2 while the core stands still far below its target, and learns how strong they are, because that differed about a hundredfold between plants.
- **It holds back** (no rods out, no more power) during a new alarm, poor vacuum, or after a coolant pump changes. It takes at most 40% of the listed resistor capacity, and gives up power when a bank passes 45 °C.
- **Bypasses and feed pumps** move by at most 5 points at a time. When a flight starts far from its targets, or the steam or water runs away, they take steps of up to 15. It doesn't take over while a steam generator is over 90 bar.
- **Core pumps** change at 1x only: at most 5 points at a time while the flow is probably at its limit, 2 below that, 20 plant seconds apart, and 1 every 40 seconds once the flow falls. They wait while the core drifts. Pumps of 4,500 bring the same flow from 100% down to 27%, and less below that. So it stops at 28% and goes lower only if you set the target once more. When the core then heats up, it brings them back to full flow by itself, unless you moved them by hand. Going from 16 to 10% at once took one core up 9 °C.
- **Efficiency** is electric power for the reactor's heat, like the THERMAL EFFICIENCY gauge on the FUEL panel. The webserver doesn't report the heat, so the number is an estimate from the steam flow. It matched two readings of the game's own screen within 3%, both with the core pumps at 100. Leave it off if you want the loops on bypass.
- **An efficiency target may change your other targets.** Steam that goes through a bypass makes no power. So it closes the bypasses step by step, lowers the core towards 300 °C by 2 °C at a time while much steam still goes past the turbines, stops cooling it when the steam falls 3 bar under its target, slows the core pumps as long as the flow stays full, raises the steam targets to 78 bar at the most, and then raises the power as far as the resistor banks allow. Water and the tank stay as they are. While efficiency is under its target, it also keeps the power from going down to a lower target set before. A target you set after switching it on stays fixed, and `off` puts yours back. It needs `core_temp` and `steam`, works at 1x only and takes an hour or more. The panel marks what it changed with "(auto)", and the line at the top says what it is doing.
- **At 2x and 4x** it holds everything but can't pull the rods. It says so when the core is 1.5 °C under its target, and at 3 °C it asks the guard to set 1x.
- **Core factor.** Without xenon the core stands still while `CORE_FACTOR` is between two edges, about 2.97 and 3.30 at 311 °C, and moves by several degrees once it is past one. Fuel use lowers the factor by about 0.1 an hour on the plant clock. So while there is no xenon the autopilot sets the rods by the factor: between the edges at the target, just outside them to move the core. It corrects the edges and the strength of the rods by what the core does, once it has moved by half a degree, and tries an edge again that it learned too narrow. At 2x and 4x it goes to 1x shortly before the core would sag, sets the rods, and speeds up again. With xenon the factor was 32 to 190 in our recordings and says nothing here, so it steers by temperature as before. First live flight on 2026-12-28: 45 minutes within half a degree, two thirds of the time at 4x.
- **Fast forward** (`speed`) needs the mod. After 20 calm seconds it goes to 2x or 4x: core near its target and level, steam and water steady, banks cool, core pumps and efficiency where you want them. It goes back to 1x by itself for a new alarm, a drifting plant, a hot bank, a turbine that changes, or rods that have to come out, and then speeds up again. With xenon, the rods then aim 1 °C above your core target, because the core sags at speed. The panel says why it waits. If you change the game speed yourself, or the game does, the speed is yours until you set `speed` again; a pause doesn't count. It goes back to 1x when it stops. First live flight on 2026-12-27: 45 minutes, 6 times to 4x, no alarms.

**The guard** puts the rods in above 370 °C, 215 bar or a rise of 2 °C a second, when a coolant pump fails, integrity falls, a steam generator is under 15,000 L or over 97 bar, or a resistor bank is over 60 °C. Then it switches external power on, shuts the main steam valves and opens the breakers. Without a shutdown, it takes a slowing turbine off the grid before its generator breaks. It also opens the vent of a steam generator over 95 bar, unless that holds less than 20,000 L, and shuts it again under 80 bar. The game sounds its alarm at 100 bar, and damage starts at 105. The vent command is untried in the game; if it does nothing, the shutdown at 97 bar still works.

**When it stops:** `autopilot.py stop` sends nothing more and leaves the plant at its last settings. If the autopilot crashes, the guard goes to 1x and keeps watching until you move a control. If the game closes, reading simply fails, and if another save is loaded both end without sending anything. If the guard dies, the autopilot ends. After a trip, delete `autopilot/tripped` before the next run.

**In the game:** `AutopilotPanel.dll` adds a window for all of this.

1. Install the plugin as above. Keep `autopanel.py`, `autopilot.py`, `autoguard.py`, `nuc.py`, `pilot.py` and `start-autopilot.cmd` in one folder.
2. Start the game and its webserver, then double-click `start-autopilot.cmd` and leave it open.
3. Press **F7**. Up and Down pick a line, Left and Right change it, Enter sends it, and Delete makes that line's controls yours. Flying needs a second Enter.

**Hot startup:** if `hot.py` is in the same folder, the panel has a line for it while the autopilot is off. It is for a new Sandbox game only. Turn it to `fly` and press Enter twice. The line at the top shows how it goes and what it needs. `stop` puts the rods in, and it stays until the core has cooled. The panel only starts and stops it; `hot.py` checks the plant and hands it to the autopilot by itself.

While the panel is closed and the autopilot runs, a line at the top of the screen shows it. The autopilot and its guard run in windows of their own, so they go on if the game's panel or its helper stops. The key, the text size and the status line are in `BepInEx\config\local.autopilotpanel.cfg`.

Run it on the game's PC, because the guard needs the mod there. Don't run `power.py`, `drive.py`, `guard.py` or another AI player at the same time.

## What has been tested

In the game, on V 2.2.26.229:

| Works | Not working or not proven yet |
|---|---|
| Starting the webserver from the tablet, with its confirmation window | |
| Key switches, push buttons, selectors, doors, the elevator, a dial | The buttons on the crane's hanging remote: use the tablet |
| Opening and closing the tablet and backpack, and all allowed tablet pages | Hand valves and transformer levers: their state doesn't read reliably |
| Walking between the control room and the resistor bank, and opening and closing its door | |
| Picking up items, fitting resistor blocks, the camera keypad (read it back: 1 of 7 entries didn't take), the crane from the tablet, game speed, swapping the fuel, the fuel keypad | Fuses, panel boxes and filler caps: refused for now |
| Breaker 3, core pumps 1 and 3, secondary pump 3, pressurizer heating, external power, panel power levers, Start Operations | Breakers 1 and 2. RPM is used by the startup, but wasn't checked separately |

| Script | In the game | Offline only |
|---|---|---|
| `drive.py` | A new game to the grid without hands in 23 min 44 s, stopped and fixed three times on the way | A start in one go with this version |
| `fast.py`, `fastguard.py` | One start in one go: first power 5 min 31 s, on the grid 9 min 42 s | Every safety trip, and stopping after a game crash |
| `hot.py` | | Everything |
| `pilot.py` | | Everything |
| `autopilot.py`, `autoguard.py` | On 2026-12-26, 20 minutes at 1x on three loops: refilled the steam generators by 4,000 to 7,000 L, held steam and the tank, and handed back. The core stayed within 1.1 °C by itself. The same evening, over 20 minutes on stronger fuel and bigger pumps, at 1x and 4x, with new targets from the panel: power went from 340 to 103 MW, and the core stayed between 317 and 322 °C. Core pumps from 100 to 15%, and efficiency from 2 to 14% at about 400 MW, with an early version and partly by hand | A guard shutdown, efficiency changing the steam, core and power targets, and bringing slow core pumps back up |
| `power.py` | Holding 40 MW, and 20 MW. An earlier version climbed from 24 to 40 MW in 20 minutes | The climb in this version |
| AutopilotPanel and `autopanel.py` | The window, starting a flight and changing targets | Stopping, giving a control back, and what the panel says after a trip |
| ClaudeChat and `chat_helper.py` | The window, answers from Claude in 3 to 5 seconds, live readings and the history file, and the player stays still while typing | How trends and errors are handled |
| `guard.py` | Put the rods in at 371 °C, and linked rod banks that didn't follow | Its watch on loops 1 and 2 |

Run the offline tests from this folder with `python test_offline.py` and `python test_power.py`, and likewise `test_autopilot.py`, `test_autopanel.py`, `test_fast.py`, `test_hot.py`, `test_pilot.py` and `test_chat.py`. The repository's `pytest` run doesn't include them.

Results and lessons are in [RESEARCH.md](../RESEARCH.md#controls-the-webserver-is-missing).
