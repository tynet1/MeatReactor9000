"""Autopilot: holds a running plant at the targets you give it, on every loop that is running.

    py -3.12 autopilot.py run                 watches and says what it would do; sends nothing
    py -3.12 autopilot.py run --live          flies the plant, and starts its own guard in a second window
    py -3.12 autopilot.py set core_temp 325   a new target, any time
    py -3.12 autopilot.py set steam.3 70      for one loop only
    py -3.12 autopilot.py set power demand    follows the city; a number is total MW
    py -3.12 autopilot.py set power hold      only turns the main valves down when steam or the resistor banks need it (the start setting)
    py -3.12 autopilot.py set power off       gives those controls back to you. "set" with a value takes them again
    py -3.12 autopilot.py targets             the targets and the latest readings
    py -3.12 autopilot.py stop                hands everything back and leaves the plant as it is

    target      control it moves                    range
    core_temp   all rods                            290 to 350 C
    steam       turbine bypass, per loop            45 to 85 bar
    water       secondary (feed) pump, per loop     30000 to 39000 L
    power       main steam valves, loops on grid    15 to 400 MW, demand or hold
    tank        operational ejector                 700 to 1800
    pumps       core (primary) pump, per loop       15 to 100 %, in slow steps at 1x
    efficiency  all of them but the water and tank  3 to 35 %, or off (the start setting). Electric power for the reactor's heat, see README.md
    speed       the game speed                      2 or 4, the fastest it may go while the plant is steady, or off (the start setting)

Without a target it holds what it finds when it starts. It doesn't start a plant: drive.py and fast.py do that.
Move a control yourself and it lets go of that control only. Dials that are linked at the panel, or stand alike, are turned together. Rods come out at 1x only, 0.5 at most at a time.
"""
import collections, json, os, statistics, subprocess, sys, threading, time, urllib.parse
import nuc, pilot
from nuc import is_true, num

FOLDER = nuc.ROOT / "autopilot"
TARGETS, STOP, ALIVE, GUARD_ALIVE, TRIP, SLOW, STATUS, OVER = "targets.json", "stop", "alive", "guard-alive", "tripped", "slow-down", "status.json", "over"
WATCHING, LAST = "watching", "last"  # for the panel in the game: a sign of life without --live, and how the last run went
RANGES = {"core_temp": (290, 350), "steam": (45, 85), "water": (30000, 39000), "power": (15, 400), "tank": (700, 1800), "pumps": (15, 100), "efficiency": (3, 35), "speed": (2, 4)}
PER_LOOP = ("steam", "water", "pumps")
LOOPS = (0, 1, 2)

RODS, EJECTOR = "RODS_ALL_POS_ORDERED", "STEAM_EJECTOR_OPERATIONAL_MOTIVE_VALVE"
BYPASS, VALVE, FEED = "STEAM_TURBINE_{}_BYPASS_ORDERED", "MSCV_{}_OPENING_ORDERED", "COOLANT_SEC_CIRCULATION_PUMP_{}_ORDERED_SPEED"
PUMP = "COOLANT_CORE_CIRCULATION_PUMP_{}_ORDERED_SPEED"
SPEED, SPEEDS = "PLAYER/speed", {1: "NORMAL", 2: "FAST", 4: "FASTEST"}  # the mod turns it, not the webserver
VENT = "STEAM_GEN_{}_VENT_SWITCH"  # the guard's
COMMANDS = {RODS, EJECTOR, *(n.format(i) for n in (BYPASS, VALVE, FEED, PUMP, VENT) for i in LOOPS), *(f"ROD_BANK_POS_{i}_ORDERED" for i in range(9))}

NAMES = """GAME_SIM_SPEED TIME TIME_STAMP TIME_DAY ALARMS_ACTIVE CORE_TEMP CORE_FUEL_AVG_TEMPERATURE CORE_FACTOR CORE_FACTOR_CHANGE CORE_XENON_CUMULATIVE COOLANT_CORE_FLOW_OUT CORE_PRESSURE CORE_INTEGRITY CORE_STATE_CRITICALITY RODS_QUANTITY
CONDENSER_PRESSURE VACUUM_RETENTION_TANK_VOLUME CONDENSER_VACUUM_PUMP_ACTIVE STEAM_EJECTOR_OPERATIONAL_MOTIVE_VALVE_ORDERED POWER_DEMAND_MW
RES_ABSORPTION_CAPACITY_MW RES_EFFECTIVELY_DERIVED_ENERGY_MW RESISTOR_BANKS_JSON""".split() + nuc.BANKS_ORDERED + nuc.BANKS_ACTUAL
LOOP = {"water": "COOLANT_SEC_{}_LIQUID_VOLUME", "steam": "COOLANT_SEC_{}_PRESSURE", "valve": "MSCV_{}_OPENING_ACTUAL",
        "bypass": "STEAM_TURBINE_{}_BYPASS_ACTUAL", "feed": "COOLANT_SEC_CIRCULATION_PUMP_{}_ORDERED_SPEED", "feed_speed": "COOLANT_SEC_CIRCULATION_PUMP_{}_SPEED", "feed_size": "COOLANT_SEC_CIRCULATION_PUMP_{}_CAPACITY",
        "evaporated": "STEAM_GEN_{}_EVAPORATED", "core_pump_size": "COOLANT_CORE_CIRCULATION_PUMP_{}_CAPACITY",
        "core_pump": "COOLANT_CORE_CIRCULATION_PUMP_{}_SPEED", "core_pump_order": "COOLANT_CORE_CIRCULATION_PUMP_{}_ORDERED_SPEED",
        "rpm": "STEAM_TURBINE_{}_RPM", "kw": "GENERATOR_{}_KW", "breaker": "GENERATOR_{}_BREAKER"}
NAMES += [n.format(i) for i in LOOPS for n in (*LOOP.values(), VENT)]

STEAM_START = 90.0  # bar. The guard vents at 95 and shuts down at 97
FEED_GAIN = 1.5  # the water gains this much more than the pump brings, because colder water evaporates less
BYPASS_GAIN = 0.008  # bar per second for one percent. Measured 0.003 to 0.008; the strongest, so that it never overcorrects
# Without xenon the core stands still while CORE_FACTOR is between two edges, and jumps by several degrees past them. Read from six
# recordings of five plants on 2026-12-28: the edges at 311 C, and how much they rise per degree. With xenon the factor was 32 to 190.
SAGS, CLIMBS, EDGE_RISES = 2.97, 3.30, 0.012
FURTHER_OUT = 3.0  # the rods may go this much further out than where they were when it took them
VALVE_LEAST = 3  # percent. At 1 the turbine fell out of sync
BANK_WARM, BANK_HOT, BANK_CUT, BANK_SHARE = 40.0, 45.0, 50.0, 0.4  # C to stop climbing, to back off, for the guard to step in, and the share of the listed capacity it will use
CORE_HOT = 358.0
HEAT = 46.5  # MW of reactor heat for each litre of steam a second. Fits two readings of the game's own screen within 3 %, both with the core pumps at 100
FLOW_ALARM = 450  # core flow of one loop below which the game asked for a scram: 405 brought the alarm, 450 did not. Measured with pumps of 4,500 only; pumps of 1,000 ran at 300 and 400 without it
FLOW_MOST = 1200  # core flow of one loop: three pumps of 4,500 brought 3,600 from 100 % down to 27 %, and less at 26
BYPASS_LEAST = 3  # percent that an efficiency target leaves open, so that the steam pressure can still be steered both ways
STEAM_MOST, CORE_LEAST = 78, 300  # how far an efficiency target raises the steam targets, and lowers the core's
STEAM_ROOM = 3.0  # bar above the steam target that it lets the pressure rise
MARGIN = 5.0  # MW above the city's demand


def clamp(v, low, high):
    return max(low, min(high, v))


class Plant(nuc.Plant):
    """The webserver, with the autopilot's own list of commands."""

    def read(self, names=NAMES):
        return super().read(names)

    def post(self, name, value):
        if name not in COMMANDS:
            raise ValueError(f"{name} is not one of the autopilot's controls")
        if not self.live:
            raise RuntimeError("not live: no commands are sent")
        self.log.write("command", quiet=True, name=name, value=value)
        try:
            with self.open(urllib.parse.urlencode({"variable": name, "value": value}), data=b"", method="POST") as r:
                r.read()
        except OSError as e:
            raise nuc.Down(f"{name}={value}: {type(e).__name__}: {e}") from e


def loop(r, i):
    """The readings of one loop. on_grid: its breaker is closed (the game's reading is true when it is open)."""
    out = {k: num(r.get(n.format(i))) for k, n in LOOP.items()}
    breaker = r.get(LOOP["breaker"].format(i))
    out["on_grid"] = breaker is not None and not is_true(breaker)
    out["running"] = out["on_grid"] or (out["feed"] or 0) >= 1 and (out["steam"] or 0) > 20
    return out


