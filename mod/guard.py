"""Separate safety process: puts the rods fully in when the plant leaves its limits.

    py -3.12 guard.py --live      (without --live it only reports what it would do)

Polls every 0.25 s, for time skips. Three bad readings in a row trip it. Failed reads are ignored: they neither count nor reset the count.
A stopped secondary pump must read so for 10 seconds, because the pump needs time to start. New alarms are written to the log.
Once tripped it stays tripped and keeps ordering 100 until that reads back, and again if anything lowers it.
The rods count as in only when all installed banks are. If a bank does not follow, it switches on the all-banks key through the mod.
Loops 1 and 2 are watched too, each only while one of its pumps is ordered to run or its generator is on the grid.
A file called guard-test makes it do one practice insertion without staying tripped.
"""
import json, os, sys, threading, time
import nuc
from nuc import num

TRIP, TEST, ALIVE = "guard-tripped", "guard-test", "guard-alive"
POLL = 0.25
PUMP_POLLS = 40
START_POLLS = 240  # a core pump of loop 1 or 2 may take this long to get up to speed
LINK_POLLS = 12  # banks that have not taken the order after this many polls are not linked
STATUS = "guard-status.json"  # its latest reading, so that others can see it reads properly


def last_seen(path, before):
    """The time in an alive file, or before if it can't be read just now: it is empty for a moment while its owner writes it. A missing file is nobody."""
    try:
        return max(before, float(path.read_text()))
    except FileNotFoundError:
        return -1e9
    except (OSError, ValueError):
        return before


def rods(r):
    """The least inserted rod bank, ordered or actual, or None."""
    known = [x for x in (num(r.get(n)) for n in ["RODS_POS_ORDERED", "RODS_POS_ACTUAL"] + nuc.BANKS_ORDERED[:nuc.installed(r)] + nuc.BANKS_ACTUAL) if x is not None]
    return min(known) if known else None


def problem(r):
    """What is outside the limits, or None. The rods matter only while they are not fully in."""
    if (rods(r) if rods(r) is not None else 100) >= 99.9:
        return None
    def over(name, limit):
        v = num(r.get(name))
        return f"{name} {v:g} is above {limit}" if v is not None and v > limit else None
    def under(name, limit):
        v = num(r.get(name))
        return f"{name} {v:g} is below {limit}" if v is not None and v < limit else None
    return (over("CORE_TEMP", 370) or over("CORE_PRESSURE", 215) or under("CORE_INTEGRITY", 100)
            or under("COOLANT_CORE_CIRCULATION_PUMP_2_SPEED", 40) or under("COOLANT_SEC_2_LIQUID_VOLUME", 22000))


def pump_stopped(r, i=2):
    """The secondary pump, which feeds the steam generator, was told to run and doesn't, with a hot core."""
    order, speed, temp = (num(r.get(n)) for n in (f"COOLANT_SEC_CIRCULATION_PUMP_{i}_ORDERED_SPEED", f"COOLANT_SEC_CIRCULATION_PUMP_{i}_SPEED", "CORE_TEMP"))
    if None in (order, speed, temp, rods(r)) or rods(r) >= 99.9 or temp < 200 or order < 1 or speed >= 1:
        return None
    return f"the secondary pump of loop {i + 1} is ordered to {order:g} but runs at {speed:g}"


def in_use(r, i):
    """Whether loop i + 1 has a pump ordered to run or its generator on the grid. The breaker reads True when it is open."""
    orders = [num(r.get(f"COOLANT_{c}_CIRCULATION_PUMP_{i}_ORDERED_SPEED")) or 0 for c in ("CORE", "SEC")]
    breaker = r.get(f"GENERATOR_{i}_BREAKER")
    return max(orders) >= 1 or breaker is not None and not nuc.is_true(breaker)


def core_pump_low(r, i):
    order, speed = (num(r.get(f"COOLANT_CORE_CIRCULATION_PUMP_{i}_{n}")) for n in ("ORDERED_SPEED", "SPEED"))
    limit = min(40, 0.8 * order) if order else 40
    return speed is not None and speed < limit and f"the core pump of loop {i + 1} runs at {speed:g}, below {limit:g}"


