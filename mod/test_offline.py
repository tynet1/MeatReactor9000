"""Offline tests. A crude made-up plant with its own clock: it checks the scripts' logic, not the game's physics."""
import http.server, json, pathlib, sys, tempfile, threading, time, urllib.parse
import city_answer, drive, guard, nuc, web_start


class Quiet:
    def __init__(self): self.rows = []
    def write(self, kind, quiet=False, **d): self.rows.append((kind, d))
    def kinds(self): return [k for k, _ in self.rows]


class Sim:
    """Plays both the webserver and the plant."""
    def __init__(self, clock):
        self.clock, self.down, self.posts, self.reads = clock, False, [], 0
        self.s = {n: 0.0 for n in nuc.NAMES}
        self.s.update(GAME_SIM_SPEED=1.0, CORE_TEMP=15.0, CORE_PRESSURE=1.0, CORE_INTEGRITY=100.0, CORE_BAY_1_STATE=2, RODS_POS_ORDERED="",
                      RODS_POS_ACTUAL=100.0, COOLANT_SEC_2_LIQUID_VOLUME=39000.0, CONDENSER_PRESSURE=1.0, MSCV_2_OPENING_ACTUAL=100.0,
                      GENERATOR_2_BREAKER=True, VACUUM_RETENTION_TANK_VOLUME=1000.0, CONDENSER_VACUUM_PUMP_MODE="STARTUP",
                      GENERATOR_0_BREAKER=True, GENERATOR_1_BREAKER=True, EMERGENCY_GENERATOR_1_MODE="MANUAL", PRESSURIZER_PRESSURE=1.0, PRESSURIZER_TEMPERATURE=15.0, STEAM_TURBINE_2_INSTALLED=True)
        self.s.update({n: 100.0 for n in nuc.BANKS_ORDERED + nuc.BANKS_ACTUAL}); self.key_works = True; self.unreadable = None; self.only_three = False; self.more_bays = 0; self.bad_load = False; self.s.update({f"CORE_BAY_{i}_STATE": 0 for i in range(2, 10)}); self.moved_unlinked = False; self.answer_at = 60; self.city = None; self.history = False
        self.want = {"rods": 100.0, "mscv": 100.0, "bypass": 0.0, "core": 0.0, "sec": 0.0}
        self.starts_at = 97.0; self.mods, self.water_at, self.fuel_at, self.hot = set(), None, None, 1.0
        self.max_rpm = 0; self.no_power = False; self.offset = -9; self.early = []; self.screen = True; self.tablet = self.page = False; self.requested = False; self.closed_at = None
        self.s.update(EMERGENCY_GENERATOR_1_STATUS="GENERANDO", COOLANT_CORE_CIRCULATION_PUMP_2_STATUS=4, COOLANT_SEC_CIRCULATION_PUMP_2_STATUS=4)

    def press(self, control, state):
        """A mod request, as the game behaved in run 2."""
        s, m = self.s, self.mods
        if control == "PLAYER/tablet":
            if self.tablet == (state == "on"): return {"outcome": "refused", "detail": "the tablet is already " + state}
            self.tablet, self.page = state == "on", False; return {"outcome": "clicked"}
        elif control == "TABLET/COMUNICACION":
            if not self.tablet or not self.screen: return {"outcome": "refused", "detail": "no control has this id on the open tablet page"}
            self.page, self.history = True, False; return {"outcome": "clicked"}
        elif control == "TABLET/Message_history":
            if not self.page: return {"outcome": "refused", "detail": "no control has this id on the open tablet page"}
            self.history = True; return {"outcome": "clicked"}
        elif control == "LIST":
            lines = ["09:33", "Communications center"]
            if self.history and self.requested:
                lines.append("D: 0 | 09:24\nSENT: Nucleares is preparing to connect to the grid.")
                if self.clock.t > self.answer_at: lines.append("D: 0 | 09:36\nRECEIVED: " + (self.city or "You are approved to connect at 10:00 hrs. We sent an estimated demand profile."))
            return {"list": "text", "outcome": "success", "lines": lines}
        elif control == nuc.ALL_BANKS:
            if not self.key_works: return {"outcome": "failed", "detail": "made up"}
            m.add(control)
        elif control == "START_OPERATIONS":
            if not self.page: return {"outcome": "refused", "detail": "the tablet's communications screen is not open"}
            assert not self.requested, "sent twice"; self.requested = True
        elif control == "RPM_3":
            assert s["GENERATOR_2_BREAKER"]; self.offset += 1 if state == "raise" else -1
        elif state == "off": m.discard(control); self.early = [c for c in self.early if c != control]
        else:
            m.add(control)
            if control == "PANEL_REFRIGERANTE": s["COOLANT_CORE_CIRCULATION_PUMP_2_STATUS"] = 0
            if control == "PANEL_EVAPORADOR": s["COOLANT_SEC_CIRCULATION_PUMP_2_STATUS"] = 0
            if not control.startswith(("PANEL", "SUMIN", "KEY/")): assert s["POWER_FROM_EXTERNAL_KW"], "switched on without external power"
            if control == "REF_INICIAR_CIRCULACION_03" and getattr(self, "bad_start", 0): self.early.append(control); self.bad_start = 0
        r = {"outcome": "success"}
        if control.startswith("SUMIN"): r["supply_light"] = "0.5/0.5/0.5" if self.clock.t < getattr(self, "light_at", 0) else "0/1/0"
        return r

    def read(self, names=None):
        self.reads += 1
        if self.down: raise nuc.Down("made-up failure")
        while self.more_bays: self.s[f"CORE_BAY_{self.more_bays + 1}_STATE"] = 2; self.more_bays -= 1
        out = {k: v for k, v in self.s.items() if k != self.unreadable}
        if self.only_three: out.update(few)
        return out

    def post(self, name, value):
        assert name in nuc.COMMANDS and self.s["GAME_SIM_SPEED"], (name, value)
        self.posts.append((self.clock.t, name, value)); s = self.s
        if name == "RODS_ALL_POS_ORDERED":
            self.want["rods"] = float(value)
            linked = nuc.ALL_BANKS in self.mods; self.moved_unlinked |= not linked
            for n in nuc.BANKS_ORDERED[:9 if linked else 1]: s[n] = float(value)
        elif name == "MSCV_2_OPENING_ORDERED": self.want["mscv"] = float(value)
        elif name == "STEAM_TURBINE_2_BYPASS_ORDERED": self.want["bypass"] = float(value)
        elif name in ("CORE_BAY_2_FUEL_LOADING", "CORE_BAY_3_FUEL_LOADING"):
            s[name.replace("FUEL_LOADING", "STATE")] = 1; self.bad_load |= s["RODS_POS_ACTUAL"] < 99.8
        elif name == "CORE_BAY_1_FUEL_LOADING": self.fuel_at = self.fuel_at or self.clock.t + 40
        elif name == "CORE_OPERATION_MODE": s[name] = 1
        elif name == "CONDENSER_VACUUM_PUMP_START_STOP": s["CONDENSER_VACUUM_PUMP_ACTIVE"] = True
        elif name == "CONDENSER_VACUUM_PUMP_MODE": s[name] = value
        elif name == "EMERGENCY_GENERATOR_1_MODE":
            s[name] = "AUTOMATICO" if value == "AUTO" else value
            if value == "AUTO":
                assert "SUMINISTRO_EXTERNO_EN_DISTRIBUCION" in self.mods
                s["EMERGENCY_GENERATOR_1_STATUS"] = "INACTIVO"; s["POWER_FROM_EXTERNAL_KW"] = 0.0 if self.no_power else 214.0
        elif name == "EMERGENCY_GENERATOR_1_START_STOP": s["EMERGENCY_GENERATOR_1_STATUS"] = "GENERANDO"
        elif name.startswith("STEAM_EJECTOR"): s[name + "_ORDERED"] = float(value)
        elif name.endswith("_SWITCH"): s[name] = value == "True"
        else: s[name] = float(value)

    def step(self, dt):
        s, w = self.s, self.want
        dt *= s["GAME_SIM_SPEED"]
        def go(name, target, rate): s[name] += max(-rate * dt, min(rate * dt, target - s[name]))
        for o, a in zip(nuc.BANKS_ORDERED, nuc.BANKS_ACTUAL): go(a, s[o], 0.5)
        s["RODS_POS_ACTUAL"] = sum(s[a] for a in nuc.BANKS_ACTUAL) / 9
        go("MSCV_2_OPENING_ACTUAL", w["mscv"], 5); go("STEAM_TURBINE_2_BYPASS_ACTUAL", w["bypass"], 5)
        pump = s["COOLANT_CORE_CIRCULATION_PUMP_2_ORDERED_SPEED"] if "REF_INICIAR_CIRCULACION_03" in self.mods and not self.early else 0
        go("COOLANT_CORE_CIRCULATION_PUMP_2_SPEED", pump, 1)
        go("COOLANT_SEC_CIRCULATION_PUMP_2_SPEED", s["COOLANT_SEC_CIRCULATION_PUMP_2_ORDERED_SPEED"] if "CON_INICIAR_CIRCULACION_03" in self.mods else 0, 1)
        if "PRE_CALENTADORES" in self.mods: go("PRESSURIZER_PRESSURE", 158, 1.5); go("PRESSURIZER_TEMPERATURE", 349, 3)
        if self.fuel_at and self.clock.t >= self.fuel_at: s["CORE_BAY_1_STATE"] = 1
        T = s["CORE_TEMP"]
        if s["CORE_BAY_1_STATE"] == 1 and s["RODS_POS_ACTUAL"] < self.starts_at:
            s["CORE_STATE"] = 1
            T += dt * self.hot * 0.32 * (self.starts_at - s["RODS_POS_ACTUAL"]) * (1 - T / 335)
        elif T > 20: T -= 0.3 * dt
        s["CORE_TEMP"] = T; s["CORE_PRESSURE"] = max(1, s["PRESSURIZER_PRESSURE"])
        steam = max(1, (max(0, T - 30) / 100) ** 4); s["COOLANT_SEC_2_PRESSURE"] = steam
        flow = min(1, (s["MSCV_2_OPENING_ACTUAL"] + s["STEAM_TURBINE_2_BYPASS_ACTUAL"]) / 30)
        s["STEAM_GEN_2_OUTLET"] = out = 2.4 * flow * min(1, max(0, T - 100) / 180)
        speed = s["COOLANT_SEC_CIRCULATION_PUMP_2_SPEED"]
        if speed > 5 and self.water_at is None: self.water_at = self.clock.t + 170
        s["STEAM_GEN_2_INLET"] = inn = 0.09 * speed if self.water_at and self.clock.t > self.water_at else 0
        s["COOLANT_SEC_2_LIQUID_VOLUME"] += (inn - out) * 8 * dt
        if steam > 4: s["VACUUM_RETENTION_TANK_VOLUME"] += 5 * dt
        if s["CONDENSER_VACUUM_PUMP_ACTIVE"]: go("CONDENSER_PRESSURE", 0.05, 0.01)
        vac = max(0, 1 - s["CONDENSER_PRESSURE"]) if s["CONDENSER_PRESSURE"] < 0.5 else 0
        if s["GENERATOR_2_BREAKER"]:
            a = 0.78 * (min(1, steam / 60) * min(s["MSCV_2_OPENING_ACTUAL"], 25) * vac - 2.0)
            self.free = max(0, getattr(self, "free", 0) + a * dt)
            if abs(self.free - 3060) < 12 and s["MSCV_2_OPENING_ACTUAL"] >= 2: self.free = 3060; s["STEAM_TURBINE_2_RPM"] = 3060 + self.offset  # holds itself
            else: s["STEAM_TURBINE_2_RPM"] = self.free
        else: s["STEAM_TURBINE_2_RPM"] = 3060
        self.max_rpm = max(self.max_rpm, s["STEAM_TURBINE_2_RPM"])


