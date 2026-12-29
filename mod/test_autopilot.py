"""Offline checks of autopilot.py and autoguard.py against a made-up three-loop plant. They check the logic, not the game's physics.

The plant is fitted loosely to readings from December 24 to 26: steam flow is about half of valve + bypass, one percent of main valve makes
about 6 MW, one percent of bypass changes the pressure by 0.15 to 0.46 bar a minute, the feed pump brings CAPACITY x speed / 100 litres a second,
and operational ejector 16 holds the tank. The rods were about a hundred times stronger on one plant than on another, so runs are repeated from weak to strong.
"""
import random, concurrent.futures, contextlib, io, json, pathlib, tempfile
import autoguard, autopilot, nuc
from autopilot import BYPASS, EJECTOR, FEED, PUMP, RODS, SPEED, VALVE


class Quiet:
    def __init__(self): self.rows = []
    def write(self, kind, quiet=False, **data): self.rows.append((kind, data))
    def kinds(self): return [k for k, _ in self.rows]
    def said(self, kind): return [d for k, d in self.rows if k == kind]


class Sim:
    def __init__(self, folder, worth=5.0, speed=1, loops=(0, 1, 2)):
        self.folder, self.t, self.worth, self.speed, self.loops = folder, 1000.0, worth, speed, loops
        self.plant_t, self.live = 0.0, True
        self.core, self.xenon, self.jump, self.tank = 318.0, 0.0, 0.0, 1000.0
        self.steam, self.water, self.rpm, self.breaker = [66.0] * 3, [36000.0] * 3, [3060.0 if i in loops else 0.0 for i in range(3)], [i not in loops for i in range(3)]
        self.now = {RODS: 66.0, EJECTOR: 16.0}
        for i in range(3):
            on = i in loops
            self.now.update({VALVE.format(i): 12.0 * on, BYPASS.format(i): 60.0 * on, FEED.format(i): 60.0 * on, PUMP.format(i): 100.0 * on})
        self.want = dict(self.now)
        self.flow = [self.flow_of(i) for i in range(3)]
        self.size, self.bar, self.pump_worth, self.pump_size = (60, 60, 60), 0.01, 0.6, 1000
        self.feedback = max(0.3, worth / 60)  # a degree more takes away this much heat
        self.rods0, self.power0 = 66.0, sum(self.flow)
        self.bank, self.capacity, self.demand = 36.0, 818.0, 46.0
        self.power = self.power0
        self.over, self.lose, self.down, self.linked = {}, [], False, False
        self.vent, self.vents, self.vent_kind, self.surge = [False] * 3, [], "sets", 0.0
        self.rod_factor, self.factor0, self.edge_shift, self.drift, self.poison, self.wobble = None, 3.2, 0.0, 0.0, 0.0, 0.0
        self.sent, self.mods, self.rows, self.mod_works, self.stamp0 = [], [], [], True, 600.0

    def flow_of(self, i): return (self.now[VALVE.format(i)] + self.now[BYPASS.format(i)]) / 2 * self.steam[i] / 66
    def mw(self, i): return 0.0 if self.breaker[i] or self.rpm[i] < 2500 else self.now[VALVE.format(i)] * 6.2 * self.steam[i] / 66

    def step(self, dt):
        self.t += dt
        if not self.speed: return
        for name, want in self.want.items():
            rate = 5.5 if name == RODS else 1.3 if "TURBINE" in name else 4.8 if "MSCV" in name else 0.5 if "PUMP" in name else 3.0
            gap = want - self.now[name]
            moved = max(-rate * dt * self.speed, min(rate * dt * self.speed, gap))
            self.now[name] = round(self.now[name] + moved, 3)
            if name == RODS: self.jump -= moved * self.worth * 1.5
        for _ in range(int(self.speed)):
            self.second(dt)

    def second(self, dt):
        self.plant_t += dt
        self.jump *= 1 - dt / 12
        settles = self.power0 + (self.rods0 - self.now[RODS]) * self.worth - self.feedback * (self.core - 318) - self.xenon
        self.power += (max(2.0, settles) + self.jump - self.power) * dt / 10
        taken = 0.0
        for i in self.loops:
            self.flow[i] = self.flow_of(i)
            given = max(0.0, 1.1 * (min(self.now[PUMP.format(i)] * self.pump_size / 100, 1200) / min(self.pump_size, 1200)) ** self.pump_worth * (33 + (self.core - 318) - (self.steam[i] - 66) * 0.95))
            taken += given
            self.steam[i] = max(1.0, self.steam[i] + (given - self.flow[i]) * self.bar * dt)
            self.water[i] += (self.now[FEED.format(i)] * self.size[i] / 100 - self.flow[i]) * 1.5 * dt
            if i == 1: self.steam[i] += self.surge * dt
            if self.vent[i]: self.steam[i], self.water[i] = max(1.0, self.steam[i] - 1.5 * dt - self.surge * dt), self.water[i] - 200 * dt
            torque = self.now[VALVE.format(i)] * self.steam[i] / 66
            if torque < 1.5: self.rpm[i] = max(0.0, self.rpm[i] - 8 * dt)
        before = self.core
        self.core += (self.power - taken) * 0.012 * dt
        if self.rod_factor: self.stands_still(dt, before)
        self.tank = max(0.0, min(2000.0, self.tank + 4.7 * (self.now[EJECTOR] - 16) / 60 * dt))
        surplus = max(0.0, sum(self.mw(i) for i in range(3)) - self.demand)
        self.bank += (26 + surplus * 0.046 - self.bank) * dt / 40

    def factor(self): return self.factor0 + (66 - self.now[RODS]) * self.rod_factor

    def stands_still(self, dt, before):
        """Without xenon: the core only moves while CORE_FACTOR is outside two edges. Fitted to a flight on 2026-12-27."""
        self.factor0 -= 0.105 / 600 * dt  # fuel use
        low, high = (edge + self.edge_shift + rise * (before - 311) for edge, rise in ((2.97, 0.02), (3.32, 0.012)))
        f = self.factor()
        self.drift += ((0.5 * (f - high) if f > high else 0.2 * (f - low) if f < low else 0) - self.drift) * dt / 8
        self.core = before + self.drift * dt

    def post(self, name, value):
        assert name in autopilot.COMMANDS and self.speed, name
        if "VENT" in name:
            i = int(name[len("STEAM_GEN_")])
            self.vents.append((self.plant_t, i, value))
            if self.vent_kind: self.vent[i] = value == "True" if self.vent_kind == "sets" else not self.vent[i]
            return
        v = float(value)
        self.sent.append((self.plant_t, name, v, self.speed))
        if name in self.lose:
            self.lose.remove(name)
        elif name in self.want:
            self.want[name] = v
            if self.linked and ("BYPASS" in name or "SEC" in name): self.want.update({name[:name.index(c)] + str(i) + name[name.index(c) + 1:]: v for i in range(3) for c in [next(x for x in name if x.isdigit())]})

    def mod(self, control, state, seconds):
        self.mods.append((control, state))
        if not self.mod_works: return
        if control == "PLAYER/speed": self.speed = {"NORMAL": 1, "FAST": 2, "FASTEST": 4}[state]
        if control.startswith("BREAKER"): self.breaker[int(control[-1]) - 1] = True

    def read(self, names=None):
        if self.down: raise nuc.Down("made up")
        r = {"GAME_SIM_SPEED": self.speed, "TIME": "0", "TIME_STAMP": self.stamp0 + self.plant_t / 10, "TIME_DAY": 0, "ALARMS_ACTIVE": "", "CORE_TEMP": self.core, "CORE_FUEL_AVG_TEMPERATURE": self.core + self.power * 45.8 / 218, "CORE_PRESSURE": 158.0,
             "CORE_INTEGRITY": 100, "RODS_QUANTITY": 72, "CONDENSER_PRESSURE": 0.1, "VACUUM_RETENTION_TANK_VOLUME": self.tank, "CONDENSER_VACUUM_PUMP_ACTIVE": True,
             EJECTOR + "_ORDERED": self.want[EJECTOR], "POWER_DEMAND_MW": self.demand, "RES_ABSORPTION_CAPACITY_MW": self.capacity,
             "RES_EFFECTIVELY_DERIVED_ENERGY_MW": max(0.0, sum(self.mw(i) for i in range(3)) - self.demand),
             "RESISTOR_BANKS_JSON": json.dumps({"resistors": {"a": {"IsInstalled": 1, "Temperature": self.bank}}})}
        r.update({n: self.want[RODS] for n in nuc.BANKS_ORDERED})
        r.update({n: self.now[RODS] for n in nuc.BANKS_ACTUAL})
        for i in range(3):
            values = dict(water=self.water[i], steam=self.steam[i], feed_size=self.size[i], valve=self.now[VALVE.format(i)], bypass=self.now[BYPASS.format(i)], feed=self.want[FEED.format(i)],
                          feed_speed=self.now[FEED.format(i)], evaporated=self.flow[i], core_pump_size=self.pump_size, core_pump=self.now[PUMP.format(i)], core_pump_order=self.want[PUMP.format(i)], rpm=self.rpm[i], kw=self.mw(i) * 1000, breaker=self.breaker[i])
            r.update({autopilot.LOOP[k].format(i): v for k, v in values.items()}, **{autopilot.VENT.format(i): self.vent[i]})
        if self.rod_factor and random.random() < 0.05: self.wobble = random.choice((-0.2, -0.1, 0.0, 0.1, 0.2))  # as on 2026-12-28: a step now and then
        if self.rod_factor: r.update(CORE_FACTOR=self.factor(), CORE_FACTOR_CHANGE=2.9, CORE_XENON_CUMULATIVE=self.poison, CORE_TEMP=self.core + self.wobble)
        return {**r, **self.over}


