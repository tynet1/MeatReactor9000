"""One timestamped reading of the plant."""

from dataclasses import dataclass
from datetime import datetime

from .variables import Value

SCHEMA_REVISION = "telemetry-v1"

# The fake server reports a version with this prefix, so made-up readings can
# always be told apart from real ones.
SYNTHETIC_VERSION_PREFIX = "SYNTHETIC"


@dataclass(frozen=True)
class Observation:
    captured_at: datetime
    """When the reading finished, in UTC."""

    game_version: str
    values: dict[str, Value]
    """Parsed values. None means the game had no value, or it is listed in `problems`."""

    raw: dict[str, str]
    """The text the game returned for each variable, unmodified."""

    problems: dict[str, str]
    """Variables that were absent or unreadable, with the reason."""

    @property
    def is_synthetic(self) -> bool:
        return self.game_version.startswith(SYNTHETIC_VERSION_PREFIX)

    def to_dict(self) -> dict:
        return {
            "schema_revision": SCHEMA_REVISION,
            "captured_at": self.captured_at.isoformat(),
            "synthetic": self.is_synthetic,
            "game_version": self.game_version,
            "values": self.values,
            "raw": self.raw,
            "problems": self.problems,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Observation":
        """Rebuild an observation from `to_dict` output."""
        if data["schema_revision"] != SCHEMA_REVISION:
            raise ValueError(f"unsupported observation format: {data['schema_revision']!r}")
        return cls(
            datetime.fromisoformat(data["captured_at"]),
            data["game_version"],
            data["values"],
            data["raw"],
            data["problems"],
        )
