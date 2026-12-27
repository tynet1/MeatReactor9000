"""Guard for autopilot.py, which starts it: a separate process that keeps watching when the autopilot crashes.

    py -3.12 autoguard.py --live      (without --live it only reports)

Outside its limits it trips: rods in, 1x, external power on, main steam valves shut with the bypasses taking over, and each breaker open
once its turbine makes no more power. It also acts without a trip: a turbine that slows down with its breaker closed is taken off the
grid, because that has destroyed a generator, and hot resistor banks get less power.
When the autopilot goes silent it sets the game to 1x and keeps watching the plant as it is, until you move a control or stop it.
It ends with the autopilot, and when another save is loaded.
"""
import json, sys, threading, time
import autopilot, nuc, pilot
from autopilot import ALIVE, BANK_CUT, BYPASS, GUARD_ALIVE, LOOPS, Median, OVER, RODS, SLOW, STOP, TRIP, VALVE, SaveWatch, Trend, loop, written_time
from nuc import num

POLL = 0.5
CORE_MAX, PRESSURE_MAX, WATER_MIN, RISE_MAX = 370.0, 215.0, 15000.0, 2.0  # C, bar, L, C per second
RPM_MIN, BANK_MAX = 2950.0, 60.0  # one bank began to fail at 62 C
NO_POWER_KW = 1500.0
SILENT = 15.0
SPEED = ("PLAYER/speed", "NORMAL")
EXTERNAL = ("SUMINISTRO_EXTERNO_EN_DISTRIBUCION", "on")


