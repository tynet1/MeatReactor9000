"""Shared parts of the startup scripts: webserver reads and commands, mod requests, and the event log.

Nothing here sends a command unless Plant was created with live=True.
"""
import json, os, pathlib, socket, time, urllib.error, urllib.parse, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
# Set NUCLEARES_DIR if the game is not in Steam's usual folder, and NUCLEARES_URL if its webserver isn't on this PC's port 8785.
GAME_DIR = pathlib.Path(os.environ.get("NUCLEARES_DIR", r"C:\Program Files (x86)\Steam\steamapps\common\Nuclear Last Darkness"))
MOD_DIR = GAME_DIR / "BepInEx" / "ControlSwitch"
PORT = 8785
HOSTS = ("127.0.0.1", "::1")  # it answers on one of them, depending on how it was started; the name localhost costs 2 s per call
BASE = os.environ.get("NUCLEARES_URL")  # a fixed address instead, such as http://127.0.0.1:8785/

# The only commands these scripts may send.
COMMANDS = {
    "COOLANT_CORE_CIRCULATION_PUMP_2_ORDERED_SPEED", "COOLANT_SEC_CIRCULATION_PUMP_2_ORDERED_SPEED",
    "CONDENSER_CIRCULATION_PUMP_SWITCH", "CONDENSER_CIRCULATION_PUMP_ORDERED_SPEED",
    "STEAM_TURBINE_2_BYPASS_ORDERED", "MSCV_2_OPENING_ORDERED",
    "STEAM_EJECTOR_STARTUP_MOTIVE_VALVE", "STEAM_EJECTOR_OPERATIONAL_MOTIVE_VALVE",
    "CONDENSER_VACUUM_PUMP_START_STOP", "CONDENSER_VACUUM_PUMP_MODE",
    "EMERGENCY_GENERATOR_1_MODE", "EMERGENCY_GENERATOR_1_START_STOP", "RESISTOR_BANK_01_SWITCH", "CORE_OPERATION_MODE", *(f"CORE_BAY_{i}_FUEL_LOADING" for i in range(1, 10)), "RODS_ALL_POS_ORDERED",
}

