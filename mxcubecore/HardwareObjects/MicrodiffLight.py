from mxcubecore.HardwareObjects.ExporterMotor import ExporterMotor


class MicrodiffLight(ExporterMotor):
    def init(self):
        super().init()
        self.chan_light_is_on = self.get_channel_object("chanLightIsOn")
        self.update_state(self.STATES.READY)

    def get_limits(self):
        return self._nominal_limits

    def light_is_out(self):
        return self.chan_light_is_on.get_value()

    def move_in(self):
        self.chan_light_is_on.set_value(True)

    def move_out(self):
        self.chan_light_is_on.set_value(False)

    def _set_value(self, value):
        """Move motor to absolute value.
        Args:
            value (float): target value
        """
        self.update_state(self.STATES.BUSY)
        self.motor_position_chan.set_value(value)
        self.update_state(self.STATES.READY)
