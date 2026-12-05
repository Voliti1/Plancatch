"""Registered Korean company dictionary matching with false-positive guards."""

import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.core.config import get_settings

BUILTIN_DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "korean_companies.json"
DEFAULT_DART_DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "dart_companies.json"

LEGAL_AFFIX = re.compile(
    r"(?:\(주\)|㈜|주식회사|\(재\)|재단법인|\(사\)|사단법인|\(유\)|유한회사|\b(?:Inc|Ltd|Corp|Co)\.?)",
    re.IGNORECASE,
)
BLOCKED_TERMS = frozenset({
    "대상", "동원", "우리", "하나", "미래", "유진", "한국", "대한",
    "중앙", "제일", "신성", "성우", "태양", "우주", "토스", "당근",
})
TWO_CHAR_RECRUIT_ONLY = frozenset({"기아", "쿠팡", "한전", "코레일", "모비스", "넥슨", "한수원", "국민은행"})
TWO_CHAR_ASCII_RECRUIT = frozenset({"SK", "LG", "KT", "CJ", "GS", "LS", "EX"})
TWO_CHAR_ASCII_SUFFIX = re.compile(r"^\s*(?:채용|공채|인턴|그룹|계열사|신입|경력)\b")
RECRUIT_CONTEXT = re.compile(r"채용|모집|공고|공채|인턴|선발|연계|합격|지원|입사|설명회|공정|신입|경력")
BRACKET_SEGMENT = re.compile(r"\[([^\]]{1,120})\]")
EMAIL_DOMAIN = re.compile(r"@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
PHONE_OR_COLON_AFTER = re.compile(r"^\s*(?:[:：]|\d{2,4}[-.\s]?\d{3,4})")

IGNORED_EMAIL_DOMAINS = frozenset({
    "gmail.com", "naver.com", "daum.net", "hanmail.net", "kakao.com",
    "outlook.com", "hotmail.com", "yahoo.com", "icloud.com", "nate.com",
})
MASK_PATTERNS = (
    re.compile(r"https?://\S+"),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    re.compile(r"카카오톡|카톡"),
    re.compile(r"네이버\s*(?:폼|메일|블로그|카페|지도)"),
    re.compile(r"구글\s*(?:폼|드라이브|미트|캘린더)"),
    re.compile(r"사람인|잡코리아|인크루트|원티드|캐치|자소설닷컴"),
    re.compile(r"[^\n]{0,30}출신\s*(?:멘토|강사|임원|개발자|엔지니어)"),
)


@dataclass(frozen=True, slots=True)
class _TermEntry:
    canonical: str
    term: str
    term_cf: str
    is_ascii: bool
    is_short_upper: bool
    is_two_char_ascii: bool
    is_two_char_ko_recruit: bool


@dataclass(slots=True)
class CompanyDirectory:
    buckets: dict[str, list[_TermEntry]]
    domains: dict[str, str]
    aliases_by_company: dict[str, tuple[str, ...]]


def _normalize_text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split())


def _core_company_name(value: str) -> str:
    stripped = LEGAL_AFFIX.sub(" ", _normalize_text(value))
    return " ".join(stripped.split())


def _is_usable_term(term: str) -> bool:
    if not term:
        return False
    cf = term.casefold()
    if cf in BLOCKED_TERMS:
        return False
    if term.isascii():
        if len(term) == 2:
            return term.upper() in TWO_CHAR_ASCII_RECRUIT
        return len(term) >= 3 and any(ch.isalpha() for ch in term)
    if len(term) < 2:
        return False
    if len(term) == 2:
        return cf in TWO_CHAR_RECRUIT_ONLY
    return True


