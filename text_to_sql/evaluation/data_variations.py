"""Replay the stored SQL of every trial on eight controlled data variations (no new generation).

A single database can let a wrong SQL return the right answer by coincidence. Following the
idea of distilled test suites (Zhong, Yu, & Klein, 2020), each variation inserts a small,
predefined set of rows into a separate copy of Sakila so that common logical mistakes
(missing zero groups, join fan-out, wrong roles, NULL handling, ties, date boundaries, numeric
duplicates, catalog changes) produce a different result. Primary EX is never modified.

The variation database runs in its own container and port; the primary database is only
read. Setup SQL is trusted, versioned research input executed with the administrator account.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from sqlglot import exp, parse_one

from ..config import Settings
from ..database.inspect import inspect_database, verify_fingerprint
from ..database.setup import admin_sql, setup_database
from ..dataset import load_reference_sql
from ..execution import execute_sql
from ..files import canonical_json, read_jsonl, sha256_bytes, write_once
from .compare import compare_results, comparison_spec

VARIATION_CONTAINER = "sakila-data-variations-mysql"
VARIATION_PORT = 13311


class DataVariationError(RuntimeError):
    pass


def variation_setup_sql(statements: list[str], fixed_timestamp: int) -> str:
    """Insert dated rows one by one with a matching session timestamp.

    Sakila's official BEFORE INSERT triggers fill rental/payment/customer dates from the server
    clock. They are kept enabled, so each dated row is inserted with ``SET timestamp`` equal to
    its declared UTC date.
    """
    if type(fixed_timestamp) is not int or fixed_timestamp <= 0:
        raise DataVariationError("The fixed session timestamp is invalid")
    lines = ["SET SESSION time_zone='+00:00'", f"SET SESSION timestamp={fixed_timestamp}"]
    trigger_dates = {"customer": "create_date", "payment": "payment_date", "rental": "rental_date"}
    for statement in statements:
        tree = parse_one(statement, read="mysql")
        if isinstance(tree, exp.Insert) and isinstance(tree.this, exp.Schema):
            table = tree.this.this
            columns = [column.name for column in tree.this.expressions]
            date_column = trigger_dates.get(table.name)
            if date_column and date_column in columns:
                values = tree.expression
                if not isinstance(values, exp.Values):
                    raise DataVariationError("Dated rows require explicit VALUES")
                for row in values.expressions:
                    literal = row.expressions[columns.index(date_column)]
                    if not isinstance(literal, exp.Literal) or not literal.is_string:
                        raise DataVariationError("Row dates must be literal UTC date/time strings")
                    date = datetime.fromisoformat(literal.this)
                    if date.tzinfo is not None:
                        raise DataVariationError("Row dates must be naive UTC values")
                    timestamp = int(date.replace(tzinfo=timezone.utc).timestamp())
                    single = tree.copy()
                    single.set("expression", exp.Values(expressions=[row.copy()]))
                    lines.extend([f"SET SESSION timestamp={timestamp}", single.sql(dialect="mysql")])
                lines.append(f"SET SESSION timestamp={fixed_timestamp}")
                continue
        lines.append(statement)
    return ";\n".join(lines) + ";"


def variation_settings(config: Settings) -> Settings:
    database = config.database.model_copy(update={"port": VARIATION_PORT, "container_name": VARIATION_CONTAINER})
    return config.model_copy(update={"database": database})


def start_variation_database(config: Settings) -> Settings:
    """Create (once) a second MySQL container with official Sakila for the variations."""
    settings = variation_settings(config)
    compose = config.outputs / "data-variations" / "compose.yaml"
    if not compose.exists():
        content = config.path("infra/mysql/compose.yaml").read_text()
        replacements = (("name: sakila-research\n", "name: sakila-data-variations\n"),
                        ("container_name: sakila-research-mysql", "container_name: " + VARIATION_CONTAINER),
                        ("127.0.0.1:13306:3306", f"127.0.0.1:{VARIATION_PORT}:3306"),
                        ("file: ../../secrets/", "file: " + str(config.path("secrets")) + "/"))
        for old, new in replacements:
            if old not in content:
                raise DataVariationError("infra/mysql/compose.yaml no longer has the expected layout")
            content = content.replace(old, new, 1 if old.startswith("name") else -1)
        compose.parent.mkdir(parents=True, exist_ok=True)
        compose.write_text(content)
    setup_database(settings, container_name=VARIATION_CONTAINER, compose_file=compose)
    return settings


def load_variation(config: Settings, settings: Settings, case: dict, fixed_timestamp: int) -> dict:
    """Reset the variation database to official Sakila and add the rows of one case."""
    source = config.path("downloads/sakila")
    sql = variation_setup_sql(case["sql"], fixed_timestamp)
    try:
        admin_sql("SET GLOBAL super_read_only=OFF; SET GLOBAL read_only=OFF; DROP DATABASE sakila;", VARIATION_CONTAINER)
        admin_sql((source / "sakila-schema.sql").read_bytes(), VARIATION_CONTAINER)
        admin_sql((source / "sakila-data.sql").read_bytes(), VARIATION_CONTAINER)
        admin_sql(sql, VARIATION_CONTAINER)
    finally:
        admin_sql("SET PERSIST read_only=ON; SET PERSIST super_read_only=ON;", VARIATION_CONTAINER)
    actual = inspect_database(settings)
    baseline = json.loads((config.outputs / "database" / "baseline.json").read_bytes())
    if actual["schema_sha256"] != baseline["schema_sha256"]:
        raise DataVariationError("A data variation changed the database schema")
    return {"variation_id": case["variation_id"], "setup_sql_sha256": sha256_bytes(sql.encode()),
            "database_data_sha256": actual["data_sha256"], "database_schema_sha256": actual["schema_sha256"]}


def score_sql(settings: Settings, tables: frozenset[str], record: dict, reference, reference_execution):
    """Score the SQL already extracted from the original response; the model is not called."""
    sql = record.get("extracted_sql")
    if sql is None:
        return {"execution_status": "invalid_model_output", "execution_accuracy": 0,
                "execution_result_hash": None, "comparison_reason": "no_sql_in_original_response"}, None
    result = execute_sql(settings, sql, tables)
    if result.status == "infrastructure_error":
        raise DataVariationError("SQL infrastructure failure on a data variation")
    outcome = {"execution_status": result.status, "execution_result_hash": result.result_sha256,
               "error_code": result.error_code, "error_message": result.error_message,
               "sql_execution_latency_ms": result.latency_ms}
    if result.status != "success":
        return {**outcome, "execution_accuracy": 0, "comparison_reason": "sql_rejected_or_failed"}, None
    comparison = compare_results(result.result, reference_execution.result, comparison_spec(reference))
    return {**outcome, "execution_accuracy": comparison.execution_accuracy, "comparison_reason": comparison.reason,
            "column_permutation": comparison.column_permutation}, result.result


def replay_on_data_variations(config: Settings, run_directory: Path, output: Path, *, progress=print) -> dict:
    records = read_jsonl(run_directory / "trials.jsonl")
    references = load_reference_sql(config.path(config.paths.reference_sql))
    definition = json.loads(config.path(config.paths.data_variations).read_bytes())
    cases = definition["variations"]
    identifiers = [case["variation_id"] for case in cases]
    if len(identifiers) != 8 or len(set(identifiers)) != 8:
        raise DataVariationError("Expected eight distinct data variations")
    baseline = json.loads((config.outputs / "database" / "baseline.json").read_bytes())
    tables = frozenset(table["name"] for table in baseline["technical_schema"]["tables"])
    verify_fingerprint(inspect_database(config), baseline)
    settings = None
    outcomes = []
    for case in cases:
        folder = output / case["variation_id"]
        pending = [r for r in records if not (folder / "outcomes" / (r["trial_id"] + ".json")).is_file()]
        reference_results = {}
        if pending:
            settings = settings or start_variation_database(config)
            receipt = load_variation(config, settings, case, definition["fixed_session_timestamp"])
            write_once(folder / "setup" / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".json"), canonical_json(receipt))
            for question_id, reference in references.items():
                execution = execute_sql(settings, reference.sql, tables)
                if execution.status != "success":
                    raise DataVariationError(f"Reference SQL failed on {case['variation_id']}: {question_id}")
                if not compare_results(execution.result, execution.result, comparison_spec(reference)).execution_accuracy:
                    raise DataVariationError("Reference result does not satisfy its own comparison rules")
                write_once(folder / "reference-results" / (question_id + ".json"), canonical_json(execution.result.encoded()))
                reference_results[question_id] = execution
        for record in records:
            path = folder / "outcomes" / (record["trial_id"] + ".json")
            if path.exists():
                outcome = json.loads(path.read_bytes())
            else:
                score, result = score_sql(settings, tables, record, references[record["question_id"]],
                                          reference_results[record["question_id"]])
                if result is not None:
                    write_once(folder / "results" / (record["trial_id"] + ".json"), canonical_json(result.encoded()))
                outcome = {"trial_id": record["trial_id"], "question_id": record["question_id"],
                           "condition": record["condition"], "repetition": record["repetition"],
                           "variation_id": case["variation_id"],
                           "sql_sha256": sha256_bytes(canonical_json(record.get("extracted_sql"))),
                           "reference_result_hash": reference_results[record["question_id"]].result_sha256, **score}
                write_once(path, canonical_json(outcome))
            outcomes.append(outcome)
        progress(canonical_json({"variation_id": case["variation_id"], "trials": len(records)}).decode().strip())
    verify_fingerprint(inspect_database(config), baseline)
    per_trial = defaultdict(list)
    per_case = defaultdict(list)
    for row in outcomes:
        per_trial[row["trial_id"]].append(row["execution_accuracy"])
        per_case[row["condition"], row["variation_id"]].append(row["execution_accuracy"])
    by_condition = []
    for condition in config.experiment.conditions:
        selected = [r for r in records if r["condition"] == condition]
        correct = sum(all(per_trial[r["trial_id"]]) for r in selected)
        by_condition.append({"condition": condition, "trials": len(selected), "correct_on_all_variations": correct,
                             "correct_on_all_variations_percent": correct / len(selected) * 100})
    report = {"generation_requests": 0, "primary_database_unchanged": True, "by_condition": by_condition,
              "by_variation": [{"condition": condition, "variation_id": case, "trials": len(scores), "correct": sum(scores),
                                "accuracy_percent": sum(scores) / len(scores) * 100}
                               for (condition, case), scores in sorted(per_case.items())],
              "limits": "Constructed variations are evidence against specific mistakes, not a proof of semantic equivalence."}
    write_once(output / "outcomes.jsonl", b"".join(canonical_json(row) for row in outcomes))
    write_once(output / "report.json", canonical_json(report))
    return report
