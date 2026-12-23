"""Offline checks of power.py against a crude plant: a core that warms and cools, a steam generator and a resistor bank."""
import pathlib, tempfile
import guard, nuc, power


class Quiet:
    def __init__(self): self.rows = []
    def write(self, kind, quiet=False, **data): self.rows.append((kind, data))
    def kinds(self): return [k for k, _ in self.rows]


class Plant:
    """Loosely fitted to one evening: rods 92.8 lose heat slowly at 21 MW, 91.6 hold 40 MW near 310 C."""
    def __init__(self, folder, worth=1.0):
        self.folder, self.t, self.worth = folder, 0.0, worth
        self.core, self.steam, self.water, self.heat, self.demand = 276.0, 50.0, 38900.0, 21.0, 18.0
        self.now = {power.RODS: 92.6, power.BYPASS: 6.0, power.VALVE: 4.0, power.FEED: 8.0}
        self.want, self.sent = dict(self.now), []
        self.over = {}  # readings to fake
        self.lose = []  # the next order of each of these gets lost
        self.down = self.no_guard = self.stuck_pump = False
        self.capacity, self.top, self.low_water, self.most_bank = 68.0, 0.0, 1e9, 0.0

    def flows(self): return self.now[power.VALVE] * self.steam / 60 * 1.2, self.now[power.BYPASS] * self.steam / 60 * 0.45

    def step(self, dt=1.0):
        self.t += dt
        for name, rate in ((power.RODS, 0.2), (power.BYPASS, 1.2), (power.VALVE, 1), (power.FEED, 1)):
            if name == power.FEED and self.stuck_pump: continue
            gap = self.want[name] - self.now[name]
            self.now[name] = round(self.now[name] + max(-rate * dt, min(rate * dt, gap)), 3)
        # the core settles where rods and temperature balance; more heat drawn needs no more rods, only a cooler core
        balance = (92.9 - self.now[power.RODS]) * 26 * self.worth + 277
        self.heat = max(2.0, self.heat + (balance - self.core) * 0.02 * dt)
        main, bypass = self.flows()
        given = (self.core - (self.steam * 0.34 + 240)) * 0.9  # MW into the steam generator, in valve terms
        self.core += (self.heat - given) * 0.03 * dt
        self.steam = max(1.0, self.steam + (given - (main + bypass) * 4.2) * 0.01 * dt)
        self.water += (self.now[power.FEED] * 0.6 - (main + bypass)) * 2 * dt
        self.top, self.low_water = max(self.top, self.core), min(self.low_water, self.water)
        self.most_bank = max(self.most_bank, self.bank())
        if not self.no_guard: (self.folder / guard.ALIVE).write_text(str(self.t))

    def made(self): return self.now[power.VALVE] * 5.9 * self.steam / 60
    def bank(self): return max(0.0, self.made() - self.demand)

    def read(self, names=None):
        if self.down: raise nuc.Down("test")
        main, bypass = self.flows()
        return {"GAME_SIM_SPEED": 1, "TIME": "0", "TIME_STAMP": self.t, "ALARMS_ACTIVE": "", "CORE_TEMP": self.core, "CORE_PRESSURE": 160,
                "CORE_INTEGRITY": 100, "CONDENSER_PRESSURE": 0.05, "COOLANT_SEC_2_PRESSURE": self.steam, "COOLANT_SEC_2_LIQUID_VOLUME": self.water,
                "RODS_POS_ACTUAL": self.now[power.RODS], "STEAM_TURBINE_2_BYPASS_ACTUAL": self.now[power.BYPASS], "MSCV_2_OPENING_ACTUAL": self.now[power.VALVE],
                "COOLANT_SEC_CIRCULATION_PUMP_2_SPEED": self.now[power.FEED], "STEAM_GEN_2_OUTLET": main + bypass, "GENERATOR_2_KW": self.made() * 1000,
                "GENERATOR_2_BREAKER": False, "POWER_DEMAND_MW": self.demand, "RES_ABSORPTION_CAPACITY_MW": self.capacity, "RES_EFFECTIVELY_DERIVED_ENERGY_MW": self.bank(),
                "RESISTOR_BANKS_JSON": '{"resistors":{"a":{"Temperature":30}}}', **self.over}

    def post(self, name, value):
        assert name in nuc.COMMANDS and name in self.want, name
        self.sent.append((self.t, name, float(value)))
        if name in self.lose:
            self.lose.remove(name)
            return
        self.want[name] = float(value)


