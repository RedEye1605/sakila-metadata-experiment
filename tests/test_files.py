import pytest

from text_to_sql.files import canonical_json, sha256_bytes, write_once


def test_canonical_json_is_sorted_and_compact():
    assert canonical_json({"b": 1, "a": "é"}) == '{"a":"é","b":1}\n'.encode()


def test_write_once_accepts_identical_and_rejects_different_content(tmp_path):
    path = tmp_path / "out" / "file.json"
    assert write_once(path, b"x") == sha256_bytes(b"x")
    assert write_once(path, b"x") == sha256_bytes(b"x")
    with pytest.raises(FileExistsError):
        write_once(path, b"y")
