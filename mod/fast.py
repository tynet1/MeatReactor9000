"""Fast cold start of loop 3: aims at first power within 10 real minutes of a new game.

    py -3.12 fast.py           shows whether it would run here; sends nothing
    py -3.12 fast.py --live    waits at the main menu until a new game runs, then starts the plant
    py -3.12 fast.py --live --benchmark-save savegame_026_00010.xml
                               starts the named cold save at 1x and verifies a five-minute hold

fastguard.py --live must already be running. Both keep their files in the folder fast-run. A file called stop there ends this script.
It runs only in a supported cold Sandbox plant with loop 3 alone complete. It never saves or loads.
Only the tablet, and through it the webserver, is touched before that check. If the game closes or restarts, both scripts end and send nothing.

The core heats by a simple rule, measured on 12/23 with three fuel blocks and the core pump at 50:
    C per second = GAIN * power factor - LOSS * core temperature,  power factor = 0.44 + 3.32 * (96 - rods)
So the rods are placed for the heating rate that is wanted, and what the core really does corrects the rule.
Rods move out at 1x only, 0.2 at a time at most, and never past 93.2.
"""
import argparse, collections, json, pathlib, re, subprocess, sys, threading, time, urllib.request
import drive, guard, nuc, web_start
from nuc import is_true, num

FOLDER = nuc.ROOT / "fast-run"
DRIVER_ALIVE = "driver-alive"
CHECKED = "new-game-checked"  # written after the check; until then the guard does nothing at all
SPEED = "PLAYER/speed"
SPEEDS = {1: "NORMAL", 2: "FAST", 4: "FASTEST"}
nuc.NAMES += [n for n in ("RESISTOR_BANKS_JSON", "RES_EFFECTIVELY_DERIVED_ENERGY_MW", "RES_ABSORPTION_CAPACITY_MW", "TIME_DAY", "GAME_DIFFICULTY", "INSTALLED_LOOPS_JSON") if n not in nuc.NAMES]
BAYS = (1, 2, 3)
GAIN, LOSS = 0.506, 0.0061
HOLD, FASTEST_RISE, FURTHEST_OUT = 312.0, 3.0, 93.2
MAX_MW = 50.0  # into the resistor bank, before the breaker closes


def power_factor(rods):
    return max(0.0, 0.44 + 3.32 * (96 - rods))


def rods_for(rate, temp, error=0.0):
    """The rod position at which the core should heat at this rate. error: how much faster than the rule it heats."""
    return 96 - ((rate + LOSS * temp - error) / GAIN - 0.44) / 3.32


def not_new(r):
    """Why this is not a new game of the kind this was built for. Empty if it is."""
    out = [f"{n} is {r.get(n)!r}" for n, ok in (
        ("GAME_DIFFICULTY", lambda v: v == 0), ("TIME_DAY", lambda v: v == 0), ("TIME_STAMP", lambda v: v < 600), ("CORE_TEMP", lambda v: v < 40),
        ("RODS_POS_ACTUAL", lambda v: v >= 99.9), ("STEAM_TURBINE_2_RPM", lambda v: v < 5), ("CORE_INTEGRITY", lambda v: v == 100),
        ("COOLANT_SEC_2_PRESSURE", lambda v: v < 2), *((f"CORE_BAY_{i}_STATE", lambda v: v == 2) for i in BAYS),
        *((f"CORE_BAY_{i}_STATE", lambda v: v != 1) for i in range(4, 10))) if num(r.get(n)) is None or not ok(num(r.get(n)))]
    out += [f"GENERATOR_{i}_BREAKER is closed or unreadable" for i in range(3) if not is_true(r.get(f"GENERATOR_{i}_BREAKER"))]
    return out + [x for x in drive.other_plant(r) if "loops" in x]


class Governor(drive.Governor):
    cap = 12.0

    def valve(self, now, rpm, target):
        return min(self.cap, super().valve(now, rpm, target))


drive.Governor = Governor  # drive.py makes a new one if the breaker opens again


