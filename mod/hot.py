"""Hot and fast cold start of loop 3: fast.py with thinner margins. It is made to beat 5:31 to first power and 9:42 to the grid.

    py -3.12 hot.py                   shows whether it would run here; sends nothing
    py -3.12 hot.py --live            waits for a new game, starts the plant, and hands it to the autopilot

The panel in the game (F7) runs the second one too. It opens its own guard in a second window, with wider limits than fastguard.py.
It takes the same plant as fast.py: a new Sandbox game with loop 3 alone complete and fuel in three bays. Anything else is refused.
It never saves or loads. A run that goes wrong can damage the plant.

Files in the folder hot-run, for the panel: status.json (what it does now), last (how it ended), guard-tripped (why the guard shut the plant down).
A file called stop there ends the run: rods in, and guarded until the core has cooled.

What is different from fast.py:
- The fuel goes in while the panels are still being switched on, and the core starts before the pressurizer is at full pressure.
- The core heats at up to 5 C a second instead of 3, and soaks at 335 C instead of 312, because the steam generator follows the difference.
- Vacuum is made at once from what is in the retention tank, and the steam valves stay shut, so the first steam builds pressure.
- 4x also while the hot core soaks and while the turbine spins up; 2x close to its speed. Still 1x for rods out and for the breaker.
None of these had been tried in the game when this was written. Where the game may refuse one, the old way follows by itself.
"""
import collections, json, subprocess, sys, time
import autopilot, drive, fast, fastguard, guard, nuc, web_start
from nuc import is_true

FOLDER = nuc.ROOT / "hot-run"
SOAK, SPIN, RUN = 335.0, 320.0, 312.0  # core temperature: making steam, turning the turbine, on the grid
START_AT = 250.0  # pressurizer temperature at which the core may start; the core then stays below it, or it would boil
CORE_PUMP_SPEED = 100
FULL_PRESSURE = 335.0
STOP, STATUS, LAST, GUARD_STOP = "stop", "status.json", "last", "guard-stop"
ASKED = "you stopped the startup"
COOL = 150.0  # below this the guard may go


