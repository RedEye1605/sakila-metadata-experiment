import csv
import json
from pathlib import Path

import pytest

from text_to_sql.files import canonical_json, sha256_bytes, write_once
from text_to_sql.metadata.rubric import (condition_descriptions, condition_terms, load_business_metadata,
                                         validate_business_metadata)
from text_to_sql.metadata.snapshots import SnapshotError, load_snapshot, validate_snapshot_set

DATA = Path(__file__).resolve().parents[1] / "data/metadata"
SCHEMA = {"tables": [{"name": "film", "columns": [{"name": "film_id", "nullable": False}, {"name": "length", "nullable": True}]},
                     {"name": "rental", "columns": [{"name": "return_date", "nullable": True}]}]}
URL = "https://dev.mysql.com/doc/sakila/en/sakila-structure-tables-film.html"


def write(directory: Path, tables=None, columns=None, terms=None):
    directory.mkdir(parents=True, exist_ok=True)
    tables = tables or [["film", "Katalog judul film.", "Satu baris mewakili satu judul film.", "Dirujuk oleh rental melalui inventory.", URL],
                        ["rental", "Catatan transaksi penyewaan.", "Satu baris mewakili satu penyewaan.", "Merujuk inventory.", URL]]
    columns = columns or [["film", "film_id", "Penanda unik film.", "Bilangan bulat.", "Bilangan bulat positif unik.", "Selalu terisi.", "Kunci utama film.", URL],
                          ["film", "length", "Durasi pemutaran film.", "Bilangan bulat dalam menit.", "Bilangan bulat positif.", "Boleh kosong jika durasi tidak tercatat.", "Atribut film.", URL],
                          ["rental", "return_date", "Waktu pengembalian tercatat.", "Tanggal dan waktu.", "Tidak lebih awal dari waktu sewa.", "Boleh kosong jika belum dikembalikan.", "Penanda pengembalian.", URL]]
    terms = terms or [["late-return", "Keterlambatan", "Pengembalian setelah periode sewa.", "Bandingkan return_date dengan length.", "Tanpa pengecualian.", "film.length;rental.return_date", URL]]
    for name, header, rows in (("tables.csv", ["table", "definition", "row_meaning", "relationships", "source_url"], tables),
                               ("columns.csv", ["table", "column", "definition", "format", "values", "nulls", "role", "source_url"], columns),
                               ("business_terms.csv", ["term_id", "term", "definition", "rule", "exceptions", "applies_to", "source_url"], terms)):
        with (directory / name).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            writer.writerows(rows)
    return load_business_metadata(directory)


def test_valid_metadata_renders_each_condition_with_the_same_components(tmp_path):
    metadata = write(tmp_path)
    assert validate_business_metadata(metadata, SCHEMA) == []
    assert condition_descriptions(metadata, "S0") == [] and condition_terms(metadata, "S2") == []
    short = {d["target"]: d["description"] for d in condition_descriptions(metadata, "S1")}
    detailed = {d["target"]: d["description"] for d in condition_descriptions(metadata, "S2")}
    assert short["film.length"] == "Durasi pemutaran film."
    assert detailed["film.length"] == ("Durasi pemutaran film. Format: Bilangan bulat dalam menit. Nilai: Bilangan bulat positif. "
                                       "Kosong: Boleh kosong jika durasi tidak tercatat. Peran: Atribut film.")
    assert all(text.count(": ") == 4 for target, text in detailed.items() if "." in target)
    assert all(text.count(": ") == 2 for target, text in detailed.items() if "." not in target)
    term = condition_terms(metadata, "S3")[0]
    assert term["definition"] == "Pengembalian setelah periode sewa. Aturan: Bandingkan return_date dengan length. Pengecualian: Tanpa pengecualian."


@pytest.mark.parametrize("column, problem", [
    (["film", "length", "Durasi pemutaran film. Satuan menit.", "Menit.", "Positif.", "Boleh kosong.", "Atribut.", URL], "definition"),
    (["film", "length", "Durasi: pemutaran film.", "Menit.", "Positif.", "Boleh kosong.", "Atribut.", URL], "definition"),
    (["film", "length", "Durasi pemutaran film.", "Menit.", "", "Boleh kosong.", "Atribut.", URL], "values: empty"),
    (["film", "length", "Durasi pemutaran film.", "Menit.", "Positif", "Boleh kosong.", "Atribut.", URL], "values: must be one line"),
    (["film", "length", "Durasi pemutaran film.", "Menit.", "Positif.", "Selalu terisi.", "Atribut.", URL], "nulls: must say"),
])
def test_missing_or_irregular_components_are_reported(tmp_path, column, problem):
    base = write(tmp_path / "base")
    columns = [[c.table, c.column, c.definition, c.format, c.values, c.nulls, c.role, c.source_url] for c in base.columns if c.column != "length"]
    metadata = write(tmp_path / "case", columns=columns + [column])
    assert any(problem in item for item in validate_business_metadata(metadata, SCHEMA))


def test_repository_metadata_follows_the_rubric():
    if not (DATA / "columns.csv").exists():
        pytest.skip("business metadata not written yet")
    metadata = load_business_metadata(DATA)
    schema = {"tables": [{"name": t.table, "columns": [{"name": c.column} for c in metadata.columns if c.table == t.table]} for t in metadata.tables]}
    assert validate_business_metadata(metadata, schema) == []


def snapshot(root: Path, condition: str, payload: dict):
    content = canonical_json(payload)
    write_once(root / condition / "payload.json", content)
    write_once(root / condition / "manifest.json", canonical_json({"condition": condition, "snapshot_sha256": sha256_bytes(content)}))


def test_snapshot_set_allows_only_the_intended_differences(tmp_path):
    technical = {"database": "sakila", "tables": [{"name": "film", "columns": [{"name": "length"}]}]}
    described = [{"target": "film", "description": "a"}, {"target": "film.length", "description": "b"}]
    term = [{"name": "t", "definition": "d", "applies_to": ["film"]}]
    snapshot(tmp_path, "S0", {"technical_schema": technical, "descriptions": [], "business_context": []})
    snapshot(tmp_path, "S1", {"technical_schema": technical, "descriptions": described, "business_context": []})
    snapshot(tmp_path, "S2", {"technical_schema": technical, "descriptions": described, "business_context": []})
    snapshot(tmp_path, "S3", {"technical_schema": technical, "descriptions": described, "business_context": term})
    assert set(validate_snapshot_set(tmp_path)["snapshot_sha256"]) == {"S0", "S1", "S2", "S3"}
    (tmp_path / "S2" / "payload.json").chmod(0o644)
    (tmp_path / "S2" / "payload.json").write_text(json.dumps({"changed": True}))
    with pytest.raises(SnapshotError):
        load_snapshot(tmp_path, "S2")
