"""Turn a recording into the proposed telemetry-v1 replay files.

Writes the observations a model would see, and separately where they came
from. It does not write reference labels: those need a person.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

from .observation import SCHEMA_REVISION
from .recording import RecordingInvalid, freshness_counts, parse_recording

# Changing which observations are included needs a new policy name.
INCLUSION_POLICY = "fresh-only-v1"


def export(recording_path: Path, directory: Path) -> tuple[Path, Path]:
    """Write the observations and provenance files, returning their paths."""
    data = recording_path.read_bytes()
    recording = parse_recording(data)
    included = [item for item in recording.observations if item.freshness.usable]
    if not included:
        raise RecordingInvalid("no fresh observations to export")

    observations = _encode(
        [
            {
                "observation_id": item.observation_id,
                # The version belongs in provenance; it would also tell a
                # model whether the data is synthetic.
                "telemetry": {
                    name: value
                    for name, value in item.observation.values.items()
                    if name != "GAME_VERSION"
                },
            }
            for item in included
        ]
    )
    excluded = freshness_counts(recording)
    excluded.pop("fresh")
    problems = sorted({name for item in included for name in item.observation.problems})
    provenance = _encode(
        {
            "schema_revision": SCHEMA_REVISION,
            "recording_id": recording.recording_id,
            "recording_sha256": hashlib.sha256(data).hexdigest(),
            "observations_sha256": hashlib.sha256(observations).hexdigest(),
            "source_kind": "synthetic" if recording.synthetic else "recorded",
            "game_build": None if recording.synthetic else recording.game_version,
            "game_difficulty": recording.game_difficulty,
            "started_at": recording.started_at.isoformat(),
            "end_reason": recording.end_reason,
            "stale_after": recording.stale_after,
            "inclusion_policy": INCLUSION_POLICY,
            "included_count": len(included),
            "excluded_counts": excluded,
            "gap_count": recording.gap_count,
            "variables_with_problems": problems,
        }
    )

    observations_path = directory / f"{recording.recording_id}-observations.json"
    provenance_path = directory / f"{recording.recording_id}-provenance.json"
    for path in (observations_path, provenance_path):
        if path.exists():
            raise FileExistsError(f"{path} already exists")
    directory.mkdir(parents=True, exist_ok=True)
    observations_path.write_bytes(observations)
    provenance_path.write_bytes(provenance)
    return observations_path, provenance_path


def _encode(value: object) -> bytes:
    return (json.dumps(value, indent=2, allow_nan=False) + "\n").encode()


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m meatreactor9000.export", description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--to", type=Path, default=Path("data/exports"), metavar="DIRECTORY")
    args = parser.parse_args()
    try:
        for path in export(args.recording, args.to):
            print(path)
    except (OSError, RecordingInvalid) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