class Guard:
    def __init__(self, plant, log, folder):
        self.plant, self.log, self.folder = plant, log, folder
        self.bad, self.sent, self.polls = 0, False, 0
        self.stopped, self.alarms = [0, 0, 0], None
        self.low, self.ran = [0, 0], [False, False]
        self.waiting, self.linking = 0, None

    def loops(self, r):
        """What is wrong with a loop that is in use, once it has lasted long enough."""
        out = None
        for i in (0, 1, 2):
            pump = pump_stopped(r, i)
            self.stopped[i] = self.stopped[i] + 1 if pump else 0
            if self.stopped[i] >= PUMP_POLLS:
                out = out or pump
        for i in (0, 1):
            if not in_use(r, i) or rods(r) is None or rods(r) >= 99.9:
                self.low[i], self.ran[i] = 0, False
                continue
            low = core_pump_low(r, i)
            self.ran[i] = self.ran[i] or not low
            self.low[i] = self.low[i] + 1 if low else 0
            if low and (self.ran[i] or self.low[i] >= START_POLLS):
                out = out or low
            water = num(r.get(f"COOLANT_SEC_{i}_LIQUID_VOLUME"))
            if water is not None and water < 22000:
                out = out or f"the steam generator of loop {i + 1} holds {water:g}, below 22000"
        return out

    def link_banks(self):
        """In the background, because the polling must go on."""
        if self.linking and self.linking.is_alive():
            return
        self.linking = threading.Thread(target=self.press_key, daemon=True)
        self.linking.start()

    def press_key(self):
        try:
            self.plant.mod(nuc.ALL_BANKS, "on", 8)
        except Exception as e:
            self.log.write("guard_key_failed", error=f"{type(e).__name__}: {e}")

    def poll(self):
        trip, test = self.folder / TRIP, self.folder / TEST
        (self.folder / ALIVE).write_text(str(time.time()))
        try:
            r = self.plant.read()
        except nuc.Down as e:
            self.log.write("guard_read_failed", error=str(e))
            return
        if num(r.get("GAME_SIM_SPEED")) in (0, None):
            return  # paused: nothing changes and nothing may be sent
        alarms = str(r.get("ALARMS_ACTIVE") or "")
        if alarms != self.alarms:
            self.log.write("guard_alarms", alarms=alarms, before=self.alarms)
            self.alarms = alarms
        why, loops = problem(r), self.loops(r)
        why = why or loops
        self.polls += 1
        try:
            (self.folder / STATUS).write_text(json.dumps({"pid": os.getpid(), "t": time.time(), "polls": self.polls, "bad": self.bad, "why": why, "least_inserted_bank": min(nuc.banks(r) or [-1]), **{k: r.get(k) for k in (
                "TIME", "GAME_SIM_SPEED", "RODS_POS_ACTUAL", "CORE_TEMP", "CORE_PRESSURE", "CORE_INTEGRITY", "COOLANT_CORE_CIRCULATION_PUMP_2_SPEED", "COOLANT_SEC_2_LIQUID_VOLUME",
                "COOLANT_SEC_CIRCULATION_PUMP_2_SPEED", "ALARMS_ACTIVE")}}))
        except OSError:
            pass
        self.bad = self.bad + 1 if why else 0
        if why:
            self.log.write("guard_bad", count=self.bad, why=why)
        if self.bad >= 3 and not trip.exists():
            trip.write_text(why)  # first, so that the driver stops touching the rods
            self.log.write("GUARD_TRIPPED", why=why)
        if not trip.exists() and not test.exists():
            return
        each = nuc.banks(r, nuc.BANKS_ORDERED)
        ordered = min(each) if each else num(r.get("RODS_POS_ORDERED"))
        if ordered is None:  # blank in a new game
            ordered = num(r.get("RODS_POS_ACTUAL"))
        if ordered is not None and ordered >= 100:
            if self.sent:
                self.log.write("guard_rods_ordered_in", actual=r.get("RODS_POS_ACTUAL"))
            self.sent, self.waiting = False, 0
            test.unlink(missing_ok=True)
            return
        self.waiting += 1
        if self.waiting >= LINK_POLLS and self.waiting % LINK_POLLS == 0:
            self.log.write("GUARD_BANKS_DO_NOT_FOLLOW", ordered=each)
            self.link_banks()
        try:
            self.sent = True
            self.plant.post("RODS_ALL_POS_ORDERED", "100")
        except (nuc.Down, RuntimeError) as e:
            self.log.write("guard_command_failed", error=str(e))


def main():
    live = "--live" in sys.argv
    log = nuc.Log(nuc.ROOT / "guard-log.jsonl")
    guard = Guard(nuc.Plant(log, live=live), log, nuc.ROOT)
    log.write("guard_start", live=live, tripped=(nuc.ROOT / TRIP).exists())
    try:
        if nuc.banks(guard.plant.read()) is None:
            log.write("GUARD_CANNOT_READ_ROD_BANKS")
    except nuc.Down as e:
        log.write("guard_read_failed", error=str(e))
    while True:
        start = time.monotonic()
        try:
            guard.poll()
        except Exception as e:  # a guard must not die of one bad answer
            log.write("guard_error", error=f"{type(e).__name__}: {e}")
        time.sleep(max(0.05, POLL - (time.monotonic() - start)))


if __name__ == "__main__":
    main()
