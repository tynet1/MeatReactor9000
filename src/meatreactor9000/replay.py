"""Play a recording back as JSON lines, with its original timing."""

import argparse
import json
import sys
from pathlib import Path

from .recording import RecordingInvalid, freshness_counts, load


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m meatreactor9000.replay", description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--speed", type=float, default=1.0, help="2 plays twice as fast")
    parser.add_argument("--summary", action="store_true", help="describe the recording and exit")
    args = parser.parse_args()
    if args.speed <= 0:
        parser.error("--speed must be positive")
    try:
        recording = load(args.recording)
    except (OSError, RecordingInvalid) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if args.summary:
        summary = {
            "recording_id": recording.recording_id,
            "synthetic": recording.synthetic,
            "game_version": recording.game_version,
            "game_difficulty": recording.game_difficulty,
            "end_reason": recording.end_reason,
            "freshness_counts": freshness_counts(recording),
            "gap_count": recording.gap_count,
        }
        print(json.dumps(summary, indent=2))
        return 0
    try:
        for item in recording.play(args.speed):
            line = {
                "observation_id": item.observation_id,
                "elapsed_ms": item.elapsed_ms,
                "freshness": item.freshness.value,
                **item.observation.to_dict(),
            }
            print(json.dumps(line), flush=True)
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
