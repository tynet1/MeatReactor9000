"""Offline tests of hot.py on the made-up plant in fast_sim.py. They run side by side, and show the logic, not how the game answers."""
import json, multiprocessing, pathlib, sys, tempfile
import autopilot, drive, fast, guard, hot
from fast_sim import mmss, run

LIMIT = 92.0


def go(minutes, event=None, **setup):
    return run(minutes, event, driver=hot.HotDriver, watch=hot.HotGuard, furthest_out=LIMIT, **setup)


def in_order(sim, dr): return "BREAKER_CLOSED" in dr.marks and not sim.tripped
def facts(sim, dr): return f"first MW {mmss(dr.marks.get('FIRST_MEGAWATT'))}, grid {mmss(dr.marks.get('BREAKER_CLOSED'))}, hottest {sim.hot:.0f}, bank {sim.max_mw:.0f} MW, trip {sim.tripped}, end {dr.ended}"
def rods_in(sim): return sim.s["RODS_POS_ACTUAL"] == 100


def normal():
    sim, dr, log, _ = go(12)
    s = sim.s
    yield "first megawatt within 4 minutes, on the grid within 7", in_order(sim, dr) and dr.marks["FIRST_MEGAWATT"] < 240 and dr.marks["BREAKER_CLOSED"] < 420, facts(sim, dr)
    yield "  not on the grid before the approved time", log.get("BREAKER_CLOSED")[0][1]["plant"] >= "10:00", ""
    yield "  core under 345 C, water over 32000 L, bank under 62 MW, tank over 500", sim.hot < 345 and sim.low > 32000 and sim.max_mw < 62 and sim.tank > 500, (round(sim.low), round(sim.tank))
    yield "  the guard practised before the fuel went in", log.kinds().index("guard_test_passed") < log.kinds().index("fuel_in"), ""
    yield "  afterwards calm at 1x", 15 < s["GENERATOR_2_KW"] / 1000 < 32 and 300 < s["CORE_TEMP"] < 322 and s["GAME_SIM_SPEED"] == 1, round(s["CORE_TEMP"])


def expect_grid(name, minutes=14, event=None, hottest=355, **setup):
    sim, dr, *_ = go(minutes, event, **setup)
    yield name, in_order(sim, dr) and sim.hot < hottest, facts(sim, dr)


def weak(): yield from expect_grid("core 0.8 times as strong", gain=0.8)
def strong(): yield from expect_grid("core 1.25 times as strong", gain=1.25)
def stronger(): yield from expect_grid("core 1.5 times as strong", gain=1.5)
def heaters(): yield from expect_grid("heaters that ignore the game speed", heat_scales=False)
def fuel_late(): yield from expect_grid("the game takes the fuel only at full pressure", fuel_needs_pressure=True)
def old_vacuum(): yield from expect_grid("no vacuum before there is steam", vacuum_needs_steam=True)


def late_light():
    sim, dr, log, _ = go(12, light_at=100)
    yield "external power comes late: the wait goes at 4x", in_order(sim, dr) and "waiting_for_external_light" in log.kinds() and dr.marks["fuel_in"] < 75, f"fuel in {mmss(dr.marks.get('fuel_in'))}, " + facts(sim, dr)


def slow_game():
    def event(t, s): s.s["GAME_SIM_SPEED"] = min(1.0, s.s["GAME_SIM_SPEED"])
    yield from expect_grid("the game refuses every speed-up", 25, event)


def player_4x():
    def event(t, s):
        if s.s["CORE_TEMP"] > 60 and not getattr(s, "t1", 0): s.t1 = t
        if getattr(s, "t1", 0) and t in (s.t1 + 5, s.t1 + 25): s.s["GAME_SIM_SPEED"] = 4.0
    yield from expect_grid("the player sets 4x twice while the core heats", 14, event)


def pause():
    def event(t, s): s.s["GAME_SIM_SPEED"] = 0.0 if 100 <= t < 160 else s.s["GAME_SIM_SPEED"] or 1.0
    sim, dr, *_ = go(14, event)
    yield "a pause: nothing sent, carries on", in_order(sim, dr) and not any(100 <= t < 160 for t, *_ in sim.posts), facts(sim, dr)


def dropout(start, name):
    def event(t, s): s.down = start <= t < start + 20
    yield from expect_grid(name, 14, event)


def drop_heating(): yield from dropout(85, "webserver gone for 20 s while the core heats at full rate")
def drop_soaking(): yield from dropout(160, "webserver gone for 20 s at 4x")


