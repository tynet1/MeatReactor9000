"""Reads the plant and sends single commands to the game's webserver, for an AI player or by hand.

    python pilot.py look                              the readings that matter, for every loop in use
    python pilot.py read CORE_TEMP RODS_POS_ACTUAL    any readings by name
    python pilot.py names BYPASS                      names that contain the text, and which of them take commands
    python pilot.py set MSCV_2_OPENING_ORDERED 12 --live      one command, then what the plant reads afterwards
    python pilot.py scram --live                      all rods fully in, repeated until they read so

Without --live nothing is sent. Everything the webserver has no command for goes through control.py.
Rods: 100 is fully in, 0 is fully out. Moves out are refused above normal game speed and in steps of more than 0.5.
"""
import json, re, sys, time, urllib.parse
import nuc
from nuc import is_true, num

CORE = """TIME GAME_SIM_SPEED GAME_DIFFICULTY ALARMS_ACTIVE CORE_TEMP CORE_STATE_CRITICALITY CORE_PRESSURE CORE_INTEGRITY CORE_WEAR
RODS_QUANTITY PRESSURIZER_TEMPERATURE PRESSURIZER_FILL_LEVEL CONDENSER_PRESSURE VACUUM_RETENTION_TANK_VOLUME POWER_DEMAND_MW
POWER_FROM_EXTERNAL_KW RES_EFFECTIVELY_DERIVED_ENERGY_MW RES_ABSORPTION_CAPACITY_MW RESISTOR_BANKS_JSON""".split()
LOOP = {  # {i} is the loop number minus one
    "core_pump": "COOLANT_CORE_CIRCULATION_PUMP_{i}_SPEED", "secondary_pump": "COOLANT_SEC_CIRCULATION_PUMP_{i}_SPEED",
    "secondary_pump_ordered": "COOLANT_SEC_CIRCULATION_PUMP_{i}_ORDERED_SPEED", "steam_generator_water_L": "COOLANT_SEC_{i}_LIQUID_VOLUME",
    "steam_bar": "COOLANT_SEC_{i}_PRESSURE", "main_steam_valve": "MSCV_{i}_OPENING_ACTUAL", "bypass": "STEAM_TURBINE_{i}_BYPASS_ACTUAL",
    "turbine_rpm": "STEAM_TURBINE_{i}_RPM", "generator_kW": "GENERATOR_{i}_KW", "breaker": "GENERATOR_{i}_BREAKER",
}
ROD_COMMAND = re.compile(r"ROD.*ORDERED")
STEP_OUT = 0.5


class Refused(Exception):
    """The command was not sent."""


def bank_temperatures(x):
    try:
        found = (x if isinstance(x, dict) else json.loads(x))["resistors"]
        return {k: round(num(b["Temperature"]), 1) for k, b in found.items() if num(b.get("IsInstalled")) == 1}
    except (TypeError, ValueError, KeyError, AttributeError):
        return None


def look(plant):
    """The readings that matter. A loop is left out while neither of its pumps turns and its generator is off the grid."""
    names = CORE + nuc.BANKS_ACTUAL + nuc.BANKS_ORDERED + [n.format(i=i) for i in range(3) for n in LOOP.values()]
    r = plant.read(names)
    out = {n: r.get(n) for n in CORE if n not in ("RODS_QUANTITY", "RESISTOR_BANKS_JSON")}
    out["resistor_bank_C"] = bank_temperatures(r.get("RESISTOR_BANKS_JSON"))
    out["rods_actual"], out["rods_ordered"] = nuc.banks(r), nuc.banks(r, nuc.BANKS_ORDERED)
    for i in range(3):
        loop = {k: r.get(n.format(i=i)) for k, n in LOOP.items()}
        opened = loop["breaker"] is None or is_true(loop["breaker"])  # the game's reading is true when the breaker is open
        if opened and not any(num(loop[k]) for k in ("core_pump", "secondary_pump", "turbine_rpm")):
            continue
        loop["breaker"] = "open" if opened else "closed, on the grid"
        out[f"loop_{i + 1}"] = loop
    return out


def names(plant):
    """All names the webserver offers, as (readable, take commands)."""
    with plant.open("variable=WEBSERVER_LIST_VARIABLES") as answer:
        lines = answer.read().decode("utf-8", "replace").splitlines()
    found = {}
    for line in lines:
        kind, _, rest = line.partition(":")
        found[kind.strip().upper()] = [n.strip() for n in rest.split(",") if n.strip()]
    return found.get("GET", []), found.get("POST", [])


