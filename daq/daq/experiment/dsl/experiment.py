"""Main Experiment class for the DSL."""

from typing import Any, Dict, List, Optional
from .base import DSLBase
from .detectors import DetectorRef
from .vme import V1718Crate
from .digitizers import DigitizerDT5742, DigitizerDT5743
from .readout import ReadoutGroup, ScalerReadout


class Experiment(DSLBase):
    """Top-level experiment definition.

    An experiment is a complete description of a data acquisition setup:
    - Which detectors to use (and their setpoints)
    - Which crates/modules to use
    - How to read them out (readout groups)
    - Optional scaler readouts

    The experiment definition is declarative and has no side effects.
    It can be serialized to JSON and stored in the database.
    """

    def __init__(self, name: str, description: str = ""):
        """Initialize experiment.

        Args:
            name: Experiment name.
            description: Optional description.
        """
        self.name = name
        self.description = description
        self.detectors: List[DetectorRef] = []
        self.vme_crates: List[V1718Crate] = []
        self.digitizers: List = []
        self.readout_groups: List[ReadoutGroup] = []
        self.scaler_readouts: List[ScalerReadout] = []

    def add_detector(self, detector: DetectorRef) -> DetectorRef:
        """Add a detector to the experiment.

        Args:
            detector: Detector reference.

        Returns:
            The added detector for method chaining.
        """
        self.detectors.append(detector)
        return detector

    def add_vme_crate(self, crate: V1718Crate) -> V1718Crate:
        """Add a VME crate to the experiment.

        Args:
            crate: V1718 crate.

        Returns:
            The added crate for method chaining.
        """
        self.vme_crates.append(crate)
        return crate

    def add_digitizer(self, digitizer) :
        """Add a standalone digitizer to the experiment.

        Use this for digitizers not associated with a VME crate.
        For digitizers in a readout group, add them to the group instead.

        Args:
            digitizer: Digitizer instance.

        Returns:
            The added digitizer for method chaining.
        """
        self.digitizers.append(digitizer)
        return digitizer

    def add_readout_group(self, group: ReadoutGroup) -> ReadoutGroup:
        """Add a readout group to the experiment.

        A readout group defines which modules are read together on a trigger.

        Args:
            group: Readout group.

        Returns:
            The added group for method chaining.
        """
        self.readout_groups.append(group)
        return group

    def add_scaler_readout(self, scaler: ScalerReadout) -> ScalerReadout:
        """Add a scaler readout to the experiment.

        Scalers are read periodically for monitoring rates, etc.

        Args:
            scaler: Scaler readout.

        Returns:
            The added scaler for method chaining.
        """
        self.scaler_readouts.append(scaler)
        return scaler

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "type": "Experiment",
            "name": self.name,
            "description": self.description,
            "detectors": [d.to_dict() for d in self.detectors],
            "vme_crates": [c.to_dict() for c in self.vme_crates],
            "digitizers": [d.to_dict() for d in self.digitizers],
            "readout_groups": [g.to_dict() for g in self.readout_groups],
            "scaler_readouts": [s.to_dict() for s in self.scaler_readouts],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Experiment":
        """Create from dictionary."""
        exp = cls(
            name=data["name"],
            description=data.get("description", ""),
        )

        for det_data in data.get("detectors", []):
            exp.detectors.append(DetectorRef.from_dict(det_data))

        for crate_data in data.get("vme_crates", []):
            exp.vme_crates.append(V1718Crate.from_dict(crate_data))

        for digi_data in data.get("digitizers", []):
            digi_type = digi_data.get("type")
            if digi_type == "DigitizerDT5742":
                exp.digitizers.append(DigitizerDT5742.from_dict(digi_data))
            elif digi_type == "DigitizerDT5743":
                exp.digitizers.append(DigitizerDT5743.from_dict(digi_data))
            else:
                raise ValueError(f"Unknown digitizer type: {digi_type}")

        for group_data in data.get("readout_groups", []):
            exp.readout_groups.append(ReadoutGroup.from_dict(group_data))

        for scaler_data in data.get("scaler_readouts", []):
            exp.scaler_readouts.append(ScalerReadout.from_dict(scaler_data))

        return exp

    def validate(self) -> List[str]:
        """Validate the experiment definition.

        Returns:
            List of validation errors. Empty list means valid.
        """
        errors = []

        # Check for duplicate detector names
        detector_names = [d.name for d in self.detectors]
        if len(detector_names) != len(set(detector_names)):
            errors.append("Duplicate detector names found")

        # Check for duplicate VME addresses
        addresses = []
        for crate in self.vme_crates:
            for module in crate.modules:
                addr = (crate.link, module.base_address)
                if addr in addresses:
                    errors.append(f"Duplicate VME address: link={crate.link}, addr=0x{module.base_address:08X}")
                addresses.append(addr)

        # Check for duplicate digitizer links
        digitizer_links = [d.link for d in self.digitizers]
        if len(digitizer_links) != len(set(digitizer_links)):
            errors.append("Duplicate digitizer links found")

        # Check readout groups reference valid modules
        all_modules = []
        for crate in self.vme_crates:
            all_modules.extend(crate.modules)
        all_modules.extend(self.digitizers)

        for group in self.readout_groups:
            for module in group.modules:
                if module not in all_modules:
                    errors.append(f"Readout group references module not in experiment: {module.name}")

        return errors

    def get_summary(self) -> Dict[str, Any]:
        """Get a human-readable summary of the experiment.

        Returns:
            Dictionary with summary information.
        """
        return {
            "name": self.name,
            "description": self.description,
            "n_detectors": len(self.detectors),
            "n_vme_crates": len(self.vme_crates),
            "n_vme_modules": sum(len(c.modules) for c in self.vme_crates),
            "n_digitizers": len(self.digitizers),
            "n_readout_groups": len(self.readout_groups),
            "n_scalers": len(self.scaler_readouts),
        }