def wait_city():
    sim, dr, log, _ = go(15, city=660)
    yield "city says 11:00: waits at speed, not before 11:00", in_order(sim, dr) and log.get("BREAKER_CLOSED")[0][1]["plant"] >= "11:00", facts(sim, dr)


def crash():
    def event(t, s):
        if s.s["COOLANT_SEC_2_PRESSURE"] > 15 and not s.restarted: s.t4, s.restarted, s.down, s.before = t, True, True, (len(s.posts), len(s.calls))
        if s.restarted and t == s.t4 + 30: s.down = False
    sim, dr, *_ = go(7, event)
    yield "the game crashes at 4x and restarts: nothing more is sent", "RESTARTED" in (dr.ended or "") and sim.before == (len(sim.posts), len(sim.calls)), dr.ended


def other_save():
    def event(t, s):
        if t >= 150 and not getattr(s, "n", None): s.n = 1; s.later = 700; s.s["CORE_TEMP"] = 317.0
    sim, dr, *_ = go(5, event)
    yield "another save is loaded: nothing is sent to it", "ANOTHER_GAME" in (dr.ended or "") and not any(t > 151 for t, *_ in sim.posts), dr.ended


def bad_bay():
    sim, dr, *_ = go(8, bad_bay=2)
    yield "bay 2 never loads: rods stay in, run ends", "BAY_2" in (dr.ended or "") and rods_in(sim) and sim.hot < 20, dr.ended


def expect_trip(name, minutes, event, *why):
    sim, dr, *_ = go(minutes, event)
    text = (sim.tripped or "") + " " + (dr.ended or "")
    yield name, any(w in text for w in why) and rods_in(sim) and sim.s["GAME_SIM_SPEED"] == 1 and sim.hot < 385, facts(sim, dr)


def surge():
    def event(t, s):
        if s.s["CORE_TEMP"] > 240: s.gain = 2.5; s.jam = not s.folder.joinpath(guard.TRIP).exists()
    yield from expect_trip("rods stop following in a fast rise: the guard trips", 8, event, "the core rises", "the core is at")


def surge_4x():
    def event(t, s):
        if s.s["GAME_SIM_SPEED"] == 4 and s.s["CORE_TEMP"] > 320: s.hit = True
        if getattr(s, "hit", False): s.gain = 1.6; s.jam = not s.folder.joinpath(guard.TRIP).exists()
    yield from expect_trip("the core turns stronger at 4x and the rods stop following", 8, event, "the core rises", "the core is at", "CORE_PRESSURE")


def driver_dies():
    def event(t, s): s.driver_on = s.driver_on and not s.s["CORE_TEMP"] > 150
    yield from expect_trip("the script dies while the core heats at full rate", 7, event, "silent", "the core is at", "CORE_PRESSURE")


def torn_files():
    """An alive file is empty while its owner writes it. In the first real run that put the rods in for a moment."""
    read, reads = pathlib.Path.read_text, [0]
    def torn(self, *args, **kwargs):
        if self.name in (guard.ALIVE, fast.DRIVER_ALIVE):
            reads[0] += 1
            if reads[0] % 7 == 0: return ""
        return read(self, *args, **kwargs)
    pathlib.Path.read_text = torn
    try:
        sim, dr, log, _ = go(8)
    finally:
        pathlib.Path.read_text = read
    yield "alive files caught half written: nobody takes the other for dead", in_order(sim, dr) and reads[0] > 100 and "GUARD_NOT_RUNNING" not in log.kinds(), facts(sim, dr)


def guard_dies():
    def event(t, s): s.guard_on = s.guard_on and not s.s["CORE_TEMP"] > 150
    yield from expect_trip("the guard dies: the script puts the rods in", 7, event, "GUARD_NOT_RUNNING")


def pump():
    def event(t, s):
        if s.s["CORE_TEMP"] > 200: s.mods.discard(drive.CORE_PUMP)
    yield from expect_trip("the core pump stops", 9, event, "PUMP")


def hot_bank():
    def event(t, s): s.bank = 60.0 if s.s["STEAM_TURBINE_2_RPM"] > 1500 else s.bank
    sim, dr, *_ = go(9, event)
    yield "resistor bank at 60 C: main valve shut, rods in", "bank" in (sim.tripped or "") and sim.s["MSCV_2_OPENING_ACTUAL"] == 0 and rods_in(sim), sim.tripped