class HotDriver(fast.FastDriver):
    hold, fastest_rise, braking = SOAK, 5.0, 9
    furthest_out, max_mw, too_hot, step_out = 92.0, 56.0, 350, 0.4

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.next_request = 1e9  # the city is asked once the switches are done, see do_request
        self.pump_since, self.old_way = None, False
        self.load_since, self.full_since = None, None
        self.more_presses = 0
        self.steams = collections.deque()

    def period(self):
        return 0.5 if (self.v("GAME_SIM_SPEED") or 1) > 1 or self.rods == "heat" and self.online is None and not self.governing else 1.0

    def tick(self, dt):
        if (self.folder / STOP).exists() and not self.ended:  # the guard does the rest, as after a trip
            (self.folder / STOP).unlink(missing_ok=True)
            if not (self.folder / guard.TRIP).exists():
                (self.folder / guard.TRIP).write_text(ASKED)
        super().tick(dt)

    def do_rods(self):
        if (self.folder / guard.TRIP).exists() and not self.ended and (guard.rods(self.r) or 0) < 99.8:  # the guard does it too
            self.order("RODS_ALL_POS_ORDERED", 100, False, every=3, steady=True)
        super().do_rods()

    def calm(self):
        """Whether the plant has been on the grid long enough, and is level enough, for the autopilot to take it."""
        temp, crit, rate, steam = self.v("CORE_TEMP"), self.v("CORE_STATE_CRITICALITY"), self.rate(), self.v("COOLANT_SEC_2_PRESSURE")
        if self.online is None or self.ended or self.busy() or None in (temp, crit, rate, steam) or self.v("GAME_SIM_SPEED") != 1:
            self.steams.clear()
            return False
        self.steams.append((self.now, steam))
        while self.now - self.steams[0][0] > 20:
            self.steams.popleft()
        level = self.now - self.steams[0][0] > 15 and abs(steam - self.steams[0][1]) < 1.5 and 50 <= steam <= 85
        return level and self.now - self.online > 60 and abs(temp - RUN) < 6 and abs(rate) < 0.05 and abs(crit) < 0.15

    def cool(self):
        """After the run: only the water is looked after, so that the steam generator can take the heat away. Returns the core temperature."""
        (self.folder / fast.DRIVER_ALIVE).write_text(str(self.wall()))
        try:
            self.r = self.plant.read()
            if self.v("GAME_SIM_SPEED"):
                self.now += 1
                drive.Driver.do_feedwater(self)
        except nuc.Down:
            return None
        return self.v("CORE_TEMP")

    def do_request(self):
        if self.next_request == 1e9 and (not self.switches or self.now > 90):
            self.next_request = self.now
        waiting = self.request_call
        super().do_request()
        if waiting and not self.request_call:  # a tablet page needs its moment in real time
            self.next_request = max(self.next_request, self.now + 2 * (self.v("GAME_SIM_SPEED") or 1))

    # --- game speed

    def settles_at(self, rods):
        """The core temperature at which it would stop rising with the rods left here, by the rule and what the core really did."""
        return (fast.GAIN * fast.power_factor(rods) + self.error) / fast.LOSS

    def choose_speed(self, speed):
        if self.slow_only or self.online is not None or (self.folder / guard.TRIP).exists():
            return 1
        if self.rods == "fuel":
            if self.switches and self.switches[0][0] == drive.EXTERNAL and self.supply_since > 0:
                return 4  # the light of the external power is not green yet: it took a minute once, with nothing else to do
            if self.switches or self.load_since is None:
                return 1
            tried = self.fuel_is_in() or self.now - self.load_since > 12
            return 4 if tried and not self.may_start(ahead=3) else 1
        temp, rods, crit = self.v("CORE_TEMP"), self.v("RODS_POS_ACTUAL"), self.v("CORE_STATE_CRITICALITY")
        if self.rods != "heat" or None in (temp, rods, crit):
            return 1
        fast_now = self.want_speed > 1  # leaves later than it enters
        low, high = (25, 12) if fast_now else (15, 8)
        if self.hold - low > temp or temp > self.hold + high + (SOAK - SPIN if self.hold < SOAK else 0):
            return 1
        if self.settles_at(rods) > SOAK + (80 if fast_now else 60) or crit > (0.8 if fast_now else 0.5) or (self.v("COOLANT_SEC_2_LIQUID_VOLUME") or 0) < 28000:
            return 1
        rpm = self.v("STEAM_TURBINE_2_RPM") or 0
        if (self.v("GENERATOR_2_KW") or 0) > 1000 * (self.max_mw + 6):
            return 1
        if rpm < 2750:
            return 4
        if rpm < 2950:
            return 2
        return 2 if 3040 <= rpm <= 3075 and self.long_wait() else 1

    def long_wait(self):
        """The turbine is ready, but the city's time is more than four plant minutes away."""
        try:
            return float((self.folder / drive.CLOSE_FILE).read_text()) - self.v("TIME_STAMP") > 4
        except (OSError, ValueError, TypeError):
            return False

    # --- fuel and rods

    def fuel_is_in(self):
        return all(self.v(f"CORE_BAY_{i}_STATE") == 1 for i in fast.BAYS)

    def may_start(self, ahead=0.0):
        """Whether pressurizer and core pump are far enough to start the core. ahead: real seconds from now, at the present pace."""
        ptemp, pump = self.v("PRESSURIZER_TEMPERATURE"), self.v("COOLANT_CORE_CIRCULATION_PUMP_2_SPEED")
        if None in (ptemp, pump):
            return False
        self.pressurizer.append((self.wall(), ptemp, pump))
        a, b = self.pressurizer[0], self.pressurizer[-1]
        per = [(b[i] - a[i]) / (b[0] - a[0]) if b[0] > a[0] else 0 for i in (1, 2)]
        least = START_AT if self.fuel_is_in() else FULL_PRESSURE + 3
        return ptemp + ahead * per[0] >= least and pump + ahead * per[1] >= 47

    def load_fuel(self, one):
        """As soon as the fuel panel has power, with the rods in. If the game wants pressure first, it is tried again then."""
        least = guard.rods(self.r)
        if least is None or least < 99.8:
            self.set_rods(100)
            return
        if self.fuel_is_in():
            self.mark("fuel_in", pressurizer=self.v("PRESSURIZER_TEMPERATURE"))
            if one and self.may_start():
                self.mark("pressurizer_ready", temperature=self.v("PRESSURIZER_TEMPERATURE"), pressure=self.v("PRESSURIZER_PRESSURE"))
                self.go_rods("96")
            return
        if not self.powered or str(self.r.get("CORE_OPERATION_MODE")).upper() not in ("1", "1.0", "NOMINAL"):
            return
        if self.load_since is None:
            if not one:  # still slowing down after the wait for external power
                return
            self.load_since = self.now
        ptemp, press = self.v("PRESSURIZER_TEMPERATURE"), self.v("PRESSURIZER_PRESSURE")
        full = None not in (ptemp, press) and ptemp >= FULL_PRESSURE and press >= 150
        if not full and self.now - self.load_since > 12:
            self.tell("FUEL_WAITS_FOR_PRESSURE", temperature=ptemp, pressure=press)
            return
        if full and self.full_since is None:
            self.full_since = self.now
            for i in fast.BAYS:
                self.sent.pop(f"CORE_BAY_{i}_FUEL_LOADING", None)
        for i in fast.BAYS:
            name = f"CORE_BAY_{i}_FUEL_LOADING"
            if self.v(f"CORE_BAY_{i}_STATE") == 1:
                continue
            if full and name in self.sent and self.sent[name][2] >= 3 and self.now - self.sent[name][1] > 14:
                self.end(f"FUEL_BAY_{i}_DOES_NOT_LOAD: rods stay in")
                return
            self.order(name, "LOAD", False, every=15)

    def wanted_rate(self, temp):
        rate, boils = super().wanted_rate(temp), self.v("PRESSURIZER_TEMPERATURE")
        return rate if boils is None else min(rate, drive.clamp((boils - 10 - temp) / 5, -1.5, self.fastest_rise))

    def learn(self, rate):
        """Only while the rods stand nearly still: the core follows them late, and that is not an error of the rule."""
        positions = [s[2] for s in self.seen]
        if positions and max(positions) - min(positions) <= 0.3:
            super().learn(rate)

    def heat(self, temp, rods):
        rpm, steam = self.v("STEAM_TURBINE_2_RPM") or 0, self.v("COOLANT_SEC_2_PRESSURE") or 0
        self.hold = RUN if self.online is not None else SPIN if rpm > 300 or steam > 50 or self.hold < SOAK else SOAK
        if max(self.want_speed, self.v("GAME_SIM_SPEED") or 1) <= 1:  # a speed-up that is on its way counts too
            super().heat(temp, rods)
            return
        self.learn(self.rate())
        # Faster than 1x the rods only go in: to where the core heats slowly, whoever set the speed. When it is too warm, only to
        # where it settles at the wanted temperature, because they can't come out again before 1x.
        pos = fast.rods_for(min(self.wanted_rate(temp), 0.5), temp, self.error) if temp < self.hold else fast.rods_for(0, self.hold, self.error)
        if temp > self.too_hot:
            pos = max(pos, fast.rods_for(-0.4, temp, self.error))
        pos = round(min(98.0, pos), 2)  # 0.1 of rods is worth about 27 C in the long run
        if pos > self.target + 0.03:
            self.log.write("rods_in_while_fast", temp=round(temp, 1), rods=pos, speed=self.v("GAME_SIM_SPEED"))
            self.target = min(98.0, pos)
        self.set_rods(self.target)

    # --- pumps, vacuum and steam

    def do_core_pump(self):
        if self.ended or self.cycled or self.core_pump_on is None or self.switches or (self.v("COOLANT_CORE_CIRCULATION_PUMP_2_SPEED") or 0) > 0:
            return
        if self.now - self.core_pump_on > 15 and self.near("COOLANT_CORE_CIRCULATION_PUMP_2_ORDERED_SPEED", CORE_PUMP_SPEED):
            self.cycled = True
            self.log.write("core_pump_off_and_on")
            self.switches = [(drive.CORE_PUMP, "off"), (drive.CORE_PUMP, "on")]

    def do_setup(self):
        if self.ended or not self.powered:
            return
        for name, value in (("COOLANT_CORE_CIRCULATION_PUMP_2_ORDERED_SPEED", CORE_PUMP_SPEED), ("CONDENSER_CIRCULATION_PUMP_ORDERED_SPEED", 50)):
            self.order(name, value, self.near(name, value))
        for name in ("CONDENSER_CIRCULATION_PUMP_SWITCH", "RESISTOR_BANK_01_SWITCH"):
            self.order(name, "True", is_true(self.r.get(name)))
        self.order("CORE_OPERATION_MODE", "NOMINAL", str(self.r.get("CORE_OPERATION_MODE")).upper() in ("1", "1.0", "NOMINAL"))

    def bypass(self, value):
        self.order("STEAM_TURBINE_2_BYPASS_ORDERED", value, self.near("STEAM_TURBINE_2_BYPASS_ACTUAL", value, 1), every=15, steady=True)

    def do_vacuum(self):
        if self.ended or not self.powered:
            return
        pressure, steam, rpm = self.v("CONDENSER_PRESSURE"), self.v("COOLANT_SEC_2_PRESSURE") or 0, self.v("STEAM_TURBINE_2_RPM") or 0
        if self.vacuum == "wait":
            self.vacuum, self.pump_since = "pump", self.now
            self.log.write("vacuum_pump_start", tank=self.v("VACUUM_RETENTION_TANK_VOLUME"))
        self.order("CONDENSER_VACUUM_PUMP_START_STOP", "START", is_true(self.r.get("CONDENSER_VACUUM_PUMP_ACTIVE")), every=10)
        if self.vacuum == "pump":
            if pressure is not None and pressure <= 0.1:
                self.log.write("vacuum_reached", pressure=pressure)
                self.vacuum = "good"
                self.mark("vacuum_good")
            elif not self.old_way and self.now - self.pump_since > 120 and pressure is not None and pressure > 0.6:
                self.log.write("NO_VACUUM_WITHOUT_STEAM_the_old_way", pressure=pressure)
                self.old_way = True
        elif pressure is not None and pressure > 0.3:
            self.tell("VACUUM_LOST", pressure=pressure)
        if self.v("VACUUM_RETENTION_TANK_VOLUME") is not None and self.v("VACUUM_RETENTION_TANK_VOLUME") < 500:
            self.tell("RETENTION_TANK_LOW", tank=self.v("VACUUM_RETENTION_TANK_VOLUME"))
        # The startup ejector refills the tank from the first steam on; the other one needs a turning turbine.
        spinning = self.vacuum == "good" and (rpm > 2900 or self.online is not None)
        both = spinning and self.order("STEAM_EJECTOR_OPERATIONAL_MOTIVE_VALVE", 30, self.near("STEAM_EJECTOR_OPERATIONAL_MOTIVE_VALVE_ORDERED", 30))
        self.order("STEAM_EJECTOR_STARTUP_MOTIVE_VALVE", 0 if both else 100, self.near("STEAM_EJECTOR_STARTUP_MOTIVE_VALVE_ORDERED", 0 if both else 100))
        if self.online is not None and self.now - self.online > 30:
            mode = self.r.get("CONDENSER_VACUUM_PUMP_MODE")
            self.order("CONDENSER_VACUUM_PUMP_MODE", "OPERATIONAL", str(mode).upper().startswith("OPER") or nuc.num(mode) == 1)
        if not self.governing and self.online is None and rpm < 2500:  # afterwards do_turbine moves it
            if self.vacuum == "pump" and self.old_way:
                self.bypass(100 if steam < 9 else 20)
            else:
                self.bypass(round(drive.clamp((steam - 62) * 4, 0, 40)))


    def trim(self):
        """All presses that the speed needs in a row, instead of a look at the speed after each. The last few rpm are checked as before."""
        done = self.trim_call and self.trim_call.result
        if done and self.more_presses and done.get("outcome") == "success":
            self.more_presses -= 1
            self.trims += 1
            self.trim_call = self.mod_call(self.plant, "RPM_3", self.trim_way)
            return True
        before = self.trim_call
        wait = super().trim()
        if self.trim_call and self.trim_call is not before:
            off = 3061 - self.v("STEAM_TURBINE_2_RPM")
            self.trim_way, self.more_presses = "raise" if off > 0 else "lower", int(drive.clamp(abs(off) - 1, 0, 12))
        return wait


