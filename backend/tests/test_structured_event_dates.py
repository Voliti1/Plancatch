"""Deterministic extraction, canonical evidence, and fixed-task approval for structured text notices."""

import json
import uuid
from datetime import UTC, datetime

import pytest

from app.services import ai_analysis as service
from app.services.structured_event_dates import extract_structured_schedule
from tests.test_sources import auth_headers, client, configure_test_jwt  # noqa: F401

REFERENCE = datetime(2026, 12, 1, 4, 30, tzinfo=UTC)
EXAM_NOTICE = """11월 23일(월) 시험 안내

 1. 시험 정보
- 시험 날짜: 11월 23일(월)
- 시험 시간: 오전 9시
- 시험 시간: 60분 (1시간)
- 시험 범위: Lecture 1~9장
- 총문항 수: 20문제
- 컴퓨터 사용 불가"""
CANONICAL_EVIDENCE = "- 시험 날짜: 11월 23일(월)\n- 시험 시간: 오전 9시\n- 시험 시간: 60분 (1시간)"


def _mock_provider(monkeypatch, *, deadlines, warnings=None):
    def respond(payload, model):
        return {
            "candidates": [{
                "finishReason": "STOP",
                "content": {
                    "parts": [{
                        "text": json.dumps(
                            {"deadlines": deadlines, "warnings": warnings or []},
                            ensure_ascii=False,
                        ),
                    }],
                },
            }],
        }

    monkeypatch.setattr(service, "provider_request", respond)


@pytest.mark.parametrize(
    ("model_deadlines", "warnings"),
    [
        (
            [{
                "title": "시험 안내",
                "due_at": "2026-11-23T09:00:00+09:00",
                "description": "1시간 시험",
                "evidence_text": "- 시험 날짜: 11월 23일(월)\n- 시험 시간: 오전 9시",
                "confidence": 0.9,
            }],
            [],
        ),
        (
            [{
                "title": "시험 안내",
                "due_at": None,
                "description": None,
                "evidence_text": "11월 23일(월)",
                "confidence": 0.7,
            }],
            ["연도가 명시되지 않아 임의로 올해를 적용했습니다."],
        ),
        (
            [{
                "title": "시험 안내",
                "due_at": "2025-11-23T09:00:00+09:00",
                "description": None,
                "evidence_text": "11월 23일(월) 오전 9시",
                "confidence": 0.85,
            }],
            [],
        ),
        (
            [{
                "title": "시험 안내",
                "due_at": None,
                "description": None,
                "evidence_text": EXAM_NOTICE,
                "confidence": 0.8,
            }],
            [],
        ),
        ([], []),
    ],
)
def test_exam_notice_produces_identical_canonical_event_across_ai_variations(
    monkeypatch, model_deadlines, warnings,
):
    _mock_provider(monkeypatch, deadlines=model_deadlines, warnings=warnings)
    result = service.analyze_text(EXAM_NOTICE, "test-model", REFERENCE)
    assert len(result.deadlines) == 1
    item = result.deadlines[0]
    assert item.evidence_text == CANONICAL_EVIDENCE
    assert item.entry_kind == "event"
    assert item.due_at.isoformat() == "2026-11-23T09:00:00+09:00"
    assert item.start_at.isoformat() == "2026-11-23T09:00:00+09:00"
    assert item.end_at.isoformat() == "2026-11-23T10:00:00+09:00"
    assert item.duration_minutes == 60
    assert result.warnings == []


