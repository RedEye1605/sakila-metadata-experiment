from collections import Counter
from pathlib import Path

from text_to_sql.dataset import check_benchmark, load_questions, load_reference_sql
from text_to_sql.dataset.complexity import hardness, profile_sql

DATA = Path(__file__).resolve().parents[1] / "data"


def test_benchmark_has_thirty_balanced_questions():
    questions = load_questions(DATA / "questions.jsonl")
    references = load_reference_sql(DATA / "reference_sql.jsonl")
    check_benchmark(questions, references)
    assert Counter(q.information_need for q in questions) == {"schema_mapping": 10, "element_meaning": 14, "domain_rule": 6}


def test_spider_levels_follow_from_reference_sql():
    questions = load_questions(DATA / "questions.jsonl")
    references = load_reference_sql(DATA / "reference_sql.jsonl")
    for question in questions:
        profile = profile_sql(references[question.question_id].sql)
        assert profile.spider_level == question.spider_level
        assert profile.complexity == question.complexity


def test_hardness_boundaries():
    assert hardness(0, 0, 0) == "easy"
    assert hardness(2, 0, 1) == "medium"
    assert hardness(1, 1, 0) == "hard"
    assert hardness(3, 1, 3) == "extra"