def run(seconds, event=None, live=True, pilot=True, setup=None, **kw):
    """Runs both programs as the game would see them, for so many real seconds."""
    with tempfile.TemporaryDirectory() as d:
        s, log = Sim(pathlib.Path(d), **kw), Quiet()
        if setup: setup(s)
        clock = lambda: s.t
        s.pilot, s.guard = autopilot.Autopilot(s, log, s.folder, live, clock, threads=False), autoguard.Guard(s, log, s.folder, clock, threads=False)
        s.pilot_on, s.guard_on = pilot, live
        (s.folder / autopilot.ALIVE).write_text(str(s.t))  # as run() does before it starts the guard
        for i in range(int(seconds)):
            if event: event(i, s)
            for _ in range(2):
                s.step(0.5)
                if s.guard_on: s.guard_on = s.guard.poll()
            if s.pilot_on: s.pilot_on = s.pilot.tick()
            s.rows.append((s.core, max(s.steam[i] for i in s.loops), min(s.steam[i] for i in s.loops), min(s.water[i] for i in s.loops), max(s.water[i] for i in s.loops), s.bank, s.tank, sum(s.mw(i) for i in range(3))))
        s.tripped = (s.folder / autopilot.TRIP).exists()
        return s, log


def set_target(s, **targets):
    old = autopilot.read_json(s.folder / autopilot.TARGETS)
    old.update({k.replace("__", "."): {"value": v, "at": s.t} for k, v in targets.items()})
    autopilot.write_json(s.folder / autopilot.TARGETS, old)


def at(second, do):
    return lambda i, s: do(s) if i == second else None


def check(name, ok, show=""):
    print("ok   " if ok else "FAIL ", name, show)
    global failed
    failed |= not ok


def column(s, n, start=0): return [row[n] for row in s.rows[start:]]
def spread(s, start): return f"core {min(column(s, 0, start)):.1f} to {max(column(s, 0, start)):.1f}, steam {min(column(s, 2, start)):.1f} to {max(column(s, 1, start)):.1f}, water {min(column(s, 3, start)):.0f} to {max(column(s, 4, start)):.0f}, tank {s.tank:.0f}, bank {max(column(s, 5)):.1f}, {s.rows[-1][7]:.0f} MW, rods {s.now[RODS]}"
def rods_ok(s):
    """Out at 1x only, 0.5 at most, 45 plant seconds apart, and never past the limit."""
    moves = [(t, v, speed) for t, n, v, speed in s.sent if n == RODS]
    before = [(0, 66.0, 1)] + moves
    return all(b[2] == 1 and a[1] - b[1] <= 0.51 and b[0] - a[0] >= 40 for a, b in zip(before, moves) if b[1] < a[1])


failed = False


def xenon(i, s): s.xenon = min(12.0, i / 200)


def holding(worth, bar):
    weak = dict(worth=worth, setup=lambda s: setattr(s, "bar", bar))
    s, log = run(5400, xenon, **weak)
    check(f"holds for 90 minutes while xenon builds, rods worth {worth}", not s.tripped and s.pilot_on and max(column(s, 0)) < 326 and min(column(s, 0)) > 308 and
          56 < min(column(s, 2)) and max(column(s, 1)) < 74 and 33000 < min(column(s, 3)) and max(column(s, 4)) < 39000 and not s.pilot.free, spread(s, 600))
    check("  the rods keep their rules", rods_ok(s), len([1 for x in s.sent if x[1] == RODS]))
    check("  the tank reaches its target", abs(s.tank - 1250) < 150, round(s.tank))
    def raise_all(i, s):
        if i == 300: set_target(s, core_temp=330, steam=72, power=150)
        if i == 1500 and s.pilot.log.said("RODS_AT_MY_LIMIT"): set_target(s, core_temp=330)  # you allow more
    s, log = run(3600, raise_all, **weak)
    check("  new targets are reached", not s.tripped and (abs(s.core - 330) < 5 or s.now[RODS] <= 60.0) and abs(s.steam[0] - 72) < 3 and abs(s.rows[-1][7] - 150) < 12 and max(column(s, 0)) < 342 and rods_ok(s), spread(s, 2700))
    s, log = run(3600, at(300, lambda s: set_target(s, power="demand")), **weak)
    check("  power follows the city", not s.tripped and abs(s.rows[-1][7] - 51) < 14 and max(column(s, 0)) < 335, spread(s, 2700))
    s, log = run(1800, speed=4, **weak)
    out = [1 for a in s.sent if a[1] == RODS and a[3] > 1 and a[2] < 66]
    check("  at 4x it holds and pulls no rods", not s.tripped and not out and 300 < min(column(s, 0)) and max(column(s, 0)) < 330 and min(column(s, 3)) > 32000 and max(column(s, 4)) < 39500, spread(s, 300))


