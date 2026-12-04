import logging
import math
import random

import gevent
from pydantic import (
    BaseModel,
    Field,
)
from typing_extensions import Literal

from mxcubecore import HardwareRepository as HWR
from mxcubecore.HardwareObjects.BeamlineActions import (
    AnnotatedCommand,
    BeamlineActions,
)
from mxcubecore.model.data_publisher import PlotType


class SimpleFloat(BaseModel):
    exp_time: float = Field(100e-6, gt=0, lt=10, description="(s)")


class MockScanParams(BaseModel):
    points: int = Field(100, gt=1, le=100000)
    interval: float = Field(0.05, ge=0, le=1, description="(s)")


class StringLiteral(BaseModel):
    phase: Literal["Centring", "DataCollection", "BeamLocation", "Transfer"] = Field(1)


class SimulatedAction:
    def __call__(self, *args, **kw):
        gevent.sleep(3)
        return args


class SimulatedActionError:
    def __call__(self, *args, **kw):
        raise RuntimeError("Simulated error")


class LongSimulatedAction:
    def __call__(self, *args, **kw):
        for i in range(10):
            gevent.sleep(1)
            logging.getLogger("user_level_log").info("%d, sleeping for 1 second", i + 1)

        return args


class Anneal2(AnnotatedCommand):
    def __init__(self, *args):
        super().__init__(*args)

    def anneal2(self, data: SimpleFloat) -> None:
        logging.getLogger("user_level_log").info(
            f"Annealing for {data.exp_time} seconds"
        )
        gevent.sleep(data.exp_time)


class QuickRealign2(AnnotatedCommand):
    def __init__(self, *args):
        super().__init__(*args)

    def quick_realign2(self) -> None:
        for i in range(10):
            gevent.sleep(1)
            logging.getLogger("user_level_log").info("%d, sleeping for 1 second", i + 1)


class ComboTest2(AnnotatedCommand):
    def __init__(self, *args):
        super().__init__(*args)

    def combo_test2(self, data: StringLiteral) -> None:
        logging.getLogger("user_level_log").info(f"Selected {data.phase}")


class MockScan(AnnotatedCommand):
    """Publishes a noisy peak to the data publisher (receiver: mock_scan)."""

    def mock_scan(self, data: MockScanParams) -> None:
        dp = HWR.beamline.data_publisher
        dp.register(
            "mock_scan",
            "Mock scan",
            receiver="mock_scan",
            axis_labels=["motor (mm)", "counts"],
            plot_type=PlotType.LINE,
        )
        dp.start("mock_scan")
        dp.log_message("mock_scan", f"Scanning {data.points} points")
        try:
            for i in range(data.points):
                x = i / (data.points - 1)
                y = 1000 * math.exp(-(((x - 0.5) / 0.1) ** 2)) + random.uniform(0, 50)  # noqa: S311
                dp.pub("mock_scan", {"x": x, "y": y})
                gevent.sleep(data.interval)
        finally:
            dp.stop("mock_scan")
        dp.log_message("mock_scan", "Scan done")


class BeamlineActionsMockup(BeamlineActions):
    pass
