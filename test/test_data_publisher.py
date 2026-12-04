"""Tests for the data publisher protocol and hardware object (needs Redis)."""

import json
import time

import pytest
import redis

from mxcubecore.HardwareObjects.DataPublisher import DataPublisher
from mxcubecore.model.data_publisher import (
    CHANNEL_PREFIX,
    DataPoints,
    SourceDescription,
    collection_key,
    description_key,
    mesh_position,
)
from mxcubecore.utils.data_publisher_client import DataPublisherClient

TEST_DB = 15


@pytest.fixture
def client():
    conn = redis.Redis(db=TEST_DB, decode_responses=True)
    try:
        conn.ping()
    except redis.ConnectionError:
        pytest.skip("Redis not available")
    conn.flushdb()
    yield DataPublisherClient(connection=conn)
    conn.flushdb()


@pytest.fixture
def publisher(client):
    dp = DataPublisher("data_publisher")
    dp.client = client
    return dp


def _subscribe(client, source_id):
    pubsub = client.redis.pubsub(ignore_subscribe_messages=True)
    pubsub.subscribe(CHANNEL_PREFIX + source_id)
    return pubsub


def _frames(pubsub):
    messages = []
    deadline = time.monotonic() + 0.5
    while time.monotonic() < deadline:
        if message := pubsub.get_message(timeout=0.05):
            messages.append(message)
    return messages


class Recorder:
    """Signal receiver; the dispatcher needs bound methods."""

    def __init__(self, ho, signals):
        self.emitted = []
        for signal in signals:
            ho.connect(signal, getattr(self, f"on_{signal}"))

    def on_source(self, value):
        self.emitted.append(("source", value))

    def on_data(self, value):
        self.emitted.append(("data", value))

    def on_log(self, value):
        self.emitted.append(("log", value))


def test_scalar_and_list_points():
    assert DataPoints(x=1, y=2).x == [1.0]
    assert DataPoints(x=[1, 2], y=[3, 4]).y == [3.0, 4.0]


def test_register_and_run(client):
    client.register(SourceDescription(id="scan_1", name="Scan", receiver="here"))
    assert client.sources() == {"scan_1": CHANNEL_PREFIX + "scan_1"}

    client.start("scan_1")
    assert client.get_description("scan_1").running
    client.publish("scan_1", x=0, y=1)
    client.publish("scan_1", x=[1, 2], y=[2, 3])
    assert client.get_data("scan_1") == DataPoints(x=[0, 1, 2], y=[1, 2, 3])

    client.stop("scan_1")
    assert not client.get_description("scan_1").running

    # A new run clears the previous data
    client.start("scan_1")
    assert client.get_data("scan_1").x == []

    client.unregister("scan_1")
    assert client.sources() == {}


def test_frames_are_published(client):
    client.register(SourceDescription(id="s"))
    pubsub = _subscribe(client, "s")
    client.start("s")
    client.publish("s", x=1, y=2)
    client.log("s", "hello")
    client.stop("s")

    types = [json.loads(m["data"])["type"] for m in _frames(pubsub)]
    assert types == ["start", "data", "log", "stop"]


def test_publisher_emits(publisher, client):
    rec = Recorder(publisher, ("source", "data", "log"))

    publisher.register("my_src", "My source", receiver="plot")
    pubsub = _subscribe(client, "my_src")
    publisher.start("my_src")
    publisher.pub("my_src", {"x": 1, "y": 2})
    publisher.log_message("my_src", "msg", "WARNING")
    publisher.stop("my_src")

    for message in _frames(pubsub):
        publisher._handle_message(message)

    emitted = rec.emitted
    assert [s for s, _ in emitted] == ["source", "data", "log", "source"]
    assert emitted[0][1]["receiver"] == "plot"
    assert emitted[1][1] == {"id": "my_src", "x": [1.0], "y": [2.0], "z": None}
    assert emitted[2][1]["level"] == "WARNING"

    desc = publisher.get_description(include_data=True)
    assert len(desc) == 1
    assert desc[0]["values"]["y"] == [2.0]


def test_legacy_frame(publisher, client):
    """Frames from older producers (scalar data dict) are still accepted."""
    rec = Recorder(publisher, ("data",))
    client.register(SourceDescription(id="old"))
    publisher._handle_message(
        {
            "channel": CHANNEL_PREFIX + "old",
            "data": json.dumps({"type": "data", "data": {"x": 1, "y": 2}}),
        }
    )
    assert rec.emitted == [("data", {"id": "old", "x": [1.0], "y": [2.0], "z": None})]


def test_z_values(client):
    """z (e.g. a colour value for 1D sources) is stored with the points."""
    client.register(SourceDescription(id="z", axis_labels=["image", "hits", "res"]))
    client.start("z")
    client.publish("z", x=[1, 2], y=[10, 20], z=[2.5, 3.0])
    assert client.get_data("z") == DataPoints(x=[1, 2], y=[10, 20], z=[2.5, 3.0])


def test_collection_key():
    assert collection_key("/data/raw/", "prot-x1", 2) == "/data/raw/prot-x1_2"


def test_keys_expire(client):
    client.retention = 60
    client.register(SourceDescription(id="e"))
    client.start("e")
    client.publish("e", x=1, y=2)
    assert 0 < client.redis.ttl(description_key("e")) <= 60
    assert 0 < client.redis.ttl("HWR_DP_e_DATA_X") <= 60


def test_expired_sources_are_dropped(client):
    client.register(SourceDescription(id="gone"))
    client.redis.delete(description_key("gone"))  # as if expired
    assert client.sources() == {}


def test_unregister_collection(client):
    key = collection_key("/data", "p", 1)
    client.register(SourceDescription(id="a", collection=key))
    client.register(SourceDescription(id="b", collection="/data/p_2"))
    assert client.unregister_collection(key) == ["a"]
    assert list(client.sources()) == ["b"]


def test_mesh_position():
    """Images run along the rows, every other row reversed (zig-zag)."""
    positions = [mesh_position(i, 3) for i in range(6)]
    assert positions == [(0, 0), (1, 0), (2, 0), (2, 1), (1, 1), (0, 1)]
    assert mesh_position(4, 3, zig_zag=False) == (1, 1)