def bigger_pumps(worth):
    """Feed pumps of 135 and rods up to twice as strong as the strongest ones measured."""
    def refit(s, low=False):
        s.size = (135,) * 3
        for i in range(3): s.now[FEED.format(i)] = s.want[FEED.format(i)] = 27.0
        if low: s.water = [22300.0, 23900.0, 25700.0]
    s, log = run(3000, xenon, worth=worth, setup=refit)
    check(f"feed pumps of 135 and rods worth {worth}: holds", not s.tripped and 312 < min(column(s, 0)) and max(column(s, 0)) < 324 and 34500 < min(column(s, 3)) and max(column(s, 4)) < 37500 and rods_ok(s), spread(s, 600))
    s, log = run(3000, at(300, lambda s: set_target(s, core_temp=330)), worth=worth, setup=refit)
    check("  a higher target doesn't overshoot or put the core out", not s.tripped and 316 < min(column(s, 0)) and max(column(s, 0)) < 338 and rods_ok(s), spread(s, 600))
    s, log = run(3000, at(300, lambda s: set_target(s, core_temp=312)), worth=worth, setup=refit)
    check("  a lower one neither", not s.tripped and 304 < min(column(s, 0)) and max(column(s, 0)) < 322, spread(s, 600))
    s, log = run(3000, worth=worth, setup=lambda s: refit(s, True))
    feeds = [(t, v) for t, n, v, _ in s.sent if n == FEED.format(0)]
    check("  fills low water without a rush", not s.tripped and s.water[0] > 25500 and max((abs(b[1] - a[1]) for a, b in zip([(0, 27.0)] + feeds, feeds)), default=0) <= 6, spread(s, 0))


def balance():
    def unbalanced(s):
        s.size, s.steam, s.water = (135, 60, 60), [58.0, 66.0, 72.0], [38500.0, 31000.0, 36000.0]
        for n, v in ((FEED.format(0), 40.0), (FEED.format(1), 50.0), (FEED.format(2), 70.0), (BYPASS.format(1), 40.0), (EJECTOR, 40.0)): s.now[n] = s.want[n] = v
    def targets(i, s):
        if i == 5: set_target(s, core_temp=315, steam=65, water=35000)
    s, log = run(3600, targets, setup=unbalanced)
    check("starts out of balance, with a bigger pump on loop 1", not s.tripped and not s.pilot.free and abs(s.core - 315) < 3 and all(abs(p - 65) < 2 for p in s.steam) and all(abs(w - 35000) < 800 for w in s.water)
          and min(column(s, 3)) > 29000 and abs(s.tank - 1250) < 200, spread(s, 2400))
    late = [n for t, n, *_ in s.sent if t > 2700]
    check("  and doesn't keep swinging", len(late) < 40, f"{len(late)} orders in the last 15 minutes")
    def low(s): s.water = [21600.0, 23300.0, 25000.0]
    s, log = run(3600, setup=low)
    check("low steam generators: refills them without a shutdown", not s.tripped and not s.pilot.free and min(column(s, 3)) > 20500 and all(29000 < w < 32000 for w in s.water) and abs(s.core - 318) < 4, spread(s, 2400))
    s, log = run(1200, lambda i, s: setattr(s, "xenon", i / 40), speed=4)
    check("a core that cools at 4x: asks for 1x, then pulls rods", ("PLAYER/speed", "NORMAL") in s.mods and s.now[RODS] < 66 and rods_ok(s), spread(s, 600))
    s, log = run(3600, at(0, lambda s: setattr(s, "xenon", 40.0)), worth=5.0)
    check("never pulls the rods past its limit, and says so", s.now[RODS] >= 63 and log.said("RODS_AT_MY_LIMIT") and not s.tripped, spread(s, 1200))
    s, log = run(1800, loops=(2,))
    check("one loop alone", not s.tripped and not s.pilot.free and abs(s.core - 318) < 6 and not [1 for x in s.sent if "_0_" in x[1] or "_1_" in x[1]], spread(s, 600))


def your_hands():
    s, log = run(900, at(300, lambda s: s.want.update({BYPASS.format(1): 40.0})))
    check("you turn a bypass: that one is yours, the rest stays held", list(s.pilot.free) == [BYPASS.format(1)] and s.now[BYPASS.format(1)] == 40 and s.pilot_on, s.pilot.free)
    s, log = run(900, at(300, lambda s: s.want.update({RODS: 66.4})))
    check("you move the rods: they are yours", list(s.pilot.free) == [RODS] and not [1 for t, n, *_ in s.sent if n == RODS and t > 303])
    needs = []
    def out(i, s):
        if i == 300: s.want.update({RODS: 62.0})
        needs.append((s.core, s.pilot.need))
    s, log = run(900, out)
    first = next((c for c, n in needs if n and "rods are yours" in n), None)
    check("  pulled out so far that the core heats up: it says so early", first is not None and first < 330 and not any(n for _, n in needs[:300]), (first, round(max(c for c, _ in needs))))
    s, log = run(300, lambda i, s: set_target(s, core_temp=320) if i == 10 else None, setup=lambda s: s.over.update(CORE_TEMP=298.0))
    moves = [v for _, n, v, *_ in s.sent if n == RODS]
    check("a core that stands still far below its target: the rods come out 0.05, 0.1, then 0.2 at a time", [round(a - b, 2) for a, b in zip([66.0] + moves, moves)][:4] == [0.05, 0.1, 0.2, 0.2], moves)
    s, log = run(60, setup=lambda s: s.over.update(RESISTOR_BANKS_JSON='{"resistors":{"a":{"IsInstalled":1,"Temperature":82}}}'))
    first = [(n, v) for t, n, v, *_ in s.sent if t < 3 and n.startswith("MSCV")]
    check("a bank at 82 C when it starts: a main valve goes to the least at once, and all are off the grid soon", s.tripped and first and first[0][1] == 3 and all(s.breaker), first)
    def twice(i, s):
        if i == 300: s.want.update({FEED.format(0): 70.0})
        if i == 600: set_target(s, water__1=35000)
    s, log = run(1500, twice)
    check("setting the target again takes it back", not s.pilot.free and abs(s.water[0] - 35000) < 1500, (s.pilot.free, round(s.water[0])))
    s, log = run(900, at(300, lambda s: set_target(s, power="off", steam__2="off")))
    check("off gives controls back", not [1 for t, n, *_ in s.sent if t > 303 and (n.startswith("MSCV") or n == BYPASS.format(1))])
    def linked(s): s.linked, s.water = True, [33000.0, 34500.0, 36000.0]
    s, log = run(3600, lambda i, s: set_target(s, steam=70, water=35000, power="demand") if i == 100 else None, setup=linked)
    check("dials linked at the panel: noticed, then turned together", log.said("LINKED_AT_THE_PANEL") and not s.pilot.free and not s.tripped and all(abs(p - 70) < 2.5 for p in s.steam) and abs(sum(s.water) / 3 - 35000) < 1500 and all(30000 < w < 39000 for w in s.water), (s.pilot.free, spread(s, 2400)))
    s, log = run(1200, at(100, lambda s: set_target(s, steam__2=71)))
    check("a target for one loop turns only that dial", abs(s.steam[1] - 71) < 2 and abs(s.steam[0] - 66) < 2 and s.now[BYPASS.format(1)] != s.now[BYPASS.format(0)], s.steam)
    s, log = run(1200, at(100, lambda s: set_target(s, steam=74)), setup=lambda s: s.lose.extend([BYPASS.format(0), FEED.format(1)]))
    check("a lost order is sent again", not s.lose and not s.pilot.free and log.said("sent_again"), s.pilot.free)

    s, log = run(900, lambda i, s: set_target(s, power=400) if i == 10 else None, setup=lambda s: setattr(s, "capacity", 90.0))
    check("one weak bank: no more power", s.rows[-1][7] < 240 and log.said("NO_MORE_POWER_the_resistor_banks_are_the_limit"))
    s, log = run(900, at(300, lambda s: s.over.update(RESISTOR_BANKS_JSON='{"resistors":{"a":{"IsInstalled":1,"Temperature":52}}}')))
    check("hot banks: the valves go down but not under 3", all(3 <= s.now[VALVE.format(i)] <= 5 for i in range(3)) and not any(s.breaker), [s.now[VALVE.format(i)] for i in range(3)])
    def warm(i, s): s.over = {"RESISTOR_BANKS_JSON": '{"resistors":{"a":{"IsInstalled":1,"Temperature":46}}}'} if 300 <= i < 340 else {}
    s, log = run(900, warm)
    check("a warm bank: the autopilot backs off by itself, on all valves alike", not s.pilot.free and len({s.now[VALVE.format(i)] for i in range(3)}) == 1 and 5 <= s.now[VALVE.format(0)] < 10, [s.now[VALVE.format(i)] for i in range(3)])
    s, log = run(900, at(300, lambda s: s.over.update(ALARMS_ACTIVE="NEW")), worth=5.0, setup=lambda s: setattr(s, "xenon", 10.0))
    check("a new alarm: no rods out", not [1 for a, b in zip(s.sent, s.sent[1:]) if b[1] == RODS and b[0] > 303 and b[2] < min(x[2] for x in s.sent if x[1] == RODS and x[0] <= 303)])


