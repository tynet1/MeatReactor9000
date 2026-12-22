"""Synthetic-only R0 evaluation. No game or provider network clients."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import random
import statistics
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

STATUSES = {"normal", "attention", "unknown"}


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError(f"non-JSON constant: {value}")


def decode(raw):
    return json.loads(raw, object_pairs_hook=_pairs, parse_constant=_reject_constant)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def natural(value):
    return type(value) is int and value >= 0


@dataclass(frozen=True)
class Scenario:
    manifest: dict
    manifest_hash: str
    prompt: str
    observations: tuple
    labels: dict


def load_scenario(root: Path, manifest_path: Path) -> Scenario:
    # Optional evaluation dependency; the game adapter remains dependency-free.
    from jsonschema import Draft202012Validator

    root = root.resolve()
    boundary = (root / "benchmarks").resolve(strict=True)
    if not boundary.is_relative_to(root):
        raise ValueError("benchmark directory escapes repository")

    def read(path):
        resolved = (root / path).resolve(strict=True)
        if not resolved.is_relative_to(boundary) or not resolved.is_file():
            raise ValueError("artifact outside benchmarks")
        return resolved.read_bytes()

    raw = read(manifest_path)
    m = decode(raw)
    schema = decode(read(Path("benchmarks/manifest.schema.json")))
    validator = Draft202012Validator(schema)
    validator.validate(m)
    # JSON Schema permits integer-valued floats; enforce actual JSON integers.
    for value in (m["schema_version"], m["revision"], *m["budget"].values(),
                  m["observation"]["scheduled_count"], m["observation"]["deadline_ms"],
                  m["trials"]["repetitions"], m["trials"]["scheduling_seed"]):
        if not natural(value):
            raise ValueError("integer fields must be JSON integers")
    if m["trials"]["model_seed"] is not None and not natural(m["trials"]["model_seed"]):
        raise ValueError("invalid model seed")
    if m["source"]["kind"] != "synthetic":
        raise ValueError("recorded replay is not supported")
    count = m["observation"]["scheduled_count"]
    if m["budget"]["max_attempts"] < count:
        raise ValueError("attempt cap below scheduled count")

    def artifact(ref):
        data = read(Path(ref["path"]))
        if digest(data) != ref["sha256"]:
            raise ValueError("artifact hash mismatch: " + ref["path"])
        return data

    obs = decode(artifact(m["source"]["observations"]))
    labels = decode(artifact(m["source"]["reference_labels"]))
    prompt = artifact(m["prompt"]).decode("utf-8")
    if not prompt.strip() or not isinstance(obs, list) or not isinstance(labels, list):
        raise ValueError("invalid artifacts")
    if len(obs) != count or len(labels) != count:
        raise ValueError("scheduled count mismatch")

    def valid_id(row):
        return (isinstance(row, dict) and isinstance(row.get("observation_id"), str)
                and bool(row["observation_id"]))

    for row in obs:
        if not valid_id(row) or set(row) != {"observation_id", "game_ui"}:
            raise ValueError("invalid synthetic observation")
        ui = row["game_ui"]
        if not isinstance(ui, dict) or set(ui) - {"status_banner"}:
            raise ValueError("invalid synthetic UI")
        if ui.get("status_banner") is not None and not isinstance(ui["status_banner"], str):
            raise ValueError("invalid synthetic banner")
    for row in labels:
        if (not valid_id(row) or set(row) != {"observation_id", "status"}
                or not isinstance(row["status"], str) or row["status"] not in STATUSES):
            raise ValueError("invalid reference label")
    ids = [row["observation_id"] for row in obs]
    label_map = {row["observation_id"]: row["status"] for row in labels}
    if len(set(ids)) != count or len(label_map) != count or set(ids) != set(label_map):
        raise ValueError("observation/label IDs must be unique and match")
    return Scenario(m, digest(raw), prompt, tuple(obs), label_map)


def parse_status(raw: str | None) -> str | None:
    try:
        value = decode(raw)
        if (isinstance(value, dict) and set(value) == {"status"}
                and isinstance(value["status"], str) and value["status"] in STATUSES):
            return value["status"]
    except (ValueError, TypeError, RecursionError):
        pass
    return None


@dataclass(frozen=True)
class Reply:
    text: str | None
    outcome: str = "response_received"
    cost_microusd: int | None = 0
    returned_model: str | None = None
    finish_reason: str | None = None
    token_usage: dict | None = None


class Provider(Protocol):
    """Internal synchronous seam. A future real provider must enforce timeout and cost bounds."""
    name: str
    model: str
    price_snapshot_id: str

    def reserve(self, prompt: str, observation: dict, completion_cap: int) -> int: ...
    def assess(self, prompt: str, observation: dict, completion_cap: int,
               timeout_ms: float) -> Reply: ...


class MockProvider:
    name = "mock"
    price_snapshot_id = "mock-zero-v1"

    def __init__(self, model="echo"):
        if model not in {"echo", "unknown"}:
            raise ValueError("unknown mock model")
        self.model = model

    def reserve(self, prompt, observation, completion_cap):
        return 0

    def assess(self, prompt, observation, completion_cap, timeout_ms):
        status = observation["game_ui"].get("status_banner")
        if self.model == "unknown" or status not in STATUSES:
            status = "unknown"
        return Reply(json.dumps({"status": status}), returned_model=self.model,
                     finish_reason="mock")


@dataclass
class Ledger:
    cap: int
    max_attempts: int
    known: int = 0
    attempts: int = 0
    pending: dict = field(default_factory=dict)

    def reserve(self, attempt, amount):
        if not natural(amount) or attempt in self.pending:
            raise ValueError("invalid reservation")
        if self.attempts >= self.max_attempts:
            return "attempt_limit"
        if self.known + sum(self.pending.values()) + amount > self.cap:
            return "budget_exhausted"
        self.pending[attempt] = amount
        self.attempts += 1
        return None

    def settle(self, attempt, cost):
        if cost is None:
            return False
        if not natural(cost):
            raise ValueError("invalid charge")
        reserved = self.pending.pop(attempt)
        self.known += cost
        return cost > reserved


class EventLog:
    def __init__(self, path, run_id):
        self.file = path.open("x", encoding="utf-8", newline="\n")
        self.run_id = run_id
        self.start = time.monotonic_ns()
        self.seq = 0

    def elapsed(self):
        return (time.monotonic_ns() - self.start) / 1_000_000

    def emit(self, kind, **data):
        event = dict(schema_version=1, run_id=self.run_id, seq=self.seq,
                     timestamp=datetime.now(timezone.utc).isoformat(),
                     elapsed_ms=self.elapsed(), type=kind, data=data)
        self.file.write(json.dumps(event, allow_nan=False) + "\n")
        self.file.flush()
        self.seq += 1
        return event


def summary(scores, labels):
    correct = sum(scores.get(key) == label for key, label in labels.items())
    valid = sum(scores.get(key) in STATUSES for key in labels)
    count = len(labels)
    return dict(scheduled_count=count, correct_count=correct, valid_on_time_count=valid,
                score=100 * correct / count, coverage=valid / count)


def run(scenario, provider, output: Path, cohort, trial, software_commit=None):
    """One trial, serial requests. Only the CLI's built-in mock providers are exposed."""
    m = scenario.manifest
    b = m["budget"]
    ledger = Ledger(b["cap_microusd"], b["max_attempts"])
    run_id = uuid.uuid4().hex
    output.mkdir(parents=True, exist_ok=True)
    path = output / f"{run_id}.jsonl"
    log = EventLog(path, run_id)
    scores = {}
    outcome, reason = "completed", None
    intervention_count = 0
    outcomes = {}
    latencies = []
    comparable = True
    try:
        log.emit("run_started", cohort_id=cohort, scenario_id=m["scenario_id"],
                 scenario_revision=m["revision"], provider=provider.name,
                 requested_model=provider.model, trial=trial,
                 manifest_sha256=scenario.manifest_hash, prompt_sha256=m["prompt"]["sha256"],
                 artifact_sha256s={k: m["source"][k]["sha256"] for k in ("observations", "reference_labels")},
                 software_commit=software_commit, adapter_revision=None,
                 scorer_revision=m["scoring"]["revision"], price_snapshot_id=provider.price_snapshot_id,
                 inference_parameters={"completion_token_cap": b["completion_token_cap"],
                                       "reasoning_mode": None, "model_seed": None},
                 message_wrapper_revision="mock-v1", host_details={"os": platform.system(),
                     "architecture": platform.machine(), "runtime": platform.python_version()},
                 source_game_build=None)
        for row in scenario.observations:
            oid = row["observation_id"]
            observation = decode(json.dumps(row))
            start = log.emit("observation", observation_id=oid)["elapsed_ms"]
            deadline = start + m["observation"]["deadline_ms"]
            attempt_id = f"attempt-{ledger.attempts + 1}"
            amount = provider.reserve(scenario.prompt, observation, b["completion_token_cap"])
            if log.elapsed() >= deadline:
                outcomes[oid] = "timeout"
                log.emit("assessment", observation_id=oid, attempt_id=None,
                         valid=False, on_time=False, outcome="timeout", status=None)
                continue
            denied = ledger.reserve(attempt_id, amount)
            if denied:
                outcome = reason = denied
                break
            log.emit("request_started", observation_id=oid, attempt_id=attempt_id,
                     reserved_cost_microusd=amount)
            requested = log.elapsed()
            remaining = deadline - requested
            try:
                reply = (provider.assess(scenario.prompt, observation, b["completion_token_cap"], remaining)
                         if remaining > 0 else Reply(None, "timeout", 0))
            except TimeoutError:
                reply = Reply(None, "timeout", None)
            except Exception:
                reply = Reply(None, "provider_error", None)
            ended = log.elapsed()
            latencies.append(ended - requested)
            late = ended > deadline
            overrun = ledger.settle(attempt_id, reply.cost_microusd)
            if reply.returned_model is not None and reply.returned_model != provider.model:
                comparable = False
            log.emit("request_finished", attempt_id=attempt_id, latency_ms=ended-requested,
                     observation_elapsed_ms=ended-start, outcome="timeout" if late else reply.outcome,
                     returned_model=reply.returned_model, finish_reason=reply.finish_reason,
                     response_text=None if late else reply.text,
                     token_usage=None if late else reply.token_usage,
                     cost_microusd=None if late else reply.cost_microusd)
            if late:
                log.emit("late_response", attempt_id=attempt_id, returned_model=reply.returned_model,
                         finish_reason=reply.finish_reason, response_text=reply.text,
                         token_usage=reply.token_usage, cost_microusd=reply.cost_microusd)
            status = None if late or reply.outcome != "response_received" else parse_status(reply.text)
            result = ("timeout" if late or reply.outcome == "timeout" else
                      "completion_cap" if reply.outcome == "completion_cap" else
                      "missing" if reply.outcome != "response_received" else
                      "valid" if status is not None else "invalid")
            scores[oid] = status
            outcomes[oid] = result
            log.emit("assessment", observation_id=oid, attempt_id=attempt_id, valid=status is not None,
                     on_time=not late and reply.outcome != "timeout", outcome=result, status=status)
            if overrun:
                outcome, reason = "budget_exhausted", "reservation_overrun"
                break
            if reply.outcome in {"provider_error", "transport_error"}:
                outcome, reason = "provider_error", reply.outcome
                break
    except KeyboardInterrupt:
        outcome, reason = "human_abort", "keyboard_interrupt"
        intervention_count += 1
        log.emit("intervention", actor="operator", category="abort", observation_id=None,
                 reason=reason, effect="run stopped")
    except Exception:
        outcome, reason = "infrastructure_error", "internal_failure"
        raise
    finally:
        report = summary(scores, scenario.labels)
        confusion = {label: {answer: 0 for answer in sorted(STATUSES) + ["missing/invalid"]}
                     for label in sorted(STATUSES)}
        for oid, label in scenario.labels.items():
            confusion[label][scores.get(oid) or "missing/invalid"] += 1
        report.update(confusion=confusion, latency_sample_count=len(latencies),
                      latency_median_ms=statistics.median(latencies) if latencies else None,
                      latency_p95_ms=sorted(latencies)[math.ceil(.95 * len(latencies))-1] if latencies else None,
                      outcome=outcome, stop_reason=reason, attempt_count=ledger.attempts,
                      intervention_count=intervention_count, known_cost_microusd=ledger.known,
                      unresolved_reserved_microusd=sum(ledger.pending.values()),
                      unresolved_attempt_count=len(ledger.pending), comparable=comparable,
                      completion_cap_count=list(outcomes.values()).count("completion_cap"))
        log.emit("run_finished", **report)
        log.file.close()
    return path, report


