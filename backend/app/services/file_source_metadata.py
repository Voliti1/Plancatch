"""Summarize analyzed files and find reusable records owned by the uploader."""
import re
import unicodedata
import uuid
from datetime import timezone

from sqlalchemy import case, select
from sqlalchemy.orm import Session

from app.models.analysis import Analysis
from app.models.source import Source
from app.models.user import User
from app.schemas.analysis import FileResult
from app.services.company_directory import match_registered_company
from app.services.source_images import file_hash, read_file

HEADING = re.compile(r"^(?:\[[^\]]{1,20}\]\s*)?20\d{2}(?:\s*년(?:도)?)?\s+.{0,150}(?:채용|모집|공모|공채)(?:\s|$)")
HEADING_YEAR = re.compile(r"20\d{2}(?:\s*년(?:도)?)?(?:\s+|(?=[상하]반기)).{0,160}(?:채용|모집|공고|안내|접수|공모|일정)")
HEADING_KEYWORD = re.compile(r"채용|모집|공고|인턴|공채")


def document_heading(lines: list[str]) -> str | None:
    """Use the same notice heading for candidates and stored source metadata."""
    from app.services.deadline_dates import DOCUMENT_HEADING_YEAR, PDF_DATE

    eligible = [line for line in lines[:15] if not (
        re.match(r"^(?:회사명|기업명|기관명|채용\s*기관명|채용기업|주관기관)\s*[:：]", line)
        or re.search(r"(?:합니다|바랍니다|드립니다|입니다)\.?$", line)
        or (re.search(r"접수|제출|마감|기한", line) and PDF_DATE.search(line))
        or re.fullmatch(r"(?:지원서|응시원서|원서|서류)?\s*(?:접수|제출)(?:\s*(?:기간|마감|기한))?", line)
    )]
    for pattern in (DOCUMENT_HEADING_YEAR, HEADING_YEAR, HEADING_KEYWORD):
        for index, line in enumerate(eligible):
            if pattern.search(line) and (pattern is not HEADING_KEYWORD or len(line) <= 100):
                subtitle = eligible[index + 1] if index + 1 < len(eligible) else ""
                if re.fullmatch(r"\([^)]{1,100}\)\s*공고", subtitle):
                    line += " " + subtitle
                return line[:220]
    return None