class FastDriver(drive.Driver):
    hold, fastest_rise, braking = HOLD, FASTEST_RISE, 22  # C, C per second, and how early it slows down before hold (C per C a second)
    furthest_out, max_mw, too_hot, step_out = FURTHEST_OUT, MAX_MW, 325, 0.2

    def __init__(self, plant, log, folder, mod_call=drive.ModCall, wall=time.time, began=None, web=None, same=lambda: True, clock=None):
        super().__init__(plant, log, folder, mod_call, wall)
        self.clock = clock if clock is not None else wall
        self.began, self.web, self.same = began if began is not None else self.clock(), web, same
        self.speed_call, self.next_speed, self.want_speed = None, 0.0, 1
        self.was_fast, self.slow_only, self.fast_tries = False, False, 0
        self.seen = collections.deque()  # plant time, core temperature, rods
        self.error, self.ended, self.stamp = 0.0, None, None
        self.down_since, self.web_thread, self.marks = None, None, {}
        self.start_at = 96.0
        self.pressurizer = collections.deque(maxlen=4)

    # --- helpers

    def period(self):
        """Real seconds between two looks at the plant."""
        return 1.0

    def wanted_rate(self, temp):
        return drive.clamp((self.hold - temp) / self.braking, -1.5, self.fastest_rise)

    def mark(self, name, **data):
        if name not in self.marks:
            self.marks[name] = round(self.clock() - self.began, 1)
            self.log.write(name, real_seconds=self.marks[name], plant=self.r.get("TIME"), **data)

    def end(self, why):
        if not self.ended:
            self.ended = why
            self.log.write("ENDED", why=why, real_seconds=round(self.clock() - self.began), temp=self.v("CORE_TEMP"), rods=self.r.get("RODS_POS_ACTUAL"))

    def busy(self):
        return bool(super().busy() or self.speed_call)

    def tick(self, dt):
        if self.ended:
            return
        (self.folder / DRIVER_ALIVE).write_text(str(self.wall()))
        if self.down_since is not None and not self.same():  # before anything is sent again
            self.end("THE_GAME_CLOSED_OR_RESTARTED: nothing more is sent")
            return
        self.r = {}
        super().tick(dt)
        if (self.folder / "stop").exists():
            self.end("stop file")
        elif not self.r:
            self.webserver_down()
        else:
            self.down_since = None

    def webserver_down(self):
        self.down_since = self.down_since or self.wall()
        if self.wall() - self.down_since > 8 and self.web and not (self.web_thread and self.web_thread.is_alive()):
            self.log.write("WEBSERVER_DOWN_starting_it_again")
            self.down_since = self.wall() + 20  # its own time to work
            self.web_thread = threading.Thread(target=self.web, daemon=True)
            self.web_thread.start()

    def other_game(self):
        """Another save loaded in the middle of a run: nothing may be sent to it."""
        new, old = self.v("TIME_STAMP"), self.stamp
        if new is None:
            return False
        self.stamp = new
        return old is not None and (new < old - 1 or new > old + 30)

    # --- the parts, each called once a second by tick()

    def do_request(self):  # the first part
        if self.other_game():
            self.end("ANOTHER_GAME_LOADED: nothing more is sent")
        if self.ended:
            return
        self.do_speed()
        if self.request_call or self.want_speed == self.v("GAME_SIM_SPEED") and not self.speed_call:  # a speed change goes before the next step
            super().do_request()

    def do_speed(self):
        speed = self.v("GAME_SIM_SPEED")
        if self.speed_call:
            if self.speed_call.result is None:
                return
            self.speed_call, self.next_speed = None, self.wall() + 1.5  # until the next reading shows it
        if self.want_speed > 1 and speed == self.want_speed:
            self.was_fast, self.fast_tries = True, 0
        elif self.want_speed > 1 and self.was_fast and speed == 1:
            self.log.write("SPEED_SET_TO_1_BY_THE_PLAYER_staying_there")
            self.slow_only = True
        self.want_speed = self.choose_speed(speed)
        if self.want_speed == 1:
            self.was_fast = False
        if speed != self.want_speed and self.wall() >= self.next_speed and not self.busy():
            self.log.write("speed", now=speed, to=self.want_speed, rods_step=self.rods)
            if self.want_speed > 1:
                self.fast_tries += 1
                if self.fast_tries > 3:
                    self.log.write("GAME_DOES_NOT_SPEED_UP_staying_at_1x")
                    self.slow_only = True
                    return
            self.speed_call = self.mod_call(self.plant, SPEED, SPEEDS[self.want_speed])

    def choose_speed(self, speed):
        """4x for the cold pressurizer, 2x while the hot core holds itself, otherwise 1x."""
        if self.slow_only or (self.folder / guard.TRIP).exists():
            return 1
        ptemp, pump, temp = self.v("PRESSURIZER_TEMPERATURE"), self.v("COOLANT_CORE_CIRCULATION_PUMP_2_SPEED"), self.v("CORE_TEMP")
        if self.rods == "fuel" and not any(self.v(f"CORE_BAY_{i}_STATE") == 1 for i in BAYS) and not any("FUEL" in n for n in self.sent):
            if None in (ptemp, pump) or self.switches or not (self.requested or self.now > 90):
                return 1
            self.pressurizer.append((self.wall(), ptemp, pump))
            a, b = self.pressurizer[0], self.pressurizer[-1]
            per = [(b[i] - a[i]) / (b[0] - a[0]) if b[0] > a[0] else 0 for i in (1, 2)]
            ready = [b[1] + 3 * per[0] >= 338, b[2] + 3 * per[1] >= 49.5]
            return 1 if all(ready) else 4
        if self.rods != "heat" or None in (temp, self.v("CORE_STATE_CRITICALITY")) or self.online is not None:
            return 1
        rpm, water, crit = self.v("STEAM_TURBINE_2_RPM") or 0, self.v("COOLANT_SEC_2_LIQUID_VOLUME") or 0, self.v("CORE_STATE_CRITICALITY")
        rate = self.rate()
        slack = 1 if self.want_speed > 1 else 0  # leaves later than it enters
        calm = (304 - 4 * slack <= temp <= 319 + 4 * slack and -0.3 - 0.1 * slack <= crit <= 0.05 + 0.05 * slack and rate is not None and abs(rate) < 0.2 + 0.1 * slack
                and water > 32500 and rpm < 2250 and (self.v("GENERATOR_2_KW") or 0) < 1000 * (self.max_mw + 5))
        return 2 if calm else 1

    def rate(self):
        """Core C per plant second over the last few seconds, and what the rule says for the same time, or None."""
        a, b = (self.seen[0], self.seen[-1]) if self.seen else (None, None)
        return (b[1] - a[1]) / (b[0] - a[0]) if a and b[0] - a[0] >= 3 else None

    def do_rods(self):
        if self.ended:
            return
        temp, rods = self.v("CORE_TEMP"), self.v("RODS_POS_ACTUAL")
        if None not in (temp, rods):
            self.seen.append((self.now, temp, rods))
            while self.now - self.seen[0][0] > 6:
                self.seen.popleft()
        if (self.folder / guard.TRIP).exists():
            if rods is not None and rods >= 99.8:
                self.end("GUARD_TRIPPED: " + (self.folder / guard.TRIP).read_text())
            return
        try:
            alive = self.wall() - float((self.folder / guard.ALIVE).read_text())
        except (OSError, ValueError):
            alive = 1e9
        if alive > 10:
            self.tell("GUARD_NOT_RUNNING")
            if rods is not None and rods >= 99.8:
                self.end("GUARD_NOT_RUNNING: rods are in")
            else:
                self.set_rods(100)
            return
        if not self.banks_ready():
            self.tell("waiting_for_all_rod_banks", key_on=self.key_on)
            self.rods_since = self.now
            return
        waited, one = self.now - self.rods_since, self.v("GAME_SIM_SPEED") == 1
        if self.rods == "test":  # there is no fuel in the core yet, so this needs no pump
            actual = self.furthest(98)
            if one and self.set_rods(98) and actual is not None and abs(actual - 98) <= 0.2:
                (self.folder / guard.TEST).write_text("practice")
                self.go_rods("test-in")
            elif waited > 60:
                self.end("the rods do not reach 98")
        elif self.rods == "test-in":
            actual = self.furthest(100)
            if not (self.folder / guard.TEST).exists() and actual is not None and actual >= 99.8:
                self.log.write("guard_test_passed", seconds=round(waited, 1))
                self.go_rods("fuel")
            elif waited > 60:
                self.end("the guard did not put the rods in at the practice")
        elif self.rods == "fuel":
            self.load_fuel(one)
        elif self.rods == "96":
            actual = self.furthest(self.start_at)
            there = one and self.set_rods(self.start_at) and actual is not None and abs(actual - self.start_at) < 0.1
            if there and self.v("CORE_STATE") == 1:
                self.mark("core_started", at=self.start_at)
                self.target = self.start_at
                self.seen.clear()
                self.go_rods("heat")
            elif waited > 25 and self.start_at > 95:
                self.start_at -= 0.5
                self.rods_since = self.now
            elif waited > 60:
                self.set_rods(100)
                self.end("the core did not start at 95")
        elif self.rods == "heat" and temp is not None and rods is not None:
            self.heat(temp, rods)

    def load_fuel(self, one):
        least = guard.rods(self.r)
        states = {i: self.v(f"CORE_BAY_{i}_STATE") for i in BAYS}
        left = [i for i in BAYS if states[i] != 1]
        if not left:
            self.mark("fuel_in")
            self.go_rods("96")
            return
        if least is None or least < 99.8:
            self.set_rods(100)
            return
        pump, press, ptemp = self.v("COOLANT_CORE_CIRCULATION_PUMP_2_SPEED"), self.v("PRESSURIZER_PRESSURE"), self.v("PRESSURIZER_TEMPERATURE")
        sent = any("FUEL" in n for n in self.sent)
        if not sent and not (one and None not in (pump, press, ptemp) and pump >= 49 and 150 <= press <= 175 and 335 <= ptemp <= 365):
            self.tell("waiting_for_pressurizer", pump=pump, pressure=press, temperature=ptemp)
            return
        self.mark("pressurizer_ready", temperature=ptemp, pressure=press)
        for i in left:
            name = f"CORE_BAY_{i}_FUEL_LOADING"
            if name in self.sent and self.sent[name][2] >= 3 and self.now - self.sent[name][1] > 14:
                self.end(f"FUEL_BAY_{i}_DOES_NOT_LOAD: rods stay in")
                return
            self.order(name, "LOAD", False, every=15)

    def learn(self, rate):
        """Corrects the rule by what the core really does."""
        if rate is not None:
            n = len(self.seen)
            rule = GAIN * power_factor(sum(s[2] for s in self.seen) / n) - LOSS * sum(s[1] for s in self.seen) / n
            self.error += 0.08 * (drive.clamp(rate - rule, -0.8, 2.0) - self.error)

    def heat(self, temp, rods):
        rate, speed = self.rate(), self.v("GAME_SIM_SPEED")
        ordered = min(nuc.banks(self.r, nuc.BANKS_ORDERED) or [self.target])
        self.learn(rate)
        if speed > 1:  # no steps out; in, if this was not our doing or it gets hot
            if speed != self.want_speed and temp < self.hold - 6 or temp > self.too_hot:
                self.tell("RODS_IN_WHILE_FAST", speed=speed, temp=temp)
                self.target = min(97.0, max(self.target, round(rods_for(0, temp) + 0.3, 1)))
            self.set_rods(self.target)
            return
        want = self.wanted_rate(temp)
        pos = drive.clamp(rods_for(want, temp, self.error), self.furthest_out, 98.0)
        if rate is not None and rate > want + 1:
            pos = min(98.0, max(pos, ordered + 0.5))
        if pos > self.target + 0.08:
            self.target = round(pos, 1)
        elif pos < self.target - 0.08 and abs(rods - self.target) < 0.25:  # the last step out has arrived
            self.target = round(max(pos, self.target - self.step_out), 1)
        self.set_rods(self.target)
        if self.now - self.told.get("heating", -1e9) >= 10:
            self.told["heating"] = self.now
            self.log.write("heating", temp=round(temp, 1), rate=rate and round(rate, 2), want=round(want, 2), rods=self.target, error=round(self.error, 2),
                           reactivity=self.v("CORE_STATE_CRITICALITY"), steam=self.v("COOLANT_SEC_2_PRESSURE"), water=self.v("COOLANT_SEC_2_LIQUID_VOLUME"))

    def do_feedwater(self):
        if not self.ended:
            super().do_feedwater()

    def do_switches(self):
        if not self.ended:
            super().do_switches()

    def do_core_pump(self):
        if not self.ended:
            super().do_core_pump()

    def do_setup(self):
        if not self.ended:
            super().do_setup()

    def do_vacuum(self):
        if not self.ended:
            super().do_vacuum()
            if self.vacuum == "good":
                self.mark("vacuum_good")

    def do_turbine(self):
        if self.ended or (self.folder / guard.TRIP).exists():
            return
        rpm, kw, now = (self.v(n) for n in ("STEAM_TURBINE_2_RPM", "GENERATOR_2_KW", "MSCV_2_OPENING_ACTUAL"))
        if None in (rpm, kw, now):
            return
        if rpm > 0:
            self.mark("TURBINE_TURNS", steam=self.v("COOLANT_SEC_2_PRESSURE"), water=self.v("COOLANT_SEC_2_LIQUID_VOLUME"))
        if kw >= 1000:
            self.mark("FIRST_MEGAWATT", rpm=rpm)
        limit = drive.clamp(now * self.max_mw * 1000 / kw, 4, 20) if kw > self.max_mw * 1000 * 0.9 else 20.0
        if self.online is not None or self.governing or rpm >= 2500:
            self.governor.cap = min(12.0, limit)
            super().do_turbine()
        elif self.vacuum in ("pump", "good"):
            want = min(limit, 10.0 if rpm >= 2100 else 20.0)
            last = self.sent.get("MSCV_2_OPENING_ORDERED")
            if last and rpm > 1000:
                want = min(want, float(last[0]))  # only further shut on the way up
            self.order("MSCV_2_OPENING_ORDERED", round(want), self.near("MSCV_2_OPENING_ACTUAL", round(want)), every=15)

    def do_breaker(self):
        if self.ended or (self.folder / guard.TRIP).exists():
            return
        super().do_breaker()
        if self.governing and 3040 <= (self.v("STEAM_TURBINE_2_RPM") or 0) <= 3075:
            self.mark("turbine_at_speed")
        if self.online is not None:
            self.mark("BREAKER_CLOSED", mw=(self.v("GENERATOR_2_KW") or 0) / 1000)


