"""The game variables read by default, and how to parse their text values.

All of these were readable in V 2.2.26.229. See RESEARCH.md.
"""

import math
from enum import Enum


class Kind(Enum):
    NUMBER = "number"
    INTEGER = "integer"
    BOOLEAN = "boolean"
    TEXT = "text"


VARIABLES: dict[str, Kind] = {
    # Run identity
    "GAME_VERSION": Kind.TEXT,
    "GAME_DIFFICULTY": Kind.INTEGER,
    # Game clock
    "TIME_STAMP": Kind.TEXT,
    "TIME": Kind.TEXT,
    "TIME_DAY": Kind.INTEGER,
    "GAME_SIM_SPEED": Kind.NUMBER,
    # Plant state
    "CORE_TEMP": Kind.NUMBER,
    "CORE_PRESSURE": Kind.NUMBER,
    "CORE_INTEGRITY": Kind.NUMBER,
    "CORE_WEAR": Kind.NUMBER,
    "RODS_POS_ACTUAL": Kind.NUMBER,
    "ALARMS_ACTIVE": Kind.TEXT,
    "POWER_DEMAND_MW": Kind.NUMBER,
    "GENERATOR_0_KW": Kind.NUMBER,
    "GENERATOR_1_KW": Kind.NUMBER,
    "GENERATOR_2_KW": Kind.NUMBER,
    # True means the breaker is OPEN, so the generator is not connected.
    "GENERATOR_0_BREAKER": Kind.BOOLEAN,
    "GENERATOR_1_BREAKER": Kind.BOOLEAN,
    "GENERATOR_2_BREAKER": Kind.BOOLEAN,
}

# Batch reads return some text variables as numeric codes. The ones above came
# back as text, except that ALARMS_ACTIVE has only been seen empty, so read it
# on its own until a batch is seen with an alarm in it.
READ_SINGLY = frozenset({"ALARMS_ACTIVE"})

Value = float | int | bool | str | None


def parse(text: str, kind: Kind) -> Value:
    """Convert a raw value. Missing values become None; anything unclear raises ValueError."""
    text = text.strip()
    if text == "" or text.lower() == "null":
        return None
    if kind is Kind.TEXT:
        return text
    if kind is Kind.BOOLEAN:
        if text.lower() not in ("true", "false"):
            raise ValueError(f"not a boolean: {text!r}")
        return text.lower() == "true"

    number = _parse_number(text)
    if kind is Kind.INTEGER:
        if not number.is_integer():
            raise ValueError(f"not a whole number: {text!r}")
        return int(number)
    return number


def _parse_number(text: str) -> float:
    # Some locales return decimal commas ("62,3"). With both separators, or
    # several commas, the meaning is a guess, so refuse it.
    if "," in text:
        if "." in text or text.count(",") > 1:
            raise ValueError(f"ambiguous number: {text!r}")
        text = text.replace(",", ".")
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(f"not a finite number: {text!r}")
    return number
