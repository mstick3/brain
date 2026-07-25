"""tasks.md: чтение, запись, закрытие задач, санитизация текста."""
import datetime as dt

import pytest

from brain import day


@pytest.fixture(autouse=True)
def _tasks_in_tmp(brain_home, monkeypatch):
    monkeypatch.setattr(day, "TASKS_PATH", brain_home / "tasks.md")
    return brain_home / "tasks.md"


def test_empty_file_created_on_first_read():
    data = day.load_tasks()
    assert data == {"active": [], "backlog": [], "done": []}
    assert day.TASKS_PATH.exists()


def test_add_and_load_task():
    day.add_task("дописать README")
    data = day.load_tasks()
    assert data["active"] == [{"text": "дописать README", "added": dt.date.today().isoformat()}]


def test_add_task_is_idempotent_case_insensitive():
    day.add_task("Дописать README")
    day.add_task("дописать readme")
    assert len(day.load_tasks()["active"]) == 1


def test_multiline_task_is_flattened():
    """Задача с переносом строки ломала формат и молча исчезала при следующем чтении."""
    day.add_task("сделать отчёт\nи отправить его\n\nв понедельник")
    active = day.load_tasks()["active"]
    assert len(active) == 1
    assert active[0]["text"] == "сделать отчёт и отправить его в понедельник"


def test_empty_task_ignored():
    day.add_task("   \n  ")
    assert day.load_tasks()["active"] == []


def test_long_task_is_truncated():
    day.add_task("я" * 500)
    assert len(day.load_tasks()["active"][0]["text"]) <= 301


def test_close_task_moves_to_done():
    day.add_task("первая")
    day.add_task("вторая")
    assert day.close_task(1) == "первая"
    data = day.load_tasks()
    assert [t["text"] for t in data["active"]] == ["вторая"]
    assert any("первая" in d for d in data["done"])


def test_close_task_out_of_range():
    day.add_task("одна")
    assert day.close_task(5) is None
    assert day.close_task(0) is None


def test_backlog_and_done_survive_roundtrip():
    data = day.load_tasks()
    data["backlog"].append("масштабировать на 10 языков — фундамент не готов (2026-07-25)")
    data["done"].append("[x] что-то (закрыта 2026-07-24)")
    day.save_tasks(data)
    reloaded = day.load_tasks()
    assert reloaded["backlog"] == data["backlog"]
    assert reloaded["done"] == data["done"]


def test_backlog_entry_with_newline_does_not_break_file():
    data = day.load_tasks()
    data["backlog"].append("идея\nс переносом — причина")
    day.save_tasks(data)
    assert day.load_tasks()["backlog"] == ["идея с переносом — причина"]


def test_done_list_is_trimmed_to_last_60():
    data = day.load_tasks()
    data["done"] = [f"[x] задача {i}" for i in range(80)]
    day.save_tasks(data)
    done = day.load_tasks()["done"]
    assert len(done) == 60
    assert done[0] == "[x] задача 20"


def test_days_open():
    yesterday = (dt.date.today() - dt.timedelta(days=3)).isoformat()
    assert day.days_open(yesterday) == 3
    assert day.days_open("не-дата") == 0


def test_format_tasks_lists_and_hints():
    assert "пуст" in day.format_tasks()
    day.add_task("задача раз")
    text = day.format_tasks()
    assert "1. задача раз" in text
    assert "сделано N" in text