def _load_json_entries(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    entries = payload.get("entries") if isinstance(payload, dict) else None
    return entries if isinstance(entries, list) else []


def _compile_directory(paths: tuple[Path, ...]) -> CompanyDirectory:
    aliases_map: dict[str, list[str]] = defaultdict(list)
    domains: dict[str, str] = {}
    seen_canonical: dict[str, str] = {}

    for path in paths:
        for entry in _load_json_entries(path):
            if not isinstance(entry, dict):
                continue
            raw_name = _normalize_text(str(entry.get("name") or ""))
            canonical = _core_company_name(raw_name) or raw_name
            if not canonical or canonical.casefold() in BLOCKED_TERMS:
                continue
            key = canonical.casefold()
            canonical = seen_canonical.setdefault(key, canonical)
            for candidate in [raw_name, canonical, *(entry.get("aliases") or [])]:
                norm = _normalize_text(str(candidate or ""))
                core = _core_company_name(norm)
                for form in (norm, core):
                    if form and form not in aliases_map[canonical]:
                        aliases_map[canonical].append(form)
            for domain in entry.get("domains") or []:
                dom = str(domain or "").strip().lower().lstrip("@")
                if dom and dom not in IGNORED_EMAIL_DOMAINS and not dom.endswith((".ac.kr", ".edu")):
                    domains.setdefault(dom, canonical)

    buckets: dict[str, list[_TermEntry]] = defaultdict(list)
    seen_terms: set[tuple[str, str]] = set()
    for canonical, terms in aliases_map.items():
        for term in terms:
            if not _is_usable_term(term):
                continue
            cf = term.casefold()
            if (canonical, cf) in seen_terms:
                continue
            seen_terms.add((canonical, cf))
            is_ascii = term.isascii()
            entry = _TermEntry(
                canonical=canonical,
                term=term,
                term_cf=cf,
                is_ascii=is_ascii,
                is_short_upper=is_ascii and len(term) == 3 and term.isupper(),
                is_two_char_ascii=is_ascii and len(term) == 2,
                is_two_char_ko_recruit=(not is_ascii) and len(term) == 2,
            )
            buckets[cf[:2]].append(entry)

    for items in buckets.values():
        items.sort(key=lambda item: len(item.term), reverse=True)

    return CompanyDirectory(
        buckets=dict(buckets),
        domains=domains,
        aliases_by_company={key: tuple(values) for key, values in aliases_map.items()},
    )


@lru_cache(maxsize=4)
def _cached_directory(extra_path_str: str) -> CompanyDirectory:
    extra = Path(extra_path_str) if extra_path_str else DEFAULT_DART_DATA_PATH
    return _compile_directory((BUILTIN_DATA_PATH, extra))


def load_directory(*, extra_path: Path | None = None) -> CompanyDirectory:
    """Return built-in company directory merged with optional Open DART JSON."""
    if extra_path is not None:
        return _cached_directory(str(extra_path))
    configured = get_settings().company_directory_path
    return _cached_directory(configured or str(DEFAULT_DART_DATA_PATH))


def clear_directory_cache() -> None:
    """Clear the compiled company directory cache (for tests or reloads)."""
    _cached_directory.cache_clear()


def _mask_non_employer_mentions(line: str) -> str:
    masked = line
    for pattern in MASK_PATTERNS:
        masked = pattern.sub(lambda match: " " * len(match.group(0)), masked)
    return masked


def _valid_term_boundaries(line: str, start: int, end: int, entry: _TermEntry) -> bool:
    before = line[start - 1] if start > 0 else ""
    after = line[end] if end < len(line) else ""
    if before and (before.isascii() and before.isalnum()):
        return False
    if entry.is_ascii:
        if after and ((after.isascii() and after.isalnum()) or ("\uac00" <= after <= "\ud7a3" and entry.is_short_upper)):
            return False
        if entry.is_short_upper:
            if line[start:end] != entry.term:
                return False
            if PHONE_OR_COLON_AFTER.match(line[end:]):
                return False
        if entry.is_two_char_ascii and not TWO_CHAR_ASCII_SUFFIX.match(line[end:]):
            return False
    else:
        if before and "\uac00" <= before <= "\ud7a3":
            return False
        if after and after.isascii() and after.isalnum():
            return False
        if entry.is_two_char_ko_recruit and not RECRUIT_CONTEXT.search(line):
            return False
    return True


def _find_line_company_hits(line: str, directory: CompanyDirectory) -> set[str]:
    masked = _mask_non_employer_mentions(line)
    masked_cf = masked.casefold()
    hits: set[str] = set()
    for pos in range(max(0, len(masked_cf) - 1)):
        candidates = directory.buckets.get(masked_cf[pos:pos + 2])
        if not candidates:
            continue
        for entry in candidates:
            end = pos + len(entry.term_cf)
            if end > len(masked_cf):
                continue
            if masked_cf[pos:end] != entry.term_cf:
                continue
            if _valid_term_boundaries(masked, pos, end, entry):
                hits.add(entry.canonical)
    return hits


def match_registered_company(
    lines: list[str], *, directory: CompanyDirectory | None = None,
) -> tuple[str | None, str | None]:
    """Return (canonical_company_name, evidence_line) if one registered company dominates clearly."""
    active_dir = directory or load_directory()
    if not lines:
        return None, None

    scores: dict[str, int] = defaultdict(int)
    best_line: dict[str, tuple[int, str]] = {}
    hit_counts: dict[str, int] = defaultdict(int)

    for index, raw_line in enumerate(lines):
        line = _normalize_text(raw_line)
        if not line:
            continue
        base_weight = 4 if index < 10 else 2
        has_recruit = bool(RECRUIT_CONTEXT.search(line))
        bracket_text = " ".join(BRACKET_SEGMENT.findall(line))

        line_companies = _find_line_company_hits(line, active_dir)
        for company in line_companies:
            score = base_weight + (3 if has_recruit else 0)
            if bracket_text and any(alias.casefold() in bracket_text.casefold() for alias in active_dir.aliases_by_company.get(company, ()) if _is_usable_term(alias)):
                score += 3
            hit_counts[company] += 1
            if hit_counts[company] == 1:
                scores[company] += score
            elif hit_counts[company] <= 3:
                scores[company] += 1
            if company not in best_line or score > best_line[company][0]:
                best_line[company] = (score, line)

        for email_match in EMAIL_DOMAIN.finditer(line):
            dom = email_match.group(0)[1:].lower()
            if dom in IGNORED_EMAIL_DOMAINS or dom.endswith((".ac.kr", ".edu")):
                continue
            company = active_dir.domains.get(dom)
            if company:
                scores[company] += 5
                best_line.setdefault(company, (5, line))

    if not scores:
        return None, None
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    top_company, top_score = ranked[0]
    if top_score < 4:
        return None, None
    if len(ranked) > 1 and top_score < ranked[1][1] + 3:
        return None, None
    return top_company, best_line[top_company][1]


def company_matches_heading(
    company: str, heading: str, *, directory: CompanyDirectory | None = None,
) -> bool:
    """Return True if the heading already mentions the company or any of its registered aliases."""
    if not company or not heading:
        return False
    compact_heading = re.sub(r"\s+", "", heading).casefold()
    core = _core_company_name(company).replace(" ", "").casefold()
    if len(core) >= 2 and core in compact_heading:
        return True
    active_dir = directory or load_directory()
    for alias in active_dir.aliases_by_company.get(_core_company_name(company) or company, ()):
        cleaned = alias.replace(" ", "").casefold()
        if len(cleaned) >= 2 and cleaned in compact_heading:
            return True
    return False