def power_against_efficiency():
    """In the game a power target of 100 set just before efficiency took it from 22 to 8 %."""
    def steamy(s):
        for i in range(3):
            s.now[VALVE.format(i)] = s.want[VALVE.format(i)] = 22.0
            s.now[BYPASS.format(i)] = s.want[BYPASS.format(i)] = 50.0
    def before(i, s):
        if i == 300: set_target(s, power=100)
        if i == 303: set_target(s, efficiency=35)
    s, log = run(3000, before, setup=steamy)
    check("a lower power target from before gives way to efficiency", s.rows[-1][7] > 350 and "power" in s.pilot.changed() and s.pilot.efficiency_now > 9, (round(s.rows[-1][7]), s.pilot.efficiency_now))
    needs = []
    def after(i, s):
        if i == 300: set_target(s, efficiency=35)
        if i == 400: set_target(s, power=150)
        needs.append(s.pilot.need)
    s, log = run(3000, after, setup=steamy)
    check("  one from afterwards counts, and it says what that costs", s.rows[-1][7] < 190 and any("power target of 150" in str(n) for n in needs), round(s.rows[-1][7]))
    needs = []
    def alarm(i, s):
        if i == 300: set_target(s, efficiency=35)
        if i == 400: s.over.update(ALARMS_ACTIVE="NEW")
        needs.append(s.pilot.need)
    s, log = run(500, alarm, setup=steamy)
    check("  it says when an alarm holds efficiency back", "efficiency waits: alarm" in str(needs[-1]), needs[-1])
    s, log = run(100, setup=lambda s: (setattr(s, "pump_size", 4500), s.now.update({PUMP.format(1): 9.0}), s.want.update({PUMP.format(1): 9.0})))
    check("  and warns of a core pump that runs too slowly", "core pump 2 runs too slowly" in str(s.pilot.need), s.pilot.need)
    s, log = run(100, setup=lambda s: (s.now.update({PUMP.format(1): 40.0}), s.want.update({PUMP.format(1): 40.0})))
    check("  but not of a small one at 40 %, which the game accepts", s.pilot.need is None, s.pilot.need)


def a_loop_joins():
    """Loop 1 comes onto the grid by hand while the other two are flown alike."""
    for lower in (True, False):
        def join(i, s):
            if i == 600:
                s.breaker[0], s.rpm[0] = False, 3060.0
                for name, v in ((VALVE, 5.0), (BYPASS, 40.0)): s.now[name.format(0)] = s.want[name.format(0)] = v
            if i == 700: set_target(s, power=150 if lower else 330, steam=68)
        def start(s):
            s.breaker[0], s.rpm[0] = True, 0.0
            s.now[VALVE.format(0)] = s.want[VALVE.format(0)] = 0.0
            s.now[BYPASS.format(0)] = s.want[BYPASS.format(0)] = 72.0
            for i in (1, 2): s.now[VALVE.format(i)] = s.want[VALVE.format(i)] = 20.0; s.now[BYPASS.format(i)] = s.want[BYPASS.format(i)] = 52.0
        s, log = run(2400, join, setup=start)
        jumps = []
        for name in [n.format(i) for n in (VALVE, BYPASS) for i in range(3)]:
            values = [v for t, n, v, _ in s.sent if n == name and t > 601]
            jumps += [abs(b - a) for a, b in zip(values, values[1:])]
            first = {VALVE.format(0): 5.0, BYPASS.format(0): 40.0}.get(name)
            if values and first is not None: jumps.append(abs(values[0] - first))
        check(f"a loop that joins {'before less' if lower else 'before more'} power: no dial jumps to another's setting", max(jumps, default=0) <= 6 and not s.tripped, (max(jumps, default=0), round(s.rows[-1][7]), [s.now[VALVE.format(i)] for i in range(3)], [s.now[BYPASS.format(i)] for i in range(3)]))


