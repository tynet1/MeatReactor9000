"""Connects the game's ClaudeChat window to Claude, through Claude Code signed in with your Claude plan.

    py -3.12 chat_helper.py      (or double-click start-chat.cmd)

Run it on the game's PC and leave it open. It needs Claude Code installed and signed in: run "claude" once and use /login.
Chats count toward the plan's usage limits. API keys in the environment are not passed on, so they are not billed.

It only reads the plant. Claude gets the recent readings and the chat, has no tools, and its answer is only shown as text.

If there is a file plant-history.md next to this script, Claude gets it with every question: what happened before and how this plant
behaves. It is read again each time, so it can be edited while this runs. It is about one player's own plant, so git ignores it.

Optional settings: CLAUDE_EXE (path to claude.exe), CHAT_MODEL (default opus), CHAT_EFFORT (default low),
and NUCLEARES_DIR and NUCLEARES_URL as in nuc.py.
"""
import collections, json, os, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
import nuc

CHAT_DIR = nuc.GAME_DIR / "BepInEx" / "ClaudeChat"
ALIVE = "helper-alive"
ANSWER_SECONDS = 120
HISTORY = nuc.ROOT / "plant-history.md"
SAMPLE_SECONDS = 10
KEEP_SECONDS = 600
LOOK_BACK = (30, 60, 180, 600)  # how long ago the readings in the trend table were taken
MAX_TURNS = 12  # questions with their answers that Claude is reminded of
FRESH_SECONDS = 30

# nuc.NAMES has everything for loop 3 only, which the webserver calls 2. Names the plant doesn't have are left out by the read.
_LOOP = re.compile(r"^(COOLANT_(?:CORE|SEC)(?:_CIRCULATION_PUMP)?|STEAM_GEN|STEAM_TURBINE|GENERATOR|MSCV)_2_")
NAMES = list(dict.fromkeys(
    [n for name in nuc.NAMES for n in ([_LOOP.sub(rf"\g<1>_{i}_", name) for i in range(3)] if _LOOP.match(name) else [name])]
    + [f"RESISTOR_BANK_0{i}_SWITCH" for i in range(1, 5)]))
TREND = """GAME_SIM_SPEED CORE_TEMP CORE_PRESSURE CORE_INTEGRITY CORE_STATE_CRITICALITY RODS_POS_ACTUAL PRESSURIZER_PRESSURE
PRESSURIZER_FILL_LEVEL COOLANT_CORE_PRIMARY_LOOP_LEVEL CONDENSER_VACUUM CONDENSER_TEMPERATURE CONDENSER_VOLUME POWER_DEMAND_MW""".split() + [
    f"{name}_{i}_{what}" for i in range(3) for name, what in (("COOLANT_SEC", "LIQUID_VOLUME"), ("COOLANT_SEC", "PRESSURE"),
                                                             ("STEAM_TURBINE", "RPM"), ("GENERATOR", "KW"))]

SYSTEM = """You are the advisor in a text chat inside the video game Nucleares, a reactor simulator. The player is at the controls and reads you in a small window while playing.

Answer in plain text without Markdown, normally in under 80 words. Start with what matters most: if the readings show danger, say that and the one thing to do now, even if the player asked something else. Name controls and give numbers. If the readings don't show the answer, say so instead of guessing.

You can't operate anything, and you have no tools. If asked to do something in the game, say that you can only advise and tell the player how.

Each question comes with readings from the game's webserver. Names contain a loop number that is one lower than the game shows: _0_ is loop 1, _2_ is loop 3. This is about this game, learned by playing it:
- Rods: 0 is fully out (most power), 100 is fully in. Say "in" or "out" with the number, as they are easily mixed up. More fuel makes each step stronger. Move rods out only at 1x speed and in small steps.
- CORE_STATE_CRITICALITY is the reactivity on the Reactor Power Board. It is about the core's heating in °C per real second at 1x. While heating, 0.05 to 0.10 is comfortable; ease it to 0 from about 300 °C.
- A core at 445 °C has survived once, but treat 370 °C and rising as an emergency: rods in to 100.
- GENERATOR_n_BREAKER True means the breaker is open, so not on the grid. A turbine synchronizes near 3060 rpm.
- When a turbine stops, open its breaker and close its main steam valve first. Steam turning it with the breaker closed can destroy the generator. Close the main steam valve early while a turbine spins up.
- Resistor banks take surplus power and overheat. Bank 1 burned out alone at about 74 MW, and overheated at about 200 MW of surplus with others on. Never touch a bank's slots while it is on: it kills the player.
- Turn external power on before stopping the last turbine, or the plant loses its own power.
- Starting another loop on a hot plant sends in cold water and drops the core temperature quickly.
- A secondary pump at 0 with a hot core means that the steam generator is drying out.
Limits differ between plants, so judge by the trend too."""
HISTORY_INTRO = """

Below are notes from earlier sessions with this player, on this and other plants. Where they differ from the general points above, the notes win. The live readings win over both: a loaded save may be older or newer than the notes. Use what bears on the question, and don't recite the rest.

"""