class Clock:
    t = 0.0


class SimCall:
    """A mod request answered after a few simulated seconds."""
    def __init__(self, sim, control, state):
        self.sim, self.control, self.state, self.t0, self.done = sim, control, state, sim.clock.t, None
    @property
    def result(self):
        if self.done: return self.done
        age = self.sim.clock.t - self.t0
        if self.control == "BREAKER_3":
            if age > 12 and self.sim.s["STEAM_TURBINE_2_RPM"] == 3061:
                self.sim.closed_at = self.sim.clock.t
                self.sim.s["GENERATOR_2_BREAKER"] = False; self.done = {"outcome": "success"}
            elif age > 30: self.done = {"outcome": "not_clicked", "detail": "made up"}
        elif age > 1.5: self.done = self.sim.press(self.control, self.state)
        return self.done


def run(minutes, event=None, guard_until=1e9, hot=1.0, approved=0, **setup):
    with tempfile.TemporaryDirectory() as d:
        folder, clock, log, glog = pathlib.Path(d), Clock(), Quiet(), Quiet()
        sim = Sim(clock); sim.hot = hot; sim.folder = folder
        for k, v in setup.items(): setattr(sim, k, v)
        if approved is not None: (folder / drive.CLOSE_FILE).write_text(str(approved))
        sim.mod = lambda control, state, timeout: sim.press(control, state)  # the guard's own request
        guard.time = type("T", (), {"time": staticmethod(lambda: clock.t)})
        g, dr = guard.Guard(sim, glog, folder), drive.Driver(sim, log, folder, mod_call=SimCall, wall=lambda: clock.t)
        sim.min_rods = 100; sim.volumes = []; sim.max_rise = 0; sim.max_temp = 0
        for i in range(int(minutes * 60)):
            clock.t = float(i)
            sim.s["TIME_STAMP"] = 546 + i / 10
            before = sim.s["CORE_TEMP"]; sim.step(1); sim.max_rise = max(sim.max_rise, sim.s["CORE_TEMP"] - before)
            if event: event(i, sim)
            if i % 3 == 0 and i < guard_until: g.poll()
            dr.tick(1)
            sim.max_temp = max(sim.max_temp, sim.s["CORE_TEMP"]); sim.min_rods = min(sim.min_rods, sim.s["RODS_POS_ACTUAL"]); sim.volumes.append(sim.s["COOLANT_SEC_2_LIQUID_VOLUME"])
        sim.tripped = (folder / guard.TRIP).exists()
        sim.close_file = (folder / drive.CLOSE_FILE).read_text() if (folder / drive.CLOSE_FILE).exists() else None
        guard.time = time
        return sim, dr, log, glog


