import hashlib
import json

import pytest

from meatreactor9000 import Freshness, RequestFailed
from meatreactor9000.export import export
from meatreactor9000.recording import RecordingInvalid, load, record


@pytest.fixture
def take(fake, client, tmp_path):
    """Record, calling each step in turn between readings."""

    def take(*steps):
        remaining = iter(steps)
        paths = record(
            client, tmp_path / "recordings", len(steps) + 1, sleep=lambda _: next(remaining)()
        )
        return list(paths)

    return take


def test_round_trip(fake, client, take):
    (path,) = take(fake.advance, fake.advance)
    recording = load(path)
    assert recording.synthetic
    assert recording.game_version == "SYNTHETIC-1"
    assert recording.game_difficulty == 1
    assert recording.end_reason == "count_reached"
    assert [item.freshness for item in recording.observations] == [
        Freshness.UNCONFIRMED,
        Freshness.FRESH,
        Freshness.FRESH,
    ]
    last = recording.observations[-1]
    assert last.observation_id == f"{recording.recording_id}-000003"
    assert last.observation.raw == client.observe().raw


def test_a_new_run_starts_a_new_file(fake, take):
    first, second = take(fake.advance, fake.advance, fake.advance, fake.advance)
    assert load(first).end_reason == "new_run"
    assert len(load(first).observations) == 4
    assert [item.freshness for item in load(second).observations] == [Freshness.NEW_RUN]


def test_failed_reads_start_a_new_file(fake, take):
    def fail():
        fake.override = 500, b""

    def recover():
        fake.override = None  # The clock has not moved, as when reloading a save.

    first, second = take(fake.advance, fail, recover, fake.advance)
    before, after = load(first), load(second)
    assert before.end_reason == "reads_failed"
    assert before.gap_count == 1
    assert len(before.observations) == 2
    assert [item.freshness for item in after.observations] == [
        Freshness.UNCONFIRMED,
        Freshness.FRESH,
    ]
    assert "127.0.0.1" not in first.read_text()


def test_first_read_must_succeed(fake, take, tmp_path):
    fake.override = 500, b""
    with pytest.raises(RequestFailed):
        take()
    assert not (tmp_path / "recordings").exists()


def test_ctrl_c_ends_the_file_cleanly(fake, client, tmp_path):
    def interrupt(_):
        raise KeyboardInterrupt

    paths = []
    with pytest.raises(KeyboardInterrupt):
        for path in record(client, tmp_path, sleep=interrupt):
            paths.append(path)
    assert load(paths[0]).end_reason == "stopped"


def test_interrupted_file_keeps_its_complete_lines(fake, take):
    (path,) = take(fake.advance)
    header, first, second, _end = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(header + first + second[:40])
    recording = load(path)
    assert recording.end_reason is None
    assert len(recording.observations) == 1


def _drop_header(lines):
    del lines[0]


def _drop_observation(lines):
    del lines[1]


def _swap_observations(lines):
    lines[1], lines[2] = lines[2], lines[1]


def _hide_synthetic(lines):
    lines[0]["synthetic"] = False


def _change_version(lines):
    lines[2]["observation"]["game_version"] = "SYNTHETIC-2"


def _unknown_revision(lines):
    lines[0]["recording_revision"] = "telemetry-recording-v99"


@pytest.mark.parametrize(
    "damage",
    [
        _drop_header,
        _drop_observation,
        _swap_observations,
        _hide_synthetic,
        _change_version,
        _unknown_revision,
        list.clear,
    ],
)
def test_damaged_recordings_are_rejected(fake, take, damage):
    (path,) = take(fake.advance)
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    damage(lines)
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    with pytest.raises(RecordingInvalid):
        load(path)


def test_play_keeps_the_spacing(fake, take):
    (path,) = take(fake.advance)
    recording = load(path)
    waits = []
    assert list(recording.play(speed=2, sleep=waits.append)) == recording.observations
    first, second = recording.observations
    assert waits == [(second.elapsed_ms - first.elapsed_ms) / 2000]


def test_export_keeps_only_fresh_observations(fake, take, tmp_path):
    def pause():
        for frame in fake.frames:
            frame["GAME_SIM_SPEED"] = "0"

    (path,) = take(fake.advance, pause)
    observations_path, provenance_path = export(path, tmp_path / "exports")
    observations = json.loads(observations_path.read_bytes())
    provenance = json.loads(provenance_path.read_bytes())

    assert [item["observation_id"][-6:] for item in observations] == ["000002"]
    assert observations[0]["telemetry"]["CORE_TEMP"] == 301.5
    assert "SYNTHETIC" not in observations_path.read_text()
    assert provenance["excluded_counts"] == {"unconfirmed": 1, "paused": 1}
    assert provenance["source_kind"] == "synthetic"
    assert provenance["game_build"] is None
    for name, exported in (("recording", path), ("observations", observations_path)):
        digest = hashlib.sha256(exported.read_bytes()).hexdigest()
        assert provenance[f"{name}_sha256"] == digest


def test_export_never_overwrites(fake, take, tmp_path):
    (path,) = take(fake.advance)
    export(path, tmp_path)
    with pytest.raises(FileExistsError):
        export(path, tmp_path)


def test_export_needs_a_fresh_observation(take, tmp_path):
    (path,) = take()
    with pytest.raises(RecordingInvalid):
        export(path, tmp_path)
