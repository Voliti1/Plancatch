"""Deterministic parser for directly entered text schedules with separate date/clock/duration lines."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from app.services.deadline_dates import FOREIGN_ZONE, PDF_DATE, SEOUL
from app.services.text_date_policy import WRITTEN_YEAR, seoul_reference

OPEN_ENDED = re.compile(r"채용\s*시|채용\s*완료\s*시|상시\s*모집")
RELATIVE_YEAR = re.compile(r"내년|내후년|작년|재작년")
NON_EVENT_HOUR_LINE = re.compile(r"근무\s*시간|문의\s*시간|점심\s*시간|운영\s*시간")
NON_DURATION_LINE = re.compile(r"휴식|쉬는|대기|입실|지각|마감\s*전|알림")
DEADLINE_ONLY_LINE = re.compile(r"마감|제출\s*기한|접수\s*마감|지원\s*마감")
CLOCK_RANGE_SEP = re.compile(r"^(?:[~～〜∼–—\-]|부터|에서)$")

AMPM_TOKEN = r"오전|오후|아침|저녁|밤|새벽|낮|AM|PM"
DATE_ONLY = re.compile(
    r"(?<![\d.])(?:(?P<year>\d{4}|['’‘`]\d{2})\s*[.\-/년]\s*)?"
    r"(?P<month>\d{1,2})\s*[.\-/월]\s*(?P<day>\d{1,2})(?:\s*일|\.)?"
    r"(?:\s*[(（]\s*(?P<weekday>[월화수목금토일])(?:요일)?\s*[)）])?"
)
STANDALONE_CLOCK = re.compile(
    rf"(?<![\d:])(?:(?P<ampm>{AMPM_TOKEN})\s*)?"
    r"(?P<hour>\d{1,2})\s*(?:"
    r":\s*(?P<colon>\d{1,2})(?::\s*(?P<second>\d{1,2})(?P<fraction>\.\d{1,6})?)?(?!\s*:|\d)"
    r"|시(?!\s*간)(?:\s*(?P<minute>\d{1,2})\s*분(?:\s*(?P<ksecond>\d{1,2})\s*초)?|\s*(?P<half>반))?(?!\d)"
    r"|(?=\s*(?:AM|PM)\b))"
    r"(?P<offset>Z|[+-]\d{2}:?\d{2})?"
    r"(?:\s*(?P<suffix>AM|PM)\b)?",
    re.IGNORECASE,
)
SPECIAL_CLOCK = re.compile(r"(?<![가-힣A-Za-z])(?:(?P<noon>정오)|(?P<midnight>자정))(?![가-힣A-Za-z])")
DURATION = re.compile(
    r"(?<![\d:])(?:"
    r"(?P<hours>\d{1,2})\s*시간(?:\s*(?P<half>반)|\s*(?P<minutes>\d{1,3})\s*분)?"
    r"|(?P<only_minutes>\d{1,3})\s*분"
    r")(?:\s*(?:간|동안))?(?!\s*(?:전|후|뒤|이내|전에|후에))",
)

MORNING_PHASES = {"오전", "아침", "새벽", "AM"}
EVENING_PHASES = {"오후", "저녁", "밤", "낮", "PM"}


@dataclass(slots=True)
class StructuredSchedule:
    start_at: datetime
    end_at: datetime | None
    duration_minutes: int | None
    entry_kind: Literal["event", "deadline"]
    evidence_text: str
    fallback_title: str


@dataclass(slots=True)
class _LineSpan:
    index: int
    start: int
    end: int
    raw: str
    text: str


@dataclass(slots=True)
class _ClockReading:
    line_index: int
    span: tuple[int, int]
    hour: int
    minute: int
    second: int
    microsecond: int
    phase: Literal["AM", "PM"] | None
    offset: str | None
    matched_text: str


def _split_lines(text: str) -> list[_LineSpan]:
    lines: list[_LineSpan] = []
    pos = 0
    for idx, chunk in enumerate(text.splitlines(keepends=True)):
        stripped = chunk.rstrip("\r\n")
        lines.append(_LineSpan(index=idx, start=pos, end=pos + len(stripped), raw=chunk, text=stripped))
        pos += len(chunk)
    return lines


def _normalize_year(raw_year: str | None, fallback_year: int | None) -> int | None:
    if raw_year is None:
        return fallback_year
    return int(raw_year) if raw_year.isdigit() else 2000 + int(raw_year[1:])


def _parse_phase(token: str | None) -> Literal["AM", "PM"] | None:
    if not token:
        return None
    upper = token.upper()
    if upper in MORNING_PHASES:
        return "AM"
    if upper in EVENING_PHASES:
        return "PM"
    return None


def _resolve_clock(
    line_index: int,
    match: re.Match[str],
    *,
    inherited_phase: Literal["AM", "PM"] | None = None,
) -> _ClockReading | None:
    if match.re is SPECIAL_CLOCK:
        hour = 12 if match.group("noon") else 0
        return _ClockReading(
            line_index=line_index,
            span=match.span(),
            hour=hour,
            minute=0,
            second=0,
            microsecond=0,
            phase=None,
            offset=None,
            matched_text=match.group(0),
        )
    hour = int(match.group("hour"))
    minute = int(match.group("colon") or match.group("minute") or "0")
    if match.group("half"):
        if match.group("minute") is not None:
            return None
        minute = 30
    second = int(match.group("second") or match.group("ksecond") or "0")
    microsecond = int((match.group("fraction") or ".")[1:].ljust(6, "0"))
    ampm = _parse_phase(match.group("ampm"))
    suffix = _parse_phase(match.group("suffix"))
    if ampm and suffix and ampm != suffix:
        return None
    phase = ampm or suffix or inherited_phase
    if phase is not None:
        if not 1 <= hour <= 12:
            return None
        if phase == "AM" and match.group("ampm") in {"낮"}:
            return None
        hour = hour % 12 + (12 if phase == "PM" else 0)
    if hour == 24 and (minute or second or microsecond):
        return None
    if not (0 <= hour <= 24 and 0 <= minute <= 59 and 0 <= second <= 59):
        return None
    return _ClockReading(
        line_index=line_index,
        span=match.span(),
        hour=hour,
        minute=minute,
        second=second,
        microsecond=microsecond,
        phase=ampm or suffix,
        offset=match.group("offset"),
        matched_text=match.group(0),
    )


def _find_line_clocks(line_text: str, date_spans: list[tuple[int, int]]) -> list[re.Match[str]]:
    # Standalone clocks can follow a date on the same line, so mask only the YYYY-MM-DD / M월 D일 part,
    # keeping any trailing clock tokens inside a full PDF_DATE match still visible if not separated.
    candidates: list[re.Match[str]] = []
    for match in STANDALONE_CLOCK.finditer(line_text):
        # Skip if the hour digits sit inside the month/day prefix of a date match.
        h_start, h_end = match.span("hour")
        if any(
            d_start <= h_start and h_end <= d_end and line_text[h_end:h_end + 1] in {"월", "일", ".", "-", "/"}
            for d_start, d_end in date_spans
        ):
            continue
        candidates.append(match)
    candidates.extend(SPECIAL_CLOCK.finditer(line_text))
    candidates.sort(key=lambda m: m.start())
    return candidates


def _to_datetime(day: datetime, clock: _ClockReading) -> datetime:
    base = day + timedelta(days=1) if clock.hour == 24 else day.replace(
        hour=clock.hour, minute=clock.minute, second=clock.second, microsecond=clock.microsecond,
    )
    if clock.offset:
        offset_raw = clock.offset
        if len(offset_raw) == 5 and offset_raw[0] in {"+", "-"}:
            offset_raw = offset_raw[:3] + ":" + offset_raw[3:]
        return datetime.fromisoformat(base.replace(tzinfo=None).isoformat() + offset_raw)
    return base


def _derive_fallback_title(lines: list[_LineSpan]) -> str:
    for line in lines:
        stripped = line.text.strip()
        if not stripped:
            continue
        match = PDF_DATE.match(stripped)
        if match:
            remainder = stripped[match.end():].strip(" :-·[]()")
            if remainder:
                return remainder[:255]
        return stripped[:255]
    return "일정 안내"


def extract_structured_schedule(text: str, reference_time: datetime | None) -> StructuredSchedule | None:
    if not text or not text.strip():
        return None
    if OPEN_ENDED.search(text) or RELATIVE_YEAR.search(text):
        return None

    has_written_year = bool(WRITTEN_YEAR.search(text))
    fallback_year = seoul_reference(reference_time).year if (reference_time is not None and not has_written_year) else None

    lines = _split_lines(text)
    date_hits: list[tuple[int, datetime, tuple[int, int]]] = []
    line_date_spans: dict[int, list[tuple[int, int]]] = {}

    for line in lines:
        spans: list[tuple[int, int]] = []
        for match in PDF_DATE.finditer(line.text):
            year = _normalize_year(match.group("year"), fallback_year)
            if year is None:
                return None
            try:
                parsed = datetime(year, int(match.group("month")), int(match.group("day")), tzinfo=SEOUL)
            except ValueError:
                return None
            weekday = match.group("weekday")
            if weekday and weekday != "월화수목금토일"[parsed.weekday()]:
                return None
            spans.append(match.span())
            date_hits.append((line.index, parsed, match.span()))
        if spans:
            line_date_spans[line.index] = spans

    unique_dates = {(hit[1].year, hit[1].month, hit[1].day) for hit in date_hits}
    if len(unique_dates) != 1:
        return None
    target_day = date_hits[0][1]

    resolved_clocks: list[_ClockReading] = []
    range_pair: tuple[_ClockReading, _ClockReading] | None = None
    line_clock_spans: dict[int, list[tuple[int, int]]] = {}

    for line in lines:
        if NON_EVENT_HOUR_LINE.search(line.text):
            continue
        raw_matches = _find_line_clocks(line.text, line_date_spans.get(line.index, []))
        if not raw_matches:
            continue
        if len(raw_matches) == 2:
            between = line.text[raw_matches[0].end():raw_matches[1].start()].strip()
            if CLOCK_RANGE_SEP.match(between):
                first = _resolve_clock(line.index, raw_matches[0])
                if first is None:
                    return None
                second = _resolve_clock(line.index, raw_matches[1], inherited_phase=first.phase)
                if second is None:
                    return None
                start_dt = _to_datetime(target_day, first)
                end_dt = _to_datetime(target_day, second)
                if end_dt <= start_dt:
                    return None
                if range_pair is not None:
                    return None
                range_pair = (first, second)
                line_clock_spans[line.index] = [first.span, second.span]
                continue
        for match in raw_matches:
            reading = _resolve_clock(line.index, match)
            if reading is None:
                return None
            if FOREIGN_ZONE.search(line.text) and reading.offset is None:
                return None
            resolved_clocks.append(reading)
            line_clock_spans.setdefault(line.index, []).append(reading.span)

    if range_pair is not None:
        if resolved_clocks:
            return None
        start_reading, end_reading = range_pair
        start_at = _to_datetime(target_day, start_reading)
        end_at: datetime | None = _to_datetime(target_day, end_reading)
        anchor_clock_line = start_reading.line_index
    else:
        unique_clock_values = {(c.hour, c.minute, c.second, c.microsecond, c.offset) for c in resolved_clocks}
        if len(unique_clock_values) != 1:
            return None
        start_reading = resolved_clocks[0]
        start_at = _to_datetime(target_day, start_reading)
        end_at = None
        anchor_clock_line = start_reading.line_index

    if any(FOREIGN_ZONE.search(lines[idx].text) and not start_reading.offset for idx, _, _ in date_hits):
        return None

    anchor_date_line = min((hit[0] for hit in date_hits), key=lambda idx: abs(idx - anchor_clock_line))

    duration_minutes: int | None = None
    duration_line: int | None = None
    allow_adjacent_duration = not DEADLINE_ONLY_LINE.search(lines[anchor_date_line].text) and not DEADLINE_ONLY_LINE.search(lines[anchor_clock_line].text)

    duration_values: set[int] = set()
    duration_lines: list[int] = []
    for line in lines:
        if NON_DURATION_LINE.search(line.text):
            continue
        near_clock_or_date = (
            line.index == anchor_clock_line
            or (
                allow_adjacent_duration
                and (abs(line.index - anchor_clock_line) <= 3 or abs(line.index - anchor_date_line) <= 3)
            )
        )
        if not near_clock_or_date:
            continue
        c_spans = line_clock_spans.get(line.index, [])
        d_spans = line_date_spans.get(line.index, [])
        for match in DURATION.finditer(line.text):
            m_start, m_end = match.span()
            if any(a <= m_start and m_end <= b for a, b in c_spans + d_spans):
                continue
            hours = int(match.group("hours") or 0)
            minutes = int(match.group("minutes") or match.group("only_minutes") or 0)
            half = 30 if match.group("half") else 0
            total = hours * 60 + minutes + half
            if not 1 <= total <= 1440:
                return None
            duration_values.add(total)
            duration_lines.append(line.index)

    if len(duration_values) > 1:
        return None
    if len(duration_values) == 1:
        duration_minutes = next(iter(duration_values))
        duration_line = min(duration_lines, key=lambda idx: abs(idx - anchor_clock_line))
        if end_at is not None:
            if int((end_at - start_at).total_seconds() // 60) != duration_minutes:
                return None
        else:
            end_at = start_at + timedelta(minutes=duration_minutes)
    elif end_at is not None:
        duration_minutes = max(1, int((end_at - start_at).total_seconds() // 60))

    entry_kind: Literal["event", "deadline"] = "event" if (end_at is not None and end_at > start_at) else "deadline"

    span_indices = [anchor_date_line, anchor_clock_line]
    if duration_line is not None:
        span_indices.append(duration_line)
    min_idx, max_idx = min(span_indices), max(span_indices)
    evidence = text[lines[min_idx].start:lines[max_idx].end].strip()
    if len(evidence) > 500:
        dc_min, dc_max = min(anchor_date_line, anchor_clock_line), max(anchor_date_line, anchor_clock_line)
        evidence = text[lines[dc_min].start:lines[dc_max].end].strip()
    if len(evidence) > 500:
        evidence = lines[anchor_date_line].text.strip()[:500]

    return StructuredSchedule(
        start_at=start_at,
        end_at=end_at,
        duration_minutes=duration_minutes,
        entry_kind=entry_kind,
        evidence_text=evidence,
        fallback_title=_derive_fallback_title(lines),
    )


def evidence_tokens_in_text(evidence: str, text: str) -> bool:
    """Return True when synthetic/merged evidence contains only grounded date/clock/duration tokens."""
    date_matches = list(DATE_ONLY.finditer(evidence))
    date_tokens = [m.group(0).strip() for m in date_matches]
    date_spans = [m.span() for m in date_matches]
    clock_matches = _find_line_clocks(evidence, date_spans)
    clock_tokens = [m.group(0).strip() for m in clock_matches]
    clock_spans = [m.span() for m in clock_matches]
    duration_tokens = [
        m.group(0).strip()
        for m in DURATION.finditer(evidence)
        if not any(a <= m.start() and m.end() <= b for a, b in date_spans + clock_spans)
    ]
    if not date_tokens and not clock_tokens:
        return False
    return all(token and token in text for token in [*date_tokens, *clock_tokens, *duration_tokens])