class SaveWatch:
    """Notices that another save was loaded, by the plant's clock."""

    def __init__(self):
        self.stamp = self.day = None

    def other(self, r):
        stamp, day = num(r.get("TIME_STAMP")), num(r.get("TIME_DAY"))
        if stamp is None:
            return False
        old, old_day, self.stamp, self.day = self.stamp, self.day, stamp, day
        if old is None or None not in (day, old_day) and day == old_day + 1 and stamp < old:  # midnight, in case the clock starts again
            return False
        return stamp < old - 1 or stamp > old + 30


class Median:
    """The middle of the last three readings: the core temperature sometimes reads 1 C too high once."""

    def __init__(self):
        self.last = collections.deque(maxlen=3)

    def add(self, v):
        if v is None:
            return None
        self.last.append(v)
        return statistics.median(self.last)


class Control:
    """One control: what was ordered last, and whether the plant still shows that. Some have no order to read back, only where they are."""

    def __init__(self, name, tolerance):
        self.name, self.tolerance = name, tolerance
        self.order = None

    def adopt(self, value, t):
        self.order, self.path, self.arrived, self.last = value, (value, value), True, value
        self.at = self.moving = t
        self.resent, self.odd = False, 0

    def ordered(self, value, reading, t):
        self.path = (reading, self.order, value)  # it may still be on its way to the last order
        self.order, self.arrived, self.resent, self.at, self.moving, self.odd = value, False, False, t, t, 0

    def check(self, reading, t):
        """None, "lost" (send it again) or "moved" (somebody else has it)."""
        if abs(reading - self.last) > 0.05:
            self.moving = t
        self.last = reading
        near = lambda a: abs(reading - a) <= self.tolerance
        if near(self.order):
            self.arrived, self.odd = True, 0
            return None
        outside = not min(self.path) - self.tolerance <= reading <= max(self.path) + self.tolerance
        if self.arrived or outside:
            self.odd += 1
            return "moved" if self.odd >= 2 else None
        if t - max(self.at, self.moving) > 12:
            if self.resent or not any(near(p) for p in self.path):
                return "moved"
            self.resent, self.at = True, t
            return "lost"
        return None


class Trend:
    """Readings over plant time, so that game speed doesn't change what a rate means."""

    def __init__(self, keep=130):
        self.rows, self.keep = collections.deque(), keep

    def add(self, now, values):
        self.rows.append((now, values))
        while now - self.rows[0][0] > self.keep:
            self.rows.popleft()

    def rate(self, key, seconds):
        """Change per plant second over about the last seconds, or None if they aren't covered yet."""
        if not self.rows:
            return None
        now = self.rows[-1][0]
        rows = []
        for t, values in reversed(self.rows):
            if values.get(key) is not None:
                rows.append((t, values[key]))
            if now - t >= seconds * 0.9:
                break
        else:
            return None
        # The slope through all readings: one loop's water and steam jumped back and forth every second.
        if len(rows) < 2:
            return None
        middle, average = (sum(row[k] for row in rows) / len(rows) for k in (0, 1))
        spread = sum((t - middle) ** 2 for t, _ in rows)
        return sum((t - middle) * (v - average) for t, v in rows) / spread if spread else None

    def net(self, key, seconds):
        """How far it went over the last seconds: the median of the last quarter less that of the first. None if they aren't covered yet."""
        if not self.rows or self.rows[-1][0] - self.rows[0][0] < seconds * 0.9:
            return None
        now = self.rows[-1][0]
        first, last = ([v[key] for t, v in self.rows if low <= now - t <= high and v.get(key) is not None] for low, high in ((seconds * 0.75, seconds), (0, seconds * 0.25)))
        return statistics.median(last) - statistics.median(first) if first and last else None


def read_json(path):
    try:
        out = json.loads(path.read_text(encoding="utf-8"))
        return out if isinstance(out, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path, data):
    tmp = path.with_name(f"{path.name}-{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    for _ in range(20):  # Windows refuses while somebody reads it
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05)
    tmp.unlink(missing_ok=True)


def written_time(path):
    try:
        return float(path.read_text())
    except (OSError, ValueError):
        return None


def parse_target(name, value):
    """(name, value) checked. The value is a number, "demand" or "off". Raises ValueError with the reason."""
    base, dot, which = name.partition(".")
    if base not in RANGES or dot and (base not in PER_LOOP or which not in ("1", "2", "3")):
        raise ValueError(f"no target is called {name}. There are: {', '.join(RANGES)}, and steam.1 or water.3 for one loop")
    if value == "off" or value in ("demand", "hold") and base == "power":
        return name, value
    v, (low, high) = num(value), RANGES[base]
    if v is None or not low <= v <= high:
        raise ValueError(f"{base} goes from {low} to {high}{', or demand, or hold' if base == 'power' else ''}, or off")
    if base == "speed" and v not in SPEEDS:
        raise ValueError("speed is 2 or 4, or off")
    return name, v


