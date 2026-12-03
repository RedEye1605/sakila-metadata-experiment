"""Paired statistical analysis with the question as the unit of analysis.

The five repetitions of one question in one condition are summed (0-5 correct), giving a
30 x 4 table. Tests keep the pairing of the four conditions within each question block:

* omnibus: paired permutation test of the four conditions (Monte Carlo, 100,000 permutations
  of condition labels within each question; p-value with the +1 correction of Phipson and
  Smyth, 2010);
* six pairwise contrasts: two-sided exact sign-flip test over all 30 question blocks,
  adjusted with Holm (1979);
* 95% intervals: question bootstrap stratified by complexity (10,000 resamples).

Settings are fixed in advance and never chosen after seeing p-values.
"""

from __future__ import annotations

from collections import Counter
from itertools import combinations, permutations

import numpy as np

CONDITIONS = ("S0", "S1", "S2", "S3")


class AnalysisError(ValueError):
    pass


def question_counts(records: list[dict], *, repetitions: int = 5):
    grouped, seen, complexity = {}, set(), {}
    for row in records:
        q, c, r = row["question_id"], row["condition"], row["repetition"]
        if c not in CONDITIONS or type(r) is not int or not 1 <= r <= repetitions:
            raise AnalysisError("Unknown condition or repetition")
        if (q, c, r) in seen:
            raise AnalysisError("Duplicate paired observation")
        value = row["execution_accuracy"]
        if type(value) is not int or value not in (0, 1):
            raise AnalysisError("Only completed binary outcomes enter the analysis")
        if q in complexity and complexity[q] != row["complexity"]:
            raise AnalysisError("Question complexity changed across observations")
        complexity[q] = row["complexity"]
        seen.add((q, c, r))
        grouped.setdefault(q, {condition: [] for condition in CONDITIONS})[c].append(value)
    if not grouped or any(len(values) != repetitions for row in grouped.values() for values in row.values()):
        raise AnalysisError("Every question needs all four conditions and all repetitions")
    ids = sorted(grouped)
    counts = np.array([[sum(grouped[q][c]) for c in CONDITIONS] for q in ids], dtype=np.int64)
    return ids, counts, [complexity[q] for q in ids]


def holm_adjust(p_values: list[float]) -> list[float]:
    if not p_values or any(not 0 <= p <= 1 for p in p_values):
        raise AnalysisError("Invalid p-values")
    adjusted = [0.0] * len(p_values)
    previous = 0.0
    for rank, index in enumerate(sorted(range(len(p_values)), key=p_values.__getitem__)):
        previous = max(previous, min(1.0, (len(p_values) - rank) * p_values[index]))
        adjusted[index] = previous
    return adjusted


def exact_sign_flip(differences: list[int]) -> dict:
    """Two-sided exact test: all 2^n sign flips of the per-question differences."""
    if not differences or any(type(value) is not int for value in differences):
        raise AnalysisError("Differences must be a non-empty list of integers")
    if len(differences) > 1000 or sum(abs(value) for value in differences) > 10000:
        raise AnalysisError("Exact distribution is too large")
    distribution = Counter({0: 1})
    for difference in differences:
        updated = Counter()
        for total, multiplicity in distribution.items():
            updated[total + difference] += multiplicity
            updated[total - difference] += multiplicity
        distribution = updated
    threshold = abs(sum(differences))
    denominator = 2 ** len(differences)
    numerator = sum(count for total, count in distribution.items() if abs(total) >= threshold)
    if sum(distribution.values()) != denominator:
        raise AnalysisError("Exact distribution probability mass is inconsistent")
    return {"p_value": numerator / denominator, "exact_numerator": numerator, "exact_denominator": denominator,
            "question_blocks": len(differences), "discordant_blocks": sum(value != 0 for value in differences),
            "absolute_sum_statistic": threshold}


