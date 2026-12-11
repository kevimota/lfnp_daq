from datetime import datetime, UTC
from typing import List, Optional

from sqlalchemy import DateTime, UniqueConstraint
from sqlmodel import Field, SQLModel


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Detector(SQLModel, table=True):
    __tablename__ = "detector"

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(unique=True, index=True)
    description: str = Field(default="")
    notes: str = Field(default="")
    created_at: datetime = Field(
        default_factory=_utcnow, sa_type=DateTime(timezone=True)
    )
    updated_at: datetime = Field(
        default_factory=_utcnow, sa_type=DateTime(timezone=True)
    )


class DetectorChannel(SQLModel, table=True):
    __tablename__ = "detector_channel"
    __table_args__ = (
        UniqueConstraint(
            "power_supply_id",
            "slot",
            "channel",
            name="uq_detector_channel_ps_slot_channel",
        ),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    detector_id: int = Field(foreign_key="detector.id", index=True)
    # Plain int, not a foreign key: a deleted power supply leaves the channel
    # row behind, marked orphaned, so the detector keeps its history.
    power_supply_id: int
    slot: int
    channel: int
    kind: str = Field(default="hv")
    label: str = Field(default="")
    standby_value: float
    working_value: float
    unit: str = Field(default="V")
    # Optional hardware settings. None means "leave the hardware untouched".
    iset_value: Optional[float] = Field(default=None)
    rup_value: Optional[float] = Field(default=None)
    rdwn_value: Optional[float] = Field(default=None)
    is_orphaned: bool = Field(default=False)


class DetectorChannelCreate(SQLModel):
    power_supply_id: int
    slot: int
    channel: int
    kind: str = "hv"
    label: str = ""
    standby_value: float
    working_value: float
    unit: str = "V"
    iset_value: Optional[float] = None
    rup_value: Optional[float] = None
    rdwn_value: Optional[float] = None


class DetectorChannelUpdate(SQLModel):
    power_supply_id: int | None = None
    slot: int | None = None
    channel: int | None = None
    kind: str | None = None
    label: str | None = None
    standby_value: float | None = None
    working_value: float | None = None
    unit: str | None = None
    iset_value: float | None = None
    rup_value: float | None = None
    rdwn_value: float | None = None


class DetectorChannelResponse(SQLModel):
    id: int
    detector_id: int
    power_supply_id: int
    slot: int
    channel: int
    kind: str
    label: str
    standby_value: float
    working_value: float
    unit: str
    iset_value: float | None
    rup_value: float | None
    rdwn_value: float | None
    is_orphaned: bool


class DetectorCreate(SQLModel):
    name: str
    description: str = ""
    notes: str = ""
    channels: List[DetectorChannelCreate] = []


class DetectorUpdate(SQLModel):
    name: str | None = None
    description: str | None = None
    notes: str | None = None


class DetectorResponse(SQLModel):
    id: int
    name: str
    description: str
    notes: str
    created_at: datetime
    updated_at: datetime
    channels: List[DetectorChannelResponse] = []


class DetectorApplyRequest(SQLModel):
    state: str
