import os
from sqlmodel import Session, create_engine, Field, SQLModel, Column
from sqlalchemy import DateTime
from sqlalchemy.dialects.postgresql import JSONB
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
