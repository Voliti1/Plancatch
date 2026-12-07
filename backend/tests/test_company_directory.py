"""Unit tests for Korean company dictionary matching, false-positive guards, and Open DART ZIP sync."""

import io
import json
import uuid
import zipfile
from datetime import datetime, timezone

from app.schemas.source import SourceResponse
from app.services import company_directory, pdf_analysis
from app.services.file_source_metadata import file_summary, metadata_key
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


def test_real_world_pdf_traps_and_public_institution_headings():
    hrdk_pages = [(
        "< 한국산업인력공단 2026년 하반기 일반직 신규직원 채용공고 >\n"
        "지원서 접수 마감: 2026. 8. 13. 15:00"
    )]
    hrdk_review = pdf_analysis.extract_review(hrdk_pages)
    assert file_summary(hrdk_review.transcript, hrdk_review.deadlines[0].title)[1] == "한국산업인력공단"

    kwater_pages = [(
        "2025년 하반기 신입사원 채용 공고\n"
        "케이워터기술은 한국수자원공사 자회사로서\n"
        "지원서 접수 마감: 2025. 12. 05. 16:00\n"
        "회사명\n"
        "(기준) 회사명을 A회사, ○○공사 등이 아닌 직접적으로 언급한 경우"
    )]
    kwater_review = pdf_analysis.extract_review(kwater_pages)
    assert file_summary(kwater_review.transcript)[1] == "케이워터기술"
    assert pdf_analysis.extract_company(kwater_pages[0].splitlines())[0] == "케이워터기술"

    jeju_pages = [(
        "제주콘텐츠진흥원 공고 제 2026 – 114 호\n"
        "2026년 제2회 제주특별자치도 공공기관 직원 통합채용\n"
        "(제주콘텐츠진흥원 제3차 직원 채용) 공고\n"
        "재단법인 제주콘텐츠진흥원장\n"
        "기관명 구분 예정분야 예정 주요업무\n"
        "접수기간: 2026. 06. 20. ~ 2026. 06. 30. 18:00"
    )]
    jeju_review = pdf_analysis.extract_review(jeju_pages)
    assert file_summary(jeju_review.transcript)[1] == "제주콘텐츠진흥원"
    assert pdf_analysis.extract_company(jeju_pages[0].splitlines())[0] == "제주콘텐츠진흥원"

    kepco_enc_lines = [
        "한국전력기술 2026년도 상반기 체험형 인턴 채용공고",
        "접수 마감: 2026. 04. 10. 18:00",
    ]
    assert pdf_analysis.extract_company(kepco_enc_lines)[0] == "한국전력기술"


def test_private_company_modifiers_and_spaced_corp_notices():
    shinyoung_pages = [(
        "2026년 하반기 대졸 신입사원 채용\n"
        "(주식운용, 채권운용, 지원부문)\n"
        "1. 회사소개\n"
        "1996년 창립 이래 가치투자 철학을 일관되게 지켜온 대한민국 가치투자의 명가 신영자산운용에서 다음과\n"
        "같이 신입직원을 모집하고자 합니다.\n"
        "지원서 접수마감: 2026년 11월 8일까지"
    )]
    shinyoung_review = pdf_analysis.extract_review(shinyoung_pages)
    assert shinyoung_review.deadlines[0].title == "신영자산운용 2026년 하반기 대졸 신입사원 채용"
    assert file_summary(shinyoung_review.transcript, shinyoung_review.deadlines[0].title)[1] == "신영자산운용"

    sejong_pages = [(
        "농업회사법인 세종로컬푸드(주) 공고 제2025-062호 m 응시 자격 요건\n"
        "구분 주요 내용\n"
        "세종로컬푸드 (주) 2025년 제 6회 직원채용 공고 - 해외여행 및 건강상 결격 사유가 없는 자\n"
        "세종로컬푸드(주)에서 근무할 직원을 아래와 같이 모집 하오니\n"
        "접수기간: 2026. 1. 2.(금) ~ 2026. 1. 10(토)"
    )]
    sejong_review = pdf_analysis.extract_review(sejong_pages)
    assert file_summary(sejong_review.transcript)[1] == "세종로컬푸드(주)"
    assert pdf_analysis.extract_company(sejong_pages[0].splitlines())[0] == "세종로컬푸드(주)"

    # Late-page guest speaker "변화 ㈜한반도" must not override top-level Amkor match.
    atk_lines = [
        "[ Amkor 채용연계 프로그램 ]",
        *["기타 안내" for _ in range(20)],
        "05. 22.· 반도체 패키지 기술의 변화 ㈜한반도",
    ]
    assert pdf_analysis.extract_company(atk_lines)[0] == "앰코테크놀로지코리아"


def test_metadata_key_and_source_response_refresh_stale_invalid_company():
    stale_shinyoung = {
        "document_title": "2026년 하반기 대졸 신입사원 채용",
        "company_name": "대졸",
        "deadlines": ["2026-11-08T14:59:00+00:00"],
        "dates_complete": True,
    }
    assert metadata_key(stale_shinyoung) is None
    assert metadata_key({**stale_shinyoung, "company_name": "신영자산운용"}) == (
        "2026년 하반기 대졸 신입사원 채용",
        "신영자산운용",
        ("2026-11-08T14:59:00+00:00",),
    )

    now = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)
    shinyoung_resp = SourceResponse.model_validate({
        "id": uuid.uuid4(),
        "source_type": "pdf",
        "title": "2026년 하반기 대졸 신입사원 채용",
        "original_filename": "신영자산운용_2026_하반기_신입사원_채용공고.pdf",
        "file_metadata": stale_shinyoung,
        "original_url": None,
        "storage_key": None,
        "original_text": None,
        "extracted_text": (
            "2026년 하반기 대졸 신입사원 채용\n"
            + "\n".join(f"안내 {idx}" for idx in range(14))
            + "\n신영자산운용에서 다음과 같이 신입직원을 모집하고자 합니다.\n"
            "지원서 접수마감: 2026년 11월 8일까지"
        ),
        "processing_status": "extracted",
        "error_message": None,
        "created_at": now,
        "updated_at": now,
    })
    assert shinyoung_resp.file_metadata is not None
    assert shinyoung_resp.file_metadata.company_name == "신영자산운용"

    sejong_resp = SourceResponse.model_validate({
        "id": uuid.uuid4(),
        "source_type": "pdf",
        "title": "세종로컬푸드_직원채용_공고.pdf",
        "original_filename": "세종로컬푸드_직원채용_공고.pdf",
        "file_metadata": {
            "document_title": "세종로컬푸드 (주) 2025년 제 6회 직원채용 공고",
            "company_name": None,
            "deadlines": ["2026-01-10T14:59:00+00:00"],
        },
        "original_url": None,
        "storage_key": None,
        "original_text": None,
        "extracted_text": (
            "농업회사법인 세종로컬푸드(주) 공고 제2025-062호\n"
            "세종로컬푸드 (주) 2025년 제 6회 직원채용 공고\n"
            "접수기간: 2026. 1. 2.(금) ~ 2026. 1. 10(토)"
        ),
        "processing_status": "extracted",
        "error_message": None,
        "created_at": now,
        "updated_at": now,
    })
    assert sejong_resp.file_metadata is not None
    assert sejong_resp.file_metadata.company_name == "세종로컬푸드(주)"