NAMES = """GAME_SIM_SPEED TIME TIME_STAMP ALARMS_ACTIVE CORE_TEMP CORE_PRESSURE CORE_INTEGRITY CORE_WEAR CORE_STATE
CORE_STATE_CRITICALITY CORE_READY_FOR_START CORE_OPERATION_MODE CORE_BAY_1_STATE CORE_FACTOR CORE_FUEL_1_TEMPERATURE
CORE_IMMINENT_FUSION RODS_POS_ORDERED RODS_POS_ACTUAL RODS_STATUS RODS_DEFORMED
PRESSURIZER_PRESSURE PRESSURIZER_TEMPERATURE PRESSURIZER_FILL_LEVEL PRESSURIZER_HEATERS_ON
COOLANT_CORE_PRIMARY_LOOP_LEVEL COOLANT_CORE_CIRCULATION_PUMP_2_STATUS COOLANT_CORE_CIRCULATION_PUMP_2_SPEED
COOLANT_CORE_CIRCULATION_PUMP_2_ORDERED_SPEED COOLANT_CORE_CIRCULATION_PUMP_2_CAPACITY
COOLANT_SEC_CIRCULATION_PUMP_2_STATUS COOLANT_SEC_CIRCULATION_PUMP_2_SPEED COOLANT_SEC_CIRCULATION_PUMP_2_ORDERED_SPEED
COOLANT_SEC_CIRCULATION_PUMP_2_CAPACITY COOLANT_SEC_2_LIQUID_VOLUME COOLANT_SEC_2_PRESSURE COOLANT_SEC_2_TEMPERATURE
STEAM_GEN_2_STATUS STEAM_GEN_2_INLET STEAM_GEN_2_OUTLET STEAM_GEN_2_EVAPORATED
CONDENSER_CIRCULATION_PUMP_ACTIVE CONDENSER_CIRCULATION_PUMP_SWITCH CONDENSER_CIRCULATION_PUMP_SPEED
CONDENSER_CIRCULATION_PUMP_ORDERED_SPEED CONDENSER_TEMPERATURE CONDENSER_VOLUME CONDENSER_PRESSURE CONDENSER_VACUUM
CONDENSER_VACUUM_PUMP_ACTIVE CONDENSER_VACUUM_PUMP_MODE CONDENSER_VACUUM_PUMP_POWER VACUUM_RETENTION_TANK_VOLUME
VACUUM_RETENTION_TANK_PRESSURE STEAM_EJECTOR_STARTUP_MOTIVE_VALVE_ORDERED STEAM_EJECTOR_STARTUP_MOTIVE_VALVE_ACTUAL
STEAM_EJECTOR_OPERATIONAL_MOTIVE_VALVE_ORDERED STEAM_EJECTOR_OPERATIONAL_MOTIVE_VALVE_ACTUAL
MSCV_2_OPENING_ACTUAL STEAM_TURBINE_2_BYPASS_ACTUAL STEAM_TURBINE_2_RPM STEAM_TURBINE_2_PRESSURE STEAM_TURBINE_2_TORQUE
STEAM_TURBINE_2_TEMPERATURE STEAM_TURBINE_2_INSTALLED GENERATOR_2_KW GENERATOR_2_V GENERATOR_2_HERTZ GENERATOR_2_BREAKER
RESISTOR_BANK_01_SWITCH RESISTOR_BANKS_MAIN_SWITCH POWER_FROM_TURBINE_KW POWER_FROM_EXTERNAL_KW POWER_DEMAND_MW
EMERGENCY_GENERATOR_1_MODE EMERGENCY_GENERATOR_1_STATUS EMERGENCY_GENERATOR_1_FUEL EMERGENCY_GENERATOR_POWER_OUTPUT_KW""".split()
BANKS_ORDERED = [f"ROD_BANK_POS_{i}_ORDERED" for i in range(9)]
BANKS_ACTUAL = [f"ROD_BANK_POS_{i}_ACTUAL" for i in range(9)]
NAMES += BANKS_ORDERED + BANKS_ACTUAL + ["RODS_QUANTITY"] + [f"CORE_BAY_{i}_STATE" for i in range(2, 10)]
RODS_PER_BANK = 8  # 72 rods in a plant with nine banks, 24 in one with three
for _i in (0, 1):  # loops 1 and 2, for the guard
    NAMES += [f"COOLANT_{c}_CIRCULATION_PUMP_{_i}_{v}" for c in ("CORE", "SEC") for v in ("ORDERED_SPEED", "SPEED")]
    NAMES += [f"COOLANT_SEC_{_i}_LIQUID_VOLUME", f"GENERATOR_{_i}_BREAKER"]
# In a new game only bank 1 is linked, and an order for all rods then moves that bank alone.
ALL_BANKS = "KEY/BANCO_BDC@Salas/N_SalaControl/SC_Bases/Base0205_CONTROL/Acciones/PanelLinkBancosBDC/Interruptor_BDC_Banco_TODOS"


class Down(Exception):
    """The webserver could not be read or did not give a usable answer."""


def num(v):
    """A number, or None if the value is missing or is text."""
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v) if v == v else None
    try:
        f = float(str(v).replace(",", "."))
        return f if f == f else None
    except ValueError:
        return None


def is_true(v):
    return str(v).strip().lower() in ("true", "1", "1.0")


def installed(r):
    """How many rod banks there are, from the number of rods; all nine when that is not clear."""
    n = (num(r.get("RODS_QUANTITY")) or 0) / RODS_PER_BANK
    return int(n) if n in range(1, 10) else 9


def blocks(r):
    """How many fuel blocks are in the core. Each rod step does that many times as much, so steps are divided by it."""
    return max(1, sum(num(r.get(f"CORE_BAY_{i}_STATE")) == 1 for i in range(1, 10)))


def out_limit(r, limit=90.0):
    """The furthest the rods may come out: 90 with one block, less with more (94 with three)."""
    return 96 - (96 - limit) / blocks(r)


def banks(r, names=BANKS_ACTUAL):
    """The positions of the installed rod banks, or None unless all can be read. 100 is fully in."""
    out = [num(r.get(n)) for n in names[:installed(r)]]
    return None if None in out else out


