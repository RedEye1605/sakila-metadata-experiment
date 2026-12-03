"""Run the experiment: one generation per trial, scored immediately, recorded in the ledger.

``check_run`` verifies everything without generating text: inputs, reference SQL results,
model file, server settings, and that all 120 question-condition prompts fit the context.
``run_experiment`` then executes the fixed trial plan. It can be resumed: stored responses
are reused and never regenerated, and a run stops at the first infrastructure problem.
"""

from __future__ import annotations

import json
import platform
import subprocess
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from ..config import Settings
from ..database.inspect import inspect_database, verify_fingerprint
from ..dataset import check_benchmark, load_questions, load_reference_sql
from ..evaluation import EvaluationError, compare_results, comparison_spec
from ..execution import execute_sql
from ..files import canonical_json, sha256_bytes, write_once
from ..generation import FIXED_REQUEST_PARAMETERS, GenerationResponse, LlamaClient, LLMServiceError, extract_sql
from ..generation.server import describe_server, verify_model_file
from ..metadata.snapshots import load_snapshot, validate_snapshot_set
from ..prompt import build_prompt
from .ledger import Ledger
from .schedule import build_schedule


class RunError(RuntimeError):
    pass


def source_commit(root: Path) -> dict:
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=root, text=True).strip())
    except (OSError, subprocess.CalledProcessError):
        return {"git_commit": None, "uncommitted_changes": None}
    return {"git_commit": commit, "uncommitted_changes": dirty}


def load_inputs(config: Settings) -> dict:
    questions = load_questions(config.path(config.paths.questions))
    references = load_reference_sql(config.path(config.paths.reference_sql))
    check_benchmark(questions, references)
    snapshots_root = config.outputs / "metadata" / "snapshots"
    snapshot_set = validate_snapshot_set(snapshots_root)
    snapshots = {condition: load_snapshot(snapshots_root, condition) for condition in config.experiment.conditions}
    template = config.path(config.paths.prompt_template)
    return {"questions": {q.question_id: q for q in questions}, "references": references, "snapshots": snapshots,
            "snapshot_set": snapshot_set, "template": template, "trials": build_schedule(questions, config.experiment)}


def run_record(config: Settings, inputs: dict, model: dict, server: dict, database: dict) -> dict:
    """Everything that defines the run. Resuming requires an identical record."""
    return {
        "inputs_sha256": {
            "questions": sha256_bytes(config.path(config.paths.questions).read_bytes()),
            "reference_sql": sha256_bytes(config.path(config.paths.reference_sql).read_bytes()),
            "prompt_template": sha256_bytes(inputs["template"].read_bytes()),
            "snapshots": inputs["snapshot_set"]["snapshot_sha256"],
        },
        "trial_plan_sha256": sha256_bytes(canonical_json([asdict(t) for t in inputs["trials"]])),
        "trial_count": len(inputs["trials"]),
        "experiment": config.experiment.model_dump(mode="json"),
        "inference": config.inference.model_dump(mode="json"),
        "fixed_request_parameters": FIXED_REQUEST_PARAMETERS,
        "model": model, "model_server": server,
        "database": {key: database[key] for key in ("schema_sha256", "ddl_sha256", "data_sha256")},
        "mysql_version": database["server"]["version"],
        "python_version": platform.python_version(),
    }


def _reference_results(config: Settings, directory: Path, references: dict, tables: frozenset[str]) -> dict:
    """Execute every reference SQL once; its result is what model answers are compared with."""
    executions = {}
    for question_id, reference in references.items():
        execution = execute_sql(config, reference.sql, tables)
        if execution.status != "success":
            raise RunError(f"Reference SQL failed: {question_id}")
        if compare_results(execution.result, execution.result, comparison_spec(reference)).execution_accuracy != 1:
            raise RunError(f"Reference result does not satisfy its own comparison rules: {question_id}")
        write_once(directory / "reference-results" / f"{question_id}.json", canonical_json(execution.result.encoded()))
        executions[question_id] = execution
    return executions


def check_run(config: Settings, directory: Path) -> dict:
    """Verify the run can start; no text is generated."""
    inputs = load_inputs(config)
    baseline = json.loads((config.outputs / "database" / "baseline.json").read_bytes())
    database = inspect_database(config)
    verify_fingerprint(database, baseline)
    model, server = verify_model_file(config), describe_server(config)
    tables = frozenset(t["name"] for t in baseline["technical_schema"]["tables"])
    _reference_results(config, directory, inputs["references"], tables)
    budgets = {}
    with LlamaClient(config.inference) as client:
        for question_id, question in sorted(inputs["questions"].items()):
            for condition, (payload, digest) in inputs["snapshots"].items():
                prompt = build_prompt(question.question, payload, digest, inputs["template"])
                budgets[f"{question_id}-{condition}"] = client.count_tokens(prompt).input_tokens
    record = run_record(config, inputs, model, server, database)
    record["prompt_input_tokens"] = budgets
    record["source"] = source_commit(config.root)
    write_once(directory / "run.json", canonical_json(record))
    largest = max(budgets.values())
    return {"status": "ready", "trials": len(inputs["trials"]), "prompts_checked": len(budgets),
            "largest_prompt_tokens": largest, "context_tokens": config.inference.context_tokens,
            "generation_requests": 0}


