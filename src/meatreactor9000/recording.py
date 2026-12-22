"""Record observations to a file and read them back.

A recording is a JSON Lines file covering one run of the game: a header, then
observations and gaps in order, then an end line. A file without an end line
was interrupted. See docs/TELEMETRY.md.
"""

import json
import secrets
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

from .client import NuclearesClient
from .errors import NuclearesError
from .freshness import DEFAULT_STALE_AFTER, Freshness, FreshnessTracker
from .observation import Observation

RECORDING_REVISION = "telemetry-recording-v1"


class RecordingInvalid(Exception):
    """The file is not a recording we can trust."""


@dataclass(frozen=True)
class RecordedObservation:
    observation_id: str
    elapsed_ms: int
    """Time since the recording started, from a monotonic clock."""

    freshness: Freshness
    observation: Observation


@dataclass(frozen=True)
class Recording:
    recording_id: str
    started_at: datetime
    game_version: str
    game_difficulty: int | None
    synthetic: bool
    stale_after: float
    observations: list[RecordedObservation]
    gap_count: int
    """How many reads failed while recording."""

    end_reason: str | None
    """Why recording stopped, or None if it was interrupted."""

    def play(
        self, speed: float = 1.0, sleep: Callable[[float], None] = time.sleep
    ) -> Iterator[RecordedObservation]:
        """Yield the observations with their original spacing, divided by `speed`."""
        if speed <= 0:
            raise ValueError("speed must be positive")
        previous = None
        for item in self.observations:
            if previous is not None:
                sleep((item.elapsed_ms - previous) / 1000 / speed)
            previous = item.elapsed_ms
            yield item


class _Writer:
    def __init__(self, directory: Path, first: Observation, stale_after: float):
        self._started = time.monotonic()
        stamp = first.captured_at.strftime("%Y%m%dT%H%M%SZ")
        self.recording_id = f"rec-{stamp}-{secrets.token_hex(4)}"
        self.path = directory / f"{self.recording_id}.jsonl"
        self._count = 0
        directory.mkdir(parents=True, exist_ok=True)
        # "x" never overwrites. newline="\n" keeps the bytes the same on Windows.
        self._file: TextIO = self.path.open("x", encoding="utf-8", newline="\n")
        self._write(
            {
                "type": "header",
                "recording_revision": RECORDING_REVISION,
                "recording_id": self.recording_id,
                "started_at": first.captured_at.isoformat(),
                "game_version": first.game_version,
                "game_difficulty": first.values.get("GAME_DIFFICULTY"),
                "synthetic": first.is_synthetic,
                "stale_after": stale_after,
            }
        )

    def observation(self, observation: Observation, freshness: Freshness) -> None:
        self._count += 1
        self._write(
            {
                "type": "observation",
                "observation_id": f"{self.recording_id}-{self._count:06d}",
                "elapsed_ms": self._elapsed_ms(),
                "freshness": freshness.value,
                "observation": observation.to_dict(),
            }
        )

    def gap(self, error: NuclearesError) -> None:
        # Only the kind of error: the message can contain a network address.
        self._write(
            {"type": "gap", "elapsed_ms": self._elapsed_ms(), "error": type(error).__name__}
        )

    def end(self, reason: str) -> None:
        self._write({"type": "end", "reason": reason, "observation_count": self._count})
        self.close()

    def close(self) -> None:
        self._file.close()

    def _elapsed_ms(self) -> int:
        return round((time.monotonic() - self._started) * 1000)

    def _write(self, line: dict) -> None:
        self._file.write(json.dumps(line, allow_nan=False) + "\n")
        self._file.flush()