class ColdStartBenchmark(FastDriver):
    hold_seconds = 300
    time_limit = 45 * 60

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.hold_started = None
        self.stamp_changed = self.clock()
        self.last_sample = None

    def tick(self, dt):
        if self.clock() - self.began >= self.time_limit:
            self.end("benchmark exceeded 45 minutes")
            return
        super().tick(dt)
        if not self.ended and self.v("GAME_SIM_SPEED") != 1:
            self.end("benchmark requires uninterrupted 1x speed")

    def webserver_down(self):
        self.end("benchmark lost game telemetry")

    def do_request(self):
        if not self.same():
            self.end("benchmark game closed or another save loaded")
        elif self.v("GAME_SIM_SPEED") != 1:
            self.end("benchmark requires uninterrupted 1x speed")
        elif self.v("CORE_INTEGRITY") != 100:
            self.end("benchmark requires 100% core integrity")
        elif self.v("TIME_STAMP") is None:
            self.end("benchmark game clock is unreadable")
        else:
            if self.v("TIME_STAMP") != self.stamp:
                self.stamp_changed = self.clock()
            if self.clock() - self.stamp_changed > 30:
                self.end("benchmark game clock stopped advancing")
        if not self.ended:
            super().do_request()

    def choose_speed(self, speed):
        return 1

    def do_breaker(self):
        super().do_breaker()
        if self.ended or "BREAKER_CLOSED" not in self.marks:
            return
        if self.online is None or str(self.r.get("GENERATOR_2_BREAKER")).strip().lower() not in ("false", "0", "0.0"):
            self.end("benchmark lost the grid connection")
            return
        alarms = self.r.get("ALARMS_ACTIVE")
        kw = self.v("GENERATOR_2_KW")
        if not isinstance(alarms, str) or kw is None:
            self.end("benchmark hold telemetry is incomplete")
            return
        now = self.clock()
        if self.last_sample is not None and now - self.last_sample > 5:
            self.hold_started = None
        self.last_sample = now
        if alarms.strip() or kw < 1000:
            self.hold_started = None
            return
        if self.hold_started is None:
            self.hold_started = now
        if now - self.hold_started >= self.hold_seconds and not self.busy() and not (self.folder / guard.TRIP).exists():
            self.mark("BENCHMARK_PASSED", first_mw_seconds=self.marks.get("FIRST_MEGAWATT"),
                      grid_seconds=self.marks["BREAKER_CLOSED"], hold_seconds=self.hold_seconds)
            self.end("benchmark complete")