def test_structured_event_api_flow_edits_duration_and_creates_fixed_task(monkeypatch):
    _mock_provider(
        monkeypatch,
        deadlines=[{
            "title": "AI 추출 제목",
            "due_at": None,
            "description": "Lecture 1~9장",
            "evidence_text": "11월 23일(월) 오전 9시",
            "confidence": 0.9,
        }],
    )
    monkeypatch.setattr(service, "configured_model", lambda: "test-model")
    monkeypatch.setattr("app.api.routes.analyses.configured_model", lambda: "test-model")
    headers = auth_headers(f"event-flow-{uuid.uuid4().hex}@example.com")

    source = client.post(
        "/api/sources",
        headers=headers,
        json={"source_type": "text", "original_text": EXAM_NOTICE},
    )
    assert source.status_code == 201
    source_id = source.json()["id"]
    assert client.post(f"/api/sources/{source_id}/analyze", headers=headers).status_code == 202

    started = client.post(
        f"/api/sources/{source_id}/ai-analyses",
        headers=headers,
        json={"allow_external_ai": True},
    )
    assert started.status_code == 202
    path = f"/api/ai-analyses/{started.json()['id']}"

    analysis = client.get(path, headers=headers).json()
    assert analysis["status"] == "ready"
    assert analysis["warnings"] == []
    cand = analysis["candidates"][0]
    assert cand["entry_kind"] == "event"
    assert cand["evidence_text"] == CANONICAL_EVIDENCE
    assert cand["start_at"] == "2026-11-23T09:00:00+09:00"
    assert cand["end_at"] == "2026-11-23T10:00:00+09:00"
    assert cand["duration_minutes"] == 60
    assert cand["selected"] is True

    reviewed = client.patch(
        path,
        headers=headers,
        json={
            "revision": analysis["revision"],
            "candidates": [{
                "id": cand["id"],
                "title": "알고리즘 시험",
                "due_at": cand["start_at"],
                "description": cand["description"],
                "selected": True,
                "entry_kind": "event",
                "start_at": "2026-11-23T09:00:00+09:00",
                "end_at": "2026-11-23T10:30:00+09:00",
            }],
        },
    )
    assert reviewed.status_code == 200
    edited = reviewed.json()["candidates"][0]
    assert edited["duration_minutes"] == 90
    assert edited["end_at"] == "2026-11-23T10:30:00+09:00"

    approved = client.post(path + "/approve", headers=headers, json={"revision": 2})
    assert approved.status_code == 200
    body = approved.json()
    assert body["status"] == "approved"
    assert body["approved_deadline_ids"] == []
    assert len(body["approved_task_ids"]) == 1

    # Idempotent retry preserves exact approved task IDs and creates no duplicates.
    retry = client.post(path + "/approve", headers=headers, json={"revision": 2})
    assert retry.status_code == 200
    assert retry.json()["approved_task_ids"] == body["approved_task_ids"]

    assert client.get("/api/deadlines", headers=headers).json() == []
    tasks = client.get("/api/tasks", headers=headers).json()
    assert len(tasks) == 1
    assert tasks[0]["id"] == body["approved_task_ids"][0]
    assert tasks[0]["title"] == "알고리즘 시험"
    assert tasks[0]["schedule_type"] == "fixed"
    assert tasks[0]["estimated_minutes"] == 90
    start_dt = datetime.fromisoformat(tasks[0]["earliest_start"])
    end_dt = datetime.fromisoformat(tasks[0]["latest_end"])
    assert (start_dt if start_dt.tzinfo else start_dt.replace(tzinfo=UTC)) == datetime.fromisoformat("2026-11-23T09:00:00+09:00")
    assert (end_dt if end_dt.tzinfo else end_dt.replace(tzinfo=UTC)) == datetime.fromisoformat("2026-11-23T10:30:00+09:00")


def test_structured_event_guards_and_range_parsing(monkeypatch):
    no_duration = "11월 23일(월) 시험 안내\n- 시험 날짜: 11월 23일(월)\n- 시험 시간: 오전 9시"
    parsed_no_duration = extract_structured_schedule(no_duration, REFERENCE)
    assert parsed_no_duration is not None
    assert parsed_no_duration.entry_kind == "deadline"
    assert parsed_no_duration.start_at.isoformat() == "2026-11-23T09:00:00+09:00"
    assert parsed_no_duration.end_at is None

    time_range = "11월 23일(월) 시험\n- 시험 시간: 오전 9시 ~ 10시 30분"
    parsed_range = extract_structured_schedule(time_range, REFERENCE)
    assert parsed_range is not None
    assert parsed_range.entry_kind == "event"
    assert parsed_range.start_at.isoformat() == "2026-11-23T09:00:00+09:00"
    assert parsed_range.end_at.isoformat() == "2026-11-23T10:30:00+09:00"
    assert parsed_range.duration_minutes == 90

    wrong_weekday = "11월 23일(화) 시험\n- 시험 시간: 오전 9시\n- 시험 시간: 60분"
    assert extract_structured_schedule(wrong_weekday, REFERENCE) is None

    _mock_provider(
        monkeypatch,
        deadlines=[{
            "title": "가짜 일정",
            "due_at": "2026-12-25T09:00:00+09:00",
            "description": None,
            "evidence_text": "12월 25일 오전 9시",
            "confidence": 0.9,
        }],
    )
    with pytest.raises(service.AIError, match="ai_evidence_not_in_source"):
        service.analyze_text("날짜 없는 공지사항입니다.", "test-model", REFERENCE)
