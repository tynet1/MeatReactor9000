"""Offline tests of fast.py and fastguard.py. The plant follows rules fitted to the logs of 12/22 to 12/24; it is a model, not the game."""
import json, math, pathlib, sys, tempfile
import drive, fast, fastguard, guard, nuc, web_start

LOOP3 = json.dumps({f"Loop_{i}": dict.fromkeys(("Primary_Pump", "Secondary_Pump", "Steam_Generator", "Turbine"), i == 2) for i in range(3)})
PZ = [(15, 1), (140, 2), (188, 9.3), (236, 28), (260, 45), (285, 68), (309, 97), (333, 134), (349, 163), (375, 218)]


def line(points, x):
    for (a, b), (c, d) in zip(points, points[1:]):
        if x <= c:
            return b + (d - b) * max(0, x - a) / (c - a)
    return points[-1][1]


def bar(t):
    return max(1.0, math.exp(11.93 - 3985 / (t + 234.0)) * 1.0) if t > 100 else 1.0


class Quiet:
    def __init__(self, clock): self.rows, self.clock = [], clock
    def write(self, kind, quiet=False, **d):
        if not quiet: self.rows.append((round(self.clock.t), kind, d))
    def kinds(self): return [k for _, k, _ in self.rows]
    def get(self, kind): return [(t, d) for t, k, d in self.rows if k == kind]


class Clock:
    t = 0.0


