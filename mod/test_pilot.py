"""Offline tests for pilot.py and control.py against a made-up webserver and mod."""
import http.server, json, os, pathlib, tempfile, threading, urllib.parse
import control, nuc, pilot


class Log:
    def write(self, *a, **k): pass


VALUES = {n: 100.0 for n in nuc.BANKS_ACTUAL + nuc.BANKS_ORDERED}
VALUES.update(GAME_SIM_SPEED=1, RODS_QUANTITY=24, CORE_TEMP=300.5, CORE_STATE_CRITICALITY=0.02, GENERATOR_0_BREAKER=True, GENERATOR_1_BREAKER=True,
              GENERATOR_2_BREAKER=False, COOLANT_CORE_CIRCULATION_PUMP_2_SPEED=50, MSCV_2_OPENING_ACTUAL=15.0, MSCV_2_OPENING_ORDERED=15.0,
              RESISTOR_BANKS_JSON=json.dumps({"resistors": {"Resistor_Bank_01": {"IsInstalled": 1, "Temperature": 28.04}, "Resistor_Bank_02": {"IsInstalled": 0, "Temperature": 15}}}))
COMMANDS = ["RODS_ALL_POS_ORDERED", "MSCV_2_OPENING_ORDERED", "FUN_BANG"] + nuc.BANKS_ORDERED
linked, asked, sent = {0, 1, 2}, [], []


class Server(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def reply(self, text, code=200):
        self.send_response(code); self.end_headers(); self.wfile.write(text.encode())

    def do_GET(self):
        if self.path == "/health":
            return self.reply('{"ok": true}')
        q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).items()}
        if q["variable"] == "WEBSERVER_LIST_VARIABLES":
            return self.reply("GET:" + ",".join(VALUES) + "\nPOST:" + ",".join(COMMANDS))
        wanted = q["value"].split(",")
        self.reply(json.dumps({"values": {n: VALUES[n] for n in wanted if n in VALUES}, "errors": {"unknown": [n for n in wanted if n not in VALUES]}}))

    def do_POST(self):
        if self.path == "/request":
            asked.append((self.headers["X-Token"], self.rfile.read(int(self.headers["Content-Length"])).decode()))
            return self.reply('{"outcome": "success"}') if self.headers["X-Token"] == "right" else self.reply("wrong token", 403)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).items()}
        name, value = q["variable"], float(q["value"]); sent.append((name, value))
        for i in range(9):
            if name == f"ROD_BANK_POS_{i}_ORDERED" or name == "RODS_ALL_POS_ORDERED" and i in linked:
                VALUES[f"ROD_BANK_POS_{i}_ORDERED"] = VALUES[f"ROD_BANK_POS_{i}_ACTUAL"] = value
        if name.startswith("MSCV"): VALUES[name] = VALUES["MSCV_2_OPENING_ACTUAL"] = value
        self.reply("")


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_port}/"
plant, dry = nuc.Plant(Log(), live=True, base=base), nuc.Plant(Log(), base=base)
quick = {"wait": lambda s: None}


def refused(call, *a, **k):
    before = len(sent)
    try:
        call(*a, **k)
    except pilot.Refused:
        assert len(sent) == before, "refused, but something was sent"
        return True
    return False


# look: only the loop in use, and the breaker in words
seen = pilot.look(plant)
assert "loop_1" not in seen and seen["loop_3"]["breaker"] == "closed, on the grid" and seen["rods_actual"] == [100.0] * 3 and seen["resistor_bank_C"] == {"Resistor_Bank_01": 28.0}

# commands: without --live nothing goes out, unknown names and game events are refused, and the reading comes back
assert refused(pilot.set_value, dry, "MSCV_2_OPENING_ORDERED", "12", **quick)
assert refused(pilot.set_value, plant, "NOT_A_NAME", "1", **quick) and refused(pilot.set_value, plant, "FUN_BANG", "1", **quick)
answer = pilot.set_value(plant, "MSCV_2_OPENING_ORDERED", "12", **quick)
assert answer["before"]["MSCV_2_OPENING_ACTUAL"] == 15 and answer["after"]["MSCV_2_OPENING_ACTUAL"] == 12

# rods: in is always allowed, out only slowly and at normal speed. 0 is fully out, the mistake that overheated a core
pilot.set_value(plant, "RODS_ALL_POS_ORDERED", "99.5", **quick)
for value in ("0", "98", "-1", "101", "in"):
    assert refused(pilot.set_value, plant, "RODS_ALL_POS_ORDERED", value, **quick), value
VALUES["GAME_SIM_SPEED"] = 0
assert refused(pilot.set_value, plant, "MSCV_2_OPENING_ORDERED", "10", **quick)
VALUES["GAME_SIM_SPEED"] = 4
assert refused(pilot.set_value, plant, "RODS_ALL_POS_ORDERED", "99.2", **quick)
pilot.set_value(plant, "RODS_ALL_POS_ORDERED", "100", **quick)
VALUES["GAME_SIM_SPEED"] = 1
assert refused(pilot.set_value, plant, "ROD_BANK_POS_1_ORDERED", "90", **quick)
kept = VALUES.pop("ROD_BANK_POS_1_ACTUAL")
assert refused(pilot.set_value, plant, "RODS_ALL_POS_ORDERED", "99.8", **quick)
pilot.set_value(plant, "RODS_ALL_POS_ORDERED", "100", **quick)
VALUES["ROD_BANK_POS_1_ACTUAL"] = kept

# scram also reaches banks that aren't linked
linked.intersection_update({0})
VALUES.update({f"ROD_BANK_POS_{i}_{k}": 80.0 for i in range(3) for k in ("ORDERED", "ACTUAL")})
assert refused(pilot.scram, dry, **quick) and pilot.scram(plant, **quick) and min(nuc.banks(VALUES)) == 100

# control.py: the settings file, and the environment over it
for name in ("CONTROL_URL", "CONTROL_TOKEN"): os.environ.pop(name, None)
with tempfile.TemporaryDirectory() as folder:
    os.environ["NUCLEARES_DIR"] = folder
    control.SETTINGS = pathlib.Path(folder) / "settings.json"
    assert control.Mod().url == "http://127.0.0.1:8787" and control.Mod().token == ""
    config = pathlib.Path(folder) / "BepInEx" / "config"; config.mkdir(parents=True)
    (config / "local.controlswitch.cfg").write_text("[Server]\n\n# Sent in the header\nToken = right\n", encoding="utf-8-sig")
    assert control.Mod().token == "right" and control.Mod("http://192.0.2.1:8787").token == ""  # not for another computer
    control.SETTINGS.write_text(json.dumps({"url": base, "token": "right"}), encoding="utf-8-sig")  # as Windows PowerShell writes it
    assert control.Mod().alive() == {"ok": True} and control.Mod().do("LIST", "controls") == {"outcome": "success"}
    assert asked[-1] == ("right", "LIST controls")
    os.environ["CONTROL_TOKEN"] = "wrong"
    try:
        control.Mod().do("LIST", "controls"); raise AssertionError("a wrong token was accepted")
    except control.Refused:
        pass
print("all passed")
