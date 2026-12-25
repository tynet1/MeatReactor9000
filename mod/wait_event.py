"""Waits until one of the named events is in the newest log of a kind, prints it and ends.  py -3.12 wait_event.py fast 3600 FIRST_MEGAWATT ENDED"""
import json, pathlib, sys, time
kind, end, names = sys.argv[1], time.time() + float(sys.argv[2]), set(sys.argv[3:])
folder = pathlib.Path(__file__).resolve().parent / "fast-run"
while time.time() < end:
    logs = sorted(folder.glob(f"{kind}-log-*.jsonl"))
    for line in logs[-1].read_text(encoding="utf-8").splitlines() if logs else []:
        if '"reading"' in line: continue
        try: row = json.loads(line)
        except ValueError: continue
        if row["kind"] in names: print(line); sys.exit()
    time.sleep(1)
print("nothing in time")
