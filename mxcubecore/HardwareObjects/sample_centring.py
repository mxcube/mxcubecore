import logging
import math
import os
import tempfile
import time

import gevent.event
import numpy
from scipy import optimize

from mxcubecore import HardwareRepository as HWR

try:
    import lucid3 as lucid
except ImportError:
    try:
        import lucid
    except ImportError:
        logging.warning(
            "Could not find autocentring library, automatic centring is disabled"
        )


def multiPointCentre(z, phis):
    def fitfunc(p, x):
        return p[0] * numpy.sin(x + p[1]) + p[2]

    def errfunc(p, x, y):
        return fitfunc(p, x) - y

    # The function call returns tuples of varying length
    result = optimize.leastsq(errfunc, [1.0, 0.0, 0.0], args=(phis, z))
    return result[0]


USER_CLICKED_EVENT = None
CURRENT_CENTRING = None
SAVED_INITIAL_POSITIONS = {}
READY_FOR_NEXT_POINT = gevent.event.Event()
NUM_CENTRING_ROUNDS = 1


class CentringMotor:
    def __init__(self, motor, reference_position=None, direction=1, units="mm"):
        self.motor = motor
        self.direction = direction
        self.reference_position = reference_position
        self.units = units.lower()

        self._scale = 1.0  # mm or deg

        if units == "micron" or units == "microns":
            self._scale = 1000.0

    def mm_to_units(self, mm_dist):
        return mm_dist * self._scale

    def units_to_mm(self, mm_dist):
        return mm_dist / self._scale

    def __getattr__(self, attr):
        # delegate to motor object
        if attr.startswith("__"):
            raise AttributeError(attr)
        else:
            return getattr(self.motor, attr)


def prepare(centring_motors_dict):
    logging.getLogger("HWR").debug("Preparing for centring")

    global SAVED_INITIAL_POSITIONS
    global USER_CLICKED_EVENT
    global READY_FOR_NEXT_POINT

    if CURRENT_CENTRING and not CURRENT_CENTRING.ready():
        logging.getLogger("HWR").debug("DEBUG: ENDING CURRENT CENTRING")
        CURRENT_CENTRING.kill()

    if USER_CLICKED_EVENT and not USER_CLICKED_EVENT.ready():
        logging.getLogger("HWR").debug("DEBUG: USER_CLICKED_EVENT: false")

        # Clear ready flag in case it was stuck
        USER_CLICKED_EVENT.set()

    USER_CLICKED_EVENT = gevent.event.AsyncResult()
    READY_FOR_NEXT_POINT = gevent.event.Event()

    motors_to_move = {}
    for m in centring_motors_dict.values():
        if m.reference_position is not None:
            motors_to_move[m.motor] = m.reference_position
    move_motors(motors_to_move)

    SAVED_INITIAL_POSITIONS = {
        m.motor: m.motor.get_value() for m in centring_motors_dict.values()
    }

    omega = centring_motors_dict["omega"]
    phiy = centring_motors_dict["phiy"]
    sampx = centring_motors_dict["sampx"]
    sampy = centring_motors_dict["sampy"]
    phiz = centring_motors_dict["phiz"]

    return omega, phiy, phiz, sampx, sampy


def start(
    centring_motors_dict,
    pixelsPerMm_Hor,
    pixelsPerMm_Ver,
    beam_xc,
    beam_yc,
    chi_angle=0,
    n_points=3,
):
    global CURRENT_CENTRING

    omega, phiy, phiz, sampx, sampy = prepare(centring_motors_dict)

    CURRENT_CENTRING = gevent.spawn(
        center,
        omega,
        phiy,
        phiz,
        sampx,
        sampy,
        pixelsPerMm_Hor,
        pixelsPerMm_Ver,
        beam_xc,
        beam_yc,
        chi_angle,
        n_points,
    )
    return CURRENT_CENTRING


