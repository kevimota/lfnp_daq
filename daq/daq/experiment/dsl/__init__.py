"""Experiment Definition DSL for LFNP DAQ.

This module provides a Python-based domain-specific language (DSL) for defining
experiments. Users write Python scripts that instantiate objects from this DSL
to describe detectors, modules, readout groups, and environmental corrections.

The DSL is designed to be:
- Declarative: describes what hardware to use and how, not how to execute
- Serializable: all objects can be converted to JSON for storage/transmission
- Validatable: structure and constraints can be checked before execution
- Safe: no hardware side effects during definition

Example usage:
    from lfnp_experiment import Experiment, DetectorRef, V1718Crate, V965

    exp = Experiment(name="Muon Decay")
    det = exp.add_detector(DetectorRef(name="ScintillatorTop"))
    crate = exp.add_crate(V1718Crate(link=0))
    qdc = crate.add_module(V965(base_address=0x32000000, n_channels=16))
    exp.add_readout_group([qdc], trigger_source=det)
"""

from .experiment import Experiment
from .detectors import DetectorRef, EnvCorrection
from .vme import V1718Crate, V965, V1190, V1290
from .digitizers import DigitizerDT5742, DigitizerDT5743
from .readout import ReadoutGroup, ScalerReadout

__all__ = [
    "Experiment",
    "DetectorRef",
    "EnvCorrection",
    "V1718Crate",
    "V965",
    "V1190",
    "V1290",
    "DigitizerDT5742",
    "DigitizerDT5743",
    "ReadoutGroup",
    "ScalerReadout",
]
