"""Tests for experiment DSL and loader."""

import asyncio
from daq.experiment.dsl import (
    Experiment,
    DetectorRef,
    EnvCorrection,
    V1718Crate,
    V965,
    V1190,
    V1290,
    DigitizerDT5742,
    DigitizerDT5743,
    ReadoutGroup,
    ScalerReadout,
)
from daq.experiment.loader import load_definition, preview_definition
from daq.experiment.validator import validate_and_raise, SecurityViolation


def test_detector_ref():
    """Test DetectorRef creation and serialization."""
    det = DetectorRef(
        name="TestDetector",
        working_values={"ch0": 500.0, "ch1": 600.0},
    )
    assert det.name == "TestDetector"
    assert det.working_values["ch0"] == 500.0

    # Test serialization
    d = det.to_dict()
    assert d["type"] == "DetectorRef"
    assert d["name"] == "TestDetector"

    # Test deserialization
    det2 = DetectorRef.from_dict(d)
    assert det2.name == det.name
    assert det2.working_values == det.working_values


def test_env_correction():
    """Test EnvCorrection creation and serialization."""
    corr = EnvCorrection(
        sensor="lab-esp32-1",
        params={"T": "temperature"},
        formula="V0 * (1 + alpha * (T - T0))",
        constants={"alpha": 0.001, "T0": 20.0},
        deadband_v=1.5,
        max_step_v=4.0,
        max_deviation_v=30.0,
        max_sensor_age_seconds=120.0,
        interval_seconds=10.0,
    )
    assert corr.sensor == "lab-esp32-1"
    assert corr.params["T"] == "temperature"
    assert corr.formula == "V0 * (1 + alpha * (T - T0))"

    # Test serialization
    d = corr.to_dict()
    assert d["type"] == "EnvCorrection"
    assert "formula" in d
    assert d["sensor"] == "lab-esp32-1"
    assert d["max_step_v"] == 4.0

    # Test deserialization
    corr2 = EnvCorrection.from_dict(d)
    assert corr2.sensor == corr.sensor
    assert corr2.params == corr.params
    assert corr2.formula == corr.formula
    assert corr2.max_deviation_v == 30.0
    assert corr2.interval_seconds == 10.0


def test_vme_modules():
    """Test VME module creation."""
    qdc = V965(name="QDC", base_address=0x32000000, n_channels=16)
    assert qdc.name == "QDC"
    assert qdc.n_channels == 16

    tdc1 = V1190(name="TDC1", base_address=0x32100000, n_channels=32)
    assert tdc1.n_channels == 32

    tdc2 = V1290(name="TDC2", base_address=0x32200000, n_channels=16)
    assert tdc2.n_channels == 16

    # Defaults cover the largest variant of each family.
    assert V1190(name="TDC3", base_address=0x32300000).n_channels == 128
    assert V1290(name="TDC4", base_address=0x32400000).n_channels == 32

    # Test enabled channels
    qdc.set_enabled_channels([0, 1, 2, 3])
    assert qdc.enabled_channels == [0, 1, 2, 3]

    # Test serialization
    d = qdc.to_dict()
    assert d["type"] == "V965"
    qdc2 = V965.from_dict(d)
    assert qdc2.name == qdc.name
    assert qdc2.base_address == qdc.base_address


def test_v1718_crate():
    """Test V1718Crate creation."""
    crate = V1718Crate(link=0, name="TestCrate")
    assert crate.link == 0
    assert crate.name == "TestCrate"

    # Add modules
    qdc = V965(name="QDC", base_address=0x32000000)
    tdc = V1190(name="TDC", base_address=0x32100000)
    crate.add_module(qdc)
    crate.add_module(tdc)

    assert len(crate.modules) == 2
    assert crate.modules[0] == qdc

    # Test serialization
    d = crate.to_dict()
    assert d["type"] == "V1718Crate"
    assert len(d["modules"]) == 2

    crate2 = V1718Crate.from_dict(d)
    assert crate2.link == crate.link
    assert len(crate2.modules) == 2


