"""Check a finished run, then compute Execution Accuracy, supporting measures, and statistics."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median

from ..config import CONDITIONS, Settings
from ..files import canonical_json, read_jsonl, sha256_bytes, write_once
from .statistics import paired_analysis

MEASUREMENTS = ("inference_latency_ms", "sql_execution_latency_ms", "input_tokens", "output_tokens")


class IntegrityError(ValueError):
    pass


def audit_run(directory: Path) -> list[dict]:
    """Reject an incomplete or altered run before any metric is computed."""
    completion = json.loads((directory / "completion.json").read_bytes())
    if completion["run_sha256"] != sha256_bytes((directory / "run.json").read_bytes()) or not completion.get("database_unchanged"):
        raise IntegrityError("completion.json does not match run.json or the database changed")
    rows = read_jsonl(directory / "trials.jsonl")
    if len({row["trial_id"] for row in rows}) != len(rows) or len(rows) != completion["completed_trials"]:
        raise IntegrityError("Missing or duplicate trials")
    with sqlite3.connect((directory / "ledger.sqlite3").resolve().as_uri() + "?mode=ro", uri=True) as ledger:
        terminal = {}
        for trial_id, payload, digest in ledger.execute("SELECT trial_id,payload_json,payload_sha256 FROM events WHERE kind='trial_completed'"):
            if sha256_bytes(payload.encode()) != digest:
                raise IntegrityError("A ledger event was altered")
            terminal[trial_id] = json.loads(payload)
    if terminal != {row["trial_id"]: row for row in rows}:
        raise IntegrityError("trials.jsonl differs from the ledger")
    for row in rows:
        if type(row.get("execution_accuracy")) is not int or row["execution_accuracy"] not in (0, 1):
            raise IntegrityError("A trial without a binary outcome cannot be analyzed")
        files = [(directory / "prompts" / f"{row['prompt_sha256']}.json", row["prompt_sha256"]),
                 (directory / "reference-results" / f"{row['question_id']}.json", row["reference_result_hash"])]
        if row["execution_result_hash"] is not None:
            files.append((directory / "results" / f"{row['trial_id']}.json", row["execution_result_hash"]))
        for path, digest in files:
            if sha256_bytes(path.read_bytes()) != digest:
                raise IntegrityError(f"{path.name} does not match its recorded hash")
    questions = {row["question_id"] for row in rows}
    expected = {(q, c, r) for q in questions for c in CONDITIONS for r in range(1, 6)}
    if {(row["question_id"], row["condition"], row["repetition"]) for row in rows} != expected:
        raise IntegrityError("The run is not a complete question x condition x repetition design")
    return rows


def _summary(rows: list[dict]) -> dict:
    result = {"trials": len(rows), "correct": sum(r["execution_accuracy"] for r in rows),
              "execution_accuracy_percent": mean(r["execution_accuracy"] for r in rows) * 100,
              "execution_status_counts": dict(Counter(r["execution_status"] for r in rows)),
              "validation_status_counts": dict(Counter(r.get("validation_status", "not_recorded") for r in rows)),
              "execution_error_code_counts": dict(Counter(str(r["execution_error_code"]) for r in rows if r.get("execution_error_code") is not None))}
    for key in MEASUREMENTS:
        values = [r[key] for r in rows if r.get(key) is not None]
        result[key] = {"available": len(values), "missing": len(rows) - len(values),
                       "mean": mean(values) if values else None, "median": median(values) if values else None}
    return result


def descriptive(rows: list[dict]) -> dict:
    groups = {name: defaultdict(list) for name in ("condition", "complexity", "information_need", "question")}
    for row in rows:
        groups["condition"][row["condition"]].append(row)
        groups["complexity"][row["condition"], row["complexity"]].append(row)
        groups["information_need"][row["condition"], row["information_need"]].append(row)
        groups["question"][row["question_id"], row["condition"]].append(row)
    return {
        "by_condition": [{"condition": c, **_summary(r)} for c, r in sorted(groups["condition"].items())],
        "by_complexity": [{"condition": c, "complexity": k, **_summary(r)} for (c, k), r in sorted(groups["complexity"].items())],
        "by_information_need": [{"condition": c, "information_need": k, "questions": len({x["question_id"] for x in r}), **_summary(r)}
                                for (c, k), r in sorted(groups["information_need"].items())],
        "by_question": [{"question_id": q, "condition": c, "complexity": r[0]["complexity"], "repetitions": len(r),
                         "correct": sum(x["execution_accuracy"] for x in r),
                         "execution_accuracy_percent": mean(x["execution_accuracy"] for x in r) * 100,
                         "outcome_consistent": len({x["execution_accuracy"] for x in r}) == 1,
                         "unique_extracted_sql": len({x["extracted_sql"] for x in r if x["extracted_sql"] is not None})}
                        for (q, c), r in sorted(groups["question"].items())],
    }


def csv_bytes(rows: list[dict], columns: list[str]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def analyze_run(config: Settings, directory: Path, output: Path) -> dict:
    rows = audit_run(directory)
    events = read_jsonl(directory / "events.jsonl")
    incidents = [e for e in events if e["kind"] == "infrastructure_failure"]
    report = {"trials": len(rows), "descriptive": descriptive(rows),
              "infrastructure": {"requests_started": sum(e["kind"] == "request_started" for e in events),
                                 "incidents": len(incidents),
                                 "incident_types": dict(Counter(e["payload"].get("error_type", "unknown") for e in incidents))},
              "paired_analysis": paired_analysis(rows, seed=config.experiment.analysis_seed,
                                                 permutations_count=config.experiment.permutations,
                                                 bootstrap_count=config.experiment.bootstrap_resamples,
                                                 repetitions=config.experiment.repetitions)}
    write_once(output / "report.json", canonical_json(report))
    table = report["descriptive"]
    write_once(output / "execution-accuracy.csv", csv_bytes(table["by_condition"], ["condition", "trials", "correct", "execution_accuracy_percent"]))
    write_once(output / "complexity.csv", csv_bytes(table["by_complexity"], ["condition", "complexity", "trials", "correct", "execution_accuracy_percent"]))
    write_once(output / "information-need.csv", csv_bytes(table["by_information_need"], ["condition", "information_need", "questions", "trials", "correct", "execution_accuracy_percent"]))
    write_once(output / "questions.csv", csv_bytes(table["by_question"], ["question_id", "condition", "complexity", "repetitions", "correct", "execution_accuracy_percent", "outcome_consistent", "unique_extracted_sql"]))
    measurements = [{"condition": r["condition"], "measurement": key, **r[key]} for r in table["by_condition"] for key in MEASUREMENTS]
    write_once(output / "measurements.csv", csv_bytes(measurements, ["condition", "measurement", "available", "missing", "mean", "median"]))
    write_once(output / "paired-contrasts.csv", csv_bytes(report["paired_analysis"]["contrasts"],
               ["contrast", "difference_pp", "p_value", "p_value_holm", "monte_carlo_p_value", "confidence_interval_95_pp"]))
    from .figures import plot_descriptive, plot_statistics
    plot_statistics(report["paired_analysis"], output)
    plot_descriptive(table, output)
    stats = report["paired_analysis"]
    lines = ["# Execution Accuracy", "", f"Trials: {len(rows)}.", "", "| Kondisi | Benar | Percobaan | EX (%) |", "|---|---:|---:|---:|"]
    lines += [f"| {r['condition']} | {r['correct']} | {r['trials']} | {r['execution_accuracy_percent']:.2f} |" for r in table["by_condition"]]
    lines += ["", f"Omnibus paired permutation p = {stats['omnibus']['p_value']:.6g} (seed {stats['seed']}).", "",
              "| Kontras | Selisih EX (pp) | p exact | p Holm | 95% CI (pp) |", "|---|---:|---:|---:|---|"]
    lines += [f"| {c['contrast']} | {c['difference_pp']:.2f} | {c['p_value']:.6g} | {c['p_value_holm']:.6g} | {c['confidence_interval_95_pp']} |"
              for c in stats["contrasts"]]
    write_once(output / "report.md", ("\n".join(lines) + "\n").encode())
    return report