class HotGuard(fastguard.FastGuard):
    hottest, fastest_rise, hottest_bank = 368, 8, 55

    def after_trip(self, r, speed):
        super().after_trip(r, speed)
        temp = nuc.num(r.get("CORE_TEMP"))
        if temp is not None and temp < COOL and (guard.rods(r) or 0) >= 99.8 and is_true(r.get("GENERATOR_2_BREAKER")) and self.driver_silent():
            self.over = "the core is cool, and hot.py is gone"


SAYS = {"fuel_in": "Fuel is in", "core_started": "The reactor runs", "vacuum_good": "Vacuum is good", "TURBINE_TURNS": "The turbine turns", "FIRST_MEGAWATT": "First megawatt",
        "turbine_at_speed": "The turbine is at speed", "BREAKER_CLOSED": "On the grid", "FUEL_WAITS_FOR_PRESSURE": "The fuel waits for pressure",
        "NO_VACUUM_WITHOUT_STEAM_the_old_way": "No vacuum yet, it waits for steam", "approval_read": "The city gave a time", "WEBSERVER_DOWN_starting_it_again": "The webserver is down"}


class Log(nuc.Log):
    """Also keeps the last lines for the panel."""

    def __init__(self, path):
        super().__init__(path)
        self.recent = collections.deque(maxlen=5)

    def write(self, kind, quiet=False, **data):
        super().write(kind, quiet, **data)
        if kind in SAYS:
            seconds = data.get("real_seconds")
            self.recent.append(SAYS[kind] + (f" at {clock(seconds)}" if seconds is not None else ""))


