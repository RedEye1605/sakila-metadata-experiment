"""Fixed trial plan: every question in every condition, five repetitions, shuffled per repetition."""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass

from ..config import ExperimentSettings
from ..dataset import Question


@dataclass(frozen=True)
class Trial:
    trial_id: str
    question_id: str
    complexity: str
    condition: str
    repetition: int
    inference_seed: int
    schedule_position: int


def inference_seed(base: int, question_id: str, repetition: int) -> int:
    """The same seed is used for all four conditions of one question and repetition."""
    digest = hashlib.sha256(f"{base}:{question_id}:{repetition}".encode()).digest()
    return int.from_bytes(digest[:4], "big") % 2147483647


def build_schedule(questions: tuple[Question, ...], settings: ExperimentSettings) -> tuple[Trial, ...]:
    generator = random.Random(settings.order_seed)
    trials = []
    for repetition in range(1, settings.repetitions + 1):
        block = [(question, condition) for question in sorted(questions, key=lambda q: q.question_id)
                 for condition in settings.conditions]
        generator.shuffle(block)
        for question, condition in block:
            trials.append(Trial(
                trial_id=f"{question.question_id}-{condition}-r{repetition:02d}",
                question_id=question.question_id, complexity=question.complexity,
                condition=condition, repetition=repetition,
                inference_seed=inference_seed(settings.inference_seed_base, question.question_id, repetition),
                schedule_position=len(trials) + 1,
            ))
    return tuple(trials)
