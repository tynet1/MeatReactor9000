"""Holds the running plant and raises electrical output by moving steam from the bypass to turbine 3.

    py -3.12 power.py          shows what it would hold; sends nothing
    py -3.12 power.py --live   runs (guard.py --live must already be running)

Never moves the core pump. Moves the rods 0.2 point at a time (a whole point is worth about 40 C at power) between ROD_OUT and ROD_IN, only to keep the core level. A file called hold stops further steps; a file called stop stops all commands.
A step is +1 on the main steam valve and -1 on the bypass, and needs a fresh generator condition from a read-only scan.
A stop point goes back one step and holds.
"""
import collections, json, os, sys, time
import drive, guard, nuc
from drive import clamp
from nuc import is_true, num

EXTRA = ["RES_ABSORPTION_CAPACITY_MW", "RES_EFFECTIVELY_DERIVED_ENERGY_MW", "RESISTOR_BANKS_JSON"]
FROZEN = "power-frozen"  # written when the plant state jumps (a reload); no commands until it is removed
ROD_OUT, ROD_IN, ROD_STEP, ROD_SETTLE = 92.1, 95, 0.2, 240  # how far the rods may go each way, and seconds of plant time between moves
TOP = 43.0  # MW, the most to make: 7% gives about 41.5
BANK_MAX, BANK_HOT = 25.0, 50.0  # MW into the bank, and its temperature: above that, output goes below demand in one move
STEP, SETTLE, MARGIN = 1, 60, 8  # valve %, seconds, MW below demand plus what the bank can take


class Condition:
    """Generator 3 condition, from the ControlExplorer plugin's read-only scan of that one component."""
    PATTERN = "/GE_Generador03/TurbinaElectrica$"

    def __init__(self, folder=nuc.MOD_DIR.parent / "ControlExplorer"):
        self.folder, self.seen = folder, set()

    def ask(self):
        if (self.folder / "request.txt").exists():
            return False
        self.seen = {f.name for f in self.folder.glob("scan-*.tsv")}
        (self.folder / "request.tmp").write_text(self.PATTERN, encoding="ascii")
        os.replace(self.folder / "request.tmp", self.folder / "request.txt")
        return True

    def answer(self):
        for f in self.folder.glob("scan-*.tsv"):
            if f.name not in self.seen:
                for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
                    c = line.split("\t")
                    if len(c) > 5 and c[0].endswith("/GE_Generador03") and c[2:4] == ["TurbinaElectrica", "Integridad"]:
                        return num(c[5])
        return None


