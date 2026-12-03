"""Checks of the local model file and the running llama.cpp server."""

from __future__ import annotations

import httpx

from ..config import Settings
from ..files import file_sha256, sha256_bytes
from .llama import LLMServiceError


def verify_model_file(config: Settings) -> dict:
    """Confirm the GGUF weights are exactly the file named in the configuration."""
    path = config.path(config.model.file)
    if not path.is_file():
        raise LLMServiceError(f"model_file_missing: {path}")
    digest = file_sha256(path)
    if digest != config.model.sha256:
        raise LLMServiceError("model_file_sha256_mismatch")
    return {"file": config.model.file, "sha256": digest, "size_bytes": path.stat().st_size,
            "source_repository": config.model.source_repository, "source_revision": config.model.source_revision,
            "quantization": config.model.quantization}


def describe_server(config: Settings) -> dict:
    """Read the running server's properties and check them against the configuration."""
    settings = config.inference
    try:
        with httpx.Client(timeout=10, trust_env=False) as client:
            response = client.get(settings.base_url + "/props")
            response.raise_for_status()
            props = response.json()
    except (httpx.HTTPError, ValueError):
        raise LLMServiceError("model_server_unreachable") from None
    context = props.get("default_generation_settings", {}).get("n_ctx")
    if props.get("model_alias") != settings.model_id:
        raise LLMServiceError("model_server_alias_differs_from_configuration")
    if props.get("total_slots") != 1:
        raise LLMServiceError("model_server_must_use_one_slot")
    if context != settings.context_tokens:
        raise LLMServiceError("model_server_context_differs_from_configuration")
    return {"model_alias": props.get("model_alias"), "build_info": props.get("build_info"),
            "model_ftype": props.get("model_ftype"), "context_tokens": context, "total_slots": props.get("total_slots"),
            "chat_template_sha256": sha256_bytes(props.get("chat_template", "").encode())}
