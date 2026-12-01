"""Korean closing clocks and date-only review defaults; no external image transmission."""
from datetime import datetime

import pytest

from app.services.deadline_dates import DEFAULT_TIME_NOTICE, closing_choice, date_choice


@pytest.mark.parametrize("raw,expected,defaulted", [
    ("2026년 10월 27일(화) 오후 5시(한국시간)까지 제출하셔야 합니다.", "2026-10-27T17:00:00+09:00", False),
    ("2026년 10월 15일(목) ~ 10월 27일(화) 오후 5시", "2026-10-27T17:00:00+09:00", False),
    ("2026년 10월 15일(목) ～ 10월 27일(화)오후 5시 30분", "2026-10-27T17:30:00+09:00", False),
    ("접수기간 2026년 10월 21일(수) ~ 11월 01일(일) 까지", "2026-11-01T23:59:00+09:00", True),
    ("2026.10.27", "2026-10-27T23:59:00+09:00", True),
    ("2026.10.27 오전 12시", "2026-10-27T00:00:00+09:00", False),
    ("2026.10.27 오후 12시", "2026-10-27T12:00:00+09:00", False),
    ("2026.10.27 24:00", "2026-10-28T00:00:00+09:00", False),
    ("2026-10-27T17:00:22.123Z", "2026-10-27T17:00:22.123000+00:00", False),
])
def test_clear_clocks_and_date_only_policy(raw, expected, defaulted):
    choice = closing_choice(raw)
    assert choice["due_at"] == expected
    assert choice["time_defaulted"] is defaulted


@pytest.mark.parametrize("raw", [
    "2026.02.30", "2026.10.27(월)", "2026.10.27 24:01", "2026.10.27 오후 13시",
    "2026.10.27 오후", "10.27 오후 5시", "2026.10.27 오후 5시 현지시간",
    "2026.12.21 ~ 1.1", "2026.10.27 25:00", "9999.12.31 24:00",
])
def test_missing_year_invalid_date_and_invalid_clocks_never_default(raw):
    assert closing_choice(raw)["due_at"] is None


def test_choices_do_not_select_between_conflicts_or_open_ended_dates():
    assert closing_choice("2026.10.27 또는 2026.10.28") is None
    assert closing_choice("채용 시 마감, 안내일 2026.10.27") is None
    assert datetime.fromisoformat(date_choice("2026.10.27", "마감일 2026.10.27")["due_at"]).hour == 23
    assert "due_at" not in DEFAULT_TIME_NOTICE and "null" not in DEFAULT_TIME_NOTICE


@pytest.mark.parametrize("clock", ["18:00", "18시", "18 시", "18시 00분", "18 시 00 분",
                                  "오후6시", "오후 6:00", "6:00 PM", "6 PM", "18：00", "18 : 00"])
def test_every_supported_six_pm_clock_preserves_the_same_instant(clock):
    choice = closing_choice(f"접수기간: 2026. 11. 3.(화) 10:00 ~ 11. 9.(월) {clock}까지")
    assert choice["due_at"] == "2026-11-09T18:00:00+09:00"
    assert not choice["time_defaulted"]


@pytest.mark.parametrize("raw,expected", [
    ("2026년11월9일18시", "2026-11-09T18:00:00+09:00"),
    ("2026.11.9.(월)18:00", "2026-11-09T18:00:00+09:00"),
    ("2026. 11. 9.（ 월 ） 18시 30분 15초", "2026-11-09T18:30:15+09:00"),
    ("2026.11.09 오후 6시 반", "2026-11-09T18:30:00+09:00"),
    ("2026.11.09 AM 6:00", "2026-11-09T06:00:00+09:00"),
    ("2026.11.09.", "2026-11-09T23:59:00+09:00"),
])
def test_punctuation_adjacent_clocks_and_nonzero_minutes_are_preserved(raw, expected):
    assert closing_choice(raw)["due_at"] == expected


@pytest.mark.parametrize("raw", ["2026.11.09 18:0", "2026.11.09 오후 여섯 시",
                                  "2026.11.09 18h00", "2026.11.09 오후18시",
                                  "2026.11.09 6:00 AM PM", "2026.11.09 18시 99분"])
def test_present_but_unresolved_clocks_are_not_replaced_with_end_of_day(raw):
    choice = closing_choice(raw)
    assert choice["due_at"] is None and not choice["time_defaulted"]


def test_short_evidence_uses_its_immediately_adjacent_clock_only():
    evidence = "접수 마감 2026. 11. 9.(월)"
    context = evidence + " 18:00까지 제출하세요. 근무시간 09:00~17:00"
    choice = closing_choice(evidence, context)
    assert choice["due_at"] == "2026-11-09T18:00:00+09:00"
    assert choice["evidence_text"] == evidence + " 18:00"
    context = evidence + "까지 제출하세요. 근무시간 09:00~17:00"
    assert closing_choice(evidence, context)["due_at"] == "2026-11-09T23:59:00+09:00"


def test_apostrophe_two_digit_year_range_fills_closing_year():
    evidence = "‘26. 03. 31.(화) ~ 04. 12.(일) 23:59까지"
    choice = closing_choice(evidence, "서류접수 기간: " + evidence)
    assert choice["due_at"] == "2026-04-12T23:59:00+09:00"
    assert choice["evidence_text"] == evidence

    no_clock = "‘26. 03. 31.(화) ~ 04. 12.(일)"
    extended = closing_choice(no_clock, no_clock + " 23:59까지")
    assert extended["due_at"] == "2026-04-12T23:59:00+09:00"
    assert extended["evidence_text"] == no_clock + " 23:59"

    assert closing_choice("'26. 03. 31.(화)", "모집공고 기간: '26. 03. 31.(화)")["due_at"] == "2026-03-31T23:59:00+09:00"
    assert closing_choice("`26. 03. 31.(화) ~ 04. 12.(일) 18:00까지")["due_at"] == "2026-04-12T18:00:00+09:00"
    assert closing_choice("‘26. 03. 31.(수) ~ 04. 12.(일) 23:59까지")["due_at"] is None