def ask(text):
    """One read-only LIST over HTTP, without a line in the log. The token is never shown."""
    config = (nuc.MOD_DIR.parent / "config" / "local.controlswitch.cfg").read_text(encoding="utf-8-sig")
    token = re.search(r"^Token = (\S+)", config, re.M).group(1)
    request = urllib.request.Request("http://127.0.0.1:8787/request", data=text.encode(), headers={"X-Token": token})
    with urllib.request.urlopen(request, timeout=10) as r:
        return json.loads(r.read().decode())


def player():
    """Whether somebody stands in a plant. None if the mod does not answer."""
    try:
        return ask("LIST player").get("outcome") == "success"
    except (OSError, ValueError):
        return None


GAME_LOG = pathlib.Path.home() / "AppData/LocalLow/Aerilian/Nucleares/Player.log"
GAME_STARTED = "[NUEVA PARTIDA] Iniciando"


def game_id():
    """Which run of the game this is: its process, and how many plants it has started. It changes when the game crashes or another plant is loaded."""
    try:
        tasks = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Nucleares.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=10).stdout
        starts = GAME_LOG.read_text(encoding="utf-8", errors="replace").count(GAME_STARTED)
    except (OSError, subprocess.SubprocessError):
        return None
    return re.findall(r'^"Nucleares\.exe","(\d+)"', tasks, re.M), starts