class Power(drive.Driver):
    def __init__(self, plant, log, folder):
        super().__init__(plant, log, folder)
        self.fed, self.want_feed, self.rods = True, None, "hold"
        self.target = self.base = self.bypass = None
        self.since, self.next_trim_bypass, self.bad, self.holding, self.tripped = 0.0, 0.0, 0, False, False
        self.seen_alarms = None
        self.next_fine, self.no_raise = 0.0, False
        self.rod_try, self.steam_ok = None, 0.0
        self.plan, self.bank_ref, self.bank_lost, self.bank_clear = True, 0.0, False, 0.0
        self.logged, self.steams = 0.0, collections.deque()
        self.history, self.rod_target, self.rod_since, self.rod_level = collections.deque(), None, 0.0, 0.0
        self.condition, self.asked, self.next_ask, self.cond, self.cond_at, self.cond_why = Condition(), None, 0.0, None, None, None

    def slope(self, seconds):
        """Core temperature change in C per minute of plant running over the last seconds, or None. Averages both ends: the reading is noisy."""
        h = [x for x in self.history if x[0] >= self.now - seconds]
        if len(h) < 8 or h[-1][0] - h[0][0] < 0.8 * seconds:
            return None
        n = max(1, len(h) // 5)
        mean = lambda part, i: sum(x[i] for x in part) / len(part)
        return (mean(h[-n:], 1) - mean(h[:n], 1)) / (mean(h[-n:], 0) - mean(h[:n], 0)) * 60

    def do_rods_hold(self):
        """Keeps the core near 305 to 318 C against the slow loss of reactivity. Out: only when cool, not rising, settled. In: at once when it runs up."""
        temp, pressure, rods = self.v("CORE_TEMP"), self.v("CORE_PRESSURE"), self.v("RODS_POS_ACTUAL")
        if None in (temp, pressure, rods) or (self.folder / guard.TRIP).exists():
            return
        self.history.append((self.now, temp))
        while self.history[0][0] < self.now - 200:
            self.history.popleft()
        if self.rod_target is None:
            self.rod_target, self.rod_since = rods, self.now - ROD_SETTLE + 90
        age, fast, slow = self.now - self.rod_since, self.slope(10), self.slope(100)
        new, why = self.rod_target, None
        if rods < self.rod_target - 0.5 and self.rod_target % 1 and age >= 1:  # it took the fraction as a whole point
            (self.folder / "rods-hold").write_text("fractions are cut off")
            new, why = float(int(self.rod_target) + 1), "fraction cut off"
        elif rods > self.rod_target + 0.15 and self.rod_target % 1 and age >= 40:
            (self.folder / "rods-hold").write_text("fractions are ignored")
            new, why = float(round(rods)), "fraction ignored"
        steam = self.v("COOLANT_SEC_2_PRESSURE")
        self.steam_ok = self.steam_ok if steam is not None and 60 <= steam <= 65 else self.now  # since when steam has been steady
        if why:
            pass
        elif self.rod_try and temp > self.rod_try[1] + 10:  # more than expected from the last outward move
            new, why, self.rod_try = self.rod_try[0], "rose more than 10 C", None
            (self.folder / "rods-hold").write_text("the core rose more than 10 C after an outward move")
        elif rods < 99 and age >= 8 and (temp > 330 or pressure > 180 or (fast is not None and fast > 30)):
            new, why = min(100, int(self.rod_target + 1e-6) + 1), "running up"  # to the next whole point in
        elif age >= ROD_SETTLE and slow is not None:
            if temp > 318 and slow > -0.5 and self.rod_target < ROD_IN:
                new, why = round(self.rod_target + ROD_STEP, 1), "warm"
            elif (temp < 306 and slow < 0.3 and not self.tripped and not (self.folder / "rods-hold").exists()
                  and self.v("GAME_SIM_SPEED") == 1 and self.now - self.steam_ok >= 40):  # outward only at normal speed and with steady steam
                if self.rod_target - ROD_STEP >= ROD_OUT:
                    new, why = round(self.rod_target - ROD_STEP, 1), "cool"
                    self.rod_try = (self.rod_target, temp)
                    if (self.folder / "rods-one-try").exists():
                        (self.folder / "rods-hold").write_text("one outward move made")
                else:
                    self.tell("RODS_AT_LIMIT", rods=rods, core=round(temp, 1), slope=round(slow, 2))
        if why:
            self.log.write("ROD_MOVE", to=new, why=why, core=round(temp, 1), per_minute=None if slow is None else round(slow, 2), bypass=self.v("STEAM_TURBINE_2_BYPASS_ACTUAL"))
            self.rod_target, self.rod_since = new, self.now
        self.set_rods(self.rod_target)

    def do_condition(self):
        """One scan about 50 s after every step while raising, otherwise every 5 min of real time: a scan makes the game hitch."""
        speed = max(1, self.v("GAME_SIM_SPEED") or 1)
        if self.asked is not None:
            value = self.condition.answer()
            if value is None:
                if self.now - self.asked > 45 * speed:
                    self.asked, self.next_ask = None, self.now + 30
                    self.tell("NO_GENERATOR_CONDITION")
                return
            rate = None if self.cond is None else (self.cond - value) / max(0.5, (self.asked - self.cond_at) / 60)
            self.cond, self.cond_at, self.asked = value, self.asked, None
            self.cond_why = f"generator condition falling {rate:.2f} a minute" if rate is not None and rate > 0.6 else None
            self.log.write("condition", value=round(value, 2), per_minute=None if rate is None else round(rate, 2))
        elif self.now >= self.next_ask and (self.cond_at is None or self.now - self.cond_at >= 300 * speed
                                            or not self.holding and self.now - self.since >= 50 > self.cond_at - self.since):
            if self.condition.ask():
                self.asked = self.now

    def bank_temp(self):
        try:
            return max(b["Temperature"] for b in json.loads(self.r["RESISTOR_BANKS_JSON"])["resistors"].values())
        except (KeyError, TypeError, ValueError):
            return None

    def room(self):
        """MW that may still be added, or None when a reading is missing."""
        made, demand, bank = self.v("GENERATOR_2_KW"), self.v("POWER_DEMAND_MW"), self.v("RES_ABSORPTION_CAPACITY_MW")
        if None in (made, demand, bank) or not is_true(self.r.get("RESISTOR_BANK_01_SWITCH")):
            return None
        return demand + bank - made / 1000

    def problem(self):
        def over(name, limit): v = self.v(name); return f"{name} {v:g} above {limit}" if v is not None and v > limit else None
        def under(name, limit): v = self.v(name); return f"{name} {v:g} below {limit}" if v is not None and v < limit else None
        alarms, temp, room = str(self.r.get("ALARMS_ACTIVE") or ""), self.bank_temp(), self.room()
        return (over("CORE_TEMP", 345) or over("CORE_PRESSURE", 185) or over("COOLANT_SEC_2_PRESSURE", 75) or over("CONDENSER_PRESSURE", 0.15)
                or under("CORE_INTEGRITY", 100) or under("COOLANT_SEC_2_LIQUID_VOLUME", 30000) or over("COOLANT_SEC_2_LIQUID_VOLUME", 39000) or self.cond_why
                or (f"new alarm {alarms}" if set(alarms.split(",")) - set((self.seen_alarms or "").split(",")) - {""} else None)
                or (f"bank temperature {temp:g}" if temp is not None and temp > 150 else None)
                or (f"only {room:.1f} MW of room" if room is not None and room < 3 and not self.plan else None))

    def follow_plan(self, made, demand, valve, steam):
        """The highest whole valve step within TOP, demand and what the bank may take. Up one step a minute; down at once.

        Tried in run 2: the valve ignores decimals, and steam pressure adds only about 0.07 MW per bar at valve 3."""
        cap, heat = self.v("RES_ABSORPTION_CAPACITY_MW") or 0, self.bank_temp() or 0
        if not is_true(self.r.get("RESISTOR_BANK_01_SWITCH")) or not is_true(self.r.get("RESISTOR_BANKS_MAIN_SWITCH")):
            cap = 0
        if self.bank_ref and not self.bank_lost and (cap < self.bank_ref - 0.5 or heat > BANK_HOT):
            self.bank_lost = True  # stays so until this script is started again
            self.log.write("BANK_TROUBLE_below_demand", capacity=cap, was=self.bank_ref, temperature=round(heat, 1), mw=round(made, 2), demand=demand)
        if heat <= BANK_HOT:
            self.bank_ref = max(self.bank_ref, cap)
        clear = "RESISTOR" not in str(self.r.get("ALARMS_ACTIVE") or "")
        self.bank_clear = self.bank_clear if clear and cap else self.now  # since when it has had capacity and no alarm
        trusted = self.now - self.bank_clear >= 30 or self.target * made / valve > demand if valve > 0 else False
        bank = 0 if self.bank_lost or not clear or not trusted else min(BANK_MAX, cap / 2, self.bank_ref / 2)
        if made <= 0 or valve <= 0 or self.now < self.next_fine or abs(valve - self.target) > 0.1:
            if not (self.bank_lost and self.target > 0 and made > demand and valve > 0):
                return
        old, per_step = self.target, made / valve
        limit = min(TOP, demand + bank)
        if made > limit - 0.2:
            self.target = max(0, min(int(old) - 1, int((limit - 0.5) / per_step)))
        elif steam < 58 and old > 3:
            self.target, self.no_raise = old - 1, True
            self.log.write("NOT_ENOUGH_STEAM", steam=round(steam, 1), bypass=self.bypass)
        elif (made + per_step * 1.01 < limit - 0.5 and not self.no_raise and self.v("GAME_SIM_SPEED") == 1 and 60 <= steam <= 66
              and self.now - self.since >= SETTLE and self.guard_ok() and not (self.folder / "no-climb").exists()):
            self.target = old + 1
        if self.target != old:
            self.since, self.next_fine = self.now, self.now + 6
            self.bypass = clamp(self.bypass + old - self.target, 0, 60)
            self.base = min(self.base, self.target)
            self.log.write("TRIM_VALVE", valve=self.target, mw=round(made, 2), demand=demand, bank_mw=self.v("RES_EFFECTIVELY_DERIVED_ENERGY_MW"), capacity=cap, bank_temp=round(heat, 1), steam=round(steam, 1), bypass=self.bypass)

    def guard_ok(self):
        try:
            return self.wall() - float((self.folder / guard.ALIVE).read_text()) < 15 and not (self.folder / guard.TRIP).exists()
        except (OSError, ValueError):
            return False

    def do_power(self):
        valve, bypass, steam = self.v("MSCV_2_OPENING_ACTUAL"), self.v("STEAM_TURBINE_2_BYPASS_ACTUAL"), self.v("COOLANT_SEC_2_PRESSURE")
        if None in (valve, bypass, steam):
            return
        if self.target is None:
            self.target = self.base = valve
            self.bypass, self.want_feed, self.seen_alarms = bypass, self.v("COOLANT_SEC_CIRCULATION_PUMP_2_ORDERED_SPEED"), str(self.r.get("ALARMS_ACTIVE") or "")
            self.log.write("hold_start", valve=valve, bypass=bypass, feed=self.want_feed, room=self.room())
        if not self.tripped and is_true(self.r.get("GENERATOR_2_BREAKER")):  # True: open, so nothing holds the speed
            self.tripped = self.holding = True
            self.bypass = min(60, bypass + valve)
            self.target = 0
            self.log.write("BREAKER_OPENED_valve_shut", rpm=self.v("STEAM_TURBINE_2_RPM"))
        made, demand = self.v("GENERATOR_2_KW"), self.v("POWER_DEMAND_MW")
        if self.plan and None not in (made, demand) and not self.tripped:
            self.holding = True
            self.follow_plan(made / 1000, demand, valve, steam)
        why = self.problem()
        self.bad = self.bad + 1 if why else 0
        if self.bad == 2 and not self.tripped:
            back = max(self.base, self.target - STEP)
            self.bypass += self.target - back
            self.no_raise = True
            self.target, self.holding, self.since, self.cond_why = back, True, self.now, None
            self.log.write("STOP_POINT", why=why, valve=back, alarms=self.r.get("ALARMS_ACTIVE"))
        elif self.bad > 30 and not self.tripped:  # still bad after going back: keep going back
            self.bad = 0
        self.steams.append((self.now, steam))
        while self.steams[0][0] < self.now - 20:
            self.steams.popleft()
        if self.now >= self.next_trim_bypass:  # keeps steam near 63 bar, looking 40 s ahead so that it does not swing
            t0, p0 = self.steams[0]
            trend = (steam - p0) / (self.now - t0) if self.now - t0 >= 5 else 0.0
            off = steam - 63 + 40 * trend
            self.next_trim_bypass = self.now + (15 if abs(off) < 3 else 5)
            if abs(off) > 1.5:
                self.bypass = clamp(self.bypass + (1 if off > 0 else -1) * min(3, max(1, int(abs(off) / 3))), 0, 60)
        self.order("MSCV_2_OPENING_ORDERED", self.target, self.near("MSCV_2_OPENING_ACTUAL", self.target), every=10)
        self.order("STEAM_TURBINE_2_BYPASS_ORDERED", self.bypass, self.near("STEAM_TURBINE_2_BYPASS_ACTUAL", self.bypass), every=10)
        if self.holding or why or self.now - self.since < SETTLE or (self.folder / "hold").exists():
            return
        try:
            alive = self.wall() - float((self.folder / guard.ALIVE).read_text()) < 15 and not (self.folder / guard.TRIP).exists()
        except (OSError, ValueError):
            alive = False
        if not alive:
            self.tell("GUARD_NOT_OK_no_more_steps")
            return
        if self.cond_at is None or self.cond_at - self.since < 50:
            return  # the condition reading for this level is still to come
        made, room = self.v("GENERATOR_2_KW"), self.room()
        if room is None or not valve or not 60 <= steam <= 66 or self.bypass < STEP or abs(valve - self.target) > 0.6:
            self.tell("waiting_to_step", steam=steam, room=room, bypass=self.bypass)
            return
        gain = made / 1000 / valve * STEP
        if room - gain < MARGIN:
            self.tell("AT_CEILING", mw=round(made / 1000, 1), room=round(room, 1))
            return
        self.log.write("power_step", from_valve=self.target, mw=round(made / 1000, 1), room=round(room, 1), steam=round(steam, 1), core=round(self.v("CORE_TEMP"), 1),
                       pressure=round(self.v("CORE_PRESSURE"), 1), bank_mw=self.v("RES_EFFECTIVELY_DERIVED_ENERGY_MW"), bank_temp=self.bank_temp(), condition=self.cond, alarms=self.r.get("ALARMS_ACTIVE"))
        self.target += STEP
        self.bypass -= STEP
        self.since = self.now

    def jumped(self, old, speed):
        """What changed too much between two readings to be the same plant running on, or None."""
        def moved(name, limit):
            a, b = num(old.get(name)), self.v(name)
            return f"{name} {a:g} to {b:g}" if None not in (a, b) and abs(b - a) > limit else None
        a, b = num(old.get("TIME_STAMP")), self.v("TIME_STAMP")
        if None not in (a, b) and not -0.5 <= b - a <= 10 * max(1, speed or 1):
            return f"plant time {a:g} to {b:g}"
        return moved("CORE_TEMP", 15) or moved("CORE_PRESSURE", 25) or ((self.v("RODS_POS_ACTUAL") or 0) < (num(old.get("RODS_POS_ACTUAL")) or 0) and moved("RODS_POS_ACTUAL", 3)) or moved("COOLANT_SEC_2_LIQUID_VOLUME", 3000)

    def tick(self, dt):
        if (self.folder / FROZEN).exists():
            self.tell("FROZEN_no_commands")
            return
        old = self.r
        if (self.folder / "stop").exists():
            self.tell("STOPPED_by_stop_file")
            return
        try:
            self.r = self.plant.read(nuc.NAMES + EXTRA)
        except nuc.Down as e:
            self.log.write("read_failed", error=str(e))
            self.lost = getattr(self, "lost", 0) + 1
            return
        gone, self.lost = getattr(self, "lost", 0), 0
        why = self.jumped(old, self.v("GAME_SIM_SPEED")) if old else None
        if gone >= 5:
            why = why or f"webserver was away for {gone} readings"
        if why:
            (self.folder / FROZEN).write_text(why)
            self.log.write("STATE_JUMPED_frozen", why=why)
            return
        if self.wall() - self.logged >= 0.9:  # faster ticks at higher speeds need not all be stored
            self.logged = self.wall()
            self.log.write("reading", quiet=True, now=round(self.now, 1), rods_step=f"valve{self.target}", vacuum="hold" if self.holding else "raise", **self.r)
        speed = self.v("GAME_SIM_SPEED")
        if not speed:
            self.tell("PAUSED")
            return
        self.now += dt * speed
        for part in (self.do_rods_hold, self.do_condition, self.do_power, self.do_feedwater):
            try:
                part()
            except (nuc.Down, OSError) as e:
                self.log.write("command_failed", error=str(e))


def main():
    live = "--live" in sys.argv
    log = nuc.Log(nuc.ROOT / f"drive-log-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-power.jsonl") if live else None
    plant = nuc.Plant(log, live=live)
    if not live:
        r = plant.read(nuc.NAMES + EXTRA)
        print({k: r.get(k) for k in EXTRA + ["MSCV_2_OPENING_ACTUAL", "STEAM_TURBINE_2_BYPASS_ACTUAL", "GENERATOR_2_KW", "POWER_DEMAND_MW"]})
        return
    power, last = Power(plant, log, nuc.ROOT), time.monotonic()
    while True:
        t = time.monotonic()
        power.tick(min(t - last, 5))
        last = t
        time.sleep(max(0.05, 1 / clamp(power.v("GAME_SIM_SPEED") or 1, 1, 10) - (time.monotonic() - t)))  # one look per second of plant running


if __name__ == "__main__":
    main()