class Autopilot:
    def __init__(self, plant, log, folder, live=False, wall=time.time, threads=True):
        self.plant, self.log, self.folder, self.live, self.wall, self.threads = plant, log, folder, live, wall, threads
        self.trend, self.saves = Trend(), SaveWatch()
        self.now, self.last_wall = 0.0, None  # plant seconds since it started
        self.controls = {}
        self.targets, self.seen_targets = {}, {}
        self.free = {}  # control -> why it isn't ours
        self.together = {}  # kind of dial -> whether all loops get the same setting
        self.median = Median()
        self.links = {}  # control that was moved -> (when, where it was)
        self.said, self.next = {}, {}
        self.edges = [SAGS, CLIMBS]  # corrected by what this core does
        self.rod_worth, self.factor_before = 3.3, None  # CORE_FACTOR per point of rod: 1.1 to 3.3 were seen, and the high one gives small steps
        self.factor_at = None  # (since when, CORE_FACTOR)
        self.running = 1
        self.travel = 0  # 1 while it warms the core to its target, -1 while it cools it
        self.band = None  # (CORE_FACTOR, sags below, climbs above) now, or None if it says nothing on this plant
        self.rod_step, self.rod_move, self.rod_limit = 0.05, None, None  # small until it has seen what a step does
        self.weak = 0  # rod steps in a row that did little
        self.need = None  # what the player has to do, shown in the game
        self.shove, self.shoved_at, self.shoved_rate = 0.0, -1e9, 0.0
        self.no_rods_out_until = 0.0
        self.alarms_at_start = None
        self.guard_seen = wall()
        self.core_pumps = None
        self.efficiency_now, self.efficiencies, self.there = None, collections.deque(), False
        self.speed_seen, self.speed_asked, self.sped = None, None, False  # last reading; (speed, when) of our own request; whether we made it fast
        self.steady_since, self.next_speed = None, 0.0
        self.pace_waits = None  # why it doesn't go faster now
        self.before = None  # your targets from before an efficiency target changed them
        self.fixed = set()  # the ones you set since, which it leaves alone
        self.stuck = None  # why efficiency can't rise further
        self.doing = None  # what it does for an efficiency target, for the line in the game
        self.at_edge = self.past_edge = False  # core pumps: waits where the flow starts to fall; you asked for less anyway
        self.grid, self.grid_at = None, 0.0
        self.ended = None
        self.recent = collections.deque(maxlen=6)  # for the panel in the game

    # --- helpers

    def tell(self, kind, every=120, **data):
        if self.wall() - self.said.get(kind, -1e9) >= every:
            self.said[kind] = self.wall()
            self.log.write(kind, **data)
            self.recent.append(kind.replace("_", " ").capitalize() + (f": {data['why']}" if "why" in data else ""))

    def end(self, why):
        self.ended = why
        if self.sped and self.live and why != "another save was loaded":
            self.change_speed(1, wait=True)  # nobody moves the rods from here on
        (self.folder / LAST).write_text(why)
        self.log.write("ENDED", why=why, note="the plant keeps its last settings; stay at 1x until you have it")
        return False

    def ready(self, key):
        """Whether the wait that done() set is over. Waits are in plant seconds."""
        return self.now >= self.next.get(key, 0.0)

    def done(self, key, seconds):
        self.next[key] = self.now + seconds

    def control(self, name, reading, tolerance=0.6):
        """The control if it is ours to move now, else None. Notices when somebody else moves it."""
        if reading is None or name in self.free:
            return None
        c = self.controls.setdefault(name, Control(name, tolerance))
        t = self.wall()
        if c.order is None or not self.live:
            c.adopt(reading, t)
            return c
        state = c.check(reading, t)
        if state == "lost":
            self.log.write("sent_again", name=name, value=c.order)
            self.send(name, c.order)
        elif state == "moved":
            self.let_go(name, "it was moved, by you or by the guard", ordered=c.order, reads=reading)
            self.links[name] = (t, c.order)
            return None
        return c

    def let_go(self, name, why, **data):
        self.free[name] = why
        self.controls.pop(name, None)
        self.log.write("YOU_HAVE", control=name, why=why, **data)
        self.recent.append(f"You have {plain(name)}: {why}")

    def check_links(self, r):
        """Dials that are linked at the panel move together: then an order for one loop turns all of them."""
        t = self.wall()
        for name, (when, was) in list(self.links.items()):
            if t - when > 25:
                del self.links[name]
                continue
            for kind, reading in ((BYPASS, "bypass"), (VALVE, "valve"), (FEED, "feed"), (PUMP, "core_pump_order")):
                group = {kind.format(i): i for i in LOOPS}
                if name not in group:
                    continue
                here = loop(r, group[name])[reading]
                for other in group:
                    c = self.controls.get(other)
                    if other != name and c and c.arrived and here is not None and abs(here - c.order) < 0.1 and abs(was - c.order) > 0.5 and abs(c.at - when) < 25:
                        self.log.write("LINKED_AT_THE_PANEL", controls=reading, note="all loops now get the same setting")
                        self.together[kind] = True
                        for n in group:  # they all stand where this order put them
                            self.free.pop(n, None)
                            self.controls.pop(n, None)
                        self.links.clear()
                        return

    def send(self, name, value):
        try:
            self.plant.post(name, f"{value:g}")
        except (nuc.Down, RuntimeError) as e:
            self.tell("command_failed", name=name, value=value, error=str(e))

    def move(self, c, value, reading, why):
        self.log.write("move" if self.live else "WOULD_MOVE", control=c.name, before=round(c.order, 2), to=value, why=why)
        self.recent.append(f"{'' if self.live else 'Would set '}{plain(c.name)} {c.order:g} to {value:g}")
        if self.live:
            c.ordered(value, reading, self.wall())
            self.send(c.name, value)

    # --- targets

    def load_targets(self, r, loops):
        """Takes what changed in the file. A target that is set again also takes its controls back."""
        for name, row in read_json(self.folder / TARGETS).items():
            if not isinstance(row, dict) or self.seen_targets.get(name) == row:
                continue
            self.seen_targets[name] = row
            self.stuck = None
            try:
                name, value = parse_target(name, row.get("value"))
            except ValueError as e:
                self.log.write("target_ignored", name=name, why=str(e))
                continue
            base, _, which = name.partition(".")
            keys = [name] if which else [f"{base}.{i + 1}" for i in LOOPS] if base in PER_LOOP else [base]
            if base == "efficiency":
                self.take_over(value)
            for key in keys:
                self.targets[key] = value
                if self.before is not None and base != "efficiency":
                    self.fixed.add(key)
                    self.before[key] = value
                for control in self.governs(key):
                    self.free.pop(control, None)
                    self.controls.pop(control, None)
                if which:  # you want them different
                    self.together[{"steam": BYPASS, "water": FEED, "pumps": PUMP}[base]] = False
            if base == "pumps":
                self.past_edge = self.at_edge and value != "off"
                self.at_edge = False
            if base == "core_temp":
                self.rod_limit, self.rod_move = None, None
            self.log.write("target", name=name, value=value)
        held = {"core_temp": num(r.get("CORE_TEMP")), "tank": 1250.0,
                "power": "hold", "efficiency": "off", "speed": "off"}
        held.update({f"{k}.{i + 1}": x[k] for i, x in loops.items() if x["running"] for k in ("steam", "water")})
        # Players run some core pumps slower than it would, so those are left alone.
        held.update({f"pumps.{i + 1}": x["core_pump_order"] if x["core_pump_order"] >= RANGES["pumps"][0] else "off" for i, x in loops.items() if x["running"] and x["core_pump_order"] is not None})
        for key, value in held.items():
            if key not in self.targets and value is not None:
                self.targets[key] = value if value in ("hold", "off") else round(clamp(value, *RANGES[key.partition(".")[0]]), 1)
                self.log.write("holds_what_it_found", name=key, value=self.targets[key])

    def take_over(self, value):
        """An efficiency target may change the others. Switched off, it puts yours back."""
        if value != "off" and self.before is None:
            self.before = {k: v for k, v in self.targets.items() if k != "efficiency"}
        elif value == "off" and self.before is not None:
            back = {k: v for k, v in self.before.items() if self.targets.get(k) != v}
            self.targets.update(back)
            self.before = None
            self.fixed.clear()
            if back:
                self.log.write("your_targets_are_back", **{k.replace(".", "_"): v for k, v in back.items()})

    def changed(self):
        """The targets that differ from yours because of the efficiency target."""
        return [k for k, v in (self.before or {}).items() if self.targets.get(k) != v]

    @staticmethod
    def governs(key):
        base, _, which = key.partition(".")
        if base in PER_LOOP:
            return [{"steam": BYPASS, "water": FEED, "pumps": PUMP}[base].format(int(which) - 1)]
        return {"core_temp": [RODS], "tank": [EJECTOR], "power": [VALVE.format(i) for i in LOOPS], "efficiency": [], "speed": [SPEED]}[base]

    def target(self, key):
        v = self.targets.get(key)
        return None if v == "off" else v

    # --- the loop

    def tick(self):
        """Reads once and orders what is needed. Returns False when it is time to end."""
        t = self.wall()
        if (self.folder / STOP).exists():
            return self.end("you stopped it")
        if (self.folder / OVER).exists():
            return self.end("the guard ended: " + (self.folder / OVER).read_text())
        if not self.live:
            (self.folder / WATCHING).write_text(str(t))
        else:
            (self.folder / ALIVE).write_text(str(t))
            self.guard_seen = written_time(self.folder / GUARD_ALIVE) or self.guard_seen
            if t - self.guard_seen > 15:
                return self.end("the guard isn't running")
        try:
            r = self.plant.read()
        except nuc.Down as e:
            self.tell("read_failed", every=30, error=str(e))
            self.last_wall = None
            return True
        if self.saves.other(r):
            return self.end("another save was loaded")
        speed = num(r.get("GAME_SIM_SPEED"))
        if not speed:
            self.last_wall = self.speed_seen = None
            return True  # paused: nothing changes and nothing may be sent
        self.now += min(t - self.last_wall, 5) * speed if self.last_wall is not None else 0
        self.last_wall = t
        loops = {i: loop(r, i) for i in LOOPS}
        core, tank = self.median.add(num(r.get("CORE_TEMP"))), num(r.get("VACUUM_RETENTION_TANK_VOLUME"))
        if core is None:
            self.tell("core_temperature_missing", every=30)
            return True
        self.trend.add(self.now, {"core": core, "tank": tank, **{f"steam{i}": x["steam"] for i, x in loops.items()}, **{f"water{i}": x["water"] for i, x in loops.items()}})
        self.load_targets(r, loops)
        hold_back = self.cautious(r, loops)
        tripped = (self.folder / TRIP).exists()
        if tripped:
            self.tell("GUARD_TRIPPED_only_water_and_tank_are_held", every=300, why=(self.folder / TRIP).read_text())
        else:
            self.rods(r, core, speed, hold_back)
        running = {i: x for i, x in loops.items() if x["running"]}
        self.running = len(running)
        self.dials(FEED, "feed", running, self.water)
        if not tripped:  # a slowing turbine is the guard's: steam once turned one again
            self.dials(BYPASS, "bypass", {i: x for i, x in running.items() if not (x["on_grid"] and (x["rpm"] or 0) < 2950)}, self.steam)
        if not tripped:
            self.power(r, loops, hold_back)
            self.efficiency(r, core, speed, running, hold_back)
            self.pumps(core, speed, running, hold_back)
        self.tank(r, tank, loops)
        self.pace(r, core, speed, running, hold_back or tripped and "the guard shut the plant down")
        self.check_links(r)
        self.show(r, loops, core, tank, speed)
        return True

    def cautious(self, r, loops):
        """Why the rods may not come out and the power may not go up, or None."""
        alarms = str(r.get("ALARMS_ACTIVE") or "")
        if self.alarms_at_start is None:
            self.alarms_at_start = alarms
        rate = self.trend.rate("core", 10)
        pumps = [x["core_pump_order"] for x in loops.values()]
        # Its own steps are small enough for the rods to follow.
        if self.core_pumps is not None and any(abs((a or 0) - (b or 0)) > 5.5 for a, b in zip(pumps, self.core_pumps)) or rate is not None and rate < -0.5:
            # Cold water from another loop took one core down by 50 C in 20 s. It passes, and the core takes off if the rods came out.
            self.no_rods_out_until = self.now + 180
        self.core_pumps = pumps
        why = (alarms and alarms != self.alarms_at_start and f"alarm: {alarms}" or self.now < self.no_rods_out_until and "a coolant pump changed or the core dropped fast"
               or (num(r.get("CONDENSER_PRESSURE")) or 0) > 0.15 and "vacuum is poor" or None)
        if why:
            self.tell("holding_back", why=why)
        return why

    def rods(self, r, core, speed, hold_back):
        self.need = None
        aim = self.target("core_temp")
        each = nuc.banks(r, nuc.BANKS_ORDERED)
        if aim is None or RODS in self.free or not each:
            rate = self.trend.rate("core", 10) or 0
            if rate > 0.05 and core + 60 * rate > (aim or CORE_HOT - 20) + 10:  # where it is a minute from now
                self.need = "the core heats up and the rods are yours. Put them in, or set the core target to give them back"
            return
        if max(each) - min(each) > 0.15 and (self.controls.get(RODS) is None or self.controls[RODS].arrived):
            self.let_go(RODS, "the rod banks have different positions", positions=each)
            return
        c = self.control(RODS, min(each), 0.015)
        if not c:
            return
        if self.rod_limit is None:
            self.rod_limit = c.order - FURTHER_OUT
        rate = self.trend.rate("core", max(20, 12 * speed))
        if core < aim - 1.5 and (rate or 0) < 0.02:
            if speed > 1:
                self.need = "go to 1x. The core is below its target, and the rods come out at 1x only"
            elif c.order - 0.02 < self.rod_limit - 1e-6:
                self.need = "set the core target again, or lower it. The rods are at the autopilot's limit"
        if self.learn_band(r, c, core, hold_back):
            return self.rods_by_factor(c, core, aim, speed, hold_back)
        if self.fast_forward():
            aim += 1  # the core often sags at 2x and 4x, where the rods can't come out
        since = self.now - (self.rod_move[0] if self.rod_move else -1e9)
        if rate is None:
            return
        too_hot = core > CORE_HOT or core > aim + 12 and rate > 0
        slowing = since < 30 and rate < 0.8 * self.shoved_rate  # the last one works, and the rate looks back 20 s
        if (too_hot or rate > 0.3 and not slowing) and since > 10:
            # A full 0.5 puts a core with strong rods out, so a fast rise gets a small one first, and twice as much each time it isn't enough.
            self.shove = 0.5 if too_hot else min(0.5, self.shove * 2 if self.now - self.shoved_at < 30 else 2 * self.rod_step)
            if not too_hot and since < 45 and self.rod_move and self.rod_move[3] < 0:  # its own last step did this: take that back, and take smaller ones
                self.shove, self.rod_step = -self.rod_move[3], max(0.02, self.rod_step / 2)
            self.shoved_at, self.shoved_rate = self.now, rate
            self.move_rods(c, round(self.shove, 2), rate, 0, f"core {core:.1f} C, rising {rate * 60:.1f} a minute")
            return
        if since < 45:
            return
        want = clamp((aim - core) / 150, -0.10, 0.05)  # C per second
        cooling = core > aim + 1.5 and "core_temp" in self.changed()  # on purpose, for an efficiency target
        if cooling:
            want = min(want, -0.03)
        if self.live and self.rod_move and self.rod_move[2]:  # what did the last step do?
            did = (rate - self.rod_move[1]) / self.rod_move[2]
            self.weak = self.weak + 1 if did < 0.5 else 0
            # Larger only after two weak ones: the core's answer to a step was still growing after 45 seconds.
            self.rod_step = clamp(self.rod_step * (1.5 if self.weak == 2 else 0.6 if did > 1.5 else 1), 0.02, 0.5)
            self.weak %= 2
            if did < 0.5 and (aim - core > 3 or cooling) and abs(rate) < 0.015 and self.rod_step < 0.2:
                # Far below its target and standing still: steps of 0.05 once did nothing for minutes, until the player pulled the rods out too far.
                self.rod_step, self.weak = min(0.2, self.rod_step * 2), 0
            self.rod_move = (*self.rod_move[:2], 0, self.rod_move[3])
        off = want - rate
        if abs(aim - core) < 1.5 and abs(rate) < 0.015 or abs(off) < 0.01 or cooling and -0.06 < rate < want:
            return
        why = f"core {core:.1f} C, changing {rate * 60:+.1f} a minute, target {aim:g}"
        if off < 0:
            self.move_rods(c, round(self.rod_step, 2), rate, off, why)
        elif hold_back:
            return
        elif speed > 1:
            if core < aim - 1.5:
                self.tell("CORE_COOLS_AND_RODS_NEED_1X", every=300, core=round(core, 1), target=aim)
                if core < aim - 3 and self.live and self.ready("slow"):
                    self.done("slow", 1200)
                    (self.folder / SLOW).write_text("the core cools, and the rods come out at 1x only")
        elif c.order - 0.02 < self.rod_limit - 1e-6:
            self.tell("RODS_AT_MY_LIMIT", limit=round(self.rod_limit, 1), note="set core_temp again to allow more, or lower it")
        else:
            self.move_rods(c, -min(round(self.rod_step, 2), c.order - self.rod_limit), rate, off, why)

    def learn_band(self, r, c, core, hold_back):
        """Where CORE_FACTOR stands between the edges of this core, as (now, sags below, climbs above), or None."""
        factor, change, xenon = (num(r.get(n)) for n in ("CORE_FACTOR", "CORE_FACTOR_CHANGE", "CORE_XENON_CUMULATIVE"))
        self.band = None
        if None in (factor, change, xenon) or xenon > 0 or change <= 0 or not 1.5 < factor < 6:
            return None
        since = self.now - (self.rod_move[0] if self.rod_move else -1e9)
        if self.factor_before and c.arrived and since >= 8:
            before, by = self.factor_before
            self.factor_before = None
            if abs(by) >= 0.03 and (before - factor) / by > 0:
                self.rod_worth = clamp((before - factor) / by, 0.5, 6)
        warmer = EDGE_RISES * (core - 311)
        if self.factor_at is None or abs(factor - self.factor_at[1]) > 0.05:
            self.factor_at = self.now, factor  # something else than fuel use changed it, or it's time to look again
        if not hold_back:
            here, (low, high) = factor - warmer, self.edges
            alike = min(since, self.now - self.factor_at[0])  # how long the core has had this factor
            # At least half a degree: the reading wobbles in steps of up to 0.2, and one of those once passed for a climb.
            moves = next((by for by in (self.trend.net("core", span) for span, wait in ((20, 40), (40, 60), (100, 120)) if alike > wait) if by is not None and abs(by) > 0.5), 0)
            if moves < 0 and here < high:
                low = max(low, here)
            elif moves > 0 and here > low:
                high = min(high, here)
            elif alike > 40 and abs(self.trend.net("core", 30) or 0) < 0.25:
                low, high = min(low, here), max(high, here)
            low, high = clamp(low, SAGS - 0.2, SAGS + 0.2), clamp(high, CLIMBS - 0.2, CLIMBS + 0.2)
            if high - low >= 0.15 and [low, high] != self.edges:
                self.edges = [low, high]
                self.tell("core_factor_edges", every=120, sags=round(low, 3), climbs=round(high, 3), at_311_C=True)
        self.band = factor, self.edges[0] + warmer, self.edges[1] + warmer
        return self.band

    def rods_by_factor(self, c, core, aim, speed, hold_back):
        """Keeps CORE_FACTOR between the edges while the core is at its target, and just outside them to move the core."""
        (factor, low, high), rate = self.band, self.trend.rate("core", 20)
        since = self.now - (self.rod_move[0] if self.rod_move else -1e9)
        if rate is None:
            return
        width, fast = high - low, self.fast_forward()
        if core > CORE_HOT or rate > 0.3 and since > 10:
            if since > 10:
                self.move_rods(c, 0.5 if core > CORE_HOT else round(clamp((factor - low) / self.rod_worth, 0.1, 0.5), 2), rate, 0, f"core {core:.1f} C, rising {rate * 60:.1f} a minute")
            return
        inside = low + 0.7 * width  # it falls by 0.1 an hour of the game's clock while the rods stand still
        if self.travel and self.travel * (aim - core - (15 * rate if abs(rate) > 0.005 else 0)) < 0.3:
            self.travel = 0  # there, or it gets there by itself
        elif not self.travel and abs(aim - core) > (1.5 if speed > 1 else 1.3):
            self.travel = 1 if core < aim else -1
        if not self.travel:
            if since > 70 and abs(rate) < 0.003 and low < factor < high:
                self.rod_limit = min(self.rod_limit, c.order - FURTHER_OUT)  # this place is safe, and the fuel burns: the rods have to follow
            if low + (0.5 if fast and speed == 1 else 0.2) * width <= factor <= high:
                return
            to, wait, why = inside, 30, "back between its edges"
        else:
            pace = clamp((aim - core) / 150, -0.10, 0.05)  # C per second
            if self.travel < 0 and "core_temp" in self.changed():  # on purpose, for an efficiency target
                pace = min(pace, -0.03)
            still = since > 45 and abs(self.trend.net("core", 40) or 0) < 0.35  # then this core's edge is further out than it knows
            to = (min(low, factor) if still else low) + min(pace, -0.01) / 0.2 if self.travel < 0 else (max(high, factor) if still else high) + max(pace, 0.02) / 0.6
            wait, why = 45, f"target {aim:g}"
            if (factor - to) * self.travel > 0 and rate * self.travel < 2 * max(abs(pace), 0.02):
                return  # already further than that, and the core isn't too fast
        by = round(clamp((factor - to) / self.rod_worth, -0.3, 0.3), 2)
        if since < wait or not c.arrived or abs(factor - to) < 0.03 or not by:
            return
        if not self.travel and (by > 0 or speed == 1 and not hold_back):  # an edge that was learned too narrow is tried again, a little at a time
            self.edges = [e + 0.1 * (usual - e) if (usual - e) * side > 0 else e for e, usual, side in zip(self.edges, (SAGS, CLIMBS), (-1, 1))]
        if by < 0:
            if hold_back:
                return
            if speed > 1:
                if fast:
                    self.need = "go to 1x. The core is about to cool, and the rods come out at 1x only"
                return
            if c.order - 0.02 < self.rod_limit - 1e-6:
                self.tell("RODS_AT_MY_LIMIT", limit=round(self.rod_limit, 1), note="set core_temp again to allow more, or lower it")
                return
            by = max(by, self.rod_limit - c.order)
        self.move_rods(c, by, rate, 0, f"core {core:.1f} C, changing {rate * 60:+.1f} a minute, factor {factor:.2f} to {to:.2f}, {why}")

    def move_rods(self, c, by, rate, wanted, why):
        to = round(clamp(c.order + by, 0, 100), 2)
        if to != c.order:
            self.factor_before = self.band and (self.band[0], to - c.order)
            self.move(c, to, c.order, why)
            self.rod_move = (self.now, rate, wanted, by)

    def dials(self, kind, reading, loops, wanted):
        """Turns the dial of each loop, or all of them alike by the average when they are linked at the panel or stood alike at the start."""
        group = {}
        for i, x in loops.items():
            c = self.control(kind.format(i), x[reading]) if self.target(f"{'steam' if kind == BYPASS else 'water'}.{i + 1}") is not None else None
            if c:
                group[i] = c
        if kind == BYPASS and kind not in self.together and len(group) > 1:
            orders = [c.order for c in group.values()]
            self.together[kind] = max(orders) - min(orders) < 0.6
            if self.together[kind]:
                self.log.write("TURNED_TOGETHER", controls=reading, note="they stand alike, so they may be linked. Set steam.1 to steam.3 to have them apart")
        self.still_alike(kind, group)
        if not self.together.get(kind) or len(group) < 2:
            for i, c in group.items():
                to = wanted(i, loops[i], c)
                if to:
                    self.move(c, to[0], loops[i][reading], to[1])
            return
        if kind == BYPASS:  # one setting can't meet three targets
            aims = [self.target(f"steam.{i + 1}") for i in group]
            if max(aims) > min(aims):
                self.targets.update({f"steam.{i + 1}": round(sum(aims) / len(aims), 1) for i in group})
        asks = [(c, i, wanted(i, loops[i], c, True)) for i, c in group.items()]
        if any(a[2] is None for a in asks) or not self.ready(kind):
            return
        first = asks[0][0]
        step = sum(to - c.order for c, _, (to, _, _) in asks) / len(asks)
        to = round(first.order) + round(step)
        if abs(step) >= 0.6 and to != round(first.order):
            for c, i, (_, why, _) in asks:
                self.move(c, to, loops[i][reading], why + ", all alike")
            self.done(kind, max(a[2][2] for a in asks))

    def still_alike(self, kind, group):
        """A loop that joined later may stand elsewhere. Then none may jump to the setting of another."""
        orders = [c.order for c in group.values()]
        if self.together.get(kind) and orders and max(orders) - min(orders) >= 0.6:
            self.together[kind] = False
            self.log.write("TURNED_ONE_BY_ONE", controls=plain(kind.format(0))[:-2], orders=orders)

    def steam(self, i, x, c, all_alike=False):
        """The bypass setting that loop i wants, and why. With all_alike also when nothing needs doing, and with the wait after it."""
        aim, rate = self.target(f"steam.{i + 1}"), self.trend.rate(f"steam{i}", 30)
        if x["steam"] is None or not all_alike and not self.ready(f"steam{i}"):
            return None
        off = aim - x["steam"]
        urgent = x["steam"] > max(aim + 10, 88)
        want = clamp(off / 150, -0.04, 0.04)  # bar per second
        quick, most, wait = self.trend.rate(f"steam{i}", 10), 5, 40
        if quick is not None and (urgent or abs(off) > 3 and abs(quick - want) > 0.06):
            # Steps of 5 let the steam run from 96 to 100 bar on 2026-12-28, and then back down to 75.
            rate, most = quick, max(5, 15 / max(self.running, 1))  # less with more loops, because all of them cool one core
            want = clamp(off / 100, -0.08, 0.08)
        if rate is None:  # a flight begins, and this steam isn't in a hurry
            return None
        step = (rate - want) / BYPASS_GAIN  # open, when it rises more than wanted
        if urgent:
            step = max(5, step)
        elif self.target("efficiency") and step > 0 and off > -2 * STEAM_ROOM and x["steam"] < max(aim, STEAM_MOST) + 4:
            step = 0  # efficiency() is closing them
        elif abs(off) < 1.5 and abs(rate) < 0.01 or abs(step) < 0.6 and not all_alike:
            step = 0
        to = clamp(round(c.order) + round(clamp(step, -most, most)), 0, 100)
        if most > 5 or urgent:
            wait = 8 + abs(to - c.order) / 1.3  # the bypass turns 1.3 a second, and then the rate of 10 s shows what it did
        if to == round(c.order) and step > 0 and off < -8:
            self.tell(f"BYPASS_{i + 1}_IS_FULLY_OPEN_and_steam_is_high", steam=round(x["steam"], 1))
        why = f"loop {i + 1} steam {x['steam']:.1f} bar, changing {rate * 60:+.1f} a minute, target {aim:g}"
        if all_alike:
            return to, why, wait
        if to == round(c.order):
            return None
        self.done(f"steam{i}", wait)
        return to, why

    def water(self, i, x, c, all_alike=False):
        """The feed pump setting that loop i wants, like steam()."""
        aim, rate = self.target(f"water.{i + 1}"), self.trend.rate(f"water{i}", 15)
        if None in (rate, x["water"], x["feed_speed"]):
            return None
        if x["feed_speed"] < c.order - 8 and self.wall() - c.at > 90:
            self.tell(f"FEED_PUMP_{i + 1}_DOES_NOT_FOLLOW", ordered=c.order, speed=x["feed_speed"])
        if not all_alike and not self.ready(f"water{i}") or abs(x["feed_speed"] - c.order) > 1.5:  # still on its way
            return None
        off = aim - x["water"]
        want = 0 if abs(off) < 300 else clamp((off - (300 if off > 0 else -300)) / 250, -12, 6)  # litres a second. More feed is cold water for the core, less isn't
        step = (want - rate) / (FEED_GAIN * (x["feed_size"] or 100) / 100)
        most = (12 if x["water"] < 28000 else 5) * min(1, 60 / (x["feed_size"] or 60))  # set on a pump of 60; a bigger one brings more cold water a point
        if rate - want > 10:  # a flight that began with the pump far too fast ended 10,000 L over its target
            most = max(most, 15 * min(1, 60 / (x["feed_size"] or 60)))
        to = clamp(round(c.order + clamp(step, -most, most)), 1, 100)
        why = f"loop {i + 1} water {x['water']:.0f} L, changing {rate:+.1f} a second, target {aim:g}"
        if all_alike:
            return to, why, 30
        if abs(step) < 0.75 or to == c.order:  # at 0.6 it went back and forth by 1 when the balance lay between two whole numbers
            return None
        self.done(f"water{i}", 30)
        return to, why

    def power(self, r, loops, hold_back):
        grid = {i for i, x in loops.items() if x["on_grid"]}
        if grid != self.grid:  # a breaker once read open for 100 seconds while its generator ran on, so the others don't make up for it at once
            self.grid_at = self.now if self.grid is not None else -300.0
            if self.grid is not None:
                self.log.write("breakers_changed", on_the_grid=[i + 1 for i in grid], note="no power changes for 5 minutes")
            self.grid = grid
        aim, demand = self.target("power"), num(r.get("POWER_DEMAND_MW"))
        on = {i: x for i, x in loops.items() if x["on_grid"] and None not in (x["valve"], x["kw"], x["rpm"]) and x["valve"] >= 1}
        ours = {i: self.control(VALVE.format(i), x["valve"]) for i, x in on.items()} if aim is not None else {}
        ours = {i: c for i, c in ours.items() if c and c.arrived}
        if not ours:
            return
        if aim == "demand":
            if demand is None:
                return
            aim = demand + MARGIN
        made = sum(x["kw"] for x in on.values()) / 1000
        aim = made if aim == "hold" else aim
        taken, capacity = num(r.get("RES_EFFECTIVELY_DERIVED_ENERGY_MW")) or 0.0, num(r.get("RES_ABSORPTION_CAPACITY_MW")) or 0.0
        hottest = max((pilot.bank_temperatures(r.get("RESISTOR_BANKS_JSON")) or {"": 0}).values(), default=0)
        each = {i: on[i]["kw"] / 1000 / max(on[i]["valve"], 1) for i in ours}  # MW for one percent
        starving = [i for i in ours if on[i]["steam"] is not None and on[i]["bypass"] < 1 and self.target(f"steam.{i + 1}") and on[i]["steam"] < self.target(f"steam.{i + 1}") - 5 and (self.trend.rate(f"steam{i}", 30) or 0) < 0.005]
        lower = {i: c for i, c in ours.items() if round(c.order) > VALVE_LEAST}
        if VALVE not in self.together and len(ours) > 1:  # like the bypasses
            self.together[VALVE] = max(c.order for c in ours.values()) - min(c.order for c in ours.values()) < 0.6
        self.still_alike(VALVE, ours)
        alike = self.together.get(VALVE) and len(ours) > 1
        if alike and len(ours) < len(on):
            return  # one of them is still turning, or yours
        one = 0.6 * (sum(each.values()) if alike else min(each.values()))
        if hottest > BANK_CUT:
            return  # the guard is turning them down now
        if hottest > BANK_HOT and lower:
            if self.ready("valve_in"):
                self.turn(max(lower, key=lambda i: lower[i].order), -1, ours, on, f"resistor bank at {hottest:.0f} C")
                self.done("valve_in", 8)
        elif any(i in lower for i in starving):
            if self.ready("valve_in"):
                i = next(i for i in starving if i in lower)
                self.turn(i, -1, ours, on, f"loop {i + 1} steam is down to {on[i]['steam']:.0f} bar with its bypass shut")
                self.done("valve_in", 15)
                self.done("valve", 120)
        elif self.ready("valve") and self.now - self.grid_at >= 300:
            if made - aim > one and lower:
                warm = self.target("core_temp")
                if warm is not None and self.trend.rows[-1][1]["core"] > warm + 2 and (self.trend.rate("core", 30) or 0) > 0.005:
                    return  # less steam taken warms the core further, so the rods go first
                self.turn(max(lower, key=lambda i: lower[i].order), -1, ours, on, f"{made:.0f} MW, target {aim:.0f}")
                self.done("valve", 25)
            elif aim - made > one and not hold_back:
                i = min(ours, key=lambda i: ours[i].order)
                if hottest > BANK_WARM or demand is None or made + one / 0.6 - demand > max(BANK_SHARE * capacity, 0.0):
                    self.tell("NO_MORE_POWER_the_resistor_banks_are_the_limit", every=600, into_banks=round(taken), hottest=hottest, capacity=capacity)
                elif on[i]["bypass"] < 1 and on[i]["steam"] < (self.target(f"steam.{i + 1}") or 0) + 1:
                    self.tell("NO_MORE_POWER_there_is_no_spare_steam", every=600, note="a higher core_temp makes more")
                elif ours[i].order < 100:
                    self.turn(i, 1, ours, on, f"{made:.0f} MW, target {aim:.0f}")
                    self.done("valve", 40)

    def turn(self, i, by, ours, on, why):
        """Turns a main valve, and the bypass the other way, so that the loop still takes about as much steam."""
        loops, to = list(ours) if self.together.get(VALVE) else [i], round(ours[i].order) + by
        for j in loops:
            self.move(ours[j], to, on[j]["valve"], why)
        bypasses = {j: self.controls.get(BYPASS.format(j)) for j in loops if self.target(f"steam.{j + 1}") is not None}
        if None in bypasses.values() or self.together.get(BYPASS) and len(loops) < len(on):
            return  # one bypass can't be turned alone when they are linked
        for j, b in bypasses.items():
            if 0 <= round(b.order) - by <= 100:
                self.move(b, round(b.order) - by, on[j]["bypass"], f"goes with valve {j + 1}")

    def pumps(self, core, speed, loops, hold_back):
        """Brings the core pumps to their targets, slowly enough for the rods and the bypasses to follow."""
        ours = {i: self.control(PUMP.format(i), x["core_pump_order"]) for i, x in loops.items() if self.target(f"pumps.{i + 1}") is not None}
        ours = {i: c for i, c in ours.items() if c}
        aims = {i: self.target(f"pumps.{i + 1}") for i in ours}
        if self.together.get(PUMP) and ours:
            aims = dict.fromkeys(ours, max(aims.values()))
        aim, rate = self.target("core_temp"), self.trend.rate("core", 20)
        # With too little flow the core heats up fast: from 16 to 10 % at once took it up 9 C in two minutes, until the rods caught it.
        hot = core - (aim or CORE_HOT - 20)
        if hot > 6 or hot > 4 and (rate or 0) > 0.05:
            short = {i: self.full_flow(x) for i, x in loops.items() if x["core_pump_order"] is not None and 1 <= x["core_pump_order"] < self.full_flow(x) < 100}
            back = {i: edge for i, edge in short.items() if i in ours}
            if set(short) - set(back):
                self.need = f"raise the core pumps to {max(short.values())}. The core gets too little coolant and heats up"
            if back and self.ready("rescue"):
                for i, edge in back.items():
                    self.targets[f"pumps.{i + 1}"] = edge
                    self.move(ours[i], round(min(edge, ours[i].order + 5), 1), loops[i]["core_pump_order"], f"core {core:.1f} C, too hot for so little coolant")
                self.tell("CORE_PUMPS_COME_BACK_UP", every=60, core=round(core, 1), to=max(back.values()))
                self.done("rescue", 10)
            if back:
                return
        starved = [i + 1 for i, x in loops.items() if (x["core_pump_size"] or 0) > FLOW_MOST and x["core_pump_order"] is not None and 1 <= x["core_pump_order"] < 100 * FLOW_ALARM / x["core_pump_size"]]
        if starved:
            self.need = self.need or f"core pump {', '.join(map(str, starved))} runs too slowly. The game may ask for a scram"
        steps, wait = {}, 20
        for i, c in ours.items():
            edge = self.full_flow(loops[i])
            if edge < 100 and aims[i] < edge <= c.order + 0.6 and not self.past_edge:
                aims[i], self.at_edge = edge, self.at_edge or c.order <= edge + 0.6
            if abs(aims[i] - c.order) >= 0.6:
                most = 5 if (c.order - 5) * (loops[i]["core_pump_size"] or 0) / 100 >= FLOW_MOST else 2  # where the flow probably doesn't change yet
                if c.order <= edge and aims[i] < c.order:
                    most, wait = 1, 40  # each step warms the core for a while
                steps[i] = clamp(aims[i] - c.order, -most, most)
        if self.at_edge:
            self.need = self.need or "below this speed the core gets less coolant. Set the core pumps once more to go lower"
        if not steps or not self.ready("pumps"):
            return
        if speed > 1:
            self.need = self.need or "go to 1x. The core pumps change at 1x only"
            return
        slower = min(steps.values()) < 0
        if rate is None or hold_back or not all(c.arrived for c in ours.values()):
            return
        if slower and (core > CORE_HOT - 6 or rate > 0.03 or aim is not None and core > aim + 3) or not slower and (rate < -0.05 or aim is not None and core < aim - 4):
            self.tell("core_pumps_wait_for_the_core", every=300, core=round(core, 1), a_minute=round(rate * 60, 1))
            return
        for i, step in steps.items():
            self.move(ours[i], round(ours[i].order + step, 1), loops[i]["core_pump_order"], f"target {aims[i]:g}")
        self.done("pumps", wait)

    def efficiency(self, r, core, speed, loops, hold_back):
        """Electric power for the reactor's heat, in percent, and one step towards its target.

        Steam that goes past the turbines makes heat and no power. So it closes the bypasses, as far as the steam pressure allows, and the rods
        go in to hold the core. Once the pressure is at its limit, it changes other targets."""
        steam = sum(x["evaporated"] or 0 for x in loops.values())
        made = sum(x["kw"] or 0 for x in loops.values() if x["on_grid"]) / 1000
        if steam > 1:
            self.efficiencies.append((self.now, min(100 * made / (HEAT * steam), 99.0)))
        while self.efficiencies and self.now - self.efficiencies[0][0] > 30:  # it swings by 3 % on a steady plant
            self.efficiencies.popleft()
        self.efficiency_now = round(sum(v for _, v in self.efficiencies) / len(self.efficiencies), 1) if self.efficiencies else None
        goal = self.target("efficiency")
        if goal is not None and self.stuck and (self.efficiency_now or 0) < goal:
            self.need = self.need or self.stuck
        power = self.targets.get("power")
        asked = power if isinstance(power, (int, float)) else (num(r.get("POWER_DEMAND_MW")) or 0) + MARGIN if power == "demand" else None
        if goal is not None and (self.efficiency_now or goal) < goal:
            if hold_back:
                self.need = self.need or f"efficiency waits: {hold_back}"
            # Less power means closing the main valves, and their steam then goes through the bypasses: it once took efficiency from 22 to 8 %.
            if asked is not None and made > asked + 10:
                if "power" in self.fixed:
                    self.need = self.need or f"your power target of {asked:.0f} MW lowers the efficiency. Raise it, or set efficiency off and on again"
                else:
                    self.targets["power"] = round(min(made, RANGES["power"][1]))
                    self.log.write("efficiency_keeps_the_power", target=self.targets["power"], instead_of=power)
                    self.recent.append(f"Efficiency keeps the power at {self.targets['power']}")
        if goal is None or self.efficiency_now is None:
            self.doing = None
            return
        self.there = self.efficiency_now >= goal - (1.5 if self.there else 0)
        if self.there:
            self.doing = "it is there"
            return
        if not self.ready("efficiency"):
            return
        self.doing = "waiting for the core and the steam to settle"
        aim, rate = self.target("core_temp"), self.trend.rate("core", 30)
        if aim is None or RODS in self.free:
            self.need = self.need or "give the autopilot the core temperature too. Efficiency needs the rods"
            return
        if speed > 1 and self.stuck:
            return
        if speed > 1:
            self.need = self.need or "go to 1x. Efficiency changes at 1x only"
            return
        yours = nuc.num((self.before or {}).get("core_temp"))  # a target it lowered itself is no reason to wait
        if rate is None or hold_back or core > max(aim, yours or 0) + 2 or not -0.06 < rate < 0.04:
            return  # the rods come first
        ours = {i: self.controls.get(BYPASS.format(i)) for i in loops if self.target(f"steam.{i + 1}") is not None}
        ours = {i: c for i, c in ours.items() if c and c.arrived and loops[i]["steam"] is not None}
        over = {i: loops[i]["steam"] - self.target(f"steam.{i + 1}") for i in ours}
        linked = self.together.get(BYPASS) and len(ours) > 1
        if linked:
            over = dict.fromkeys(ours, max(over.values()))
        high = {i: over[i] >= STEAM_ROOM or loops[i]["steam"] > max(self.target(f"steam.{i + 1}"), STEAM_MOST) + 1 for i in ours}
        if linked:
            high = dict.fromkeys(ours, any(high.values()))
        sags = any(v < -3 for v in over.values())  # a still cooler core would make even less steam
        cooler = self.cool_down(core, aim, goal) if not sags and any(c.order > BYPASS_LEAST + 5 for c in ours.values()) else None
        close = [i for i, c in ours.items() if c.order > BYPASS_LEAST and not high[i] and (self.trend.rate(f"steam{i}", 30) or 0) < 0.03]
        if close:
            for i in close:
                c = ours[i]
                self.move(c, max(round(c.order) - (2 if c.order > 20 else 1), BYPASS_LEAST), loops[i]["bypass"], f"efficiency {self.efficiency_now:g} %, target {goal:g}")
            self.done("efficiency", 45)
            self.doing = "closing the bypasses" + (" and cooling the core" if cooler else "")
            return
        if cooler:
            self.doing = f"cooling the core, next {cooler:g} C"
        slow = {}
        for i, c in ours.items():  # slower pumps save a little power, so down to where the flow would start to fall
            pump, key, edge = self.controls.get(PUMP.format(i)), f"pumps.{i + 1}", self.full_flow(loops[i])
            if c.order > BYPASS_LEAST and pump and pump.arrived and key not in self.fixed and self.target(key) == pump.order and pump.order > edge:
                slow[key] = edge
        if slow:
            self.targets.update(slow)
            self.log.write("efficiency_slows_core_pumps", **{k.replace(".", "_"): v for k, v in slow.items()}, efficiency=self.efficiency_now, target=goal)
            self.done("efficiency", 45)
            self.doing = "slowing the core pumps"
        elif all(c.order <= BYPASS_LEAST or high[i] for i, c in ours.items()):
            self.widen(core, made, goal, [i for i, c in ours.items() if c.order > BYPASS_LEAST], sags)

    def cool_down(self, core, aim, goal):
        """A cooler core makes less heat. While much steam still goes past the turbines, its target falls along with the other steps. Returns the target if it is on its way."""
        if "core_temp" in self.fixed or aim <= CORE_LEAST:
            return None
        if self.ready("cooler") and abs(core - aim) < 3:
            aim = max(CORE_LEAST, round(aim) - 2)
            self.targets["core_temp"] = aim
            self.log.write("efficiency_changes_a_target", names=["core_temp"], to=aim, efficiency=self.efficiency_now, target=goal)
            self.recent.append(f"Efficiency sets core temp to {aim:g}")
            self.done("cooler", 60)
        return aim

    def widen(self, core, made, goal, spilling, low=False):
        """Changes one more target a little, in the order that costs the plant least: steam pressure, core temperature, then power."""
        def change(keys, to, wait):
            self.log.write("efficiency_changes_a_target", names=keys, to=to, efficiency=self.efficiency_now, target=goal)
            self.doing = {"steam": "letting the steam pressure rise", "core_temp": f"cooling the core, next {to:g} C", "power": f"raising the power, next {to:g} MW"}[keys[0].partition(".")[0]]
            self.recent.append(f"Efficiency sets {keys[0].partition('.')[0].replace('_', ' ')} to {to:g}")
            self.targets.update(dict.fromkeys(keys, to))
            self.done("efficiency", wait)
        steam = [f"steam.{i + 1}" for i in spilling if f"steam.{i + 1}" not in self.fixed and self.targets[f"steam.{i + 1}"] < STEAM_MOST]
        if steam:
            return change(steam, min(STEAM_MOST, round(min(self.targets[k] for k in steam)) + 1), 60)
        aim = self.target("core_temp")
        if spilling and "core_temp" not in self.fixed and aim > CORE_LEAST and not low:
            if abs(core - aim) < 1.5:  # one degree after the other
                change(["core_temp"], max(CORE_LEAST, round(aim) - 1), 90)
            return
        power = self.targets.get("power")
        if "power" not in self.fixed and power not in (None, "off"):
            now = power if isinstance(power, (int, float)) else made
            if made > now - 15 and now < RANGES["power"][1]:  # it has followed so far
                return change(["power"], min(RANGES["power"][1], round(now + 10)), 90)
        mine = sorted({k.partition(".")[0].replace("_", " ") for k in self.fixed} & {"steam", "core temp", "power", "pumps"})
        self.stuck = "efficiency can't rise further" + (f" with your own targets for {', '.join(mine)}. Set efficiency off and on again to let it change them" if mine else " within its limits")
        self.tell("NO_MORE_EFFICIENCY_within_the_limits", every=900, now=self.efficiency_now, target=goal, yours=sorted(self.fixed))

    @staticmethod
    def full_flow(x):
        """The slowest this loop's core pump can run before the core gets less coolant."""
        return min(100, int(FLOW_MOST * 100 / (x["core_pump_size"] or 1000)) + 2)

    # --- fast forward

    def fast_forward(self):
        return self.target("speed") if self.live and SPEED not in self.free else None

    def change_speed(self, to, wait=False):
        def ask():
            try:
                self.plant.mod(SPEED, SPEEDS[to], 5)
            except Exception as e:
                self.log.write("speed_request_failed", error=f"{type(e).__name__}: {e}")
        self.speed_asked = (to, self.wall())
        if wait or not self.threads:
            ask()
        else:
            threading.Thread(target=ask, daemon=True).start()

    def pace(self, r, core, speed, loops, trouble):
        """Speeds the game up while the plant is steady, and goes back to 1x as soon as something needs it."""
        t, before, self.speed_seen = self.wall(), self.speed_seen, speed
        self.pace_waits = None
        most = self.fast_forward()
        ours = self.speed_asked and self.speed_asked[0] == speed and t - self.speed_asked[1] < 20
        if speed == 1:
            self.sped = False
        elif ours:
            self.sped = True
        if most is None:
            if self.sped and SPEED not in self.free:  # switched off: the rods come out at 1x only
                self.slow_down(speed, "fast forward is off")
            return
        if before is not None and speed != before and not ours and not trouble:
            self.sped = False
            self.let_go(SPEED, f"it went to {speed:g}x, by you or by the game")
            return
        why = trouble or self.unsteady(r, core, loops, speed > 1)
        if (self.need or "").startswith("go to 1x"):  # it does that itself
            why, self.need = why or self.need.partition(". ")[2], None
        if why:
            self.steady_since = None
            self.pace_waits = why[0].lower() + why[1:]
            if speed > 1:
                self.slow_down(speed, self.pace_waits)
            return
        if self.steady_since is None:
            self.steady_since = t
        if speed == most or t - self.steady_since < 20 or t < self.next_speed:
            return
        self.next_speed = t + 60  # if the game refuses it
        self.log.write("FAST_FORWARD", now=speed, to=most)
        self.recent.append(f"Game speed to {most:g}x")
        self.change_speed(most)

    def slow_down(self, speed, why):
        """The guard does it, as it also does when this program is gone."""
        if not self.speed_asked or self.speed_asked[0] != 1:
            self.log.write("BACK_TO_1X", why=why)
            self.recent.append(f"Back to 1x: {why}")
        if speed > 1:
            self.speed_asked = (1, self.wall())
            (self.folder / SLOW).write_text(why)

    def unsteady(self, r, core, loops, fast):
        """What speaks against going fast, or None. Already fast, it takes a little more."""
        aim, rate = self.target("core_temp"), self.trend.rate("core", 30)
        if aim is None or RODS in self.free:
            return "the rods are yours"
        if rate is None or not core - aim < (4 if fast else 2.5) or not fast and core < aim - 1.4:
            return "the core isn't at its target"
        if abs(rate) > (0.05 if fast else 0.015):
            return "the core isn't steady"
        if not fast and self.rod_move and self.now - self.rod_move[0] < (30 if self.band else 60):
            return "the rods just moved"
        if not fast and self.band and self.travel:
            return "the core isn't at its target"
        if not fast and self.band and not 0.4 < (self.band[0] - self.band[1]) / (self.band[2] - self.band[1]) <= 1:
            return "the rods make room first"
        if self.now - self.grid_at < 300:
            return "a turbine just changed"
        goal = self.target("efficiency")
        if goal is not None and not self.there and not self.stuck:
            return "efficiency changes at 1x only"
        if not fast and any(abs(self.target(f"pumps.{i + 1}") - x["core_pump_order"]) >= 0.6 for i, x in loops.items() if self.target(f"pumps.{i + 1}") is not None and x["core_pump_order"] is not None and PUMP.format(i) not in self.free) and not self.at_edge:
            return "the core pumps change at 1x only"
        for i, x in loops.items():
            steam, water = self.trend.rate(f"steam{i}", 30), self.target(f"water.{i + 1}")
            if steam is None or abs(steam) > (0.08 if fast else 0.03):
                return "the steam isn't steady"
            if x["water"] is None or water is not None and abs(x["water"] - water) > (3000 if fast else 1500) or x["water"] < 18000:
                return "the water isn't at its target"
            if x["on_grid"] and (x["rpm"] or 0) < 2990:
                return "a turbine is slow"
        if max((pilot.bank_temperatures(r.get("RESISTOR_BANKS_JSON")) or {"": 0}).values(), default=0) > (BANK_HOT if fast else BANK_WARM):
            return "a resistor bank is hot"
        return None

    def tank(self, r, tank, loops):
        aim, rate = self.target("tank"), self.trend.rate("tank", 45)
        spinning = any((x["rpm"] or 0) > 2900 for x in loops.values())  # this ejector runs on turbine steam
        if aim is None or tank is None or not spinning or not is_true(r.get("CONDENSER_VACUUM_PUMP_ACTIVE")):
            return
        c = self.control(EJECTOR, num(r.get("STEAM_EJECTOR_OPERATIONAL_MOTIVE_VALVE_ORDERED")))
        if not c or rate is None or not self.ready("tank"):
            return
        off = clamp((aim - tank) / 10, -60, 60) - rate * 60  # litres a minute
        if abs(off) > 15 and not (off < 0 and (num(r.get("CONDENSER_PRESSURE")) or 0) > 0.12):  # poor vacuum needs the ejector
            to = clamp(round(c.order) + (1 if off > 0 else -1) * clamp(int(abs(off) / 10), 1, 5), 2, 50)
            if to != round(c.order):
                self.move(c, to, c.order, f"tank {tank:.0f}, changing {rate * 60:+.0f} a minute, target {aim:g}")
            self.done("tank", 60)

    def show(self, r, loops, core, tank, speed):
        if self.wall() - self.said.get("status", -1e9) < 2:
            return
        self.said["status"] = self.wall()
        state = {"plant": r.get("TIME"), "speed": speed, "core": round(core, 1), "rods": min(nuc.banks(r) or [-1]), "tank": tank and round(tank),
                 "mw": round(sum(x["kw"] or 0 for x in loops.values() if x["on_grid"]) / 1000, 1), "demand": r.get("POWER_DEMAND_MW"), "efficiency": self.efficiency_now, "fuel": num(r.get("CORE_FUEL_AVG_TEMPERATURE")), "core_factor": num(r.get("CORE_FACTOR")), "core_edges": self.band and [round(x, 3) for x in self.band[1:]], "core_flow": num(r.get("COOLANT_CORE_FLOW_OUT")),
                 "loops": {i + 1: {k: x[k] and round(x[k], 1) for k in ("steam", "water", "valve", "bypass", "feed", "core_pump_order", "evaporated")} for i, x in loops.items() if x["running"]}}
        if self.wall() - self.said.get("state", -1e9) >= 30:
            self.said["state"] = self.wall()
            self.log.write("state", **state)
        write_json(self.folder / STATUS, {"t": self.wall(), "live": self.live, "targets": self.targets, "changed": self.changed(), "yours": self.free, "need": self.need, "doing": self.doing, "waits": self.pace_waits if self.fast_forward() else None, "recent": list(self.recent), **state})


