import os
import uuid
from sqlmodel import Session, create_engine, Field, SQLModel, Column
from sqlalchemy import DateTime
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from typing import Any, Optional, List
from datetime import datetime, UTC


def _database_url() -> str:
    user = os.getenv("DATABASE_USER", "postgres")
    password = os.getenv("DATABASE_PASSWORD", "")
    host = os.getenv("DATABASE_HOST", "postgresql")
    port = os.getenv("DATABASE_PORT", "5432")
    name = os.getenv("DATABASE_NAME", "lfnp_daq")
    return f"postgresql+psycopg://{user}:{password}@{host}:{port}/{name}"


engine = create_engine(_database_url())


def get_session() -> Session:
    return Session(engine)


# ── Table definitions (read-only; schema managed by backend) ────

class CaenPS(SQLModel, table=True):
    __tablename__ = "caen_ps"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    system_type: int
    link_type: int
    arg: str
    username: str
    password: str


class CaenDigitizer(SQLModel, table=True):
    __tablename__ = "caen_digitizer"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    board_model: int
    link: int = Field(default=0)
    connection_type: int
    arg: str
    conet_node: int = Field(default=0)
    vme_base_address: int = Field(default=0)
    comment: str = Field(default="")


class Detector(SQLModel, table=True):
    __tablename__ = "detector"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    description: str = Field(default="")
    notes: str = Field(default="")
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_type=DateTime(timezone=True),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_type=DateTime(timezone=True),
    )


class DetectorChannel(SQLModel, table=True):
    __tablename__ = "detector_channel"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    detector_id: int = Field(index=True)
    power_supply_id: int
    slot: int
    channel: int
    kind: str = Field(default="hv")
    label: str = Field(default="")
    standby_value: float
    working_value: float
    unit: str = Field(default="V")
    iset_value: Optional[float] = None
    rup_value: Optional[float] = None
    rdwn_value: Optional[float] = None
    is_orphaned: bool = Field(default=False)


class SensorData(SQLModel, table=True):
    __tablename__ = "sensor_data"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    data: dict[str, Any] = Field(default={}, sa_column=Column(JSONB))
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_type=DateTime(timezone=True),
        index=True,
    )


# ── Experiment layer (M7; schema owned by backend Alembic) ───────


def _ts_field():
    return Field(default_factory=lambda: datetime.now(UTC), sa_type=DateTime(timezone=True))


class User(SQLModel, table=True):
    __tablename__ = "user"
    __table_args__ = {"extend_existing": True}

    id: uuid.UUID = Field(default=None, sa_column=Column(PG_UUID(as_uuid=True), primary_key=True, nullable=False))
    email: str = Field(default="")
    is_active: bool = Field(default=True)


class Experiment(SQLModel, table=True):
    __tablename__ = "experiment"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(default="", index=True)
    description: str = Field(default="")
    telegram_chat_id: Optional[str] = None
    active_definition_version_id: Optional[int] = None
    deleted_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    created_at: datetime = _ts_field()
    updated_at: datetime = _ts_field()


class ExperimentMember(SQLModel, table=True):
    __tablename__ = "experiment_member"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    experiment_id: int = Field(index=True)
    user_id: uuid.UUID = Field(default=None, sa_column=Column(PG_UUID(as_uuid=True), nullable=False))
    role: str = Field(default="operator")
    notify_email: bool = Field(default=True)
    created_at: datetime = _ts_field()


class ExperimentDefinitionVersion(SQLModel, table=True):
    __tablename__ = "experiment_definition_version"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    experiment_id: int = Field(index=True)
    version_number: int = Field(default=1)
    source_py: str = Field(default="")
    canonical_json: dict[str, Any] = Field(default={}, sa_column=Column(JSONB))
    content_hash: str = Field(default="")
    created_by_user_id: Optional[uuid.UUID] = Field(default=None, sa_column=Column(PG_UUID(as_uuid=True)))
    created_at: datetime = _ts_field()


class WorkflowDefinition(SQLModel, table=True):
    __tablename__ = "workflow_definition"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    experiment_id: int = Field(index=True)
    name: str = Field(default="")
    tasks_json: list = Field(default=[], sa_column=Column(JSONB))
    trip_policy_json: dict = Field(default={}, sa_column=Column(JSONB))
    created_at: datetime = _ts_field()
    updated_at: datetime = _ts_field()


class ExperimentSchedule(SQLModel, table=True):
    __tablename__ = "experiment_schedule"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    workflow_id: int = Field(index=True)
    name: str = Field(default="")
    trigger_type: str = Field(default="interval")
    trigger_expr: str = Field(default="")
    missed_policy: str = Field(default="skip")
    enabled: bool = Field(default=True)
    last_run_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    next_run_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))


