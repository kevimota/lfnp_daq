"""Experiment layer tables (design §1.2, Milestone 7)."""

import uuid
from datetime import UTC, datetime
from typing import Any, Optional

from sqlalchemy import DateTime, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Column, Field, SQLModel


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _ts() -> Any:
    return Field(default_factory=_utcnow, sa_type=DateTime(timezone=True))


class Experiment(SQLModel, table=True):
    __tablename__ = "experiment"

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(unique=True, index=True)
    description: str = Field(default="")
    telegram_chat_id: Optional[str] = Field(default=None)
    active_definition_version_id: Optional[int] = Field(default=None, foreign_key="experiment_definition_version.id")
    deleted_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    created_at: datetime = _ts()
    updated_at: datetime = _ts()


class ExperimentMember(SQLModel, table=True):
    __tablename__ = "experiment_member"
    __table_args__ = (UniqueConstraint("experiment_id", "user_id", name="uq_experiment_member"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    experiment_id: int = Field(foreign_key="experiment.id", index=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", index=True)
    role: str = Field(default="operator")  # owner | editor | operator
    notify_email: bool = Field(default=True)
    created_at: datetime = _ts()


class ExperimentDefinitionVersion(SQLModel, table=True):
    __tablename__ = "experiment_definition_version"
    __table_args__ = (UniqueConstraint("experiment_id", "version_number", name="uq_definition_version"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    experiment_id: int = Field(foreign_key="experiment.id", index=True)
    version_number: int
    source_py: str = Field(default="")
    canonical_json: dict[str, Any] = Field(default={}, sa_column=Column(JSONB))
    content_hash: str = Field(default="")
    created_by_user_id: Optional[uuid.UUID] = Field(default=None, foreign_key="user.id")
    created_at: datetime = _ts()


class WorkflowDefinition(SQLModel, table=True):
    __tablename__ = "workflow_definition"

    id: Optional[int] = Field(default=None, primary_key=True)
    experiment_id: int = Field(foreign_key="experiment.id", index=True)
    name: str
    tasks_json: list[Any] = Field(default=[], sa_column=Column(JSONB))
    trip_policy_json: dict[str, Any] = Field(default={}, sa_column=Column(JSONB))
    created_at: datetime = _ts()
    updated_at: datetime = _ts()


class ExperimentSchedule(SQLModel, table=True):
    __tablename__ = "experiment_schedule"

    id: Optional[int] = Field(default=None, primary_key=True)
    workflow_id: int = Field(foreign_key="workflow_definition.id", index=True)
    name: str = Field(default="")
    trigger_type: str = Field(default="interval")  # interval | cron
    trigger_expr: str = Field(default="")
    missed_policy: str = Field(default="skip")  # skip | run_once_when_free
    enabled: bool = Field(default=True)
    last_run_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    next_run_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))


class WorkflowRun(SQLModel, table=True):
    __tablename__ = "workflow_run"

    id: Optional[int] = Field(default=None, primary_key=True)
    experiment_id: Optional[int] = Field(default=None, foreign_key="experiment.id", index=True)
    workflow_id: Optional[int] = Field(default=None, foreign_key="workflow_definition.id", index=True)
    definition_version_id: Optional[int] = Field(default=None, foreign_key="experiment_definition_version.id")
    status: str = Field(default="pending", index=True)
    trigger_source: str = Field(default="manual")
    data_path: Optional[str] = Field(default=None)
    started_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    stopped_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    error: Optional[str] = Field(default=None)
    created_at: datetime = _ts()


class TaskRun(SQLModel, table=True):
    __tablename__ = "task_run"

    id: Optional[int] = Field(default=None, primary_key=True)
    workflow_run_id: int = Field(foreign_key="workflow_run.id", index=True)
    task_index: int = Field(default=0)
    task_type: str = Field(default="")
    params_json: dict[str, Any] = Field(default={}, sa_column=Column(JSONB))
    status: str = Field(default="pending", index=True)
    data_path: Optional[str] = Field(default=None)
    started_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    stopped_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    error: Optional[str] = Field(default=None)


class CalibrationArtifact(SQLModel, table=True):
    __tablename__ = "calibration_artifact"

    id: Optional[int] = Field(default=None, primary_key=True)
    workflow_run_id: Optional[int] = Field(default=None, foreign_key="workflow_run.id", index=True)
    task_run_id: Optional[int] = Field(default=None, index=True)
    experiment_id: Optional[int] = Field(default=None, foreign_key="experiment.id", index=True)
    detector_id: Optional[int] = Field(default=None, foreign_key="detector.id", index=True)
    kind: str = Field(default="")
    status: str = Field(default="proposed", index=True)
    metrics_json: dict[str, Any] = Field(default={}, sa_column=Column(JSONB))
    proposed_changes_json: list[Any] = Field(default=[], sa_column=Column(JSONB))
    source_data_path: str = Field(default="")
    created_at: datetime = _ts()
    reviewed_by_user_id: Optional[uuid.UUID] = Field(default=None, foreign_key="user.id")
    reviewed_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))


class HVAdjustmentLog(SQLModel, table=True):
    __tablename__ = "hv_adjustment_log"

    id: Optional[int] = Field(default=None, primary_key=True)
    workflow_run_id: Optional[int] = Field(default=None, foreign_key="workflow_run.id", index=True)
    task_run_id: Optional[int] = Field(default=None, index=True)
    timestamp: datetime = Field(default_factory=_utcnow, sa_type=DateTime(timezone=True), index=True)
    detector: str = Field(default="")
    channel_id: Optional[int] = Field(default=None)
    channel_label: str = Field(default="")
    ps_id: Optional[int] = Field(default=None)
    slot: Optional[int] = Field(default=None)
    channel: Optional[int] = Field(default=None)
    sensor_inputs_json: dict[str, Any] = Field(default={}, sa_column=Column(JSONB))
    v_working: Optional[float] = Field(default=None)
    v_raw: Optional[float] = Field(default=None)
    v_target: Optional[float] = Field(default=None)
    vset_before: Optional[float] = Field(default=None)
    vset_after: Optional[float] = Field(default=None)
    dry_run: bool = Field(default=False)
    applied: bool = Field(default=False)
    clamped: bool = Field(default=False)
    status: str = Field(default="")
    reason: str = Field(default="")


class AnalysisJob(SQLModel, table=True):
    __tablename__ = "analysis_job"

    id: Optional[int] = Field(default=None, primary_key=True)
    workflow_run_id: Optional[int] = Field(default=None, foreign_key="workflow_run.id")
    task_run_id: Optional[int] = Field(default=None)
    script_name: str = Field(default="")
    params_json: dict[str, Any] = Field(default={}, sa_column=Column(JSONB))
    status: str = Field(default="pending", index=True)
    result_json: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSONB))
    created_at: datetime = _ts()
    finished_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))


