"""Load config.yaml (path from CDMS_CONFIG env var)."""
import os
from functools import lru_cache

import yaml
from pydantic import BaseModel


class DatabaseCfg(BaseModel):
    dsn: str
    pool_min: int = 2
    pool_max: int = 20


class VietfulAuthCfg(BaseModel):
    token_url: str
    client_id: str
    client_secret: str


class VietfulCfg(BaseModel):
    base_url: str
    auth: VietfulAuthCfg
    timeout_seconds: float = 10
    page_size: int = 100


class PollingCfg(BaseModel):
    enabled: bool = True
    interval_seconds: int = 30


class WebhookCfg(BaseModel):
    enabled: bool = True
    max_batch_size: int = 500
    register_with_vietful: bool = False
    callback_url: str = ""


class ExcelUploadCfg(BaseModel):
    enabled: bool = True
    storage_dir: str = "/data/uploads"
    chunk_size: int = 500
    max_file_mb: int = 50
    resume_interval_seconds: int = 30


class RetryCfg(BaseModel):
    max_attempts: int = 5
    initial_backoff_seconds: float = 0.5
    max_backoff_seconds: float = 30


class Settings(BaseModel):
    database: DatabaseCfg
    vietful: VietfulCfg
    polling: PollingCfg = PollingCfg()
    webhook: WebhookCfg = WebhookCfg()
    excel_upload: ExcelUploadCfg = ExcelUploadCfg()
    retry: RetryCfg = RetryCfg()


@lru_cache
def get_settings() -> Settings:
    path = os.getenv("CDMS_CONFIG", "config.yaml")
    with open(path, encoding="utf-8") as f:
        return Settings.model_validate(yaml.safe_load(f))
