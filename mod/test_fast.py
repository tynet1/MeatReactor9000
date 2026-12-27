"""Offline tests of fast.py and fastguard.py on the made-up plant in fast_sim.py."""
import json, math, sys
import fast, guard
from fast_sim import Clock, Sim, check, mmss, run

sim, dr, log, glog = run(20)
print("  real  plant speed  pzT  core  rods  steam  water  rpm  MW")
for row in sim.trace[:70]: print("  " + mmss(row[0]), *row[1:])
for t, k, d in log.rows + glog.rows:
    if "-v" in sys.argv: print(t, k, d)
print("marks:", {k: mmss(v) for k, v in dr.marks.items()}, "| hottest", round(sim.hot), "lowest water", round(sim.low), "most MW into the bank", round(sim.max_mw))
check("normal run: first megawatt within 10 minutes", dr.marks.get("FIRST_MEGAWATT", 1e9) < 600, mmss(dr.marks.get("FIRST_MEGAWATT")))
check("  breaker closed, not before 10:00", "BREAKER_CLOSED" in dr.marks and next(d["plant"] for t, d in log.get("BREAKER_CLOSED")) >= "10:00", mmss(dr.marks.get("BREAKER_CLOSED")))
check("  no trip, core under 330, water above 32000, bank under 60 MW", not sim.tripped and sim.hot < 330 and sim.low > 32000 and sim.max_mw < 60)
check("  guard practised before the fuel, and the city was asked in the first minute", log.kinds().index("guard_test_passed") < log.kinds().index("fuel_in") and log.get("start_operations_sent")[0][0] < 60)
last = [sim.s["GENERATOR_2_KW"] / 1000, sim.s["CORE_TEMP"], sim.s["GAME_SIM_SPEED"]]
check("  afterwards steady at 15 to 30 MW and 1x", 15 < last[0] < 30 and 300 < last[1] < 322 and last[2] == 1, [round(x, 1) for x in last])
nospeed, d2, *_ = run(20, heat_scales=False)
print("      if the heaters do not follow the game speed:", {k: mmss(v) for k, v in d2.marks.items()})
check("  heaters that ignore the game speed: still on the grid", "BREAKER_CLOSED" in d2.marks and not nospeed.tripped)
def stuck(t, s): s.s["GAME_SIM_SPEED"] = min(1.0, s.s["GAME_SIM_SPEED"])
s1, d1, *_ = run(25, stuck)
print("      if the game refuses every speed-up:", {k: mmss(v) for k, v in d1.marks.items()})
check("  a game that stays at 1x: still on the grid", "BREAKER_CLOSED" in d1.marks and not s1.tripped)

for g in (0.8, 1.25, 1.5):
    sim, dr, log, glog = run(20, gain=g)
    check(f"core {g} times as strong as measured: no trip, on the grid, under 340 C", not sim.tripped and "BREAKER_CLOSED" in dr.marks and sim.hot < 340, (round(sim.hot), mmss(dr.marks.get("FIRST_MEGAWATT"))))

def player_speed(t, s):
    if 60 < s.s["CORE_TEMP"] and not getattr(s, "t1", 0): s.t1 = t
    if getattr(s, "t1", 0) and t in (s.t1 + 5, s.t1 + 25): s.s["GAME_SIM_SPEED"] = 4.0
sim, dr, log, glog = run(20, player_speed)
check("the player sets 4x twice while the core heats: back to 1x, rods in meanwhile, no trip", not sim.tripped and "BREAKER_CLOSED" in dr.marks and sim.hot < 330 and "RODS_IN_WHILE_FAST" in log.kinds(), (round(sim.hot), mmss(dr.marks.get("BREAKER_CLOSED"))))
def slow(t, s):
    if s.s["GAME_SIM_SPEED"] == 4 and not getattr(s, "t2", 0): s.t2 = t
    if getattr(s, "t2", 0) and t == s.t2 + 6: s.s["GAME_SIM_SPEED"] = 1.0
sim, dr, log, glog = run(25, slow)
check("the player sets 1x during a speed-up: it stays at 1x", log.kinds().count("speed") == 1 and "BREAKER_CLOSED" in dr.marks)
def pause(t, s): s.s["GAME_SIM_SPEED"] = 0.0 if 200 <= t < 260 else s.s["GAME_SIM_SPEED"] or 1.0
sim, dr, log, glog = run(20, pause)
check("a pause: nothing sent, carries on", not any(200 <= t < 260 for t, *_ in sim.posts) and "BREAKER_CLOSED" in dr.marks and not sim.tripped)
def drop(t, s): s.down = 205 <= t < 225
sim, dr, log, glog = run(20, drop)
check("webserver gone for 20 s while heating: carries on, no trip", not sim.tripped and "BREAKER_CLOSED" in dr.marks and sim.hot < 335, round(sim.hot))
def gone(t, s): s.down = 205 <= t < 265
sim, dr, log, glog = run(12, gone)
check("webserver gone for 60 s while heating: rods in once it answers, run ends", bool(sim.tripped) and sim.s["RODS_POS_ACTUAL"] == 100 and "GUARD_TRIPPED" in dr.ended, (sim.tripped, round(sim.hot)))
check("  the webserver was started again through the tablet", len(sim.webs) >= 1)
def crash(t, s):  # at 2x with the rods out, as the game did on 12/25; it comes back at its menu, then with a plant
    if s.s["COOLANT_SEC_2_PRESSURE"] > 15 and not s.restarted: s.t4, s.restarted, s.down, s.before = t, True, True, (len(s.posts), len(s.calls))
    if s.restarted and t == s.t4 + 30: s.down = False