def check(name, ok, info=""):
    print(("ok    " if ok else "FAIL  ") + name, info); check.bad += not ok
check.bad = 0

# 1. a normal start
sim, dr, log, glog = run(45)
when = {k: d for k, d in log.rows if k == "ON_GRID"}
check("normal start reaches the grid", "ON_GRID" in log.kinds() and not sim.tripped, when)
check("  guard practised once, before fuel", log.kinds().count("guard_test_passed") == 1 and [d["step"] for k, d in log.rows if k == "rods_step"][:3] == ["test-in", "fuel", "96"])
check("  rods went out step by step and came back to 93", sim.min_rods >= 89.9 and dr.rods == "93", [d["step"] for k, d in log.rows if k == "rods_step"])
check("  turbine never above 3400", sim.max_rpm < 3400, round(sim.max_rpm))
check("  steam generator stayed 30000 to 42000", 30000 < min(sim.volumes) and max(sim.volumes) < 42000, (round(min(sim.volumes)), round(max(sim.volumes))))
check("  final settings", (sim.want["mscv"], sim.s["CONDENSER_VACUUM_PUMP_MODE"]) == (4, "OPERATIONAL") and sim.want["bypass"] >= 27, sim.want)
print("      stuck or unusual:", sorted({k for k in log.kinds() if k.isupper() or k.startswith(("STUCK", "waiting"))}))
check("  ten presses of RPM raise, levers first", dr.trims == 10 and sim.offset == 1 and not dr.switches and set(drive.PANELS) <= sim.mods, dr.trims)
fuel_t = next(t for t, n, v in sim.posts if n == "CORE_BAY_1_FUEL_LOADING"); check("  fuel was loaded once", sum(n == "CORE_BAY_1_FUEL_LOADING" for _, n, _ in sim.posts) == 1, f"at {fuel_t:.0f} s")

