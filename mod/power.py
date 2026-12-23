"""Brings the running plant to a target output and holds it there: rods, bypass, feedwater and steam valve together.

    py -3.12 power.py 40          shows what it would do; sends nothing
    py -3.12 power.py 40 --live   runs until stopped (guard.py --live must already be running)

Only loop 3, with breaker 3 closed. It works at normal game speed and waits at any other. A file called stop ends it.
The rods keep the core near 305 C, the bypass keeps steam near 60 bar, the feedwater follows the steam, and the main steam
valve sets the output, one percent a minute. When something leaves its limits it backs off to BACK_OFF_VALVE and stays
there: it keeps the plant level, but doesn't climb or pull rods until it is restarted.
"""
import collections, json, sys, time
import guard, nuc
from nuc import is_true, num

EXTRA = ["RES_ABSORPTION_CAPACITY_MW", "RES_EFFECTIVELY_DERIVED_ENERGY_MW", "RESISTOR_BANKS_JSON"]
RODS, FEED = "RODS_ALL_POS_ORDERED", "COOLANT_SEC_CIRCULATION_PUMP_2_ORDERED_SPEED"
BYPASS, VALVE = "STEAM_TURBINE_2_BYPASS_ORDERED", "MSCV_2_OPENING_ORDERED"
ROD_OUT_LIMIT = 90.0
STEAM = 60.0  # bar
WATER = 36000  # L in the steam generator
BANK_MAX, BANK_HOT = 25.0, 50.0  # MW into the bank, and its temperature. It burned out at about 74 MW
VALVE_LIMIT, BACK_OFF_VALVE = 7, 3  # percent; about 5.9 MW each
FEED_PER_FLOW = 0.6  # flow per percent of pump speed


def clamp(v, low, high):
    return max(low, min(high, v))


