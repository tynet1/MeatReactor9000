"""Reads the city's answer on the tablet by hand; drive.py does this by itself.

    py -3.12 city_answer.py --live            shows the messages and the approved time
    py -3.12 city_answer.py --live --write    also writes it to close-not-before, if it is clear and there is none yet
"""
import sys, time
import drive, nuc


def main(plant, write, folder=nuc.ROOT, wait=time.sleep):
    lines = []
    for control, state in drive.READ_CITY:
        result = plant.mod(control, state, 10)
        if control == "LIST":
            lines = result.get("lines") or []
        wait(1.5)
    limit = drive.approved_time(lines)
    print("\n".join(lines))
    print("approved, in plant minutes since day 0:", limit)
    path = folder / drive.CLOSE_FILE
    if write and limit is not None and not path.exists():
        path.write_text(str(limit))
        print("written to", path.name)
    return limit


if __name__ == "__main__":
    main(nuc.Plant(nuc.Log(nuc.ROOT / "city-log.jsonl"), live="--live" in sys.argv), "--write" in sys.argv)
