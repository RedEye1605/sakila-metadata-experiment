"""Test questions (sent to the model) and reference SQL (used only by the evaluator)."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError

from ..config import StrictModel


class DatasetError(ValueError):
    pass


class Question(StrictModel):
    question_id: str = Field(pattern=r"^Q[0-9]{3}$")
    question: str = Field(min_length=10)
    complexity: Literal["simple", "medium", "complex"]
    spider_level: Literal["easy", "medium", "hard", "extra"]
    information_need: Literal["schema_mapping", "element_meaning", "domain_rule"]


class ReferenceSQL(StrictModel):
    """Reference SQL and the answer rules used to compare execution results."""

    question_id: str = Field(pattern=r"^Q[0-9]{3}$")
    sql: str = Field(min_length=1)
    column_count: int = Field(ge=1)
    ordered: bool = False
    approximate_columns: tuple[int, ...] = ()
    date_columns: tuple[int, ...] = ()
    column_order: Literal["fixed", "permutation"] = "permutation"


def load_questions(path: Path) -> tuple[Question, ...]:
    try:
        rows = [Question.model_validate_json(line) for line in path.read_bytes().splitlines() if line.strip()]
    except (OSError, ValidationError) as exc:
        raise DatasetError(f"Cannot read questions from {path}") from exc
    if not rows or len({q.question_id for q in rows}) != len(rows):
        raise DatasetError("Question IDs must be present and unique")
    if len({q.question.strip().casefold() for q in rows}) != len(rows):
        raise DatasetError("Duplicate question wording")
    return tuple(rows)


def load_reference_sql(path: Path) -> dict[str, ReferenceSQL]:
    try:
        references = [ReferenceSQL.model_validate_json(line) for line in path.read_bytes().splitlines() if line.strip()]
    except (OSError, ValidationError) as exc:
        raise DatasetError(f"Cannot read reference SQL from {path}") from exc
    if len({r.question_id for r in references}) != len(references):
        raise DatasetError("Duplicate reference question IDs")
    return {r.question_id: r for r in references}


def check_benchmark(questions: tuple[Question, ...], references: dict[str, ReferenceSQL]) -> None:
    """The experiment uses 30 questions, 10 per complexity, each with one reference SQL."""
    counts = Counter(q.complexity for q in questions)
    if len(questions) != 30 or counts != {"simple": 10, "medium": 10, "complex": 10}:
        raise DatasetError("The benchmark must contain 30 questions, 10 per complexity")
    if set(references) != {q.question_id for q in questions}:
        raise DatasetError("Every question needs exactly one reference SQL")
