import pytest

from meatreactor9000 import NuclearesClient
from meatreactor9000.fake_server import FakeNucleares


@pytest.fixture
def fake():
    with FakeNucleares() as server:
        yield server


@pytest.fixture
def client(fake):
    return NuclearesClient(fake.url, timeout=2)
