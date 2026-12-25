"""Operates the game's controls through the ControlSwitch mod, from this PC or another one.

    python control.py LIST controls
    python control.py KEY/PRE_CALENTADORES on

The address (default http://127.0.0.1:8787) and the token (from the mod's settings file) come from CONTROL_URL and
CONTROL_TOKEN, or from a file called .nucleares-control.json in the home folder: {"url": "...", "token": "..."}.
On the game's own PC neither is needed: it finds the token in the mod's settings file. Set NUCLEARES_DIR if the game isn't in Steam's usual folder.
From Python: Mod().do("KEY/PRE_CALENTADORES", "on") returns the result as a dict.
"""
import json, os, pathlib, re, sys, urllib.error, urllib.request

SETTINGS = pathlib.Path.home() / ".nucleares-control.json"  # outside the repository, so that it can't be committed


class Refused(Exception):
    """The mod did not take the request, or did not answer in time."""


def saved(path=None):
    try:
        data = json.loads((path or SETTINGS).read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def local_token():
    """The token from the mod's settings file, on the game's own PC."""
    game = pathlib.Path(os.environ.get("NUCLEARES_DIR", r"C:\Program Files (x86)\Steam\steamapps\common\Nuclear Last Darkness"))
    try:
        found = re.search(r"^Token = (\S+)", (game / "BepInEx" / "config" / "local.controlswitch.cfg").read_text(encoding="utf-8-sig"), re.M)
    except OSError:
        return ""
    return found.group(1) if found else ""


class Mod:
    def __init__(self, url=None, token=None, timeout=240):  # a long walk can take 3 minutes
        file = saved()
        self.url = (url or os.environ.get("CONTROL_URL") or file.get("url") or "http://127.0.0.1:8787").rstrip("/")
        self.token = token or os.environ.get("CONTROL_TOKEN") or file.get("token") or ""
        if not self.token and self.url.startswith("http://127.0.0.1:"):  # never sent to another computer
            self.token = local_token()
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