class Sim:
    """dt is in real seconds; everything but the rods and the mod runs with the game speed."""
    heat_scales, gain, bad_bay, slow_pz = True, 1.0, None, 1.0

    def __init__(self, clock):
        self.clock, self.down, self.posts, self.mods, self.game = clock, False, [], set(), 0.0
        self.s = s = {n: 0.0 for n in nuc.NAMES}
        s.update(GAME_SIM_SPEED=1.0, GAME_DIFFICULTY=0, INSTALLED_LOOPS_JSON=LOOP3, TIME_DAY=0, CORE_TEMP=14.7, CORE_PRESSURE=1.0, CORE_INTEGRITY=100.0, CORE_STATE_CRITICALITY=-5.0,
                 RODS_POS_ORDERED="", RODS_POS_ACTUAL=100.0, RODS_QUANTITY=24, COOLANT_SEC_2_LIQUID_VOLUME=39000.0, COOLANT_SEC_2_PRESSURE=1.0, CONDENSER_PRESSURE=1.0,
                 MSCV_2_OPENING_ACTUAL=100.0, GENERATOR_0_BREAKER=True, GENERATOR_1_BREAKER=True, GENERATOR_2_BREAKER=True, VACUUM_RETENTION_TANK_VOLUME=1000.0,
                 CONDENSER_VACUUM_PUMP_MODE="STARTUP", EMERGENCY_GENERATOR_1_MODE="MANUAL", EMERGENCY_GENERATOR_1_STATUS="GENERANDO", PRESSURIZER_PRESSURE=1.0, PRESSURIZER_TEMPERATURE=15.0,
                 STEAM_TURBINE_2_INSTALLED=True, COOLANT_CORE_CIRCULATION_PUMP_2_STATUS=4, COOLANT_SEC_CIRCULATION_PUMP_2_STATUS=4, ALARMS_ACTIVE="")
        s.update({n: 100.0 for n in nuc.BANKS_ORDERED[:3] + nuc.BANKS_ACTUAL[:3]}, **{n: None for n in nuc.BANKS_ORDERED[3:] + nuc.BANKS_ACTUAL[3:]})
        s.update({f"CORE_BAY_{i}_STATE": 2 if i <= 3 else 0 for i in range(1, 10)})
        self.want = {"mscv": 100.0, "bypass": 0.0}
        self.pf, self.sg, self.loads, self.free, self.offset = 0.0, 15.0, {}, 0.0, -9
        self.bank, self.asked, self.tablet, self.page, self.history, self.water_at = 15.0, None, False, False, False, None
        self.max_mw, self.jam, self.city, self.calls = 0.0, False, 600, []
        self.clock_text()

    def clock_text(self):
        m = 540 + self.game / 10.1 + getattr(self, "later", 0); self.s["TIME_STAMP"] = int(m); self.s["TIME"] = f"{int(m) // 60 % 24:02d}:{int(m) % 60:02d}"

    def press(self, control, state):
        s = self.s
        self.calls.append(control)
        if control == fast.SPEED: s["GAME_SIM_SPEED"] = {"NORMAL": 1.0, "FAST": 2.0, "FASTEST": 4.0}[state]; return {"outcome": "clicked"}
        if control == "PLAYER/tablet":
            if self.tablet == (state == "on"): return {"outcome": "refused", "detail": "the tablet is already " + state}
            self.tablet, self.page = state == "on", False; return {"outcome": "clicked"}
        if control == "TABLET/COMUNICACION": self.page, self.history = True, False; return {"outcome": "clicked"}
        if control == "TABLET/Message_history": self.history = True; return {"outcome": "clicked"}
        if control == "LIST":
            lines = []
            if self.history and self.asked is not None:
                lines.append("D: 0 | 09:04\nSENT: Nucleares is preparing to connect to the grid.")
                if s["TIME_STAMP"] >= self.asked + 12: lines.append(f"D: 0 | 09:16\nRECEIVED: You are approved to connect at {self.city // 60:02d}:{self.city % 60:02d} hrs.")
            return {"list": "text", "outcome": "success", "lines": lines}
        if control == "START_OPERATIONS": self.asked = s["TIME_STAMP"]; return {"outcome": "success"}
        if control == "RPM_3": self.offset += 1 if state == "raise" else -1; return {"outcome": "success"}
        if control == "BREAKER_3": s["GENERATOR_2_BREAKER"] = state == "open"; return {"outcome": "success"}
        (self.mods.discard if state == "off" else self.mods.add)(control)
        if control == "PANEL_REFRIGERANTE": s["COOLANT_CORE_CIRCULATION_PUMP_2_STATUS"] = 0
        if control == "PANEL_EVAPORADOR": s["COOLANT_SEC_CIRCULATION_PUMP_2_STATUS"] = 0
        return {"outcome": "success", "supply_light": "0/1/0"}

    def mod(self, control, state, timeout): return self.press(control, state)

    def read(self, names=None):
        if self.down: raise nuc.Down("made up")
        return {**self.s, "RESISTOR_BANKS_JSON": json.dumps({"resistors": {"Resistor_Bank_01": {"IsInstalled": 1, "Temperature": self.bank}}})}

    def post(self, name, value):
        s = self.s
        if self.down: raise nuc.Down("made up")
        assert name in nuc.COMMANDS and s["GAME_SIM_SPEED"], (name, value)
        self.posts.append((self.clock.t, name, value))
        if name == "RODS_ALL_POS_ORDERED":
            assert float(value) >= s[nuc.BANKS_ORDERED[0]] or s["GAME_SIM_SPEED"] == 1, "rods out above 1x"
            assert float(value) >= 93.2
            for n in nuc.BANKS_ORDERED[:3]: s[n] = float(value)
        elif name == "MSCV_2_OPENING_ORDERED": self.want["mscv"] = float(value)
        elif name == "STEAM_TURBINE_2_BYPASS_ORDERED": self.want["bypass"] = float(value)
        elif "FUEL_LOADING" in name:
            assert s["RODS_POS_ACTUAL"] >= 99.8 and s["GAME_SIM_SPEED"] == 1
            i = int(name[9])
            if i != self.bad_bay: self.loads.setdefault(i, self.clock.t + 4)
        elif name == "CORE_OPERATION_MODE": s[name] = 1
        elif name == "CONDENSER_VACUUM_PUMP_START_STOP": s["CONDENSER_VACUUM_PUMP_ACTIVE"] = True
        elif name == "EMERGENCY_GENERATOR_1_MODE":
            s[name] = "AUTOMATICO" if value == "AUTO" else value
            if value == "AUTO": s["EMERGENCY_GENERATOR_1_STATUS"], s["POWER_FROM_EXTERNAL_KW"] = "INACTIVO", 154.0
        elif name.startswith("STEAM_EJECTOR"): s[name + "_ORDERED"] = float(value)
        elif name.endswith("_SWITCH"): s[name] = value == "True"
        elif name in ("CONDENSER_VACUUM_PUMP_MODE", "EMERGENCY_GENERATOR_1_START_STOP"): s[name] = value
        else: s[name] = float(value)

    def step(self, real):
        s = self.s
        def go(name, target, amount): s[name] += max(-amount, min(amount, target - s[name]))
        if s["GAME_SIM_SPEED"] and not self.jam:
            for o, a in zip(nuc.BANKS_ORDERED[:3], nuc.BANKS_ACTUAL[:3]): go(a, s[o], 0.83 * real)
        s["RODS_POS_ACTUAL"] = s[nuc.BANKS_ACTUAL[0]]
        for i, t in self.loads.items():
            if self.clock.t >= t: s[f"CORE_BAY_{i}_STATE"] = 1
        dt = real * s["GAME_SIM_SPEED"]; self.game += dt; self.clock_text()
        if not dt: return
        go("MSCV_2_OPENING_ACTUAL", self.want["mscv"], 4.8 * dt); go("STEAM_TURBINE_2_BYPASS_ACTUAL", self.want["bypass"], 1.2 * dt)
        go("COOLANT_CORE_CIRCULATION_PUMP_2_SPEED", s["COOLANT_CORE_CIRCULATION_PUMP_2_ORDERED_SPEED"] if "REF_INICIAR_CIRCULACION_03" in self.mods else 0, 0.5 * dt)
        go("COOLANT_SEC_CIRCULATION_PUMP_2_SPEED", s["COOLANT_SEC_CIRCULATION_PUMP_2_ORDERED_SPEED"] if "CON_INICIAR_CIRCULACION_03" in self.mods else 0, 0.5 * dt)
        T = s["CORE_TEMP"]
        if "PRE_CALENTADORES" in self.mods: go("PRESSURIZER_TEMPERATURE", 349, 2.0 * (dt if self.heat_scales else real))
        if T > 349: s["PRESSURIZER_TEMPERATURE"] = max(T, s["PRESSURIZER_TEMPERATURE"])
        s["PRESSURIZER_PRESSURE"] = s["CORE_PRESSURE"] = line(PZ, s["PRESSURIZER_TEMPERATURE"])
        loaded = all(s[f"CORE_BAY_{i}_STATE"] == 1 for i in (1, 2, 3))
        s["CORE_STATE"] = 1 if loaded and s["RODS_POS_ACTUAL"] <= 96.02 else 0
        power = fast.power_factor(s["RODS_POS_ACTUAL"]) if s["CORE_STATE"] else 0
        self.pf += (power - self.pf) * min(1, dt / 1.0)
        rate = 0.506 * self.gain * self.pf - 0.0061 * T if self.pf > 0.1 else -0.003 * (T - 15)
        s["CORE_TEMP"] = T = T + rate * dt
        s["CORE_STATE_CRITICALITY"] += max(-0.25 * dt, min(0.25 * dt, rate - s["CORE_STATE_CRITICALITY"]))
        P = s["COOLANT_SEC_2_PRESSURE"]
        out = min(50, 0.5 * (s["MSCV_2_OPENING_ACTUAL"] + s["STEAM_TURBINE_2_BYPASS_ACTUAL"])) * min(1, P / 12) if P > 1.5 else 0
        self.sg += (0.00815 * (T - self.sg) - 0.0109 * out) * line([(15, 1), (190, 1), (240, 0.6), (265, 0.5)], self.sg) * dt
        s["COOLANT_SEC_2_PRESSURE"] = P = bar(self.sg); s["STEAM_GEN_2_OUTLET"] = out
        pump = s["COOLANT_SEC_CIRCULATION_PUMP_2_SPEED"]
        if pump > 5 and self.water_at is None: self.water_at = self.game + 60
        s["STEAM_GEN_2_INLET"] = inn = 0.9 * pump if self.water_at and self.game > self.water_at else 0
        s["COOLANT_SEC_2_LIQUID_VOLUME"] += 1.7 * (inn - out) * dt
        if P > 4.2 and s["STEAM_EJECTOR_STARTUP_MOTIVE_VALVE_ORDERED"] > 50: s["VACUUM_RETENTION_TANK_VOLUME"] += 8 * dt
        if s["CONDENSER_VACUUM_PUMP_ACTIVE"]: go("CONDENSER_PRESSURE", 0.1, 0.02 * dt)
        valve, rpm = s["MSCV_2_OPENING_ACTUAL"], self.free
        if s["GENERATOR_2_BREAKER"]:
            if rpm > 0 or P >= 30.1 and s["CONDENSER_PRESSURE"] < 0.3:
                a = 0.78 * (valve - 2.07) * max(0.45, min(1, (P - 14) / 38)) if P > 27 else -25
                self.free = max(0, rpm + a * dt)
            if abs(self.free - 3060) < 12 and valve >= 2: self.free = 3060; s["STEAM_TURBINE_2_RPM"] = 3060 + self.offset
            else: s["STEAM_TURBINE_2_RPM"] = self.free
        else:
            self.free = s["STEAM_TURBINE_2_RPM"] = 3060 if P > 20 and valve >= 2 else max(0, rpm - 60 * dt)
        s["GENERATOR_2_KW"] = kw = 94.5 * valve * P * s["STEAM_TURBINE_2_RPM"] / 3060 if s["STEAM_TURBINE_2_RPM"] else 0
        surplus = kw / 1000 - (0 if s["GENERATOR_2_BREAKER"] else 20)
        s["RES_EFFECTIVELY_DERIVED_ENERGY_MW"] = max(0, surplus); self.max_mw = max(self.max_mw, surplus)


