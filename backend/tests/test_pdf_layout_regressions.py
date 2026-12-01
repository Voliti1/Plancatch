"""PDF layout, metadata, and optional OCR degradation regressions."""
from datetime import datetime

import pytest

from app.services import pdf_analysis as pdf
from app.services.ai_analysis import AIError
from app.services.file_source_metadata import analyze_metadata, file_summary

TITLE = "2026년 가온테크 신입 채용"
PERIOD = "원서접수 기간: 2026.03.01. ~ 2026.03.16. 18:00"


@pytest.mark.parametrize("body", [
    PERIOD,
    "원서접수 기간: 2026.03.01. ~\n2026.03.16. 18:00",
    "원서접수 기간: 2026.03.01. ~ 2026.03.16.\n18:00까지",
    "원서접수 기간: 2026.03.01. 09:00 ~ 2026.03.16.\n18:00까지",
    "서류접수\n· 기 간:‘26. 03. 01. ~ 03. 16.\n18:00까지",
    "접수기간: 2026.03.01. - 2026.03.16. 18:00",
    "접수기간: 2026-03-01 - 2026-03-16 18:00",
])
def test_wrapped_periods_and_standalone_clocks(body):
    result = pdf.extract_review([TITLE + "\n" + body])
    assert len(result.deadlines) == 1
    candidate = result.deadlines[0]
    assert candidate.due_at == datetime.fromisoformat("2026-03-16T18:00:00+09:00")
    assert candidate.evidence_text in result.transcript
    assert candidate.evidence_page == 1
    assert not result.warnings


@pytest.mark.parametrize("next_line", ["근무시간 18:00", "면접: 18:00", "교육 시간 18:00"])
def test_never_borrow_other_sections_clock(next_line):
    result = pdf.extract_review([TITLE + "\n접수 마감: 2026.03.16.\n" + next_line])
    assert result.deadlines[0].due_at.hour == 23
    assert pdf.DEFAULT_TIME_NOTICE in result.warnings


def test_source_title_survives_multiple_candidates_without_leading_year():
    result = pdf.extract_review(["회사명: 가온테크\n가온테크 신입사원 모집 공고\n" + PERIOD
                                 + "\n추가 서류 제출 기한: 2026.03.20. 17:00"])
    assert len(result.deadlines) == 2
    metadata = analyze_metadata(result, title_entered=False)
    assert metadata["document_title"] == "가온테크 신입사원 모집 공고"
    assert metadata["company_name"] == "가온테크"


def test_far_neighbouring_column_is_not_part_of_notice_title():
    title = "세종로컬푸드 (주) 2025년 제 6회 직원채용 공고"
    result = pdf.extract_review([title + " " * 40 + "- 해외여행 및 건강상 결격 사유가 없는 자\n" + PERIOD])
    assert result.deadlines[0].title == title
    assert analyze_metadata(result, title_entered=False)["document_title"] == title
    assert "해외여행" not in result.deadlines[0].title


def test_subsidiary_notice_precedes_incidental_parent_reference():
    lines = ["한국수자원공사 자회사", "2026년 케이워터기술 신입사원 채용 공고", PERIOD]
    assert pdf.extract_company(lines)[0] == "케이워터기술"
    result = pdf.extract_review(["\n".join(lines)])
    assert analyze_metadata(result, title_entered=False)["company_name"] == "케이워터기술"
    assert not result.deadlines[0].title.startswith("한국수자원공사")
    assert file_summary("\n".join(lines))[1] == "케이워터기술"


def test_native_partial_pdf_warns_about_unreadable_pages(monkeypatch):
    monkeypatch.setattr(pdf, "read_pdf_pages", lambda data: [TITLE + "\n" + PERIOD, ""])
    result, model = pdf.analyze_pdf(b"synthetic")
    assert model == pdf.LOCAL_MODEL
    assert len(result.deadlines) == 1
    assert any("2쪽" in text for text in result.warnings)


def test_optional_ocr_failure_keeps_native_result_and_explicit_warning(monkeypatch):
    monkeypatch.setattr(pdf, "read_pdf_pages", lambda data: [TITLE + "\n" + PERIOD])
    monkeypatch.setattr(pdf, "configured_model", lambda: "test")
    def fail(*args):
        raise AIError("ai_rate_limited")
    monkeypatch.setattr(pdf, "read_scan", fail)
    result, model = pdf.analyze_pdf(b"synthetic", allow_external_ai=True)
    assert model == pdf.LOCAL_MODEL
    assert result.deadlines[0].due_at.hour == 18
    assert any("AI 보강" in text for text in result.warnings)
    assert not any("ai_rate_limited" in text for text in result.warnings)


def test_ocr_failure_without_native_deadline_still_fails(monkeypatch):
    monkeypatch.setattr(pdf, "read_pdf_pages", lambda data: [""])
    monkeypatch.setattr(pdf, "configured_model", lambda: "test")
    def fail(*args):
        raise AIError("ai_rate_limited")
    monkeypatch.setattr(pdf, "read_scan", fail)
    with pytest.raises(AIError, match="ai_rate_limited"):
        pdf.analyze_pdf(b"synthetic", allow_external_ai=True)


def test_unreadable_pdf_requires_consent_without_calling_ai(monkeypatch):
    monkeypatch.setattr(pdf, "read_pdf_pages", lambda data: [""])
    def forbidden(*args):
        pytest.fail("No external request without consent")
    monkeypatch.setattr(pdf, "configured_model", forbidden)
    with pytest.raises(AIError, match=pdf.SCAN_CONSENT_REQUIRED):
        pdf.analyze_pdf(b"synthetic")