def from_save(text):
    """Whether the plant that was started last came from a save, by the game's own log. None while that is not clear yet."""
    start = text.rfind(GAME_STARTED)  # written for a new game and for a save alike
    if start < 0:
        return None
    if "Iniciando la carga de estadisticas" in text[start:]:
        return True
    return False if "Finalizada la carga de m" in text[start:] else None


def loaded_save(text):
    """The save file named by the most recent game load event."""
    if from_save(text) is not True:
        return None
    start = text.rfind(GAME_STARTED)
    match = re.search(r"Iniciando la carga de estadisticas:[ \t]*(\S+\.xml)[ \t]*$", text[start:], re.M)
    return match.group(1) if match else None


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--benchmark-save", metavar="FILENAME", help="exact XML filename shown in the game's load log")
    args = parser.parse_args()
    live, benchmark = args.live, args.benchmark_save
    if benchmark is not None and not re.fullmatch(r"[\w.-]+\.xml", benchmark):
        parser.error("--benchmark-save takes a save filename ending in .xml")
    FOLDER.mkdir(exist_ok=True)
    log = nuc.Log(FOLDER / f"fast-log-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}.jsonl")
    plant = nuc.Plant(log, live=live)
    if not live:
        print("a plant is loaded:", player())
        try:
            print("not a new game:", not_new(plant.read()) or "it is one")
        except nuc.Down as e:
            print("webserver:", e)
        return
    if player() is not False:
        sys.exit("Arm it at the main menu: a plant is loaded already, or the mod does not answer")
    menu_game = game_id() if benchmark else None
    if benchmark and (not menu_game or not menu_game[0]):
        sys.exit("benchmark cannot identify the running game at the menu")
    for name in ("stop", guard.TEST, drive.CLOSE_FILE, CHECKED, DRIVER_ALIVE):
        (FOLDER / name).unlink(missing_ok=True)
    if (FOLDER / guard.TRIP).exists():
        sys.exit("the guard has tripped: look at it, then start both again")
    if benchmark:
        log.write("BENCHMARK_ARMED", save=benchmark, speed=1, hold_seconds=ColdStartBenchmark.hold_seconds)
    else:
        log.write("ARMED_waiting_for_a_new_game")
    there, first, told = 0, 0.0, False
    first_monotonic = 0.0
    while True:
        if (FOLDER / "stop").exists():
            sys.exit("stop file")
        time.sleep(0.7)
        if not player():
            there, told = 0, False
            continue
        there += 1
        if there == 1:
            first = time.time()
            first_monotonic = time.monotonic()
        if there < 2 or told:
            continue
        text = GAME_LOG.read_text(encoding="utf-8", errors="replace")
        saved = from_save(text)
        if benchmark:
            candidate = game_id()
            actual = loaded_save(text)
            current_load = candidate and candidate[0] == menu_game[0] and candidate[1] == text.count(GAME_STARTED) and candidate[1] > menu_game[1]
            if current_load and actual == benchmark:
                break
            if (current_load and saved is not None) or time.time() - first > 30:
                log.write("BENCHMARK_REFUSED", why="the requested save was not loaded", expected=benchmark, actual=actual)
                sys.exit(1)
            continue
        if saved is None and GAME_STARTED in text and time.time() - first > 8:
            saved = False  # a save is named in the log within a second, before the player appears
        if saved is False:
            break
        if saved or time.time() - first > 30:
            told = True
            log.write("NOT_TOUCHED_waiting_for_the_menu", why="a save was loaded" if saved else "the game's log does not say whether this is a new game")
    began, game = first, candidate if benchmark else game_id()
    log.write("game_running")
    if benchmark and game != game_id():
        sys.exit("benchmark save changed before startup")
    if not web_start.main(plant, log):
        sys.exit("the webserver did not start")
    r = plant.read(nuc.NAMES + ["GAME_VERSION"]) if benchmark else plant.read()
    if not game or not game[0] or game != game_id():
        log.write("NOT_THE_SAME_GAME_nothing_sent")
        sys.exit(1)
    why = not_new(r)
    if benchmark:
        if num(r.get("GAME_SIM_SPEED")) != 1:
            why.append("benchmark requires 1x speed")
        if not str(r.get("GAME_VERSION") or "").strip():
            why.append("game version is unreadable")
        try:
            guard_age = time.time() - float((FOLDER / guard.ALIVE).read_text())
        except (OSError, ValueError):
            guard_age = float("inf")
        if not 0 <= guard_age < 5 or (FOLDER / "guard-stop").exists():
            why.append("start fastguard.py --live before arming the benchmark")
    if why:
        log.write("BENCHMARK_REFUSED" if benchmark else "NOT_A_NEW_GAME_nothing_sent", why=why)
        sys.exit(1)
    if benchmark:
        log.write("BENCHMARK_START", save=benchmark, game_version=r["GAME_VERSION"], plant=r.get("TIME"),
                  real_seconds=round(time.monotonic() - first_monotonic, 1))
    else:
        log.write("new_game", plant=r.get("TIME"), real_seconds=round(time.time() - began, 1))
    (FOLDER / DRIVER_ALIVE).write_text(str(time.time()))
    (FOLDER / CHECKED).write_text(json.dumps(game))  # fastguard.py compares it too
    same = lambda: game_id() == game
    if benchmark:
        driver = ColdStartBenchmark(plant, log, FOLDER, began=first_monotonic, clock=time.monotonic, same=same)
    else:
        driver = FastDriver(plant, log, FOLDER, began=began, web=lambda: web_start.main(plant, log), same=same)
    last = time.monotonic()
    try:
        while not driver.ended:
            time.sleep(max(0.1, 1 - (time.monotonic() - last)))
            t = time.monotonic()
            driver.tick(min(t - last, 5))
            last = t
    except KeyboardInterrupt:
        if not benchmark:
            raise
        driver.end("benchmark interrupted")
    if benchmark and "BENCHMARK_PASSED" in driver.marks:
        (FOLDER / "guard-stop").touch()
        return
    sys.exit(1)


if __name__ == "__main__":
    main()