def write(path, text):
    """Under another name first, so that the other side never reads half of it."""
    part = path.with_name(path.name + ".tmp")
    part.write_text(text, encoding="utf-8")
    for attempt in range(20):
        try:
            return os.replace(part, path)
        except PermissionError:  # Windows: the other side has it open
            time.sleep(0.05)
    os.replace(part, path)


def short(value):
    number = nuc.num(value)
    return str(value) if number is None or isinstance(value, bool) else f"{number:.4g}" if abs(number) < 10000 else f"{number:.0f}"


class Readings:
    """The last ten minutes of the plant, read every ten seconds."""

    def __init__(self, plant, clock=time.monotonic):
        self.plant, self.clock = plant, clock
        self.rows, self.problem = collections.deque(), "not read yet"
        self.lock = threading.Lock()

    def sample(self):
        try:
            row, problem = self.plant.read(NAMES), None
        except nuc.Down as e:
            row, problem = None, str(e)
        with self.lock:
            now, self.problem = self.clock(), problem
            if row:
                self.rows.append((now, row))
            while self.rows and now - self.rows[0][0] > KEEP_SECONDS + SAMPLE_SECONDS * 2:
                self.rows.popleft()

    def text(self):
        with self.lock:
            rows, problem, now = list(self.rows), self.problem, self.clock()
        if not rows:
            return f"No readings: the game's webserver did not answer ({problem}). The player starts it on the tablet's Status page."
        when, last = rows[-1]
        out = []
        if now - when > FRESH_SECONDS:
            out.append(f"WARNING: the webserver stopped answering. These readings are {now - when:.0f} seconds old.")
        out.append("Readings now:\n" + "\n".join(f"{k}={short(v)}" for k, v in last.items()))
        past = []
        for ago in LOOK_BACK:
            row = min(rows, key=lambda r: abs(when - r[0] - ago))
            if abs(when - row[0] - ago) <= SAMPLE_SECONDS * 1.5:
                past.append((ago, row[1]))
        if past:
            past.reverse()
            table = ["Trend, by real seconds before the readings above (game speed may have changed, and a loaded save makes a jump):",
                     "name " + " ".join(f"-{ago}s" for ago, _ in past) + " now"]
            table += [f"{n} " + " ".join(short(row.get(n, "?")) for _, row in past) + " " + short(last[n]) for n in TREND if n in last]
            out.append("\n".join(table))
        return "\n\n".join(out)


class Unavailable(Exception):
    """Claude gave no answer. The text is shown to the player."""


def find_claude():
    usual = pathlib.Path.home() / ".local" / "bin" / ("claude.exe" if os.name == "nt" else "claude")
    return os.environ.get("CLAUDE_EXE") or (str(usual) if usual.exists() else shutil.which("claude"))


def stop_tree(process):
    if os.name == "nt":  # an npm install starts through a .cmd file, whose child would live on
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    process.kill()