class Guard:
    def __init__(self, plant, log, folder, wall=time.time, threads=True):
        self.plant, self.log, self.folder, self.wall, self.threads = plant, log, folder, wall, threads
        self.trend, self.saves, self.median = Trend(30), SaveWatch(), Median()
        self.now, self.last = 0.0, None
        self.bad, self.over, self.start, self.shut = 0, None, None, False
        self.jobs, self.next = {}, {}
        self.alive = None  # the last time that could be read: the autopilot may be writing it this moment
        self.slow, self.stopping, self.alone, self.trip_at = {i: 0 for i in LOOPS}, {}, None, None

    def due(self, key, every):
        if self.wall() < self.next.get(key, 0):
            return False
        self.next[key] = self.wall() + every
        return True

    def mod(self, control, state, seconds=8, every=6):
        """A mod request that doesn't hold up the polling."""
        if control in self.jobs and self.jobs[control].is_alive() or not self.due(control, every):
            return
        def ask():
            try:
                self.plant.mod(control, state, seconds)
            except Exception as e:
                self.log.write("guard_mod_failed", control=control, error=f"{type(e).__name__}: {e}")
        if not self.threads:
            return ask()
        self.jobs[control] = threading.Thread(target=ask, daemon=True)
        self.jobs[control].start()

    def order(self, name, value, every=3):
        if self.due(name, every):
            try:
                self.plant.post(name, f"{value:g}")
            except (nuc.Down, RuntimeError) as e:
                self.log.write("guard_command_failed", name=name, error=str(e))

    def problem(self, r, loops):
        """What calls for a shutdown, or None."""
        core, pressure, integrity = (num(r.get(n)) for n in ("CORE_TEMP", "CORE_PRESSURE", "CORE_INTEGRITY"))
        rate = self.trend.rate("core", 3)
        if core is not None and core > CORE_MAX:
            return f"the core is at {core:.0f} C"
        if core is not None and core > 300 and rate is not None and rate > RISE_MAX:
            return f"the core rises {rate:.1f} C a second at {core:.0f} C"
        if pressure is not None and pressure > PRESSURE_MAX:
            return f"core pressure is {pressure:.0f} bar"
        if None not in (integrity, self.start["integrity"]) and integrity < self.start["integrity"] - 0.5:
            return f"core integrity fell to {integrity:g}"
        for i, x in loops.items():
            if not x["running"]:
                continue
            if x["water"] is not None and x["water"] < WATER_MIN:
                return f"steam generator {i + 1} holds {x['water']:.0f} L"
            if None not in (x["core_pump"], x["core_pump_order"]) and x["core_pump_order"] >= 1 and x["core_pump"] < 0.5 * min(x["core_pump_order"], self.start["pumps"][i] or 0):
                return f"core pump {i + 1} runs at {x['core_pump']:g}, ordered {x['core_pump_order']:g}"
        hottest = max((pilot.bank_temperatures(r.get("RESISTOR_BANKS_JSON")) or {"": 0}).values(), default=0)
        return f"a resistor bank is at {hottest:.0f} C" if hottest > BANK_MAX else None

    def poll(self):
        """Returns False when it is time to end."""
        t = self.wall()
        if (self.folder / STOP).exists() and (self.trip_at is None or self.shut):
            self.over = "stopped"
            return False
        (self.folder / GUARD_ALIVE).write_text(str(t))
        try:
            r = self.plant.read()
        except nuc.Down:
            self.last = None
            return True
        if self.saves.other(r):
            self.over = "another save was loaded"
            (self.folder / OVER).write_text(self.over)
            return False
        speed = num(r.get("GAME_SIM_SPEED"))
        if not speed:
            self.last = None
            return True
        self.now += min(t - self.last, 3) * speed if self.last is not None else 0
        self.last = t
        loops = {i: loop(r, i) for i in LOOPS}
        self.trend.add(self.now, {"core": self.median.add(num(r.get("CORE_TEMP")))})
        if self.start is None:
            self.start = {"integrity": num(r.get("CORE_INTEGRITY")), "pumps": {i: x["core_pump"] for i, x in loops.items()}}
        for i, x in loops.items():  # a pump that was started later counts from then on
            self.start["pumps"][i] = max(self.start["pumps"][i] or 0, x["core_pump"] or 0)

        trip = self.folder / TRIP
        if trip.exists() and self.trip_at is None:
            self.trip_at = t
        why = self.problem(r, loops)
        self.bad = self.bad + 1 if why else 0
        if self.bad >= 3 and self.trip_at is None:
            trip.write_text(why)  # first, so that the autopilot lets go of the rods
            self.trip_at = t
            self.log.write("GUARD_TRIPPED", why=why)
        if self.trip_at is not None:
            return self.shut_down(r, loops, speed)

        self.watch_turbines(loops)
        self.watch_banks(r, loops)
        return self.watch_autopilot(r, loops, speed)

    def shut_down(self, r, loops, speed):
        each = nuc.banks(r)
        rods_in = bool(each) and min(each) >= 99.8
        if not rods_in:
            self.order(RODS, 100, every=2)
            for i in range(nuc.installed(r)):  # an order for all rods moves only the linked banks
                self.order(f"ROD_BANK_POS_{i}_ORDERED", 100, every=2)
        if speed > 1:
            self.mod(*SPEED)
        if self.wall() - self.trip_at < 60:
            self.mod(*EXTERNAL, every=15)
        if self.wall() - self.trip_at < 12:
            return True  # external power first: the turbines feed the plant's own pumps
        # A breaker once read open while its generator ran on, so the valve is shut whatever the breaker reads.
        left = [i for i, x in loops.items() if x["on_grid"] or (x["rpm"] or 0) > 100 and (x["valve"] or 0) > 0.1]
        for i in left:
            self.off_the_grid(i, loops[i])
        if rods_in and not self.shut and not left:
            self.shut = True  # it stays until you stop it, because the autopilot still holds the water
            self.log.write("SHUT_DOWN", note="rods in, all breakers open. Keep the coolant and feed pumps running")
        return True

    def off_the_grid(self, i, x):
        """Shuts the main valve, lets the bypass take its steam, and opens the breaker when no more power is made."""
        if i not in self.stopping:
            self.stopping[i] = min(100, round((x["bypass"] or 0) + (x["valve"] or 0)))
            self.log.write("TAKING_OFF_THE_GRID", loop=i + 1, rpm=x["rpm"], kw=x["kw"])
        if (x["valve"] or 0) > 0.1:
            self.order(VALVE.format(i), 0)
        if (x["rpm"] or 0) >= RPM_MIN and abs((x["bypass"] or 0) - self.stopping[i]) > 0.6:  # never for a turbine that slows: that steam once turned it again
            self.order(BYPASS.format(i), self.stopping[i], every=20)
        if x["on_grid"] and ((x["rpm"] or 0) < RPM_MIN or (x["kw"] or 0) < NO_POWER_KW):
            self.mod(f"BREAKER_{i + 1}", "open")

    def watch_turbines(self, loops):
        for i, x in loops.items():
            slow = x["on_grid"] and x["rpm"] is not None and x["rpm"] < RPM_MIN
            self.slow[i] = self.slow[i] + 1 if slow else 0
            if self.slow[i] >= 3 or i in self.stopping and x["on_grid"]:
                self.off_the_grid(i, x)
            elif i in self.stopping and not x["on_grid"]:
                self.log.write("OFF_THE_GRID", loop=i + 1)
                del self.stopping[i]

    def watch_banks(self, r, loops):
        hottest = max((pilot.bank_temperatures(r.get("RESISTOR_BANKS_JSON")) or {"": 0}).values(), default=0)
        on = [i for i, x in loops.items() if x["on_grid"] and (x["valve"] or 0) > autopilot.VALVE_LEAST]
        if hottest > BANK_CUT and on and self.due("banks", 10):
            i = max(on, key=lambda i: loops[i]["valve"])
            valve, bypass = loops[i]["valve"], loops[i]["bypass"] or 0
            by = max(1, round(valve * 0.3))
            if hottest > BANK_MAX:  # it burns through within seconds
                by = max(1, round(valve) - autopilot.VALVE_LEAST)
            to = max(autopilot.VALVE_LEAST, round(valve) - by)
            self.log.write("BANKS_HOT_less_power", bank=hottest, loop=i + 1, valve=to)
            self.order(VALVE.format(i), to, every=0)
            self.order(BYPASS.format(i), min(100, round(bypass) + by), every=0)

    def settings(self, r, loops):
        return [min(nuc.banks(r, nuc.BANKS_ORDERED) or [-1])] + [round(x[k] or 0) for x in loops.values() for k in ("valve", "bypass", "feed")]

    def watch_autopilot(self, r, loops, speed):
        self.alive = written_time(self.folder / ALIVE) or self.alive
        silent = self.wall() - (self.alive or 0) > SILENT
        if not silent:
            self.alone = None
            if (self.folder / SLOW).exists():
                (self.folder / SLOW).unlink(missing_ok=True)
                if speed > 1:
                    self.log.write("SLOWING_TO_1X", why="the autopilot asked")
                    self.mod(*SPEED)
            return True
        if self.alone is None:
            self.alone = {"at": self.wall(), "seen": None}
            self.log.write("AUTOPILOT_IS_SILENT", note="the plant keeps its last settings; watching it at 1x")
            if speed > 1:
                self.mod(*SPEED)
        now = self.settings(r, loops)
        if self.stopping or self.wall() - self.alone["at"] < 30:  # until its last orders have arrived
            self.alone["seen"] = now
        elif any(abs(a - b) > 1 for a, b in zip(now[1:], self.alone["seen"][1:])) or abs(now[0] - self.alone["seen"][0]) > 0.05:
            self.over = "you moved a control, so the plant is yours"
            return False
        return True


def main():
    live, folder = "--live" in sys.argv, autopilot.FOLDER
    folder.mkdir(exist_ok=True)
    log = nuc.Log(folder / "guard-log.jsonl")
    guard = Guard(autopilot.Plant(log, live=live), log, folder)
    log.write("guard_start", live=live)
    going = True
    while going:
        start = time.monotonic()
        try:
            going = guard.poll()
        except Exception as e:  # a guard must not die of one bad answer
            log.write("guard_error", error=f"{type(e).__name__}: {e}")
        time.sleep(max(0.05, POLL - (time.monotonic() - start)))
    log.write("GUARD_ENDED", why=guard.over)
    (folder / GUARD_ALIVE).unlink(missing_ok=True)


if __name__ == "__main__":
    main()
