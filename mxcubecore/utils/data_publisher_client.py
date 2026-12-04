"""Redis client of the data publisher.

Depends only on pydantic, redis and :mod:`mxcubecore.model.data_publisher`,
so processes outside MXCuBE can publish data. Keys of a source expire
``retention`` seconds after the last register/start/publish/stop.
"""

import json

import redis

from mxcubecore.model.data_publisher import (
    AXES,
    SOURCES_KEY,
    DataPoints,
    Frame,
    FrameType,
    LogMessage,
    SourceDescription,
    channel_name,
    data_key,
    description_key,
)

DEFAULT_RETENTION = 24 * 3600


class DataPublisherClient:
    """Publishes data sources to Redis, usable without MXCuBE.

    Example::

        client = DataPublisherClient(host="localhost", db=11)
        client.register(SourceDescription(id="scan1", name="Scan", receiver="scan"))
        client.start("scan1")
        client.publish("scan1", x=0.1, y=4.2)
        client.stop("scan1")
    """

    def __init__(
        self,
        host="localhost",
        port=6379,
        db=11,
        connection=None,
        retention=DEFAULT_RETENTION,
    ):
        self.redis = connection or redis.Redis(
            host=host, port=port, db=db, decode_responses=True, socket_connect_timeout=2
        )
        self.retention = retention

    def _keys(self, source_id: str) -> list[str]:
        return [description_key(source_id)] + [data_key(source_id, a) for a in AXES]

    def _touch(self, source_id: str, pipe=None) -> None:
        """Restart the expiry time of the source's keys."""
        target = pipe or self.redis
        for key in self._keys(source_id):
            target.expire(key, self.retention)

    def register(self, desc: SourceDescription) -> str:
        self.redis.set(description_key(desc.id), desc.model_dump_json())
        self._touch(desc.id)
        sources = self.sources()
        sources[desc.id] = channel_name(desc.id)
        self.redis.set(SOURCES_KEY, json.dumps(sources))
        return desc.id

    def unregister(self, source_id: str) -> None:
        sources = self.sources()
        sources.pop(source_id, None)
        self.redis.set(SOURCES_KEY, json.dumps(sources))
        self.redis.delete(*self._keys(source_id))

    def unregister_collection(self, collection: str) -> list[str]:
        """Unregister the sources of a data collection, returns their ids."""
        ids = [
            _id
            for _id in self.sources()
            if self.get_description(_id).collection == collection
        ]
        for _id in ids:
            self.unregister(_id)
        return ids

    def sources(self) -> dict[str, str]:
        """Registered sources as {id: channel}; expired ones are dropped."""
        sources = self.redis.get(SOURCES_KEY)
        sources = json.loads(sources) if sources else {}
        live = {
            _id: ch
            for _id, ch in sources.items()
            if self.redis.exists(description_key(_id))
        }
        if live != sources:
            self.redis.set(SOURCES_KEY, json.dumps(live))
        return live

    def get_description(self, source_id: str) -> SourceDescription:
        return SourceDescription.model_validate_json(
            self.redis.get(description_key(source_id))
        )

    def update_description(self, source_id: str, **values) -> SourceDescription:
        desc = self.get_description(source_id).model_copy(update=values)
        self.redis.set(description_key(source_id), desc.model_dump_json())
        self._touch(source_id)
        return desc

    def get_data(self, source_id: str) -> DataPoints:
        values = {
            a: [float(v) for v in self.redis.lrange(data_key(source_id, a), 0, -1)]
            for a in AXES
        }
        values["z"] = values["z"] or None
        return DataPoints(**values)

    def start(self, source_id: str) -> None:
        """Clear previous data and mark the source as running."""
        self.redis.delete(*(data_key(source_id, a) for a in AXES))
        self.update_description(source_id, running=True)
        self._send(source_id, Frame(type=FrameType.START))

    def publish(self, source_id: str, x, y, z=None) -> None:
        """Append and publish one point (scalars) or several (lists)."""
        points = DataPoints(x=x, y=y, z=z)
        pipe = self.redis.pipeline()
        for axis in AXES:
            values = getattr(points, axis)
            if values:
                pipe.rpush(data_key(source_id, axis), *values)
        self._touch(source_id, pipe)
        pipe.execute()
        self._send(source_id, Frame(type=FrameType.DATA, data=points.model_dump()))

    def log(self, source_id: str, message: str, level: str = "INFO") -> None:
        """Publish a log message for the source."""
        log = LogMessage(level=level, message=message)
        self._send(source_id, Frame(type=FrameType.LOG, data=log.model_dump()))

    def stop(self, source_id: str) -> None:
        self.update_description(source_id, running=False)
        self._send(source_id, Frame(type=FrameType.STOP))

    def _send(self, source_id: str, frame: Frame) -> None:
        self.redis.publish(channel_name(source_id), frame.model_dump_json())
