import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from meatreactor9000.evaluate import Ledger, MockProvider, Reply, digest, load_scenario, parse_status, rescore, run

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = Path("benchmarks/manifests/replay-smoke.json")

class TestEvaluation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        shutil.copytree(ROOT / "benchmarks", self.root / "benchmarks")
        self.scenario = load_scenario(self.root, MANIFEST)
        self.out = self.root / "logs"

    def change(self, edit):
        p = self.root / MANIFEST
        m = json.loads(p.read_text())
        edit(m)
        p.write_text(json.dumps(m))
        return load_scenario(self.root, MANIFEST)

    def test_strict_parse(self):
        for bad in (None, "", "{}", '["normal"]', '{"status":"bad"}',
                    '{"status":"normal","status":"attention"}', '{"status":"normal","x":1}',
                    '{"status":[]}', '{"status":NaN}'):
            self.assertIsNone(parse_status(bad), bad)
        self.assertEqual(parse_status(' {"status":"unknown"} '), "unknown")

    def test_log_rescore(self):
        path, result = run(self.scenario, MockProvider(), self.out, "test", 1)
        self.assertEqual(result["score"], 100)
        self.assertEqual(result["attempt_count"], 4)
        self.assertEqual(rescore(self.scenario, path)["score"], 100)
        events = [json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual([e["seq"] for e in events], list(range(len(events))))
        self.assertEqual(events[-1]["type"], "run_finished")
        for e in events:
            if e["type"] == "assessment":
                e["data"]["status"] = "attention"
        path.write_text("\n".join(json.dumps(e) for e in events) + "\n")
        self.assertEqual(rescore(self.scenario, path)["score"], 100)

    def test_wrong_answers(self):
        _, result = run(self.scenario, MockProvider("unknown"), self.out, "test", 1)
        self.assertEqual(result["score"], 25)
        self.assertEqual(result["coverage"], 1)

    def test_budget_denial(self):
        class Costly(MockProvider):
            def reserve(self, *args):
                return 600_000
            def assess(self, *args):
                return Reply('{"status":"normal"}', cost_microusd=600_000)
        path, result = run(self.scenario, Costly(), self.out, "test", 1)
        self.assertEqual(result["outcome"], "budget_exhausted")
        self.assertEqual(result["score"], 25)
        self.assertEqual(result["scheduled_count"], 4)
        self.assertEqual(rescore(self.scenario, path)["score"], 25)

    def test_unknown_charge(self):
        class Unknown(MockProvider):
            def reserve(self, *args):
                return 600_000
            def assess(self, *args):
                raise TimeoutError()
        path, result = run(self.scenario, Unknown(), self.out, "test", 1)
        self.assertEqual(result["unresolved_reserved_microusd"], 600_000)
        self.assertEqual(result["known_cost_microusd"], 0)
        self.assertEqual(rescore(self.scenario, path)["score"], 0)

    def test_truncation_and_late(self):
        scenario = self.change(lambda m: m["observation"].update(deadline_ms=100))
        class Slow(MockProvider):
            calls = 0
            def assess(self, *args):
                self.calls += 1
                if self.calls == 1:
                    time.sleep(.15)
                    return Reply('{"status":"normal"}')
                return Reply('{"status":"attention"}', outcome="completion_cap")
        path, result = run(scenario, Slow(), self.out, "test", 1)
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["attempt_count"], 4)
        self.assertEqual(result["completion_cap_count"], 3)
        self.assertIn('"type": "late_response"', path.read_text())
        self.assertEqual(rescore(scenario, path)["score"], 0)

    def test_overrun(self):
        class Overrun(MockProvider):
            def assess(self, *args):
                return Reply('{"status":"normal"}', cost_microusd=1)
        _, result = run(self.scenario, Overrun(), self.out, "test", 1)
        self.assertEqual(result["stop_reason"], "reservation_overrun")
        self.assertEqual(result["known_cost_microusd"], 1)

    def test_hash_tampering(self):
        p = self.root / self.scenario.manifest["source"]["reference_labels"]["path"]
        p.write_text("[]")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            load_scenario(self.root, MANIFEST)

    def test_attempt_preflight(self):
        with self.assertRaisesRegex(ValueError, "attempt cap"):
            self.change(lambda m: m["budget"].update(max_attempts=3))

    def test_recorded_rejected(self):
        with self.assertRaisesRegex(ValueError, "recorded replay"):
            self.change(lambda m: m["source"].update(kind="recorded", game_build="example"))

    def test_duplicate_observations(self):
        ref = self.scenario.manifest["source"]["observations"]
        p = self.root / ref["path"]
        obs = json.loads(p.read_text())
        obs[1] = obs[0]
        raw = json.dumps(obs).encode()
        p.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, "IDs"):
            self.change(lambda m: m["source"]["observations"].update(sha256=digest(raw)))

    def test_ledger(self):
        l = Ledger(100, 2)
        self.assertIsNone(l.reserve("a", 50))
        self.assertFalse(l.settle("a", None))
        self.assertEqual(l.reserve("b", 51), "budget_exhausted")
        self.assertIsNone(l.reserve("b", 50))
        self.assertFalse(l.settle("b", 40))
        self.assertEqual(l.reserve("c", 0), "attempt_limit")
        self.assertEqual(l.known, 40)
