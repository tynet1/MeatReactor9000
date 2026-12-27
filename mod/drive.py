"""Fast startup of loop 3, from cold to grid.

    py -3.12 drive.py             only compares the plant with the last startup; sends nothing
    py -3.12 drive.py --live      runs the startup (guard.py --live must already be running)
    --any-plant                   also on a plant it was not built for: another difficulty, or other loops complete
    --hot                         continues with a hot core after a shutdown, without the practice insertion
    --start-rods 93               where to look first for the rod position at which the core starts (96)

Everything runs side by side in tick(), once a second; each part looks at the readings and decides for itself.
A file called stop makes it stop sending commands. The guard is separate and carries on.
Times are plant time: they stand still while the game is paused and run faster when it does.
"""
import collections, json, re, sys, threading, time
import guard, nuc
from nuc import is_true, num

EXPECTED = {  # the start of the last startup: value, allowed difference
    "CORE_BAY_1_STATE": (2, 0), "RODS_POS_ACTUAL": (100, 0.1),
    "COOLANT_CORE_PRIMARY_LOOP_LEVEL": (97, 3), "COOLANT_SEC_2_LIQUID_VOLUME": (39000, 1500),
    "CONDENSER_VOLUME": (180000, 9000), "MSCV_2_OPENING_ACTUAL": (100, 1), "POWER_FROM_EXTERNAL_KW": (0, 0),
    "CORE_INTEGRITY": (100, 0), "GAME_SIM_SPEED": (1, 0), "STEAM_TURBINE_2_RPM": (0, 5), "CORE_TEMP": (25, 25),
    "GENERATOR_2_BREAKER": (1, 0), "STEAM_TURBINE_2_INSTALLED": (1, 0),
}


def differences(r):
    out = []
    for name, (want, slack) in EXPECTED.items():
        v = num(1 if is_true(r.get(name)) else 0) if isinstance(want, int) and str(r.get(name)).lower() in ("true", "false") else num(r.get(name))
        if v is None or abs(v - want) > slack:
            out.append(f"{name} is {r.get(name)!r}, last time {want}")
    return out


PLANT = ["GAME_DIFFICULTY", "INSTALLED_LOOPS_JSON"] + [f"CORE_BAY_{i}_STATE" for i in range(1, 10)]
ADVANCED = 2  # GAME_DIFFICULTY of a game whose tablet checklist said ADVANCED: other core physics
COMPLETE = [3]  # the loops that were complete in the plant this was built for


def complete_loops(x):
    loops = x.get("INSTALLED_LOOPS_JSON")
    loops = loops if isinstance(loops, dict) else json.loads(loops)
    return [i + 1 for i in range(3) if all(is_true(v) for v in loops[f"Loop_{i}"].values())]


def other_plant(x):
    """Why this is not the plant the startup was built for."""
    out, level = [], num(x.get("GAME_DIFFICULTY"))
    if level is None:
        out.append("the difficulty can't be read")
    elif level >= ADVANCED:
        out.append(f"GAME_DIFFICULTY is {level:g}: Advanced has other core physics")
    try:
        loops = complete_loops(x)
        if loops != COMPLETE:
            out.append(f"complete loops are {loops}, built for {COMPLETE}")
    except (TypeError, ValueError, KeyError, AttributeError):
        out.append("the installed loops can't be read")
    return out


def approved_time(lines):
    """The approved plant time in minutes since day 0, from the tablet's message history. None unless it is beyond doubt."""
    messages = []
    for line in lines or []:
        m = re.match(r"D: (\d+) \| (\d{1,2}):(\d{2})\s+(SENT|RECEIVED): (.*)", line, re.S)
        if m:
            day, hour, minute = (int(g) for g in m.groups()[:3])
            messages.append((day * 1440 + hour * 60 + minute, day, m.group(4), m.group(5)))
    if not messages:
        return None
    latest = [m for m in messages if m[0] == max(m[0] for m in messages)]
    asked = [m[0] for m in messages if m[2] == "SENT" and "preparing to connect" in m[3]]
    if len(latest) != 1 or latest[0][2] != "RECEIVED" or not asked or max(asked) > latest[0][0]:
        return None
    found = re.findall(r"approved to connect at (\d{1,2}):(\d{2}) hrs", latest[0][3])
    if len(found) != 1 or int(found[0][0]) > 23 or int(found[0][1]) > 59:
        return None
    limit = latest[0][1] * 1440 + int(found[0][0]) * 60 + int(found[0][1])
    return limit if limit >= latest[0][0] else None  # past midnight: not seen yet, so a person decides


