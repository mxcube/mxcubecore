from datetime import datetime

from mxcubecore.HardwareObjects.abstract.AbstractCollect import BeamlineConfig
from mxcubecore.HardwareObjects.abstract.AbstractMultiCollect import (
    BeamlineConfig as BeamlineMultiConfig,
)
from mxcubecore.log import hwr_log
from mxcubecore.model.lims_session import Proposal, Session

"""
From PyISPyB to MXCuBE
"""


def to_proposal(proposal: dict[str, str]) -> Proposal:
    """
    Converts proposal data received from PyISPyB REST API to a Proposal object.
    """
    return Proposal(
        code=proposal.get("proposalCode").upper(),
        number=proposal.get("proposalNumber"),
        proposal_id=str(proposal.get("proposalId")),
        title=proposal.get("title"),
        type=proposal.get("type", ""),
        name=proposal.get("proposal"),
    )


def is_time_between(start_datetime: datetime, end_datetime: datetime) -> bool:
    """Checks if the current time is between start and end."""
    today = datetime.today()  # noqa: DTZ002
    try:
        return start_datetime <= today <= end_datetime
    except TypeError:
        hwr_log.exception(
            "Invalid date format. start: %s, end: %s, now: %s",
            start_datetime,
            end_datetime,
            today,
        )
        return False


def to_session(session: dict, beamline: str) -> Session:
    """Converts session data received from PyISPyB REST API to a Session object."""
    proposal_name = session.get("proposal")
    proposal_code = "".join([c for c in proposal_name if not c.isdigit()])
    proposal_number = proposal_name[len(proposal_code) :]
    title = session.get("title", "")
    start_datetime = datetime.fromisoformat(session.get("startDate"))
    end_datetime = datetime.fromisoformat(session.get("endDate"))
    return Session(
        code=proposal_code,
        number=proposal_number,
        proposal_name=proposal_name,
        proposal_id=str(session.get("proposalId")),
        session_id=str(session.get("sessionId")),
        beamline_name=session.get("beamLineName", beamline),
        title=title,
        comments=session.get("comments"),
        start_datetime=start_datetime,
        end_datetime=end_datetime,
        nb_shifts=str(session.get("nbShifts", "")),
        scheduled=str(session.get("scheduled", "False")),
        is_scheduled_time=is_time_between(start_datetime, end_datetime),
        is_scheduled_beamline=True,  # MAX IV does not care about this value
    )


def to_sample(sample_data: dict) -> dict:
    """
    Convert sample data get from PyISPyB to internal
    sample data structure.

    Args:
        sample_data (dict): The raw sample data from PyISPyB.

    Returns:
        dict: A dictionary conteining keys required by internal sample structure.
    """
    container = sample_data["Container"]
    crystal = sample_data["Crystal"]
    return {
        # experimentType
        "sampleId": sample_data["blSampleId"],
        "code": sample_data["code"],
        "sampleName": sample_data["name"],
        "sampleLocation": sample_data["location"],
        "containerSampleChangerLocation": container["sampleChangerLocation"],
        "containerCode": container["code"],
        "proteinAcronym": crystal["Protein"]["acronym"],
        "crystalId": crystal["crystalId"],
        "crystalSpaceGroup": crystal["space_group"],
        "cellA": crystal["cell_a"],
        "cellAlpha": crystal["cell_alpha"],
        "cellB": crystal["cell_b"],
        "cellBeta": crystal["cell_beta"],
        "cellC": crystal["cell_c"],
        "cellGamma": crystal["cell_gamma"],
        "diffractionPlan": sample_data["DiffractionPlan"]["diffractionPlanId"],
    }


"""
From MXCuBE to PyISPyB
"""


def to_pyispyb_beamline_setup(
    collection: dict,
    bl_config: BeamlineConfig | BeamlineMultiConfig,
) -> dict:
    """
    Transforms data from BeamlineConfig named tumple and collection dict
    into the format accepted by PyISPyB.

    Args:
        mx_collection: A dictionary containing data collection information.
        bl_config: A named tuple containing beamline setup information.
    """
    # Present only in MultiCollect BeamlineConfig
    try:
        goniostat = {
            "goniostatMaxOscillationSpeed": bl_config.maximum_phi_speed,
            "goniostatMinOscillationWidth": bl_config.minimum_phi_oscillation,
        }
    except AttributeError:
        goniostat = {}

    # This is not ins use at Max IV but these are accepted by pyispyb
    additional_fields = {}
    for field in (
        "focalSpotSizeAtSample",
        "maxExpTimePerDataCollection",
        "minTransmission",
        "CS",
        "recordTimeStamp",
    ):
        try:
            additional_fields[field] = bl_config._asdict()[field]
        except KeyError:
            try:
                additional_fields[field] = collection[field]
            except KeyError:
                ...

    # this logic is inherited from ISPyBValueFactory::from_bl_config
    if bl_config.undulators:
        undulators = {
            "undulatorType%s" % (idx + 1): undulator.type
            for idx, undulator in enumerate(bl_config.undulators)
            if undulator is not None
        }
    else:
        undulators = {}

    return {
        "beamDivergenceHorizontal": bl_config.beam_divergence_horizontal,
        "beamDivergenceVertical": bl_config.beam_divergence_vertical,
        "focusingOptic": bl_config.focusing_optic,
        **goniostat,
        "minExposureTimePerImage": bl_config.minimum_exposure_time,
        "monochromatorType": bl_config.monochromator_type,
        "polarisation": bl_config.polarisation,
        "setupDate": datetime.isoformat(datetime.now()),  # or datetime.now()
        "synchrotronMode": collection.get("synchrotronMode", ""),
        "synchrotronName": bl_config.synchrotron_name,
        **undulators,
        **additional_fields,
    }


