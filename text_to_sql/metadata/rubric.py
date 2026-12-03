"""Business metadata written by the researcher and how each condition presents it.

Every element of one kind has the same components, in the same order, and none may be empty:

* S1, short definition (tables and columns): one noun phrase that states what the element
  is, following ISO/IEC 11179-4:2004: a descriptive phrase (4.1 c) that states the essential
  meaning (4.2 a), is concise (4.2 c), and carries no usage information (4.2 e). Units, values,
  and roles belong to S2. The standard sets no word count, so none is imposed; the resulting
  lengths are reported as a measurement (``definition_lengths``).
* S2, detailed description = S1 plus fixed components (ISO/IEC 11179-4, 4.2 g: the same
  terminology and logical structure for related definitions).
  - Column: Format, Nilai (valid values), Kosong (whether NULL is allowed and what it means),
    Peran (business role and relationships, including how it differs from similar columns),
    following BIRD's column and value descriptions (Li et al., 2023).
  - Table: Isi baris (what one row represents) and Hubungan (related tables).
* S3 = S2 plus business rule cards with the same components: Istilah, Definisi, Aturan,
  Pengecualian, Sumber. A rule enters S3 only if it comes from an official Sakila routine
  and involves more than one column or table; anything explainable from one column is S2.

The files live in ``data/metadata``: ``tables.csv``, ``columns.csv``, ``business_terms.csv``.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, fields
from pathlib import Path

GLOSSARY_URN_PREFIX = "urn:li:glossaryTerm:sakila."

# Labels shown to the model, in the fixed order of the rubric.
COLUMN_LABELS = (("format", "Format"), ("values", "Nilai"), ("nulls", "Kosong"), ("role", "Peran"))
TABLE_LABELS = (("row_meaning", "Isi baris"), ("relationships", "Hubungan"))
TERM_LABELS = (("rule", "Aturan"), ("exceptions", "Pengecualian"))


class RubricError(ValueError):
    pass


@dataclass(frozen=True)
class TableMetadata:
    table: str
    definition: str
    row_meaning: str
    relationships: str
    source_url: str

    @property
    def target(self) -> str:
        return self.table


@dataclass(frozen=True)
class ColumnMetadata:
    table: str
    column: str
    definition: str
    format: str
    values: str
    nulls: str
    role: str
    source_url: str

    @property
    def target(self) -> str:
        return f"{self.table}.{self.column}"


@dataclass(frozen=True)
class BusinessTerm:
    term_id: str
    term: str
    definition: str
    rule: str
    exceptions: str
    applies_to: tuple[str, ...]
    source_url: tuple[str, ...]

    @property
    def urn(self) -> str:
        return GLOSSARY_URN_PREFIX + self.term_id


@dataclass(frozen=True)
class BusinessMetadata:
    tables: tuple[TableMetadata, ...]
    columns: tuple[ColumnMetadata, ...]
    terms: tuple[BusinessTerm, ...]


def _read(path: Path, kind) -> list:
    names = [field.name for field in fields(kind)]
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != names:
            raise RubricError(f"{path.name} must have exactly these columns: {', '.join(names)}")
        rows = []
        for row in reader:
            values = {name: (row[name] or "").strip() for name in names}
            if kind is BusinessTerm:
                values["applies_to"] = tuple(item.strip() for item in values["applies_to"].split(";") if item.strip())
                values["source_url"] = tuple(item.strip() for item in values["source_url"].split(";") if item.strip())
            rows.append(kind(**values))
    return rows


def load_business_metadata(directory: Path) -> BusinessMetadata:
    return BusinessMetadata(tuple(_read(directory / "tables.csv", TableMetadata)),
                            tuple(_read(directory / "columns.csv", ColumnMetadata)),
                            tuple(_read(directory / "business_terms.csv", BusinessTerm)))


def word_count(text: str) -> int:
    return len(text.rstrip(".").split())


def _check_sentence(where: str, text: str, problems: list[str]) -> None:
    if not text:
        problems.append(f"{where}: empty")
    elif not text.endswith(".") or "\n" in text:
        problems.append(f"{where}: must be one line ending with a period")


def validate_business_metadata(metadata: BusinessMetadata, technical_schema: dict) -> list[str]:
    """Return every rule violation; an empty list means the metadata follows the rubric."""
    problems: list[str] = []
    expected_tables = {table["name"] for table in technical_schema["tables"]}
    expected_columns = {f"{table['name']}.{column['name']}" for table in technical_schema["tables"] for column in table["columns"]}
    for label, items, expected in (("tables", metadata.tables, expected_tables), ("columns", metadata.columns, expected_columns)):
        targets = [item.target for item in items]
        if len(targets) != len(set(targets)):
            problems.append(f"{label}: duplicate elements")
        if set(targets) != expected:
            missing, extra = sorted(expected - set(targets)), sorted(set(targets) - expected)
            problems.append(f"{label}: coverage differs from the schema (missing {missing}, unknown {extra})")
    nullable = {f"{table['name']}.{column['name']}": column.get("nullable") for table in technical_schema["tables"] for column in table["columns"]}
    for item in metadata.tables + metadata.columns:
        if not item.definition.endswith(".") or item.definition.count(".") != 1 or any(mark in item.definition for mark in ":;\n"):
            problems.append(f"{item.target}.definition: one phrase ending with a period, without ':' or ';'")
        if isinstance(item, ColumnMetadata) and nullable.get(item.target) is not None:
            if nullable[item.target] != item.nulls.startswith("Boleh kosong") or (not nullable[item.target] and item.nulls != "Selalu terisi."):
                problems.append(f"{item.target}.nulls: must say 'Selalu terisi.' for NOT NULL or start with 'Boleh kosong' for NULL columns")
        labels = COLUMN_LABELS if isinstance(item, ColumnMetadata) else TABLE_LABELS
        for name, _ in labels:
            _check_sentence(f"{item.target}.{name}", getattr(item, name), problems)
        if not re.fullmatch(r"https://\S+", item.source_url):
            problems.append(f"{item.target}.source_url: one https URL")
    targets = expected_tables | expected_columns
    for term in metadata.terms:
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", term.term_id):
            problems.append(f"{term.term_id}: term_id must be lowercase words joined by hyphens")
        if not term.term:
            problems.append(f"{term.term_id}.term: empty")
        for name in ("definition", "rule", "exceptions"):
            text = getattr(term, name)
            if not text or not text.endswith("."):
                problems.append(f"{term.term_id}.{name}: must be non-empty and end with a period")
        if not term.applies_to or any(target not in targets for target in term.applies_to):
            problems.append(f"{term.term_id}.applies_to: must list existing tables or columns")
        if len({t.split(".")[0] for t in term.applies_to}) < 2 and len(term.applies_to) < 2:
            problems.append(f"{term.term_id}: a business rule must involve more than one column or table")
        if not term.source_url or any(not re.fullmatch(r"https://\S+", url) for url in term.source_url):
            problems.append(f"{term.term_id}.source_url: at least one https URL")
    if len({t.term for t in metadata.terms}) != len(metadata.terms):
        problems.append("business_terms: duplicate term names")
    return problems


def definition_lengths(metadata: BusinessMetadata) -> dict:
    """Word counts of S1 definitions and S2 descriptions, reported as a measurement, not a rule."""
    def summary(values: list[int]) -> dict:
        ordered = sorted(values)
        middle = len(ordered) // 2
        median = ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2
        return {"min": ordered[0], "median": median, "max": ordered[-1], "mean": round(sum(ordered) / len(ordered), 1)}
    items = metadata.tables + metadata.columns
    return {"S1": summary([word_count(item.definition) for item in items]),
            "S2": summary([word_count(detailed_description(item)) for item in items])}


def short_description(item: TableMetadata | ColumnMetadata) -> str:
    return item.definition


def detailed_description(item: TableMetadata | ColumnMetadata) -> str:
    labels = COLUMN_LABELS if isinstance(item, ColumnMetadata) else TABLE_LABELS
    return " ".join([item.definition] + [f"{label}: {getattr(item, name)}" for name, label in labels])


def term_definition(term: BusinessTerm) -> str:
    return " ".join([term.definition] + [f"{label}: {getattr(term, name)}" for name, label in TERM_LABELS])


def condition_descriptions(metadata: BusinessMetadata, condition: str) -> list[dict]:
    """Descriptions of one condition, sorted by target, exactly as they must appear in the snapshot."""
    if condition == "S0":
        return []
    render = short_description if condition == "S1" else detailed_description
    items = sorted(metadata.tables + metadata.columns, key=lambda item: item.target)
    return [{"target": item.target, "description": render(item)} for item in items]


def condition_terms(metadata: BusinessMetadata, condition: str) -> list[dict]:
    """Business rule cards of one condition (only S3 has them)."""
    if condition != "S3":
        return []
    return [{"urn": term.urn, "name": term.term, "definition": term_definition(term),
             "applies_to": sorted(term.applies_to), "source_url": list(term.source_url)}
            for term in sorted(metadata.terms, key=lambda t: t.urn)]