def test_digitizer():
    """Test DT5742/DT5743 digitizer classes, link validation and fast trigger."""
    import pytest

    digi = DigitizerDT5742(
        name="TestDigitizer",
        link=2,
        fast_trigger=True,
        fast_trigger_edge="falling",
        fast_trigger_threshold_mv=-400.0,
    )
    assert digi.name == "TestDigitizer"
    assert digi.link == 2
    assert digi.fast_trigger is True
    assert digi.BOARD_MODEL == 18

    d = digi.to_dict()
    assert d["type"] == "DigitizerDT5742"
    digi2 = DigitizerDT5742.from_dict(d)
    assert digi2.name == digi.name
    assert digi2.link == digi.link

    digi3 = DigitizerDT5743(name="Other", link=5)
    assert digi3.BOARD_MODEL == 27
    assert DigitizerDT5743.from_dict(digi3.to_dict()).link == 5

    with pytest.raises(ValueError, match="link"):
        DigitizerDT5743(name="Bad", link=20)
    with pytest.raises(ValueError, match="fast_trigger_edge"):
        DigitizerDT5742(name="Bad", link=0, fast_trigger_edge="sideways")
    with pytest.raises(TypeError):
        DigitizerDT5743(name="Bad", link=0, fast_trigger=True)

    # Restored board params + per-channel dc_offset list form
    digi4 = DigitizerDT5743(
        name="Offsets", link=1, sampling_frequency_hz=1.6e9,
        record_length=2048, post_trigger_size=25, dc_offset=[10, 20, 30],
    )
    assert digi4.dc_offset == [10, 20, 30]
    assert digi4.sampling_frequency_hz == 1.6e9
    assert DigitizerDT5743.from_dict(digi4.to_dict()).dc_offset == [10, 20, 30]
    assert DigitizerDT5742(name="D", link=0).sampling_frequency_hz == 5e9
    assert DigitizerDT5742(name="D", link=0).dc_offset == 0
    with pytest.raises(ValueError, match="dc_offset"):
        DigitizerDT5743(name="Bad", link=0, dc_offset=70000)


def test_readout_group():
    """Test ReadoutGroup creation."""
    qdc = V965(name="QDC", base_address=0x32000000)
    tdc = V1190(name="TDC", base_address=0x32100000)
    det = DetectorRef(name="TestDetector")

    group = ReadoutGroup(
        modules=[qdc, tdc],
        trigger_source=det,
        use_blt=True,
        max_events=10000,
    )
    assert len(group.modules) == 2
    assert group.trigger_source == det
    assert group.max_events == 10000

    # Test serialization
    d = group.to_dict()
    assert d["type"] == "ReadoutGroup"
    assert len(d["modules"]) == 2
    assert "trigger_source" in d

    group2 = ReadoutGroup.from_dict(d)
    assert len(group2.modules) == 2
    assert group2.max_events == group.max_events


def test_experiment():
    """Test Experiment creation."""
    exp = Experiment(name="TestExperiment", description="Test description")
    assert exp.name == "TestExperiment"

    # Add detector
    det = DetectorRef(name="TestDetector")
    exp.add_detector(det)
    assert len(exp.detectors) == 1

    # Add crate with modules
    crate = V1718Crate(link=0)
    qdc = V965(name="QDC", base_address=0x32000000)
    crate.add_module(qdc)
    exp.add_vme_crate(crate)
    assert len(exp.vme_crates) == 1
    assert len(exp.vme_crates[0].modules) == 1

    # Add readout group
    group = ReadoutGroup(modules=[qdc], trigger_source=det)
    exp.add_readout_group(group)
    assert len(exp.readout_groups) == 1

    # Add scaler
    scaler = ScalerReadout(name="TestScaler", interval_seconds=10.0)
    exp.add_scaler_readout(scaler)
    assert len(exp.scaler_readouts) == 1

    # Test validation
    errors = exp.validate()
    assert len(errors) == 0

    # Test serialization
    d = exp.to_dict()
    assert d["type"] == "Experiment"
    assert len(d["detectors"]) == 1
    assert len(d["vme_crates"]) == 1
    assert len(d["readout_groups"]) == 1
    assert len(d["scaler_readouts"]) == 1

    # Test deserialization
    exp2 = Experiment.from_dict(d)
    assert exp2.name == exp.name
    assert len(exp2.detectors) == len(exp.detectors)
    assert len(exp2.vme_crates) == len(exp.vme_crates)


def test_validation_duplicate_detector():
    """Test validation catches duplicate detector names."""
    exp = Experiment(name="Test")
    exp.add_detector(DetectorRef(name="Det1"))
    exp.add_detector(DetectorRef(name="Det1"))  # Duplicate
    errors = exp.validate()
    assert len(errors) > 0
    assert "Duplicate detector" in errors[0]


def test_validation_duplicate_vme_address():
    """Test validation catches duplicate VME addresses."""
    exp = Experiment(name="Test")
    crate = V1718Crate(link=0)
    qdc1 = V965(name="QDC1", base_address=0x32000000)
    qdc2 = V965(name="QDC2", base_address=0x32000000)  # Same address
    crate.add_module(qdc1)
    crate.add_module(qdc2)
    exp.add_vme_crate(crate)
    errors = exp.validate()
    assert len(errors) > 0
    assert "Duplicate VME address" in errors[0]


