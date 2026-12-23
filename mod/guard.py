"""Separate safety process: puts the rods fully in when the plant leaves its limits.

    py -3.12 guard.py --live      (without --live it only reports what it would do)

Polls every 0.25 s, for time skips. Three bad readings in a row trip it. Failed reads are ignored: they neither count nor reset the count.
A stopped secondary pump must read so for 10 seconds, because the pump needs time to start. New alarms are written to the log.
Once tripped it stays tripped and keeps ordering 100 until that reads back, and again if anything lowers it.
A file called guard-test makes it do one practice insertion without staying tripped.
"""
import json, os, sys, time
import nuc
from nuc import num

TRIP, TEST, ALIVE = "guard-tripped", "guard-test", "guard-alive"
POLL = 0.25
PUMP_POLLS = 40
STATUS = "guard-status.json"  # its latest reading, so that others can see it reads properly


def problem(r):
    """What is outside the limits, or None. The rods matter only while they are not fully in."""
    rods = [num(r.get("RODS_POS_ORDERED")), num(r.get("RODS_POS_ACTUAL"))]
    if not any(x is not None and x < 99.9 for x in rods):
        return None
    def over(name, limit):
        v = num(r.get(name))
        return f"{name} {v:g} is above {limit}" if v is not None and v > limit else None
    def under(name, limit):
        v = num(r.get(name))
        return f"{name} {v:g} is below {limit}" if v is not None and v < limit else None
    return (over("CORE_TEMP", 370) or over("CORE_PRESSURE", 215) or under("CORE_INTEGRITY", 100)
            or under("COOLANT_CORE_CIRCULATION_PUMP_2_SPEED", 40) or under("COOLANT_SEC_2_LIQUID_VOLUME", 22000))


def pump_stopped(r):
    """The secondary pump, which feeds the steam generator, was told to run and doesn't, with a hot core."""
    order, speed, temp, rods = (num(r.get(n)) for n in ("COOLANT_SEC_CIRCULATION_PUMP_2_ORDERED_SPEED", "COOLANT_SEC_CIRCULATION_PUMP_2_SPEED", "CORE_TEMP", "RODS_POS_ACTUAL"))
    if None in (order, speed, temp, rods) or rods >= 99.9 or temp < 200 or order < 1 or speed >= 1:
        return None
    return f"the secondary pump is ordered to {order:g} but runs at {speed:g}"


class Guard:
    def __init__(self, plant, log, folder):
        self.plant, self.log, self.folder = plant, log, folder
        self.bad, self.sent, self.polls = 0, False, 0
        self.stopped, self.alarms = 0, None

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
        why, pump = problem(r), pump_stopped(r)
        self.stopped = self.stopped + 1 if pump else 0
        if self.stopped >= PUMP_POLLS:
            why = why or pump
        self.polls += 1
        try:
            (self.folder / STATUS).write_text(json.dumps({"pid": os.getpid(), "t": time.time(), "polls": self.polls, "bad": self.bad, "why": why, **{k: r.get(k) for k in (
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
        ordered = num(r.get("RODS_POS_ORDERED"))
        if ordered is None:  # blank in a new game
            ordered = num(r.get("RODS_POS_ACTUAL"))
        if ordered is not None and ordered >= 100:
            if self.sent:
                self.log.write("guard_rods_ordered_in", actual=r.get("RODS_POS_ACTUAL"))
            self.sent = False
            test.unlink(missing_ok=True)
            return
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
    while True:
        start = time.monotonic()
        try:
            guard.poll()
        except Exception as e:  # a guard must not die of one bad answer
            log.write("guard_error", error=f"{type(e).__name__}: {e}")
        time.sleep(max(0.05, POLL - (time.monotonic() - start)))


if __name__ == "__main__":
    main()
