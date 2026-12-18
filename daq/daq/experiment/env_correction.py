"""Environmental correction of HV setpoints during a stable run.

Each detector's correction formula is evaluated against the latest sensor
reading and clamped (ceiling, total deviation, max step, deadband) before any
hardware write. Missing or stale sensor data holds the current setpoint.
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
import math
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Callable, Optional

_LOG = logging.getLogger("daq.experiment.env_correction")

ALLOWED_FUNCTIONS = {"exp": math.exp, "log": math.log, "sqrt": math.sqrt}
MAX_FORMULA_NODES = 200
MAX_FORMULA_MAGNITUDE = 1e12
MAX_POW_EXPONENT = 64

_RESERVED_NAMES = {"V0"} | set(ALLOWED_FUNCTIONS)
_WARNING_STATUSES = {"stale_sensor_hold", "formula_error", "write_failed"}


class FormulaError(ValueError):
    """Raised when a correction formula is invalid or cannot be evaluated."""


def _check_node(
    node: ast.AST,
    allowed_names: set[str],
    used_names: set[str],
    counter: list[int],
) -> None:
    counter[0] += 1
    if counter[0] > MAX_FORMULA_NODES:
        raise FormulaError("Formula is too large")
    if isinstance(node, ast.Expression):
        _check_node(node.body, allowed_names, used_names, counter)
    elif isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise FormulaError("Formula literals must be numeric")
        if not math.isfinite(float(node.value)):
            raise FormulaError("Formula literals must be finite")
    elif isinstance(node, ast.Name):
        if not isinstance(node.ctx, ast.Load):
            raise FormulaError("Unsupported formula name usage")
        if node.id in ALLOWED_FUNCTIONS:
            raise FormulaError(f"Function '{node.id}' must be called")
        if node.id not in allowed_names:
            raise FormulaError(f"Unknown formula variable: {node.id}")
        used_names.add(node.id)
    elif isinstance(node, ast.BinOp):
        if not isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)):
            raise FormulaError(
                f"Unsupported operator: {type(node.op).__name__}"
            )
        _check_node(node.left, allowed_names, used_names, counter)
        _check_node(node.right, allowed_names, used_names, counter)
    elif isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, (ast.UAdd, ast.USub)):
            raise FormulaError(
                f"Unsupported unary operator: {type(node.op).__name__}"
            )
        _check_node(node.operand, allowed_names, used_names, counter)
    elif isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in ALLOWED_FUNCTIONS:
            raise FormulaError("Only exp, log and sqrt calls are allowed")
        if len(node.args) != 1 or node.keywords:
            raise FormulaError("Formula functions take exactly one argument")
        _check_node(node.args[0], allowed_names, used_names, counter)
    else:
        raise FormulaError(f"Unsupported formula construct: {type(node).__name__}")


def _parse_formula(formula: str, allowed_names: set[str]) -> tuple[ast.Expression, set[str]]:
    if not isinstance(formula, str) or not formula.strip():
        raise FormulaError("Formula must be a non-empty string")
    try:
        tree = ast.parse(formula, mode="eval")
    except SyntaxError as exc:
        raise FormulaError(f"Invalid formula syntax: {exc.msg}") from exc
    used: set[str] = set()
    _check_node(tree, set(allowed_names), used, [0])
    return tree, used


def validate_formula(formula: str, allowed_names: set[str]) -> None:
    """Validate formula syntax and variable names without evaluating it."""
    _parse_formula(formula, allowed_names)


class SafeFormula:
    """Validated arithmetic formula over sensor variables and constants."""

    def __init__(self, formula: str, allowed_names: set[str]):
        self.formula = formula
        self._tree, self.variables = _parse_formula(formula, allowed_names)

    @staticmethod
    def _check_value(value: Any) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise FormulaError("Formula result is not a real number")
        result = float(value)
        if not math.isfinite(result) or abs(result) > MAX_FORMULA_MAGNITUDE:
            raise FormulaError("Formula result is out of range")
        return result

    def _eval(self, node: ast.AST, values: dict[str, float]) -> float:
        if isinstance(node, ast.Expression):
            return self._eval(node.body, values)
        if isinstance(node, ast.Constant):
            return self._check_value(node.value)
        if isinstance(node, ast.Name):
            if node.id not in values:
                raise FormulaError(f"Missing value for formula variable: {node.id}")
            return self._check_value(values[node.id])
        if isinstance(node, ast.UnaryOp):
            value = self._eval(node.operand, values)
            return self._check_value(value if isinstance(node.op, ast.UAdd) else -value)
        if isinstance(node, ast.BinOp):
            left = self._eval(node.left, values)
            right = self._eval(node.right, values)
            try:
                if isinstance(node.op, ast.Add):
                    result = left + right
                elif isinstance(node.op, ast.Sub):
                    result = left - right
                elif isinstance(node.op, ast.Mult):
                    result = left * right
                elif isinstance(node.op, ast.Div):
                    result = left / right
                else:
                    if abs(right) > MAX_POW_EXPONENT or abs(left) > 1e6:
                        raise FormulaError("Formula power operand is out of range")
                    result = left ** right
            except FormulaError:
                raise
            except (ArithmeticError, ValueError) as exc:
                raise FormulaError(f"Formula arithmetic error: {exc}") from exc
            return self._check_value(result)
        if isinstance(node, ast.Call):
            arg = self._eval(node.args[0], values)
            try:
                result = ALLOWED_FUNCTIONS[node.func.id](arg)
            except (ArithmeticError, ValueError) as exc:
                raise FormulaError(f"Formula math error: {exc}") from exc
            return self._check_value(result)
        raise FormulaError(f"Unsupported formula construct: {type(node).__name__}")

    def evaluate(self, values: dict[str, float]) -> float:
        return self._eval(self._tree, values)


def clamp_target(
    raw: float,
    *,
    current: float,
    working: float,
    svmax: float,
    max_step_v: Optional[float] = None,
    max_deviation_v: float,
) -> tuple[float, bool]:
    """Apply hard ceiling, total deviation and optional max step clamps."""
    ceiling = max(0.0, float(svmax))
    dev_lo = max(0.0, working - max_deviation_v)
    dev_hi = min(ceiling, working + max_deviation_v)
    target = min(max(float(raw), 0.0), ceiling)
    target = min(max(target, dev_lo), dev_hi)
    if max_step_v is not None:
        target = min(max(target, current - max_step_v), current + max_step_v)
    target = min(max(target, dev_lo), dev_hi)
    target = min(max(target, 0.0), ceiling)
    return target, target != float(raw)


@dataclass
class CorrectionChannel:
    """One detector HV channel bound to its detector's correction model."""

    detector: str
    ps_id: int
    slot: int
    channel: int
    working_value: float
    correction: Any
    channel_id: int = 0
    channel_label: str = ""


