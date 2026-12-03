"""Orchestrate metadata preparation: DataHub catalog -> MCP exports -> snapshots S0-S3.

1. ``prepare_technical``: the DataHub MySQL connector reads Sakila's technical metadata, which
   is compared with the installed schema, corrected if a type name was reflected imprecisely,
   and ingested into DataHub. This is the baseline an LLM would get from the database alone.
2. ``prepare_snapshots``: for each condition the business metadata from ``data/metadata`` is
   written to DataHub, read back twice through MCP, and stored as a snapshot.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from ..config import CONDITIONS, Settings
from ..files import canonical_json, write_once
from .rubric import (RubricError, condition_descriptions, condition_terms, load_business_metadata,
                     validate_business_metadata)
from .snapshots import build_snapshot, validate_snapshot_set
from .technical import audit_connector, reconcile_native_types


def _metadata_python(config: Settings) -> Path:
    # Not resolved: the venv's python is a symlink, and following it would leave the venv.
    path = config.root / "environments/metadata/.venv/bin/python"
    if not path.exists():
        raise FileNotFoundError("Create the metadata environment first: uv sync --project environments/metadata")
    return path


def _run_metadata_tool(config: Settings, module: str, *arguments: str) -> None:
    environment = dict(os.environ, PYTHONPATH=str(config.root), DATAHUB_TELEMETRY_ENABLED="false")
    subprocess.run([str(_metadata_python(config)), "-m", module, *arguments], cwd=config.root, env=environment, check=True)


def _baseline(config: Settings) -> dict:
    return json.loads((config.outputs / "database" / "baseline.json").read_bytes())


def prepare_technical(config: Settings) -> dict:
    folder = config.outputs / "metadata"
    request = folder / "connector-request.json"
    connector_output = folder / "connector.json"
    if not connector_output.exists():
        write_once(request, canonical_json({"host_port": f"{config.database.host}:{config.database.port}",
                                            "password_file": str(config.path("secrets/metadata_password.txt")),
                                            "platform_instance": config.datahub.platform_instance}))
        _run_metadata_tool(config, "text_to_sql.metadata.catalog", "connector", "--input", str(request), "--output", str(connector_output))
    events = json.loads(connector_output.read_text())
    baseline = _baseline(config)
    audit = audit_connector(events, baseline)
    corrected, receipt = (events, {"changes": [], "validation": audit}) if audit["status"] == "passed" else reconcile_native_types(events, baseline)
    write_once(folder / "technical-metadata.json", canonical_json(corrected))
    write_once(folder / "technical-metadata-corrections.json", canonical_json(receipt))
    ingest_request = folder / "ingest-request.json"
    write_once(ingest_request, canonical_json({"technical_metadata_file": str(folder / "technical-metadata.json"),
                                               "gms_url": config.datahub.gms_url,
                                               "token_file": str(config.path(config.datahub.token_file))}))
    _run_metadata_tool(config, "text_to_sql.metadata.catalog", "ingest", "--input", str(ingest_request),
                       "--output", str(folder / "ingest-result.json"))
    return {"tables": audit["base_tables"], "columns": audit["columns"], "type_corrections": len(receipt["changes"])}


def _dataset_urns(config: Settings) -> list[str]:
    from .catalog import _registry
    return _registry(json.loads((config.outputs / "metadata" / "technical-metadata.json").read_text()))


def prepare_snapshots(config: Settings, *, conditions: tuple[str, ...] = CONDITIONS) -> dict:
    baseline = _baseline(config)
    metadata = load_business_metadata(config.path(config.paths.metadata))
    problems = validate_business_metadata(metadata, baseline["technical_schema"])
    if problems:
        raise RubricError("Business metadata does not follow the rubric:\n- " + "\n- ".join(problems))
    folder = config.outputs / "metadata"
    columns = {table["name"]: [column["name"] for column in table["columns"]] for table in baseline["technical_schema"]["tables"]}
    urns = _dataset_urns(config)
    for condition in conditions:
        if (folder / "snapshots" / condition / "manifest.json").exists():
            continue
        descriptions, terms = condition_descriptions(metadata, condition), condition_terms(metadata, condition)
        write_request = folder / "catalog" / f"{condition}-request.json"
        write_once(write_request, canonical_json({
            "technical_metadata_file": str(folder / "technical-metadata.json"), "gms_url": config.datahub.gms_url,
            "token_file": str(config.path(config.datahub.token_file)),
            "content": {"condition": condition, "descriptions": descriptions, "terms": terms, "columns": columns}}))
        _run_metadata_tool(config, "text_to_sql.metadata.catalog", "write", "--input", str(write_request),
                           "--output", str(folder / "catalog" / f"{condition}-result.json"))
        export_request = folder / "exports" / f"{condition}-request.json"
        write_once(export_request, canonical_json({
            "condition": condition, "dataset_urns": urns, "term_urns": [term["urn"] for term in terms],
            "gms_url": config.datahub.gms_url, "token_file": str(config.path(config.datahub.token_file)),
            "server_executable": str(config.root / "environments/metadata/.venv/bin/mcp-server-datahub"),
            "field_description_length_limit": config.datahub.field_description_length_limit,
            "description_length_limit": config.datahub.description_length_limit}))
        exports = [folder / "exports" / f"{condition}-{label}" for label in ("first", "second")]
        for directory in exports:
            if not (directory / "export.json").exists():
                _run_metadata_tool(config, "text_to_sql.metadata.mcp_export", "--input", str(export_request), "--output", str(directory))
        build_snapshot(exports[0], exports[1], baseline, descriptions, terms, folder / "snapshots")
    return validate_snapshot_set(folder / "snapshots") if set(conditions) == set(CONDITIONS) else {"conditions": list(conditions)}
