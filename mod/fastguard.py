"""Guard for fast.py: a separate process that puts the rods in when the plant leaves its limits. The run ends there.

    py -3.12 fastguard.py --live      (without --live it only reports)

Rates are per plant second, so a change of the game speed does not trip it or stop it. On a trip it also goes to 1x and, with the
breaker open, shuts the main steam valve. It opens breaker 3 if the turbine falls below 2,900 rpm on the grid.
It does nothing before fast.py has found a new game. It trips too when fast.py has been silent for 10 seconds with the rods out. It ends when another save is loaded or the game restarts, or by a file guard-stop.
"""
import collections, json, sys, threading, time
import guard, nuc
import fast  # adds the names it reads
from nuc import is_true, num

SPEED_1 = (fast.SPEED, "NORMAL")


def bank_problem(r, hottest=50):
    try:
        x = r.get("RESISTOR_BANKS_JSON")
        bank = (x if isinstance(x, dict) else json.loads(x))["resistors"]["Resistor_Bank_01"]
    except (TypeError, ValueError, KeyError):
        return None
    if num(bank.get("IsInstalled")) == 1 and (num(bank.get("Temperature")) or 0) > hottest:
        return f"resistor bank 1 is at {bank['Temperature']:.0f} C"
    burned = num(r.get("RES_EFFECTIVELY_DERIVED_ENERGY_MW"))
    return f"{burned:.0f} MW go into the resistor bank" if burned is not None and burned > 70 else None