def rescore(scenario, path):
    """Reparse visible responses, never reuse the stored assessment or call an agent."""
    scores, attempts, starts = {}, {}, set()
    with path.open(encoding="utf-8") as f:
        events = [decode(line) for line in f]
    if not events or events[0]["type"] != "run_started":
        raise ValueError("missing run header")
    first = events[0]
    if first["data"]["manifest_sha256"] != scenario.manifest_hash:
        raise ValueError("log does not match manifest")
    ended = False
    observed = set()
    deadline = scenario.manifest["observation"]["deadline_ms"]
    for seq, event in enumerate(events):
        if event["seq"] != seq or event["run_id"] != first["run_id"] or event["schema_version"] != 1:
            raise ValueError("invalid event sequence")
        kind, data = event["type"], event["data"]
        if ended and kind != "late_response":
            raise ValueError("unexpected event after run end")
        if kind == "observation":
            oid = data["observation_id"]
            if oid not in scenario.labels or oid in observed:
                raise ValueError("invalid observation event")
            observed.add(oid)
        elif kind == "request_started":
            aid, oid = data["attempt_id"], data["observation_id"]
            if aid in attempts or oid not in observed or oid in starts:
                raise ValueError("invalid attempt")
            attempts[aid] = oid
            starts.add(oid)
        elif kind == "request_finished":
            oid = attempts.pop(data["attempt_id"])
            if (data["outcome"] == "response_received"
                    and 0 <= data["observation_elapsed_ms"] <= deadline):
                scores[oid] = parse_status(data["response_text"])
        elif kind == "run_finished":
            ended = True
    if not ended:
        raise ValueError("incomplete log")
    return dict(scorer_revision="replay-status-v1", **summary(scores, scenario.labels))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--manifest", type=Path, default=Path("benchmarks/manifests/replay-smoke.json"))
    parser.add_argument("--output", type=Path, default=Path("data/evaluations"))
    parser.add_argument("--rescore", type=Path)
    parser.add_argument("--software-commit", default=None)
    args = parser.parse_args(argv)
    scenario = load_scenario(args.root, args.manifest)
    if args.rescore:
        print(json.dumps(rescore(scenario, args.rescore), indent=2))
        return
    cohort = uuid.uuid4().hex
    rng = random.Random(scenario.manifest["trials"]["scheduling_seed"])
    results = {"echo": [], "unknown": []}
    for trial in range(1, scenario.manifest["trials"]["repetitions"] + 1):
        models = list(results)
        rng.shuffle(models)
        for model in models:
            path, report = run(scenario, MockProvider(model), args.output, cohort, trial, args.software_commit)
            results[model].append(dict(log=str(path), trial=trial, **report))
    print(json.dumps({"cohort_id": cohort, "synthetic_mock_only": True,
                      "models": results, "descriptive_scores": {k: {"mean": statistics.mean(r["score"] for r in rows),
                          "median": statistics.median(r["score"] for r in rows),
                          "stdev": statistics.stdev(r["score"] for r in rows) if len(rows) > 1 else None}
                          for k, rows in results.items()}}, indent=2))


if __name__ == "__main__":
    main()