def to_pyispyb_data_collection(mx_collection: dict) -> dict:
    """
    Transforms data from dictionary containing data collection information
    into the format accepted by PyISPyB.

    Args:
        mx_collection: a dictionary containing data collection information.

    Returns:
        Dictionary with data collection information, where
        ``dataCollectionGroupId`` is the only mandatory field.
        Keys with ``None`` values are omitted.
    """
    fileinfo = mx_collection.get("fileinfo") or {}
    sample_ref = mx_collection.get("sample_reference") or {}
    try:
        osc = mx_collection["oscillation_sequence"][0]
    except IndexError as exc:
        msg = "Missing an oscillaition sequence in mx_collection! \n%s", mx_collection
        hwr_log(msg)
        raise RuntimeError(msg) from exc
    except (KeyError, TypeError):
        osc = {}

    axis_end = None
    if {"start", "range", "number_of_images"} <= osc.keys():
        axis_end = float(osc["start"]) + (
            float(osc["range"]) + float(osc.get("offset", 0))
        ) * int(osc["number_of_images"])

    phi_start = -9999
    rotation_axis = "Phi"
    if "kappaStart" in osc:
        phi_start = osc.get("phiStart", -9999)
        if osc["kappaStart"] not in [0, -9999]:
            rotation_axis = "Omega"

    start_time = mx_collection.get("collection_start_time")
    if start_time:
        try:
            start_time = datetime.strptime(start_time, "%Y-%m-%d %H:%M:%S").isoformat()
        except (TypeError, ValueError):
            pass

    wavelength = mx_collection.get("wavelength")
    if wavelength is None and mx_collection.get("energy"):
        wavelength = 12.3984 / float(mx_collection["energy"])

    data = {
        "dataCollectionGroupId": int(mx_collection["group_id"]),
        "dataCollectionId": mx_collection.get("collection_id"),
        "detectorId": mx_collection.get("detector_id"),
        "strategySubWedgeOrigId": mx_collection.get("screening_sub_wedge_id"),
        "blSampleId": mx_collection.get("blSampleId") or sample_ref.get("blSampleId"),
        "experimentType": mx_collection.get("experiment_type"),
        "runStatus": mx_collection.get("status"),
        "startTime": start_time,
        "endTime": datetime.now().isoformat(),
        "dataCollectionNumber": fileinfo.get("run_number"),
        "imageDirectory": fileinfo.get("directory"),
        "imagePrefix": fileinfo.get("prefix"),
        "imageSuffix": fileinfo.get("suffix"),
        "fileTemplate": fileinfo.get("template"),
        "axisStart": osc.get("start"),
        "axisEnd": axis_end,
        "axisRange": osc.get("range"),
        "overlap": -osc["offset"] if osc.get("offset") is not None else None,
        "numberOfImages": osc.get("number_of_images"),
        "startImageNumber": osc.get("start_image_number"),
        "numberOfPasses": osc.get("number_of_passes"),
        "exposureTime": osc.get("exposure_time"),
        "kappaStart": osc.get("kappaStart", -9999),
        "omegaStart": osc.get("start"),
        "phiStart": phi_start,
        "rotationAxis": rotation_axis,
        "detector2Theta": 0,
        "wavelength": wavelength,
        "detectorDistance": mx_collection.get(
            "detector_distance", mx_collection.get("detectorDistance")
        ),
        "detectorMode": mx_collection.get("detector_roi_mode"),
        "binning": mx_collection.get("detector_binning_mode"),
        "centeringMethod": mx_collection.get("centringMethod"),
    }
    # named identically
    for key in (
        "sessionId",
        "transmission",
        "synchrotronMode",
        "resolution",
        "resolutionAtCorner",
        "actualCenteringPosition",
        "actualSampleBarcode",
        "actualContainerBarcode",
        "comments",
        "xBeam",
        "yBeam",
        "beamSizeAtSampleX",
        "beamSizeAtSampleY",
        "beamShape",
        "slitGapHorizontal",
        "slitGapVertical",
        "flux",
        "flux_end",
        "totalAbsorbedDose",
        "undulatorGap1",
        "undulatorGap2",
        "undulatorGap3",
        "xtalSnapshotFullPath1",
        "xtalSnapshotFullPath2",
        "xtalSnapshotFullPath3",
        "xtalSnapshotFullPath4",
    ):
        data[key] = mx_collection.get(key)

    return {key: value for key, value in data.items() if value is not None}