def plain(name):
    """A control's name in words."""
    if name in (RODS, EJECTOR):
        return "rods" if name == RODS else "ejector"
    if name == SPEED:
        return "game speed"
    kind = "bypass" if "BYPASS" in name else "main valve" if "MSCV" in name else "core pump" if "CORE" in name else "feed pump"
    return f"{kind} {int(next(c for c in name if c.isdigit())) + 1}"


def set_target(name, value):
    """Leaves a target for the running autopilot. Raises ValueError with the reason."""
    name, value = parse_target(name, value)
    if time.time() - (read_json(FOLDER / STATUS).get("t") or 0) > 60:
        raise ValueError("the autopilot isn't running")
    targets = read_json(FOLDER / TARGETS)
    if "." not in name:
        targets = {k: v for k, v in targets.items() if k.partition(".")[0] != name}
    targets[name] = {"value": value, "at": time.time()}
    write_json(FOLDER / TARGETS, targets)
    return name, value


def not_ready(r):
    """Why this plant can't be taken over now. Empty if it can."""
    loops = [loop(r, i) for i in LOOPS]
    core, speed, integrity = (num(r.get(n)) for n in ("CORE_TEMP", "GAME_SIM_SPEED", "CORE_INTEGRITY"))
    out = []
    if not speed:
        out.append("the game is paused")
    if core is None or not 270 <= core <= 355:
        out.append(f"the core is at {core} C; it takes over between 270 and 355")
    if integrity is None or integrity < 90:
        out.append(f"core integrity reads {integrity}")
    if not any(x["on_grid"] for x in loops):
        out.append("no generator is on the grid")
    if not nuc.banks(r) or not nuc.banks(r, nuc.BANKS_ORDERED):
        out.append("the rod banks can't be read")
    for i, x in enumerate(loops):
        if x["on_grid"] and (x["rpm"] or 0) < 2950:
            out.append(f"turbine {i + 1} is at {x['rpm']} rpm with its breaker closed: open the breaker and shut its main steam valve")
        if x["running"] and (x["steam"] or 0) > STEAM_START:
            out.append(f"steam generator {i + 1} is at {x['steam']:.0f} bar: open its bypass until it is under {STEAM_START:.0f}")
        if x["running"] and (x["water"] or 0) < 20000:
            out.append(f"steam generator {i + 1} holds {x['water']} L: raise its feed pump until it has 20000")
    return out