def run(seconds, event=None, target=40, worth=1.0):
    with tempfile.TemporaryDirectory() as d:
        plant, log = Plant(pathlib.Path(d), worth), Quiet()
        p = power.Power(plant, log, pathlib.Path(d), target, wall=lambda: plant.t)
        for i in range(seconds):
            plant.step()
            if event: event(i, plant)
            if not p.tick(): break
        return plant, log, p


def check(name, ok, show=""):
    print("ok   " if ok else "FAIL ", name, show)
    global failed
    failed |= not ok


failed = False
for worth in (0.7, 1.0, 1.5):
    s, log, p = run(5400, worth=worth)
    check(f"reaches 40 MW and stays, rods worth {worth}", p.reached and p.backed_off is None and abs(s.made() - 40) < 4,
          f"{s.made():.1f} MW, core {s.core:.0f}, at most {s.top:.0f}, steam {s.steam:.1f}, water {s.water:.0f}, rods {s.now[power.RODS]}, {p.backed_off}")
    check("  core stays below the guard's 370 C, water above 30000", s.top < 345 and s.low_water > 30000, (round(s.top), round(s.low_water)))
    check("  bank stays near its 25 MW limit", s.most_bank < 28, round(s.most_bank, 1))
    moves = [(t, v) for t, n, v in s.sent if n == power.RODS]
    pulled = [(b[0] - a[0], a[1] - b[1]) for a, b in zip(moves, moves[1:]) if b[1] < a[1]]
    check("  rods come out at most 0.5 per 30 s, never past the limit", all(gap >= 30 and size <= 0.51 for gap, size in pulled) and all(v >= power.ROD_OUT_LIMIT for _, v in moves))

s, log, p = run(4000, target=24)
check("a lower target is held too", p.reached and abs(s.made() - 24) < 4, round(s.made(), 1))

START = 3600
def later(**readings):
    def event(i, plant):
        if i == START: plant.over = readings
    return event
for name, event in (("an alarm", later(ALARMS_ACTIVE="SOMETHING")), ("a lost resistor", lambda i, s: i == START and setattr(s, "capacity", 34.0)),
                    ("a hot bank", later(RESISTOR_BANKS_JSON='{"resistors":{"a":{"Temperature":51}}}')), ("no guard", lambda i, s: i == START and setattr(s, "no_guard", True))):
    s, log, p = run(START + 600, event)
    out = [v for t, n, v in s.sent if n == power.RODS and t > START + 20]
    check(f"{name}: backs off and keeps the plant level", p.backed_off and s.now[power.VALVE] == power.BACK_OFF_VALVE and s.core < 340 and out == sorted(out), (p.backed_off, round(s.core)))

s, log, p = run(START + 300, lambda i, s: i == START and setattr(s, "down", True))
check("lost readings: sends nothing and keeps trying", not [1 for t, _, _ in s.sent if t > START + 1] and log.kinds()[-1] == "read_failed")
s, log, p = run(START + 300, later(GAME_SIM_SPEED=2))
check("another game speed: sends nothing", not [1 for t, _, _ in s.sent if t > START + 1])
s, log, p = run(START + 300, later(TIME_STAMP=5))
check("another save loaded: ends", log.kinds()[-1] == "another_save_was_loaded")
s, log, p = run(START + 300, lambda i, s: i == START and (s.folder / guard.TRIP).write_text("x"))
check("guard tripped: ends", log.kinds()[-1] == "guard_has_tripped")
s, log, p = run(START + 5, lambda i, s: i == START and setattr(s, "core", 335.0))
check("core above 330: rods go in one point", [v for t, n, v in s.sent if n == power.RODS and t > START][:1] and p.rods >= 91)
s, log, p = run(5400, lambda i, s: i == 5 and s.lose.extend([power.RODS, power.VALVE]))
check("a lost rod and valve order is sent again", p.reached and p.backed_off is None and not s.lose, p.backed_off)
s, log, p = run(START + 300, lambda i, s: i % 50 == 0 and (s.folder / guard.ALIVE).write_text(""))
check("an unfinished guard file isn't a missing guard", p.backed_off is None, p.backed_off)
s, log, p = run(START, lambda i, s: (setattr(s, "capacity", 0.0), s.over.update(RES_EFFECTIVELY_DERIVED_ENERGY_MW=0)))
check("a bank that is off: output stays near demand", s.made() < s.demand + 6.5, round(s.made(), 1))
print("FAILED" if failed else "all passed")
raise SystemExit(failed)