def start_plate(
    centring_motors_dict,
    pixelsPerMm_Hor,
    pixelsPerMm_Ver,
    beam_xc,
    beam_yc,
    plate_vertical,
    chi_angle=0,
    n_points=3,
    omega_range=10,
    lim_pos=314.0,
):
    global CURRENT_CENTRING

    plateTranslation = centring_motors_dict["plateTranslation"]
    centring_motors_dict.pop("plateTranslation")
    omega, phiy, phiz, sampx, sampy = prepare(centring_motors_dict)

    omega.set_value(lim_pos)

    CURRENT_CENTRING = gevent.spawn(
        centre_plate,
        omega,
        phiy,
        phiz,
        sampx,
        sampy,
        plateTranslation,
        pixelsPerMm_Hor,
        pixelsPerMm_Ver,
        beam_xc,
        beam_yc,
        plate_vertical,
        chi_angle,
        n_points,
        omega_range,
    )
    return CURRENT_CENTRING


def start_plate_1_click(
    centring_motors_dict,
    pixelsPerMm_Hor,
    pixelsPerMm_Ver,
    beam_xc,
    beam_yc,
    plate_vertical,
    omega_min,
    omega_max,
    n_points=10,
):
    global CURRENT_CENTRING

    # plateTranslation = centring_motors_dict["plateTranslation"]
    # centring_motors_dict.pop("plateTranslation")

    omega = centring_motors_dict["omega"]
    phiy = centring_motors_dict["phiy"]
    sampx = centring_motors_dict["sampx"]
    sampy = centring_motors_dict["sampy"]
    phiz = centring_motors_dict["phiz"]

    plate_vertical()

    CURRENT_CENTRING = gevent.spawn(
        centre_plate1Click,
        omega,
        phiy,
        phiz,
        sampx,
        sampy,
        pixelsPerMm_Hor,
        pixelsPerMm_Ver,
        beam_xc,
        beam_yc,
        plate_vertical,
        omega_min,
        omega_max,
        n_points,
    )

    return CURRENT_CENTRING


def centre_plate1Click(
    omega,
    phiy,
    phiz,
    sampx,
    sampy,
    pixelsPerMm_Hor,
    pixelsPerMm_Ver,
    beam_xc,
    beam_yc,
    plate_vertical,
    omega_min,
    omega_max,
    n_points,
):
    global USER_CLICKED_EVENT

    try:
        i = 0
        previous_click_x = 99999
        previous_click_y = 99999
        dx = 99999
        dy = 99999

        # while i < n_points and (dx > 3 or dy > 3) :
        # NBNB is this temporary or permanent?
        while True:  # it is now a while true loop that can be interrupted at any time by the save button, to allow user to have a 1 click centring as precise as he wants (see HutchMenuBrick)
            USER_CLICKED_EVENT = gevent.event.AsyncResult()
            try:
                x, y = USER_CLICKED_EVENT.get()
            except Exception:
                raise RuntimeError("Aborted while waiting for point selection")

            # Move to beam
            phiz.set_value_relative((y - beam_yc) / float(pixelsPerMm_Ver))
            phiy.set_value_relative(-(x - beam_xc) / float(pixelsPerMm_Hor))

            # Distance to previous click to end centring if it converges
            dx = abs(previous_click_x - x)
            dy = abs(previous_click_y - y)
            previous_click_x = x
            previous_click_y = y

            # Alterning between phi min and omega max to gradually converge to the
            # centring point
            if i % 2 == 0:
                omega_min = omega.get_value()  # in case the omega range sent us to a position where sample is invisible, if user moves omega, this modifications is saved for future moves
                omega.set_value(omega_max)
            else:
                omega_max = omega.get_value()  # in case the omega range sent us to a position where sample is invisible, if user moves omega, this modifications is saved for future moves
                omega.set_value(omega_min)

            READY_FOR_NEXT_POINT.set()
            i += 1
    except Exception:
        logging.getLogger("HWR").exception("Exception while centring")
        move_motors(SAVED_INITIAL_POSITIONS)
        raise RuntimeError("Exception while centring")

    plate_vertical()

    centred_pos = SAVED_INITIAL_POSITIONS.copy()

    centred_pos.update(
        {sampx.motor: float(sampx.get_value()), sampy.motor: float(sampy.get_value())}
    )

    return centred_pos