sim, dr, log, glog = run(8, crash)
check("the game crashes and restarts: both end, nothing is sent, not even to the tablet", "RESTARTED" in (dr.ended or "") and "GUARD_NOT" not in dr.ended and not sim.webs and sim.before == (len(sim.posts), len(sim.calls)), dr.ended)
sim, dr, log, glog = run(12, bad_bay=2)
check("bay 2 does not load: rods stay in, run ends", "BAY_2" in dr.ended and sim.s["RODS_POS_ACTUAL"] == 100 and sim.hot < 20, dr.ended)

def surge(t, s):
    if s.s["CORE_TEMP"] > 240: s.gain = 1.5; s.jam = s.s["RODS_POS_ACTUAL"] < 94.5 and not s.folder.joinpath(guard.TRIP).exists()
sim, dr, log, glog = run(12, surge)
check("fast rise with rods that stop following: guard trips under 365 C, 1x, valve shut, run ends", bool(sim.tripped) and sim.hot < 372 and sim.s["GAME_SIM_SPEED"] == 1 and sim.s["RODS_POS_ACTUAL"] == 100 and sim.want["mscv"] == 0 and bool(dr.ended), (sim.tripped, round(sim.hot)))
def kill_driver(t, s): s.driver_on = not s.s["CORE_TEMP"] > 150 and s.driver_on
sim, dr, log, glog = run(8, kill_driver)
check("fast.py dies: the guard puts the rods in", "silent" in (sim.tripped or "") and sim.s["RODS_POS_ACTUAL"] == 100 and sim.hot < 360, round(sim.hot))
def kill_guard(t, s): s.guard_on = not s.s["CORE_TEMP"] > 150 and s.guard_on
sim, dr, log, glog = run(8, kill_guard)
check("the guard dies: fast.py puts the rods in and ends", "GUARD_NOT_RUNNING" in (dr.ended or "") and sim.s["RODS_POS_ACTUAL"] == 100, round(sim.hot))
def pump(t, s):
    if s.s["CORE_TEMP"] > 200: s.mods.discard("REF_INICIAR_CIRCULACION_03")
sim, dr, log, glog = run(10, pump)
check("core pump stops: trip", "PUMP" in (sim.tripped or "") and sim.s["RODS_POS_ACTUAL"] == 100)
def hotbank(t, s): s.bank = 55.0 if s.s["STEAM_TURBINE_2_RPM"] > 1500 else s.bank
sim, dr, log, glog = run(14, hotbank)
check("bank at 55 C: main valve shut, rods in", "bank" in (sim.tripped or "") and sim.want["mscv"] == 0 and sim.s["MSCV_2_OPENING_ACTUAL"] == 0)
def lost(t, s):
    if not s.s["GENERATOR_2_BREAKER"] and not getattr(s, "t3", 0): s.t3 = t
    if getattr(s, "t3", 0) and t > s.t3 + 20 and not s.folder.joinpath(guard.TRIP).exists(): s.sg = 180
sim, dr, log, glog = run(16, lost)
check("turbine falls on the grid: breaker opened, valve shut", "breaker closed" in (sim.tripped or "") and sim.s["GENERATOR_2_BREAKER"] is True and sim.want["mscv"] == 0, sim.tripped)
def load(t, s):
    if t >= 220 and not getattr(s, "n", None): s.n = 1; s.later = 700; s.s["CORE_TEMP"] = 317.0
sim, dr, log, glog = run(6, load)
check("another save loaded in the middle: both end, nothing sent to it", "ANOTHER_GAME" in dr.ended and not any(t > 221 for t, *_ in sim.posts) and "ANOTHER" not in (sim.tripped or ""), dr.ended)
sim, dr, log, glog = run(20, city=660)
check("city says 11:00: turbine waits at speed, breaker not before 11:00", "FIRST_MEGAWATT" in dr.marks and all(d["plant"] >= "11:00" for t, d in log.get("BREAKER_CLOSED")) and not sim.tripped)