class Power:
    def __init__(self, plant, log, folder, target, wall=time.time):
        self.plant, self.log, self.folder, self.target, self.wall = plant, log, folder, target, wall
        self.history = collections.deque()
        self.rods = self.bypass = self.valve = self.feed = None  # what it last ordered
        self.rods_at = self.bypass_at = self.valve_at = self.feed_at = self.rods_resent = self.valve_resent = float("-inf")
        self.over_bank_since = self.backed_off = self.stamp = None
        self.shown = float("-inf")
        self.guard_seen = wall()  # gives the guard 15 s to show itself
        self.reached = False

    def change(self, i, seconds):
        """How much reading i of the history moved over the last seconds, or None if they aren't covered yet."""
        now = self.history[-1][0]
        old = [h for h in self.history if now - h[0] >= seconds * 0.9]
        return self.history[-1][i] - old[-1][i] if old else None

    def order(self, name, value):
        try:
            self.plant.post(name, f"{value:g}")
        except (nuc.Down, RuntimeError) as e:
            self.log.write("command_failed", name=name, value=value, error=str(e))

    def back_off(self, why):
        if self.backed_off is None:
            self.backed_off = why
            self.log.write("BACKED_OFF", why=why)

    def tick(self):
        """Reads once and orders what is needed. Returns False when it is time to end."""
        t = self.wall()
        if (self.folder / "stop").exists():
            self.log.write("stopped_by_file")
            return False
        if (self.folder / guard.TRIP).exists():
            self.log.write("guard_has_tripped")
            return False
        try:
            r = self.plant.read(nuc.NAMES + EXTRA)
        except nuc.Down as e:
            self.log.write("read_failed", error=str(e))
            return True
        v = lambda name: num(r.get(name))
        if v("GAME_SIM_SPEED") != 1:
            self.history.clear()  # the times would not match the plant's
            return True
        core, steam, water = v("CORE_TEMP"), v("COOLANT_SEC_2_PRESSURE"), v("COOLANT_SEC_2_LIQUID_VOLUME")
        rods, bypass, valve, pump = v("RODS_POS_ACTUAL"), v("STEAM_TURBINE_2_BYPASS_ACTUAL"), v("MSCV_2_OPENING_ACTUAL"), v("COOLANT_SEC_CIRCULATION_PUMP_2_SPEED")
        flow, made, capacity = v("STEAM_GEN_2_OUTLET"), v("GENERATOR_2_KW"), v("RES_ABSORPTION_CAPACITY_MW")
        if None in (core, steam, water, rods, bypass, valve, pump, flow, made, capacity):
            self.log.write("reading_missing")
            return True
        stamp = v("TIME_STAMP")
        if self.stamp is not None and stamp is not None and stamp < self.stamp:
            self.log.write("another_save_was_loaded")
            return False
        self.stamp = stamp if stamp is not None else self.stamp
        made /= 1000
        taken = v("RES_EFFECTIVELY_DERIVED_ENERGY_MW") or 0.0
        if self.rods is None:
            self.rods, self.bypass, self.valve, self.feed = rods, round(bypass), round(valve), round(pump)
            self.valve_at = self.rods_at = t
            self.capacity = capacity
        self.history.append((t, core, steam))
        while t - self.history[0][0] > 65:
            self.history.popleft()

        why = self.outside(r, t, rods, water, steam, capacity)
        if why:
            self.back_off(why)
        self.move_rods(t, core, rods, r)
        self.move_feed(t, water, flow, pump)
        self.move_bypass(t, steam)
        self.move_valve(t, core, steam, valve, made, taken, v("POWER_DEMAND_MW"), capacity)

        if t - self.shown >= 60:
            self.shown = t
            self.log.write("state", plant=r.get("TIME"), mw=round(made, 1), into_bank=round(taken, 1), core=round(core, 1), steam=round(steam, 1),
                           water=round(water), rods=rods, valve=valve, bypass=bypass, feed=pump, alarms=r.get("ALARMS_ACTIVE"))
        if not self.reached and self.near_target(made):
            self.reached = True
            self.log.write("AT_TARGET", mw=round(made, 1))
        return True

    def near_target(self, made):
        return abs(made - self.target) <= 3

    def outside(self, r, t, rods, water, steam, capacity):
        v = lambda name: num(r.get(name))
        try:
            banks = json.loads(r.get("RESISTOR_BANKS_JSON") or "{}").get("resistors", {}).values()
            hot = max((num(b.get("Temperature")) or 0 for b in banks), default=0)
        except (ValueError, AttributeError):
            hot = 0
        try:
            self.guard_seen = float((self.folder / guard.ALIVE).read_text())
        except (OSError, ValueError):
            pass  # the guard may be writing it this moment
        guarded = t - self.guard_seen < 15
        self.capacity = max(self.capacity, capacity)
        checks = (
            (bool(r.get("ALARMS_ACTIVE")), f"alarm: {r.get('ALARMS_ACTIVE')}"),
            (not 30000 <= water <= 39000, f"steam generator water {water:.0f}"),
            (steam > 75, f"steam {steam:.1f}"),
            ((v("CORE_PRESSURE") or 0) > 185, "core pressure"),
            ((v("CONDENSER_PRESSURE") or 0) > 0.15, "condenser pressure"),
            ((v("CORE_INTEGRITY") or 100) < 100, "core integrity"),
            (capacity < self.capacity - 0.5, f"bank capacity {capacity:g}"),
            (hot > BANK_HOT, f"bank at {hot:.0f} C"),
            (is_true(r.get("GENERATOR_2_BREAKER")), "breaker 3 is open"),  # it reads true when open
            (not guarded, "guard.py is not running"),
            (t - self.rods_at > 25 and abs(rods - self.rods) > 0.06, "the rods are not where they were ordered"),
        )
        return next((text for bad, text in checks if bad), None)

    def move_rods(self, t, core, rods, r={}):
        d30, d15, d3 = self.change(1, 30), self.change(1, 15), self.change(1, 3)
        since = t - self.rods_at
        if since > 12 and abs(rods - self.rods) > 0.06 and t - self.rods_resent > 12:  # the order may have been lost
            self.rods_resent = t
            self.order(RODS, self.rods)
        back = 0
        if core > 330 and since > 5:
            back = 1.0
        elif d3 is not None and d3 > 6 and since > 5:
            back = 0.5
        elif core > 315 and (d30 or 0) > -0.5 and since > 30:
            back = round(0.5 / nuc.blocks(r), 2)
        elif core > 295 and d15 is not None and d15 > 0 and core + 2 * d15 > 320 and since > 30:
            back = 0.3
        if back:
            self.set_rods(t, min(100.0, self.rods + back), core)
            return
        # Out only when the core isn't warming by itself: one point can be worth more than 30 C.
        if self.backed_off or since < 30 or d15 is None or (d30 is not None and d30 >= 1):
            return
        ahead = core + 2 * d15
        out = 0.5 if ahead < 290 else 0.3 if ahead < 300 else 0.1 if ahead < 305 else 0
        limit = nuc.out_limit(r, ROD_OUT_LIMIT)
        if out and self.rods > limit:
            self.set_rods(t, round(max(limit, self.rods - out / nuc.blocks(r)), 2), core)

    def set_rods(self, t, to, core):
        to = round(to, 1)
        self.log.write("rods", before=self.rods, to=to, core=round(core, 1))
        self.rods, self.rods_at = to, t
        self.order(RODS, to)

    def move_feed(self, t, water, flow, pump):
        if t - self.feed_at < 15:
            return
        if self.feed_at > float("-inf") and t - self.feed_at > 60 and pump < self.feed - 2:
            self.back_off(f"the secondary pump runs at {pump:g}, ordered {self.feed:g}")
        want = round(clamp(flow / FEED_PER_FLOW * (1 + clamp((WATER - water) / 6000, -0.4, 0.4)), 4, 45))
        if want != self.feed:
            self.feed, self.feed_at = want, t
            self.order(FEED, want)

    def move_bypass(self, t, steam):
        rise = self.change(2, 30)
        if t - self.bypass_at < 5 or rise is None:
            return
        off = steam - STEAM + rise
        if abs(off) > 1:
            step = clamp(int(abs(off) / 2), 1, 3)
            to = clamp(self.bypass + (step if off > 0 else -step), 0, 40)
            if to != self.bypass:
                self.bypass, self.bypass_at = to, t
                self.order(BYPASS, to)

    def move_valve(self, t, core, steam, valve, made, taken, demand, capacity):
        if taken <= BANK_MAX:
            self.over_bank_since = None
        elif self.over_bank_since is None:
            self.over_bank_since = t
        if abs(valve - self.valve) >= 0.1:  # still moving, or the order was lost
            if t - self.valve_at > 15 and t - self.valve_resent > 15:
                self.valve_resent = t
                self.order(VALVE, self.valve)
            return
        each = made / valve if valve >= 1 else 6.0  # MW for one percent
        since = t - self.valve_at
        too_much = self.over_bank_since is not None and t - self.over_bank_since > 12
        if self.valve > BACK_OFF_VALVE and since > 8 and (self.backed_off or too_much or steam < 56 or (since > 60 and made - each / 2 > self.target)):
            self.set_valve(t, self.valve - 1, made)
        elif (not self.backed_off and since >= 60 and self.valve < VALVE_LIMIT and core >= 295 and steam >= STEAM - 1
              and (self.change(2, 30) or 0) > -0.7 and made + each / 2 < self.target and taken + each <= BANK_MAX
              and demand is not None and made + each - demand <= capacity):  # a bank that is off takes nothing
            self.set_valve(t, self.valve + 1, made)

    def set_valve(self, t, to, made):
        self.log.write("steam_valve", before=self.valve, to=to, mw=round(made, 1))
        if to > self.valve and self.bypass > 0:  # the turbine takes the steam that the bypass let past
            self.bypass, self.bypass_at = self.bypass - 1, t
            self.order(BYPASS, self.bypass)
        self.valve, self.valve_at = to, t
        self.order(VALVE, to)


def main():
    numbers = [num(a) for a in sys.argv[1:] if num(a) is not None]
    if len(numbers) != 1 or not 15 <= numbers[0] <= 42:
        sys.exit("give the output to reach in MW, 15 to 42")
    log = nuc.Log(nuc.ROOT / "power-log.jsonl")
    live = "--live" in sys.argv
    power = Power(nuc.Plant(log, live=live), log, nuc.ROOT, numbers[0])
    log.write("power_start", live=live, target=numbers[0])
    while power.tick():
        time.sleep(0.8)


if __name__ == "__main__":
    main()