def check(name, value, r):
    """Refuses game events, anything while the game is paused, and rod moves that have gone wrong before. Moving the rods in is always allowed."""
    if name.startswith("FUN_"):
        raise Refused("FUN_ names trigger game events")
    if not num(r.get("GAME_SIM_SPEED")):
        raise Refused("the game is paused, or its speed can't be read")
    if "RODS" not in name and not ROD_COMMAND.search(name):
        return
    want = num(value)
    if want is None or not 0 <= want <= 100:
        raise Refused("a rod position is a number from 0 (out) to 100 (in)")
    each = nuc.banks(r, nuc.BANKS_ORDERED)
    actual = nuc.banks(r)
    one = re.fullmatch(r"ROD_BANK_POS_(\d)_ORDERED", name)
    if each and actual and one and int(one.group(1)) < len(each):
        each, actual = [each[int(one.group(1))]], [actual[int(one.group(1))]]
    if not each or not actual:
        if want < 100:
            raise Refused("the rod positions can't be read, so only 100 is allowed")
        return
    furthest_in = max(each + actual)
    if want >= furthest_in:
        return
    if furthest_in - want > STEP_OUT + 1e-6:
        raise Refused(f"that is {furthest_in - want:g} out from {furthest_in:g}; at most {STEP_OUT} at a time")
    if num(r.get("GAME_SIM_SPEED")) != 1:
        raise Refused("rods move out only at normal game speed (1)")


def send(plant, name, value):
    if not plant.live:
        raise Refused("nothing was sent: add --live")
    plant.log.write("command", quiet=True, name=name, value=value)
    with plant.open(urllib.parse.urlencode({"variable": name, "value": value}), data=b"", method="POST") as answer:
        answer.read()


def set_value(plant, name, value, wait=time.sleep):
    """Sends one command. The server says yes even when nothing happens, so it returns the matching readings before and after."""
    readable, commands = names(plant)
    if name not in commands:
        raise Refused(f"{name} is not in the webserver's list of commands")
    stem = re.sub(r"_(ORDERED(_SPEED)?|ACTUAL|SWITCH|START_STOP)$", "", name)
    related = [n for n in readable if n.startswith(stem) and not n.startswith("FUN_")][:12]
    if name.startswith("ROD"):
        related = nuc.BANKS_ACTUAL + nuc.BANKS_ORDERED + ["CORE_STATE_CRITICALITY"]
    r = plant.read(["GAME_SIM_SPEED", "RODS_QUANTITY"] + nuc.BANKS_ACTUAL + nuc.BANKS_ORDERED + related)
    check(name, value, r)
    send(plant, name, value)
    wait(3)
    after = plant.read(related) if related else {}
    return {"sent": {name: value}, "before": {n: r.get(n) for n in related if n in r}, "after": after}


def scram(plant, wait=time.sleep, tries=20):
    """Orders all rods in until every installed bank reads so. False if they don't get there."""
    if not plant.live:
        raise Refused("nothing was sent: add --live")
    for _ in range(tries):
        try:
            send(plant, "RODS_ALL_POS_ORDERED", 100)
            for i in range(9):  # an order for all rods moves only the linked banks
                send(plant, f"ROD_BANK_POS_{i}_ORDERED", 100)
        except OSError:
            pass
        wait(1)
        try:
            each = nuc.banks(plant.read(["RODS_QUANTITY"] + nuc.BANKS_ACTUAL))
        except nuc.Down:
            continue
        if each and min(each) >= 99.9:
            return True
    return False


def main(args):
    live = "--live" in args
    args = [a for a in args if a != "--live"]
    plant = nuc.Plant(nuc.Log(nuc.ROOT / "pilot-log.jsonl"), live=live)
    if args[:1] == ["look"]:
        out = look(plant)
    elif args[:1] == ["read"] and len(args) > 1:
        if any(n.startswith("FUN_") or "*" in n for n in args[1:]):
            raise Refused("give whole names, and no FUN_ names")
        out = plant.read(args[1:])
    elif args[:1] == ["names"]:
        text = args[1].upper() if len(args) > 1 else ""
        out = dict(zip(("read", "command"), ([n for n in group if text in n] for group in names(plant))))
    elif args[:1] == ["set"] and len(args) == 3:
        out = set_value(plant, args[1], args[2])
    elif args == ["scram"]:
        out = {"all_rods_in": scram(plant)}
    else:
        sys.exit(__doc__)
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return out


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (Refused, nuc.Down, OSError) as e:
        sys.exit(f"error: {e}")