def paired_analysis(records: list[dict], *, seed: int, permutations_count: int = 100000,
                    bootstrap_count: int = 10000, repetitions: int = 5) -> dict:
    if permutations_count < 1 or bootstrap_count < 2 or seed < 0:
        raise AnalysisError("Invalid resampling settings")
    ids, counts, labels = question_counts(records, repetitions=repetitions)
    if set(labels) != {"simple", "medium", "complex"}:
        raise AnalysisError("The stratified bootstrap needs all three complexity groups")
    n = len(ids)
    totals = counts.sum(axis=0)
    grand = totals.sum()
    # Integer form of the mean-deviation statistic avoids floating-point ties at the boundary.
    observed = int(((4 * totals - grand) ** 2).sum())
    catalog = np.array(list(permutations(range(4))), dtype=np.int64)
    generator = np.random.Generator(np.random.PCG64DXSM([seed, 0]))
    exceed = 0
    for offset in range(0, permutations_count, 1000):
        size = min(1000, permutations_count - offset)
        codes = catalog[generator.integers(0, 24, size=(size, n))]
        permuted = counts[np.arange(n)[None, :, None], codes]
        simulated = ((4 * permuted.sum(axis=1) - grand) ** 2).sum(axis=1)
        exceed += int(np.count_nonzero(simulated >= observed))
    contrasts = []
    for index, (left, right) in enumerate(combinations(range(4), 2)):
        differences = counts[:, right] - counts[:, left]
        statistic = abs(int(differences.sum()))
        # Monte Carlo sign-flip p-value, kept as a sensitivity check of the exact test.
        generator = np.random.Generator(np.random.PCG64DXSM([seed, 1, index]))
        extreme = 0
        for offset in range(0, permutations_count, 1000):
            size = min(1000, permutations_count - offset)
            signs = 2 * generator.integers(0, 2, size=(size, n)) - 1
            extreme += int(np.count_nonzero(np.abs((signs * differences).sum(axis=1)) >= statistic))
        contrasts.append({"contrast": f"{CONDITIONS[right]} - {CONDITIONS[left]}", "left": CONDITIONS[left], "right": CONDITIONS[right],
                          "difference_pp": float(differences.mean() / repetitions * 100),
                          "monte_carlo_p_value": (extreme + 1) / (permutations_count + 1),
                          **exact_sign_flip([int(value) for value in differences])})
    for row, adjusted in zip(contrasts, holm_adjust([r["p_value"] for r in contrasts]), strict=True):
        row["p_value_holm"] = adjusted
    generator = np.random.Generator(np.random.PCG64DXSM([seed, 2]))
    sampled = []
    for label in ("simple", "medium", "complex"):
        members = np.array([i for i, value in enumerate(labels) if value == label])
        sampled.append(members[generator.integers(0, len(members), size=(bootstrap_count, len(members)))])
    samples = counts[np.concatenate(sampled, axis=1)].mean(axis=1) / repetitions * 100
    intervals = np.quantile(samples, [0.025, 0.975], axis=0, method="linear")
    for row, (left, right) in zip(contrasts, combinations(range(4), 2), strict=True):
        row["confidence_interval_95_pp"] = np.quantile(samples[:, right] - samples[:, left], [0.025, 0.975], method="linear").tolist()
    return {"question_count": n, "question_ids": ids, "repetitions": repetitions, "seed": seed, "rng": "PCG64DXSM",
            "numpy_version": np.__version__, "permutations": permutations_count, "bootstrap_resamples": bootstrap_count,
            "alpha": 0.05,
            "omnibus": {"statistic": observed / (16 * n * n * repetitions * repetitions),
                        "integer_comparison_statistic": observed, "p_value": (exceed + 1) / (permutations_count + 1)},
            "conditions": [{"condition": c, "execution_accuracy_percent": float(totals[i] / (n * repetitions) * 100),
                            "confidence_interval_95_percent": intervals[:, i].tolist()} for i, c in enumerate(CONDITIONS)],
            "contrasts": contrasts,
            "notes": ["Exchangeability of condition labels within a question is the null-hypothesis assumption.",
                      "The question bootstrap describes this benchmark, not all Text-to-SQL tasks.",
                      "Intervals are pointwise 95% intervals, not adjusted for multiple contrasts.",
                      "A non-significant difference is not evidence that two conditions are equal."]}