def centre_plate(
    omega,
    phiy,
    phiz,
    sampx,
    sampy,
    plateTranslation,
    pixelsPerMm_Hor,
    pixelsPerMm_Ver,
    beam_xc,
    beam_yc,
    plate_vertical,
    chi_angle,
    n_points,
    omega_range=40,
):
    global USER_CLICKED_EVENT
    X, Y, omega_positions = [], [], []

    omega_angle = omega_range / (n_points - 1)

    try:
        i = 0
        while i < n_points:
            try:
                x, y = USER_CLICKED_EVENT.get()
            except Exception:
                raise RuntimeError("Aborted while waiting for point selection")
            USER_CLICKED_EVENT = gevent.event.AsyncResult()
            X.append(x / float(pixelsPerMm_Hor))
            Y.append(y / float(pixelsPerMm_Ver))
            omega_positions.append(omega.direction * math.radians(omega.get_value()))
            if i != n_points - 1:
                omega.set_value_relative(omega.direction * omega_angle, timeout=None)
            READY_FOR_NEXT_POINT.set()
            i += 1
    except Exception:
        logging.getLogger("HWR").exception("Exception while centring")
        move_motors(SAVED_INITIAL_POSITIONS)
        raise

    #  logging.getLogger("HWR").info("X=%s,Y=%s", X, Y)
    chi_angle = math.radians(chi_angle)
    chiRotMatrix = numpy.matrix(
        [
            [math.cos(chi_angle), -math.sin(chi_angle)],
            [math.sin(chi_angle), math.cos(chi_angle)],
        ]
    )
    Z = chiRotMatrix * numpy.matrix([X, Y])
    z = Z[1]
    avg_pos = Z[0].mean()

    r, a, offset = multiPointCentre(numpy.array(z).flatten(), omega_positions)
    dy = r * numpy.sin(a)
    dx = r * numpy.cos(a)

    d = chiRotMatrix.transpose() * numpy.matrix([[avg_pos], [offset]])

    d_horizontal = d[0] - (beam_xc / float(pixelsPerMm_Hor))
    d_vertical = d[1] - (beam_yc / float(pixelsPerMm_Ver))

    centred_pos = SAVED_INITIAL_POSITIONS.copy()
    centred_pos.update(
        {
            sampx.motor: float(sampx.get_value() + sampx.direction * dx),
            sampy.motor: float(sampy.get_value() + sampy.direction * dy),
            phiz.motor: (
                float(phiz.get_value() + phiz.direction * d_vertical[0, 0])
                if phiz.__dict__.get("reference_position") is None
                else phiz.reference_position
            ),
            phiy.motor: (
                float(phiy.get_value() + phiy.direction * d_horizontal[0, 0])
                if phiy.__dict__.get("reference_position") is None
                else phiy.reference_position
            ),
        }
    )

    move_motors(centred_pos)
    plate_vertical()
    """
  try:
    x, y = USER_CLICKED_EVENT.get()
  except:
    raise RuntimeError("Aborted while waiting for point selection")
  USER_CLICKED_EVENT = gevent.event.AsyncResult()
  y_offset = -(y-beam_yc)  / float(pixelsPerMm_Ver)
  plateTranslation.set_value_relative(y_offset)
  """

    return centred_pos


def ready(motor_list):
    logging.getLogger("HWR").info([m.actuator_name for m in motor_list])
    rstate = [m.is_ready() for m in motor_list]
    logging.getLogger("HWR").info(rstate)
    return all(rstate)


def wait_ready(motor_positions_dict, timeout=None):
    with gevent.Timeout(timeout):
        while not ready(motor_positions_dict.keys()):
            time.sleep(0.1)


def _retry_on_ex(fun, N, *args, **kwargs):
    """ """
    for attempt in range(1, N + 1):  # noqa: RET503
        try:
            return fun(*args, **kwargs)
        except Exception as e:
            if attempt == N:
                msg = f"Tried cenring {N} times and failed"
                raise RuntimeError(msg) from e

        time.sleep(1)


def move_motors(motor_positions_dict):
    _retry_on_ex(_move_motors, 5, motor_positions_dict)


def _move_motors(motor_positions_dict):
    if not motor_positions_dict:
        return

    wait_ready(motor_positions_dict, timeout=30)

    for motor, position in motor_positions_dict.items():
        motor.set_value(position)

    wait_ready(motor_positions_dict, timeout=60)


def user_click(x, y, wait=False):
    READY_FOR_NEXT_POINT.clear()
    USER_CLICKED_EVENT.set((x, y))
    logging.getLogger("HWR").debug(f"Clicked registred at {x} {y}")
    if wait:
        logging.getLogger("HWR").debug(f"Waiting for rotation ...")
        READY_FOR_NEXT_POINT.wait()