# ── Request models ────────────────────────────────────────────────


class ExperimentCreate(SQLModel):
    name: str
    description: str = ""
    telegram_chat_id: Optional[str] = None


class ExperimentUpdate(SQLModel):
    name: Optional[str] = None
    description: Optional[str] = None


class TelegramChatUpdate(SQLModel):
    chat_id: Optional[str] = None


class MemberCreate(SQLModel):
    user_id: uuid.UUID
    role: str = Field(default="operator")
    notify_email: bool = True


class MemberUpdate(SQLModel):
    role: Optional[str] = Field(default=None)
    notify_email: Optional[bool] = None


class DefinitionPreviewRequest(SQLModel):
    source_py: str


class DefinitionSaveRequest(SQLModel):
    source_py: str = ""
    canonical_json: Optional[dict[str, Any]] = None


class WorkflowCreate(SQLModel):
    name: str
    tasks_json: list[Any] = Field(default=[])
    trip_policy_json: dict[str, Any] = Field(default={})


class WorkflowUpdate(SQLModel):
    name: Optional[str] = None
    tasks_json: Optional[list[Any]] = None
    trip_policy_json: Optional[dict[str, Any]] = None


class ScheduleCreate(SQLModel):
    workflow_id: int
    name: str = ""
    trigger_type: str = Field(default="interval")
    trigger_expr: str
    missed_policy: str = Field(default="skip")
    enabled: bool = True


class ScheduleUpdate(SQLModel):
    name: Optional[str] = None
    trigger_type: Optional[str] = Field(default=None)
    trigger_expr: Optional[str] = None
    missed_policy: Optional[str] = Field(default=None)
    enabled: Optional[bool] = None


class AnalysisJobCreate(SQLModel):
    script_name: str
    params_json: dict[str, Any] = Field(default={})
    workflow_run_id: Optional[int] = None
    task_run_id: Optional[int] = None
