"""Metadata snapshots: what the model sees in each condition, built only from MCP responses.

For each condition the catalog is exported twice through the DataHub MCP server. Both exports
must normalize to identical content, the technical part must equal the installed schema, and
the descriptions and business terms must equal the researcher's metadata for that condition.
The result is stored as ``<condition>/payload.json`` with a ``manifest.json`` beside it, so
the prompt content cannot change during the experiment.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..config import CONDITIONS
from ..files import canonical_json, sha256_bytes, write_once
from .technical import type_signature

SECTIONS = {"technical_schema", "descriptions", "business_context"}


class SnapshotError(RuntimeError):
    pass


def unpack_tool_result(result: dict):
    if result.get("isError"):
        raise SnapshotError("MCP tool returned an error")
    structured = result.get("structuredContent")
    if structured is not None:
        return structured["result"] if isinstance(structured, dict) and set(structured) == {"result"} else structured
    texts = [entry["text"] for entry in result.get("content", []) if entry.get("type") == "text"]
    if len(texts) != 1:
        raise SnapshotError("Expected one complete JSON text or structured response")
    try:
        return json.loads(texts[0])
    except ValueError:
        raise SnapshotError("MCP response is not complete JSON") from None


def expected_technical_schema(audit: dict) -> dict:
    tables = []
    for table in audit["technical_schema"]["tables"]:
        keys = [{"name": key["name"], "source_columns": key["source_columns"], "target_table": key["target_table"], "target_columns": key["target_columns"]} for key in table["foreign_keys"]]
        tables.append({"name": table["name"], "columns": [{"name": c["name"], "type": type_signature(c["data_type"]), "nullable": c["nullable"]} for c in sorted(table["columns"], key=lambda c: c["name"])], "primary_key": sorted(table["primary_key"]), "foreign_keys": sorted(keys, key=lambda key: key["name"])})
    return {"database": audit["technical_schema"]["database"], "tables": sorted(tables, key=lambda t: t["name"])}


def read_export(directory: Path) -> tuple[dict, dict, dict, dict]:
    bundle = json.loads((directory / "export.json").read_text())
    if bundle.get("transport") != "stdio":
        raise SnapshotError("Export did not use the MCP stdio transport")
    if sha256_bytes((directory / "tools.json").read_bytes()) != bundle["tool_inventory_sha256"]:
        raise SnapshotError("MCP tool inventory changed after export")
    datasets, fields, terms = {}, {}, {}
    base = directory.resolve()
    for receipt in bundle["calls"]:
        required_tool = {"datasets": "get_entities", "schema_fields": "list_schema_fields", "business_terms": "get_entities"}.get(receipt["kind"])
        if required_tool is None or receipt["name"] != required_tool:
            raise SnapshotError("Export used a tool outside get_entities/list_schema_fields")
        path = (directory / receipt["response_file"]).resolve()
        if not path.is_relative_to(base):
            raise SnapshotError("Response path escapes its export directory")
        content = path.read_bytes()
        if sha256_bytes(content) != receipt["response_sha256"]:
            raise SnapshotError("MCP response changed after export")
        if sha256_bytes(canonical_json({"name": receipt["name"], "arguments": receipt["arguments"]})) != receipt["request_sha256"]:
            raise SnapshotError("MCP request record changed after export")
        payload = unpack_tool_result(json.loads(content))
        if receipt["kind"] == "datasets":
            for entity in payload:
                if entity["urn"] in datasets:
                    raise SnapshotError("Duplicate dataset entity")
                datasets[entity["urn"]] = entity
        elif receipt["kind"] == "schema_fields":
            fields.setdefault(payload["urn"], []).extend(payload["fields"])
        else:
            for entity in payload:
                terms[entity["urn"]] = entity
    if set(datasets) != set(bundle["dataset_urns"]) or set(fields) != set(datasets):
        raise SnapshotError("MCP export does not cover every Sakila table")
    if set(terms) != set(bundle["term_urns"]):
        raise SnapshotError("MCP export does not cover the requested business terms")
    for columns in fields.values():
        names = [field["fieldPath"] for field in columns]
        if len(set(names)) != len(names):
            raise SnapshotError("Duplicate column across MCP pages")
    return bundle, datasets, fields, terms


def normalize_export(directory: Path, audit: dict, expected_descriptions: list[dict], expected_terms: list[dict]) -> dict:
    """Turn one MCP export into the snapshot payload and check it against the expected metadata."""
    bundle, datasets, fields, terms = read_export(directory)
    condition = bundle["condition"]
    urn_names = {urn: entity["schemaMetadata"]["name"].rsplit(".", 1)[-1] for urn, entity in datasets.items()}
    database_names = {entity["schemaMetadata"]["name"].rsplit(".", 1)[0] for entity in datasets.values()}
    if len(database_names) != 1:
        raise SnapshotError("Exported tables span more than one database")
    tables, descriptions = [], []
    assignments = {urn: set() for urn in terms}
    term_names = {}
    for urn, entity in terms.items():
        properties = entity.get("properties", {})
        name, definition = properties.get("name"), properties.get("description")
        if not isinstance(name, str) or not isinstance(definition, str) or name in term_names:
            raise SnapshotError("Business term name or definition is missing or ambiguous")
        term_names[name] = urn
    for urn, entity in sorted(datasets.items(), key=lambda pair: urn_names[pair[0]]):
        table = urn_names[urn]
        metadata = entity["schemaMetadata"]
        columns = []
        for field in sorted(fields[urn], key=lambda f: f["fieldPath"]):
            if type(field.get("nullable")) is not bool or not field.get("nativeDataType"):
                raise SnapshotError("Column technical metadata is incomplete")
            columns.append({"name": field["fieldPath"], "type": type_signature(field["nativeDataType"]), "nullable": field["nullable"]})
            if condition != "S0":
                description = field.get("editedDescription", field.get("description"))
                if not isinstance(description, str) or not description:
                    raise SnapshotError(f"Missing column description: {table}.{field['fieldPath']}")
                descriptions.append({"target": table + "." + field["fieldPath"], "description": description})
            for term_name in field.get("editedGlossaryTerms", []) + field.get("glossaryTerms", []):
                if term_name not in term_names:
                    raise SnapshotError("An unexpected business term is attached to a column")
                assignments[term_names[term_name]].add(table + "." + field["fieldPath"])
        keys = []
        for key in metadata.get("foreignKeys", []):
            target = key["foreignDataset"]["urn"]
            if target not in urn_names:
                raise SnapshotError("A foreign key points outside the Sakila tables")
            keys.append({"name": key["name"], "source_columns": [f["fieldPath"] for f in key["sourceFields"]], "target_table": urn_names[target], "target_columns": [f["fieldPath"] for f in key["foreignFields"]]})
        primary = sorted(field["fieldPath"] for field in fields[urn] if field.get("isPartOfKey", False))
        if metadata.get("primaryKeys") and sorted(metadata["primaryKeys"]) != primary:
            raise SnapshotError("Primary-key representations disagree")
        tables.append({"name": table, "columns": columns, "primary_key": primary, "foreign_keys": sorted(keys, key=lambda k: k["name"])})
        if condition != "S0":
            description = entity.get("editableProperties", {}).get("description") or entity.get("properties", {}).get("description")
            if not isinstance(description, str) or not description:
                raise SnapshotError(f"Missing table description: {table}")
            descriptions.append({"target": table, "description": description})
        for association in entity.get("glossaryTerms", {}).get("terms", []):
            term_urn = association["term"]["urn"]
            if term_urn not in assignments:
                raise SnapshotError("An unexpected business term is attached to a table")
            assignments[term_urn].add(table)
    technical = {"database": next(iter(database_names)), "tables": tables}
    if technical != expected_technical_schema(audit):
        raise SnapshotError("Technical metadata from MCP differs from the installed schema")
    descriptions.sort(key=lambda item: item["target"])
    if descriptions != expected_descriptions:
        actual = {d["target"]: d["description"] for d in descriptions}
        mismatches = [d["target"] for d in expected_descriptions if actual.get(d["target"]) != d["description"]]
        raise SnapshotError("Descriptions changed or were truncated through MCP: " + ", ".join(mismatches or ["coverage"]))
    business = []
    expected_by_urn = {term["urn"]: term for term in expected_terms}
    if terms.keys() != expected_by_urn.keys():
        raise SnapshotError("Business terms differ from the expected terms of this condition")
    for urn, entity in sorted(terms.items()):
        properties, expected = entity["properties"], expected_by_urn[urn]
        if properties["name"] != expected["name"] or properties["description"] != expected["definition"] or assignments[urn] != set(expected["applies_to"]):
            raise SnapshotError("A business term changed through MCP")
        business.append({"name": properties["name"], "definition": properties["description"], "applies_to": sorted(assignments[urn])})
    if not expected_terms and any(assignments.values()):
        raise SnapshotError("Business terms leaked into a condition without business rules")
    return {"technical_schema": technical, "descriptions": descriptions, "business_context": business}


def build_snapshot(first_export: Path, second_export: Path, audit: dict, expected_descriptions: list[dict],
                   expected_terms: list[dict], destination: Path) -> dict:
    first = normalize_export(first_export, audit, expected_descriptions, expected_terms)
    second = normalize_export(second_export, audit, expected_descriptions, expected_terms)
    if canonical_json(first) != canonical_json(second):
        raise SnapshotError("Two consecutive MCP exports differ; the catalog is not stable")
    condition = json.loads((first_export / "export.json").read_text())["condition"]
    if json.loads((second_export / "export.json").read_text())["condition"] != condition:
        raise SnapshotError("The two exports belong to different conditions")
    content = canonical_json(first)
    digest = sha256_bytes(content)
    write_once(destination / condition / "payload.json", content)
    manifest = {"condition": condition, "snapshot_sha256": digest,
                "technical_schema_sha256": sha256_bytes(canonical_json(first["technical_schema"])),
                "database_schema_sha256": audit["schema_sha256"],
                "description_count": len(first["descriptions"]), "business_term_count": len(first["business_context"]),
                "exports": [{"directory": path.name, "sha256": sha256_bytes((path / "export.json").read_bytes())} for path in (first_export, second_export)]}
    write_once(destination / condition / "manifest.json", canonical_json(manifest))
    return manifest


def load_snapshot(root: Path, condition: str) -> tuple[dict, str]:
    manifest = json.loads((root / condition / "manifest.json").read_bytes())
    content = (root / condition / "payload.json").read_bytes()
    if sha256_bytes(content) != manifest["snapshot_sha256"] or manifest["condition"] != condition:
        raise SnapshotError(f"Snapshot {condition} changed after it was built")
    payload = json.loads(content)
    if set(payload) != SECTIONS:
        raise SnapshotError("A snapshot may only contain technical_schema, descriptions, and business_context")
    return payload, manifest["snapshot_sha256"]


def validate_snapshot_set(root: Path) -> dict:
    """Check the four conditions differ only in the intended way."""
    payloads = {condition: load_snapshot(root, condition)[0] for condition in CONDITIONS}
    for condition, payload in payloads.items():
        targets = [d["target"] for d in payload["descriptions"]]
        scope = {table["name"] for table in payload["technical_schema"]["tables"]}
        scope.update(table["name"] + "." + column["name"] for table in payload["technical_schema"]["tables"] for column in table["columns"])
        if len(targets) != len(set(targets)) or (condition != "S0" and set(targets) != scope):
            raise SnapshotError(f"{condition}: descriptions are duplicated or do not cover every table and column")
    if any(payloads[c]["technical_schema"] != payloads["S0"]["technical_schema"] for c in CONDITIONS):
        raise SnapshotError("Technical metadata differs between conditions")
    if payloads["S0"]["descriptions"] or any(payloads[c]["business_context"] for c in ("S0", "S1", "S2")):
        raise SnapshotError("S0 has descriptions or S0-S2 have business terms")
    if payloads["S2"]["descriptions"] != payloads["S3"]["descriptions"]:
        raise SnapshotError("S3 must keep the S2 descriptions unchanged")
    if not payloads["S3"]["business_context"]:
        raise SnapshotError("S3 has no business terms")
    return {"snapshot_sha256": {c: load_snapshot(root, c)[1] for c in CONDITIONS},
            "technical_schema_sha256": sha256_bytes(canonical_json(payloads["S0"]["technical_schema"]))}