def make_correction_channel(
    detector_name: str, detector_ref: Any, channel: Any
) -> CorrectionChannel:
    """Build a correction channel from a detector reference and DB channel row."""
    return CorrectionChannel(
        detector=detector_name,
        channel_id=int(getattr(channel, "id", None) or 0),
        channel_label=getattr(channel, "label", "") or "",
        ps_id=int(channel.power_supply_id),
        slot=int(channel.slot),
        channel=int(channel.channel),
        working_value=float(
            (getattr(detector_ref, "working_values", {}) or {}).get(
                channel.label, channel.working_value
            )
        ),
        correction=detector_ref.correction,
    )


@dataclass
class SensorReading:
    name: str
    timestamp: Optional[datetime]
    data: dict[str, Any]


def read_latest_sensors(names: set[str]) -> dict[str, SensorReading]:
    """Read the latest ``sensor_data`` row for each requested sensor name."""
    from sqlmodel import select

    from ..core.db import SensorData, get_session

    readings: dict[str, SensorReading] = {}
    if not names:
        return readings
    with get_session() as session:
        for name in sorted(names):
            row = session.exec(
                select(SensorData)
                .where(SensorData.name == name)
                .order_by(SensorData.timestamp.desc())
                .limit(1)
            ).first()
            if row is not None:
                readings[name] = SensorReading(
                    row.name, row.timestamp, dict(row.data or {})
                )
    return readings


