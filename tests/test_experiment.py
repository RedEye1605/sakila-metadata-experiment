from collections import Counter
from pathlib import Path

import pytest

from text_to_sql.config import load_settings
from text_to_sql.dataset import load_questions
from text_to_sql.experiment.ledger import Ledger, LedgerError
from text_to_sql.experiment.schedule import build_schedule

ROOT = Path(__file__).resolve().parents[1]


def schedule():
    settings = load_settings(ROOT / "configs/experiment.toml")
    return build_schedule(load_questions(ROOT / "data/questions.jsonl"), settings.experiment)


def test_schedule_is_complete_and_shares_seeds_across_conditions():
    trials = schedule()
    assert len(trials) == 600
    assert Counter(t.condition for t in trials) == {c: 150 for c in ("S0", "S1", "S2", "S3")}
    seeds = {}
    for trial in trials:
        seeds.setdefault((trial.question_id, trial.repetition), set()).add(trial.inference_seed)
    assert all(len(values) == 1 for values in seeds.values())
    assert schedule() == trials


def test_ledger_reuses_a_stored_response_and_never_overwrites_an_outcome(tmp_path):
    trials = schedule()[:2]
    with Ledger(tmp_path / "ledger.sqlite3") as ledger:
        ledger.register("run", {"a": 1}, trials)
        attempt = ledger.start_attempt("run", trials[0].trial_id)
        ledger.record_response("run", trials[0].trial_id, attempt, {"text": "SELECT 1"})
        with pytest.raises(LedgerError):
            ledger.start_attempt("run", trials[0].trial_id)
        ledger.finish_trial("run", trials[0].trial_id, attempt, {"execution_accuracy": 1})
        with pytest.raises(LedgerError):
            ledger.finish_trial("run", trials[0].trial_id, attempt, {"execution_accuracy": 0})
        with pytest.raises(LedgerError):
            ledger.register("run", {"a": 2}, trials)
        assert ledger.completed("run") == {trials[0].trial_id: {"execution_accuracy": 1}}
