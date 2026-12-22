"""Shared parts of the startup scripts: webserver reads and commands, mod requests, and the event log.

Nothing here sends a command unless Plant was created with live=True.
"""
import json, os, pathlib, time, urllib.error, urllib.parse, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
# Set NUCLEARES_DIR if the game is not in Steam's usual folder, and NUCLEARES_URL if its webserver uses another port.
GAME_DIR = pathlib.Path(os.environ.get("NUCLEARES_DIR", r"C:\Program Files (x86)\Steam\steamapps\common\Nuclear Last Darkness"))
MOD_DIR = GAME_DIR / "BepInEx" / "ControlSwitch"
BASE = os.environ.get("NUCLEARES_URL", "http://127.0.0.1:8785/")  # localhost adds 2 s per call

# The only commands these scripts may send.
COMMANDS = {
    "COOLANT_CORE_CIRCULATION_PUMP_2_ORDERED_SPEED", "COOLANT_SEC_CIRCULATION_PUMP_2_ORDERED_SPEED",
    "CONDENSER_CIRCULATION_PUMP_SWITCH", "CONDENSER_CIRCULATION_PUMP_ORDERED_SPEED",
    "STEAM_TURBINE_2_BYPASS_ORDERED", "MSCV_2_OPENING_ORDERED",
    "STEAM_EJECTOR_STARTUP_MOTIVE_VALVE", "STEAM_EJECTOR_OPERATIONAL_MOTIVE_VALVE",
    "CONDENSER_VACUUM_PUMP_START_STOP", "CONDENSER_VACUUM_PUMP_MODE",
    "EMERGENCY_GENERATOR_1_MODE", "EMERGENCY_GENERATOR_1_START_STOP", "RESISTOR_BANK_01_SWITCH", "CORE_OPERATION_MODE", "CORE_BAY_1_FUEL_LOADING", "RODS_ALL_POS_ORDERED",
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

    def read(self, names=NAMES):
        url = self.base + "?" + urllib.parse.urlencode(
            {"variable": "WEBSERVER_BATCH_GET", "value": ",".join(names)}, safe=",")
        try:
            try:
                with urllib.request.urlopen(url, timeout=self.timeout) as r:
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
        url = self.base + "?" + urllib.parse.urlencode({"variable": name, "value": value})
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=b"", method="POST"), timeout=self.timeout) as r:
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
        tmp = self.mod_dir / "driver.tmp"
        tmp.write_text(f"{control} {state}", encoding="ascii")
        os.replace(tmp, request)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for p in results.glob("*.json"):
                if p.name not in seen:
                    r = json.loads(p.read_text(encoding="utf-8"))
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