def test_get_summary():
    """Test experiment summary generation."""
    exp = Experiment(name="Test")
    exp.add_detector(DetectorRef(name="Det1"))
    crate = V1718Crate(link=0)
    crate.add_module(V965(name="QDC", base_address=0x32000000))
    exp.add_vme_crate(crate)
    exp.add_readout_group(ReadoutGroup(modules=[crate.modules[0]]))
    exp.add_scaler_readout(ScalerReadout(name="Scaler"))

    summary = exp.get_summary()
    assert summary["n_detectors"] == 1
    assert summary["n_vme_crates"] == 1
    assert summary["n_vme_modules"] == 1
    assert summary["n_readout_groups"] == 1
    assert summary["n_scalers"] == 1


def test_load_definition_valid():
    """Test loading a valid definition."""
    source = """
from lfnp_experiment import Experiment, DetectorRef, V1718Crate, V965, ReadoutGroup

exp = Experiment(name="TestExperiment")
det = exp.add_detector(DetectorRef(name="TestDetector"))
crate = exp.add_vme_crate(V1718Crate(link=0))
qdc = crate.add_module(V965(name="QDC", base_address=0x32000000))
exp.add_readout_group(ReadoutGroup(modules=[qdc], trigger_source=det))
"""
    result = asyncio.run(load_definition(source))
    assert "experiment" in result
    assert "canonical_json" in result
    assert "source_hash" in result
    assert result["experiment"]["name"] == "TestExperiment"


def test_load_definition_with_correction():
    """Test loading a definition with environmental correction."""
    source = """
from lfnp_experiment import Experiment, DetectorRef, EnvCorrection

exp = Experiment(name="TestExperiment")
det = exp.add_detector(
    DetectorRef(
        name="TestDetector",
        correction=EnvCorrection(
            sensor="lab-esp32-1",
            params={"T": "temperature"},
            formula="V0 * (1 + alpha * (T - T0))",
            constants={"alpha": 0.001, "T0": 20.0},
        )
    )
)
"""
    result = asyncio.run(load_definition(source))
    assert result["experiment"]["detectors"][0]["correction"]["formula"]


def test_load_definition_invalid():
    """Test loading a definition with security violation."""
    source = """
import os
from lfnp_experiment import Experiment

exp = Experiment(name="Test")
"""
    try:
        asyncio.run(load_definition(source))
        assert False, "Should have raised SecurityViolation"
    except SecurityViolation as e:
        assert "Forbidden import" in str(e)


def test_load_definition_forbidden_builtin():
    """Test loading a definition using forbidden builtin."""
    source = """
from lfnp_experiment import Experiment

exp = Experiment(name="Test")
eval("1+1")  # Forbidden
"""
    try:
        asyncio.run(load_definition(source))
        assert False, "Should have raised SecurityViolation"
    except SecurityViolation as e:
        assert "Forbidden builtin" in str(e)


def test_load_definition_forbidden_attribute():
    """Test loading a definition accessing forbidden attribute."""
    source = """
from lfnp_experiment import Experiment

exp = Experiment(name="Test")
exp.__class__  # Forbidden
"""
    try:
        asyncio.run(load_definition(source))
        assert False, "Should have raised SecurityViolation"
    except SecurityViolation as e:
        assert "Forbidden attribute" in str(e)


def test_validator_no_violations():
    """Test AST validator with clean code."""
    source = """
from lfnp_experiment import Experiment, DetectorRef

exp = Experiment(name="Test")
det = DetectorRef(name="Det1")
exp.add_detector(det)
"""
    # Should not raise any exception
    validate_and_raise(source)


def test_validator_forbidden_import():
    """Test AST validator catches forbidden imports."""
    source = """
import os
"""
    try:
        validate_and_raise(source)
        assert False, "Should have raised SecurityViolation"
    except SecurityViolation:
        pass  # Expected


def test_validator_forbidden_builtin():
    """Test AST validator catches forbidden builtins."""
    source = """
eval("1+1")
"""
    try:
        validate_and_raise(source)
        assert False, "Should have raised SecurityViolation"
    except SecurityViolation:
        pass  # Expected


def test_validator_forbidden_attribute():
    """Test AST validator catches forbidden attributes."""
    source = """
x.__class__
"""
    try:
        validate_and_raise(source)
        assert False, "Should have raised SecurityViolation"
    except SecurityViolation:
        pass  # Expected


def test_validator_allowed_math():
    """Test AST validator allows math functions."""
    source = """
from lfnp_experiment import Experiment

exp = Experiment(name="Test")
x = 2 * 3.14159
y = max(1, 2, 3)
z = abs(-5)
"""
    # Should not raise any exception
    validate_and_raise(source)