def _coerce_channel(item: Any) -> CorrectionChannel:
    if isinstance(item, CorrectionChannel):
        return item
    if isinstance(item, dict):
        return CorrectionChannel(**item)
    raise TypeError(f"Unsupported correction channel: {type(item).__name__}")


class EnvCorrectionController:
    """Evaluate, clamp and apply detector environmental corrections."""

    def __init__(
        self,
        mode: str,
        channels: list[Any],
        ps_interfaces: dict,
        hv_monitor: Any,
        saved_setpoints: dict[tuple[int, int, int], float],
        *,
        sensor_reader: Optional[Callable[[set[str]], dict[str, SensorReading]]] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
        monotonic_fn: Optional[Callable[[], float]] = None,
        ramp_tolerance_v: float = 1.0,
        ramp_timeout_seconds: float = 300.0,
        abort=None,
    ):
        if mode not in ("off", "dry_run", "active"):
            raise ValueError(f"Invalid env_correction_mode: {mode}")
        self.mode = mode
        self.channels = (
            []
            if mode == "off"
            else [_coerce_channel(item) for item in (channels or [])]
        )
        self.ps_interfaces = ps_interfaces
        self.hv_monitor = hv_monitor
        self.saved_setpoints = saved_setpoints
        self.sensor_reader = sensor_reader or read_latest_sensors
        self.now_fn = now_fn or (lambda: datetime.now(UTC))
        self.monotonic_fn = monotonic_fn or time.monotonic
        self.ramp_tolerance_v = float(ramp_tolerance_v)
        self.ramp_timeout_seconds = float(ramp_timeout_seconds)
        self._abort = abort

        self._svmax: dict[tuple[int, int, int], float] = {}
        self._formulas: dict[str, SafeFormula] = {}
        self._next_due: dict[str, float] = {}
        self._env_keys: list[tuple[str, str]] = []
        self._env_values: list[float] = []
        self._groups: dict[str, list[CorrectionChannel]] = {}
        for channel in self.channels:
            correction = channel.correction
            key = (channel.ps_id, channel.slot, channel.channel)
            if key not in self.saved_setpoints:
                raise ValueError(f"Correction channel {key} is not a configured HV channel")
            self._groups.setdefault(channel.detector, []).append(channel)
            for attr in correction.params.values():
                env_key = (correction.sensor, attr)
                if env_key not in self._env_keys:
                    self._env_keys.append(env_key)
        self._env_values = [math.nan] * len(self._env_keys)
        for detector, group in self._groups.items():
            correction = group[0].correction
            allowed = set(correction.params) | set(correction.constants) | {"V0"}
            self._formulas[detector] = SafeFormula(correction.formula, allowed)
        self.last_status: dict[str, str] = {}
        self.last_rows: list[dict] = []

    async def prepare(self) -> None:
        """Read SVMax for every bound channel and seed sensor fields."""
        # Imported lazily: the definition-loader subprocess imports this module
        # under a 128 MB address-space limit, and the CAEN library is too big.
        from ..hardware.power import ps_session

        self._sync_env_monitor()
        for channel in self.channels:
            key = (channel.ps_id, channel.slot, channel.channel)
            if key in self._svmax:
                continue
            ps_iface = self.ps_interfaces[channel.ps_id]
            with ps_session(ps_iface):
                if hasattr(ps_iface, "read_voltage_limit"):
                    vmax = float(ps_iface.read_voltage_limit(channel.slot, channel.channel))
                elif hasattr(ps_iface, "svmax"):
                    vmax = float(ps_iface.svmax)
                else:
                    raise RuntimeError(
                        f"Power supply {channel.ps_id} cannot report SVMax"
                    )
            self._svmax[key] = vmax
        now = self.monotonic_fn()
        for detector, group in self._groups.items():
            interval = float(group[0].correction.interval_seconds)
            self._next_due[detector] = now + interval

    @property
    def env_names(self) -> list[tuple[str, str]]:
        return list(self._env_keys)

    def env_values(self) -> list[float]:
        return list(self._env_values)

    def _sync_env_monitor(self) -> None:
        if hasattr(self.hv_monitor, "set_env_values"):
            self.hv_monitor.set_env_values(self._env_values)

    def _set_vcorr(self, key: tuple[int, int, int], value: float) -> None:
        if hasattr(self.hv_monitor, "set_vcorr"):
            self.hv_monitor.set_vcorr(*key, value)

    def _update_env_value(self, sensor: str, attr: str, reading: Optional[SensorReading]) -> None:
        try:
            idx = self._env_keys.index((sensor, attr))
        except ValueError:
            return
        value = math.nan
        if reading is not None:
            raw = reading.data.get(attr)
            if not isinstance(raw, bool):
                try:
                    candidate = float(raw)
                except (TypeError, ValueError):
                    candidate = math.nan
                if math.isfinite(candidate):
                    value = candidate
        self._env_values[idx] = value

    def set_working_value(self, value: float | dict[tuple[int, int, int], float]) -> None:
        """Update the V0 working value for all or selected correction channels."""
        if isinstance(value, dict):
            for channel in self.channels:
                key = (channel.ps_id, channel.slot, channel.channel)
                if key in value:
                    channel.working_value = float(value[key])
            return
        for channel in self.channels:
            channel.working_value = float(value)

    def _load_sensor(self, correction: Any, now: datetime) -> tuple[Optional[SensorReading], str, str]:
        sensor = correction.sensor
        try:
            readings = self.sensor_reader({sensor}) or {}
        except Exception as exc:
            readings = {}
            _LOG.warning("Failed to read sensor %s: %s", sensor, exc)
        reading = readings.get(sensor)
        for attr in correction.params.values():
            self._update_env_value(sensor, attr, reading)
        self._sync_env_monitor()

        inputs: dict[str, Any] = {}
        reason = ""
        if reading is None:
            reason = "missing_sensor"
        else:
            for var, attr in correction.params.items():
                inputs[var] = reading.data.get(attr)
            for var, attr in correction.params.items():
                raw = reading.data.get(attr)
                if raw is None:
                    reason = f"missing_attribute:{attr}"
                    break
                if isinstance(raw, bool):
                    reason = f"invalid_attribute:{attr}"
                    break
                try:
                    value = float(raw)
                except (TypeError, ValueError):
                    reason = f"invalid_attribute:{attr}"
                    break
                if not math.isfinite(value):
                    reason = f"invalid_attribute:{attr}"
                    break
            if not reason:
                if reading.timestamp is None:
                    reason = "missing_timestamp"
                else:
                    timestamp = reading.timestamp
                    if timestamp.tzinfo is None:
                        timestamp = timestamp.replace(tzinfo=UTC)
                    age = (now - timestamp).total_seconds()
                    if age > float(correction.max_sensor_age_seconds):
                        reason = "stale_sensor"
        sensor_inputs_json = json.dumps(inputs, sort_keys=True, default=str)
        return reading, sensor_inputs_json, reason

    def due(self) -> bool:
        if self.mode == "off":
            return False
        now = self.monotonic_fn()
        return any(
            now >= self._next_due.get(detector, float("inf"))
            for detector in self._groups
        )

    async def run_due(self) -> list[dict]:
        """Evaluate every detector whose correction interval has elapsed."""
        if self.mode == "off":
            return []
        now_mono = self.monotonic_fn()
        rows: list[dict] = []
        for detector, group in self._groups.items():
            if now_mono < self._next_due.get(detector, float("inf")):
                continue
            correction = group[0].correction
            rows.extend(await self._evaluate_group(detector, group, correction))
            self._next_due[detector] = (
                self.monotonic_fn() + float(correction.interval_seconds)
            )
        self.last_rows = rows
        return rows

    def _row(
        self,
        *,
        now: datetime,
        channel: CorrectionChannel,
        key: tuple[int, int, int],
        sensor_inputs_json: str,
        v_working: float,
        v_raw: float,
        v_target: float,
        vset_before: float,
        vset_after: float,
        dry_run: bool,
        applied: bool,
        clamped: bool,
        status: str,
        reason: str = "",
    ) -> dict:
        return {
            "timestamp_ms": int(now.timestamp() * 1000),
            "detector": channel.detector,
            "channel_id": int(channel.channel_id),
            "channel_label": str(channel.channel_label),
            "ps_id": int(key[0]),
            "slot": int(key[1]),
            "channel": int(key[2]),
            "sensor": str(channel.correction.sensor),
            "sensor_inputs_json": sensor_inputs_json,
            "v_working": float(v_working),
            "v_raw": float(v_raw),
            "v_target": float(v_target),
            "vset_before": float(vset_before),
            "vset_after": float(vset_after),
            "dry_run": bool(dry_run),
            "applied": bool(applied),
            "clamped": bool(clamped),
            "status": str(status),
            "reason": str(reason),
        }

    def _hold_rows(
        self,
        *,
        now: datetime,
        group: list[CorrectionChannel],
        correction: Any,
        sensor_inputs_json: str,
        status: str,
        reason: str,
    ) -> list[dict]:
        rows = []
        for channel in group:
            key = (channel.ps_id, channel.slot, channel.channel)
            current = float(self.saved_setpoints[key])
            self._set_vcorr(key, current)
            rows.append(
                self._row(
                    now=now,
                    channel=channel,
                    key=key,
                    sensor_inputs_json=sensor_inputs_json,
                    v_working=channel.working_value,
                    v_raw=math.nan,
                    v_target=current,
                    vset_before=current,
                    vset_after=current,
                    dry_run=self.mode == "dry_run",
                    applied=False,
                    clamped=False,
                    status=status,
                    reason=reason,
                )
            )
        self.last_status[group[0].detector] = status
        _LOG.warning(
            "Environmental correction hold for detector %s (%s): %s",
            group[0].detector,
            correction.sensor,
            reason,
        )
        self._sync_env_monitor()
        return rows

    async def resolve_commanded(
        self, targets: dict[tuple[int, int, int], float]
    ) -> tuple[dict[tuple[int, int, int], float], list[dict]]:
        """Resolve a commanded HV setpoint change with correction applied.

        Commanded transitions use ``V0`` = effective target, bypass deadband and
        max-step clamps, and apply the uncorrected target on sensor/formula
        errors. Returns ``(resolved_targets, adjustment_rows)``.
        """
        resolved = {key: float(value) for key, value in targets.items()}
        if self.mode == "off":
            return resolved, []
        now = self.now_fn()
        rows: list[dict] = []
        for detector, group in self._groups.items():
            correction = group[0].correction
            reading, sensor_inputs_json, reason = self._load_sensor(correction, now)
            statuses: list[str] = []
            for channel in group:
                key = (channel.ps_id, channel.slot, channel.channel)
                working = float(targets.get(key, channel.working_value))
                current = float(self.saved_setpoints.get(key, working))
                dry_run = self.mode == "dry_run"
                if reason:
                    self._set_vcorr(key, working)
                    resolved[key] = working
                    rows.append(
                        self._row(
                            now=now,
                            channel=channel,
                            key=key,
                            sensor_inputs_json=sensor_inputs_json,
                            v_working=working,
                            v_raw=math.nan,
                            v_target=working,
                            vset_before=current,
                            vset_after=working,
                            dry_run=dry_run,
                            applied=False,
                            clamped=False,
                            status="stale_sensor_hold",
                            reason=reason,
                        )
                    )
                    statuses.append("stale_sensor_hold")
                    _LOG.warning(
                        "Environmental correction hold for commanded change %s (%s): %s",
                        detector,
                        correction.sensor,
                        reason,
                    )
                    continue
                values = {
                    var: float(reading.data[attr])
                    for var, attr in correction.params.items()
                }
                values.update(
                    {name: float(value) for name, value in correction.constants.items()}
                )
                values["V0"] = working
                try:
                    raw_target = self._formulas[detector].evaluate(values)
                except FormulaError as exc:
                    self._set_vcorr(key, working)
                    resolved[key] = working
                    rows.append(
                        self._row(
                            now=now,
                            channel=channel,
                            key=key,
                            sensor_inputs_json=sensor_inputs_json,
                            v_working=working,
                            v_raw=math.nan,
                            v_target=working,
                            vset_before=current,
                            vset_after=working,
                            dry_run=dry_run,
                            applied=False,
                            clamped=False,
                            status="formula_error",
                            reason=str(exc),
                        )
                    )
                    statuses.append("formula_error")
                    _LOG.warning(
                        "Environmental correction formula error for commanded change %s: %s",
                        detector,
                        exc,
                    )
                    continue
                target, clamped = clamp_target(
                    raw_target,
                    current=working,
                    working=working,
                    svmax=self._svmax[key],
                    max_step_v=None,
                    max_deviation_v=float(correction.max_deviation_v),
                )
                self._set_vcorr(key, target)
                if dry_run:
                    resolved[key] = working
                    status = "dry_run"
                    vset_after = current
                    applied = False
                else:
                    resolved[key] = target
                    status = "applied"
                    vset_after = target
                    applied = True
                rows.append(
                    self._row(
                        now=now,
                        channel=channel,
                        key=key,
                        sensor_inputs_json=sensor_inputs_json,
                        v_working=working,
                        v_raw=raw_target,
                        v_target=target,
                        vset_before=current,
                        vset_after=vset_after,
                        dry_run=dry_run,
                        applied=applied,
                        clamped=clamped,
                        status=status,
                    )
                )
                statuses.append(status)
            self.last_status[detector] = next(
                (s for s in statuses if s in _WARNING_STATUSES),
                statuses[-1] if statuses else "ok",
            )
        self.last_rows = rows
        return resolved, rows

    async def _evaluate_group(
        self,
        detector: str,
        group: list[CorrectionChannel],
        correction: Any,
    ) -> list[dict]:
        now = self.now_fn()
        reading, sensor_inputs_json, reason = self._load_sensor(correction, now)
        if reason:
            return self._hold_rows(
                now=now,
                group=group,
                correction=correction,
                sensor_inputs_json=sensor_inputs_json,
                status="stale_sensor_hold",
                reason=reason,
            )

        formula = self._formulas[detector]
        rows: list[dict] = []
        statuses: list[str] = []
        for channel in group:
            key = (channel.ps_id, channel.slot, channel.channel)
            current = float(self.saved_setpoints[key])
            working = float(channel.working_value)
            values = {
                var: float(reading.data[attr])
                for var, attr in correction.params.items()
            }
            values.update({name: float(value) for name, value in correction.constants.items()})
            values["V0"] = working
            try:
                raw_target = formula.evaluate(values)
            except FormulaError as exc:
                rows.append(
                    self._row(
                        now=now,
                        channel=channel,
                        key=key,
                        sensor_inputs_json=sensor_inputs_json,
                        v_working=working,
                        v_raw=math.nan,
                        v_target=current,
                        vset_before=current,
                        vset_after=current,
                        dry_run=self.mode == "dry_run",
                        applied=False,
                        clamped=False,
                        status="formula_error",
                        reason=str(exc),
                    )
                )
                self._set_vcorr(key, current)
                statuses.append("formula_error")
                _LOG.warning(
                    "Environmental correction formula error for %s: %s",
                    detector,
                    exc,
                )
                continue

            target, clamped = clamp_target(
                raw_target,
                current=current,
                working=working,
                svmax=self._svmax[key],
                max_step_v=float(correction.max_step_v),
                max_deviation_v=float(correction.max_deviation_v),
            )
            self._set_vcorr(key, target)
            dry_run = self.mode == "dry_run"
            applied = False
            vset_after = current
            status = "dry_run" if dry_run else "applied"
            reason_text = ""
            if abs(target - current) < float(correction.deadband_v):
                status = "deadband"
            elif dry_run:
                status = "dry_run"
            else:
                from ..hardware.power import ps_session

                ps_iface = self.ps_interfaces[channel.ps_id]
                try:
                    with ps_session(ps_iface):
                        ps_iface.set_voltage(channel.slot, channel.channel, target)
                except Exception as exc:
                    status = "write_failed"
                    reason_text = str(exc)
                    _LOG.warning(
                        "Environmental correction HV write failed for %s: %s",
                        detector,
                        exc,
                    )
                else:
                    applied = True
                    vset_after = target
                    self.saved_setpoints[key] = target
                    if hasattr(self.hv_monitor, "set_setpoint"):
                        self.hv_monitor.set_setpoint(*key, target)
                    await self._wait_for_ramp(key, target)
                    status = "applied"
            rows.append(
                self._row(
                    now=now,
                    channel=channel,
                    key=key,
                    sensor_inputs_json=sensor_inputs_json,
                    v_working=working,
                    v_raw=raw_target,
                    v_target=target,
                    vset_before=current,
                    vset_after=vset_after,
                    dry_run=dry_run,
                    applied=applied,
                    clamped=clamped,
                    status=status,
                    reason=reason_text,
                )
            )
            statuses.append(status)
            if status == "applied":
                _LOG.info(
                    "Environmental correction applied %s PS%d %d/%d: %.2f -> %.2f V",
                    detector,
                    key[0],
                    key[1],
                    key[2],
                    current,
                    target,
                )
        self.last_status[detector] = next(
            (s for s in statuses if s in _WARNING_STATUSES),
            statuses[-1] if statuses else "ok",
        )
        return rows

    async def _wait_for_ramp(
        self, key: tuple[int, int, int], target: float
    ) -> None:
        from ..hardware.power import ps_session

        ps_id, slot, channel = key
        ps_iface = self.ps_interfaces[ps_id]
        deadline = self.monotonic_fn() + self.ramp_timeout_seconds
        near = 0
        while True:
            if self._abort is not None and self._abort():
                return
            if self.monotonic_fn() > deadline:
                raise TimeoutError(
                    f"HV ramp timeout for PS{ps_id} {slot}/{channel} -> {target} V"
                )
            with ps_session(ps_iface):
                status = ps_iface.read_status(slot, channel)
                if (
                    status.get("tripped")
                    or status.get("overcurrent")
                    or status.get("overvoltage")
                ):
                    from .scanner import HVTripError

                    raise HVTripError(
                        f"HV fault during correction on PS{ps_id} {slot}/{channel}"
                    )
                vmon = ps_iface.read_voltage(slot, channel)
            ramping = status.get("ramping_up") or status.get("ramping_down")
            tolerance_v = max(self.ramp_tolerance_v, abs(target) * 0.10)
            close = abs(vmon - target) <= tolerance_v
            if close and not ramping:
                return
            # The CAEN ramping bit can stick; trust two in-tolerance reads.
            if close:
                near += 1
                if near >= 2:
                    return
            else:
                near = 0
            await asyncio.sleep(0.005)

    def status_summary(self) -> str:
        if self.mode == "off":
            return "off"
        if not self.last_status:
            return "idle"
        for status in self.last_status.values():
            if status in _WARNING_STATUSES:
                return status
        return "ok"
