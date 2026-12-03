"""Command line: ``text-to-sql <step>``. Each command is one step of the pipeline (see README)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .config import ConfigurationError, load_settings
from .files import canonical_json, write_once


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="text-to-sql", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--config", type=Path, default=Path("configs/experiment.toml"))
    commands = parser.add_subparsers(dest="command", required=True)

    database = commands.add_parser("database", help="Prepare and fingerprint the Sakila database")
    database.add_argument("action", choices=("setup", "inspect"))

    dataset = commands.add_parser("dataset", help="Check questions and reference SQL")
    dataset.add_argument("action", choices=("check",))

    metadata = commands.add_parser("metadata", help="Business metadata, DataHub catalog, and snapshots")
    metadata.add_argument("action", choices=("check", "technical", "snapshots"))

    experiment = commands.add_parser("experiment", help="Check or run the 600 trials")
    experiment.add_argument("action", choices=("check", "run"))

    commands.add_parser("variations", help="Replay stored SQL on the eight data variations")
    commands.add_parser("analyze", help="Compute EX, supporting measures, statistics, and figures")
    return parser


def _print(value: dict) -> None:
    print(canonical_json(value).decode(), end="")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load_settings(args.config)
        outputs = config.outputs
        if args.command == "database":
            if args.action == "setup":
                from .database.setup import setup_database
                _print(setup_database(config))
            else:
                from .database.inspect import inspect_database
                audit = inspect_database(config)
                write_once(outputs / "database" / "baseline.json", canonical_json(audit))
                _print({"tables": len(audit["technical_schema"]["tables"]), "schema_sha256": audit["schema_sha256"], "data_sha256": audit["data_sha256"]})
        elif args.command == "dataset":
            from .dataset import check_benchmark, load_questions, load_reference_sql
            from .dataset.complexity import profile_sql
            questions = load_questions(config.path(config.paths.questions))
            references = load_reference_sql(config.path(config.paths.reference_sql))
            check_benchmark(questions, references)
            mismatches = [q.question_id for q in questions if profile_sql(references[q.question_id].sql).spider_level != q.spider_level]
            _print({"questions": len(questions), "spider_level_mismatches": mismatches})
            return 1 if mismatches else 0
        elif args.command == "metadata":
            if args.action == "check":
                from .metadata.rubric import definition_lengths, load_business_metadata, validate_business_metadata
                baseline = json.loads((outputs / "database" / "baseline.json").read_bytes())
                metadata = load_business_metadata(config.path(config.paths.metadata))
                problems = validate_business_metadata(metadata, baseline["technical_schema"])
                _print({"tables": len(metadata.tables), "columns": len(metadata.columns), "business_terms": len(metadata.terms),
                        "word_counts": definition_lengths(metadata), "problems": problems})
                return 1 if problems else 0
            from .metadata.prepare import prepare_snapshots, prepare_technical
            _print(prepare_technical(config) if args.action == "technical" else prepare_snapshots(config))
        elif args.command == "experiment":
            from .experiment.runner import check_run, run_experiment
            directory = outputs / "experiment"
            if args.action == "check":
                _print(check_run(config, directory))
            else:
                _print(run_experiment(config, directory, progress=lambda text: print(text, flush=True)))
        elif args.command == "variations":
            from .evaluation.data_variations import replay_on_data_variations
            _print(replay_on_data_variations(config, outputs / "experiment", outputs / "data-variations",
                                             progress=lambda text: print(text, flush=True)))
        elif args.command == "analyze":
            from .analysis.report import analyze_run
            report = analyze_run(config, outputs / "experiment", outputs / "analysis")
            _print({"by_condition": [{k: r[k] for k in ("condition", "correct", "trials", "execution_accuracy_percent")}
                                     for r in report["descriptive"]["by_condition"]],
                    "omnibus_p_value": report["paired_analysis"]["omnibus"]["p_value"]})
        return 0
    except ConfigurationError as error:
        print(str(error), file=sys.stderr)
        return 2
    except (FileExistsError, FileNotFoundError, RuntimeError, ValueError) as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