class Call:
    """A mod request answered after the time it took in the game."""
    def __init__(self, sim, control, state): self.sim, self.control, self.state, self.t0, self.done = sim, control, state, sim.clock.t, None
    @property
    def result(self):
        if not self.done:
            c = self.control
            if self.sim.clock.t - self.t0 >= (23 if c == "BREAKER_3" else 4 if c == "RPM_3" else 0.7 if c.startswith("PANEL") else 1.8): self.done = self.sim.press(c, self.state)
        return self.done


class Now:
    """Runs a guard's background request at once."""
    def __init__(self, target, daemon): self.target = target
    def start(self): self.target()
    def is_alive(self): return False


def run(minutes, event=None, began=-22, driver=fast.FastDriver, **setup):
    with tempfile.TemporaryDirectory() as d:
        folder, clock = pathlib.Path(d), Clock()
        sim, log, glog = Sim(clock), Quiet(clock), Quiet(clock)
        for k, v in setup.items(): setattr(sim, k, v)
        sim.webs, sim.restarted = [], False
        sim.game = 22.0; sim.guard_on = sim.driver_on = True; sim.folder = folder  # 22 s for the player to appear and the webserver to start
        fastguard.threading = type("T", (), {"Thread": Now})
        if setup.get("checked", True): (folder / fast.CHECKED).write_text("x")
        g = fastguard.FastGuard(sim, glog, folder, wall=lambda: clock.t, same=lambda: not sim.restarted)
        dr = driver(sim, log, folder, mod_call=Call, wall=lambda: clock.t, began=began, web=lambda: sim.webs.append(clock.t), same=lambda: not sim.restarted)
        sim.hot = 0; sim.low = 39000; sim.trace = []
        for i in range(int(minutes * 240)):
            if driver is fast.ColdStartBenchmark and dr.ended:
                break
            clock.t = i / 4
            before = sim.s["CORE_TEMP"]
            if event: event(clock.t, sim)
            sim.step(0.25)
            sim.hot = max(sim.hot, sim.s["CORE_TEMP"]); sim.low = min(sim.low, sim.s["COOLANT_SEC_2_LIQUID_VOLUME"])
            if sim.guard_on and not g.over: g.poll()
            if i % 4 == 0:
                if sim.driver_on: dr.tick(1)
                if i % 60 == 0: sim.trace.append((clock.t - began, sim.s["TIME"], sim.s["GAME_SIM_SPEED"], *(round(sim.s[k], 1) for k in ("PRESSURIZER_TEMPERATURE", "CORE_TEMP", "RODS_POS_ACTUAL", "COOLANT_SEC_2_PRESSURE", "COOLANT_SEC_2_LIQUID_VOLUME", "STEAM_TURBINE_2_RPM")), round(sim.s["GENERATOR_2_KW"] / 1000, 1)))
        sim.tripped = (folder / guard.TRIP).read_text() if (folder / guard.TRIP).exists() else None
        return sim, dr, log, glog


def mmss(x): return f"{int(x) // 60}:{int(x) % 60:02d}" if x is not None else "never"
def check(name, ok, info=""): print(("ok    " if ok else "FAIL  ") + name, info); check.bad += not ok
check.bad = 0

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
