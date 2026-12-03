"""Write metadata into DataHub (runs in the metadata environment, ``environments/metadata``).

Two operations, both driven by ``text-to-sql metadata ...`` in the main environment:

* ``connector``: read technical metadata of Sakila with the DataHub MySQL connector into a file.
* ``ingest``: load the checked technical metadata file into DataHub.
* ``write``: set the business metadata of one condition (descriptions and glossary terms)
  from a JSON file rendered by ``text_to_sql.metadata.rubric``.

The DataHub SDK pins an older SQLGlot than the SQL policy uses, so these functions run in a
separate virtual environment and only exchange JSON files with the main pipeline.

Usage: python -m text_to_sql.metadata.catalog {connector|ingest|write} --input FILE --output FILE
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

os.environ["DATAHUB_TELEMETRY_ENABLED"] = "false"


def _registry(events: list[dict]) -> list[str]:
    urns = set()
    for event in events:
        for snapshot in event.get("proposedSnapshot", {}).values():
            if any(any(kind.endswith(".SchemaMetadata") for kind in aspect) for aspect in snapshot.get("aspects", [])):
                urns.add(snapshot["urn"])
        if event.get("aspectName") == "schemaMetadata":
            urns.add(event["entityUrn"])
    if not urns:
        raise ValueError("The technical metadata file contains no tables")
    return sorted(urns)


def run_connector(request: dict, output: Path) -> dict:
    from datahub.ingestion.run.pipeline import Pipeline

    if output.exists():
        raise FileExistsError("Connector output already exists")
    output.parent.mkdir(parents=True, exist_ok=True)
    password = Path(request["password_file"]).read_text().strip()
    configuration = {
        "source": {"type": "mysql", "config": {
            "host_port": request["host_port"], "database": "sakila", "username": "metadata_reader", "password": password,
            "platform_instance": request["platform_instance"], "env": "DEV",
            "include_tables": True, "include_views": False, "include_stored_procedures": False,
            "include_usage_statistics": False, "include_view_lineage": False, "include_view_column_lineage": False,
            "profiling": {"enabled": False}}},
        "sink": {"type": "file", "config": {"filename": str(output)}},
    }
    logging.getLogger().setLevel(logging.ERROR)
    try:
        pipeline = Pipeline.create(configuration)
        pipeline.run()
        pipeline.raise_from_status()
    except Exception as error:
        raise RuntimeError(type(error).__name__ + ": " + str(error).replace(password, "[REDACTED]")[:1500]) from None
    return {"status": "connector_complete", "output": str(output)}


def ingest(request: dict) -> dict:
    from datahub.ingestion.run.pipeline import Pipeline

    token = Path(request["token_file"]).read_text().strip()
    configuration = {"source": {"type": "file", "config": {"path": request["technical_metadata_file"]}},
                     "sink": {"type": "datahub-rest", "config": {"server": request["gms_url"], "token": token}}}
    try:
        pipeline = Pipeline.create(configuration)
        pipeline.run()
        pipeline.raise_from_status()
    except Exception as error:
        raise RuntimeError(type(error).__name__ + ": " + str(error).replace(token, "[REDACTED]")[:1500]) from None
    return {"status": "technical_metadata_ingested", "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "input_sha256": hashlib.sha256(Path(request["technical_metadata_file"]).read_bytes()).hexdigest()}


def write_condition(request: dict) -> dict:
    """Replace the business metadata of every Sakila table with the given condition."""
    from datahub.emitter.mcp import MetadataChangeProposalWrapper
    from datahub.emitter.rest_emitter import DatahubRestEmitter
    from datahub.metadata.schema_classes import (AuditStampClass, EditableDatasetPropertiesClass, EditableSchemaFieldInfoClass,
                                                 EditableSchemaMetadataClass, GlossaryTermAssociationClass, GlossaryTermInfoClass,
                                                 GlossaryTermsClass)

    events = json.loads(Path(request["technical_metadata_file"]).read_text())
    by_table = {urn.split(",")[-2].split(".")[-1]: urn for urn in _registry(events)}
    content = request["content"]
    audit = AuditStampClass(time=int(time.time() * 1000), actor="urn:li:corpuser:datahub")
    token = Path(request["token_file"]).read_text().strip()
    emitter = DatahubRestEmitter(gms_server=request["gms_url"], token=token)
    written = []

    def emit(urn, aspect):
        emitter.emit_mcp(MetadataChangeProposalWrapper(entityUrn=urn, aspect=aspect), async_flag=False)
        written.append({"urn": urn, "aspect": aspect.get_aspect_name()})

    associations: dict[str, list] = {}
    for term in content["terms"]:
        emit(term["urn"], GlossaryTermInfoClass(definition=term["definition"], termSource="INTERNAL", name=term["name"],
                                                sourceUrl=term["source_url"][0]))
        for target in term["applies_to"]:
            associations.setdefault(target, []).append(GlossaryTermAssociationClass(urn=term["urn"], actor="urn:li:corpuser:datahub"))
    descriptions = {item["target"]: item["description"] for item in content["descriptions"]}
    for table in sorted(by_table):
        urn = by_table[table]
        emit(urn, EditableDatasetPropertiesClass(description=descriptions.get(table)))
        emit(urn, GlossaryTermsClass(terms=associations.get(table, []), auditStamp=audit))
        fields = [EditableSchemaFieldInfoClass(fieldPath=column, description=descriptions.get(f"{table}.{column}"),
                                               glossaryTerms=GlossaryTermsClass(terms=associations.get(f"{table}.{column}", []), auditStamp=audit))
                  for column in content["columns"][table]]
        emit(urn, EditableSchemaMetadataClass(editableSchemaFieldInfo=fields))
    return {"condition": content["condition"], "written_at_utc": datetime.now(timezone.utc).isoformat(),
            "descriptions": len(descriptions), "business_terms": len(content["terms"]), "writes": written}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("connector", "ingest", "write"))
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    request = json.loads(args.input.read_text())
    if args.operation == "connector":
        result = run_connector(request, args.output)
    elif args.operation == "ingest":
        result = ingest(request)
    else:
        result = write_condition(request)
    if args.operation != "connector":
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    print(json.dumps({key: value for key, value in result.items() if key != "writes"}))


if __name__ == "__main__":
    main()
