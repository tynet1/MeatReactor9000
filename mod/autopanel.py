"""Helper of the autopilot panel in the game: starts and stops autopilot.py and hot.py, passes targets on, and shows what they do.

    start-autopilot.cmd, or py -3.12 autopanel.py      leave its window open while you play

AutopilotPanel.dll draws the window in the game and exchanges two kinds of files with this program, in BepInEx/AutopilotPanel:

    panel.txt           written here every second: what to show, and which choices there are
    command-<id>.txt    written by the panel: one line, "<row> <choice>"

It never flies by itself. It starts autopilot.py in its own window, which goes on if this one is closed, and which checks the plant first.
It starts the hot startup, hot.py, in the same way. That one keeps its files in the folder hot-run: status.json (t, state, say, need, recent),
last (how it ended), guard-tripped (why its guard shut the plant down) and stop (written here). It hands the plant to autopilot.py by itself.
"""
import os, subprocess, sys, time
import autopilot, nuc
from autopilot import ALIVE, FOLDER, GUARD_ALIVE, LAST, STATUS, STOP, TRIP, WATCHING, read_json, written_time

HOT, HOT_FOLDER = nuc.ROOT / "hot.py", nuc.ROOT / "hot-run"
HOT_TRIP = "guard-tripped"
BOX = nuc.GAME_DIR / "BepInEx" / "AutopilotPanel"
OLD = 10  # seconds after which a command no longer counts
FRESH = 15
CHOICES = {"core_temp": range(290, 351), "steam": range(45, 86), "water": range(30000, 39001, 500), "power": ("hold", "demand", *range(20, 401, 10)), "tank": range(700, 1801, 50),
           "pumps": range(15, 101, 5), "efficiency": ("off", *range(3, 36)), "speed": ("off", 2, 4)}
LABELS = {"core_temp": "Core, C", "steam": "Steam, bar", "water": "Water, L", "power": "Power, MW", "tank": "Vacuum tank, L", "pumps": "Core pumps, %", "efficiency": "Efficiency, %", "speed": "Fast forward, x"}


def nearest(options, value):
    """The place in the list of choices that fits a target best."""
    if value in options:
        return list(options).index(value)
    v = nuc.num(value)
    numbers = [(abs(o - v), i) for i, o in enumerate(options) if not isinstance(o, str)] if v is not None else []
    return min(numbers)[1] if numbers else 0


def clean(text):
    return " ".join(str(text).replace("|", "/").split())


