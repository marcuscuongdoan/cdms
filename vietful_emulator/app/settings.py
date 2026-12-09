"""Emulator settings from environment variables."""
import os
from dataclasses import dataclass


def _f(name: str, default: float) -> float:
    return float(os.getenv(name, default))


def _i(name: str, default: int) -> int:
    return int(os.getenv(name, default))


@dataclass
class Settings:
    seed_products: int = _i("VIETFUL_SEED_PRODUCTS", 1000)
    faker_seed: int = _i("VIETFUL_FAKER_SEED", 42)
    state_file: str = os.getenv("VIETFUL_STATE_FILE", "")  # e.g. /data/vietful_state.json
    # auth
    client_id: str = os.getenv("VIETFUL_CLIENT_ID", "cdms")
    client_secret: str = os.getenv("VIETFUL_CLIENT_SECRET", "dev-secret")
    access_ttl: int = _i("VIETFUL_ACCESS_TTL", 300)       # seconds
    refresh_ttl: int = _i("VIETFUL_REFRESH_TTL", 3600)
    auth_required: bool = os.getenv("VIETFUL_AUTH_REQUIRED", "true").lower() == "true"
    # mutator
    mutate_interval: float = _f("VIETFUL_MUTATE_INTERVAL", 5)  # seconds, 0 = off
    mutate_creates: int = _i("VIETFUL_MUTATE_CREATES", 3)
    mutate_updates: int = _i("VIETFUL_MUTATE_UPDATES", 5)
    # faults
    error_rate: float = _f("VIETFUL_ERROR_RATE", 0.0)
    latency_ms: int = _i("VIETFUL_LATENCY_MS", 0)
    # webhooks
    webhook_max_attempts: int = _i("VIETFUL_WEBHOOK_MAX_ATTEMPTS", 8)
    webhook_dup_rate: float = _f("VIETFUL_WEBHOOK_DUP_RATE", 0.0)  # resend already-delivered events


settings = Settings()
