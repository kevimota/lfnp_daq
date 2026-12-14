"""Detector references and environmental correction for the DSL."""

from typing import Any, Dict, Optional
from .base import DSLBase


class EnvCorrection(DSLBase):
    """Environmental correction model for HV setpoints.

    Defines how environmental sensor readings (temperature, pressure, etc.)
    should be used to adjust detector HV setpoints.

    The formula is evaluated with sensor values substituted for parameter names.
    For example:
        - params={"T": "lab_temp"} means sensor "lab_temp" provides value for "T"
        - formula="V0 * (1 + alpha * (T - T0))" uses T from sensor
        - constants={"alpha": 0.001, "T0": 20.0} are fixed values

    The correction is applied as: V_corrected = V_working + formula(sensor_values)
    """

    def __init__(
        self,
        params: Dict[str, str],
        formula: str,
        constants: Dict[str, float],
        reference_conditions: Optional[Dict[str, float]] = None,
    ):
        """Initialize environmental correction.

        Args:
            params: Mapping of formula parameter names to sensor names.
                Example: {"T": "lab_temp", "P": "lab_pressure"}
            formula: Mathematical formula using parameters and constants.
                Example: "V0 * (1 + alpha * (T - T0) + beta * (P - P0))"
            constants: Fixed values used in the formula.
                Example: {"alpha": 0.001, "T0": 20.0, "beta": -0.0005, "P0": 1013.25}
            reference_conditions: Optional reference conditions for normalization.
                If provided, correction is relative to these values.
        """
        self.params = params
        self.formula = formula
        self.constants = constants
        self.reference_conditions = reference_conditions or {}

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "type": "EnvCorrection",
            "params": self.params,
            "formula": self.formula,
            "constants": self.constants,
            "reference_conditions": self.reference_conditions,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EnvCorrection":
        """Create from dictionary."""
        return cls(
            params=data["params"],
            formula=data["formula"],
            constants=data["constants"],
            reference_conditions=data.get("reference_conditions"),
        )


class DetectorRef(DSLBase):
    """Reference to a detector defined in the backend database.

    This class references an existing detector by name (or ID) and specifies
    which HV channels and setpoints to use. It does not create a new detector,
    but rather uses one that already exists in the system.

    Optional environmental correction can be applied to adjust HV setpoints
    based on sensor readings.
    """

    def __init__(
        self,
        name: str,
        working_values: Optional[Dict[str, float]] = None,
        correction: Optional[EnvCorrection] = None,
    ):
        """Initialize detector reference.

        Args:
            name: Detector name as defined in the backend database.
            working_values: Optional override for working values per channel.
                Keys are channel labels, values are voltages in Volts.
                If not provided, uses the detector's configured working values.
            correction: Optional environmental correction model.
                If provided, HV setpoints will be adjusted based on sensor readings.
        """
        self.name = name
        self.working_values = working_values or {}
        self.correction = correction

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        result = {
            "type": "DetectorRef",
            "name": self.name,
            "working_values": self.working_values,
        }
        if self.correction:
            result["correction"] = self.correction.to_dict()
        return result

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DetectorRef":
        """Create from dictionary."""
        correction = None
        if "correction" in data and data["correction"]:
            correction = EnvCorrection.from_dict(data["correction"])
        return cls(
            name=data["name"],
            working_values=data.get("working_values", {}),
            correction=correction,
        )