# 2. core pump fails while the rods are out
def fail(i, s):
    if s.s["CORE_TEMP"] > 150: s.mods.discard("REF_INICIAR_CIRCULACION_03")
sim, dr, log, glog = run(25, fail)
check("pump failure: guard puts the rods in and they stay in", sim.tripped and sim.s["RODS_POS_ACTUAL"] == 100, [d for k, d in glog.rows if k == "GUARD_TRIPPED"])
t_trip = [t for t, n, v in sim.posts if n == "RODS_ALL_POS_ORDERED" and v == "100"][1]  # the first is the practice
check("  driver never moved them afterwards", all(v == "100" for t, n, v in sim.posts if n == "RODS_ALL_POS_ORDERED" and t > t_trip))

# 3. a core that heats twice as fast
sim, dr, log, glog = run(25, hot=2.2)
check("fast core: goes back in on the rise limit", "rods_back_to_93" in log.kinds() or "rods_in_to_95" in log.kinds(), [d["reason"] for k, d in log.rows if k.startswith("rods_") and "reason" in d])

# 4. guard stops
sim, dr, log, glog = run(25, guard_until=700)
check("guard not running: driver puts the rods in", "GUARD_NOT_RUNNING" in log.kinds() and sim.s["RODS_POS_ACTUAL"] == 100)

# 5. reads fail for 20 s, and the game is paused for 60 s
def rough(i, s):
    s.down = 500 <= i < 520 or i % 97 == 0
    s.s["GAME_SIM_SPEED"] = 0.0 if 600 <= i < 660 else 1.0
