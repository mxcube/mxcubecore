"""Test collection on a grid: walks the cells and publishes fake hits per position."""

import math
import random

import gevent
from pydantic import BaseModel, ConfigDict, Field, model_validator

from mxcubecore import HardwareRepository as HWR
from mxcubecore.model.common import (
    CommonCollectionParamters,
    LegacyParameters,
    PathParameters,
    StandardCollectionParameters,
)
from mxcubecore.model.data_publisher import PlotDim, collection_key, mesh_position
from mxcubecore.model.queue_model_objects import DataCollection
from mxcubecore.queue_entry.base_queue_entry import (
    BaseQueueEntry,
    QueueExecutionException,
    TaskPrerequisite,
)
from mxcubecore.queue_entry.test_collection import publish

__credits__ = ["MXCuBE collaboration"]
__license__ = "LGPLv3+"
__category__ = "General"


class TestMeshUserCollectionParameters(BaseModel):
    exp_time: float = Field(
        0.05, gt=0, lt=1, title="Time per cell", json_schema_extra={"unit": "s"}
    )

    model_config = ConfigDict(extra="ignore")


class TestMeshCollectionTaskParameters(BaseModel):
    path_parameters: PathParameters
    common_parameters: CommonCollectionParamters
    collection_parameters: StandardCollectionParameters
    user_collection_parameters: TestMeshUserCollectionParameters
    legacy_parameters: LegacyParameters

    @staticmethod
    def update_dependent_fields(field_data):
        return {}

    @model_validator(mode="after")
    def _one_image_per_cell(self):
        """One image per grid cell."""
        grid = HWR.beamline.sample_view.get_shape(self.collection_parameters.shape)
        if grid is not None:
            self.collection_parameters.num_images = grid.num_cols * grid.num_rows
        return self


class TestMeshCollectionQueueModel(DataCollection):
    pass


class TestMeshCollectionQueueEntry(BaseQueueEntry):
    """Visits each cell of the grid in scan order and publishes its hits."""

    QMO = TestMeshCollectionQueueModel
    DATA_MODEL = TestMeshCollectionTaskParameters
    NAME = "TestMeshCollection"
    REQUIRES = [TaskPrerequisite.GRID]

    def execute(self):
        super().execute()
        model = self.get_data_model()
        grid = HWR.beamline.sample_view.get_shape(model.shape)
        if grid is None or grid.num_cols < 1 or grid.num_rows < 1:
            msg = f"TestMeshCollection: no grid {model.shape!r}"
            raise QueueExecutionException(msg, self)

        pt = model.acquisitions[0].path_template
        key = collection_key(pt.directory, pt.get_prefix(), pt.run_number)
        source_id = f"test_mesh:{key}"
        params = model.task_data.user_collection_parameters

        cols, rows = grid.num_cols, grid.num_rows
        publish(
            "register",
            source_id,
            "Hits per position",
            collection=key,
            axis_labels=["column", "row", "hits"],
            data_dim=PlotDim.TWO_D,
            meta={"columns": cols, "rows": rows},
        )
        publish("start", source_id)
        try:
            for image in range(cols * rows):
                gevent.sleep(params.exp_time)
                col, row = mesh_position(image, cols)
                hits = _fake_hits(col / max(cols - 1, 1), row / max(rows - 1, 1))
                publish("pub", source_id, {"x": col + 1, "y": row + 1, "z": hits})
        finally:
            publish("stop", source_id)


def _fake_hits(u, v):
    """Hits peaking at the grid centre, u and v in [0, 1]."""
    peak = math.exp(-((u - 0.5) ** 2 + (v - 0.5) ** 2) / 0.08)
    return 20 + 300 * peak + random.uniform(0, 30)  # noqa: S311