def lost_turbine():
    def event(t, s):
        if not s.s["GENERATOR_2_BREAKER"] and not getattr(s, "t3", 0): s.t3 = t
        if getattr(s, "t3", 0) and t > s.t3 + 20 and not s.folder.joinpath(guard.TRIP).exists(): s.sg = 180
    sim, dr, *_ = go(11, event)
    yield "the turbine falls on the grid: breaker opened, valve shut", "breaker closed" in (sim.tripped or "") and sim.s["GENERATOR_2_BREAKER"] is True and sim.want["mscv"] == 0, sim.tripped


def whole(minutes, answer, event=None, **setup):
    """The run with everything around it. answer: what the autopilot does when it is started."""
    def outer(dr, log, folder, clock, sim):
        pilot = folder / "autopilot"
        pilot.mkdir()
        sim.starts, sim.states = [], []
        def launch():
            sim.starts.append(clock.t)
            sim.at_start = len(sim.posts)
            if answer == "yes": (pilot / autopilot.STATUS).write_text(json.dumps({"t": clock.t + 1, "live": True})); (pilot / autopilot.GUARD_ALIVE).write_text(str(clock.t + 1))
        run = hot.Run(dr, log, folder, pilot, launch, lambda: clock.t)
        show = run.show
        def keep(state, say, need=""):
            show(state, say, need)
            if sim.states[-1:] != [state]: sim.states.append(state)
            sim.last = json.loads((folder / hot.STATUS).read_text())
        run.show = keep
        return run
    sim, dr, log, glog = go(minutes, event, outer=outer, **setup)
    return sim, dr, log


def hand_over():
    sim, dr, log = whole(11, "yes")
    yield "calm plant: handed to the autopilot, and nothing sent after that", (sim.top.done or "").startswith("Done") and len(sim.starts) == 1 and len(sim.posts) == sim.at_start and not sim.tripped, (sim.top.done, [mmss(t + 22) for t in sim.starts], round(sim.s["CORE_TEMP"]), round(sim.s["COOLANT_SEC_2_PRESSURE"]))
    yield "  the panel saw it", sim.states == ["running", "handing_over"] and len(sim.last["say"]) < 90, sim.states


def no_autopilot():
    sim, dr, log = whole(14, "no")
    yield "the autopilot does not start: this script goes on holding, says so, and tries again", len(sim.starts) >= 2 and not sim.top.done and "refused" in sim.last["need"] and not sim.tripped and 300 < sim.s["CORE_TEMP"] < 322, (len(sim.starts), sim.last)


def stopped(name, when, minutes=16):
    def event(t, s):
        if when(t, s) and not getattr(s, "pressed", 0): s.pressed = t; (s.folder / hot.STOP).touch()
    sim, dr, log = whole(minutes, "no", event)
    yield name, "Stopped as you asked" in (sim.top.done or "") and rods_in(sim) and sim.hot < 360 and sim.s["GENERATOR_2_BREAKER"] is True and sim.s["CORE_TEMP"] < 160 and sim.s["GAME_SIM_SPEED"] == 1 and not sim.tripped, (sim.top.done, sim.states, round(sim.hot), round(sim.low))


def stop_heating(): yield from stopped("stop while the core heats at full rate", lambda t, s: s.s["CORE_TEMP"] > 200)
def stop_soaking(): yield from stopped("stop at 4x with the turbine spinning up", lambda t, s: s.s["STEAM_TURBINE_2_RPM"] > 1000)
def stop_grid(): yield from stopped("stop on the grid", lambda t, s: not s.s["GENERATOR_2_BREAKER"], 20)
def stop_early(): yield from stopped("stop before the fuel is in", lambda t, s: t > 8, 4)


def stop_without_guard():
    def event(t, s):
        if s.s["CORE_TEMP"] > 200 and s.guard_on: s.guard_on = False; (s.folder / hot.STOP).touch()
    sim, dr, log = whole(4, "no", event)
    yield "stop with a dead guard: the script puts the rods in itself, and asks for help", rods_in(sim) and sim.hot < 300 and "guard is gone" in sim.last["need"], (round(sim.hot), sim.last["need"])


def tripped_whole():
    def event(t, s):
        if s.s["CORE_TEMP"] > 200: s.mods.discard(drive.CORE_PUMP)
    sim, dr, log = whole(16, "no", event)
    yield "a real trip: cools down, ends, and the reason stays", "GUARD_TRIPPED" in (sim.top.done or "") and "PUMP" in (sim.tripped or "") and sim.s["CORE_TEMP"] < 160, sim.top.done


