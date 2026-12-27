"""A made-up plant for the offline tests of the fast startups. It follows rules fitted to the logs of 12/22 to 12/24; it is a model, not the game."""
import json, math, pathlib, tempfile
import drive, fast, fastguard, guard, nuc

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
    heat_scales, gain, bad_bay, furthest_out = True, 1.0, None, 93.2
    fuel_needs_pressure, vacuum_needs_steam = False, False  # two things the game might insist on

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
        green = control != drive.EXTERNAL or self.game >= getattr(self, "light_at", 0)
        return {"outcome": "success", "supply_light": "0/1/0" if green else "1/0/0"}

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
            assert float(value) >= self.furthest_out
            for n in nuc.BANKS_ORDERED[:3]: s[n] = float(value)
        elif name == "MSCV_2_OPENING_ORDERED": self.want["mscv"] = float(value)
        elif name == "STEAM_TURBINE_2_BYPASS_ORDERED": self.want["bypass"] = float(value)
        elif "FUEL_LOADING" in name:
            assert s["RODS_POS_ACTUAL"] >= 99.8 and s["GAME_SIM_SPEED"] == 1
            i = int(name[9])
            if i != self.bad_bay and not (self.fuel_needs_pressure and s["PRESSURIZER_PRESSURE"] < 150): self.loads.setdefault(i, self.clock.t + 4)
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
        if s["CONDENSER_VACUUM_PUMP_ACTIVE"]: s["VACUUM_RETENTION_TANK_VOLUME"] -= 1.25 * dt
        s["VACUUM_RETENTION_TANK_VOLUME"] = max(0, min(2000, s["VACUUM_RETENTION_TANK_VOLUME"]))
        if s["CONDENSER_VACUUM_PUMP_ACTIVE"] and not (self.vacuum_needs_steam and P < 4.2): go("CONDENSER_PRESSURE", 0.1, 0.02 * dt)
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


def run(minutes, event=None, began=-22, driver=fast.FastDriver, watch=fastguard.FastGuard, outer=None, **setup):
    with tempfile.TemporaryDirectory() as d:
        folder, clock = pathlib.Path(d), Clock()
        sim, log, glog = Sim(clock), Quiet(clock), Quiet(clock)
        for k, v in setup.items(): setattr(sim, k, v)
        sim.webs, sim.restarted, sim.next_tick = [], False, 0.0
        sim.game = 22.0; sim.guard_on = sim.driver_on = True; sim.folder = folder  # 22 s for the player to appear and the webserver to start
        fastguard.threading = type("T", (), {"Thread": Now})
        if setup.get("checked", True): (folder / fast.CHECKED).write_text("x")
        g = watch(sim, glog, folder, wall=lambda: clock.t, same=lambda: not sim.restarted)
        dr = driver(sim, log, folder, mod_call=Call, wall=lambda: clock.t, began=began, web=lambda: sim.webs.append(clock.t), same=lambda: not sim.restarted)
        top = sim.top = outer(dr, log, folder, clock, sim) if outer else dr  # what is ticked: the driver, or a program around it
        sim.hot = 0; sim.low = 39000; sim.tank = 2000; sim.trace = []
        for i in range(int(minutes * 240)):
            if driver is fast.ColdStartBenchmark and dr.ended: break
            clock.t = i / 4
            before = sim.s["CORE_TEMP"]
            if event: event(clock.t, sim)
            sim.step(0.25)
            sim.hot = max(sim.hot, sim.s["CORE_TEMP"]); sim.low = min(sim.low, sim.s["COOLANT_SEC_2_LIQUID_VOLUME"]); sim.tank = min(sim.tank, sim.s["VACUUM_RETENTION_TANK_VOLUME"])
            if (folder / "guard-stop").exists(): g.over = "guard-stop"
            if sim.guard_on and not g.over: g.poll()
            if clock.t >= sim.next_tick:
                sim.next_tick = clock.t + dr.period()
                if sim.driver_on and not getattr(top, "done", None): top.tick(dr.period())
            if i % 4 == 0:
                if i % 60 == 0: sim.trace.append((clock.t - began, sim.s["TIME"], sim.s["GAME_SIM_SPEED"], *(round(sim.s[k], 1) for k in ("PRESSURIZER_TEMPERATURE", "CORE_TEMP", "RODS_POS_ACTUAL", "COOLANT_SEC_2_PRESSURE", "COOLANT_SEC_2_LIQUID_VOLUME", "STEAM_TURBINE_2_RPM")), round(sim.s["GENERATOR_2_KW"] / 1000, 1)))
        sim.tripped = (folder / guard.TRIP).read_text() if (folder / guard.TRIP).exists() else None
        return sim, dr, log, glog


def mmss(x): return f"{int(x) // 60}:{int(x) % 60:02d}" if x is not None else "never"
def check(name, ok, info=""): print(("ok    " if ok else "FAIL  ") + name, info); check.bad += not ok
check.bad = 0