class Claude:
    """One Claude Code run per question, without tools, settings, saved sessions or project files."""

    def __init__(self, exe, timeout=ANSWER_SECONDS, history=HISTORY):
        self.timeout, self.history = timeout, history
        self.dir = tempfile.TemporaryDirectory(prefix="nucleares-chat-")  # an empty working folder
        self.system = pathlib.Path(self.dir.name) / "system.txt"
        self.command = [exe, "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config", "--setting-sources", "",
                        "--disable-slash-commands", "--no-session-persistence", "--system-prompt-file", str(self.system),
                        "--model", os.environ.get("CHAT_MODEL") or "opus", "--effort", os.environ.get("CHAT_EFFORT") or "low"]
        # A key in the environment would be used, and billed, instead of the plan.
        self.env = {k: v for k, v in os.environ.items() if k.upper() not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}

    def notes(self):
        """The player's history file, or nothing if there is none."""
        try:
            return self.history.read_text(encoding="utf-8-sig").strip()  # Notepad may have added a byte order mark
        except FileNotFoundError:
            return ""
        except (OSError, UnicodeDecodeError) as e:
            print("Problem: answering without the history, it can't be read:", e, flush=True)
            return ""

    def ask(self, prompt):
        notes = self.notes()
        self.system.write_text(SYSTEM + (HISTORY_INTRO + notes if notes else ""), encoding="utf-8")
        try:
            process = subprocess.Popen(self.command, cwd=self.dir.name, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, encoding="utf-8", errors="replace")
        except OSError as e:
            raise Unavailable(f"Claude Code could not be started: {e}") from e
        try:
            out, err = process.communicate(prompt, timeout=self.timeout)
        except subprocess.TimeoutExpired:
            stop_tree(process)
            process.communicate()
            raise Unavailable(f"Claude did not answer within {self.timeout:g} seconds. Try again.") from None
        try:
            result = json.loads(out)
            text, failed = str(result.get("result") or "").strip(), result.get("is_error")
        except (ValueError, AttributeError):
            text, failed = (out or err).strip(), True
        if failed or process.returncode or not text:
            raise Unavailable("Claude Code reported a problem: " + (text or err.strip() or f"exit code {process.returncode}")[:400])
        return text


class Chat:
    def __init__(self, claude, readings):
        self.claude, self.readings, self.turns = claude, readings, collections.deque(maxlen=MAX_TURNS)

    def prompt(self, question):
        parts = []
        if self.turns:
            parts.append("Earlier in this chat:\n" + "\n".join(f"Player: {q}\nYou: {a}" for q, a in self.turns))
        return "\n\n".join(parts + [self.readings.text(), "The player now writes:\n" + question])

    def answer(self, question):
        """The status line and the text for the window."""
        if question == "/new":
            self.turns.clear()
            return "ok", "New chat."
        try:
            text = self.claude.ask(self.prompt(question))
        except Unavailable as e:
            return "error", str(e)
        self.turns.append((question, text))
        return "ok", text


def serve_once(folder, chat):
    """Answers the questions that are waiting. Each file is removed first, so that none is answered twice."""
    for path in sorted(folder.glob("question-*.txt")):
        try:
            question = path.read_text(encoding="utf-8").strip()
            path.unlink()
        except OSError:
            continue  # in use, or taken back by the window
        print(time.strftime("%H:%M:%S"), "You:", question, flush=True)
        try:
            status, text = chat.answer(question)
        except Exception as e:  # the window must hear about it, and the next question should still work
            status, text = "error", f"The chat helper had a problem: {type(e).__name__}: {e}"
        print(time.strftime("%H:%M:%S"), "Claude:" if status == "ok" else "Problem:", text, flush=True)
        write(folder / path.name.replace("question-", "answer-", 1), f"{status}\n{text}")


def is_alive(folder):
    try:
        return abs(time.time() - (folder / ALIVE).stat().st_mtime) < 6
    except OSError:
        return False


def every(seconds, work):
    def run():
        while True:
            try:
                work()
            except Exception as e:
                print("Problem:", type(e).__name__, e, flush=True)
            time.sleep(seconds)
    threading.Thread(target=run, daemon=True).start()


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # an old console can't show every character
    exe = find_claude()
    if not exe:
        sys.exit("Claude Code was not found. Install it, run it once to sign in, or set CLAUDE_EXE to its path.")
    if not CHAT_DIR.parent.is_dir():
        sys.exit(f"BepInEx was not found in {nuc.GAME_DIR}. Set NUCLEARES_DIR to the game's folder.")
    CHAT_DIR.mkdir(exist_ok=True)
    if is_alive(CHAT_DIR):
        sys.exit("Another chat helper is already running.")
    for old in CHAT_DIR.glob("question-*.txt"):
        old.unlink()
    readings = Readings(nuc.Plant(None))  # not live: it refuses to send commands
    every(1, lambda: (CHAT_DIR / ALIVE).write_text(str(time.time())))
    every(SAMPLE_SECONDS, readings.sample)
    claude = Claude(exe)
    chat = Chat(claude, readings)
    print("Plant history: " + (f"{len(claude.notes())} characters" if claude.notes() else "none"), flush=True)
    print("Ready. Press F8 in the game to chat. Close this window to stop.", flush=True)
    while True:
        serve_once(CHAT_DIR, chat)
        time.sleep(0.2)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
