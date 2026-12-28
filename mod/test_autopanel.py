"""Offline checks of autopanel.py: what the panel in the game shows, and what its commands do."""
import contextlib, json, os, pathlib, tempfile, time
import autopanel, autopilot
from autopilot import ALIVE, GUARD_ALIVE, LAST, STATUS, STOP, TARGETS, TRIP, WATCHING

failed = False


def check(name, ok, show=""):
    print("ok   " if ok else "FAIL ", name, show)
    global failed
    failed |= not ok


STATE = {"live": True, "core": 325.4, "tank": 1100, "mw": 381.2, "yours": {}, "recent": ["Bypass 1 52 to 53"], "loops": {str(i): {"steam": 70.0 + i, "water": 32600.0, "core_pump_order": 100.0} for i in (1, 2, 3)},
         "efficiency": 2.0, "targets": {"speed": "off", "efficiency": "off", "core_temp": 325.0, "tank": 1250.0, "power": "hold", **{f"steam.{i}": 71.0 for i in (1, 2, 3)}, **{f"water.{i}": 30000 for i in (1, 2, 3)}, **{f"pumps.{i}": 100.0 for i in (1, 2, 3)}}}

with tempfile.TemporaryDirectory() as d:
    folder, box = pathlib.Path(d) / "auto", pathlib.Path(d) / "box"
    folder.mkdir(); box.mkdir()
    autopilot.FOLDER = folder  # set_target writes there
    started = []
    p = autopanel.Panel(folder, box, start=started.append)
    now = lambda name: (folder / name).write_text(str(time.time()))
    status = lambda **more: autopilot.write_json(folder / STATUS, {**STATE, "t": time.time(), **more})
    row = lambda key: next((x.split("|") for x in p.lines() if x.startswith(f"row={key}|")), None)
    head = lambda: next(x for x in p.lines() if x.startswith("head="))

    check("off: only watch and fly, and watch comes first", row("run")[4:] == ["watch,fly", "0"] and not row("core_temp"), row("run"))
    check("a target while it is off is refused", "Start" in p.command("core_temp 320"))
    p.command("run fly")
    check("fly starts it live, once", started == [True] and p.mode() == "starting" and "Not possible" in p.command("run fly") and started == [True])
    (folder / LAST).write_text("not taking over: the game is paused")
    check("a refused start shows why", p.mode() == "off" and "paused" in head(), head())
    p.command("run watch")
    now(WATCHING); status(live=False)
    check("watching is shown as such", started == [True, False] and "sends nothing" in head())
    (folder / WATCHING).unlink(); now(ALIVE); status()
    status(need="go to 1x. The core is below its target")
    check("  what it needs from you is in the line at the top", "FLYING. Needs you: go to 1x" in head(), head())
    status(doing="cooling the core, next 317 C", efficiency=9.1, targets={**STATE["targets"], "efficiency": 30})
    check("  and what it does for the efficiency", "FLYING. Efficiency 9.1 of 30: cooling the core, next 317 C" in head(), head())
    status(speed=1, waits="the rods just moved", targets={**STATE["targets"], "speed": 4})
    check("  and why fast forward waits", "FLYING. Fast forward waits: the rods just moved" in head() and row("speed")[2:] == ["1", "4", "off,2,4", "2"], (head(), row("speed")))
    status()
    check("flying: every target has its row", "FLYING" in head() and all(row(k) for k in autopanel.CHOICES) and row("run")[4] == "stop")
    r = row("steam")
    check("  readings of all loops, and the choice in force", r[2:4] == ["71 / 72 / 73", "71"] and r[4].split(",")[int(r[5])] == "71", r[:4])
    check("  efficiency is off unless you ask, and shows an estimate", row("efficiency")[2:4] == ["about 2", "off"] and row("efficiency")[5] == "0" and row("pumps")[2:4] == ["100 / 100 / 100", "100"], row("efficiency")[:4])
    status(changed=["steam.1", "steam.2", "steam.3"])
    check("  a target that efficiency changed is marked", row("steam")[3].endswith("(auto)") and "auto" not in row("water")[3], row("steam")[3])
    status()
    check("  power starts at hold", row("power")[4].split(",")[int(row("power")[5])] == "hold")
    check("  every row has six parts", all(x.count("|") == 5 for x in p.lines() if x.startswith("row=")))
    p.command("core_temp 330")
    check("a target reaches the autopilot", json.loads((folder / TARGETS).read_text())["core_temp"]["value"] == 330)
    p.command("water off")
    check("off gives it back", json.loads((folder / TARGETS).read_text())["water"]["value"] == "off")
    for bad in ("core_temp 999", "core_temp 325.5", "rods 0", "power 10", "run live", "steam.1 70", "", "FUN_X 1"):
        before = (folder / TARGETS).read_text()
        p.command(bad)
        check(f"refused: {bad!r}", (folder / TARGETS).read_text() == before and len(started) == 2)
    status(yours={"RODS_ALL_POS_ORDERED": "it was moved"})
    check("a control you moved is shown as yours", row("core_temp")[3] == "yours")
    status(yours={"STEAM_TURBINE_1_BYPASS_ORDERED": "it was moved"})
    check("  or some of them", row("steam")[3] == "71 (some yours)", row("steam")[3])
    status(targets={**STATE["targets"], **{f"water.{i}": "off" for i in (1, 2, 3)}})
    check("  a target that is off starts again from the reading", row("water")[3] == "yours" and row("water")[4].split(",")[int(row("water")[5])] == "32500", row("water")[5])
    status(t=time.time() - 60)
    check("no new readings: says so", "no readings" in head(), head())

    (box / "command-1.txt").write_text("core_temp 340"); os.utime(box / "command-1.txt", (time.time() - 60,) * 2)
    (box / "command-2.txt").write_text("run stop")
    with contextlib.redirect_stdout(None):
        p.commands()
    check("an old command is dropped, a new one is carried out", json.loads((folder / TARGETS).read_text())["core_temp"]["value"] == 330 and (folder / STOP).exists() and not list(box.glob("command*")))
    check("  stopping", p.mode() == "stopping")
    (folder / ALIVE).unlink(); (folder / STOP).unlink(); now(GUARD_ALIVE)
    check("the autopilot crashed: only stop", p.mode() == "guard" and row("run")[4] == "stop" and "BY ITSELF" in head())
    (folder / TRIP).write_text("the core is at 371 C")
    check("a shutdown is shown first", "SHUT THE PLANT DOWN" in head())
    check("  and can't be cleared while the guard runs", p.command("run clear") and (folder / TRIP).exists())
    (folder / GUARD_ALIVE).unlink()
    check("  then it has to be cleared before a start", row("run")[4] == "clear" and p.command("run clear") and not (folder / TRIP).exists() and row("run")[4] == "watch,fly")
    p.show()
    check("the file for the game is written", (box / "panel.txt").read_text().startswith("version=1\nmode=off\n") and len(list(box.iterdir())) == 1)

    hot, begun = pathlib.Path(d) / "hot", []
    p = autopanel.Panel(folder, box, start=started.append, hot=hot, start_hot=lambda: begun.append(1))
    starts = len(started)
    p.can_start_hot = lambda: False
    check("without hot.py there is no line for the hot startup", not row("hot"))
    p.can_start_hot = lambda: True
    check("hot startup: 'no' comes first, and 'fly' makes the panel ask", row("hot")[4:] == ["no,fly", "0"], row("hot"))
    p.command("hot no"); p.command("hot off"); p.command("hot stop")
    check("  nothing else starts it", not begun and not (hot / STOP).exists())
    now(ALIVE)
    check("  not while the autopilot flies", "Not possible" in p.command("hot fly") and not begun and not row("hot"))
    (folder / ALIVE).unlink()
    p.command("hot fly"); p.command("hot fly"); p.command("run fly")
    check("  it starts once, and the autopilot can't start meanwhile", begun == [1] and len(started) == starts and p.mode() == "starting")
    (hot / LAST).write_text("not a new game")
    check("  a refused start shows why", p.mode() == "off" and "startup: not a new game" in head(), head())
    (hot / LAST).unlink()
    burn = lambda **more: autopilot.write_json(hot / STATUS, {"t": time.time(), "state": "running", "say": "core 210 C, heating", "need": "", "recent": ["Rods 95 to 94|x"], **more})
    burn()
    check("  its status is shown", "HOT STARTUP: core 210 C, heating" in head() and "note=Rods 95 to 94/x" in p.lines() and row("run")[4] == "" and row("hot")[4:] == ["go on,stop", "0"], head())
    burn(need="switch on the pump")
    check("  and what it needs", "Needs you: switch on the pump" in head())
    check("  targets and a second start are refused", "Start the autopilot first" in p.command("core_temp 320") and "Not possible" in p.command("run fly") and "Not possible" in p.command("run stop") and not (folder / STOP).exists())
    p.command("hot go on")
    check("  'go on' changes nothing", not (hot / STOP).exists())
    p.command("hot stop")
    check("  stop reaches it", (hot / STOP).exists())
    now(ALIVE); status()
    check("  after the handover the autopilot is shown", p.mode() == "flying" and "FLYING" in head() and not row("hot"))
    (folder / ALIVE).unlink(); burn(t=time.time() - 60)
    (hot / autopanel.HOT_TRIP).write_text("the core is at 371 C")
    burn(state="stopping", say="stopping, core 290 C")
    check("  a stop you asked for doesn't look like a trip", "HOT STARTUP: stopping" in head(), head())
    burn()
    check("  a trip while it runs does", "SHUT THE PLANT DOWN" in head())
    burn(t=time.time() - 60)
    check("  a shutdown by its guard is shown, and blocks a start", "371" in head() and not row("hot") and "Not possible" in p.command("hot fly") and row("run")[4] == "clear")
    p.command("run clear")
    check("  until it is cleared", not (hot / autopanel.HOT_TRIP).exists() and row("hot") is not None)
print("FAILED" if failed else "all passed")
raise SystemExit(failed)