sim, dr, log, glog = run(45, rough)
check("failed reads and a pause: still reaches the grid, nothing sent while paused", "ON_GRID" in log.kinds() and not any(600 <= t < 660 for t, *_ in sim.posts))

# 5b. external power
sim, dr, log, glog = run(10, no_power=True)
check("no external power: generator back in manual and running, nothing else sent", {n for _, n, _ in sim.posts} == {"EMERGENCY_GENERATOR_1_MODE", "EMERGENCY_GENERATOR_1_START_STOP"} and sim.s["EMERGENCY_GENERATOR_1_MODE"] == "MANUAL" and sim.s["EMERGENCY_GENERATOR_1_STATUS"] == "GENERANDO" and len(dr.switches) == 4, sim.posts)
sim, dr, log, glog = run(4, light_at=1e9)
check("light never green: the generator is not touched", sim.posts == [] and "waiting_for_external_light" in log.kinds())
sim, dr, log, glog = run(45, light_at=60)
check("light green late: carries on", "ON_GRID" in log.kinds() and min(t for t, *_ in sim.posts) >= 60)

# 5c. a pump that was switched on without effect
sim, dr, log, glog = run(45, bad_start=1)
check("core pump does not turn: switched off and on once, then on the grid", log.kinds().count("core_pump_off_and_on") == 1 and "ON_GRID" in log.kinds())

# 5d. approval and the tablet
sim, dr, log, glog = run(45, approved=None, answer_at=1e9)
check("no answer from the city: everything but the breaker", "ON_GRID" not in log.kinds() and "waiting_for_approval_file" in log.kinds() and sim.s["STEAM_TURBINE_2_RPM"] == 3061)
sim, dr, log, glog = run(50, approved=546 + 240)
check("approved later: closes only then", sim.closed_at is not None and sim.closed_at >= 2400, sim.closed_at)
def screen(i, s): s.screen = i > 200
sim, dr, log, glog = run(45, screen)
check("communications page missing at first: retries, and the rest carries on", "START_OPERATIONS_FAILED" in log.kinds() and sim.requested and not sim.tablet and "ON_GRID" in log.kinds())
sim, dr, log, glog = run(45, offset=6)
check("speed too high: lowers it to 3061", "ON_GRID" in log.kinds() and dr.trims == 5, dr.trims)

sim, dr, log, glog = run(45, approved=None)
check("city's answer read from the tablet: 600, then on the grid", sim.close_file == "600" and "ON_GRID" in log.kinds() and not sim.tablet, sim.closed_at)
sim, dr, log, glog = run(30, approved=None, city="Your request is being studied.")
check("unclear answer: waits, writes nothing", sim.close_file is None and "ON_GRID" not in log.kinds() and "no_clear_answer_from_the_city_yet" in log.kinds())
ASK = "D: 0 | 09:24\nSENT: Nucleares is preparing to connect to the grid."; OK = "RECEIVED: You are approved to connect at {} hrs. We sent an estimated demand profile."
got = [drive.approved_time(x) for x in ([ASK, "D: 0 | 09:25\nRECEIVED: We received your request to connect. Standby.", "D: 0 | 09:36\n" + OK.format("10:00")], [ASK, "D: 0 | 09:36\n" + OK.format("25:00")],
       [ASK], [], None, ["D: 0 | 09:36\n" + OK.format("10:00")], [ASK, "D: 0 | 09:36\n" + OK.format("10:00"), "D: 0 | 09:40\nRECEIVED: Your approval is cancelled."], [ASK, "D: 0 | 23:50\n" + OK.format("00:10")],
       ["D: 2 | 09:24\nSENT: Nucleares is preparing to connect to the grid.", "D: 2 | 09:36\n" + OK.format("10:05")], ["D: 0 | 09:36\n" + OK.format("10:00"), "D: 1 | 09:24\nSENT: Nucleares is preparing to connect to the grid."])]
check("approved time: only what is beyond doubt", got == [600, None, None, None, None, None, None, None, 3485, None], got)

