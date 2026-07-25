"""Атомарная запись: старая версия не теряется при сбое, мусор не остаётся."""
import json

import pytest

from brain.storage import write_json_atomic, write_text_atomic


def test_write_text_atomic_creates_file(tmp_path):
    path = tmp_path / "sub" / "state.txt"
    write_text_atomic(path, "привет")
    assert path.read_text(encoding="utf-8") == "привет"


def test_write_json_atomic_roundtrip(tmp_path):
    path = tmp_path / "state.json"
    data = {"каналы": [{"title": "Канал"}], "n": 3}
    write_json_atomic(path, data)
    assert json.loads(path.read_text()) == data
    assert "каналы" in path.read_text()  # ensure_ascii=False сохранён


def test_write_json_atomic_indent_zero(tmp_path):
    path = tmp_path / "seen.json"
    write_json_atomic(path, ["b", "a"], indent=0)
    assert json.loads(path.read_text()) == ["b", "a"]


def test_failed_write_keeps_previous_version_and_leaves_no_temp(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    write_json_atomic(path, {"версия": 1})

    class Boom(RuntimeError):
        pass

    def explode(*a, **kw):
        raise Boom("диск кончился")

    monkeypatch.setattr("brain.storage.os.replace", explode)
    with pytest.raises(Boom):
        write_json_atomic(path, {"версия": 2})

    assert json.loads(path.read_text()) == {"версия": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_overwrite_replaces_content_fully(tmp_path):
    path = tmp_path / "state.json"
    write_json_atomic(path, {"длинный": "х" * 500})
    write_json_atomic(path, {"a": 1})
    assert json.loads(path.read_text()) == {"a": 1}