def clamp(v, low, high):
    return max(low, min(high, v))


PANELS = ["PANEL_" + n for n in "REFRIGERANTE PRESURIZADOR NUCLEO CONDENSADOR EVAPORADOR GENERADOR COMBUSTIBLE BARRASCONTROL".split()]
EXTERNAL, GREEN = "SUMINISTRO_EXTERNO_EN_DISTRIBUCION", "0/1/0"
CORE_PUMP, SEC_PUMP = "REF_INICIAR_CIRCULACION_03", "CON_INICIAR_CIRCULACION_03"
CLOSE_FILE = "close-not-before"
ASK_CITY = [("PLAYER/tablet", "on"), ("TABLET/COMUNICACION", "press"), ("START_OPERATIONS", "request"), ("PLAYER/tablet", "off")]
READ_CITY = [("PLAYER/tablet", "on"), ("TABLET/COMUNICACION", "press"), ("TABLET/Message_history", "press"), ("LIST", "text"), ("PLAYER/tablet", "off"),
             ("PLAYER/tablet", "off")]  # from an inner page the first one may leave it open


class Governor:
    """Turbine valve from speed. Called every 2.5 s."""

    def __init__(self):
        self.bias = 2.07
        self.last = None  # time, rpm

    def valve(self, now, rpm, target):
        wanted = clamp((target - rpm) / 20, -6, 8)
        if self.last and now > self.last[0] and abs(target - rpm) < 150:
            actual = (rpm - self.last[1]) / (now - self.last[0])
            self.bias = clamp(self.bias + 0.05 * (wanted - actual), 0, 5)
        self.last = (now, rpm)
        if rpm > 3400:
            return 0.0
        valve = clamp(wanted / 0.78 + self.bias, 0, 12)
        return max(valve, 3) if 3040 <= rpm <= 3075 else valve  # the speed holds itself here, but drops out with too little steam


class ModCall:
    """A mod request that runs in the background, because closing the breaker can take 40 s."""

    def __init__(self, plant, control, state):
        self.control, self.state, self.result = control, state, None
        threading.Thread(target=self.run, args=(plant,), daemon=True).start()

    def run(self, plant):
        try:
            self.result = plant.mod(self.control, self.state, 50 if self.state == "close" else 10)
        except Exception as e:
            self.result = {"outcome": "error", "detail": f"{type(e).__name__}: {e}"}


