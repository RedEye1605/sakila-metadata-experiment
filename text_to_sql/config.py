"""Experiment settings loaded from ``configs/experiment.toml``.

Secrets are never stored in the configuration; they are read from ``secrets/`` or
environment variables only when a component needs them.
"""

from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path
from typing import Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator, model_validator

CONDITIONS = ("S0", "S1", "S2", "S3")


class ConfigurationError(ValueError):
    """A configuration problem that is safe to display."""


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


def service_url(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("must be an HTTP service URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("service URLs must not contain credentials, query, or fragment")
    return value.rstrip("/")


class PathSettings(StrictModel):
    questions: str = "data/questions.jsonl"
    reference_sql: str = "data/reference_sql.jsonl"
    data_variations: str = "data/data_variations.json"
    metadata: str = "data/metadata"
    prompt_template: str = "prompts/generation.txt"
    outputs: str = "outputs"


class DatabaseSettings(StrictModel):
    host: str = "127.0.0.1"
    port: int = Field(default=13306, ge=1, le=65535)
    database: str = "sakila"
    username: str = "experiment_reader"
    password_env: str = "SAKILA_READER_PASSWORD"
    password_file: str = "secrets/reader_password.txt"
    container_name: str = "sakila-research-mysql"
    connect_timeout_s: int = Field(default=5, ge=1, le=60)
    read_timeout_s: int = Field(default=15, ge=1)
    query_timeout_ms: int = Field(default=10000, ge=1)
    max_rows: int = Field(default=100000, ge=1)
    max_result_bytes: int = Field(default=67108864, ge=1)
    sql_mode: str = "ONLY_FULL_GROUP_BY,STRICT_TRANS_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION"
    time_zone: str = "+00:00"
    time_names_locale: str = "en_US"

    @field_validator("database", "username")
    @classmethod
    def simple_identifier(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
            raise ValueError("must be a simple SQL identifier")
        return value

    @field_validator("username")
    @classmethod
    def reader_account(cls, value: str) -> str:
        if value.lower() in {"root", "admin", "mysql", "datahub"}:
            raise ValueError("a dedicated read-only account is required")
        return value

    @model_validator(mode="after")
    def timeouts(self) -> Self:
        if self.read_timeout_s * 1000 <= self.query_timeout_ms:
            raise ValueError("client read timeout must exceed the server query timeout")
        if self.time_zone != "+00:00":
            raise ValueError("database sessions must use UTC")
        return self


class DataHubSettings(StrictModel):
    gms_url: str = "http://127.0.0.1:18080"
    ui_url: str = "http://127.0.0.1:19002"
    token_file: str = "secrets/datahub_token.txt"
    platform_instance: str = "sakila-research"
    field_description_length_limit: int = Field(default=16384, ge=121)
    description_length_limit: int = Field(default=65536, ge=121)

    _urls = field_validator("gms_url", "ui_url")(service_url)


class InferenceSettings(StrictModel):
    base_url: str = "http://127.0.0.1:18083"
    model_id: str = "sakila-qwen35-9b-q4km"
    context_tokens: int = Field(default=16384, ge=1024)
    max_output_tokens: int = Field(default=4096, ge=1)
    safety_margin_tokens: int = Field(default=256, ge=1)
    temperature: float = Field(default=0.6, gt=0, le=2, allow_inf_nan=False)
    top_p: float = Field(default=0.95, gt=0, le=1, allow_inf_nan=False)
    top_k: int = Field(default=20, ge=0)
    timeout_s: int = Field(default=1200, ge=1)

    _url = field_validator("base_url")(service_url)

    @model_validator(mode="after")
    def context_budget(self) -> Self:
        if self.max_output_tokens + self.safety_margin_tokens >= self.context_tokens:
            raise ValueError("the context must leave room for the prompt")
        return self


class ModelSettings(StrictModel):
    file: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_repository: str
    source_revision: str
    quantization: str


class ExperimentSettings(StrictModel):
    conditions: tuple[str, ...] = CONDITIONS
    repetitions: int = Field(default=5, ge=1)
    order_seed: int = Field(ge=0)
    inference_seed_base: int = Field(ge=0)
    analysis_seed: int = Field(ge=0)
    permutations: int = Field(default=100000, ge=1)
    bootstrap_resamples: int = Field(default=10000, ge=2)

    @model_validator(mode="after")
    def condition_order(self) -> Self:
        if self.conditions != CONDITIONS:
            raise ValueError("conditions must be S0, S1, S2, S3 in this order")
        return self


class Settings(StrictModel):
    root: Path = Path(".")
    paths: PathSettings = Field(default_factory=PathSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    datahub: DataHubSettings = Field(default_factory=DataHubSettings)
    inference: InferenceSettings = Field(default_factory=InferenceSettings)
    model: ModelSettings
    experiment: ExperimentSettings

    def path(self, relative: str | Path) -> Path:
        return (self.root / relative).resolve()

    @property
    def outputs(self) -> Path:
        return self.path(self.paths.outputs)

    def database_password(self) -> SecretStr:
        value = os.environ.get(self.database.password_env)
        if not value:
            try:
                value = self.path(self.database.password_file).read_text(encoding="utf-8").strip()
            except OSError:
                value = None
        if not value:
            raise ConfigurationError("The database reader password is missing; run `text-to-sql database setup` first")
        return SecretStr(value)


def load_settings(path: str | Path) -> Settings:
    source = Path(path).resolve()
    try:
        with source.open("rb") as handle:
            document = tomllib.load(handle)
    except OSError:
        raise ConfigurationError(f"Cannot read configuration file {source}") from None
    except tomllib.TOMLDecodeError:
        raise ConfigurationError("Configuration file is not valid TOML") from None
    try:
        settings = Settings.model_validate(document)
    except ValidationError as exc:
        issues = [f"{'.'.join(map(str, item['loc'])) or 'configuration'}: {item['type']}"
                  for item in exc.errors(include_input=False, include_context=False, include_url=False)]
        raise ConfigurationError("Invalid configuration: " + "; ".join(issues)) from None
    return settings.model_copy(update={"root": (source.parent / settings.root).resolve()})