def record(
    client: NuclearesClient,
    directory: Path,
    count: int | None = None,
    interval: float = 1.0,
    stale_after: float = DEFAULT_STALE_AFTER,
    sleep: Callable[[float], None] = time.sleep,
) -> Iterator[Path]:
    """Read the game `count` times, or until interrupted, yielding each file as it is started.

    A new file is started when a new run is detected, and also after failed
    reads: the server stops answering while a save loads, and the clock alone
    cannot reveal a save with the same or a later time. A failed read is logged
    as a gap, except that the first read must succeed.
    """
    if count is not None and count < 1:
        raise ValueError("count must be at least 1")
    if interval < 0:
        raise ValueError("interval cannot be negative")
    tracker = FreshnessTracker(stale_after)
    writer: _Writer | None = None
    reads_failed = False
    taken = 0
    try:
        while count is None or taken < count:
            if taken:
                sleep(interval)
            taken += 1
            try:
                observation = client.observe()
            except NuclearesError as error:
                if writer is None:
                    raise
                writer.gap(error)
                reads_failed = True
                continue
            if writer is not None and reads_failed:
                writer.end("reads_failed")
                writer = None
                tracker = FreshnessTracker(stale_after)
            reads_failed = False
            freshness = tracker.check(observation)
            if writer is not None and freshness is Freshness.NEW_RUN:
                writer.end("new_run")
                writer = None
            if writer is None:
                writer = _Writer(directory, observation, stale_after)
                yield writer.path
            writer.observation(observation, freshness)
        if writer is not None:
            writer.end("count_reached")
    except (KeyboardInterrupt, GeneratorExit):
        if writer is not None:
            writer.end("stopped")
        raise
    finally:
        if writer is not None:
            writer.close()


def load(path: Path) -> Recording:
    """Read a recording, raising `RecordingInvalid` if anything does not add up."""
    return parse_recording(path.read_bytes())


def parse_recording(data: bytes) -> Recording:
    """Like `load`, for the bytes of a recording already in memory."""
    # Every complete line ends in a newline, so what follows the last one is
    # either empty or a line cut off by an interruption.
    *complete, _cut_off = data.split(b"\n")
    try:
        lines = [json.loads(line) for line in complete]
        return _build(lines)
    except (ValueError, KeyError, TypeError, IndexError) as error:
        raise RecordingInvalid(f"not a valid recording: {error!r}") from error


def _build(lines: list[dict]) -> Recording:
    header, *body = lines
    if header["type"] != "header" or header["recording_revision"] != RECORDING_REVISION:
        raise ValueError("missing or unsupported header")

    end_reason = None
    if body and body[-1]["type"] == "end":
        end = body.pop()
        end_reason = end["reason"]
        if end["observation_count"] != sum(line["type"] == "observation" for line in body):
            raise ValueError("observation count does not match the end line")

    observations = []
    gap_count = 0
    elapsed = 0
    for line in body:
        if line["elapsed_ms"] < elapsed:
            raise ValueError("lines are out of order")
        elapsed = line["elapsed_ms"]
        if line["type"] == "gap":
            gap_count += 1
            continue
        if line["type"] != "observation":
            raise ValueError(f"unexpected line type {line['type']!r}")
        expected_id = f"{header['recording_id']}-{len(observations) + 1:06d}"
        if line["observation_id"] != expected_id:
            raise ValueError(f"expected observation {expected_id}")
        observation = Observation.from_dict(line["observation"])
        if observation.game_version != header["game_version"]:
            raise ValueError("game version changes within the recording")
        observations.append(
            RecordedObservation(
                expected_id, elapsed, Freshness(line["freshness"]), observation
            )
        )
    recording = Recording(
        recording_id=header["recording_id"],
        started_at=datetime.fromisoformat(header["started_at"]),
        game_version=header["game_version"],
        game_difficulty=header["game_difficulty"],
        synthetic=header["synthetic"],
        stale_after=header["stale_after"],
        observations=observations,
        gap_count=gap_count,
        end_reason=end_reason,
    )
    if any(item.observation.is_synthetic != recording.synthetic for item in observations):
        raise ValueError("synthetic flag does not match the game version")
    return recording


def freshness_counts(recording: Recording) -> dict[str, int]:
    return dict(Counter(item.freshness.value for item in recording.observations))