class Driver:
    def __init__(self, plant, log, folder, mod_call=ModCall, wall=time.time):
        self.plant, self.log, self.folder, self.mod_call, self.wall = plant, log, folder, mod_call, wall
        self.now = 0.0  # plant time
        self.guard_seen = -1e9
        self.r, self.sent, self.told = {}, {}, {}
        self.temps = collections.deque(maxlen=12)
        self.rpms = collections.deque(maxlen=10)
        self.powered, self.supply, self.supply_since, self.no_power = False, "off", 0.0, False
        self.switches = [(nuc.ALL_BANKS, "on")] + [(p, "on") for p in PANELS] + [(EXTERNAL, "on"), ("PRESURIZADOR_TERMOSTATO", "on"), ("PRE_CALENTADORES", "on"),
                                                       (CORE_PUMP, "on"), (SEC_PUMP, "on")]
        self.requested, self.request_call, self.next_request, self.request_step, self.steps = False, None, 0.0, 0, ASK_CITY
        self.key_on, self.banks_ok = False, False
        # Where the search for the start point begins, and the running position, 3 further out than the start point: see do_rods.
        self.start_at = float(sys.argv[sys.argv.index("--start-rods") + 1]) if "--start-rods" in sys.argv else 96.0
        self.base, self.hot = 93.0, "--hot" in sys.argv
        self.core_pump_on, self.cycled = None, False
        self.trim_call, self.trims, self.next_trim = None, 0, 0.0
        self.switch_tries, self.call = 0, None
        self.rods, self.rods_since, self.rods_max_out, self.retreated = "test", 0.0, 90, False
        self.fed, self.flow_per_speed, self.next_feed = False, None, 0.0
        self.tank_start, self.vacuum = None, "wait"
        self.governor, self.next_governor, self.governing = Governor(), 0.0, False
        self.close_call, self.close_tries, self.next_close, self.online = None, 0, 0.0, None

    # --- helpers

    def v(self, name):
        return num(self.r.get(name))

    def tell(self, key, **data):
        """Logs an event once per 60 s of plant time."""
        if self.now - self.told.get(key, -1e9) >= 60:
            self.told[key] = self.now
            self.log.write(key, **data)

    def order(self, name, value, done, every=6, steady=False):
        """Sends value until done says it was read back. Returns done. steady: a control loop, where repeats are normal."""
        if done:
            return True
        text = value if isinstance(value, str) else f"{value:.2f}".rstrip("0").rstrip(".")
        last = self.sent.get(name)
        if last and last[0] == text and self.now - last[1] < every:
            return False
        tries = last[2] + 1 if last and last[0] == text else 1
        if tries > 3 and not steady:
            self.tell("STUCK_" + name, value=text, tries=tries)
        self.sent[name] = (text, self.now, tries)
        self.plant.post(name, text)
        return False

    def near(self, name, value, slack=0.6):
        v = self.v(name)
        return v is not None and abs(v - value) <= slack

    def set_rods(self, pos):
        """Never touches the rods once the guard has tripped."""
        if (self.folder / guard.TRIP).exists():
            return False
        each = nuc.banks(self.r, nuc.BANKS_ORDERED)
        return self.order("RODS_ALL_POS_ORDERED", pos, each is not None and all(abs(x - pos) <= 0.05 for x in each))

    def banks_ready(self):
        """Nothing moves the rods before the all-banks key is on and all installed banks read the same."""
        if not self.banks_ok and self.key_on:
            each = [nuc.banks(self.r, n) for n in (nuc.BANKS_ORDERED, nuc.BANKS_ACTUAL)]
            self.banks_ok = None not in each and all(max(x) - min(x) <= 0.1 for x in each)
            if self.banks_ok:
                self.log.write("rod_banks_linked", positions=each[1])
        return self.banks_ok

    def furthest(self, pos):
        """The actual position of the bank that is furthest from pos."""
        each = nuc.banks(self.r)
        return max(each, key=lambda x: abs(x - pos)) if each else None

    def rise(self):
        """Core temperature change in C per second over the last few seconds, or None."""
        if len(self.temps) < 2 or self.temps[-1][0] - self.temps[0][0] < 4:
            return None
        return (self.temps[-1][1] - self.temps[0][1]) / (self.temps[-1][0] - self.temps[0][0])

    # --- one step

    def tick(self, dt):
        if (self.folder / "stop").exists():
            self.tell("STOPPED_by_stop_file")
            return
        try:
            self.r = self.plant.read()
        except nuc.Down as e:
            self.log.write("read_failed", error=str(e))
            return
        self.log.write("reading", quiet=True, now=round(self.now, 1), rods_step=self.rods, vacuum=self.vacuum, **self.r)
        speed = self.v("GAME_SIM_SPEED")
        if not speed:
            self.tell("PAUSED")
            return
        self.now += dt * speed
        if self.v("CORE_TEMP") is not None:
            self.temps.append((self.now, self.v("CORE_TEMP")))
            while self.temps[-1][0] - self.temps[0][0] > 8:
                self.temps.popleft()
        if self.v("STEAM_TURBINE_2_RPM") is not None:
            self.rpms.append(self.v("STEAM_TURBINE_2_RPM"))
        for part in (self.do_request, self.do_switches, self.do_core_pump, self.do_setup, self.do_rods, self.do_feedwater, self.do_vacuum,
                     self.do_turbine, self.do_breaker):
            try:
                part()
            except nuc.Down as e:  # the command is repeated because it does not read back
                self.log.write("command_failed", error=str(e))

    def busy(self):
        """The mod takes one request at a time."""
        return bool(self.call or self.request_call or self.trim_call or self.close_call)

    def do_request(self):
        """On the tablet: presses Start operations, then reads the city's answer until it gives a time. Never holds up anything else."""
        if self.request_call:
            if self.request_call.result is None:
                return
            result, self.request_call = self.request_call.result, None
            detail, control = str(result.get("detail")), self.steps[self.request_step][0]
            self.request_step += 1
            self.next_request = self.now + 2  # the page needs a moment to appear
            if control == "START_OPERATIONS":
                self.requested = result.get("outcome") == "success" or "already sent" in detail
                if self.requested:
                    self.log.write("start_operations_sent", detail=detail)
                else:
                    self.tell("START_OPERATIONS_FAILED", detail=detail)
            elif control == "LIST":
                limit = approved_time(result.get("lines"))
                if limit is None:
                    self.tell("no_clear_answer_from_the_city_yet", lines=result.get("lines"))
                elif not (self.folder / CLOSE_FILE).exists():
                    (self.folder / CLOSE_FILE).write_text(str(limit))
                    self.log.write("approval_read", plant_minutes=limit)
            elif result.get("outcome") not in ("success", "clicked") and "already" not in detail:
                self.tell("TABLET_STEP_FAILED", control=control, detail=detail)
            if self.request_step == len(self.steps):
                self.request_step, self.next_request = 0, self.now + (30 if not self.requested or self.steps is READ_CITY else 100)
                self.steps = READ_CITY if self.requested else ASK_CITY
        elif self.busy() or self.now < self.next_request:
            return
        elif self.steps is READ_CITY and self.request_step == 0 and (self.folder / CLOSE_FILE).exists():
            return  # the time is known
        else:
            self.request_call = self.mod_call(self.plant, *self.steps[self.request_step])

    def do_switches(self):
        """The mod switches, one at a time: panel levers, external power, and the rest once that has arrived."""
        if self.call:
            if self.call.result is None:
                return
            result, self.call = self.call.result, None
            name = self.switches[0][0]
            ok = result.get("outcome") in ("success", "no_change")
            if ok and name == EXTERNAL and result.get("supply_light") != GREEN:
                self.tell("waiting_for_external_light", light=result.get("supply_light"))
                self.supply_since = self.now + 2  # ask again then
                return
            self.switch_tries = 0 if ok else self.switch_tries + 1
            if ok:
                self.switches.pop(0)
                if name == EXTERNAL:
                    self.supply, self.supply_since = "light", self.now
                if name == nuc.ALL_BANKS:
                    self.key_on = True
                if name == CORE_PUMP:
                    self.core_pump_on = self.now
            elif self.switch_tries >= 3:
                self.tell("STUCK_mod_switch", control=name, detail=result.get("detail"))
        if self.supply != "off" and not self.powered:
            self.take_over()
            if not self.powered:
                return
        if not self.switches or self.switch_tries >= 3 or self.busy() or self.now < self.supply_since:
            return
        name = self.switches[0][0]
        panel = {CORE_PUMP: "COOLANT_CORE_CIRCULATION_PUMP_2_STATUS", SEC_PUMP: "COOLANT_SEC_CIRCULATION_PUMP_2_STATUS"}.get(name)
        if panel and self.v(panel) in (4, None):  # 4: the panel has no power, and a pump switched on now would not start
            self.tell("waiting_for_panel_power", control=name)
            return
        self.call = self.mod_call(self.plant, *self.switches[0])

    def take_over(self):
        """The light is green: generator to automatic, which hands over to external power. Undone if none arrives."""
        name, mode = "EMERGENCY_GENERATOR_1_MODE", str(self.r.get("EMERGENCY_GENERATOR_1_MODE")).upper()
        running = str(self.r.get("EMERGENCY_GENERATOR_1_STATUS")).upper() == "GENERANDO"
        if self.no_power:
            if self.order(name, "MANUAL", mode == "MANUAL") and not running:
                self.order("EMERGENCY_GENERATOR_1_START_STOP", "START", False, every=10)
            self.tell("NO_EXTERNAL_POWER_generator_back_in_manual")
        elif self.order(name, "AUTO", mode.startswith("AUTO")) and (self.v("POWER_FROM_EXTERNAL_KW") or 0) > 0:
            self.powered = True
            self.log.write("external_power", kw=self.v("POWER_FROM_EXTERNAL_KW"))
        elif self.now - self.supply_since > 25:
            self.no_power = True

    def do_core_pump(self):
        """Switches the core pump off and on once if it does not turn."""
        if self.cycled or self.core_pump_on is None or self.switches or (self.v("COOLANT_CORE_CIRCULATION_PUMP_2_SPEED") or 0) > 0:
            return
        if self.now - self.core_pump_on > 15 and self.near("COOLANT_CORE_CIRCULATION_PUMP_2_ORDERED_SPEED", 50):
            self.cycled = True
            self.log.write("core_pump_off_and_on")
            self.switches = [(CORE_PUMP, "off"), (CORE_PUMP, "on")]

    def do_setup(self):
        if not self.powered:
            return
        self.order("COOLANT_CORE_CIRCULATION_PUMP_2_ORDERED_SPEED", 50, self.near("COOLANT_CORE_CIRCULATION_PUMP_2_ORDERED_SPEED", 50))
        self.order("CONDENSER_CIRCULATION_PUMP_SWITCH", "True", is_true(self.r.get("CONDENSER_CIRCULATION_PUMP_SWITCH")))
        self.order("CONDENSER_CIRCULATION_PUMP_ORDERED_SPEED", 50, self.near("CONDENSER_CIRCULATION_PUMP_ORDERED_SPEED", 50))
        self.order("RESISTOR_BANK_01_SWITCH", "True", is_true(self.r.get("RESISTOR_BANK_01_SWITCH")))
        self.order("CORE_OPERATION_MODE", "NOMINAL", str(self.r.get("CORE_OPERATION_MODE")).upper() in ("1", "1.0", "NOMINAL"))
        there = self.v("CONDENSER_PRESSURE")
        if self.vacuum == "wait" and self.hot and there is not None and there <= 0.2:
            self.log.write("vacuum_already_there", pressure=there)
            self.vacuum = "good"
        if self.vacuum == "wait":
            self.order("STEAM_TURBINE_2_BYPASS_ORDERED", 100, self.near("STEAM_TURBINE_2_BYPASS_ACTUAL", 100, 1), every=30)
            self.order("STEAM_EJECTOR_STARTUP_MOTIVE_VALVE", 100, self.near("STEAM_EJECTOR_STARTUP_MOTIVE_VALVE_ORDERED", 100))

    def go_rods(self, step):
        self.log.write("rods_step", step=step, temp=self.v("CORE_TEMP"), pressure=self.v("CORE_PRESSURE"))
        self.rods, self.rods_since = step, self.now

    def do_rods(self):
        if (self.folder / guard.TRIP).exists():
            self.tell("RODS_HELD_guard_tripped", why=(self.folder / guard.TRIP).read_text())
            return
        self.guard_seen = guard.last_seen(self.folder / guard.ALIVE, self.guard_seen)
        alive = self.wall() - self.guard_seen
        waited, step = self.now - self.rods_since, self.rods
        least = guard.rods(self.r)
        if alive > 15:
            self.tell("GUARD_NOT_RUNNING")
            if least is not None and least < 99.9:
                self.set_rods(100)
            return
        if not self.banks_ready():
            self.tell("waiting_for_all_rod_banks", key_on=self.key_on, positions=nuc.banks(self.r))
            self.rods_since = self.now
            return
        pump, press, ptemp = self.v("COOLANT_CORE_CIRCULATION_PUMP_2_SPEED"), self.v("PRESSURIZER_PRESSURE"), self.v("PRESSURIZER_TEMPERATURE")
        temp, core_press, rise = self.v("CORE_TEMP"), self.v("CORE_PRESSURE"), self.rise()

        n, limit = nuc.blocks(self.r), nuc.out_limit(self.r, float(self.rods_max_out))
        if step == "test" and self.hot and temp is not None and temp > 80 and self.v("CORE_BAY_1_STATE") == 1:
            self.log.write("hot_restart", temp=temp)
            self.go_rods("fuel")
        elif step == "test":  # practice insertion by the guard, once, while the core is cold
            if pump is None or pump < 45 or temp is None or temp > 80:
                self.tell("waiting_for_core_pump", speed=pump, temp=temp)
                self.rods_since = self.now
                return
            actual = self.furthest(98)
            if self.set_rods(98) and actual is not None and abs(actual - 98) <= 0.2:
                (self.folder / guard.TEST).write_text("practice")
                self.go_rods("test-in")
            elif waited > 60:
                self.tell("STUCK_rods_do_not_reach_98", positions=nuc.banks(self.r))
        elif step == "test-in":
            actual = self.furthest(100)
            if not (self.folder / guard.TEST).exists() and actual is not None and actual >= 99.8:
                self.log.write("guard_test_passed", seconds=round(waited, 1))
                self.go_rods("fuel")
            elif waited > 60:
                self.tell("STUCK_guard_test", actual=actual)
        elif step == "fuel":
            # Every bay with a block outside the core (2) is loaded: with one block in a core of three the reactor does not start.
            states = {i: self.v(f"CORE_BAY_{i}_STATE") for i in range(1, 10)}
            sent = [i for i in states if f"CORE_BAY_{i}_FUEL_LOADING" in self.sent]
            left = [i for i, s in states.items() if s == 2 or i in sent and s != 1]
            if states[1] == 1 and not left:
                self.log.write("fuel_in", bays=[i for i, s in states.items() if s == 1])
                self.go_rods("96")
                return
            if least is None or least < 99.8:
                self.set_rods(100)
                return
            ready = (pump is not None and pump >= 49 and press is not None and 150 <= press <= 170
                     and ptemp is not None and 335 <= ptemp <= 365)
            if ready or sent:
                for i in left:
                    self.order(f"CORE_BAY_{i}_FUEL_LOADING", "LOAD", False, every=90)
            else:
                self.tell("waiting_for_pressurizer", pump=pump, pressure=press, temperature=ptemp)
        elif step == "96":
            if temp is None or temp > 290 or core_press is None or core_press > 200:
                self.tell("waiting_for_core_to_cool", temp=temp, pressure=core_press)
                self.set_rods(100)
                self.rods_since = self.now
                return
            actual = self.furthest(self.start_at)
            there = self.set_rods(self.start_at) and actual is not None and abs(actual - self.start_at) < 0.1
            if there and self.v("CORE_STATE") == 1:
                self.base = round(max(self.start_at - 3 / n, limit), 2)  # 93 for a core of one block that starts at 96
                self.log.write("core_started", at=self.start_at, base=self.base, blocks=n, furthest_out=limit)
                self.go_rods(f"{self.base:g}")
            elif there and waited > 15 and self.start_at > limit and rise is not None and rise < 1:
                self.start_at = round(max(limit, self.start_at - 0.5 / n), 2)  # not every core starts at 96
                self.rods_since = self.now
                self.log.write("rods_out_to_start_core", to=self.start_at)
            elif waited > 60:
                self.tell("STUCK_core_state", core_state=self.r.get("CORE_STATE"), rods=actual)
        else:
            self.withdraw(float(step), waited, self.furthest(float(step)), temp, core_press, rise)

    def withdraw(self, pos, waited, actual, temp, core_press, rise):
        """At the base position or further out: one step further after 20 calm seconds, and back when a limit is near."""
        reason = ("too hot" if temp is not None and (temp >= 345 or temp >= 320 and (rise or 0) > 0.3) else
                  "pressure" if core_press is not None and core_press > (200 if self.hot else 180) else
                  "rise" if rise is not None and rise > 2 else
                  "temperature" if temp is not None and temp >= 270 else None)
        n, limit = nuc.blocks(self.r), nuc.out_limit(self.r, float(self.rods_max_out))
        back = round(self.base + 2 / n, 2)
        if reason and pos < self.base:
            self.log.write("rods_back_to_93", reason=reason, temp=temp, pressure=core_press, rise=rise)
            self.retreated = True
            self.go_rods(f"{self.base:g}")
            self.set_rods(self.base)
            return
        if reason in ("too hot", "pressure", "rise") and pos == self.base and waited > 20:  # still too much
            self.log.write("rods_in_to_95", reason=reason, temp=temp, pressure=core_press, rise=rise)
            self.retreated = True
            self.go_rods(f"{back:g}")
            self.set_rods(back)
            return
        if not self.set_rods(pos) or actual is None or abs(actual - pos) > 0.1:
            self.rods_since = self.now  # the wait starts when the rods get there
            return
        volume = self.v("COOLANT_SEC_2_LIQUID_VOLUME")
        if pos == back:
            if waited > 60 and temp is not None and temp < 305 and rise is not None and rise < 1 and core_press is not None and core_press < (195 if self.hot else 170):
                self.go_rods(f"{self.base:g}")
            return
        calm = (not self.retreated and waited >= 20 and rise is not None and rise < 1.5 and temp is not None and temp < 240
                and core_press is not None and core_press < (195 if self.hot else 175) and volume is not None and volume > 33000 and self.fed)
        if calm and pos > limit:
            self.go_rods(f"{round(max(pos - 1 / n, limit), 2):g}")

    def do_feedwater(self):
        """45 early, because the first water takes minutes to arrive; then inlet follows outlet, trimmed by level."""
        name = "COOLANT_SEC_CIRCULATION_PUMP_2_ORDERED_SPEED"
        temp, volume, inlet, outlet, speed = (self.v(n) for n in (
            "CORE_TEMP", "COOLANT_SEC_2_LIQUID_VOLUME", "STEAM_GEN_2_INLET", "STEAM_GEN_2_OUTLET", "COOLANT_SEC_CIRCULATION_PUMP_2_SPEED"))
        if not self.fed:
            if temp is not None and temp >= 50 and self.rods not in ("test", "test-in", "fuel"):
                self.fed = True
                self.want_feed = 45
            else:
                return
        if self.now >= self.next_feed and None not in (volume, inlet, outlet, speed):
            self.next_feed = self.now + 10
            if inlet > 0 and speed > 5:
                ratio = inlet / speed
                self.flow_per_speed = ratio if self.flow_per_speed is None else 0.7 * self.flow_per_speed + 0.3 * ratio
            if self.flow_per_speed:
                want = outlet / self.flow_per_speed * (1 + clamp((36000 - volume) / 6000, -0.4, 0.4))
                if volume < 33000:
                    want = max(want, 45)
                want = clamp(want, 8, 60)
                if abs(want - self.want_feed) >= 1:
                    self.want_feed = round(want)
        if volume is not None and (volume < 30000 or volume > 42000):
            self.tell("WATER_LEVEL", volume=volume, inlet=inlet, outlet=outlet, pump=speed)
        self.order(name, self.want_feed, self.near(name, self.want_feed))

    def do_vacuum(self):
        tank, pressure = self.v("VACUUM_RETENTION_TANK_VOLUME"), self.v("CONDENSER_PRESSURE")
        if self.vacuum == "wait":
            if tank is None:
                return
            self.tank_start = tank if self.tank_start is None else min(self.tank_start, tank)
            if tank - self.tank_start > 200 and (self.v("CORE_TEMP") or 0) > 80:
                self.log.write("vacuum_pump_start", tank=tank)
                self.vacuum = "pump"
        elif self.vacuum == "pump":
            self.order("STEAM_TURBINE_2_BYPASS_ORDERED", 20, self.near("STEAM_TURBINE_2_BYPASS_ACTUAL", 20, 1), every=30)
            self.order("CONDENSER_VACUUM_PUMP_START_STOP", "START", is_true(self.r.get("CONDENSER_VACUUM_PUMP_ACTIVE")), every=10)
            if pressure is not None and pressure <= 0.1:
                self.log.write("vacuum_reached", pressure=pressure)
                self.vacuum = "good"
        else:
            if not self.governing:
                self.order("STEAM_TURBINE_2_BYPASS_ORDERED", 0, self.near("STEAM_TURBINE_2_BYPASS_ACTUAL", 0, 1), every=30)
            if self.order("STEAM_EJECTOR_OPERATIONAL_MOTIVE_VALVE", 30, self.near("STEAM_EJECTOR_OPERATIONAL_MOTIVE_VALVE_ORDERED", 30)):
                self.order("STEAM_EJECTOR_STARTUP_MOTIVE_VALVE", 0, self.near("STEAM_EJECTOR_STARTUP_MOTIVE_VALVE_ORDERED", 0))
            if self.online is not None and self.now - self.online > 30:
                self.order("CONDENSER_VACUUM_PUMP_MODE", "OPERATIONAL", str(self.r.get("CONDENSER_VACUUM_PUMP_MODE")).upper().startswith("OPER") or self.v("CONDENSER_VACUUM_PUMP_MODE") == 1)
            if pressure is not None and pressure > 0.3:
                self.tell("VACUUM_LOST", pressure=pressure)

    def do_turbine(self):
        rpm, steam = self.v("STEAM_TURBINE_2_RPM"), self.v("COOLANT_SEC_2_PRESSURE")
        if rpm is None or steam is None:
            return
        if self.online is not None:
            self.order("MSCV_2_OPENING_ORDERED", 4, self.near("MSCV_2_OPENING_ACTUAL", 4), every=20)
            bypass = round(clamp(max(27, (steam - 55) * 4), 0, 40))
            if abs(bypass - (self.v("STEAM_TURBINE_2_BYPASS_ACTUAL") or 0)) >= 2:
                self.order("STEAM_TURBINE_2_BYPASS_ORDERED", bypass, False, every=15, steady=True)
            return
        if self.governing or rpm >= 2500:
            if not self.governing:
                self.log.write("governor_on", rpm=rpm, steam=steam)
                self.governing = True
            if self.now >= self.next_governor:
                self.next_governor = self.now + 2.5
                valve = self.governor.valve(self.now, rpm, 3061)
                self.order("MSCV_2_OPENING_ORDERED", valve, False, every=10, steady=True)
                bypass = round(clamp((steam - 55) * 4, 0, 40))
                if abs(bypass - (self.v("STEAM_TURBINE_2_BYPASS_ACTUAL") or 0)) >= 2:
                    self.order("STEAM_TURBINE_2_BYPASS_ORDERED", bypass, False, every=10, steady=True)
        elif rpm >= 2100:
            self.order("MSCV_2_OPENING_ORDERED", 10, self.near("MSCV_2_OPENING_ACTUAL", 10), every=15)
        elif self.vacuum in ("pump", "good"):  # early: steam then builds faster, and the turbine starts at 30 bar
            self.order("MSCV_2_OPENING_ORDERED", 20, self.near("MSCV_2_OPENING_ACTUAL", 20), every=15)

    def may_close(self):
        """The file close-not-before holds the approved plant time, in minutes since day 0. No file: not approved yet."""
        try:
            limit = float((self.folder / CLOSE_FILE).read_text())
        except (OSError, ValueError):
            self.tell("waiting_for_approval_file")
            return False
        now = self.v("TIME_STAMP")
        if now is None or now < limit:
            self.tell("waiting_for_approved_time", plant_time=now, approved=limit)
            return False
        return True

    def trim(self):
        """Presses RPM raise or lower, one press at a time, until 3061 is steady. Returns True while it is not.

        At 3061 the sync pointer moves slowly; at 3060 it stands still, which only helps if it stands at the top."""
        if self.trim_call:
            if self.trim_call.result is None:
                return True
            result, self.trim_call = self.trim_call.result, None
            if result.get("outcome") != "success":
                self.tell("trim_press_without_effect", outcome=result.get("outcome"), detail=result.get("detail"))
            self.next_trim = self.now + 1  # one fresh reading first
            return True
        last = list(self.rpms)[-3:]
        if len(last) < 3 or max(last) - min(last) > 1.1 or not 3040 <= last[-1] <= 3075:
            return True  # still being driven by steam
        if abs(last[-1] - 3061) <= 0.5:
            return any(abs(x - 3061) > 0.5 for x in last)
        if not self.busy() and self.now >= self.next_trim:
            self.trims += 1
            if self.trims > 40:
                self.tell("STUCK_speed_trim", rpm=last[-1], presses=self.trims)
                return True
            self.trim_call = self.mod_call(self.plant, "RPM_3", "raise" if last[-1] < 3061 else "lower")
        return True

    def do_breaker(self):
        breaker = self.r.get("GENERATOR_2_BREAKER")  # True means open
        if self.close_call and self.close_call.result is not None:
            outcome = self.close_call.result.get("outcome")
            self.log.write("breaker_close", outcome=outcome, detail=self.close_call.result.get("detail"))
            self.close_call, self.next_close = None, self.now + 5
        if breaker is not None and not is_true(breaker):
            if self.online is None and self.governing:
                self.online = self.now
                self.log.write("ON_GRID", plant_seconds=round(self.now))
        elif self.online is not None:
            self.log.write("BREAKER_OPENED_AGAIN", rpm=self.v("STEAM_TURBINE_2_RPM"))
            self.online, self.governor = None, Governor()
        elif self.governing and not self.trim() and self.may_close() and not self.busy() and self.now >= self.next_close:
            self.close_tries += 1
            if self.close_tries > 3:
                self.tell("STUCK_breaker_close", tries=self.close_tries)
            self.close_call = self.mod_call(self.plant, "BREAKER_3", "close")