def evaluate_response(config: Settings, tables: frozenset[str], response: GenerationResponse, reference, reference_execution):
    if response.infrastructure_error:
        raise RunError(response.infrastructure_error)
    common = {"raw_llm_response": response.raw_response, "raw_model_text": response.text, "column_permutation": None,
              "inference_latency_ms": response.inference_latency_ms, "input_tokens": response.input_tokens,
              "output_tokens": response.output_tokens, "token_usage_source": response.token_usage_source,
              "model_response_valid": response.response_valid, "finish_reason": response.finish_reason,
              "request_parameters": response.request_parameters,
              "reference_result_hash": reference_execution.result_sha256, "extracted_sql": None, "execution_result_hash": None,
              "sql_execution_latency_ms": None, "error_type": None, "error_message": None, "execution_error_code": None}
    extracted = extract_sql(response.text or "")
    if not response.response_valid or not extracted:
        return {**common, "validation_status": "invalid_model_output", "execution_status": "not_executed",
                "error_type": "model_output", "execution_accuracy": 0}, None
    common["extracted_sql"] = extracted
    execution = execute_sql(config, extracted, tables)
    if execution.status == "infrastructure_error":
        raise RunError("sql_execution_infrastructure_error")
    common.update(validation_status=execution.validation_code, execution_status=execution.status,
                  sql_execution_latency_ms=execution.latency_ms, execution_result_hash=execution.result_sha256,
                  error_type="sql_model_error" if execution.status != "success" else None,
                  error_message=execution.error_message, execution_error_code=execution.error_code)
    if execution.status != "success":
        return {**common, "execution_accuracy": 0}, None
    comparison = compare_results(execution.result, reference_execution.result, comparison_spec(reference))
    return {**common, "execution_accuracy": comparison.execution_accuracy, "comparison_reason": comparison.reason,
            "column_permutation": comparison.column_permutation}, execution.result


def run_experiment(config: Settings, directory: Path, *, progress=print) -> dict:
    if not (directory / "run.json").exists():
        raise RunError("Run `text-to-sql experiment check` first")
    recorded = json.loads((directory / "run.json").read_bytes())
    inputs = load_inputs(config)
    baseline = json.loads((config.outputs / "database" / "baseline.json").read_bytes())
    database = inspect_database(config)
    verify_fingerprint(database, baseline)
    current = run_record(config, inputs, verify_model_file(config), describe_server(config), database)
    if any(recorded[key] != value for key, value in current.items()):
        raise RunError("Inputs, model, server, or database changed since `experiment check`")
    tables = frozenset(t["name"] for t in baseline["technical_schema"]["tables"])
    references = inputs["references"]
    reference_executions = _reference_results(config, directory, references, tables)
    run_id = directory.name
    record_for_ledger = {key: recorded[key] for key in current}
    with Ledger(directory / "ledger.sqlite3") as ledger, LlamaClient(config.inference) as client:
        ledger.register(run_id, record_for_ledger, inputs["trials"])
        completed = ledger.completed(run_id)
        for trial in inputs["trials"]:
            if trial.trial_id in completed:
                continue
            payload, digest = inputs["snapshots"][trial.condition]
            question = inputs["questions"][trial.question_id]
            prompt = build_prompt(question.question, payload, digest, inputs["template"])
            prompt_path = directory / "prompts" / f"{prompt.prompt_sha256}.json"
            write_once(prompt_path, canonical_json(prompt.chat_messages()))
            stored = ledger.latest_response(run_id, trial.trial_id)
            attempt = None
            try:
                if stored:
                    attempt, stored_payload = stored
                    if stored_payload["prompt_sha256"] != prompt.prompt_sha256:
                        raise RunError("A stored response belongs to a different prompt")
                    response = GenerationResponse(**stored_payload["generation_response"])
                else:
                    attempt = ledger.start_attempt(run_id, trial.trial_id)
                    checked = client.count_tokens(prompt)
                    response = client.generate(checked, trial.inference_seed)
                    ledger.record_response(run_id, trial.trial_id, attempt, {"prompt_sha256": prompt.prompt_sha256,
                                           "generation_response": asdict(response), "checked_input_tokens": checked.input_tokens})
                outcome, result = evaluate_response(config, tables, response, references[trial.question_id], reference_executions[trial.question_id])
                if result is not None:
                    write_once(directory / "results" / f"{trial.trial_id}.json", canonical_json(result.encoded()))
                outcome.update(asdict(trial))
                outcome.update(information_need=question.information_need, spider_level=question.spider_level,
                               timestamp_utc=datetime.now(timezone.utc).isoformat(), model_id=config.inference.model_id,
                               snapshot_sha256=digest, prompt_sha256=prompt.prompt_sha256)
                ledger.finish_trial(run_id, trial.trial_id, attempt, outcome)
            except (LLMServiceError, RunError, EvaluationError) as error:
                if attempt is not None:
                    ledger.record_infrastructure_failure(run_id, trial.trial_id, attempt, {
                        "error_type": type(error).__name__, "error_message": str(error),
                        "raw_backend_response": getattr(error, "raw_response", None),
                        "stored_response_preserved": ledger.latest_response(run_id, trial.trial_id) is not None})
                raise RunError(f"Run stopped at {trial.trial_id}: {error}. Fix the cause and run again to resume.") from None
            progress(canonical_json({"trial_id": trial.trial_id, "execution_accuracy": outcome["execution_accuracy"]}).decode().strip())
        verify_fingerprint(inspect_database(config), baseline)
        results = ledger.completed(run_id)
        if set(results) != {t.trial_id for t in inputs["trials"]}:
            raise RunError("Completed trials do not match the trial plan")
        ledger.export_jsonl(run_id, directory / "events.jsonl")
        write_once(directory / "trials.jsonl", b"".join(canonical_json(results[t.trial_id]) for t in inputs["trials"]))
        summary = {"completed_trials": len(results), "database_unchanged": True,
                   "run_sha256": sha256_bytes((directory / "run.json").read_bytes()),
                   "finished_at_utc": datetime.now(timezone.utc).isoformat()}
        write_once(directory / "completion.json", canonical_json(summary))
        return summary
