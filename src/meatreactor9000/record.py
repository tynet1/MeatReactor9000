"""Record readings from the game, or the fake server, to a file."""

import argparse
import sys
from pathlib import Path

from .client import DEFAULT_TIMEOUT, DEFAULT_URL, NuclearesClient
from .errors import NuclearesError
from .recording import record


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m meatreactor9000.record", description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    parser.add_argument("--to", type=Path, default=Path("data/recordings"), metavar="DIRECTORY")
    parser.add_argument("--count", type=int, help="how many readings (default: until Ctrl+C)")
    parser.add_argument("--interval", type=float, default=1.0, help="seconds between readings")
    args = parser.parse_args()
    try:
        client = NuclearesClient(args.url, args.timeout)
        for path in record(client, args.to, args.count, args.interval):
            print(f"Recording to {path}", flush=True)
    except ValueError as error:
        parser.error(str(error))
    except (NuclearesError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
