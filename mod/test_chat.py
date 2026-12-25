"""Offline tests of chat_helper.py, with a made-up webserver and a stand-in for Claude Code."""
import json, os, pathlib, sys, tempfile, time
import chat_helper as ch, nuc


class Plant:
    def __init__(self): self.row, self.down = {"CORE_TEMP": 300.0, "GAME_SIM_SPEED": 1}, False
    def read(self, names):
        if self.down: raise nuc.Down("refused")
        return dict(self.row)


class FakeClaude:
    def __init__(self): self.prompts, self.fail = [], None
    def ask(self, prompt):
        self.prompts.append(prompt)
        if self.fail: raise self.fail
        return f"answer {len(self.prompts)}"


def readings():
    now, plant = [0.0], Plant()
    return now, plant, ch.Readings(plant, lambda: now[0])


def test_names():
    assert len(ch.NAMES) == len(set(ch.NAMES)) and set(nuc.NAMES) <= set(ch.NAMES)
    for name in ("GENERATOR_0_KW", "COOLANT_SEC_1_LIQUID_VOLUME", "COOLANT_CORE_CIRCULATION_PUMP_1_SPEED", "STEAM_TURBINE_0_RPM", "MSCV_1_OPENING_ACTUAL"):
        assert name in ch.NAMES, name
    assert set(ch.TREND) <= set(ch.NAMES)


def test_read_only():
    try: nuc.Plant(None).post("RODS_ALL_POS_ORDERED", 0)
    except RuntimeError: pass
    else: raise AssertionError("the helper's plant took a command")


def test_trend_and_old_readings():
    now, plant, r = readings()
    assert "No readings" in r.text()
    for i in range(20):
        now[0] = i * 10.0
        plant.row["CORE_TEMP"] = 300.0 + i
        r.sample()
    text = r.text()
    assert "CORE_TEMP=319" in text and "CORE_TEMP 301 313 316 319" in text and "-180s -60s -30s now" in text, text
    assert "WARNING" not in text
    plant.down = True
    now[0] += 60
    r.sample()
    assert "60 seconds old" in r.text()
    now[0] += 1000
    r.sample()
    assert "No readings" in r.text()


def test_chat():
    claude, r = FakeClaude(), readings()[2]
    chat = ch.Chat(claude, r)
    assert chat.answer("how am I doing?") == ("ok", "answer 1")
    chat.answer("and now?")
    assert "Player: how am I doing?\nYou: answer 1" in claude.prompts[1] and claude.prompts[1].endswith("and now?")
    claude.fail = ch.Unavailable("not signed in")
    assert chat.answer("lost?") == ("error", "not signed in")
    claude.fail = None
    chat.answer("again")
    assert "lost?" not in claude.prompts[-1]
    chat.answer("/new")
    chat.answer("fresh")
    assert "Earlier" not in claude.prompts[-1]


def test_files():
    with tempfile.TemporaryDirectory() as d:
        folder, claude = pathlib.Path(d), FakeClaude()
        chat = ch.Chat(claude, readings()[2])
        (folder / "question-5.txt").write_text("är det varmt?", encoding="utf-8")
        ch.serve_once(folder, chat)
        assert [p.name for p in folder.iterdir()] == ["answer-5.txt"]
        assert (folder / "answer-5.txt").read_text(encoding="utf-8") == "ok\nanswer 1"
        claude.fail = ValueError("odd")
        (folder / "question-6.txt").write_text("x")
        ch.serve_once(folder, chat)
        assert (folder / "answer-6.txt").read_text().startswith("error\n")


def test_history():
    """It is read for every question, so an edit counts at once."""
    with tempfile.TemporaryDirectory() as d:
        file = pathlib.Path(d) / "history.md"
        claude = ch.Claude(sys.executable, history=file)
        claude.command = [sys.executable, "-c", "import json; print(json.dumps({'result': open('system.txt', encoding='utf-8').read()}))"]
        assert claude.ask("x") == ch.SYSTEM
        for text in ("Core likes 317 °C.", "Slot 10 is good."):
            file.write_text(text, encoding="utf-8-sig")
            answer = claude.ask("x")
            assert answer.startswith(ch.SYSTEM) and answer.endswith("\n\n" + text), answer[-200:]
        file.write_bytes(b"\xff\xfe\xff")
        assert claude.ask("x") == ch.SYSTEM


def test_claude_process():
    """The real process handling, with a script in place of Claude Code."""
    if os.name == "nt": return print("  (skipped on Windows)")
    with tempfile.TemporaryDirectory() as d:
        exe = pathlib.Path(d) / "claude"
        def script(body):
            exe.write_text(f"#!{sys.executable}\nimport json, os, sys, time\n{body}\n")
            exe.chmod(0o755)
        os.environ["ANTHROPIC_API_KEY"] = "made-up"
        try:
            script("print(json.dumps({'result': json.dumps([sys.argv[1:], sys.stdin.read(), 'ANTHROPIC_API_KEY' in os.environ, os.listdir('.')])}))")
            args, prompt, key, files = json.loads(ch.Claude(str(exe)).ask("hej å"))
        finally:
            del os.environ["ANTHROPIC_API_KEY"]
        assert prompt == "hej å" and not key and files == ["system.txt"]
        assert args[args.index("--tools") + 1] == "" and "--strict-mcp-config" in args
        for body, expected in (("print(json.dumps({'result': 'Please run /login', 'is_error': True})); sys.exit(1)", "/login"),
                               ("sys.exit('broken')", "broken"), ("time.sleep(30)", "within 0.5")):
            script(body)
            start = time.monotonic()
            try: ch.Claude(str(exe), timeout=0.5 if "sleep" in body else 20).ask("x")
            except ch.Unavailable as e: assert expected in str(e), e
            else: raise AssertionError(body)
            assert time.monotonic() - start < 10


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("ok", name)
