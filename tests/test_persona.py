"""Личные детали приходят из profile.md, а не из кода."""
from brain import config, day, persona, radar

PROFILE = """# Мой профиль

## Кто я
Инженер, учусь строить агентов.

## Мои проекты
1. **Главный проект** — приложение, ближайшая цель — релиз.

## Мой угол
Практик-строитель агентов; пришёл не через CS.

## Приоритет сейчас
Дожать релиз главного проекта.

## Слабости и над чем работаю
Переоцениваю скорость.
"""


def _write_profile(brain_home, text=PROFILE):
    config.PROFILE_PATH.write_text(text, encoding="utf-8")


def test_section_extracted(brain_home):
    _write_profile(brain_home)
    assert persona.section("Мой угол").startswith("Практик-строитель")
    assert persona.section("Приоритет сейчас") == "Дожать релиз главного проекта."


def test_missing_section_is_empty(brain_home):
    _write_profile(brain_home)
    assert persona.section("Такого раздела нет") == ""


def test_missing_profile_file_is_empty(brain_home):
    assert persona.section("Мой угол") == ""


def test_line_uses_prefix_and_fallback(brain_home):
    _write_profile(brain_home)
    assert persona.line("Мой угол", "Угол") == "Угол: Практик-строитель агентов; пришёл не через CS."
    assert persona.line("Нет раздела", "Угол", fallback="—") == "—"


def test_day_prompt_injects_priority_from_profile(brain_home):
    _write_profile(brain_home)
    prompt = day.day_system()
    assert "Дожать релиз главного проекта" in prompt
    assert "[[PRIORITY]]" not in prompt


def test_day_prompt_stays_generic_without_profile(brain_home):
    prompt = day.day_system()
    assert "[[PRIORITY]]" not in prompt
    assert "Приоритет №1 определи по разделу «Мои проекты»" in prompt


def test_radar_prompt_injects_angle_from_profile(brain_home):
    _write_profile(brain_home)
    prompt = radar.radar_system()
    assert "Практик-строитель агентов" in prompt
    assert "[[ANGLE]]" not in prompt


def test_radar_prompt_stays_generic_without_profile(brain_home):
    assert "[[ANGLE]]" not in radar.radar_system()


def test_profile_slice_matches_heading_with_suffix(brain_home):
    """«## Цели на год (до лета 2027)» должен подхватываться по началу заголовка."""
    config.PROFILE_PATH.write_text(
        "## Цели на год (до лета 2027)\nВыйти на международный уровень.\n\n## Другое\nх\n",
        encoding="utf-8",
    )
    assert "Выйти на международный уровень" in day._profile_slice()
