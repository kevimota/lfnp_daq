"""Resolve and initialise hardware handles referenced by an experiment definition."""


async def init_ps_interfaces(experiment) -> tuple[dict, list[tuple[int, int, int]]]:
    """Initialise power supplies and HV channels referenced by experiment detectors."""
    from ...hardware.power import CaenPSInterface
    from ...core.db import get_session, CaenPS, Detector, DetectorChannel
    from sqlmodel import select

    ps_interfaces = {}
    hv_channels: list[tuple[int, int, int]] = []
    seen_channels: set[tuple[int, int, int]] = set()
    with get_session() as session:
        for detector_ref in experiment.detectors:
            detector = session.exec(
                select(Detector).where(Detector.name == detector_ref.name)
            ).first()
            if not detector:
                raise ValueError(f"Detector '{detector_ref.name}' not found in database")
            channels = session.exec(
                select(DetectorChannel).where(DetectorChannel.detector_id == detector.id)
            ).all()
            for channel in channels:
                if getattr(channel, "kind", "hv") != "hv":
                    continue
                key = (channel.power_supply_id, channel.slot, channel.channel)
                if key in seen_channels:
                    continue
                seen_channels.add(key)
                hv_channels.append(key)
                ps_id = channel.power_supply_id
                if ps_id in ps_interfaces:
                    continue
                ps = session.get(CaenPS, ps_id)
                if not ps:
                    raise ValueError(f"Power supply {ps_id} not found in database")
                ps_interfaces[ps_id] = CaenPSInterface(
                    ps.system_type, ps.link_type, ps.arg, ps.username, ps.password
                )
    return ps_interfaces, hv_channels


async def init_vme_modules(experiment) -> dict:
    """Initialise and configure VME modules from the experiment definition."""
    from ...hardware.vme.v1718 import V1718Bridge
    from ...hardware.vme.v965 import V965Driver
    from ...hardware.vme.v1x90 import V1190Driver, V1290Driver

    vme_modules = {}
    drivers = {"V965": V965Driver, "V1190": V1190Driver, "V1290": V1290Driver}

    for crate in experiment.vme_crates:
        bridge = V1718Bridge(link=crate.link)
        bridge.open()
        for module in crate.modules:
            cfg = module.to_dict()
            module_type = cfg["type"]
            driver_cls = drivers.get(module_type)
            if driver_cls is None:
                raise ValueError(f"Unknown VME module type: {module_type}")
            driver = driver_cls(bridge, module.base_address)
            driver.identify()
            driver.configure(cfg)
            vme_modules[(crate.link, module.base_address)] = driver
    return vme_modules


async def init_correction_channels(experiment) -> list:
    """Resolve detector HV channels that declare environmental correction."""
    from ...core.db import get_session, Detector, DetectorChannel
    from ..env_correction import make_correction_channel
    from sqlmodel import select

    channels = []
    with get_session() as session:
        for detector_ref in getattr(experiment, "detectors", []):
            correction = getattr(detector_ref, "correction", None)
            if correction is None:
                continue
            detector = session.exec(
                select(Detector).where(Detector.name == detector_ref.name)
            ).first()
            if not detector:
                raise ValueError(f"Detector '{detector_ref.name}' not found in database")
            rows = session.exec(
                select(DetectorChannel).where(DetectorChannel.detector_id == detector.id)
            ).all()
            for channel in rows:
                if getattr(channel, "kind", "hv") != "hv":
                    continue
                channels.append(
                    make_correction_channel(detector_ref.name, detector_ref, channel)
                )
    return channels


async def init_digitizers(experiment) -> dict:
    """Initialise digitizer scanners from the experiment definition.

    Digitizers are identified by link number, which is stored in the
    database row's ``arg`` column; the DSL class must match the row's
    board_model.
    """
    from ...hardware.digitizer_reader import DigitizerScanner
    from ...core.db import get_session, CaenDigitizer
    from sqlmodel import select

    digitizers = {}
    with get_session() as session:
        for digitizer_def in experiment.digitizers:
            dig = session.exec(
                select(CaenDigitizer).where(
                    CaenDigitizer.arg == str(digitizer_def.link)
                )
            ).first()
            if not dig:
                raise ValueError(
                    f"No digitizer with link {digitizer_def.link} "
                    f"(arg '{digitizer_def.link}') in database"
                )
            expected = getattr(digitizer_def, "BOARD_MODEL", None)
            if expected is not None and dig.board_model != expected:
                raise ValueError(
                    f"{type(digitizer_def).__name__} requires board_model {expected}; "
                    f"digitizer at link {digitizer_def.link} has board_model {dig.board_model}"
                )
            digitizers[digitizer_def.link] = DigitizerScanner(dig)
    return digitizers
