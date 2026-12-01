"""Unit tests for Korean company dictionary matching, false-positive guards, and Open DART ZIP sync."""

import io
import json
import zipfile

from app.services import company_directory, pdf_analysis
from app.services.file_source_metadata import file_summary
from scripts.sync_dart_companies import parse_dart_corpcode_zip


def test_amkor_image_transcript_matches_korean_subsidiary():
    transcript = (
        "[ Amkor 채용연계 프로그램 선발 과정 ]\n"
        "모집공고: ‘26. 03. 31.(화)\n"
        "서류접수: ‘26. 03. 31.(화) ~ 04. 12.(일) 23:59까지\n"
        "제출처: flsk1232@mnu.ac.kr"
    )
    _, company = file_summary(transcript)
    assert company == "앰코테크놀로지코리아"


def test_pdf_company_fallback_resolves_unlabeled_companies_without_duplicating_heading():
    pages = ["SK하이닉스 2026 상반기 신입 채용\n지원서 접수: 2026. 03. 02. ~ 2026. 03. 16. 18:00"]
    review = pdf_analysis.extract_review(pages)
    assert review.deadlines[0].title == "SK하이닉스 2026 상반기 신입 채용"
    assert file_summary(review.transcript, review.deadlines[0].title)[1] == "SK하이닉스"

    asml_pages = ["ASML 채용 설명회 및 신입 모집 안내\n접수 기간: 2026. 04. 01. ~ 2026. 04. 10. 18:00"]
    asml_review = pdf_analysis.extract_review(asml_pages)
    # ASML alias in heading counts as already covered, so company isn't duplicated awkwardly.
    assert asml_review.deadlines[0].title == "ASML 채용 설명회 및 신입 모집 안내"
    assert pdf_analysis.extract_company(asml_pages[0].splitlines())[0] == "ASML코리아"

    db_lines = ["DB하이텍 공정기술 인턴", "접수 마감: 2026.05.01"]
    assert pdf_analysis.extract_company(db_lines)[0] == "DB하이텍"


def test_email_domain_matching_ignores_personal_and_university_domains():
    company, _ = company_directory.match_registered_company(["채용 문의: apply@amkor.co.kr"])
    assert company == "앰코테크놀로지코리아"

    for line in (
        "문의: recruit@naver.com",
        "문의: hr@gmail.com",
        "제출처: flsk1232@mnu.ac.kr",
    ):
        assert company_directory.match_registered_company([line]) == (None, None)


def test_false_positive_guards_reject_common_words_and_non_employer_contexts():
    traps = [
        ["카카오톡으로 문의하세요", "접수 마감: 2026.12.10"],
        ["네이버 폼으로 지원서 제출", "접수 마감: 2026.12.10"],
        ["구글 폼 설문 작성 안내"],
        ["삼성전자와 LG전자 출신 멘토 특강", "일시: 2026.12.10 14:00"],
        ["대상: 재학생 전체", "우리 대학 공지", "접수 마감: 2026.12.10"],
        ["TEL: 02-1234-5678", "문의 바랍니다"],
        ["미래 인재 육성 장학금 선발", "하나뿐인 기회"],
    ]
    for lines in traps:
        assert company_directory.match_registered_company(lines) == (None, None)


def test_parse_dart_corpcode_zip_and_load_extra_directory(tmp_path):
    xml_body = """<?xml version="1.0" encoding="UTF-8"?>
<result>
  <list>
    <corp_code>00123456</corp_code>
    <corp_name>주식회사 플랜캐치반도체</corp_name>
    <corp_eng_name>PlanCatch Semi Co., Ltd.</corp_eng_name>
    <stock_code>123456</stock_code>
  </list>
  <list>
    <corp_code>00999999</corp_code>
    <corp_name>(주)플랜캐치반도체</corp_name>
    <corp_eng_name>PlanCatch Semi Inc.</corp_eng_name>
    <stock_code></stock_code>
  </list>
</result>""".encode()
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("CORPCODE.xml", xml_body)

    parsed = parse_dart_corpcode_zip(zip_buf.getvalue())
    assert parsed["source"] == "opendart"
    assert len(parsed["entries"]) == 1
    entry = parsed["entries"][0]
    assert entry["name"] == "플랜캐치반도체"
    assert "PlanCatch Semi" in entry["aliases"]

    extra_file = tmp_path / "dart_companies.json"
    extra_file.write_text(json.dumps(parsed, ensure_ascii=False), encoding="utf-8")
    company_directory.clear_directory_cache()
    try:
        custom_dir = company_directory.load_directory(extra_path=extra_file)
        matched, _ = company_directory.match_registered_company(
            ["[PlanCatch Semi 2026 하계 인턴십 모집]"], directory=custom_dir,
        )
        assert matched == "플랜캐치반도체"
    finally:
        company_directory.clear_directory_cache()