class FastGuard(guard.Guard):
    hottest, fastest_rise, hottest_bank = 360, 5, 50  # C, C per plant second above 200 C, C

    def __init__(self, plant, log, folder, wall=time.time, same=None):
        super().__init__(plant, log, folder)
        self.same = same or self.same_game
        self.wall, self.game, self.last, self.temps = wall, 0.0, None, collections.deque()
        self.stamp, self.down_since, self.out, self.over, self.why = None, None, False, None, None
        self.jobs, self.next = {}, {}
        self.fast = False
        self.driver_seen = -1e9

    def background(self, control, state, seconds=8, every=5):
        """A mod request that must not hold up the polling."""
        if self.wall() < self.next.get(control, 0) or control in self.jobs and self.jobs[control].is_alive():
            return
        self.next[control] = self.wall() + every
        def run():
            try:
                self.plant.mod(control, state, seconds)
            except Exception as e:
                self.log.write("guard_mod_failed", control=control, error=f"{type(e).__name__}: {e}")
        self.jobs[control] = threading.Thread(target=run, daemon=True)
        self.jobs[control].start()

    def same_game(self):
        """Whether the game is still the one that fast.py checked."""
        game = fast.game_id()
        try:
            return game is not None and list(game) == json.loads((self.folder / fast.CHECKED).read_text())
        except (OSError, ValueError):
            return False

    def driver_silent(self):
        self.driver_seen = guard.last_seen(self.folder / fast.DRIVER_ALIVE, self.driver_seen)
        return self.wall() - self.driver_seen > 10

    def check(self, r):
        """What is outside the limits, or None."""
        v = {n: num(r.get(n)) for n in ("CORE_TEMP", "CORE_PRESSURE", "CORE_INTEGRITY", "COOLANT_CORE_CIRCULATION_PUMP_2_SPEED", "COOLANT_SEC_2_LIQUID_VOLUME", "STEAM_TURBINE_2_RPM", "GENERATOR_2_KW")}
        closed = r.get("GENERATOR_2_BREAKER") is not None and not is_true(r.get("GENERATOR_2_BREAKER"))
        rpm = v["STEAM_TURBINE_2_RPM"]
        if rpm is not None and closed and rpm < 2900:
            return f"turbine 3 is at {rpm:.0f} rpm with its breaker closed"
        if rpm is not None and not closed and rpm > 3400:
            return f"turbine 3 is at {rpm:.0f} rpm"
        bank = bank_problem(r, self.hottest_bank)
        if bank:
            return bank
        fueled = any(num(r.get(f"CORE_BAY_{i}_STATE")) == 1 for i in range(1, 10))
        if not self.out or not fueled:
            return None
        if v["CORE_TEMP"] is not None:
            if v["CORE_TEMP"] > self.hottest:
                return f"the core is at {v['CORE_TEMP']:.0f} C"
            a, b = self.temps[0], self.temps[-1]
            if v["CORE_TEMP"] > 200 and b[0] - a[0] >= 2 and (b[1] - a[1]) / (b[0] - a[0]) > self.fastest_rise:
                return f"the core rises {(b[1] - a[1]) / (b[0] - a[0]):.1f} C a second at {v['CORE_TEMP']:.0f} C"
        for name, low, high in (("CORE_PRESSURE", None, 215), ("CORE_INTEGRITY", 100, None), ("COOLANT_CORE_CIRCULATION_PUMP_2_SPEED", 40, None), ("COOLANT_SEC_2_LIQUID_VOLUME", 22000, None)):
            x = v[name]
            if x is not None and (low is not None and x < low or high is not None and x > high):
                return f"{name} is {x:g}"
        if self.driver_silent():
            return "the startup script has been silent for 10 seconds"
        return None

    def trip(self, why):
        if not (self.folder / guard.TRIP).exists():
            (self.folder / guard.TRIP).write_text(why)
            self.log.write("GUARD_TRIPPED", why=why)

    def poll(self):
        trip, test, now = self.folder / guard.TRIP, self.folder / guard.TEST, self.wall()
        (self.folder / guard.ALIVE).write_text(str(now))
        if not (self.folder / fast.CHECKED).exists():
            return  # fast.py has not found a new game: any other plant is left alone
        if self.down_since is not None and not self.same():  # it answered no more: a crash or a restart, so nothing may be sent
            self.over = "THE_GAME_CLOSED_OR_RESTARTED"
            return
        try:
            r = self.plant.read()
        except nuc.Down as e:
            self.down_since = self.down_since or now
            self.last = None
            self.temps.clear()  # the time without readings is not counted, so a rate across it would be far too high
            if self.stamp is not None and self.out:
                if self.fast and now - self.down_since > 3:
                    self.background(*SPEED_1)
                if now - self.down_since > 45:  # the rods go in as soon as it answers again
                    self.trip("no readings for 45 seconds with the rods out")
            return
        self.down_since = None
        speed, stamp = num(r.get("GAME_SIM_SPEED")), num(r.get("TIME_STAMP"))
        if stamp is not None:
            if self.stamp is not None and (stamp < self.stamp - 1 or stamp > self.stamp + 30):
                self.over = "ANOTHER_GAME_LOADED"
                return
            self.stamp = stamp
        if not speed:
            self.last = now
            return  # paused: nothing changes and nothing may be sent
        self.fast = speed > 1
        self.game += min(now - self.last, 2) * speed if self.last else 0
        self.last = now
        temp = num(r.get("CORE_TEMP"))
        if temp is not None:
            self.temps.append((self.game, temp))
            while self.game - self.temps[0][0] > max(4, 1.5 * speed):
                self.temps.popleft()
        least = guard.rods(r)
        self.out = least is not None and least < 99.9
        alarms = str(r.get("ALARMS_ACTIVE") or "")
        if alarms != self.alarms:
            self.log.write("guard_alarms", alarms=alarms, before=self.alarms)
            self.alarms = alarms
        why = self.check(r) or (guard.pump_stopped(r) if self.out else None)
        pump = why and "secondary pump" in why
        self.stopped[2] = self.stopped[2] + 1 if pump else 0
        self.bad = self.bad + 1 if why and not (pump and self.stopped[2] < guard.PUMP_POLLS) else 0
        self.polls += 1
        try:
            (self.folder / guard.STATUS).write_text(json.dumps({"t": now, "polls": self.polls, "why": why, "temp": temp, "speed": speed, "out": self.out}))
        except OSError:
            pass
        if self.bad >= 3:
            self.trip(why)
        try:
            if trip.exists():
                self.after_trip(r, speed)
            if trip.exists() or test.exists():
                self.rods_in(r, test)
        except (nuc.Down, RuntimeError) as e:
            self.log.write("guard_command_failed", error=str(e))

    def rods_in(self, r, test):
        each = nuc.banks(r, nuc.BANKS_ORDERED)
        ordered = min(each) if each else num(r.get("RODS_POS_ORDERED"))
        if ordered is None:
            ordered = num(r.get("RODS_POS_ACTUAL"))
        if ordered is not None and ordered >= 100:
            if self.sent:
                self.log.write("guard_rods_ordered_in", actual=r.get("RODS_POS_ACTUAL"))
            self.sent, self.waiting = False, 0
            test.unlink(missing_ok=True)
            return
        self.waiting += 1
        if self.waiting % guard.LINK_POLLS == 0:
            self.log.write("GUARD_BANKS_DO_NOT_FOLLOW", ordered=each)
            self.background(nuc.ALL_BANKS, "on")
        self.sent = True
        self.plant.post("RODS_ALL_POS_ORDERED", "100")

    def after_trip(self, r, speed):
        now, valve = self.wall(), num(r.get("MSCV_2_OPENING_ACTUAL"))
        if speed != 1:
            self.background(*SPEED_1)
        rpm, opened = num(r.get("STEAM_TURBINE_2_RPM")), is_true(r.get("GENERATOR_2_BREAKER"))
        if not opened and rpm is not None and rpm < 2900:
            self.background("BREAKER_3", "open", 5, 3)
        reason = (self.folder / guard.TRIP).read_text()
        if (opened or rpm is not None and rpm < 2900 or "bank" in reason) and valve and now >= self.next.get("valve", 0):
            self.next["valve"] = now + 5
            self.plant.post("MSCV_2_OPENING_ORDERED", "0")
            self.plant.post("STEAM_TURBINE_2_BYPASS_ORDERED", "40")


def main(guard_class=FastGuard, folder=fast.FOLDER):
    live = "--live" in sys.argv
    folder.mkdir(exist_ok=True)
    if (folder / guard.TRIP).exists() or (folder / "guard-stop").exists():
        sys.exit("guard-tripped or guard-stop is left from before: look at it, then move it away")
    (folder / fast.CHECKED).unlink(missing_ok=True)
    log = nuc.Log(folder / f"guard-log-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}.jsonl")
    g = guard_class(nuc.Plant(log, live=live), log, folder)
    log.write("guard_start", live=live)
    while not g.over and not (folder / "guard-stop").exists():
        start = time.monotonic()
        try:
            g.poll()
        except Exception as e:  # a guard must not die of one bad answer
            log.write("guard_error", error=f"{type(e).__name__}: {e}")
        time.sleep(max(0.05, guard.POLL - (time.monotonic() - start)))
    log.write("GUARD_ENDED", why=g.over or "guard-stop")


if __name__ == "__main__":
    main()