class WorkflowRun(SQLModel, table=True):
    __tablename__ = "workflow_run"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    experiment_id: Optional[int] = Field(default=None, index=True)
    workflow_id: Optional[int] = Field(default=None, index=True)
    definition_version_id: Optional[int] = None
    status: str = Field(default="pending", index=True)
    trigger_source: str = Field(default="manual")
    data_path: Optional[str] = None
    started_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    stopped_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    error: Optional[str] = None
    created_at: datetime = _ts_field()


class TaskRun(SQLModel, table=True):
    __tablename__ = "task_run"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    workflow_run_id: int = Field(index=True)
    task_index: int = Field(default=0)
    task_type: str = Field(default="")
    params_json: dict = Field(default={}, sa_column=Column(JSONB))
    status: str = Field(default="pending", index=True)
    data_path: Optional[str] = None
    started_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    stopped_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    error: Optional[str] = None


class CalibrationArtifact(SQLModel, table=True):
    __tablename__ = "calibration_artifact"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    workflow_run_id: Optional[int] = Field(default=None, index=True)
    task_run_id: Optional[int] = Field(default=None, index=True)
    experiment_id: Optional[int] = Field(default=None, index=True)
    detector_id: Optional[int] = Field(default=None, index=True)
    kind: str = Field(default="")
    status: str = Field(default="proposed", index=True)
    metrics_json: dict = Field(default={}, sa_column=Column(JSONB))
    proposed_changes_json: list = Field(default=[], sa_column=Column(JSONB))
    source_data_path: str = Field(default="")
    created_at: datetime = _ts_field()
    reviewed_by_user_id: Optional[uuid.UUID] = Field(default=None, sa_column=Column(PG_UUID(as_uuid=True)))
    reviewed_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))


class HVAdjustmentLog(SQLModel, table=True):
    __tablename__ = "hv_adjustment_log"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    workflow_run_id: Optional[int] = Field(default=None, index=True)
    task_run_id: Optional[int] = Field(default=None, index=True)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC), sa_type=DateTime(timezone=True), index=True)
    detector: str = Field(default="")
    channel_id: Optional[int] = None
    channel_label: str = Field(default="")
    ps_id: Optional[int] = None
    slot: Optional[int] = None
    channel: Optional[int] = None
    sensor_inputs_json: dict = Field(default={}, sa_column=Column(JSONB))
    v_working: Optional[float] = None
    v_raw: Optional[float] = None
    v_target: Optional[float] = None
    vset_before: Optional[float] = None
    vset_after: Optional[float] = None
    dry_run: bool = Field(default=False)
    applied: bool = Field(default=False)
    clamped: bool = Field(default=False)
    status: str = Field(default="")
    reason: str = Field(default="")


class AnalysisJob(SQLModel, table=True):
    __tablename__ = "analysis_job"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    workflow_run_id: Optional[int] = None
    task_run_id: Optional[int] = None
    script_name: str = Field(default="")
    params_json: dict = Field(default={}, sa_column=Column(JSONB))
    status: str = Field(default="pending", index=True)
    result_json: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    created_at: datetime = _ts_field()
    finished_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))


class DAQConfigurationDB(SQLModel, table=True):
    __tablename__ = "daq_configuration"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    type: str = Field(default="hv_scan")
    voltage_points: List = Field(default=[], sa_column=Column(JSONB))
    wait_time_seconds: int
    sample_interval_seconds: float
    number_of_samples: int = Field(default=60)
    end_voltage: int = Field(default=0)
    power_supply: Optional[int] = Field(default=None, foreign_key="caen_ps.id")
    digitizer_id: Optional[int] = Field(default=None, foreign_key="caen_digitizer.id")
    trigger_mode: Optional[str] = Field(default=None)
    trigger_frequency_hz: Optional[float] = Field(default=None)
    sampling_frequency_hz: Optional[float] = Field(default=None)
    number_of_triggers: Optional[int] = Field(default=None)
    record_length: Optional[int] = Field(default=None)
    post_trigger_size: Optional[int] = Field(default=None)
    dc_offset: Optional[int] = Field(default=None)
    channels: Optional[List] = Field(default=None, sa_column=Column(JSONB))
    fast_trigger_digitizing: Optional[bool] = Field(default=None)
    fast_trigger_threshold: Optional[int] = Field(default=None)
    fast_trigger_dc_offset: Optional[int] = Field(default=None)
    fast_trigger_edge: Optional[str] = Field(default=None)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_type=DateTime(timezone=True),
    )


class DAQRuns(SQLModel, table=True):
    __tablename__ = "daq_runs"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    configuration_id: int = Field(default=0)
    status: str = Field(default="running")
    data_path: Optional[str] = None
    label: Optional[str] = None
    comments: Optional[str] = None
    started_at: Optional[datetime] = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )
    stopped_at: Optional[datetime] = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_type=DateTime(timezone=True),
    )


class AppSetting(SQLModel, table=True):
    __tablename__ = "app_settings"
    __table_args__ = {"extend_existing": True}

    key: str = Field(primary_key=True)
    value: Any = Field(default={}, sa_column=Column(JSONB))
