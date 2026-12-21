"""Print observations from the game, or the fake server, as JSON lines."""

import argparse
import json
import sys
import time

from .client import DEFAULT_TIMEOUT, DEFAULT_URL, NuclearesClient
from .errors import NuclearesError
from .freshness import FreshnessTracker


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m meatreactor9000", description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    parser.add_argument("--count", type=int, default=1, help="how many observations to take")
    parser.add_argument("--interval", type=float, default=1.0, help="seconds between them")
    parser.add_argument("--list", action="store_true", help="list readable variables and exit")
    args = parser.parse_args()

    try:
        client = NuclearesClient(args.url, args.timeout)
    except ValueError as error:
        parser.error(str(error))
    tracker = FreshnessTracker()
    try:
        if args.list:
            print("\n".join(client.list_variables()))
            return 0
        for index in range(args.count):
            if index:
                time.sleep(args.interval)
            observation = client.observe()
            freshness = tracker.check(observation)
            print(json.dumps({**observation.to_dict(), "freshness": freshness.value}), flush=True)
    except NuclearesError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
