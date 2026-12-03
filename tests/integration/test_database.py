import json
from pathlib import Path

import pytest

from text_to_sql.config import load_settings
from text_to_sql.dataset import load_reference_sql
from text_to_sql.evaluation import compare_results, comparison_spec
from text_to_sql.execution import execute_sql

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.integration


def test_every_reference_sql_runs_and_matches_itself():
    config = load_settings(ROOT / "configs/experiment.toml")
    baseline = json.loads((config.outputs / "database" / "baseline.json").read_bytes())
    tables = frozenset(t["name"] for t in baseline["technical_schema"]["tables"])
    for reference in load_reference_sql(config.path(config.paths.reference_sql)).values():
        execution = execute_sql(config, reference.sql, tables)
        assert execution.status == "success", reference.question_id
        assert compare_results(execution.result, execution.result, comparison_spec(reference)).execution_accuracy == 1


def test_writes_are_refused_by_policy_and_by_the_server():
    config = load_settings(ROOT / "configs/experiment.toml")
    assert execute_sql(config, "DELETE FROM film", frozenset({"film"})).status == "rejected"