class Log:
    """One JSON object per line. Also prints short lines for people."""

    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, kind, quiet=False, **data):
        row = {"utc": time.strftime("%H:%M:%S", time.gmtime()), "t": round(time.time(), 2), "kind": kind, **data}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        if not quiet:
            print(row["utc"], kind, " ".join(f"{k}={v}" for k, v in data.items()), flush=True)


class Plant:
    def __init__(self, log, live=False, base=BASE, mod_dir=MOD_DIR, timeout=5):
        self.log, self.live, self.base, self.mod_dir, self.timeout = log, live, base, pathlib.Path(mod_dir), timeout
        self.host = None

    def open(self, query, data=None, method="GET"):
        """One call to the webserver, on whichever local address it listens."""
        if self.base:
            url, headers = self.base, {}
        else:
            if not self.host:
                for host in HOSTS:
                    try:
                        socket.create_connection((host, PORT), 1).close()
                        self.host = host
                        break
                    except OSError:
                        pass
                else:
                    raise OSError(f"no webserver on port {PORT} of this PC")
            url = f"http://[{self.host}]:{PORT}/" if ":" in self.host else f"http://{self.host}:{PORT}/"
            headers = {"Host": f"localhost:{PORT}"}  # it refuses other names when it was started for this PC only
        try:
            return urllib.request.urlopen(urllib.request.Request(url + "?" + query, data=data, headers=headers, method=method), timeout=self.timeout)
        except urllib.error.HTTPError:
            raise
        except OSError:
            self.host = None  # it may have been restarted on the other address
            raise

    def read(self, names=NAMES):
        query = urllib.parse.urlencode({"variable": "WEBSERVER_BATCH_GET", "value": ",".join(names)}, safe=",")
        try:
            try:
                with self.open(query) as r:
                    body = r.read()
            except urllib.error.HTTPError as e:  # 404 with a usable body when one of the names is unknown
                body = e.read()
            answer = json.loads(body.decode("utf-8"))
            bad = {n for names_ in answer.get("errors", {}).values() for n in names_}
            return {k: v for k, v in answer["values"].items() if k not in bad}
        except (OSError, ValueError, KeyError, AttributeError) as e:
            raise Down(f"{type(e).__name__}: {e}") from e

    def post(self, name, value):
        """Sends one command. It proves nothing: the server says 200 even when nothing happened."""
        if name not in COMMANDS:
            raise ValueError(f"{name} is not an allowed command")
        if not self.live:
            raise RuntimeError("not live: no commands are sent")
        self.log.write("command", name=name, value=value)
        query = urllib.parse.urlencode({"variable": name, "value": value})
        try:
            with self.open(query, data=b"", method="POST") as r:
                r.read()
        except OSError as e:
            raise Down(f"{name}={value}: {type(e).__name__}: {e}") from e

    def mod(self, control, state, timeout):
        """One ControlSwitch request. Returns its result as a dict; outcome is 'no_answer' if none came."""
        if not self.live:
            raise RuntimeError("not live: no mod requests are sent")
        request, results = self.mod_dir / "request.txt", self.mod_dir / "results"
        if request.exists():
            return {"outcome": "no_answer", "detail": "another request is waiting"}
        seen = {p.name for p in results.glob("*.json")}
        self.log.write("mod", control=control, state=state)
        tmp = self.mod_dir / f"driver-{os.getpid()}.tmp"
        tmp.write_text(f"{control} {state}", encoding="ascii")
        os.replace(tmp, request)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for p in results.glob("*.json"):
                if p.name not in seen:
                    r = json.loads(p.read_text(encoding="utf-8"))
                    if control == "LIST" and r.get("list") == state:
                        self.log.write("mod_result", control=control, requested=state, outcome=r.get("outcome"))
                        return r
                    if r.get("control") == control and r.get("requested") == state:
                        self.log.write("mod_result", **{k: r.get(k) for k in ("control", "requested", "outcome", "before", "after", "detail")})
                        return r
            time.sleep(0.1)
        try:
            request.unlink()  # not picked up: it must not act later
        except FileNotFoundError:
            pass
        self.log.write("mod_result", control=control, requested=state, outcome="no_answer")
        return {"outcome": "no_answer"}