def protection():
    s, log = run(600, at(300, lambda s: s.rpm.__setitem__(1, 2800.0)))
    check("a turbine slows on the grid: breaker open, valve shut, no scram", s.breaker == [False, True, False] and s.now[VALVE.format(1)] == 0 and not s.tripped, s.mods)
    check("  its bypass is never closed before the valve is", not [v for t, n, v, _ in s.sent if n == BYPASS.format(1) and 300 < t < 320 and v < 60])
    def misread(i, s):
        s.over = {"GENERATOR_2_BREAKER": True} if 300 <= i < 400 else {}
    def spikes(i, s): s.over = {"CORE_TEMP": s.core + 1.1} if i % 17 == 5 else {}
    for speed in (1, 4):
        s, log = run(900, spikes, speed=speed)
        check(f"single false temperature readings at {speed}x move no rods", not [1 for x in s.sent if x[1] == RODS] and not s.tripped)
    def jumpy(i, s): s.over = {autopilot.LOOP["water"].format(2): s.water[2] + 60 * (i % 2), autopilot.LOOP["steam"].format(2): s.steam[2] + 0.35 * (i % 2)}
    s, log = run(900, jumpy)
    late = [x for x in s.sent if x[0] > 60 and x[1] != EJECTOR]
    check("a loop whose readings jump every second is left alone", len(late) < 6, len(late))
    def flight(s): s.steam, s.water = [78.9, 80.5, 81.0], [22300.0, 23900.0, 25700.0]
    s, log = run(3000, jumpy, setup=flight)
    orders = [(t, n, v) for t, n, v, _ in s.sent if t > 1800]
    check("like the first live flight, but longer: settles", not s.tripped and len(orders) < 15 and all(abs(w - 30000) < 700 for w in s.water), (len(orders), spread(s, 2400)))
    def half_written(i, s):
        if i == 300:
            read = autoguard.written_time
            autoguard.written_time = lambda path: None
            s.guard.poll()
            autoguard.written_time = read
    s, log = run(400, half_written, speed=4)
    check("an unfinished alive file isn't a crashed autopilot", not log.said("AUTOPILOT_IS_SILENT") and not s.mods)
    s, log = run(900, setup=lambda s: s.want.update({VALVE.format(i): 22.0 for i in range(3)}))
    check("without a power target it never raises the output", not [1 for x in s.sent if x[1].startswith("MSCV")], round(s.rows[-1][7]))
    s, log = run(900, misread)
    check("a breaker that reads open for 100 seconds changes no power", not [1 for x in s.sent if x[1].startswith("MSCV")] and not s.mods and not s.tripped)
    s, log = run(900, at(300, lambda s: setattr(s, "core", 372.0)))
    names = [m[0] for m in s.mods]
    check("core at 372: rods in, external power before the breakers, all off the grid", s.tripped and s.now[RODS] == 100 and all(s.breaker) and names.index("SUMINISTRO_EXTERNO_EN_DISTRIBUCION") < names.index("BREAKER_1"), names)
    check("  water is still held", min(column(s, 3, 300)) > 28000 and s.pilot_on, round(min(column(s, 3, 300))))
    check("  the main valves are shut before the breakers open", all(s.now[VALVE.format(i)] == 0 for i in range(3)))
    s, log = run(900, at(300, lambda s: s.over.update({autopilot.LOOP["core_pump"].format(1): 10.0})))
    check("a coolant pump fails: shuts down", s.tripped and s.now[RODS] == 100)


def steam_pressure():
    def surge(until, **changes):
        def event(i, s):
            if i == 300:
                s.surge = 0.8
                for k, v in changes.items(): setattr(s, k, v)
            if s.steam[1] > until or s.vents and until < 999: s.surge = 0.0
        return event
    s, log = run(700, surge(95.8))
    check("steam at 95 bar: vented without a shutdown", not s.tripped and [v[1:] for v in s.vents] == [(1, "True"), (1, "False")] and s.vent == [False] * 3 and 64 < min(column(s, 2, 300)) and s.water[1] > 20000, (s.vents, round(max(column(s, 1)), 1), spread(s, 300)))
    s, log = run(700, surge(95.8, vent_kind="toggles"))
    check("  also if the command is a toggle", not s.tripped and len(s.vents) == 2 and not any(s.vent))
    s, log = run(700, surge(95.8), speed=4)
    check("  at 4x it goes to 1x", s.speed == 1 and s.vents and not any(s.vent))
    s, log = run(700, surge(999, vent_kind=None))
    check("  the vent does nothing: shuts down at 97 bar", s.tripped and any(f"at {bar} bar" in log.said("GUARD_TRIPPED")[0]["why"] for bar in (97, 98, 99)) and s.now[RODS] == 100, log.said("GUARD_TRIPPED"))
    s, log = run(700, surge(95.8, water=[36000.0, 19000.0, 36000.0]))
    check("  with little water the vent stays shut", not s.vents)
    s, log = run(700, lambda i, s: (surge(95.8)(i, s), s.vent[1] and s.water[1] > 21000 and s.water.__setitem__(1, 20500.0)))
    check("  and is shut again when the water gets low", not any(s.vent) and min(column(s, 3, 300)) > 18000, round(min(column(s, 3, 300))))
    s, log = run(700, lambda i, s: (surge(95.8)(i, s), s.vent[1] and (s.folder / autopilot.STOP).touch()))
    check("  stopped with the vent open: shut first", not s.guard_on and s.vents and not any(s.vent) and s.guard.over == "stopped", s.vents)
    s, log = run(700, at(300, lambda s: setattr(s, "vent", [True, False, False])), setup=lambda s: s.water.__setitem__(0, 39000.0))
    check("  a vent that you opened is yours", not s.vents)


def rough_start():
    """A flight that begins far from its targets, like the one on 2026-12-28: hot core, bypass shut, feed pump far too fast."""
    def hot(s):
        s.rod_factor, s.factor0, s.core, s.power = 1.1, 3.3, 342.0, 60.0
        s.steam[2], s.water[2] = 82.0, 33800.0
        s.now.update({VALVE.format(2): 8.0, BYPASS.format(2): 0.0, FEED.format(2): 73.0}); s.want.update(s.now)
    random.seed(1)
    s, log = run(1500, at(5, lambda s: set_target(s, core_temp=320, steam=80, water=30000)), setup=hot, loops=(2,))
    steam, water = column(s, 1), column(s, 3)
    check("starts far from its targets: steam and water settle soon and don't overshoot far", not s.tripped and not s.vents and max(steam) < 94 and min(steam) > 77 and all(abs(p - 80) < 3 for p in steam[300:]) and
          max(water) < 36500 and all(abs(w - 30000) < 1500 for w in water[700:]), (round(max(steam), 1), round(min(steam), 1), round(max(water)), round(water[700])))


def crashes():
    s, log = run(900, at(300, lambda s: setattr(s, "pilot_on", False)), speed=4)
    check("autopilot crashes at 4x: the guard goes to 1x and keeps watching", s.speed == 1 and s.guard_on and not s.tripped and log.said("AUTOPILOT_IS_SILENT"), spread(s, 300))
    def crash_then_hands(i, s):
        if i == 300: s.pilot_on = False
        if i == 500: s.want[FEED.format(0)] += 6
    s, log = run(700, crash_then_hands)
    check("  and leaves when you take over", not s.guard_on and "yours" in s.guard.over, s.guard.over)
    s, log = run(700, lambda i, s: (i == 300 and setattr(s, "pilot_on", False), i == 400 and setattr(s, "core", 380.0)))
    check("  and still shuts down when it must", s.tripped and all(s.breaker))
    s, log = run(600, at(300, lambda s: setattr(s, "guard_on", False)))
    check("the guard crashes: the autopilot lets go", not s.pilot_on and "guard" in s.pilot.ended and s.sent[-1][0] < 320)
    s, log = run(600, at(300, lambda s: (s.folder / autopilot.STOP).touch()))
    check("stop ends both and changes nothing", not s.pilot_on and not s.guard_on and s.sent[-1][0] <= 302 and not s.mods)
    for jump in (-50, 500):
        s, log = run(400, at(300, lambda s: setattr(s, "stamp0", s.stamp0 + jump)))
        check(f"another save is loaded ({jump:+} minutes): both end, nothing is sent", not s.pilot_on and not s.guard_on and s.sent[-1][0] <= 301 and not s.tripped)
    s, log = run(400, at(300, lambda s: setattr(s, "speed", 0)))
    check("paused: nothing is sent", s.pilot_on and s.sent[-1][0] <= 302)
    s, log = run(700, lambda i, s: setattr(s, "down", 300 <= i < 330))
    check("half a minute without readings: carries on", s.pilot_on and s.guard_on and not s.tripped and not s.pilot.free, spread(s, 330))
    s, log = run(300, at(100, lambda s: set_target(s, core_temp=330)), live=False)
    check("without --live it only says what it would do", not s.sent and not s.mods and log.said("WOULD_MOVE"), len(log.said("WOULD_MOVE")))