def clock(seconds):
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def fresh(path, seconds=15, wall=time.time):
    return wall() - (autopilot.written_time(path) or 0) < seconds


def new_window(*args):
    subprocess.Popen([sys.executable, *map(str, args)], cwd=nuc.ROOT, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


class Run:
    """One run once the plant is known to be a new game: starts it, hands it over, or cools it down."""

    def __init__(self, driver, log, folder=FOLDER, pilot=autopilot.FOLDER, launch=None, wall=time.time):
        self.driver, self.log, self.folder, self.pilot, self.wall = driver, log, folder, pilot, wall
        self.launch = launch or (lambda: new_window(nuc.ROOT / "autopilot.py", "run", "--live"))
        self.asked_at, self.next_try, self.refused = None, 0.0, None
        self.cooling_since = None
        self.done = None

    def show(self, state, say, need=""):
        try:
            autopilot.write_json(self.folder / STATUS, {"t": self.wall(), "state": state, "say": " ".join(say.split())[:89], "need": need, "recent": list(getattr(self.log, "recent", []))})
        except OSError:
            pass  # being read this moment

    def finish(self, why, guard_too=True):
        if guard_too:
            (self.folder / GUARD_STOP).touch()
        self.done = why
        (self.folder / fast.DRIVER_ALIVE).unlink(missing_ok=True)
        (self.folder / LAST).write_text(why, encoding="utf-8")
        self.log.write("RUN_OVER", why=why)

    def tick(self, dt):
        d = self.driver
        if self.asked_at is not None:
            self.hand_over()
        elif d.ended:
            self.cool()
        else:
            d.tick(dt)
            if d.ended:
                return
            say = f"{clock(self.wall() - d.began)}  core {d.v('CORE_TEMP') or 0:.0f} C, steam {d.v('COOLANT_SEC_2_PRESSURE') or 0:.0f} bar, {d.v('STEAM_TURBINE_2_RPM') or 0:.0f} rpm, {(d.v('GENERATOR_2_KW') or 0) / 1000:.0f} MW"
            stopping = (self.folder / guard.TRIP).exists()
            self.show("stopping" if stopping else "running", say, f"The autopilot refused: {self.refused}. This script holds the plant" if self.refused and not stopping else "")
            if d.calm() and self.wall() >= self.next_try and not stopping:
                self.asked_at = self.wall()
                self.log.write("handing_over", temp=d.v("CORE_TEMP"), steam=d.v("COOLANT_SEC_2_PRESSURE"))
                self.show("handing_over", "Handing the plant to the autopilot")
                self.launch()

    def hand_over(self):
        """Sends nothing itself, but its guard keeps watching until the autopilot and its guard are there."""
        (self.folder / fast.DRIVER_ALIVE).write_text(str(self.wall()))
        self.show("handing_over", "Handing the plant to the autopilot")
        status, last = autopilot.read_json(self.pilot / autopilot.STATUS), self.pilot / autopilot.LAST
        why = None
        if (self.folder / STOP).exists() or (self.folder / guard.TRIP).exists():
            why = "stopped"
        elif status.get("live") and (status.get("t") or 0) > self.asked_at and fresh(self.pilot / autopilot.GUARD_ALIVE, 5, self.wall):
            self.finish(f"Done. On the grid at {clock(self.driver.marks.get('BREAKER_CLOSED', 0))}, and the autopilot has the plant")
            return
        elif last.exists() and last.stat().st_mtime > self.asked_at:
            why = last.read_text(encoding="utf-8", errors="replace").strip()
        elif self.wall() - self.asked_at > 40:
            why = "it did not start"
        if why:
            if why in ("stopped", "it did not start"):
                (self.pilot).mkdir(exist_ok=True)
                (self.pilot / autopilot.STOP).touch()
            self.refused = None if why == "stopped" else why
            self.log.write("AUTOPILOT_DID_NOT_TAKE_OVER", why=why)
            self.asked_at, self.next_try = None, self.wall() + 120

    def cool(self):
        d, trip = self.driver, self.folder / guard.TRIP
        if "GAME" in d.ended:  # closed, restarted or another plant: the guard ends by itself too
            self.finish(d.ended)
            return
        self.cooling_since = self.cooling_since or self.wall()
        if not d.same():
            self.finish("The game closed or restarted")
            return
        temp = d.cool()
        d.guard_seen = guard.last_seen(self.folder / guard.ALIVE, d.guard_seen)
        need = "" if self.wall() - d.guard_seen < 15 else "The guard is gone: shut main steam valve 3 and open breaker 3"
        self.show("stopping", f"Rods in, cooling down: core {temp:.0f} C" if temp is not None else "Rods in, no readings now", need)
        cold = temp is not None and temp < COOL and is_true(d.r.get("GENERATOR_2_BREAKER"))
        if cold or self.wall() - self.cooling_since > 1800:
            asked = trip.exists() and trip.read_text() == ASKED
            self.finish("Stopped as you asked. The core is cool" if asked and cold else f"{d.ended}. {'The core is cool' if cold else 'NOT COOL AFTER 30 MINUTES: look at it'}")
            if asked:
                trip.unlink(missing_ok=True)


def wait_for_new_game(show, folder=FOLDER, wall=time.time, sleep=time.sleep):
    """Waits until a new game runs, or takes one that is open already. Returns when it began, or None if it was stopped."""
    there, first, refused = 0, 0.0, False
    while not (folder / STOP).exists():
        here = fast.player()
        if not here:
            there, refused = 0, False
            show("waiting", "Waiting for a new Sandbox game", "" if here is False else "Start the game: the control mod doesn't answer")
        else:
            there += 1
            first = first if there > 1 else wall()
            if refused:
                show("waiting", "This isn't a new game, so it is left alone", "Go to the main menu and start a new Sandbox game")
            elif there > 1:
                show("waiting", "Checking the plant")
                text = fast.GAME_LOG.read_text(encoding="utf-8", errors="replace")
                saved = fast.from_save(text)
                if saved is None and "[NUEVA PARTIDA] Iniciando" in text and wall() - first > 8:
                    saved = False  # a save is named in the log within a second, before the player appears
                if saved is False:
                    return first
                refused = bool(saved) or wall() - first > 30
        sleep(0.7)
    return None


def main():
    if "--live" not in sys.argv:
        fast.main()  # shows what differs from the plant this was built for
        return
    FOLDER.mkdir(exist_ok=True)
    for path in (FOLDER / fast.DRIVER_ALIVE, FOLDER / guard.ALIVE, fast.FOLDER / guard.ALIVE, autopilot.FOLDER / autopilot.ALIVE, autopilot.FOLDER / autopilot.GUARD_ALIVE):
        if fresh(path):
            if path.parent != FOLDER:
                (FOLDER / LAST).write_text("Not started: another script flies this plant. Stop it, then wait 15 seconds", encoding="utf-8")
            sys.exit(f"{path} is fresh: another script flies this plant. Stop it, then wait 15 seconds")
    if time.time() - (autopilot.read_json(FOLDER / STATUS).get("t") or 0) < 5:
        sys.exit("hot.py is running already")
    for name in (STOP, STATUS, LAST, GUARD_STOP, guard.TEST, drive.CLOSE_FILE, fast.CHECKED, fast.DRIVER_ALIVE):
        (FOLDER / name).unlink(missing_ok=True)
    log = Log(FOLDER / f"hot-log-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}.jsonl")
    plant = nuc.Plant(log, live=True)
    run = Run(None, log)
    if (FOLDER / guard.TRIP).exists():
        run.finish(f"Not started. The guard tripped last time: {(FOLDER / guard.TRIP).read_text()}. Clear that first")
        return
    try:
        fly(run, plant, log)
    except KeyboardInterrupt:
        pass  # the window was closed: the guard notices the silence and puts the rods in
    except Exception as e:
        log.write("CRASHED", error=f"{type(e).__name__}: {e}")
        (FOLDER / LAST).write_text(f"The script broke ({type(e).__name__}). Its guard puts the rods in", encoding="utf-8")
        raise


def fly(run, plant, log):
    new_window(nuc.ROOT / "hot.py", "--guard", "--live")
    for _ in range(30):
        if fresh(FOLDER / guard.ALIVE, 5):
            break
        run.show("waiting", "Starting the guard")
        time.sleep(0.5)
    else:
        run.finish("Not started: its guard did not start")
        return
    log.write("ARMED_waiting_for_a_new_game")
    began, game = wait_for_new_game(run.show, run.folder), fast.game_id()
    if began is None:
        run.finish("Stopped before a game was started. Nothing was sent")
        return
    log.write("game_running")

    def web(wait=time.sleep):
        return web_start.main(plant, log, wait)

    def patient(seconds):
        run.show("running", "Starting the game's webserver")
        time.sleep(seconds)

    if not web(patient):
        run.finish("Not started: the game's webserver did not start")
        return
    r = plant.read()
    why = fast.not_new(r)
    if not game or not game[0] or game != fast.game_id():
        why = ["the game closed or another plant was loaded"]
    if why:
        log.write("NOT_A_NEW_GAME_nothing_sent", why=why)
        run.finish("Not started, wrong plant: " + "; ".join(why[:4]) + (f"; and {len(why) - 4} more" if len(why) > 4 else ""))
        return
    log.write("new_game", plant=r.get("TIME"), real_seconds=round(time.time() - began, 1))
    (FOLDER / fast.DRIVER_ALIVE).write_text(str(time.time()))
    (FOLDER / fast.CHECKED).write_text(json.dumps(game))  # from now on the guard watches
    run.driver = HotDriver(plant, log, FOLDER, began=began, web=web, same=lambda: fast.game_id() == game)
    last = time.monotonic()
    while not run.done:
        time.sleep(max(0.1, run.driver.period() - (time.monotonic() - last)))
        t = time.monotonic()
        run.tick(min(t - last, 5))
        last = t


if __name__ == "__main__":
    if "--guard" in sys.argv:
        fastguard.main(HotGuard, FOLDER)
        (FOLDER / guard.ALIVE).unlink(missing_ok=True)  # so that the next start needs no wait
    else:
        main()