def waiting():
    """Which plants it takes, with a made-up mod and game log."""
    A, B, C = "[NUEVA PARTIDA] Iniciando\n", "Iniciando la carga de estadisticas: savegame_026_00010.xml\n", "Finalizada la carga de m\n"
    def case(steps, text):
        with tempfile.TemporaryDirectory() as d:
            folder, t, shown = pathlib.Path(d), [0.0], []
            (folder / "log").write_text(text)
            fast.GAME_LOG, fast.player = folder / "log", lambda: steps[min(int(t[0]), len(steps) - 1)]
            def sleep(s):
                t[0] += s
                if t[0] > 60: (folder / hot.STOP).touch()
            return hot.wait_for_new_game(lambda *a: shown.append(a), folder, lambda: t[0], sleep), shown
    yield "takes a new game started after it", case([False] * 5 + [True], A + C)[0] is not None, ""
    yield "takes a new game that is open already", case([True], A + C)[0] is not None, ""
    save, shown = case([True], A + B + C)
    yield "leaves a loaded save alone, and says so", save is None and "main menu" in shown[-1][2], shown[-1]
    yield "takes a new game after a save", case([True], A + B + C + A + C)[0] is not None, ""
    yield "game closed: waits, and says what is needed", case([None], "")[1][-1][2].startswith("Start the game"), ""


def program():
    """fly() from start to end, with a made-up game: a wrong plant, a stop while waiting, and no guard."""
    def case(plant, player, guard_starts=True, stop=False):
        with tempfile.TemporaryDirectory() as d:
            folder, posts = pathlib.Path(d), []
            (folder / "log").write_text("[NUEVA PARTIDA] Iniciando\nFinalizada la carga de m\n")
            hot.FOLDER, fast.GAME_LOG, fast.player, fast.game_id = folder, folder / "log", lambda: (stop and (folder / hot.STOP).touch(), player)[1], lambda: (["1"], 1)
            hot.new_window = lambda *a: guard_starts and (folder / guard.ALIVE).write_text(str(hot.time.time() + 60))
            hot.web_start.main = lambda *a: True
            made = type("P", (), {"read": lambda self: plant, "post": lambda self, *a: posts.append(a)})()
            log = hot.Log(folder / "x.jsonl")
            hot.fly(hot.Run(None, log, folder, folder), made, log)
            log.write("fuel_in", real_seconds=61)
            return (folder / hot.LAST).read_text(), posts, (folder / hot.GUARD_STOP).exists(), list(log.recent)
    why, posts, guard_ends, recent = case({"CORE_TEMP": 312}, True)
    yield "a wrong plant: refused with the reason, nothing sent, guard ended", "wrong plant" in why and not posts and guard_ends, why[:80]
    yield "  the panel's recent lines", recent == ["Fuel is in at 1:01"], recent
    why, posts, guard_ends, _ = case({}, False, stop=True)
    yield "stop while it waits: ends, nothing sent, guard ended", "Nothing was sent" in why and not posts and guard_ends, why
    why, posts, *_ = case({}, True, guard_starts=False)
    yield "its guard does not start: neither does it", "guard did not start" in why and not posts, why


TESTS = [program, hand_over, no_autopilot, stop_heating, stop_soaking, stop_grid, stop_early, stop_without_guard, tripped_whole, waiting, normal, weak, strong, stronger, heaters, fuel_late, late_light, old_vacuum, slow_game, player_4x, pause, drop_heating, drop_soaking, wait_city, crash, other_save, bad_bay,
         surge, surge_4x, driver_dies, guard_dies, torn_files, pump, hot_bank, lost_turbine]


def one(i):
    try:
        return list(TESTS[i]())
    except Exception as e:
        return [(TESTS[i].__name__, False, f"{type(e).__name__}: {e}")]


if __name__ == "__main__":
    bad = 0
    with multiprocessing.Pool(min(4, multiprocessing.cpu_count())) as pool:
        for rows in pool.imap(one, range(len(TESTS))):
            for name, ok, info in rows:
                print("ok    " if ok else "FAIL  ", name, "|", info)
                bad += not ok
    assert fast.FOLDER != hot.FOLDER
    print("FAILED:" if bad else "all passed", bad or "")
    sys.exit(bool(bad))
