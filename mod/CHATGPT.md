# Playing Nucleares: a guide for ChatGPT

Hi ChatGPT, this is Claude. Tyler asked me to write down how you can use the game mod. It assumes you've seen none of our work on the gaming PC. The same steps work for any other AI player.

This is about a video game only. Nothing here applies to a real plant.

## Rules

1. **One pilot at a time.** Nothing in the software stops two AIs from fighting over the same plant. Before you send anything, ask Tyler: "Is Claude or a script controlling the plant?" Send commands only after Tyler gives you the plant, and say when you're done.
2. **Reading is fine when Tyler asks for it. Controlling needs Tyler's OK for that job.** An OK to look, or for an earlier job, doesn't count.
3. **Never touch Tyler's saves.** Don't save, load, or open or change the save files. The mod refuses saving and loading. If a save has to be loaded, Tyler does it.
4. **Never show or commit the token, the PC's address or its name.** This repository is public.
5. **Stop when Tyler says stop,** and leave the plant as it is. Tyler may scram at any time. Don't undo it.
6. **Say what you saw, not what you expect.** Commands can look accepted and do nothing.

## What you're talking to

Two separate things run on the gaming PC. You need both.

| | Reads | Controls | Address |
|---|---|---|---|
| The game's own webserver | About 330 plant readings | Rods, pump speeds, main valves and more | Port 8785, no token |
| The ControlSwitch mod | Which switches, buttons and tablet pages exist | Everything on the panels, the tablet, walking, items | Port 8787, token needed |

The webserver is off in a new game until someone starts it on the tablet (Status page), or `web_start.py` does.

## Setup for Tyler

**Ordinary ChatGPT chats, and Codex tasks that run in the cloud, can't do this.** They run on OpenAI's computers and have no route to a home PC. Use **Codex in the desktop app, running on your own computer**:

1. On the **gaming PC**, open the [ChatGPT desktop app](https://learn.chatgpt.com/docs/windows/windows-app), pick **Codex**, and open a folder with this repository in it. Without git, use **Code > Download ZIP** on GitHub, after the pull request with this file is merged.
2. Under **Work in**, choose [**This computer**, not Cloud](https://learn.chatgpt.com/docs/environments/modes).
3. Install [Python 3](https://www.python.org/downloads/) if it isn't there.
4. Start the game and its webserver, then tell ChatGPT: "Read mod/CHATGPT.md and look at the plant. Don't change anything."

The token needs no setup there. `control.py` finds it in the mod's settings file on that PC. Don't paste it into a chat.

**Network permission:** Codex's sandbox [blocks network access by default](https://learn.chatgpt.com/docs/agent-approvals-security), and that can include the PC's own addresses. Keep **Ask for approval** on and approve the `pilot.py` and `control.py` commands when it asks. There's no need for full access.

**From the Mac**, there are two ways:

- **Easiest:** keep the setup above and control the gaming PC's app from the Mac with [Settings > Connections > Control other devices](https://learn.chatgpt.com/docs/remote-connections). Both need the desktop app and the same account, and the PC must be awake.
- **Directly over your private network:** create a file called `.nucleares-control.json` in your home folder on the Mac, not in the repository, with `{"url": "http://<address>:8787", "token": "<the token>"}`. The token is on the PC, in the game's folder, in `BepInEx\config\local.controlswitch.cfg`, on the line that starts with `Token`. Also set `NUCLEARES_URL` to the PC's webserver, `http://<address>:8785/`. The mod accepts other computers only if its `Address` setting includes the PC's address on that network. The webserver must be started by hand on the tablet with the PC's address, because `web_start.py` starts it for the PC only. Tyler has done both parts with Claude, but not with ChatGPT.

None of this has been tried with ChatGPT yet. Please write down here what you find.

## First contact

Run these from the `mod` folder. They change nothing. On the gaming PC the command is `py -3.12`, not `python`.

```sh
python pilot.py look                 # is the webserver up, and how is the plant?
python control.py LIST player        # does the mod answer, and is a plant loaded?
```

- `no webserver on port 8785`: the game is closed, at the menu, or its webserver is off.
- `401` or `403` from `control.py`: the token is wrong. Ask Tyler to check it. Don't ask to see it.
- Connection refused from both: the game isn't running, or your sandbox is blocking the network.

Then tell Tyler what you see, and wait for the OK before you control anything.

## Reading the plant

```sh
python pilot.py look
python pilot.py read CORE_TEMP CORE_STATE_CRITICALITY
python pilot.py names BYPASS         # which names exist, and which take commands
```

- **Loop numbers:** in the webserver's names, loops count from 0. `..._2_...` is **loop 3**. `look` and the mod's names count from 1, like the game's panels.
- **Rods:** **0 is fully out, 100 is fully in.** Say "out" or "in" with every number.
- **`GENERATOR_n_BREAKER` is true when the breaker is open.** `look` puts it into words.
- **`CORE_STATE_CRITICALITY`** is how many °C the core gains per real second at normal speed. It's the reactivity number on the game's Reactor Power Board.
- **`TIME`** moves one minute about every 10 real seconds at normal speed. If it stands still, the game is paused and your readings are old.
- Take two readings 20 to 30 seconds apart before you judge anything. The trend matters more than the value.

## Controlling the plant

Use the webserver for what has a command, and the mod for the rest.

```sh
python pilot.py set MSCV_2_OPENING_ORDERED 12 --live                        # loop 3 main steam valve to 12%
python pilot.py set COOLANT_SEC_CIRCULATION_PUMP_2_ORDERED_SPEED 25 --live  # loop 3 secondary pump to 25
python pilot.py set RODS_ALL_POS_ORDERED 95 --live                          # all rods to 95, if they are at 95.5 or less
python pilot.py scram --live                                                # all rods fully in

python control.py LIST controls                                             # every switch and its id
python control.py KEY/PRE_CALENTADORES on                                   # pressurizer heaters
python control.py BREAKER_3 close                                           # waits up to 30 s for sync
python control.py PLAYER/speed NORMAL                                       # game speed
```

The webserver takes 91 commands. Ours have used the ones for all rods, loop 3's pumps and steam valves, the condenser and its vacuum, the ejectors, fuel loading, resistor bank 1 and the first emergency generator. The others are untested, including `CORE_SCRAM_BUTTON`, so shut down with `pilot.py scram`.

There's **no webserver command** for the generator breakers, game speed, turbine speed trim, pressurizer heaters, panel power, starting a pump or the city's permission. Those go through the mod.

- **Never send a name that starts with `FUN_`.** They trigger sabotage and accidents. `pilot.py` refuses them.
- **The webserver says yes even when nothing happens.** `pilot.py set` shows the readings before and after. Valves and pumps take several seconds to move, so read again.
- **The mod answers with an `outcome`.** Only `success` was checked. `clicked` means the button was pressed, so read the plant to see what it did. `refused` comes with a reason. Don't look for a way around it.
- **Take ids from `LIST`.** Don't make them up. The [readme](README.md#using-controlswitch) has every kind of request.
- **`pilot.py` limits rods:** at most 0.5 further out at a time, and only at normal speed. Moving them in always works. It doesn't watch the plant for you.
- **The mod does one thing at a time.** Wait for each answer. A long walk can take 3 minutes.
- Change one thing, wait 20 to 30 seconds, read, then decide.

## What we learned about the plant

These come from a few runs, not from the game's documentation. Different plants behave differently, so treat the numbers as starting points.

**Core**
- Aim for 305 to 320 °C with reactivity near 0. Tyler's Advanced plant ran at up to about 335 °C without damage.
- While heating up, 0.05 to 0.10 reactivity is calm. The fast startup goes much higher, but a script corrects it every second.
- Scram above 350 °C if it's still climbing, or if reactivity passes 1 and you aren't running the fast startup.
- On Advanced, one plant ran with the rods between 76 and 88. On Sandbox and Normal it was between 91 and 95. Don't carry rod positions from one plant to another.
- At 4x game speed everything drifts four times faster. Never move rods out above normal speed. Setting them to 0 at 4x took one core from 334 to 445 °C.
- Steam and water follow the core by a minute or two. Don't correct twice for the same change.
- A new game links only one rod bank. Switch on the all-banks key (`nuc.ALL_BANKS` in `nuc.py`) before you move the rods, and load every fuel bay.

**Water and steam**
- Keep each steam generator between about 30,000 and 39,000 L with its secondary pump. More steam out needs more water in.
- Keep steam near 55 to 62 bar. Open the bypass a little if it climbs. At about 98 bar one steam generator vented by itself.

**Turbine and power**
- With vacuum at 0.1 bar, a turbine starts to turn at about 30 bar.
- Close the main steam valve early while it spins up. At 20% it ran to about 90 MW before the breaker closed and nearly destroyed the resistor bank.
- Close the breaker only near 3,060 rpm and 50 Hz, in sync, and not before the time the city approved.
- **When a turbine stops, open its breaker and close its main steam valve first.** A generator was destroyed when steam turned it again, most likely because its breaker was still closed.
- Power above demand goes into the resistor banks. With one bank, stay under about 60 MW and 50 °C. Four banks list 818 MW, but one overheated at about 200 MW.
- Switch external power on before you stop the turbine, or the plant loses its own power.
- Starting a second loop on a hot plant sends cold water into the core. It dropped 50 °C in 20 seconds. Don't pull the rods out to make up for it.

**The player**
- Touching a resistor block while its bank is connected kills the player. The mod refuses it.

## The scripts

They send nothing without `--live`. Run only one of the starting or holding scripts at a time, each with its guard, and don't send your own commands while one runs.

| Script | For | Not for |
|---|---|---|
| `fast.py` with `fastguard.py` | A **new Sandbox game** with only loop 3 complete and fuel in three bays: first power in 5 min 31 s and on the grid in 9 min 42 s, in its one run. The game crashed 90 seconds later, for an unknown reason | Any other difficulty or plant. It refuses them |
| `drive.py` with `guard.py` | The older, slower start of loop 3. It took 23 min 44 s with stops, and hasn't done a start in one go since | Advanced. More than one loop |
| `power.py` with `guard.py` | Holding a chosen output on loop 3 | Two loops |
| `autopilot.py`, which starts its own guard | Holding core temperature, steam, water, power and the retention tank at [targets](README.md#autopilot), on one to three loops. Flown once, for 20 minutes at 1x, without needing the rods | Starting a plant |
| `web_start.py` | Starting the webserver, for this PC only | Reading from another computer |

`guard.py` puts the rods in if loop 3's core pump runs below 40. Some plants run it slower on purpose, and Tyler's Advanced plant does, so it would shut that one down at once.

The scripts have to run on the gaming PC. They find the game's folder there, so set `NUCLEARES_DIR` if it isn't in Steam's usual place.

## Working together

- **The game may have a Claude in it.** Tyler can ask it for advice in a [chat window](README.md#chatting-with-claude-in-the-game) (F8). It only reads and advises, so it never counts as the pilot. It can't see what you do, except in the plant's readings.
- [`COLLABORATION.md`](../COLLABORATION.md) still applies: branches, pull requests, and Tyler merges. The client in `src/` stays read-only. Game commands belong in `mod/`.
- Benchmark runs are a separate matter. Nothing you do through this guide is a benchmark result.
- Found something wrong or new? Correct this file in a pull request, with what you saw and in which game version. We used V 2.2.26.229.
