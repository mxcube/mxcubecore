import json
import logging
import math
import random

import gevent
from pydantic import BaseModel, ConfigDict, Field

from mxcubecore import HardwareRepository as HWR
from mxcubecore.model.common import (
    CommonCollectionParamters,
    LegacyParameters,
    PathParameters,
    StandardCollectionParameters,
)
from mxcubecore.model.data_publisher import PlotType, collection_key
from mxcubecore.model.queue_model_objects import DataCollection
from mxcubecore.queue_entry.base_queue_entry import BaseQueueEntry, TaskPrerequisite

__credits__ = ["MXCuBE collaboration"]
__license__ = "LGPLv3+"
__category__ = "General"


class TestUserCollectionParameters(BaseModel):
    num_images: int = Field(0, description="")
    exp_time: float = Field(100e-6, gt=0, lt=1, json_schema_extra={"unit": "s"})
    cell_a: float = Field(0.0, title="Cell A")
    cell_b: float = Field(0.0, title="Cell B")
    cell_c: float = Field(0.0, title="Cell C")
    cell_alpha: float = Field(0.0, title="Cell Alpha")
    cell_beta: float = Field(0.0, title="Cell Beta")
    cell_gamma: float = Field(0.0, title="Cell Gamma")

    model_config = ConfigDict(extra="ignore")


class TestCollectionTaskParameters(BaseModel):
    path_parameters: PathParameters
    common_parameters: CommonCollectionParamters
    collection_parameters: StandardCollectionParameters
    user_collection_parameters: TestUserCollectionParameters
    legacy_parameters: LegacyParameters

    @staticmethod
    def update_dependent_fields(field_data):
        return {}

    @staticmethod
    def ui_schema():
        processing_group = {"group": "Processing"}
        col_4 = {"col": 4}
        processing_ui_options = {"ui:options": {**processing_group, **col_4}}
        return json.dumps(
            {
                "cell_a": processing_ui_options,
                "cell_b": processing_ui_options,
                "cell_c": processing_ui_options,
                "cell_alpha": processing_ui_options,
                "cell_beta": processing_ui_options,
                "cell_gamma": processing_ui_options,
            }
        )


class TestCollectionQueueModel(DataCollection):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)


class TestCollectionQueueEntry(BaseQueueEntry):
    """Simulates an oscillation: publishes fake hits and resolution per image."""

    QMO = TestCollectionQueueModel
    DATA_MODEL = TestCollectionTaskParameters
    NAME = "TestCollection"
    REQUIRES = [
        TaskPrerequisite.POINT,
        TaskPrerequisite.LINE,
        TaskPrerequisite.CHIP,
        TaskPrerequisite.NO_SHAPE_2D,
    ]

    def __init__(self, view, data_model: TestCollectionQueueModel):
        super().__init__(view=view, data_model=data_model)

    def execute(self):
        super().execute()
        model = self.get_data_model()
        params = model.task_data.user_collection_parameters
        pt = model.acquisitions[0].path_template
        key = collection_key(pt.directory, pt.get_prefix(), pt.run_number)
        source_id = f"test_collection:{key}"

        publish(
            "register",
            source_id,
            "Hits per image",
            collection=key,
            axis_labels=["image", "hits", "resolution (Å)"],
            plot_type=PlotType.SCATTER,
        )
        publish("start", source_id)
        try:
            for image in range(params.num_images):
                gevent.sleep(params.exp_time)
                hits, resolution = _fake_quality(image)
                publish("pub", source_id, {"x": image + 1, "y": hits, "z": resolution})
        finally:
            publish("stop", source_id)

    def pre_execute(self):
        super().pre_execute()

    def post_execute(self):
        super().post_execute()


def publish(method, *args, **kwargs):
    """Call a data publisher method; errors are only logged."""
    dp = HWR.beamline.data_publisher
    if dp is None:
        return
    try:
        getattr(dp, method)(*args, **kwargs)
    except Exception:  # noqa: BLE001
        logging.getLogger("HWR").debug("Could not publish %s", method)


def _fake_quality(image):
    """Slowly varying hit count with noise, and a resolution that follows it."""
    hits = 200 + 100 * math.sin(image / 10) + random.uniform(0, 40)  # noqa: S311
    resolution = 4.5 - hits / 120 + random.uniform(0, 0.3)  # noqa: S311
    return hits, resolution
