"""Data publisher protocol: Redis layout and message models.

Publish with :class:`mxcubecore.utils.data_publisher_client.DataPublisherClient`.

Redis layout (``<id>`` is the source id)::

    HWR_DP_PUBLISHERS            JSON {id: channel} of registered sources
    HWR_DP_<id>_DESCRIPTION      JSON SourceDescription
    HWR_DP_<id>_DATA_X|Y|Z       lists with the data of the last run
    HWR_DP_NEW_DATA_POINT_<id>   pub/sub channel carrying Frame messages

Description and data keys expire some time after the last update, see
``DataPublisherClient``.
"""

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator

SOURCES_KEY = "HWR_DP_PUBLISHERS"
CHANNEL_PREFIX = "HWR_DP_NEW_DATA_POINT_"
AXES = ("x", "y", "z")


def collection_key(directory: str, prefix: str, run_number: int) -> str:
    """Key linking a source to a data collection."""
    return f"{directory.rstrip('/')}/{prefix}_{run_number}"


def mesh_position(index: int, columns: int, zig_zag: bool = True) -> tuple[int, int]:
    """(column, row), from 0, of the index-th image of a mesh scan along rows."""
    row, column = divmod(index, columns)
    if zig_zag and row % 2:
        column = columns - 1 - column
    return column, row


def channel_name(source_id: str) -> str:
    return f"{CHANNEL_PREFIX}{source_id}"


def description_key(source_id: str) -> str:
    return f"HWR_DP_{source_id}_DESCRIPTION"


def data_key(source_id: str, axis: str) -> str:
    return f"HWR_DP_{source_id}_DATA_{axis.upper()}"


class PlotType(str, Enum):
    SCATTER = "scatter"
    LINE = "line"


class PlotDim(int, Enum):
    ONE_D = 1
    TWO_D = 2


class DataType(str, Enum):
    FLOAT = "float"


class FrameType(str, Enum):
    START = "start"
    DATA = "data"
    STOP = "stop"
    LOG = "log"


class SourceDescription(BaseModel):
    """A registered data source."""

    id: str
    name: str = Field("", description="Display name")
    receiver: str = Field("", description="Where the UI displays the source")
    collection: str = Field("", description="Data collection, see collection_key")
    channel: str = Field("", description="Free text, e.g. the counter name")
    axis_labels: list[str] = Field(["x", "y", "z"], description="Labels of x, y, z")
    data_type: DataType = DataType.FLOAT
    data_dim: PlotDim = PlotDim.ONE_D
    plot_type: PlotType = PlotType.SCATTER
    content_type: str = ""
    sample_rate: float = 0.5
    range: tuple[float | None, float | None] = (None, None)
    meta: dict = {}
    running: bool = False

    model_config = ConfigDict(extra="ignore", use_enum_values=True)


class DataPoints(BaseModel):
    """One or several points; scalars are converted to one element lists.

    For 1D sources the optional ``z`` colours the points in the UI. For 2D
    sources ``x``, ``y`` are cell positions (unit spacing) and ``z`` colours
    the cell; ``meta`` may give the grid size as ``columns`` and ``rows``.
    """

    x: list[float]
    y: list[float]
    z: list[float] | None = None

    @field_validator("x", "y", "z", mode="before")
    @classmethod
    def _as_list(cls, value):
        if value is None or isinstance(value, (list, tuple)):
            return value
        return [value]


class LogMessage(BaseModel):
    level: str = "INFO"
    message: str


class Frame(BaseModel):
    """Message sent on a source channel."""

    type: FrameType
    data: dict = {}

    def points(self) -> DataPoints:
        return DataPoints(**self.data)

    def log(self) -> LogMessage:
        return LogMessage(**self.data)