EMPLOYER = re.compile(
    r"^(?:(?:\(재\)|\(사\)|\(주\)|㈜)\s*)?"
    r"((?:[A-Z]{2,8}\s*)?[^\W\d_][\w&.-]{1,29})\s+"
    r"(?:제?\d+차\s+)?"
    r"(?:직원|계약직|기간제|연구직|신입(?:사원)?|경력(?:사원)?|인턴)(?:\s+직원)?\s+"
    r"(?:공개\s*)?(?:채용|공채)(?:\s*공고)?(?:\s|$)"
)
ISSUER = re.compile(
    r"^(?:(?:\(재\)|\(사\)|\(주\)|㈜)\s*)?"
    r"([^\W\d_][\w&.-]{1,39})"
    r"(?:\s+(?:직원|계약직|기간제|연구직|신입|경력))?"
    r"(?:\s*채용)?\s+공고(?:\s*\(?공고번호[:：]?)?\s*(?:제\s*)?20\d{2}\s*[-–—]?"
)
INTRODUCTION = re.compile(r"^([^\W\d_][\w&.-]{1,29})(?:은|는)\s+[^.!?]{2,80}\s+자회사로서(?:\s|$)")
COMPANY_LABEL = re.compile(
    r"^(?:회사명|기업명|업체명|채용 회사|채용 기관명)(?:\s*[:：]\s*(.*)|\s+(.+))?$"
)
CORPORATE_NAME = re.compile(
    r"^(?:"
    r"(?:\(주\)|㈜|\(재\)|\(사\)|\(유\)|주식회사|재단법인|사단법인)\s*\S+"
    r"|\S+\s*(?:\(주\)|㈜)"
    r"|[가-힣A-Za-z0-9·&.-]{2,30}(?:연구원|기술원|진흥원|정보원)"
    r")$"
)
CORPORATE_TITLE_SUFFIX = re.compile(r"(?:원장|사장|이사장|대표이사|청장|시장|군수|구청장)$")
HEADER_INSTITUTION = re.compile(
    r"(?<![가-힣A-Za-z0-9])([가-힣A-Za-z0-9·&-]{2,25}(?:공단|공사|재단|연구원|기술원|진흥원|정보원|평가원))(?![가-힣A-Za-z0-9장])"
)
INVALID_COMPANY_PREFIX = re.compile(
    r"^(?:\(기준\)|기준|구분|예정|채용|모집|선발|분야|직무|직렬|인원|내용|비고|마감|접수|지원|https?:|없음|해당)"
)
INVALID_COMPANY_MARKER = re.compile(
    r"(?:경우|합니다|바랍니다|드립니다|입니다|언급|기재|작성|예정분야|주요업무|직무내용|○)"
)
NON_COMPANY_MODIFIERS = frozenset({
    "대졸", "고졸", "전문대졸", "학사", "석사", "박사", "일반직", "정규직", "계약직",
    "기간제", "무기계약직", "전문계약직", "위촉직", "체험형", "채용형", "전환형",
    "신규", "수시", "공개", "정기", "장애인", "보훈", "지역인재", "청년", "글로벌",
    "상반기", "하반기", "신입", "경력", "인턴", "직원", "당사", "본사", "저희",
    "우리", "회사", "기관", "공단", "홈페이지", "채용홈페이지", "온라인",
})
INLINE_CORP = re.compile(
    r"(?:"
    r"(?<![가-힣A-Za-z0-9])(?:\(주\)|㈜|주식회사)\s*[가-힣A-Za-z0-9&·.-]{2,30}"
    r"|[가-힣A-Za-z0-9&·.-]{2,30}(?:\(주\)|㈜|\s+(?:\(주\)|㈜)(?![가-힣A-Za-z0-9])|\s*주식회사)"
    r")"
)
INTRO_RECRUIT = re.compile(
    r"(?<![가-힣A-Za-z0-9])([가-힣A-Za-z0-9&·-]{2,25}(?:\s*(?:\(주\)|㈜))?)에서\s+"
    r"(?:다음과\s+같이|아래와\s+같이|근무할\s+직원을|"
    r".{0,45}(?:인재를\s+모십니다|(?:신입|경력|신규)?(?:직원|사원|인턴)을?\s+(?:모집|채용)))"
)


def normalize_company_spacing(value: str) -> str:
    return re.sub(r"\s+(\(주\)|㈜)", r"\1", " ".join(value.split()))


def is_valid_company_value(value: str) -> bool:
    cleaned = normalize_company_spacing(value)
    if not cleaned or len(cleaned) > 40 or len(cleaned.split()) > 5:
        return False
    core = re.sub(r"(?:\(주\)|㈜|주식회사|\s+)", "", cleaned).casefold()
    if cleaned.casefold() in NON_COMPANY_MODIFIERS or core in NON_COMPANY_MODIFIERS:
        return False
    if INVALID_COMPANY_PREFIX.match(cleaned) or INVALID_COMPANY_MARKER.search(cleaned):
        return False
    return not CORPORATE_TITLE_SUFFIX.search(cleaned)


def filename_label(filename: str | None, fallback: str) -> str:
    basename = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = unicodedata.normalize("NFC", re.sub(r"[\x00-\x1f\x7f]", "", basename)).strip()
    return name[:255] or fallback