def asks_for_1x():
    needs = []
    def cools(i, s):
        if i == 300: set_target(s, core_temp=320.5)
        if i == 600: s.speed = 1
        needs.append(s.pilot.need)
    s, log = run(1500, cools, speed=4, setup=lambda s: setattr(s, "xenon", 0.0))
    check("above 1x it asks for 1x when the core is too cold", "1x" in str(needs[400]) and needs[200] is None, needs[400])
    check("  and stops asking once the core is back", needs[-1] is None and abs(s.core - 320.5) < 2, (needs[-1], round(s.core, 1)))


def fast_forward():
    def fly(do, seconds=2400, **kw):
        speeds, waits = [], []
        def event(i, s):
            if i == 200: set_target(s, speed=4)
            do(i, s)
            speeds.append(s.speed); waits.append(s.pilot.pace_waits)
        s, log = run(seconds, event, **kw)
        return s, log, speeds, waits
    out_fast = lambda s: [x for x, y in zip([x for x in s.sent if x[1] == RODS], [x for x in s.sent if x[1] == RODS][1:]) if y[2] < x[2] and y[3] > 1]
    for worth in (5.0, 80.0):
        s, log, speeds, waits = fly(lambda i, s: None, worth=worth)
        check(f"fast forward, rods worth {worth}: mostly 4x on a steady plant", speeds[190] == 1 and speeds[400:].count(4) > 0.7 * len(speeds[400:]) and not s.tripped and SPEED not in s.pilot.free, (round(speeds[400:].count(4) / len(speeds[400:]), 2), spread(s, 300)))
        s, log, speeds, waits = fly(lambda i, s: setattr(s, "xenon", min(max(0.0, (i - 300) / 40), 60.0 if worth > 50 else 14.0)), worth=worth, seconds=3000)
        check("  a core that keeps cooling: back to 1x for the rods, then on", 4 in speeds[600:] and 1 in speeds[600:] and not out_fast(s) and min(column(s, 0)) > 313 and max(column(s, 0)) < 324 and not s.tripped, (round(speeds[400:].count(4) / len(speeds[400:]), 2), spread(s, 300), [d["why"] for d in log.said("BACK_TO_1X")][:3]))
    s, log, speeds, waits = fly(lambda i, s: s.over.update(ALARMS_ACTIVE="NEW") if i == 900 else None)
    check("a new alarm: 1x within 5 seconds, and it stays there", speeds[899] == 4 and set(speeds[905:]) == {1} and "alarm" in waits[-1], waits[-1])
    s, log, speeds, waits = fly(lambda i, s: set_target(s, core_temp=322) if i == 900 else None, seconds=4000)
    check("a new core target is reached at 1x first", 1 in speeds[900:960] and speeds[-1] == 4 and s.core > 320.5 and not out_fast(s), [d["why"] for d in log.said("BACK_TO_1X")])
    s, log, speeds, waits = fly(lambda i, s: setattr(s, "speed", 1) if i == 900 else set_target(s, speed=2) if i == 1500 else None)
    check("you set 1x yourself: it stays until you set the target again, now 2x", speeds[899] == 4 and set(speeds[900:1500]) == {1} and speeds[-1] == 2, sorted(set(speeds[1500:])))
    s, log, speeds, waits = fly(lambda i, s: setattr(s, "speed", 0 if i < 950 else 1) if i in (900, 950) else None)
    check("a pause is not a change of yours", SPEED not in s.pilot.free and speeds[-1] == 4)
    s, log, speeds, waits = fly(lambda i, s: set_target(s, speed="off") if i == 900 else None)
    check("off: back to 1x", speeds[899] == 4 and set(speeds[910:]) == {1})
    s, log, speeds, waits = fly(lambda i, s: (s.folder / autopilot.STOP).touch() if i == 900 else None, seconds=1000)
    check("stopped at 4x: it leaves the plant at 1x", speeds[899] == 4 and speeds[-1] == 1 and not s.pilot_on)
    s, log, speeds, waits = fly(lambda i, s: setattr(s, "pilot_on", False) if i == 900 else None, seconds=1000)
    check("crashed at 4x: the guard sets 1x", speeds[899] == 4 and speeds[-1] == 1)
    s, log, speeds, waits = fly(lambda i, s: set_target(s, efficiency=6) if i == 900 else None, seconds=6000)
    first = next((i for i in range(960, 6000) if speeds[i] == 4), None)
    check("an efficiency target works at 1x, then it goes on fast", 1 in speeds[900:960] and first and s.pilot.efficiency_now > 4 and speeds[-600:].count(4) > 300, (first, s.pilot.efficiency_now, waits[-1]))
    s, log, speeds, waits = fly(lambda i, s: setattr(s, "mod_works", False) if i == 10 else None, seconds=900)
    check("the mod doesn't answer: no harm, and it tries once a minute", set(speeds) == {1} and 5 < len(s.mods) < 14, len(s.mods))
    s, log = run(900, at(200, lambda s: setattr(s, "speed", 4)))
    check("without the target your own 4x is left alone", s.speed == 4 and not s.mods)


