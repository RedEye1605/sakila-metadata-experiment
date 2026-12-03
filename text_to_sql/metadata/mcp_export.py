"""Read the catalog through the DataHub MCP server (runs in the metadata environment).

Only the read tools ``get_entities`` and ``list_schema_fields`` are called; mutation tools are
disabled. Every request and raw response is stored with its hash so the snapshot builder can
prove that the model context came from MCP and nothing else.

Usage: python -m text_to_sql.metadata.mcp_export --input REQUEST.json --output EXPORT_DIRECTORY
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.metadata
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from ..files import canonical_json, sha256_bytes, write_once

READ_TOOLS = {"get_entities", "list_schema_fields"}


def _unpack(result: dict):
    if result.get("isError"):
        raise RuntimeError("MCP tool returned an error")
    structured = result.get("structuredContent")
    if structured is not None:
        return structured["result"] if isinstance(structured, dict) and set(structured) == {"result"} else structured
    texts = [entry["text"] for entry in result.get("content", []) if entry.get("type") == "text"]
    if len(texts) != 1:
        raise RuntimeError("Expected one complete JSON text or structured response")
    return json.loads(texts[0])


async def export_metadata(request: dict, destination: Path, *, page_size: int = 100) -> dict:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    if (destination / "export.json").exists():
        raise FileExistsError("This export directory is already complete")
    datasets, terms = request["dataset_urns"], request["term_urns"]
    token = Path(request["token_file"]).read_text().strip()
    environment = dict(os.environ)
    environment.update({"DATAHUB_GMS_URL": request["gms_url"], "DATAHUB_GMS_TOKEN": token,
                        "TOOLS_IS_MUTATION_ENABLED": "false", "DATAHUB_MCP_DOCUMENT_TOOLS_DISABLED": "true",
                        "SAVE_DOCUMENT_TOOL_ENABLED": "false",
                        "FIELD_DESCRIPTION_LENGTH_LIMIT": str(request["field_description_length_limit"]),
                        "DESCRIPTION_LENGTH_LIMIT": str(request["description_length_limit"]),
                        "DATAHUB_TELEMETRY_ENABLED": "false"})
    destination.mkdir(parents=True, exist_ok=True)
    calls = []
    with (destination / "server-stderr.log").open("a") as error_log:
        async with asyncio.timeout(300):
            server = StdioServerParameters(command=request["server_executable"], env=environment)
            async with stdio_client(server, errlog=error_log) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    initialized = await session.initialize()
                    tools = await session.list_tools()
                    listing = {tool.name: tool.model_dump(mode="json") for tool in tools.tools}
                    if not READ_TOOLS <= listing.keys():
                        raise RuntimeError("The MCP server does not offer the required read tools")
                    inventory_digest = write_once(destination / "tools.json", canonical_json(listing))

                    async def call(name: str, arguments: dict, kind: str):
                        if name not in READ_TOOLS:
                            raise RuntimeError("Only read tools may be called")
                        relative = f"calls/{len(calls):03d}.json"
                        raw = (await session.call_tool(name, arguments)).model_dump(mode="json")
                        digest = write_once(destination / relative, canonical_json(raw))
                        calls.append({"kind": kind, "name": name, "arguments": arguments,
                                      "request_sha256": sha256_bytes(canonical_json({"name": name, "arguments": arguments})),
                                      "response_file": relative, "response_sha256": digest})
                        return _unpack(raw)

                    entities = await call("get_entities", {"urns": list(datasets)}, "datasets")
                    if not isinstance(entities, list) or {entity.get("urn") for entity in entities} != set(datasets):
                        raise RuntimeError("Entity response does not cover every Sakila table")
                    for urn in datasets:
                        offset, seen = 0, set()
                        while True:
                            page = await call("list_schema_fields", {"urn": urn, "limit": page_size, "offset": offset}, "schema_fields")
                            if not isinstance(page, dict) or page.get("urn") != urn or not isinstance(page.get("fields"), list):
                                raise RuntimeError("Unexpected schema page format")
                            returned, remaining = page.get("returned"), page.get("remainingCount")
                            if type(returned) is not int or type(remaining) is not int or returned != len(page["fields"]) or page.get("offset") != offset:
                                raise RuntimeError("Inconsistent pagination counters")
                            names = [field["fieldPath"] for field in page["fields"]]
                            if seen.intersection(names) or len(set(names)) != len(names):
                                raise RuntimeError("Duplicate schema fields across pages")
                            seen.update(names)
                            if not remaining:
                                if len(seen) != page.get("totalFields"):
                                    raise RuntimeError("Schema field count is incomplete")
                                break
                            if returned < 1:
                                raise RuntimeError("Pagination made no progress")
                            offset += returned
                    if terms:
                        await call("get_entities", {"urns": list(terms)}, "business_terms")
    bundle = {"condition": request["condition"], "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
              "transport": "stdio", "gms_url": request["gms_url"], "server_info": initialized.serverInfo.model_dump(mode="json"),
              "protocol_version": initialized.protocolVersion,
              "package_versions": {name: importlib.metadata.version(name) for name in ("mcp", "mcp-server-datahub", "fastmcp", "acryl-datahub")},
              "tool_inventory_sha256": inventory_digest, "dataset_urns": list(datasets), "term_urns": list(terms), "calls": calls}
    write_once(destination / "export.json", canonical_json(bundle))
    return bundle


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    bundle = asyncio.run(export_metadata(json.loads(args.input.read_text()), args.output.resolve()))
    print(json.dumps({"condition": bundle["condition"], "tables": len(bundle["dataset_urns"]), "tool_calls": len(bundle["calls"])}))


if __name__ == "__main__":
    main()