def file_summary(transcript: str, candidate_title: str | None = None) -> tuple[str | None, str | None]:
    lines = [line for raw in transcript.splitlines() if (line := " ".join(raw.split()))]
    header = lines[:15]
    title = document_heading(header)
    companies = []
    for index, line in enumerate(header):
        if title is None and HEADING.search(line):
            title = line
            if index + 1 < len(header) and re.fullmatch(r"\([^)]{1,100}\)\s*공고", header[index + 1]):
                title += " " + header[index + 1]
        heading = re.sub(r"^(?:20\d{2}(?:\s*년(?:도)?)?\s*)?(?:[상하]반기\s*)?", "", line)
        match = ISSUER.match(line) or INTRODUCTION.match(line) or EMPLOYER.match(heading)
        if match and is_valid_company_value(match[1]):
            companies.append(normalize_company_spacing(match[1]))
        elif (inst := HEADER_INSTITUTION.search(line)) and not re.search(r"자회사|모회사|계열사", line):
            companies.append(inst[1])
    labelled = []
    corporate_names = []
    for index, line in enumerate(lines):
        if match := COMPANY_LABEL.match(line):
            value = match[1] or match[2] or (lines[index + 1] if index + 1 < len(lines) else "")
            if value and is_valid_company_value(value):
                labelled.append(normalize_company_spacing(value))
        if (
            len(line) <= 80
            and CORPORATE_NAME.fullmatch(line)
            and not re.search(r"모집|공고|마감|[<>]", line)
            and not CORPORATE_TITLE_SUFFIX.search(line)
        ):
            corporate_names.append(normalize_company_spacing(line))
    fallback_hits = []
    if not (labelled or corporate_names or companies):
        for line in lines[:20]:
            for corp_match in INLINE_CORP.finditer(line):
                candidate = normalize_company_spacing(corp_match.group(0))
                if not re.search(r"모집|공고|마감|지원|채용|합격|접수|결격|기준|회사명", candidate) and is_valid_company_value(candidate):
                    fallback_hits.append(candidate)
        if intro_match := INTRO_RECRUIT.search(" ".join(lines[:20])):
            candidate = normalize_company_spacing(intro_match.group(1))
            if is_valid_company_value(candidate):
                fallback_hits.append(candidate)
    unique = {normalize(value): value for value in labelled or corporate_names or companies or fallback_hits}
    company = next(iter(unique.values())) if len(unique) == 1 else None
    if company is None and not unique:
        company, _ = match_registered_company(lines)
    if not title and candidate_title and candidate_title not in {"접수 마감", "지원서 접수 마감", "원서접수"}:
        title = candidate_title
    return title[:255] if title else None, company


def analyze_metadata(result: FileResult, *, title_entered: bool) -> dict:
    candidate_title = result.deadlines[0].title if len(result.deadlines) == 1 else None
    title, company = file_summary(result.transcript, candidate_title)
    deadlines = sorted({item.due_at.astimezone(timezone.utc).isoformat()
                        for item in result.deadlines if item.due_at is not None})
    return {"title_entered": title_entered, "document_title": title, "company_name": company,
            "deadlines": deadlines, "dates_complete": bool(deadlines) and all(item.due_at for item in result.deadlines)}


def normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split()).casefold()


def metadata_key(value: dict | None) -> tuple | None:
    company = value.get("company_name") if value else None
    if not value or not (
        value.get("document_title")
        and isinstance(company, str)
        and is_valid_company_value(company)
        and value.get("dates_complete")
    ):
        return None
    return normalize(value["document_title"]), normalize(company), tuple(value["deadlines"])


def lock_file_owner(db: Session, user_id) -> None:
    db.execute(select(User.id).where(User.id == user_id).with_for_update()).scalar_one_or_none()


def reusable_files(db: Session, user_id, source_type: str, filename: str):
    return db.scalars(select(Source).where(
        Source.user_id == user_id, Source.source_type == source_type, Source.original_filename == filename,
        Source.processing_status.in_(("extracted", "completed")),
    ).order_by(Source.created_at, Source.id).with_for_update(skip_locked=True))


def reusable_review_id(db: Session, source: Source) -> uuid.UUID | None:
    review_id = db.scalar(select(Analysis.id).where(
        Analysis.source_id == source.id, Analysis.user_id == source.user_id,
        Analysis.input_hash == file_hash(source.storage_key, source.source_type),
        Analysis.model.startswith(f"{source.source_type}:"),
        Analysis.status.in_(("ready", "approved")), Analysis.reused_analysis_id.is_(None),
        (Analysis.status == "approved") | (Analysis.input_text == source.extracted_text),
    ).order_by(case((Analysis.status == "approved", 0), else_=1), Analysis.created_at.desc(), Analysis.id).limit(1))
    if review_id is not None:
        # A matching database row alone cannot replace the newly uploaded original.
        try:
            read_file(source.storage_key, source.source_type)
        except (OSError, TypeError, ValueError):
            return None
    return review_id
