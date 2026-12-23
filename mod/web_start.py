"""Starts the game's webserver through the tablet, for this PC only. Presses nothing if it answers already.

    py -3.12 web_start.py --live      (the mod must be installed; the game must be running, with no menu open)

The address is left empty in the game's window: it then listens on this PC only, and nuc.py finds it there.
"""
import re, sys, time
import nuc

START = "TABLET/Start_webserver"


def up(plant):
    try:
        return bool(plant.read(["GAME_SIM_SPEED"]))
    except nuc.Down:
        return False


def main(plant, log, wait=time.sleep):
    if up(plant):
        log.write("webserver_answers_already")
        return True
    def ask(control, state):
        result = plant.mod(control, state, 10)
        wait(1.5)  # the next page or window needs a moment to appear
        return result
    if ask("PLAYER/tablet", "on").get("outcome") == "no_answer":
        log.write("MOD_DOES_NOT_ANSWER")
        return False
    ask("TABLET/STATUS", "press")
    pressed = ask(START, "press")
    dialog = ask("LIST", "dialog")
    ours = pressed.get("outcome") == "clicked" and dialog.get("open") and dialog.get("opened_by_request")
    if ours and re.fullmatch(r"(?i)web ?server", str(dialog.get("Titulo"))) and not dialog.get("Input"):
        ask("DIALOG/accept", "press")
    else:
        log.write("WEBSERVER_WINDOW_NOT_ACCEPTED", dialog=dialog, detail=pressed.get("detail"))
    for _ in range(8):
        if up(plant):
            break
        wait(0.5)
    ask("PLAYER/tablet", "off")
    ok = up(plant)
    log.write("webserver_started" if ok else "WEBSERVER_DOES_NOT_ANSWER")
    return ok


if __name__ == "__main__":
    log = nuc.Log(nuc.ROOT / "web-start-log.jsonl")
    sys.exit(0 if main(nuc.Plant(log, live="--live" in sys.argv), log) else 1)