def main():
    live = "--live" in sys.argv
    log = nuc.Log(nuc.ROOT / f"drive-log-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}.jsonl")
    plant = nuc.Plant(log, live=live)
    r = plant.read()
    log.write("start", live=live, **r, quiet=True)
    for d in differences(r) or ["no differences from the last startup"]:
        print("  " + d)
    x = plant.read(PLANT)
    log.write("plant", **x)
    other = other_plant(x)
    for d in other:
        print("  NOT THE PLANT THIS WAS BUILT FOR: " + d)
    missing = [n for n in nuc.NAMES if n not in r]
    if missing:
        print("  not readable:", ", ".join(missing))
    if not live:
        return
    if other and "--any-plant" not in sys.argv:
        sys.exit("Nothing sent. Add --any-plant to run it here all the same.")
    for name in ("stop", guard.TRIP, guard.TEST, CLOSE_FILE):
        if (nuc.ROOT / name).exists():
            sys.exit(f"{name} is left over from before: look at it, then remove it")
    driver, last = Driver(plant, log, nuc.ROOT), time.monotonic()
    while True:
        time.sleep(max(0.1, 1 - (time.monotonic() - last)))
        t = time.monotonic()
        driver.tick(min(t - last, 5))
        last = t


if __name__ == "__main__":
    main()
