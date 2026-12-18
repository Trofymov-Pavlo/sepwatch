"""Central configuration (SW-002). Every value can be overridden by a SEPWATCH_* env variable."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class SourceMode(StrEnum):
    LIVE = "live"
    REPLAY = "replay"


class BoundingBox(BaseSettings):
    lamin: float = 45.8
    lomin: float = 5.9
    lamax: float = 47.9
    lomax: float = 10.6

    @property
    def area_deg2(self) -> float:
        return (self.lamax - self.lamin) * (self.lomax - self.lomin)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SEPWATCH_", env_file=".env", env_nested_delimiter="__", extra="ignore"
    )

    # OpenSky
    opensky_client_id: str | None = None
    opensky_client_secret: SecretStr | None = None
    opensky_api_url: str = "https://opensky-network.org/api"
    opensky_token_url: str = (
        "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token"
    )
    daily_credits: int = 4000
    min_poll_interval_s: float = 10.0
    peak_hours_local: tuple[int, int] = (6, 20)
    bbox: BoundingBox = Field(default_factory=BoundingBox)

    # Source
    mode: SourceMode = SourceMode.REPLAY
    replay_path: Path = Path("data/sample")
    replay_speed: float = 10.0
    replay_cycle_s: float = 10.0
    replay_loop: bool = True

    # Separation minima and horizons
    sep_horizontal_nm: float = 5.0
    sep_vertical_ft: float = 1000.0
    # GeoJSON of zones with their own horizontal minimum, e.g. 3 NM in a TMA (SW-056)
    zones_path: Path | None = None
    stca_horizon_s: float = 120.0
    mtcd_horizon_s: float = 600.0
    detection_step_s: float = 10.0
    # Alert on P(conflict) >= threshold when the predictor gives an uncertainty (SW-055);
    # None alerts on the nominal predicted trajectories only.
    conflict_probability_threshold: float | None = None
    mc_samples: int = 200

    # Alerts
    alert_confirm_cycles: int = 2
    alert_resolve_cycles: int = 3

    # Prediction
    predictor: str = "gbm"  # falls back to ctrv when no model is available
    model_dir: Path = Path("../models")

    # Storage
    database_url: SecretStr | None = None
    raw_data_dir: Path = Path("data/raw")

    # API
    cors_origins: list[str] = ["http://localhost:5173"]

    @model_validator(mode="after")
    def _check(self) -> Settings:
        if self.mtcd_horizon_s <= self.stca_horizon_s:
            raise ValueError("mtcd_horizon_s must be greater than stca_horizon_s")
        t = self.conflict_probability_threshold
        if t is not None and not 0.0 < t <= 1.0:
            raise ValueError("conflict_probability_threshold must be in ]0, 1]")
        if self.bbox.lamin >= self.bbox.lamax or self.bbox.lomin >= self.bbox.lomax:
            raise ValueError("invalid bounding box")
        return self

    @property
    def has_opensky_credentials(self) -> bool:
        return bool(self.opensky_client_id and self.opensky_client_secret)


@lru_cache
def get_settings() -> Settings:
    return Settings()
