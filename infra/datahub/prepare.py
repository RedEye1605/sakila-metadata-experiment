"""Derive the local DataHub Compose file from the pinned upstream quickstart file.

Run with the metadata environment: environments/metadata/.venv/bin/python infra/datahub/prepare.py
It writes infra/datahub/compose.yaml and local secrets; it does not start DataHub.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
DATAHUB_RELEASE = "v1.8.0"  # DataHub release used in the thesis (upstream version, pinned by image digests)
SOURCE = f"https://raw.githubusercontent.com/datahub-project/datahub/{DATAHUB_RELEASE}/docker/quickstart/docker-compose.quickstart-profile.yml"


def main() -> int:
    upstream = ROOT / "infra/datahub/upstream"
    upstream.mkdir(parents=True, exist_ok=True)
    source_path = upstream / "quickstart.yaml"
    if source_path.exists():
        content = source_path.read_bytes()
    else:
        with urllib.request.urlopen(SOURCE, timeout=30) as response:
            content = response.read()
        source_path.write_bytes(content)
    document = yaml.safe_load(content)
    document["name"] = "sakila-metadata"
    document["services"].pop("datahub-actions-quickstart", None)
    limits = {"datahub-gms-quickstart": "2g", "frontend-quickstart": "1g", "kafka-broker": "1g", "mysql": "512m", "opensearch": "2g", "system-update-quickstart": "1536m"}
    for name, service in document["services"].items():
        service.pop("ports", None)
        if name == "datahub-gms-quickstart":
            service["ports"] = ["127.0.0.1:18080:8080"]
        elif name == "frontend-quickstart":
            service["ports"] = ["127.0.0.1:19002:9002"]
        # Do not mount ~/.aws or any pre-existing host plugin directories.
        if "volumes" in service:
            service["volumes"] = [mount for mount in service["volumes"] if mount.get("type") != "bind"]
        service["mem_limit"] = limits[name]
        if "restart" in service:
            service["restart"] = "no"  # services are started explicitly, never restarted automatically
        environment = service.get("environment", {})
        if "UI_INGESTION_DEFAULT_CLI_VERSION" in environment:
            environment["UI_INGESTION_DEFAULT_CLI_VERSION"] = "1.7.0.17"
        if "DATAHUB_SYSTEM_CLIENT_SECRET" in environment:
            environment["DATAHUB_SYSTEM_CLIENT_SECRET"] = "${DATAHUB_SYSTEM_CLIENT_SECRET:?required}"
        if name in {"datahub-gms-quickstart", "frontend-quickstart", "system-update-quickstart"}:
            environment["METADATA_SERVICE_AUTH_ENABLED"] = "true"
        if name == "frontend-quickstart":
            environment["DATAHUB_SECRET"] = "${DATAHUB_FRONTEND_SECRET:?required}"
        if name == "mysql":
            service["command"] = ["--innodb-buffer-pool-size=128M", "--performance-schema=OFF"]
    for name, volume in document.get("volumes", {}).items():
        volume["name"] = "sakila-metadata-" + name
    for name, network in document.get("networks", {}).items():
        network["name"] = "sakila-metadata-" + name
    image_lock_path = ROOT / "infra/datahub/image-lock.json"
    if image_lock_path.is_file():
        lock = json.loads(image_lock_path.read_bytes())
        if lock["release"] != DATAHUB_RELEASE or set(lock["services"]) != set(document["services"]):
            raise ValueError("Image lock differs from the pinned deployment topology")
        for name, service in document["services"].items():
            if lock["services"][name]["original_reference"] != service["image"]:
                raise ValueError("Upstream image reference differs from the verified lock")
            service["image"] = lock["services"][name]["locked_reference"]
    derived = ROOT / "infra/datahub/compose.yaml"
    derived.write_text(yaml.safe_dump(document, sort_keys=False))
    secret_path = ROOT / "secrets/datahub.env"
    if not secret_path.exists():
        secret_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        values = {"DATAHUB_VERSION": DATAHUB_RELEASE, "DATAHUB_SYSTEM_CLIENT_SECRET": secrets.token_hex(32), "DATAHUB_TOKEN_SERVICE_SIGNING_KEY": secrets.token_hex(32), "DATAHUB_TOKEN_SERVICE_SALT": secrets.token_hex(32), "DATAHUB_FRONTEND_SECRET": secrets.token_hex(32)}
        fd = os.open(secret_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as handle:
            for key, value in values.items():
                handle.write(f"{key}={value}\n")
    result = subprocess.run(["docker", "compose", "--env-file", str(secret_path), "-f", str(derived), "--profile", "quickstart", "config", "--quiet"], capture_output=True)
    if result.returncode:
        print("Derived DataHub Compose configuration failed validation; no services started")
        return 1
    print(json.dumps({"status": "compose_file_ready", "release": DATAHUB_RELEASE, "source_sha256": hashlib.sha256(content).hexdigest()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