def center(
    omega,
    phiy,
    phiz,
    sampx,
    sampy,
    pixelsPerMm_Hor,
    pixelsPerMm_Ver,
    beam_xc,
    beam_yc,
    chi_angle,
    n_points,
    omega_range=180,
):
    global USER_CLICKED_EVENT
    X, Y, omega_positions = [], [], []

    omega_angle = omega_range / (n_points - 1)
    try:
        i = 0
        while i < n_points:
            try:
                logging.getLogger("HWR").debug("Waiting for click")
                x, y = USER_CLICKED_EVENT.get()
            except Exception:
                logging.getLogger("HWR").exception(
                    "Aborted while waiting for point selection"
                )
                raise RuntimeError("Aborted while waiting for point selection")
            USER_CLICKED_EVENT = gevent.event.AsyncResult()
            X.append(x / float(pixelsPerMm_Hor))
            Y.append(y / float(pixelsPerMm_Ver))
            omega_positions.append(omega.direction * math.radians(omega.get_value()))
            if i != n_points - 1:
                omega.set_value_relative(omega.direction * omega_angle, timeout=10)
            READY_FOR_NEXT_POINT.set()
            i += 1
        logging.getLogger("HWR").debug(f"Click at {x}, {y}")
    except Exception:
        logging.getLogger("HWR").exception("Exception while centring")
        move_motors(SAVED_INITIAL_POSITIONS)
        READY_FOR_NEXT_POINT.set()
        raise RuntimeError("Exception while centring")

    logging.getLogger("HWR").debug("X=%s,Y=%s", X, Y)
    chi_angle = math.radians(chi_angle)
    chiRotMatrix = numpy.matrix(
        [
            [math.cos(chi_angle), -math.sin(chi_angle)],
            [math.sin(chi_angle), math.cos(chi_angle)],
        ]
    )
    Z = chiRotMatrix * numpy.matrix([X, Y])
    z = Z[1]
    avg_pos = Z[0].mean()

    r, a, offset = multiPointCentre(numpy.array(z).flatten(), omega_positions)
    dy = r * numpy.sin(a)
    dx = r * numpy.cos(a)

    d = chiRotMatrix.transpose() * numpy.matrix([[avg_pos], [offset]])

    d_horizontal = d[0] - (beam_xc / float(pixelsPerMm_Hor))
    d_vertical = d[1] - (beam_yc / float(pixelsPerMm_Ver))

    omega_pos = math.radians(omega.direction * omega.get_value())

    centred_pos = SAVED_INITIAL_POSITIONS.copy()
    centred_pos.update(
        {
            sampx.motor: float(sampx.get_value() + sampx.direction * dx),
            sampy.motor: float(sampy.get_value() + sampy.direction * dy),
            phiz.motor: (
                float(phiz.get_value() + phiz.direction * d_vertical[0, 0])
                if phiz.__dict__.get("reference_position") is None
                else phiz.reference_position
            ),
            phiy.motor: (
                float(phiy.get_value() + phiy.direction * d_horizontal[0, 0])
                if phiy.__dict__.get("reference_position") is None
                else phiy.reference_position
            ),
        }
    )

    return centred_pos


def end(centred_pos=None):
    if centred_pos is None:
        centred_pos = CURRENT_CENTRING.get(timeout=1)
    try:
        move_motors(centred_pos)
    except Exception:
        READY_FOR_NEXT_POINT.set()
        move_motors(SAVED_INITIAL_POSITIONS)
        logging.getLogger("HWR").exception("")
        raise RuntimeError("Centring aborted")


def start_auto(
    sample_view,
    centring_motors_dict,
    pixelsPerMm_Hor,
    pixelsPerMm_Ver,
    beam_xc,
    beam_yc,
    chi_angle=0,
    n_points=3,
    msg_cb=None,
    new_point_cb=None,
):
    global CURRENT_CENTRING

    omega, phiy, phiz, sampx, sampy = prepare(centring_motors_dict)

    CURRENT_CENTRING = gevent.spawn(
        auto_center,
        sample_view,
        omega,
        phiy,
        phiz,
        sampx,
        sampy,
        pixelsPerMm_Hor,
        pixelsPerMm_Ver,
        beam_xc,
        beam_yc,
        chi_angle,
        n_points,
        msg_cb,
        new_point_cb,
    )
    return CURRENT_CENTRING


