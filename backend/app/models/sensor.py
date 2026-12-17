from sqlmodel import Field, SQLModel, Column
from sqlalchemy import DateTime, Index
from sqlalchemy.dialects.postgresql import JSONB
from datetime import datetime, UTC
from typing import Optional, Any


class SensorData(SQLModel, table=True):
    __tablename__ = "sensor_data"

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field()
    data: dict[str, Any] = Field(default={}, sa_column=Column(JSONB))
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_type=DateTime(timezone=True),
        index=True,
    )


# Serves "latest row per sensor name" (DISTINCT ON name ORDER BY timestamp DESC).
Index(
    "ix_sensor_data_name_timestamp",
    SensorData.name,
    SensorData.timestamp.desc(),
)


class SensorDataCreate(SQLModel):
    name: str = Field(max_length=64)
    data: dict[str, Any] = {}