def rods_by_factor():
    def fly(rod_factor, shift, do=lambda i, s: None, seconds=7000, speed=4):
        speeds = []
        def setup(s): s.rod_factor, s.edge_shift, s.core = rod_factor, shift, 312.0
        def event(i, s):
            if i == 100: set_target(s, speed=speed or "off", core_temp=312)
            do(i, s)
            speeds.append(s.speed)
        random.seed(1)
        s, log = run(seconds, event, setup=setup)
        return s, log, speeds
    def new_targets(i, s):
        if i == 2500: set_target(s, core_temp=318)
        if i == 4500: set_target(s, core_temp=310)
    for rod_factor, shift in ((1.1, 0.0), (3.3, 0.0), (1.1, 0.1), (2.0, -0.1)):
        s, log, speeds = fly(rod_factor, shift, new_targets)
        core, pace = column(s, 0), lambda a, b: sum(speeds[a:b]) / (b - a)
        check(f"core factor, {rod_factor} a point, edges {shift:+}: long stretches at 4x, no overshoot", min(pace(300, 2500), pace(3300, 4500), pace(5700, 7000)) > 3 and
              310 < min(core[:2500]) and max(core) < 319.5 and abs(core[4499] - 318) < 1.6 and abs(core[-1] - 310) < 1.6 and min(core) > 308 and not s.tripped,
              ([round(pace(a, b), 2) for a, b in ((300, 2500), (3300, 4500), (5700, 7000))], round(min(core), 1), round(max(core), 1), round(s.pilot.rod_worth, 2), [round(e, 2) for e in s.pilot.edges]))
        check("  rods out at 1x only", not [1 for x, y in zip([x for x in s.sent if x[1] == RODS], [x for x in s.sent if x[1] == RODS][1:]) if y[2] < x[2] and y[3] > 1])
    s, log, speeds = fly(1.1, 0.0, seconds=9000)
    check("  a reading that wobbles doesn't move the edges", not log.said("core_factor_edges") and sum(speeds[1000:]) / 8000 > 3.3, round(sum(speeds[1000:]) / 8000, 2))
    s, log, speeds = fly(1.1, 0.0, lambda i, s: setattr(s.pilot, "edges", [2.97, 3.12]) if i == 1000 else None, seconds=9000)
    check("  an edge learned too narrow widens again", s.pilot.edges[1] > 3.25, [round(e, 2) for e in s.pilot.edges])
    for jump in (0.8, -0.8):
        s, log, speeds = fly(1.1, 0.0, lambda i, s: setattr(s, "factor0", s.factor0 + jump) if i == 1000 else None, seconds=4500)
        check(f"  the factor jumps by {jump:+}: caught, and fast again", not s.tripped and 305 < min(column(s, 0)) and max(column(s, 0)) < 323 and sum(speeds[2000:]) / 2500 > 3, (round(sum(speeds[2000:]) / 2500, 2), spread(s, 300)))
    s, log, speeds = fly(1.1, 0.0, speed=None)
    check("  at 1x without fast forward it holds too", max(column(s, 0)) - min(column(s, 0)) < 2 and set(speeds) == {1}, spread(s, 300))
    s, log, speeds = fly(1.1, 0.0, lambda i, s: setattr(s, "poison", 0.1) if i == 2000 else None, seconds=5000)
    check("  with xenon it steers by temperature again", s.pilot.band is None and 308 < min(column(s, 0)) and max(column(s, 0)) < 318 and not s.tripped, spread(s, 300))
    s, log, speeds = fly(1.1, 0.0, lambda i, s: s.over.update(ALARMS_ACTIVE="NEW") if i == 1500 else None, seconds=4000)
    out = [y for x, y in zip([x for x in s.sent if x[1] == RODS], [x for x in s.sent if x[1] == RODS][1:]) if y[2] < x[2]]
    check("  with a new alarm the rods don't come out", s.speed == 1 and (not out or out[-1][0] < 1500 * 4) and not [d for k, d in log.rows if k == "RODS_AT_MY_LIMIT"])


def pumps_and_efficiency():
    s, log = run(900)
    check("the core pumps stay where they were unless you ask", not [1 for x in s.sent if "CORE" in x[1]] and s.pilot.targets["efficiency"] == "off" and abs(s.pilot.efficiency_now - 4.5) < 0.6, s.pilot.efficiency_now)
    for size in (1000, 4500):
        s, log = run(3600, at(300, lambda s: set_target(s, pumps=60)), setup=lambda s: setattr(s, "pump_size", size))
        moves = [(t, v) for t, n, v, _ in s.sent if n == PUMP.format(0)]
        check(f"core pumps of {size} go to 60 in small steps, and the rods hold the core", not s.tripped and s.now[PUMP.format(0)] == 60 and not s.pilot.free and min(b[0] - a[0] for a, b in zip(moves, moves[1:])) >= 19 and
              max(a[1] - b[1] for a, b in zip(moves, moves[1:])) <= (2 if size == 1000 else 5) and abs(s.core - 318) < 5 and max(column(s, 0)) < 328, spread(s, 300))
    s, log = run(3600, lambda i, s: set_target(s, pumps=60) if i == 300 else set_target(s, pumps=100) if i == 1800 else None)
    check("  and back up again", s.now[PUMP.format(0)] == 100 and min(column(s, 0)) > 308, spread(s, 300))
    edge = {}
    def lower(i, s):
        if i == 300: set_target(s, pumps=15)
        if i == 1500: edge.update(speed=s.now[PUMP.format(0)], need=s.pilot.need); set_target(s, pumps=16)
    s, log = run(3000, lower, setup=lambda s: setattr(s, "pump_size", 4500))
    check("  it stops where the flow starts to fall, and goes lower when asked again", edge["speed"] == 28 and "once more" in edge["need"] and s.now[PUMP.format(0)] == 16 and not s.tripped and s.pilot.need is None, (edge, spread(s, 300)))
    def starve(ours):
        def go(i, s):
            if i == 300: set_target(s, pumps=15)
            if i == 1500: set_target(s, pumps=15)
            if not ours and i == 1700: s.now.update({PUMP.format(k): 10.0 for k in range(3)}); s.want.update({PUMP.format(k): 10.0 for k in range(3)})
            if 2000 <= i < 2200: s.core += 0.09; needs.append(s.pilot.need)
        return go
    needs = []
    s, log = run(3000, starve(True), setup=lambda s: setattr(s, "pump_size", 4500))
    check("  a core that heats up with too little flow gets its pumps back", s.now[PUMP.format(0)] == 28 and log.said("CORE_PUMPS_COME_BACK_UP") and not s.tripped, spread(s, 1500))
    needs = []
    s, log = run(3000, starve(False), setup=lambda s: setattr(s, "pump_size", 4500))
    check("  pumps you moved by hand stay yours, but it says what to do", s.now[PUMP.format(0)] == 10 and any("raise the core pumps to 28" in str(n) for n in needs), spread(s, 1500))
    s, log = run(1200, at(300, lambda s: set_target(s, pumps__2=60)), speed=4)
    check("  not above 1x, and it says so", not [1 for x in s.sent if "CORE" in x[1]] and "1x" in str(s.pilot.need), s.pilot.need)
    s, log = run(900, at(300, lambda s: s.now.update({PUMP.format(1): 80.0}) or s.want.update({PUMP.format(1): 80.0})))
    check("  a pump you move is yours", list(s.pilot.free) == [PUMP.format(1)] and not [1 for x in s.sent if "CORE" in x[1]], s.pilot.free)
    s, log = run(600, setup=lambda s: (s.now.update({PUMP.format(1): 10.0}), s.want.update({PUMP.format(1): 10.0})))
    check("  one that already runs slowly is left alone", s.pilot.targets["pumps.2"] == "off" and s.now[PUMP.format(1)] == 10)

    for size, worth in ((1000, 5.0), (4500, 5.0), (4500, 80.0)):
        s, log = run(7200, at(300, lambda s: set_target(s, efficiency=20)), worth=worth, setup=lambda s: setattr(s, "pump_size", size))
        check(f"efficiency goes up with core pumps of {size}, rods worth {worth}", not s.tripped and not s.pilot.free and s.pilot.efficiency_now > 19 and min(s.now[PUMP.format(i)] for i in range(3)) == (100 if size == 1000 else 28) and 220 < s.rows[-1][7] < 290 and max(column(s, 0)) < 326 and
              max(column(s, 1)) < 84 and min(column(s, 0)) > 296 and min(column(s, 3)) > 33000, f"{s.pilot.efficiency_now} % " + spread(s, 300) + f", bypass {s.now[BYPASS.format(0)]:g}, core pump {s.now[PUMP.format(0)]:g}")
    s, log = run(7200, at(300, lambda s: set_target(s, efficiency=20)), setup=lambda s: setattr(s, "pump_worth", -0.6))
    check("  and also if slower pumps bring more steam", not s.tripped and s.pilot.efficiency_now > 15 and max(column(s, 1)) < 84, spread(s, 300) + f", core pump {s.now[PUMP.format(0)]:g}")


