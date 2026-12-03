import json

import httpx
import pytest

from text_to_sql.config import InferenceSettings
from text_to_sql.files import canonical_json, sha256_bytes
from text_to_sql.generation import LlamaClient, LLMServiceError
from text_to_sql.prompt import PromptError, build_prompt

PAYLOAD = {"technical_schema": {"database": "sakila", "tables": []}, "descriptions": [], "business_context": []}


def prompt(tmp_path):
    template = tmp_path / "generation.txt"
    template.write_text("Return SQL only.")
    return build_prompt("Berapa banyak film dalam katalog?", PAYLOAD, sha256_bytes(canonical_json(PAYLOAD)), template)


def test_prompt_has_system_instruction_then_metadata_and_question(tmp_path):
    built = prompt(tmp_path)
    system, user = built.chat_messages()
    assert system == {"role": "system", "content": "Return SQL only."}
    assert user["content"].startswith("METADATA CONTEXT\n{")
    assert "\nUSER QUESTION\nBerapa banyak film dalam katalog?\n\nOUTPUT RULES\n" in user["content"]


def test_prompt_rejects_extra_sections_and_changed_snapshot(tmp_path):
    template = tmp_path / "generation.txt"
    template.write_text("x")
    with pytest.raises(PromptError):
        build_prompt("Berapa banyak film?", {**PAYLOAD, "answers": []}, "0" * 64, template)
    with pytest.raises(PromptError):
        build_prompt("Berapa banyak film?", PAYLOAD, "0" * 64, template)


def server(requests):
    def handle(request):
        body = json.loads(request.content)
        requests.append((request.url.path, body))
        if request.url.path == "/apply-template":
            return httpx.Response(200, json={"prompt": "rendered"})
        if request.url.path == "/tokenize":
            return httpx.Response(200, json={"tokens": [1, 2, 3]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "SELECT 1"}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 3, "completion_tokens": 2}})
    return httpx.Client(transport=httpx.MockTransport(handle))


def test_one_generation_request_with_fixed_sampling(tmp_path):
    requests = []
    settings = InferenceSettings()
    with LlamaClient(settings, client=server(requests)) as client:
        checked = client.count_tokens(prompt(tmp_path))
        response = client.generate(checked, 123)
    assert [path for path, _ in requests] == ["/apply-template", "/tokenize", "/v1/chat/completions"]
    body = requests[-1][1]
    assert body["seed"] == 123 and body["temperature"] == settings.temperature and body["cache_prompt"] is False
    assert response.text == "SELECT 1" and response.input_tokens == 3 and response.response_valid


def test_prompt_that_does_not_fit_is_never_generated(tmp_path):
    requests = []
    settings = InferenceSettings(context_tokens=4096, max_output_tokens=4093, safety_margin_tokens=1)
    with LlamaClient(settings, client=server(requests)) as client, pytest.raises(LLMServiceError):
        client.count_tokens(prompt(tmp_path))
    assert "/v1/chat/completions" not in [path for path, _ in requests]
