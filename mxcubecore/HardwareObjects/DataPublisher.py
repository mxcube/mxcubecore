#
#  Project name: MXCuBE
#  https://github.com/mxcube
#
#  This file is part of MXCuBE software.
#
#  MXCuBE is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Lesser General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  MXCuBE is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Lesser General Public License for more details.
#
#  You should have received a copy of the GNU Lesser General Public License
#  along with MXCuBE. If not, see <http://www.gnu.org/licenses/>.
"""Relays data published on Redis to MXCuBE.

THere is a client class that can be used to publish data from any Python process.
:class:`mxcubecore.utils.data_publisher_client.DataPublisherClient`.

This object listens to all sources and emits:

* ``source``: SourceDescription dict, on start and stop
* ``data``: ``{"id", "x", "y", "z"}`` new points
* ``log``: ``{"id", "level", "message"}``

The client will be extracted as its own library and will be removed from utils.
Security: The data publisher relies in Redis for authentication and authorization.
The client can be configured to use a password/token, and the Redis server can be
configured to require authentication. There will be more options in the future,
including TLS. For now, the data publisher is intended to be used in a trusted
network.

Configuration (all optional)::

    class: DataPublisher.DataPublisher
    configuration:
      host: localhost
      port: 6379
      db: 11
      retention: 86400  # seconds data is kept after the last update
"""

import gevent
import redis

from mxcubecore.BaseHardwareObjects import HardwareObject
from mxcubecore.model.data_publisher import (  # noqa: F401 (enums re-exported)
    CHANNEL_PREFIX,
    DataType,
    Frame,
    FrameType,
    PlotDim,
    PlotType,
    SourceDescription,
)
from mxcubecore.utils.data_publisher_client import (
    DEFAULT_RETENTION,
    DataPublisherClient,
)

RECONNECT_DELAY = 5


# Kept for existing producers
def one_d_data(x, y):
    return {"x": x, "y": y}


def two_d_data(x, y, z):
    return {"x": x, "y": y, "z": z}


class DataPublisher(HardwareObject):
    """Relays data sources published on Redis."""

    def __init__(self, name):
        super().__init__(name)
        self.client = None
        self._listen_task = None

    def init(self):
        super().init()
        self.client = DataPublisherClient(
            host=self.get_property("host", "localhost"),
            port=self.get_property("port", 6379),
            db=self.get_property("db", 11),
            retention=self.get_property("retention", DEFAULT_RETENTION),
        )
        if not self._listen_task:
            self._listen_task = gevent.spawn(self._listen)

    def _listen(self):
        """Forward frames from all sources, reconnecting on failure."""
        warned = False
        while True:
            try:
                pubsub = self.client.redis.pubsub(ignore_subscribe_messages=True)
                pubsub.psubscribe(f"{CHANNEL_PREFIX}*")
                warned = False
                for message in pubsub.listen():
                    self._handle_message(message)
            except redis.ConnectionError:
                if not warned:
                    self.log.warning("Data publisher: no connection to Redis")
                    warned = True
                gevent.sleep(RECONNECT_DELAY)

    def _handle_message(self, message):
        source_id = message["channel"].removeprefix(CHANNEL_PREFIX)
        try:
            frame = Frame.model_validate_json(message["data"])
            if frame.type in (FrameType.START, FrameType.STOP):
                self.emit("source", self.client.get_description(source_id).model_dump())
            elif frame.type == FrameType.DATA:
                self.emit("data", {"id": source_id, **frame.points().model_dump()})
            elif frame.type == FrameType.LOG:
                self.emit("log", {"id": source_id, **frame.log().model_dump()})
        except Exception:
            self.log.exception("Data publisher: could not handle %s", message)

    def register(
        self,
        _id,
        name,
        channel="",
        receiver="",
        collection="",
        axis_labels=("x", "y", "z"),
        data_type=DataType.FLOAT,
        data_dim=PlotDim.ONE_D,
        plot_type=PlotType.SCATTER,
        content_type="",
        sample_rate=0.5,
        _range=(None, None),
        meta=None,
    ):
        return self.client.register(
            SourceDescription(
                id=_id,
                name=name,
                channel=channel,
                receiver=receiver,
                collection=collection,
                axis_labels=list(axis_labels),
                data_type=data_type,
                data_dim=data_dim,
                plot_type=plot_type,
                content_type=content_type,
                sample_rate=sample_rate,
                range=_range,
                meta=meta or {},
            )
        )

    def start(self, _id):
        self.client.start(_id)

    def pub(self, _id, data):
        """Publish ``data``: dict with x, y (and z), scalars or lists."""
        self.client.publish(_id, **data)

    def log_message(self, _id, message, level="INFO"):
        self.client.log(_id, message, level)

    def stop(self, _id):
        self.client.stop(_id)

    def remove_collection(self, collection):
        """Remove the sources of a data collection, see ``collection_key``."""
        return self.client.unregister_collection(collection)

    def get_description(self, _id=None, include_data=False):
        """Description dicts of ``_id``, or of all sources."""
        ids = [_id] if _id else list(self.client.sources())
        result = []
        for source_id in ids:
            try:
                desc = self.client.get_description(source_id).model_dump()
            except (TypeError, ValueError):
                self.log.warning("Data publisher: bad description for %s", source_id)
                continue
            if include_data:
                desc["values"] = self.get_data(source_id)
            result.append(desc)
        return result

    def get_data(self, _id):
        return self.client.get_data(_id).model_dump()
