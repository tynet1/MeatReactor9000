"""Operates the game's controls through the ControlSwitch mod, from this PC or another one.

    python control.py LIST controls
    python control.py KEY/PRE_CALENTADORES on

Set CONTROL_URL (default http://127.0.0.1:8787) and CONTROL_TOKEN (from the mod's settings file) first.
From Python: Mod().do("KEY/PRE_CALENTADORES", "on") returns the result as a dict.
"""
import json, os, sys, urllib.error, urllib.request


class Refused(Exception):
    """The mod did not take the request, or did not answer in time."""


class Mod:
    def __init__(self, url=None, token=None, timeout=240):  # a long walk can take 3 minutes
        self.url = (url or os.environ.get("CONTROL_URL") or "http://127.0.0.1:8787").rstrip("/")
        self.token = token or os.environ.get("CONTROL_TOKEN") or ""
        self.timeout = timeout

    def alive(self):
        with urllib.request.urlopen(self.url + "/health", timeout=5) as answer:
            return json.load(answer)

    def do(self, control, state):
        request = urllib.request.Request(self.url + "/request", f"{control} {state}".encode(), {"X-Token": self.token}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as answer:
                return json.load(answer)
        except urllib.error.HTTPError as e:
            raise Refused(f"{e.code}: {e.read().decode(errors='replace')}") from None

    def list(self, what):
        return self.do("LIST", what)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    try:
        print(json.dumps(Mod().do(sys.argv[1], " ".join(sys.argv[2:])), indent=2, ensure_ascii=False))
    except (Refused, OSError) as e:
        sys.exit(f"error: {e}")
