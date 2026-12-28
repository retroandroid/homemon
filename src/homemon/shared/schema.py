from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")


class Reading(StrictModel):
    value: float | None = None
    unit: str
    source: str
    reason: str | None = None
    kind: Literal["measured", "estimated"] = "measured"
    scope: str = "component"

    @model_validator(mode="after")
    def missing_reason(self) -> "Reading":
        if self.value is None and not self.reason:
            raise ValueError("unavailable readings require a reason")
        return self


class Interface(StrictModel):
    name: str
    rx_bytes: int = Field(ge=0)
    tx_bytes: int = Field(ge=0)
    rx_bytes_s: float | None = Field(default=None, ge=0)
    tx_bytes_s: float | None = Field(default=None, ge=0)
    speed_mbps: int | None = None
    wifi_signal_dbm: float | None = None
    wifi_link_mbps: float | None = None
    unavailable: dict[str, str] = Field(default_factory=dict)
    details: str = "Host interface traffic; includes LAN traffic. Wi-Fi link details unavailable without authorized nl80211 integration."


class AgentStatus(StrictModel):
    buffer_depth: int = Field(default=0, ge=0)
    buffer_capacity: int = Field(default=1440, ge=1)
    dropped_total: int = Field(default=0, ge=0)


class Sample(StrictModel):
    schema_version: Literal[1] = 1
    sample_id: UUID = Field(default_factory=uuid4)
    captured_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    boot_id: str = Field(max_length=128)
    uptime_s: float = Field(ge=0)
    specs: dict[str, str]
    readings: dict[str, Reading]
    interfaces: list[Interface]
    agent_status: AgentStatus = Field(default_factory=AgentStatus)

    @model_validator(mode="after")
    def aware(self) -> "Sample":
        if self.captured_at.tzinfo is None:
            raise ValueError("captured_at must include timezone")
        for reading in self.readings.values():
            if reading.value is not None:
                import math

                if not math.isfinite(reading.value):
                    raise ValueError("readings must be finite")
        return self


class Enrollment(StrictModel):
    name: str = Field(min_length=1, max_length=120)


class AlertRule(StrictModel):
    metric: str = Field(default="cpu.utilization", max_length=120)
    threshold: float = Field(default=90, allow_inf_nan=False)
    stale_after_s: int = Field(default=120, ge=10, le=86400)