class Panel:
    def __init__(self, folder=FOLDER, box=BOX, start=None, wall=time.time, hot=HOT_FOLDER, start_hot=None):
        self.folder, self.box, self.wall, self.hot = folder, box, wall, hot
        self.start = start or self.start_program
        self.start_hot = start_hot or self.start_startup
        self.starting = self.starting_hot = 0.0
        self.said = ""  # the answer to the last command

    def start_program(self, live):
        self.window([sys.executable, str(nuc.ROOT / "autopilot.py"), "run"] + ["--live"] * live)

    def start_startup(self):
        self.window([sys.executable, str(HOT), "--live"])

    def window(self, args):
        subprocess.Popen(args, cwd=nuc.ROOT, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))

    def can_start_hot(self):
        return HOT.exists()

    def fresh(self, name):
        return self.wall() - (written_time(self.folder / name) or 0) < FRESH

    def text(self, name, folder=None):
        try:
            return ((folder or self.folder) / name).read_text(encoding="utf-8").strip()
        except (OSError, ValueError):
            return ""

    def mode(self):
        if self.fresh(ALIVE) or self.fresh(WATCHING):
            self.starting = 0.0
        if self.fresh(ALIVE):
            return "stopping" if (self.folder / STOP).exists() else "flying"
        if self.fresh(WATCHING):
            return "stopping" if (self.folder / STOP).exists() else "watching"
        if self.fresh(GUARD_ALIVE):
            return "guard"
        if self.wall() - (read_json(self.hot / STATUS).get("t") or 0) < FRESH:
            self.starting_hot = 0.0
            return "startup"
        if self.wall() - self.starting_hot < 25 and not self.text(LAST, self.hot):
            return "starting"
        return "starting" if self.wall() - self.starting < 25 and not self.text(LAST) else "off"

    def tripped(self):
        return self.text(TRIP) or self.text(HOT_TRIP, self.hot)

    # --- what the player asks

    def command(self, line):
        """Carries out one line from the panel. What comes back is shown there."""
        row, _, choice = line.strip().partition(" ")
        mode = self.mode()
        if row == "hot":
            if choice in ("no", "off", "go on"):
                return "Nothing changed"
            if choice == "stop" and mode == "startup":
                (self.hot / STOP).touch()
                return "Stopping the startup"
            if choice == "fly" and mode == "off" and not self.tripped():
                self.hot.mkdir(exist_ok=True)
                (self.hot / LAST).unlink(missing_ok=True)
                (self.folder / LAST).unlink(missing_ok=True)
                self.starting_hot = self.wall()
                self.start_hot()
                return "Starting the hot startup. It checks the plant first"
            return f"Not possible while it is {mode}"
        if row == "run":
            if choice == "stop" and mode != "startup":
                (self.folder / STOP).touch()
                return "Stopping. The plant keeps its last settings"
            if choice == "clear" and mode == "off":
                (self.folder / TRIP).unlink(missing_ok=True)
                (self.hot / HOT_TRIP).unlink(missing_ok=True)
                return "Cleared. You can start it again"
            if choice in ("fly", "watch") and mode == "off":
                for folder in (self.folder, self.hot):
                    (folder / LAST).unlink(missing_ok=True)
                self.starting = self.wall()
                self.start(choice == "fly")
                return "Starting. It checks the plant first"
            return f"Not possible while it is {mode}"
        if row not in CHOICES or choice != "off" and choice not in map(str, CHOICES[row]):
            return "The panel sent something unknown"
        if mode not in ("flying", "watching"):
            return "Start the autopilot first"
        try:
            autopilot.set_target(row, choice)
        except (ValueError, OSError) as e:
            return clean(e)
        off = "off" if row in ("efficiency", "speed") else "yours"
        return f"{LABELS[row].split(',')[0]}: {off if choice == 'off' else choice}"

    def commands(self):
        for file in sorted(self.box.glob("command-*.txt")):
            try:
                old = self.wall() - file.stat().st_mtime > OLD
                line = file.read_text(encoding="utf-8-sig")
                file.unlink()
            except OSError:
                continue  # tried again in a second, and it doesn't count until it could be deleted
            if not old:
                self.said = self.command(line)
                print(time.strftime("%H:%M:%S"), line.strip(), "->", self.said, flush=True)

    # --- what the player sees

    def lines(self):
        mode, status, trip = self.mode(), read_json(self.folder / STATUS), self.tripped()
        startup = read_json(self.hot / STATUS) if mode == "startup" else {}
        busy = mode in ("flying", "watching")
        head = {"flying": "FLYING", "watching": "WATCHING, sends nothing", "starting": "Starting", "stopping": "Stopping", "off": "Off", "startup": f"HOT STARTUP: {startup.get('say') or 'running'}",
                "guard": "THE AUTOPILOT STOPPED BY ITSELF. Its guard still watches"}[mode]
        if trip and startup.get("state") != "stopping":  # a stop you asked for also goes through the guard
            head = f"THE GUARD SHUT THE PLANT DOWN: {trip}"
        elif mode == "off" and (self.text(LAST) or self.text(LAST, self.hot)):
            head = f"Off: {self.text(LAST) or 'startup: ' + self.text(LAST, self.hot)}"
        elif busy and self.wall() - (status.get("t") or 0) > 8:
            head += ", but it has no readings now (paused?)"
        elif mode == "flying" and status.get("need"):
            head += f". Needs you: {status['need']}"
        elif mode == "flying" and status.get("doing"):
            head += f". Efficiency {status.get('efficiency') or 0:g} of {(status.get('targets') or {}).get('efficiency')}: {status['doing']}"
        elif mode == "flying" and status.get("waits"):
            head += f". Fast forward waits: {status['waits']}"
        elif startup.get("need"):
            head += f". Needs you: {startup['need']}"
        out = ["version=1", f"mode={mode}", f"head={clean(head)}"]
        if self.said:
            out.append(f"said={clean(self.said)}")
        choices = {"off": ["clear"] if trip else ["watch", "fly"], "starting": [], "startup": []}.get(mode, ["stop"])
        out.append(f"row=run|Autopilot|||{','.join(choices)}|0")
        # Never the first choice, and the panel asks for a second Enter at "fly"
        if mode == "startup":
            out.append(f"row=hot|Hot startup|{clean(startup.get('state') or 'running')}||go on,stop|0")
            out += [f"note={clean(x)}" for x in (startup.get("recent") or [])[-5:]]
        elif mode == "off" and not trip and self.can_start_hot():
            out.append("row=hot|Hot startup|new Sandbox game only||no,fly|0")
        if busy and status:
            loops = list((status.get("loops") or {}).values())
            each = lambda k, f: " / ".join(f.format(x[k]) if x.get(k) is not None else "?" for x in loops)
            now = {"core_temp": status.get("core"), "steam": each("steam", "{:.0f}"), "water": each("water", "{:.0f}"), "power": status.get("mw"), "tank": status.get("tank"),
                   "pumps": each("core_pump_order", "{:.0f}"), "efficiency": "?" if status.get("efficiency") is None else f"about {status['efficiency']:g}", "speed": f"{status.get('speed') or 1:g}"}
            for name, options in CHOICES.items():
                keys = [k for k in status["targets"] if k.partition(".")[0] == name]
                targets = list(dict.fromkeys(status["targets"][k] for k in keys))
                yours = [c for k in keys for c in autopilot.Autopilot.governs(k) if c in status["yours"]]
                controls = [c for k in keys for c in autopilot.Autopilot.governs(k)]
                if not targets:
                    continue
                shown = "off" if name in ("efficiency", "speed") and targets == ["off"] else "yours" if targets == ["off"] or controls and len(yours) == len(controls) else " / ".join(t if isinstance(t, str) else f"{t:g}" for t in targets)
                if set(keys) & set(status.get("changed", [])):
                    shown += " (auto)"
                if yours and shown != "yours":
                    shown += " (some yours)"
                values = [x[k] for x in loops for k in ["core_pump_order" if name == "pumps" else name] if x.get(k) is not None] if name in autopilot.PER_LOOP else []
                first = next((t for t in targets if t != "off" or name in ("efficiency", "speed")), sum(values) / len(values) if values else nuc.num(now[name]))  # yours: starts from the reading
                out.append(f"row={name}|{LABELS[name]}|{now[name]}|{shown}|{','.join(map(str, options))}|{nearest(options, first)}")
            out += [f"note={clean(x)}" for x in status.get("recent", [])[-5:]]
        return out

    def show(self):
        part = self.box / f"panel-{os.getpid()}.tmp"
        part.write_text("\n".join(self.lines()) + "\n", encoding="utf-8")
        try:
            os.replace(part, self.box / "panel.txt")
        except PermissionError:
            pass  # the game reads it this moment; a second later it is written again


def main():
    if not (nuc.GAME_DIR / "BepInEx").is_dir():
        sys.exit(f"BepInEx isn't in {nuc.GAME_DIR}. Set NUCLEARES_DIR to the game's folder")
    FOLDER.mkdir(exist_ok=True)
    BOX.mkdir(exist_ok=True)
    panel = Panel()
    print("Ready. Press F7 in the game. Closing this window doesn't stop a flying autopilot.", flush=True)
    while True:
        try:
            panel.commands()
            panel.show()
        except Exception as e:  # one bad file must not end it
            print(time.strftime("%H:%M:%S"), f"{type(e).__name__}: {e}", flush=True)
        time.sleep(0.5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