# 5e. rod banks
sim, dr, log, glog = run(45)
check("all-banks key is switched on before anything moves the rods", not sim.moved_unlinked and dr.key_on and "ON_GRID" in log.kinds() and "rod_banks_linked" in log.kinds())
sim, dr, log, glog = run(20, key_works=False)
check("key does not work: rods and fuel are not touched", not any(n in ("RODS_ALL_POS_ORDERED", "CORE_BAY_1_FUEL_LOADING") for _, n, _ in sim.posts) and "waiting_for_all_rod_banks" in log.kinds() and "STUCK_mod_switch" in log.kinds())
sim, dr, log, glog = run(20, unreadable=nuc.BANKS_ACTUAL[4])
check("a bank that can't be read: rods and fuel are not touched", not any(n in ("RODS_ALL_POS_ORDERED", "CORE_BAY_1_FUEL_LOADING") for _, n, _ in sim.posts))
few = dict(RODS_QUANTITY=24, **{n: None for n in nuc.BANKS_ACTUAL[3:]})
check("three banks: the other six are not waited for, but a missing third is", nuc.banks({**Sim(Clock()).s, **few}) == [100.0] * 3 and nuc.banks({**Sim(Clock()).s, **few, nuc.BANKS_ACTUAL[2]: None}) is None and nuc.banks({**Sim(Clock()).s, **few, "RODS_QUANTITY": None}) is None)
sim, dr, log, glog = run(45, only_three=True)
check("three banks: reaches the grid", "ON_GRID" in log.kinds() and not sim.moved_unlinked)
sim, dr, log, glog = run(60, only_three=True, more_bays=2, hot=3.0)
check("three fuel blocks: all loaded once, with the rods in, before the core starts", sorted(n for _, n, _ in sim.posts if "FUEL" in n) == [f"CORE_BAY_{i}_FUEL_LOADING" for i in (1, 2, 3)] and not sim.bad_load and [d["bays"] for k, d in log.rows if k == "fuel_in"] == [[1, 2, 3]] and "ON_GRID" in log.kinds())
check("three fuel blocks: finer steps, never past 94, core never above 335", sim.min_rods >= 93.9 and sim.max_temp < 335 and not sim.tripped, (round(sim.min_rods, 2), round(sim.max_temp)))
def jam(i, s): s.s[nuc.BANKS_ACTUAL[4]] = 100.0
sim, dr, log, glog = run(20, jam)
check("a bank that stays behind: no fuel", not any(n == "CORE_BAY_1_FUEL_LOADING" for _, n, _ in sim.posts) and "STUCK_rods_do_not_reach_98" in log.kinds())
sim, dr, log, glog = run(45, starts_at=94.2)
check("a core that starts later: steps out until it does", [d["at"] for k, d in log.rows if k == "core_started"] == [94.0] and sim.min_rods >= 89.9 and "ON_GRID" in log.kinds(), (dr.base, round(sim.min_rods, 1)))
sim, dr, log, glog = run(20, starts_at=80.0)
check("a core that never starts: stops at 90", 89.9 <= sim.min_rods <= 90.1 and "STUCK_core_state" in log.kinds() and not sim.tripped, sim.min_rods)

# 5f. the plant it was built for
loops = lambda *full: json.dumps({f"Loop_{i}": {"Primary_Pump": True, "Secondary_Pump": True, "Steam_Generator": i + 1 in full, "Turbine": i + 1 in full} for i in range(3)})
check("plant check: loop 3 only passes; three loops, Advanced and unreadable do not", drive.other_plant({"GAME_DIFFICULTY": 1, "INSTALLED_LOOPS_JSON": loops(3)}) == []
      and [len(drive.other_plant(x)) for x in ({"GAME_DIFFICULTY": 1, "INSTALLED_LOOPS_JSON": loops(1, 2, 3)}, {"GAME_DIFFICULTY": 2, "INSTALLED_LOOPS_JSON": loops(1, 2, 3)}, {}, {"GAME_DIFFICULTY": 1, "INSTALLED_LOOPS_JSON": "x"})] == [1, 2, 2, 1])

# 5g. guard: banks and loops 1 and 2
class Bench:
    """A guard on a hot plant at rods 93, polled by hand."""
    def __init__(self, d, **s):
        self.sim, self.log, self.trip = Sim(Clock()), Quiet(), pathlib.Path(d) / guard.TRIP
        self.sim.mod = lambda c, st, t: self.sim.press(c, st)
        self.sim.s.update({"CORE_TEMP": 300.0, "RODS_POS_ACTUAL": 93.0, "COOLANT_CORE_CIRCULATION_PUMP_2_SPEED": 50.0, **{n: 93.0 for n in nuc.BANKS_ORDERED + nuc.BANKS_ACTUAL}, **s})
        self.g = guard.Guard(self.sim, self.log, pathlib.Path(d))
    def poll(self, n):
        for _ in range(n):
            self.g.poll()
            if self.g.linking: self.g.linking.join()
        return self.trip.exists()
def bench(polls, **s):
    with tempfile.TemporaryDirectory() as d: b = Bench(d, **s); return b.poll(polls), b
