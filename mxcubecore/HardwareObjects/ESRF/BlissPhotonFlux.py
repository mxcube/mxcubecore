# encoding: utf-8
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
#  You should have received a copy of the GNU General Lesser Public License
#  along with MXCuBE. If not, see <http://www.gnu.org/licenses/>.

"""Photon flux calculations
Example configuration:

.. code-block:: yaml

 class: ESRF.BlissPhotonFlux.BlissPhotonFlux
  configuration:
    threshold: 5000000000.0
    username: Photon flux
  objects:
    aperture: udiff_aperture.yaml
"""

from gevent import sleep, spawn

from mxcubecore import HardwareRepository as HWR
from mxcubecore.HardwareObjects.abstract.AbstractFlux import AbstractFlux


class BlissPhotonFlux(AbstractFlux):
    """Photon flux calculation"""

    class HOConfig(AbstractFlux.HOConfig):
        threshold: float | None = None

    def __init__(self, name):
        super().__init__(name)
        self.threshold = None
        self.ctrl_proxy = None

    def init(self):
        """Initialisation"""
        super().init()
        self.threshold = self.threshold or 0.0
        proxy = getattr(HWR.beamline, "control_proxy", None)
        try:
            self.ctrl_proxy = proxy.session
        except Exception as exc:
            msg = f"BlissPhotonFlux: BLISS session not available {exc}"
            logging.getLogger("HWR").warning(msg)

        try:
            HWR.beamline.safety_shutter.connect("stateChanged", self.update_value)
        except AttributeError as err:
            raise RuntimeError("Safety shutter is not configured") from err

        self._poll_task = spawn(self._poll_flux)

    def _poll_flux(self):
        """Poll the flux every 3 seconds"""
        while True:
            self.re_emit_values()
            sleep(3)

    def get_value(self):
        """Get the flux value as function of a diode reading, the energy
           and the aperture factor (if any).
        Returns:
            (float): The flux value or 0 if below the pre-defined threshold.
        """
        flux = self.ctrl_proxy.call("get_flux").get(monitor_interval=1)
        egy = HWR.beamline.energy.get_value()
        factor = 1.0
        try:
            aperture = HWR.beamline.diffractometer.aperture
            label = aperture.get_value().name
            aperture_factor = aperture.get_factor(label)
            if isinstance(aperture_factor, tuple):
                factor = aperture_factor[0] + aperture_factor[1] * egy
            else:
                factor = float(aperture_factor)
        except AttributeError:
            factor = 1.0

        counts = abs(flux * factor)
        if counts < self.threshold:
            return 0.0

        return counts
