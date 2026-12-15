"""Detector references and environmental correction for the DSL."""

import math
from typing import Any, Dict, Optional

from ..env_correction import FormulaError, validate_formula
from .base import DSLBase


class EnvCorrection(DSLBase):
    """Environmental correction model for detector HV setpoints.

    Reads attributes of one sensor (``params`` maps formula variables to
    attributes in the sensor's ``data`` dict) and evaluates ``formula``. The
    formula result is the absolute HV voltage to apply, where ``V0`` is the
    detector channel's effective (working) voltage:

        target = formula(V0=working_value, **sensor_attributes, **constants)

    For example:
        - sensor="lab-esp32-1" reads rows from the ``lab-esp32-1`` sensor
        - params={"T": "temperature", "P": "pressure"} binds T and P to
          attributes of that sensor's reading
        - formula="V0 * (1 + alpha * (T - T0) + beta * (P - P0))"
        - constants={"alpha": 0.002, "beta": -0.0005, "T0": 22.0, "P0": 1013.25}
    """

    def __init__(
        self,
        sensor: str,
        params: Dict[str, str],
        formula: str,
        constants: Dict[str, float],
        deadband_v: float = 1.0,
        max_step_v: float = 5.0,
        max_deviation_v: float = 50.0,
        max_sensor_age_seconds: float = 300.0,
        interval_seconds: float = 60.0,
        reference_conditions: Optional[Dict[str, float]] = None,
    ):
        """Initialize environmental correction.

        Args:
            sensor: Sensor name in the backend ``sensor_data`` table.
            params: Mapping of formula variable names to sensor data attributes.
            formula: Safe arithmetic formula for the target HV voltage.
            constants: Fixed numeric values used in the formula.
            deadband_v: Minimum change from the current setpoint to adjust.
            max_step_v: Maximum setpoint change per evaluation.
            max_deviation_v: Maximum deviation from the working value V0.
            max_sensor_age_seconds: Maximum sensor reading age before holding.
            interval_seconds: Minimum time between corrections.
            reference_conditions: Optional reference conditions metadata.
        """
        if not isinstance(sensor, str) or not sensor.strip():
            raise ValueError("EnvCorrection sensor must be a non-empty string")
        if not isinstance(params, dict) or not params:
            raise ValueError("EnvCorrection params must be a non-empty mapping")
        if not isinstance(constants, dict):
            raise ValueError("EnvCorrection constants must be a mapping")
        for var, attr in params.items():
            if not isinstance(var, str) or not var.isidentifier():
                raise ValueError(f"Invalid correction variable name: {var!r}")
            if var in ("V0",) or var in ("exp", "log", "sqrt"):
                raise ValueError(f"Reserved correction variable name: {var}")
            if not isinstance(attr, str) or not attr.strip():
                raise ValueError(f"Invalid sensor attribute for {var}: {attr!r}")
        for name, value in constants.items():
            if not isinstance(name, str) or not name.isidentifier():
                raise ValueError(f"Invalid correction constant name: {name!r}")
            if name in ("V0",) or name in ("exp", "log", "sqrt"):
                raise ValueError(f"Reserved correction constant name: {name}")
            if name in params:
                raise ValueError(f"Correction name used in both params and constants: {name}")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"Correction constant {name} must be numeric")
            if not math.isfinite(float(value)):
                raise ValueError(f"Correction constant {name} must be finite")
        for name, value in (
            ("deadband_v", deadband_v),
            ("max_step_v", max_step_v),
            ("max_deviation_v", max_deviation_v),
            ("max_sensor_age_seconds", max_sensor_age_seconds),
            ("interval_seconds", interval_seconds),
        ):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"EnvCorrection {name} must be numeric")
            if not math.isfinite(float(value)):
                raise ValueError(f"EnvCorrection {name} must be finite")
        if float(deadband_v) < 0:
            raise ValueError("EnvCorrection deadband_v must be >= 0")
        if float(max_step_v) <= 0:
            raise ValueError("EnvCorrection max_step_v must be > 0")
        if float(max_deviation_v) <= 0:
            raise ValueError("EnvCorrection max_deviation_v must be > 0")
        if float(max_sensor_age_seconds) <= 0:
            raise ValueError("EnvCorrection max_sensor_age_seconds must be > 0")
        if float(interval_seconds) <= 0:
            raise ValueError("EnvCorrection interval_seconds must be > 0")

        allowed = set(params) | set(constants) | {"V0"}
        try:
            validate_formula(formula, allowed)
        except FormulaError as exc:
            raise ValueError(str(exc)) from exc

        self.sensor = sensor
        self.params = dict(params)
        self.formula = formula
        self.constants = {key: float(value) for key, value in constants.items()}
        self.deadband_v = float(deadband_v)
        self.max_step_v = float(max_step_v)
        self.max_deviation_v = float(max_deviation_v)
        self.max_sensor_age_seconds = float(max_sensor_age_seconds)
        self.interval_seconds = float(interval_seconds)
        self.reference_conditions = reference_conditions or {}

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "type": "EnvCorrection",
            "sensor": self.sensor,
            "params": self.params,
            "formula": self.formula,
            "constants": self.constants,
            "deadband_v": self.deadband_v,
            "max_step_v": self.max_step_v,
            "max_deviation_v": self.max_deviation_v,
            "max_sensor_age_seconds": self.max_sensor_age_seconds,
            "interval_seconds": self.interval_seconds,
            "reference_conditions": self.reference_conditions,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EnvCorrection":
        """Create from dictionary."""
        return cls(
            sensor=data["sensor"],
            params=data["params"],
            formula=data["formula"],
            constants=data["constants"],
            deadband_v=data.get("deadband_v", 1.0),
            max_step_v=data.get("max_step_v", 5.0),
            max_deviation_v=data.get("max_deviation_v", 50.0),
            max_sensor_age_seconds=data.get("max_sensor_age_seconds", 300.0),
            interval_seconds=data.get("interval_seconds", 60.0),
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