P = "COOLANT_CORE_CIRCULATION_PUMP_0_"; S = "COOLANT_SEC_CIRCULATION_PUMP_0_"
tripped, b = bench(30, CORE_TEMP=371.0)
check("guard: banks not linked: switches the key on, and all nine go in", tripped and nuc.ALL_BANKS in b.sim.mods and all(b.sim.s[n] == 100 for n in nuc.BANKS_ORDERED) and "GUARD_BANKS_DO_NOT_FOLLOW" in b.log.kinds())
low = {**{n: 100.0 for n in nuc.BANKS_ORDERED + nuc.BANKS_ACTUAL}, "RODS_POS_ACTUAL": 99.9, nuc.BANKS_ACTUAL[5]: 93.0}
check("guard: one bank still out counts as out", guard.problem({**b.sim.s, **low, "RODS_POS_ORDERED": 100.0, "CORE_TEMP": 371.0}) is not None)
check("guard: loops 1 and 2 not in use are ignored", not bench(300, COOLANT_SEC_0_LIQUID_VOLUME=0.0)[0])
check("guard: loop 1 low on water, in use", bench(3, **{S + "ORDERED_SPEED": 10.0, S + "SPEED": 10.0, P + "ORDERED_SPEED": 50.0, P + "SPEED": 50.0, "COOLANT_SEC_0_LIQUID_VOLUME": 21900.0})[0])
check("guard: loop 1 on the grid without a core pump", not bench(200, GENERATOR_0_BREAKER=False, COOLANT_SEC_0_LIQUID_VOLUME=39000.0)[0] and bench(243, GENERATOR_0_BREAKER=False, COOLANT_SEC_0_LIQUID_VOLUME=39000.0)[0])
check("guard: secondary pump of loop 1 stopped", bench(45, **{S + "ORDERED_SPEED": 10.0, P + "ORDERED_SPEED": 50.0, P + "SPEED": 50.0, "COOLANT_SEC_0_LIQUID_VOLUME": 39000.0})[0])
with tempfile.TemporaryDirectory() as d:
    b = Bench(d, **{P + "ORDERED_SPEED": 50.0, "COOLANT_SEC_0_LIQUID_VOLUME": 39000.0}); early = b.poll(100); b.sim.s[P + "SPEED"] = 50.0; early |= b.poll(5); b.sim.s[P + "SPEED"] = 30.0
    check("guard: core pump of loop 1 may start up, and trips once it has run and fails", not early and b.poll(3))

# 5h. starting the webserver
class Tablet:
    def __init__(self, title="Webserver", ours=True, already=False): self.title, self.ours, self.on, self.asked = title, ours, already, []
    def read(self, names):
        if not self.on: raise nuc.Down("off")
        return {"GAME_SIM_SPEED": 1}
    def mod(self, control, state, timeout):
        self.asked.append(control)
        if control == "DIALOG/accept": self.on = True
        return {"outcome": "clicked", "open": True, "opened_by_request": self.ours, "Titulo": self.title, "Input": ""}
def web(**k): t = Tablet(**k); return web_start.main(t, Quiet(), wait=lambda x: None), t.asked
check("webserver: started through the tablet, and the tablet is closed", web()[0] and web()[1][-1] == "PLAYER/tablet" and web_start.START in web()[1])
check("webserver: another window is not accepted, and nothing is pressed if it runs", not web(title="Delete game")[0] and "DIALOG/accept" not in web(title="Delete game")[1] + web(ours=False)[1] and web(already=True) == (True, []))

# 6. two bad readings are not enough, three are; failed reads between them do not reset the count
with tempfile.TemporaryDirectory() as d:
    sim = Sim(Clock()); g = guard.Guard(sim, Quiet(), pathlib.Path(d)); sim.mods.add(nuc.ALL_BANKS); sim.s.update({n: 93.0 for n in nuc.BANKS_ORDERED}, RODS_POS_ACTUAL=93.0, COOLANT_CORE_CIRCULATION_PUMP_2_SPEED=50.0, CORE_TEMP=371.0)
    g.poll(); g.poll(); two = (pathlib.Path(d) / guard.TRIP).exists(); sim.down = True; g.poll(); sim.down = False; g.poll()
    check("guard trips on the third bad reading", not two and (pathlib.Path(d) / guard.TRIP).exists() and sim.want["rods"] == 100)
    for key, bad in (("CORE_PRESSURE", 216), ("CORE_INTEGRITY", 99.9), ("COOLANT_CORE_CIRCULATION_PUMP_2_SPEED", 39), ("COOLANT_SEC_2_LIQUID_VOLUME", 21900), ("CORE_TEMP", 371)):
        good = {**sim.s, "CORE_TEMP": 300.0, "RODS_POS_ACTUAL": 93.0, "RODS_POS_ORDERED": 93.0}
        check(f"  limit on {key}", guard.problem(good) is None and guard.problem({**good, key: bad}) is not None)

