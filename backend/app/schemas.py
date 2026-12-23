"""Pydantic request schemas for the LIGHTINGALE bridge API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

AlertStatus = Literal["new", "acknowledged", "dispatched", "rescued", "closed", "false_alarm"]
ALL_STATUSES: tuple[str, ...] = ("new", "acknowledged", "dispatched", "rescued", "closed", "false_alarm")


class RelayFrameIn(BaseModel):
    """One LoRa frame received by a relay node and forwarded over the internet."""

    relay_id: str = Field(pattern=r"^[0-9a-fA-F]{6}$", description="3-byte relay id as 6 hex chars")
    frame: str = Field(min_length=2, max_length=200, description="Raw frame bytes as hex")
    rssi: int = Field(default=-110, ge=-150, le=10, description="RSSI measured by the relay in dBm")
    snr: float = Field(default=0.0, ge=-30.0, le=30.0, description="LoRa SNR in dB")
    hop_count: int = Field(default=1, ge=1, le=15, description="Number of radio hops so far")

    @field_validator("relay_id")
    @classmethod
    def _lower_relay(cls, value: str) -> str:
        return value.lower()

    @field_validator("frame")
    @classmethod
    def _valid_hex(cls, value: str) -> str:
        cleaned = value.strip().lower().replace(" ", "")
        if len(cleaned) % 2 != 0:
            raise ValueError("frame hex must have an even number of characters")
        try:
            raw = bytes.fromhex(cleaned)
        except ValueError as exc:
            raise ValueError("frame is not valid hex") from exc
        if not 1 <= len(raw) <= 64:
            raise ValueError("frame must decode to 1..64 bytes")
        return cleaned


class AlertUpdateIn(BaseModel):
    status: AlertStatus | None = None
    note: str | None = Field(default=None, max_length=280)
    assigned_to: str | None = Field(default=None, max_length=60)


class DemoSosIn(BaseModel):
    scenario: Literal["medical", "water", "vehicle", "stranded", "random"] | None = None
    need: int | None = Field(default=None, ge=0, le=7)
    text: str | None = Field(default=None, max_length=21)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    battery: int | None = Field(default=None, ge=0, le=100)
    people: int | None = Field(default=None, ge=0, le=7)
    accuracy: int | None = Field(default=None, ge=0, le=65534)
    relay_id: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{6}$")
    device_id: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{6}$")


class DemoHeartbeatIn(BaseModel):
    node_id: str = Field(pattern=r"^[0-9a-fA-F]{6}$")
    name: str | None = Field(default=None, max_length=60)
    battery_pct: int | None = Field(default=85, ge=0, le=100)
    battery_mv: int = Field(default=3950, ge=0, le=65535)
    solar_mv: int = Field(default=5200, ge=0, le=65535)
    queue_len: int = Field(default=0, ge=0, le=255)
    internet_up: bool = True