def other_plant(t, s): s.driver_on = False; s.s.update({"CORE_TEMP": 371.0, "CORE_BAY_1_STATE": 1, "RODS_POS_ACTUAL": 74.0, "GENERATOR_2_BREAKER": False})
sim, dr, log, glog = run(1, other_plant, checked=False)
check("guard beside another plant (slot 9 or 10): sends nothing, never trips", not sim.posts and not sim.tripped)
sim, dr, log, glog = run(25, stuck)
check("speed-up refused: three tries, then it stays at 1x", dr.slow_only and "GAME_DOES_NOT_SPEED_UP_staying_at_1x" in log.kinds())

A, B, C = "[NUEVA PARTIDA] Iniciando\n", "7.8: Iniciando la carga de estadisticas: savegame_026_00010.xml\n", "CARGANDO: Finalizada la carga de módulos del juego\n"
check("save or new game, by the game's log", [fast.from_save(x) for x in ("", A, A + C, A + B, A + B + C, A + B + C + A, A + B + C + A + C)] == [None, None, False, True, True, None, False])
check("benchmark only uses the latest loaded filename", fast.loaded_save(A + B + C) == "savegame_026_00010.xml" and fast.loaded_save(A + B + C + A + C) is None)

def cold_benchmark(event=None):
    return run(30, event, driver=fast.ColdStartBenchmark)

sim, dr, log, _ = cold_benchmark()
passed = dr.marks.get("BENCHMARK_PASSED", 0)
check("1x benchmark starts, synchronizes, and holds for five minutes", passed >= dr.marks.get("BREAKER_CLOSED", 1e9) + 300 and dr.marks["FIRST_MEGAWATT"] < dr.marks["BREAKER_CLOSED"] and fast.SPEED not in sim.calls and not sim.tripped, dr.marks)

def alarm_after_sync(t, s):
    if s.s["GENERATOR_2_BREAKER"] is False and not hasattr(s, "connected_at"):
        s.connected_at = t
    if hasattr(s, "connected_at"):
        s.s["ALARMS_ACTIVE"] = "test alarm" if 60 <= t - s.connected_at < 70 else ""

sim, dr, *_ = cold_benchmark(alarm_after_sync)
check("an alarm restarts the five-minute hold", dr.marks.get("BENCHMARK_PASSED", 0) >= dr.marks.get("BREAKER_CLOSED", 1e9) + 369, dr.marks)

sim, dr, *_ = cold_benchmark(lambda t, s: s.s.update(GAME_SIM_SPEED=2) if t >= 120 else None)
check("an external speed change invalidates the benchmark", "uninterrupted 1x" in dr.ended and fast.SPEED not in sim.calls and "BENCHMARK_PASSED" not in dr.marks)
sim, dr, *_ = cold_benchmark(lambda t, s: setattr(s, "down", True) if t >= 120 else None)
check("telemetry loss invalidates the benchmark", dr.ended == "benchmark lost game telemetry" and "BENCHMARK_PASSED" not in dr.marks)

def breaker_opens(t, s):
    if s.s["GENERATOR_2_BREAKER"] is False:
        s.open_at = getattr(s, "open_at", t + 60)
    if t >= getattr(s, "open_at", math.inf):
        s.s["GENERATOR_2_BREAKER"] = True

sim, dr, *_ = cold_benchmark(breaker_opens)
check("grid loss during the hold invalidates the benchmark", dr.ended == "benchmark lost the grid connection" and "BENCHMARK_PASSED" not in dr.marks)

new = Sim(Clock()); new.clock_text(); base = new.read()
three = json.dumps({f"Loop_{i}": {"Primary_Pump": i > 0, "Turbine": i > 0} for i in range(3)})
check("new game accepted", fast.not_new(base) == [], fast.not_new(base))
slot10 = {**base, "GAME_DIFFICULTY": 2, "TIME_DAY": 2, "TIME_STAMP": 3392, "CORE_TEMP": 305.2, "RODS_POS_ACTUAL": 74.0, "CORE_BAY_1_STATE": 1, "GENERATOR_2_BREAKER": False, "INSTALLED_LOOPS_JSON": three}
check("slot 10 refused", len(fast.not_new(slot10)) >= 6)
for k, v in (("GAME_DIFFICULTY", 1), ("CORE_BAY_1_STATE", 1), ("CORE_TEMP", 60), ("TIME_STAMP", 601), ("INSTALLED_LOOPS_JSON", three), ("GAME_DIFFICULTY", None), ("CORE_BAY_3_STATE", 0), ("GENERATOR_1_BREAKER", False)):
    check(f"  refused: {k} {str(v)[:20]}", len(fast.not_new({**base, k: v})) >= 1)
print("FAILED:" if check.bad else "all passed", check.bad or "")
sys.exit(bool(check.bad))
