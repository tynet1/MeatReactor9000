import json
import socket
import urllib.error
import urllib.request

import pytest

from meatreactor9000 import (
    NuclearesClient,
    RequestFailed,
    ResponseInvalid,
    VariableNotFound,
)


def batch(values):
    return 200, json.dumps({"values": values}).encode()


def test_observe_parses_the_sample_data(client):
    observation = client.observe()
    assert observation.game_version == "SYNTHETIC-1"
    assert observation.is_synthetic
    assert observation.problems == {}
    assert observation.values["CORE_TEMP"] == 300.0
    assert observation.values["GAME_DIFFICULTY"] == 1
    assert observation.values["GENERATOR_0_BREAKER"] is False
    assert observation.values["GENERATOR_2_KW"] is None
    json.dumps(observation.to_dict())


def test_batch_returns_some_text_as_codes(client):
    assert client.read_batch(["CORE_STATE"]) == {"CORE_STATE": "0"}
    assert client.read_one("CORE_STATE") == "SAMPLE_STATE"


def test_alarms_are_read_outside_the_batch(fake, client):
    fake.frame = 3
    assert client.observe().values["ALARMS_ACTIVE"] == "SAMPLE_ALARM"
    batch_request, alarm_request = [path for _, path in fake.requests]
    assert "ALARMS_ACTIVE" not in batch_request
    assert "ALARMS_ACTIVE" in alarm_request


def test_decimal_comma_is_parsed_and_raw_text_kept(fake, client):
    fake.frame = 2
    observation = client.observe()
    assert observation.values["CORE_TEMP"] == 303.0
    assert observation.raw["CORE_TEMP"] == "303,0"


def test_only_get_requests_are_sent(fake, client):
    client.observe()
    client.list_variables()
    client.read_batch(["*"])
    assert {method for method, _ in fake.requests} == {"GET"}


def test_fake_server_refuses_writes(fake):
    request = urllib.request.Request(f"{fake.url}/?variable=CORE_TEMP&value=1", method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with pytest.raises(urllib.error.HTTPError) as caught:
        opener.open(request, timeout=2)
    assert caught.value.code == 405
    caught.value.close()


def test_batch_wildcards(client):
    assert set(client.read_batch(["GENERATOR_*_KW"])) == {
        "GENERATOR_0_KW",
        "GENERATOR_1_KW",
        "GENERATOR_2_KW",
    }


def test_list_variables_leaves_out_writable_ones(client):
    names = client.list_variables()
    assert "CORE_TEMP" in names
    assert "RODS_ALL_POS_ORDERED" not in names


def test_unknown_variable(client):
    with pytest.raises(VariableNotFound):
        client.read_one("NO_SUCH_THING")


@pytest.mark.parametrize("name", ["", "A&value=1", "CORE_TEMP,TIME", "CORE_*", "FUN_PUMP_JAM"])
def test_bad_names_never_reach_the_server(fake, client, name):
    with pytest.raises(ValueError):
        client.read_one(name)
    assert fake.requests == []


def test_missing_and_unreadable_values_are_reported(fake, client):
    del fake.frames[0]["CORE_WEAR"]
    fake.frames[0]["CORE_TEMP"] = "1.234,5"
    observation = client.observe()
    assert observation.values["CORE_WEAR"] is None
    assert observation.values["CORE_TEMP"] is None
    assert set(observation.problems) == {"CORE_WEAR", "CORE_TEMP"}


def test_observation_requires_a_game_version(fake, client):
    fake.frames[0]["GAME_VERSION"] = "null"
    with pytest.raises(ResponseInvalid):
        client.observe()


def test_batch_accepts_json_types_and_string_encoded_values(fake, client):
    fake.override = batch({"a": 1.50, "b": True, "c": None})
    assert client.read_batch(["*"]) == {"A": "1.5", "B": "True", "C": "null"}
    fake.override = batch('{"A": "2"}')
    assert client.read_batch(["*"]) == {"A": "2"}


@pytest.mark.parametrize("body", [b"", b"<html>", b"[]", b"{}", b'{"values": []}', b"\xff"])
def test_malformed_batch_is_rejected(fake, client, body):
    fake.override = 200, body
    with pytest.raises(ResponseInvalid):
        client.read_batch(["*"])


@pytest.mark.parametrize("status", [204, 302, 404, 500])
def test_error_status(fake, client, status):
    fake.override = status, b""
    with pytest.raises(RequestFailed):
        client.read_one("CORE_TEMP")


def test_oversized_response(fake, client, monkeypatch):
    monkeypatch.setattr("meatreactor9000.client.MAX_RESPONSE_BYTES", 10)
    fake.override = 200, b"x" * 11
    with pytest.raises(ResponseInvalid):
        client.read_one("CORE_TEMP")


def test_timeout(fake):
    fake.delay = 0.5
    with pytest.raises(RequestFailed):
        NuclearesClient(fake.url, timeout=0.05).read_one("CORE_TEMP")


def test_server_not_running():
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{unused.getsockname()[1]}"
        with pytest.raises(RequestFailed):
            NuclearesClient(url, timeout=1).read_one("CORE_TEMP")


@pytest.mark.parametrize("url", ["localhost:8785", "https://localhost", "http://", "http://a/?x=1"])
def test_bad_url(url):
    with pytest.raises(ValueError):
        NuclearesClient(url)
