"""
Unit tests for WhatsApp Scheduler (main.py).
Tests pure logic only: no Chrome/Selenium or Gemini API calls.
"""

from __future__ import annotations

import os
import tempfile
from datetime import date
from pathlib import Path

import pytest
import schedule

# Import after potentially patching env so PHOTO_BANK_DIR etc. can be overridden
import main as main_module


# -----------------------------------------------------------------------------
# parse_frequency_days
# -----------------------------------------------------------------------------
@pytest.mark.parametrize(
    "freq,expected",
    [
        ("daily", set(range(7))),
        ("DAILY", set(range(7))),
        ("weekdays", {0, 1, 2, 3, 4}),
        ("weekends", {5, 6}),
        ("mon", {0}),
        ("mon,wed,fri", {0, 2, 4}),
        ("MON, WED, FRI", {0, 2, 4}),
        ("monday,tuesday", {0, 1}),
        ("sun,sat", {5, 6}),
    ],
)
def test_parse_frequency_days_valid(freq: str, expected: set[int]) -> None:
    assert main_module.parse_frequency_days(freq) == expected


@pytest.mark.parametrize(
    "freq",
    [
        "",
        "   ",
        "invalid",
        "mon,invalid",
        "weekday",  # typo
        "daly",     # typo
    ],
)
def test_parse_frequency_days_invalid(freq: str) -> None:
    assert main_module.parse_frequency_days(freq) is None


# -----------------------------------------------------------------------------
# load_holidays / is_holiday
# -----------------------------------------------------------------------------
def test_load_holidays_missing_file() -> None:
    spec, ann = main_module.load_holidays("/nonexistent/path/holidays.txt")
    assert spec == set()
    assert ann == set()


def test_load_holidays_empty_file() -> None:
    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
        f.write("")
        path = f.name
    try:
        spec, ann = main_module.load_holidays(path)
        assert spec == set()
        assert ann == set()
    finally:
        os.unlink(path)


def test_load_holidays_parses_formats() -> None:
    content = """# comment
2025-12-25
2026-01-01
12-25
01-26
# another
05-01
"""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write(content)
        path = f.name
    try:
        spec, ann = main_module.load_holidays(path)
        assert spec == {(2025, 12, 25), (2026, 1, 1)}
        assert ann == {(12, 25), (1, 26), (5, 1)}
    finally:
        os.unlink(path)


def test_is_holiday_specific() -> None:
    specific = {(2025, 12, 25)}
    annual: set[tuple[int, int]] = set()
    assert main_module.is_holiday(date(2025, 12, 25), specific, annual) is True
    assert main_module.is_holiday(date(2026, 12, 25), specific, annual) is False


def test_is_holiday_annual() -> None:
    specific: set[tuple[int, int, int]] = set()
    annual = {(12, 25)}
    assert main_module.is_holiday(date(2025, 12, 25), specific, annual) is True
    assert main_module.is_holiday(date(2030, 12, 25), specific, annual) is True
    assert main_module.is_holiday(date(2025, 12, 26), specific, annual) is False


def test_is_holiday_not_holiday() -> None:
    assert main_module.is_holiday(date(2025, 6, 15), set(), set()) is False


# -----------------------------------------------------------------------------
# get_message_variation (no API key path)
# -----------------------------------------------------------------------------
def test_get_message_variation_empty_returns_as_is() -> None:
    assert main_module.get_message_variation("") == ""
    assert main_module.get_message_variation("   ") == "   "


def test_get_message_variation_no_api_key_returns_template(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_module, "GEMINI_API_KEY", "")
    assert main_module.get_message_variation("Hello mom") == "Hello mom"


# -----------------------------------------------------------------------------
# resolve_photo_path
# -----------------------------------------------------------------------------
def test_resolve_photo_path_empty() -> None:
    assert main_module.resolve_photo_path("") is None
    assert main_module.resolve_photo_path("   ") is None


def test_resolve_photo_path_folder_under_photo_bank(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """When payload is a folder name under PHOTO_BANK_DIR with an image, returns path to one image."""
    photo_bank = tmp_path / "photos"
    photo_bank.mkdir()
    (photo_bank / "breakfast").mkdir()
    img = photo_bank / "breakfast" / "img.jpg"
    img.write_bytes(b"\xff\xd8\xff")
    monkeypatch.setattr(main_module, "PHOTO_BANK_DIR", str(photo_bank))
    result = main_module.resolve_photo_path("breakfast")
    assert result is not None
    assert "breakfast" in result
    assert result.endswith("img.jpg") or "img.jpg" in result


def test_resolve_photo_path_no_image_returns_none(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    photo_bank = tmp_path / "photos"
    photo_bank.mkdir()
    (photo_bank / "empty").mkdir()
    monkeypatch.setattr(main_module, "PHOTO_BANK_DIR", str(photo_bank))
    assert main_module.resolve_photo_path("empty") is None


def test_resolve_photo_path_nonexistent_folder_returns_none(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(main_module, "PHOTO_BANK_DIR", str(tmp_path))
    assert main_module.resolve_photo_path("nonexistent_folder") is None


# -----------------------------------------------------------------------------
# load_schedule
# -----------------------------------------------------------------------------
def test_load_schedule_registers_jobs(tmp_path: Path) -> None:
    schedule_file = tmp_path / "schedule.txt"
    schedule_file.write_text(
        "08:00,daily,message,Hello,Contact1\n"
        "09:00,weekdays,message,Office,Contact2\n",
        encoding="utf-8",
    )
    schedule.clear()
    try:
        main_module.load_schedule(str(schedule_file))
        jobs = schedule.get_jobs()
        assert len(jobs) == 2
    finally:
        schedule.clear()


def test_load_schedule_skips_invalid_frequency(tmp_path: Path) -> None:
    schedule_file = tmp_path / "schedule.txt"
    schedule_file.write_text(
        "08:00,daily,message,Hello,Contact1\n"
        "09:00,invalid_freq,message,Fail,Contact2\n",
        encoding="utf-8",
    )
    schedule.clear()
    try:
        main_module.load_schedule(str(schedule_file))
        jobs = schedule.get_jobs()
        assert len(jobs) == 1
    finally:
        schedule.clear()


def test_load_schedule_backward_compat_4_columns(tmp_path: Path) -> None:
    schedule_file = tmp_path / "schedule.txt"
    schedule_file.write_text("07:00,daily,Good morning,Mom\n", encoding="utf-8")
    schedule.clear()
    try:
        main_module.load_schedule(str(schedule_file))
        jobs = schedule.get_jobs()
        assert len(jobs) == 1
    finally:
        schedule.clear()


def test_load_schedule_missing_file_registers_nothing() -> None:
    schedule.clear()
    try:
        main_module.load_schedule("/nonexistent/schedule.txt")
        assert len(schedule.get_jobs()) == 0
    finally:
        schedule.clear()


def test_load_schedule_ignores_comments_and_blank(tmp_path: Path) -> None:
    schedule_file = tmp_path / "schedule.txt"
    schedule_file.write_text(
        "# comment\n"
        "\n"
        "10:00,daily,message,Hi,Someone\n",
        encoding="utf-8",
    )
    schedule.clear()
    try:
        main_module.load_schedule(str(schedule_file))
        assert len(schedule.get_jobs()) == 1
    finally:
        schedule.clear()