# 6b. a stopped secondary pump trips it too, but not before the pump had time to start
with tempfile.TemporaryDirectory() as d:
    sim = Sim(Clock()); g = guard.Guard(sim, Quiet(), pathlib.Path(d)); trip = pathlib.Path(d) / guard.TRIP
    pump = "COOLANT_SEC_CIRCULATION_PUMP_2_"
    sim.s.update({"RODS_POS_ORDERED": 93.0, "RODS_POS_ACTUAL": 93.0, "COOLANT_CORE_CIRCULATION_PUMP_2_SPEED": 50.0, "CORE_TEMP": 300.0, pump + "ORDERED_SPEED": 8.0, pump + "SPEED": 0.0})
    for _ in range(guard.PUMP_POLLS - 1): g.poll()
    sim.s[pump + "SPEED"] = 8.0; g.poll(); sim.s[pump + "SPEED"] = 0.0
    for _ in range(guard.PUMP_POLLS + 1): g.poll()
    early = trip.exists(); g.poll()
    check("guard trips on a stopped secondary pump, after 10 seconds", not early and trip.exists() and sim.want["rods"] == 100)

# 7. the real webserver and mod code, against a fake server and folder
class H(http.server.BaseHTTPRequestHandler):
    got = []
    def log_message(self, *a): pass
    def do_GET(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query); names = q["value"][0].split(",")
        body = json.dumps({"values": {n: ("no such" if n == "BAD" else 1.5) for n in names}, "errors": {"404": ["BAD"]} if "BAD" in names else {}}).encode()
        self.send_response(404 if "BAD" in names else 200); self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        H.got.append(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)); self.send_response(200); self.end_headers()
srv = http.server.HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}/"
with tempfile.TemporaryDirectory() as d:
    d = pathlib.Path(d); (d / "results").mkdir(); p = nuc.Plant(Quiet(), live=True, base=base, mod_dir=d)
    check("http: reads, and drops unknown names", p.read(["CORE_TEMP", "BAD"]) == {"CORE_TEMP": 1.5})
    p.post("RODS_ALL_POS_ORDERED", "96"); check("http: command format", H.got == [{"variable": ["RODS_ALL_POS_ORDERED"], "value": ["96"]}])
    def refused(f):
        try: f()
        except (ValueError, RuntimeError): return True
    check("http: refuses commands not on the list, and any when not live", refused(lambda: p.post("CORE_SCRAM_BUTTON", "1")) and refused(lambda: nuc.Plant(Quiet(), base=base).post("RODS_ALL_POS_ORDERED", "96")) and len(H.got) == 1)
    def answer():
        while not (d / "request.txt").exists(): time.sleep(0.02)
        text = (d / "request.txt").read_text(); (d / "request.txt").unlink(); c, st = text.split()
        (d / "results" / "x.json").write_text(json.dumps({"control": c, "requested": st, "outcome": "success"}))
    threading.Thread(target=answer, daemon=True).start()
    check("mod: request and result", p.mod("BREAKER_3", "close", 5)["outcome"] == "success")
    def listing():
        while not (d / "request.txt").exists(): time.sleep(0.02)
        (d / "request.txt").unlink(); (d / "results" / "y.json").write_text(json.dumps({"list": "text", "outcome": "success", "lines": ["a"]}))
    threading.Thread(target=listing, daemon=True).start()
    check("mod: a list", p.mod("LIST", "text", 5).get("lines") == ["a"])
    check("mod: an unanswered request is withdrawn", p.mod("BREAKER_3", "close", 0.4)["outcome"] == "no_answer" and not (d / "request.txt").exists())
nuc.PORT, auto = srv.server_port, nuc.Plant(Quiet(), live=True); auto.base = None
check("http: finds the address by itself", auto.read(["CORE_TEMP"]) == {"CORE_TEMP": 1.5} and auto.host == "127.0.0.1")
srv.shutdown()
try: nuc.Plant(Quiet(), base=base, timeout=1).read(["CORE_TEMP"]); check("http: server gone", False)
except nuc.Down: check("http: server gone is reported as a failed read", True)
print("FAILED:" if check.bad else "all passed", check.bad or ""); sys.exit(bool(check.bad))
