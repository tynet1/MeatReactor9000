"""Show what changed between two ControlExplorer scans.

Usage: python compare_scans.py BEFORE AFTER [NOISE ...]

A NOISE file is a scan taken with nothing touched. Anything that differs between BEFORE and a NOISE
file changes by itself, so it is left out.
"""
import sys

HEADER = ["object", "id", "component", "field", "type", "value"]


def load(path):
    """Return {(object, id, component, field): [values]}. The files use no quoting."""
    groups = {}
    with open(path, encoding="utf-8", newline="\n") as f:
        if f.readline().rstrip("\n").split("\t") != HEADER:
            sys.exit(f"{path}: not a ControlExplorer scan")
        for number, line in enumerate(f, 2):
            parts = line.rstrip("\n").split("\t")
            if len(parts) != len(HEADER):
                sys.exit(f"{path}:{number}: expected {len(HEADER)} columns, found {len(parts)}")
            groups.setdefault(tuple(parts[:4]), []).append(parts[5])
    return groups


def differing(a, b):
    return {key for key in a.keys() | b.keys() if a.get(key) != b.get(key)}


def show(values):
    return "(absent)" if values is None else " | ".join(values)


def main(args):
    if len(args) < 2:
        sys.exit(__doc__)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    before, after = load(args[0]), load(args[1])
    changed = differing(before, after)
    noise = set()
    for path in args[2:]:
        noise |= differing(before, load(path))
    kept = sorted(changed - noise)

    last = None
    for key in kept:
        if key[:3] != last:
            last = key[:3]
            print(f"\n{key[0]}  #{key[1]}  {key[2]}")
        print(f"    {key[3]}: {show(before.get(key))} -> {show(after.get(key))}")
    print(f"\n{len(kept)} changed, {len(changed & noise)} left out as noise")


if __name__ == "__main__":
    main(sys.argv[1:])