def find_loop(sample_view, pixelsPerMm_Hor, chi_angle, msg_cb, new_point_cb):
    """Pixel position (x, y) of the loop in the current image, -1, -1 if none.

    Found by the optical_centring object (murko) when the beamline has one,
    by lucid otherwise.
    """
    murko = HWR.beamline.optical_centring

    if murko is not None:
        image = sample_view.get_snapshot(return_as_array=True)
        prediction = murko.predict(image)

        if prediction is None:
            return -1, -1

        height, width = image.shape[:2]
        info = "murko"
        x, y = prediction["click"][0] * width, prediction["click"][1] * height
    else:
        snapshot_filename = os.path.join(
            tempfile.gettempdir(), "mxcube_sample_snapshot.png"
        )
        sample_view.save_snapshot(snapshot_filename, overlay=False, bw=True)

        # Lucid does not accept 0 degree rotation and
        # has a reference frame that is reversed to the one used
        # in MXCuBE
        if chi_angle == 0:
            chi_angle = None
        else:
            chi_angle = -chi_angle

        info, x, y = lucid.find_loop(
            snapshot_filename, rotation=chi_angle, debug=False, IterationClosing=6
        )

    try:
        x = float(x)
        y = float(y)
    except Exception:
        return -1, -1

    if callable(msg_cb):
        msg_cb("Loop found: %s (%d, %d)" % (info, x, y))
    if callable(new_point_cb):
        new_point_cb((x, y))

    return x, y


def auto_center(
    sample_view,
    omega,
    phiy,
    phiz,
    sampx,
    sampy,
    pixelsPerMm_Hor,
    pixelsPerMm_Ver,
    beam_xc,
    beam_yc,
    chi_angle,
    n_points,
    msg_cb,
    new_point_cb,
):
    imgWidth = sample_view.camera.get_width()
    imgHeight = sample_view.camera.get_height()

    # check if loop is there at the beginning
    i = 0
    while -1 in find_loop(
        sample_view, pixelsPerMm_Hor, chi_angle, msg_cb, new_point_cb
    ):
        omega.set_value_relative(90)
        i += 1
        if i > 4:
            if callable(msg_cb):
                logging.getLogger("HWR").info("No loop detected")
                msg_cb("No loop detected, aborting")
            return

    for k in range(NUM_CENTRING_ROUNDS):
        if callable(msg_cb):
            msg_cb("Doing automatic centring")

        centring_greenlet = gevent.spawn(
            center,
            omega,
            phiy,
            phiz,
            sampx,
            sampy,
            pixelsPerMm_Hor,
            pixelsPerMm_Ver,
            beam_xc,
            beam_yc,
            chi_angle,
            n_points,
        )

        for a in range(n_points):
            x, y = find_loop(
                sample_view, pixelsPerMm_Hor, chi_angle, msg_cb, new_point_cb
            )
            logging.getLogger("HWR").info("Lucid found loop at, x=%f, y=%f", x, y)
            if x < 0 or y < 0:
                for i in range(1, 18):
                    logging.getLogger("HWR").info("loop not found - moving back %d" % i)
                    omega.set_value_relative(5)
                    x, y = find_loop(
                        sample_view,
                        pixelsPerMm_Hor,
                        chi_angle,
                        msg_cb,
                        new_point_cb,
                    )
                    if -1 in (x, y):
                        continue
                    if x >= 0:
                        if y < imgHeight / 2:
                            y = 0
                            if callable(new_point_cb):
                                new_point_cb((x, y))
                            user_click(x, y, wait=True)
                            break
                        else:
                            y = imgHeight
                            if callable(new_point_cb):
                                new_point_cb((x, y))
                            user_click(x, y, wait=True)
                            break
                if -1 in (x, y):
                    centring_greenlet.kill()
                    logging.getLogger("HWR").debug(
                        f"DEBUG: Incorrect position from auto loop centring {(x, y)}"
                    )
                    raise RuntimeError("Could not centre sample automatically.")
                omega.set_value_relative(-i * 5)
            else:
                user_click(x, y, wait=True)

        centred_pos = centring_greenlet.get()
        end(centred_pos)

    return centred_pos