def efficiency_changes_all(size, worth):
    seen = {}
    def fly(i, s):
        if i == 200: set_target(s, power=100)
        if i == 900: set_target(s, efficiency=30)
        if i == 2700: seen.update(half_an_hour=(round(s.core), s.pilot.efficiency_now), doing=s.pilot.doing)
        if i == 9000: seen.update(s.pilot.targets, percent=s.pilot.efficiency_now, core=s.core, changed=s.pilot.changed()); set_target(s, efficiency="off")
    s, log = run(12000, fly, worth=worth, setup=lambda s: setattr(s, "pump_size", size))
    check(f"efficiency may change every target, core pumps of {size}, rods worth {worth}", seen["percent"] > 12 and 66 < seen["steam.1"] <= 78 and 299 < seen["core_temp"] < 315 and seen["power"] > 100 and "power" in seen["changed"] and seen["water.1"] == 36000 and seen["pumps.1"] == (100 if size == 1000 else 28), (seen["percent"], round(seen["core"]), seen["power"], seen["steam.1"], seen["pumps.1"], seen["changed"]))
    check("  the core is cooled along with the first steps, and it says what it does", seen["half_an_hour"][0] < 304 and seen["half_an_hour"][1] > 4.5 and seen["doing"], (seen["half_an_hour"], seen["doing"]))
    check("  within the limits", not s.tripped and not s.pilot.free and max(column(s, 0)) < 326 and min(column(s, 0)) > 295 and max(column(s, 1)) < 81 and min(column(s, 3)) > 33000 and max(column(s, 5)) < 45, spread(s, 300))
    check("  off: your targets come back", s.pilot.changed() == [] and s.pilot.targets["power"] == 100 and s.pilot.targets["steam.1"] == 66 and s.pilot.targets["pumps.1"] == 100 and abs(s.pilot.targets["core_temp"] - 318) < 1, s.pilot.targets)
    def pinned(i, s):
        if i == 200: set_target(s, efficiency=30)
        if i == 300: set_target(s, core_temp=318, power=100)
    s, log = run(5400, pinned, worth=worth, setup=lambda s: setattr(s, "pump_size", size))
    check("  a target you set meanwhile stays", s.pilot.targets["core_temp"] == 318 and s.pilot.targets["power"] == 100 and abs(s.core - 318) < 4 and s.pilot.targets["steam.1"] == 78 and "core temp, power" in str(s.pilot.need), (s.pilot.need, spread(s, 300)))


def efficiency_on_one_loop():
    """The plant of the first real flights with it: one loop, 38 MW, most steam past the turbine."""
    def small(s):
        s.now.update({VALVE.format(2): 6.0, BYPASS.format(2): 20.0, PUMP.format(2): 50.0}); s.want.update(s.now)
        s.flow = [s.flow_of(i) for i in range(3)]
        s.power0 = s.power = sum(s.flow); s.demand, s.capacity = 20.0, 204.0
    s, log = run(2100, at(300, lambda s: set_target(s, efficiency=30)), worth=25.0, setup=small, loops=(2,))
    check("one loop: over 20 % within half an hour, because the rods don't brake the cooling", s.pilot.efficiency_now > 20 and min(column(s, 0)) > 297 and not s.tripped, (s.pilot.efficiency_now, spread(s, 300)))
    s, log = run(1500, lambda i, s: set_target(s, efficiency=30) if i == 300 else s.over.update(COOLANT_SEC_2_PRESSURE=60.0) if i > 330 else None, worth=25.0, setup=small, loops=(2,))
    check("  it stops cooling when the steam sags", s.pilot.targets["core_temp"] >= 316, s.pilot.targets["core_temp"])


def commands():
    for name, value, good in (("core_temp", "325", True), ("steam.3", "70", True), ("power", "demand", True), ("power", "hold", True), ("tank", "off", True), ("core_temp", "400", False), ("steam.4", "70", False),
                              ("core_temp.1", "320", False), ("water", "demand", False), ("rods", "50", False), ("steam", "nan", False)):
        try: ok = bool(autopilot.parse_target(name, value))
        except ValueError: ok = False
        check(f"target {name} {value}: {'taken' if good else 'refused'}", ok == good)
    r = Sim(None).read()
    check("a running plant can be taken over", autopilot.not_ready(r) == [], autopilot.not_ready(r))
    for name, change in (("cold core", {"CORE_TEMP": 100}), ("an almost empty steam generator", {"COOLANT_SEC_1_LIQUID_VOLUME": 19000}), ("a steam generator near its limit", {"COOLANT_SEC_1_PRESSURE": 92}), ("nothing on the grid", {f"GENERATOR_{i}_BREAKER": True for i in range(3)}), ("a slow turbine", {"STEAM_TURBINE_1_RPM": 2000}), ("paused", {"GAME_SIM_SPEED": 0})):
        check(f"refuses: {name}", bool(autopilot.not_ready({**r, **change})), autopilot.not_ready({**r, **change}))


def group(job):
    """One group of checks in its own process: (passed, what it printed)."""
    text = io.StringIO()
    with contextlib.redirect_stdout(text):
        globals()[job[0]](*job[1:])
    return not failed, text.getvalue()


JOBS = [("holding", 1.0, 0.005), ("holding", 5.0, 0.01), ("holding", 25.0, 0.015), ("holding", 80.0, 0.01), ("bigger_pumps", 5.0), ("bigger_pumps", 80.0), ("bigger_pumps", 160.0), ("bigger_pumps", 200.0), ("balance",), ("your_hands",), ("a_loop_joins",), ("power_against_efficiency",), ("protection",), ("steam_pressure",), ("rough_start",), ("crashes",), ("asks_for_1x",), ("fast_forward",), ("rods_by_factor",), ("pumps_and_efficiency",), ("efficiency_changes_all", 4500, 5.0), ("efficiency_changes_all", 1000, 80.0), ("efficiency_on_one_loop",), ("commands",)]

if __name__ == "__main__":
    with concurrent.futures.ProcessPoolExecutor(max_tasks_per_child=1) as pool:
        results = list(pool.map(group, JOBS))
    print("".join(text for _, text in results), end="")
    good = all(ok for ok, _ in results)
    print("all passed" if good else "FAILED")
    raise SystemExit(not good)