def refuse(why):
    (FOLDER / LAST).write_text(why)
    sys.exit(why)


def run(live):
    FOLDER.mkdir(exist_ok=True)
    log = nuc.Log(FOLDER / f"log-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}.jsonl")
    if live and (FOLDER / TRIP).exists():
        refuse(f"the guard tripped last time: {(FOLDER / TRIP).read_text()}. Look at the plant, delete {FOLDER / TRIP}, then start again")
    for name in (ALIVE, GUARD_ALIVE, WATCHING):
        if time.time() - (written_time(FOLDER / name) or 0) < 15:
            refuse("an autopilot or its guard is running already: autopilot.py stop, then wait 15 seconds")
    plant = Plant(log, live=live)
    try:
        why = not_ready(plant.read())
    except nuc.Down as e:
        refuse(f"the webserver can't be read: {e}")
    if why:
        refuse("not taking over: " + "; ".join(why))
    for name in (STOP, SLOW, OVER, LAST, STATUS, TARGETS):  # targets of an earlier plant don't count
        (FOLDER / name).unlink(missing_ok=True)
    if live:
        (FOLDER / ALIVE).write_text(str(time.time()))
        subprocess.Popen([sys.executable, str(nuc.ROOT / "autoguard.py"), "--live"], creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        for _ in range(30):
            if time.time() - (written_time(FOLDER / GUARD_ALIVE) or 0) < 5:
                break
            time.sleep(0.5)
        else:
            (FOLDER / STOP).touch()
            refuse("the guard didn't start; nothing was sent")
    log.write("autopilot_start", live=live)
    auto = Autopilot(plant, log, FOLDER, live)
    try:
        while auto.tick():
            time.sleep(1)
    except KeyboardInterrupt:
        auto.end("you stopped it")
    (FOLDER / WATCHING).unlink(missing_ok=True)
    if auto.ended == "the guard isn't running":
        sys.exit(1)
    (FOLDER / STOP).touch()  # a clean end: the guard goes too. After a crash it stays
    (FOLDER / ALIVE).unlink(missing_ok=True)


def main(args):
    if args[:1] == ["run"] and set(args[1:]) <= {"--live"}:
        run("--live" in args)
    elif args[:1] == ["set"] and len(args) == 3:
        try:
            name, value = set_target(args[1], args[2])
        except ValueError as e:
            sys.exit(str(e))
        print(f"{name}: {value}")
    elif args == ["targets"]:
        print(json.dumps(read_json(FOLDER / STATUS), indent=1))
    elif args == ["stop"]:
        FOLDER.mkdir(exist_ok=True)
        (FOLDER / STOP).touch()
        print("stopping; the plant keeps its last settings")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
