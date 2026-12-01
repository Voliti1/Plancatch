"""Bounded earliest-deadline planning, with atomic local approval and durable retries."""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import delete, exists, or_, select

from app.models import (
    Deadline,
    GoogleCalendarConnection,
    ScheduledEvent,
    SchedulePlan,
    Task,
)
from app.schemas.schedule_plan import PreviewInput
from app.services import availability
from app.services import google_sync as sync
from app.services import task_dependencies as dependencies
from app.services.recurrence import SEOUL, occurrences, utc

MAX_ROWS = 1000
MAX_BLOCKS = 200


@dataclass
class PlanningState:
    tasks: list[Task]
    deadlines: dict[uuid.UUID, Deadline]
    placed: set[uuid.UUID]
    limits: dict[uuid.UUID, tuple[datetime, datetime]]
    busy: list[tuple[datetime, datetime]]
    incomplete: bool
    digest: str
    replacements: list[ScheduledEvent]
    fixed_replacements: list[Task]
    parents: dict[uuid.UUID, list[uuid.UUID]]
    finishes: dict[uuid.UUID, datetime]
    successor_starts: dict[uuid.UUID, dict[uuid.UUID, datetime]]

    def latest_finish(self, task_id, moving):
        task_limit = self.limits[task_id][1]
        retained = (at for child, at in self.successor_starts.get(task_id, {}).items() if child not in moving)
        return min(task_limit, min(retained, default=task_limit))


def now():
    return datetime.now(UTC)


def stamp(value):
    return utc(value).isoformat() if value else None


def connection_binding(db, owner):
    row = db.get(GoogleCalendarConnection, owner)
    return stamp(row.connected_at) if row else None


def selected_tasks(db, owner, ids):
    tasks = list(
        db.scalars(
            select(Task)
            .where(Task.user_id == owner, Task.id.in_(ids))
            .order_by(Task.id)
        )
    )
    if len(tasks) != len(ids):
        raise HTTPException(
            404, "선택한 할 일을 찾을 수 없습니다. 목록을 다시 확인해 주세요."
        )
    return tasks


def planning_minutes(task):
    if task.schedule_type == "fixed":
        if not task.earliest_start or not task.latest_end:
            return None
        seconds = (utc(task.latest_end) - utc(task.earliest_start)).total_seconds()
        return int(seconds // 60) if seconds > 0 and seconds % 60 == 0 else None
    return task.estimated_minutes


def replan_reason(task, events):
    if task.is_completed:
        return "완료한 할 일은 시간을 다시 정할 수 없어요."
    if task.recurrence or task.series_id:
        return "반복 일정은 일정 상세에서 회차 또는 반복 시간을 수정해 주세요."
    if task.schedule_type == "fixed" and (
        not task.earliest_start or not task.latest_end or utc(task.earliest_start) <= now()
    ):
        return "이미 시작했거나 저장된 시작·종료 시간을 확인할 수 없는 일정이에요."
    if any(not replaceable(event) for event in events):
        return "이미 시작했거나 별도 Google 내보내기로 보호된 시간이 있어요. 일정 상세에서 확인해 주세요."
    if task.schedule_type != "fixed" and not events:
        return "아직 저장한 시간이 없어요. ‘시간 미정 할 일’에서 추천받아 주세요."
    if not planning_minutes(task):
        return "소요시간을 설정하거나 시작·종료 시간을 분 단위로 확인해 주세요."
    return None


def replacement_blocks(state):
    return [*state.replacements, *[
        SimpleNamespace(id=t.id, task_id=t.id, start_at=t.earliest_start, end_at=t.latest_end)
        for t in state.fixed_replacements
    ]]


def merge(intervals):
    result = []
    for start, end in sorted(intervals):
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(end, result[-1][1]))
        else:
            result.append((start, end))
    return result


def subtract(free, busy):
    result = []
    for start, end in free:
        cursor = start
        for left, right in busy:
            if right <= cursor:
                continue
            if left >= end:
                break
            if left > cursor:
                result.append((cursor, min(left, end)))
            cursor = max(cursor, right)
            if cursor >= end:
                break
        if cursor < end:
            result.append((cursor, end))
    return result


def working_windows(request, profile=None):
    try:
        first = request.start_at.astimezone(SEOUL).date()
        last = request.end_at.astimezone(SEOUL).date()
        result = []
        for offset in range((last - first).days + 1):
            day = first + timedelta(days=offset)
            midnight = datetime.combine(day, time(), SEOUL).astimezone(UTC)
            if request.use_saved_availability:
                if profile is None:
                    raise HTTPException(409, "저장한 가능 시간을 다시 확인해 주세요.")
                windows = availability.intervals(profile, day)
            else:
                windows = [{"start_minutes": request.day_start_minutes, "end_minutes": request.day_end_minutes}] if day.weekday() in request.weekdays else []
            for window in windows:
                begin = max(request.start_at, midnight + timedelta(minutes=window["start_minutes"]))
                end = min(request.end_at, midnight + timedelta(minutes=window["end_minutes"]))
                if begin < end:
                    result.append((begin, end))
        return merge(result) if request.use_saved_availability else result
    except (ValueError, OverflowError):
        raise HTTPException(422, "작업 날짜 범위를 확인해 주세요.") from None


def external_busy(db, owner, request):
    bound = connection_binding(db, owner) if request.include_google else None
    details = {
        "google_state": "not_connected" if request.include_google else "excluded",
        "warnings": [],
        "blocked": False,
    }
    if not bound:
        return [], details, bound
    from app.api.routes.google_calendar import read_owned_calendar

    try:
        page = read_owned_calendar(owner, db, request.start_at, request.end_at)
        details["google_state"] = (
            "partial" if page.has_more or page.skipped_count else "checked"
        )
        if page.has_more or page.skipped_count:
            details["blocked"] = True
            details["warnings"].append(
                "구글 일정을 일부만 확인했습니다. 기간을 줄이거나 구글 제외를 선택한 뒤 다시 미리보기를 만들어 주세요."
            )
        intervals = []
        for item in page.events:
            if not item.busy or item.local_item_id is not None:
                continue
            try:
                start = item.start_at or datetime.combine(
                    item.start_date, time(), SEOUL
                ).astimezone(UTC)
                end = item.end_at or datetime.combine(
                    item.end_date, time(), SEOUL
                ).astimezone(UTC)
                intervals.append((utc(start), utc(end)))
            except (ValueError, TypeError, OverflowError):
                details["blocked"] = True
                details["warnings"].append(
                    "시간을 확인하지 못한 구글 일정이 있습니다. 기간을 줄여 다시 확인해 주세요."
                )
        return intervals, details, bound
    except HTTPException as error:
        if error.status_code in {401, 403}:
            raise
        details.update(google_state="unavailable", blocked=True)
        details["warnings"].append(
            "구글 일정을 확인하지 못했습니다. 연결 상태를 확인하거나 구글 제외를 선택한 뒤 다시 미리보기를 만들어 주세요."
        )
        return [], details, bound


def local_state(db, owner, request):
    tasks = selected_tasks(db, owner, request.task_ids)
    deadlines = {
        d.id: d
        for d in db.scalars(
            select(Deadline).where(
                Deadline.user_id == owner,
                Deadline.id.in_([t.deadline_id for t in tasks if t.deadline_id]),
            )
        )
    }
    placed_ids = set(
        db.scalars(
            select(ScheduledEvent.task_id)
            .where(
                ScheduledEvent.user_id == owner,
                ScheduledEvent.task_id.in_(request.task_ids),
                ScheduledEvent.status.in_(["approved", "synced"]),
            )
            .distinct()
        )
    )
    originals = []
    replacement_rows = []
    fixed_replacements = []
    replacement_incomplete = False
    if request.replace_existing:
        originals = list(
            db.scalars(
                select(ScheduledEvent)
                .where(
                    ScheduledEvent.user_id == owner,
                    ScheduledEvent.task_id.in_(request.task_ids),
                    ScheduledEvent.status.in_(["approved", "synced"]),
                )
                .order_by(ScheduledEvent.id)
                .limit(MAX_BLOCKS + 1)
            )
        )
        replacement_incomplete = len(originals) > MAX_BLOCKS
        if not replacement_incomplete:
            for task in tasks:
                rows = [e for e in originals if e.task_id == task.id]
                if replan_reason(task, rows) is None:
                    if rows:
                        replacement_rows.extend(rows)
                    elif task.schedule_type == "fixed":
                        fixed_replacements.append(task)
    replacement_ids = {e.id for e in replacement_rows}
    placed = exists().where(
        ScheduledEvent.task_id == Task.id, ScheduledEvent.user_id == owner
    )
    fixed = list(
        db.scalars(
            select(Task)
            .where(
                Task.user_id == owner,
                Task.schedule_type == "fixed",
                Task.id.not_in([t.id for t in fixed_replacements]),
                Task.earliest_start.is_not(None),
                Task.latest_end.is_not(None),
                Task.latest_end > Task.earliest_start,
                Task.earliest_start < request.end_at,
                or_(Task.latest_end > request.start_at, Task.recurrence.is_not(None)),
                ~placed,
            )
            .order_by(Task.id)
            .limit(MAX_ROWS + 1)
        )
    )
    events = list(
        db.execute(
            select(ScheduledEvent)
            .join(Task, Task.id == ScheduledEvent.task_id)
            .where(
                ScheduledEvent.user_id == owner,
                Task.user_id == owner,
                ScheduledEvent.status.in_(["approved", "synced"]),
                ScheduledEvent.id.not_in(replacement_ids),
                ScheduledEvent.start_at < request.end_at,
                ScheduledEvent.end_at > request.start_at,
            )
            .order_by(ScheduledEvent.id)
            .limit(MAX_ROWS + 1)
        ).scalars()
    )
    incomplete = (
        replacement_incomplete or len(fixed) > MAX_ROWS or len(events) > MAX_ROWS
    )
    busy = [(utc(e.start_at), utc(e.end_at)) for e in events[:MAX_ROWS]]
    for task in fixed[:MAX_ROWS]:
        try:
            dates = occurrences(
                task.earliest_start,
                task.latest_end,
                task.recurrence,
                request.start_at,
                request.end_at,
                MAX_ROWS + 1,
                excluded=task.excluded_starts,
            )
            incomplete = incomplete or len(dates) > MAX_ROWS
            busy.extend(merge(dates[:MAX_ROWS]))
        except (ValueError, OverflowError):
            incomplete = True
    sources = []
    limits = {}
    for task in tasks:
        deadline = deadlines.get(task.deadline_id)
        limit = min(
            request.end_at,
            utc(task.latest_end) if task.latest_end and not (request.replace_existing and task.schedule_type == "fixed") else request.end_at,
            utc(deadline.safe_due_at or deadline.due_at)
            if deadline
            else request.end_at,
        )
        begin = max(
            request.start_at,
            utc(task.earliest_start) if task.earliest_start and not (request.replace_existing and task.schedule_type == "fixed") else request.start_at,
        )
        limits[task.id] = (begin, limit)
        sources.append(
            {
                "id": str(task.id),
                "updated_at": stamp(task.updated_at),
                "title": task.title,
                "type": task.schedule_type,
                "stored_start": stamp(task.earliest_start),
                "stored_end": stamp(task.latest_end),
                "recurrence": task.recurrence,
                "series": str(task.series_id),
                "completed": task.is_completed,
                "minutes": task.estimated_minutes,
                "priority": task.priority,
                "begin": stamp(begin),
                "limit": stamp(limit),
                "placed": task.id in placed_ids,
                "deadline": str(task.deadline_id),
                "deadline_exists": bool(deadline),
            }
        )
    state = {
        "tasks": sources,
        "busy": [(stamp(a), stamp(b)) for a, b in merge(busy)],
        "incomplete": incomplete,
        "google_binding": connection_binding(db, owner)
        if request.include_google
        else None,
    }
    if request.use_saved_availability:
        state["availability"] = availability.read(db, owner)
    edges = dependencies.edges(db, owner)
    parents, finishes, dependency_state = dependencies.context(
        db, owner, tasks, placed_task_ids=placed_ids, rows=edges
    )
    successor_starts = dependencies.successor_starts(db, owner, request.task_ids, edges)
    if dependency_state:
        state["task_dependencies"] = dependency_state
    if successor_starts:
        state["reserved_successors"] = sorted(
            (str(parent), str(child), stamp(start))
            for parent, children in successor_starts.items() for child, start in children.items()
        )
    if request.replace_existing:
        state["replacement_deadlines"] = [
            {
                "id": str(d.id),
                "due_at": stamp(d.due_at),
                "safe_due_at": stamp(d.safe_due_at),
            }
            for d in sorted(deadlines.values(), key=lambda d: str(d.id))
        ]
        # All selected placements, including those outside the new period, must
        # remain identical until approval. Do not expose provider IDs in plans.
        state["replacement_snapshot"] = [
            {
                "id": str(e.id),
                "task_id": str(e.task_id),
                "start_at": stamp(e.start_at),
                "end_at": stamp(e.end_at),
                "status": e.status,
                "approved": e.is_user_approved,
                "legacy_google": bool(e.google_event_id),
                "updated_at": stamp(e.updated_at),
            }
            for e in originals
        ]
    digest = hashlib.sha256(
        json.dumps(state, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()
    return PlanningState(
        tasks=tasks, deadlines=deadlines, placed=placed_ids, limits=limits, busy=merge(busy),
        incomplete=incomplete, digest=digest, replacements=replacement_rows, parents=parents,
        finishes=finishes, successor_starts=successor_starts, fixed_replacements=fixed_replacements,
    )


def replaceable(event):
    return (
        event.status == "approved"
        and event.is_user_approved
        and not event.google_event_id
        and utc(event.start_at) > now()
    )


def plan_response(plan):
    return {
        "id": plan.id,
        "request": plan.request,
        "blocks": plan.blocks,
        "details": plan.details,
        "expires_at": plan.expires_at,
        "approved_at": plan.approved_at,
        "approved_event_ids": plan.approved_event_ids or [],
    }


def preview(db, owner, request):
    selected_tasks(
        db, owner, request.task_ids
    )  # Reject foreign references before any provider request.
    google_busy, details, bound = external_busy(db, owner, request)
    db.expire_all()
    sync.lock_owner(db, owner)
    state = local_state(db, owner, request)
    if state.incomplete:
        details["blocked"] = True
        details["warnings"].append(
            "기존 일정을 모두 확인하지 못했습니다. 조회 기간을 줄여 다시 미리보기를 만들어 주세요."
        )
    if request.include_google and bound != connection_binding(db, owner):
        details["blocked"] = True
        details["warnings"].append(
            "구글 연결이 바뀌었습니다. 다시 미리보기를 만들어 주세요."
        )
    moment = now()
    profile = availability.read(db, owner) if request.use_saved_availability else None
    available = [(max(a, moment), b) for a, b in working_windows(request, profile) if b > moment]
    free = subtract(available, merge([*state.busy, *google_busy]))
    plan = SchedulePlan(
        id=uuid.uuid4(),
        user_id=owner,
        # Old releases can still read this request. Replacement intent lives in
        # details; their old snapshot check rejects unapproved replacement plans.
        request=request.model_dump(mode="json", exclude={"replace_existing", "use_saved_availability"}),
        snapshot_hash=state.digest,
        blocks=[],
        details={},
        expires_at=moment + timedelta(minutes=15),
    )
    replacing = {e.task_id for e in replacement_blocks(state)}
    moving = replacing
    while True:
        blocks, skipped, summaries = propose_blocks(plan.id, request, state, free, replacing, moving)
        proposed_ids = {uuid.UUID(block["task_id"]) for block in blocks}
        # If a successor couldn't move, its original start is binding after all.
        # Each retry pins at least one more of the at most 20 selected tasks.
        if moving <= proposed_ids or all(
            datetime.fromisoformat(block["end_at"]) <= state.latest_finish(uuid.UUID(block["task_id"]), proposed_ids)
            for block in blocks
        ):
            break
        moving = moving & proposed_ids
    details.update(unplaced=skipped, tasks=summaries)
    if request.use_saved_availability:
        details["use_saved_availability"] = True
        details["availability_revision"] = profile["revision"]
    if request.replace_existing:
        details.update(
            replace_existing=True,
            replaced_blocks=[
                {
                    "id": str(e.id),
                    "task_id": str(e.task_id),
                    "title": next(t.title for t in state.tasks if t.id == e.task_id),
                    "start_at": stamp(e.start_at),
                    "end_at": stamp(e.end_at),
                }
                for e in sorted(
                    replacement_blocks(state), key=lambda e: (utc(e.start_at), str(e.id))
                )
            ],
        )
    plan.blocks, plan.details = blocks, details
    # Keep recent expired previews visible in history; the same 30-record cap applies.
    old_ids = list(
        db.scalars(
            select(SchedulePlan.id)
            .where(SchedulePlan.user_id == owner, SchedulePlan.approved_at.is_(None))
            .order_by(SchedulePlan.expires_at.desc(), SchedulePlan.id)
            .offset(29)
        )
    )
    if old_ids:
        db.execute(
            delete(SchedulePlan).where(
                SchedulePlan.user_id == owner, SchedulePlan.id.in_(old_ids)
            )
        )
    db.add(plan)
    db.commit()
    return plan_response(plan)


def propose_blocks(plan_id, request, state, free, replacing, moving):
    blocks, skipped, summaries = [], [], []
    finishes = state.finishes.copy()
    retained = {e.id: e for e in replacement_blocks(state)}
    ordered = dependencies.order(state.tasks, state.parents, lambda t: (state.latest_finish(t.id, moving), -t.priority, str(t.id)))
    for task in ordered:
        reason = None
        if (task.schedule_type != "flexible" and not (request.replace_existing and task.schedule_type == "fixed")) or task.recurrence or task.series_id:
            reason = "시간이 정해지지 않은 유동 작업만 자동 배치할 수 있습니다."
        elif task.is_completed:
            reason = "이미 완료한 할 일입니다."
        elif request.replace_existing and task.id not in replacing:
            reason = (
                "아직 시작하지 않은 확정 배치가 있는 유동 할 일만 재배치할 수 있습니다."
            )
        elif task.id in state.placed and not request.replace_existing:
            reason = "이미 확정된 배치가 있는 할 일입니다."
        elif not planning_minutes(task):
            reason = "소요시간을 입력해 주세요."
        elif task.deadline_id and task.deadline_id not in state.deadlines:
            reason = "연결된 마감일을 확인해 주세요."
        begin = state.limits[task.id][0]
        end = state.latest_finish(task.id, moving)
        if not reason and any(p not in finishes for p in state.parents.get(task.id, [])):
            reason = "먼저 할 작업을 함께 선택해 배치하거나, 해당 작업을 완료해 주세요."
        if not reason:
            begin = max([begin, *(finishes[p] for p in state.parents.get(task.id, []))])
        summaries.append(
            {
                "id": str(task.id),
                "title": task.title,
                "minutes": planning_minutes(task),
                "priority": task.priority,
                "limit": stamp(end),
                "uses_safety_deadline": bool(
                    task.deadline_id in state.deadlines
                    and state.deadlines[task.deadline_id].safe_due_at
                ),
            }
        )
        proposed = []
        remaining = planning_minutes(task) or 0
        if not reason:
            # Until each task has a complete replacement, retain other tasks'
            # old slots. An unplaceable task never loses its original times.
            task_free = subtract(
                free,
                merge(
                    [
                        (utc(e.start_at), utc(e.end_at))
                        for e in retained.values()
                        if e.task_id != task.id
                    ]
                ),
            )
            for left, right in task_free:
                at = max(left, begin)
                rounded = at.replace(second=0, microsecond=0)
                if at > rounded:
                    rounded += timedelta(minutes=1)
                at = rounded + timedelta(minutes=(-rounded.minute) % 5)
                finish = min(right, end)
                while at < finish and remaining:
                    if task.schedule_type == "fixed" and int((finish - at).total_seconds() // 60) < remaining:
                        break
                    minutes = min(
                        remaining if task.schedule_type == "fixed" else request.chunk_minutes,
                        remaining,
                        int((finish - at).total_seconds() // 60),
                    )
                    if minutes <= 0 or (minutes < 15 and remaining > minutes):
                        break
                    until = at + timedelta(minutes=minutes)
                    proposed.append((at, until))
                    remaining -= minutes
                    at = until
                    if len(proposed) + len(blocks) > MAX_BLOCKS:
                        reason = "배치 건수가 많습니다. 기간이나 선택한 할 일을 나누어 주세요."
                        break
                if remaining == 0 or reason:
                    break
            if remaining and not reason:
                reason = "가능 기간과 마감일 안에 소요시간 전체를 배치할 빈 시간이 부족합니다."
        if reason:
            skipped.append(
                {"task_id": str(task.id), "title": task.title, "reason": reason}
            )
            continue
        free = subtract(free, merge(proposed))
        finishes[task.id] = max(b for _, b in proposed)
        retained = {key: e for key, e in retained.items() if e.task_id != task.id}
        for a, b in proposed:
            blocks.append(
                {
                    "id": str(uuid.uuid5(plan_id, str(len(blocks)))),
                    "task_id": str(task.id),
                    "title": task.title,
                    "start_at": stamp(a),
                    "end_at": stamp(b),
                }
            )
    return blocks, skipped, summaries


def owned_plan(db, owner, identity, *, lock=False):
    query = (
        select(SchedulePlan)
        .where(SchedulePlan.id == identity, SchedulePlan.user_id == owner)
        .execution_options(populate_existing=True)
    )
    plan = db.scalar(query.with_for_update() if lock else query)
    if not plan:
        raise HTTPException(404, "미리보기를 찾을 수 없습니다. 새로 만들어 주세요.")
    return plan


def approve(db, owner, identity, payload):
    plan = owned_plan(db, owner, identity)
    if plan.approved_at:
        return plan_response(
            plan
        )  # Receipt survives event edits/deletion; never recreates them on retry.
    if utc(plan.expires_at) <= now():
        raise HTTPException(409, "미리보기 유효 시간이 지났습니다. 다시 만들어 주세요.")
    if plan.details["blocked"]:
        raise HTTPException(
            409,
            "일정을 전부 확인하지 못했습니다. 설정을 바꾸고 다시 미리보기를 만들어 주세요.",
        )
    request = PreviewInput.model_validate(
        {**plan.request, "replace_existing": bool(plan.details.get("replace_existing")),
         "use_saved_availability": bool(plan.details.get("use_saved_availability"))}
    )
    google_busy, details, bound = external_busy(db, owner, request)
    db.expire_all()
    sync.lock_owner(db, owner)
    plan = owned_plan(db, owner, identity, lock=True)
    if plan.approved_at:
        return plan_response(plan)
    if utc(plan.expires_at) <= now():
        raise HTTPException(409, "미리보기 유효 시간이 지났습니다. 다시 만들어 주세요.")
    state = local_state(db, owner, request)
    if state.digest != plan.snapshot_hash:
        raise HTTPException(
            409, "할 일이나 기존 일정이 변경됐습니다. 새 미리보기를 만들어 주세요."
        )
    if (
        plan.details["blocked"]
        or details["blocked"]
        or state.incomplete
        or (request.include_google and bound != connection_binding(db, owner))
    ):
        raise HTTPException(
            409,
            "일정을 전부 확인하지 못했습니다. 조회 기간이나 구글 포함 설정을 바꾸고 다시 미리보기를 만들어 주세요.",
        )
    expected = {block["id"]: block for block in plan.blocks}
    edited = {str(block.id): block for block in payload.blocks}
    if len(edited) != len(payload.blocks) or set(edited) - set(expected):
        raise HTTPException(422, "미리보기에 있는 배치만 한 번씩 선택해 주세요.")
    selected = {expected[key]["task_id"] for key in edited}
    if any(
        (block["task_id"] in selected) != (key in edited)
        for key, block in expected.items()
    ):
        raise HTTPException(
            422, "한 할 일의 배치는 모두 함께 선택하거나 제외해 주세요."
        )
    busy = list(state.busy)
    busy.extend(
        (utc(e.start_at), utc(e.end_at))
        for e in replacement_blocks(state)
        if str(e.task_id) not in selected
    )
    windows = working_windows(request, availability.read(db, owner) if request.use_saved_availability else None)
    intervals, saved = [], []
    moving_ids = {uuid.UUID(task_id) for task_id in selected}
    for key, block in edited.items():
        original = expected[key]
        start, end = utc(block.start_at), utc(block.end_at)
        task_id = uuid.UUID(original["task_id"])
        low, high = state.limits[task_id]
        if end > state.latest_finish(task_id, moving_ids) and end <= high:
            raise HTTPException(422, "이미 배치된 후행 작업이 시작되기 전에 선행 작업이 끝나도록 조정해 주세요.")
        if start < now():
            raise HTTPException(
                409,
                "제안한 시작 시간이 지났습니다. 시간을 뒤로 옮기거나 새 미리보기를 만들어 주세요.",
            )
        if (
            end - start
            != datetime.fromisoformat(original["end_at"])
            - datetime.fromisoformat(original["start_at"])
            or start < low
            or end > high
            or not any(a <= start < end <= b for a, b in windows)
        ):
            raise HTTPException(
                422,
                "배치 길이를 유지하고 작업 시간·가능 기간·마감일 안으로 옮겨 주세요.",
            )
        if any(start < b and end > a for a, b in [*busy, *google_busy, *intervals]):
            raise HTTPException(
                409,
                "새 배치가 기존 일정이나 다른 배치와 겹칩니다. 시간을 바꾸거나 다시 미리보기를 만들어 주세요.",
            )
        intervals.append((start, end))
        saved.append({**original, "start_at": stamp(start), "end_at": stamp(end)})
    by_id = {str(task.id): task for task in state.tasks}
    parents, finishes = state.parents, state.finishes
    for task_id in selected:
        finishes[uuid.UUID(task_id)] = max(datetime.fromisoformat(b["end_at"]) for b in saved if b["task_id"] == task_id)
    for task_id in selected:
        start = min(datetime.fromisoformat(b["start_at"]) for b in saved if b["task_id"] == task_id)
        if any(p not in finishes or start < finishes[p] for p in parents.get(uuid.UUID(task_id), [])):
            raise HTTPException(422, "먼저 할 작업을 모두 포함하고, 그 작업이 끝난 뒤에 배치해 주세요.")
    for task_id in selected:
        total = sum(
            (
                datetime.fromisoformat(b["end_at"])
                - datetime.fromisoformat(b["start_at"])
            ).total_seconds()
            for b in saved
            if b["task_id"] == task_id
        )
        if (
            total != planning_minutes(by_id[task_id]) * 60
            or (by_id[task_id].id in state.placed and not request.replace_existing)
            or (
                request.replace_existing
                and by_id[task_id].id not in {e.task_id for e in replacement_blocks(state)}
            )
        ):
            raise HTTPException(
                409,
                "소요시간이나 배치 상태가 달라졌습니다. 새로 미리보기를 만들어 주세요.",
            )
    for task_id in selected:
        task = by_id[task_id]
        if task.schedule_type == "fixed":
            blocks = [b for b in saved if b["task_id"] == task_id]
            if len(blocks) != 1:
                raise HTTPException(422, "시간이 정해진 일정은 나누지 않고 한 번에 옮겨 주세요.")
            task.estimated_minutes = planning_minutes(task)
            task.earliest_start = datetime.fromisoformat(blocks[0]["start_at"])
            task.latest_end = datetime.fromisoformat(blocks[0]["end_at"])
    for event in state.replacements:
        if str(event.task_id) in selected:
            if not replaceable(event):
                raise HTTPException(
                    409, "기존 배치가 시작됐습니다. 다시 미리보기를 만들어 주세요."
                )
            db.delete(event)
    for block in saved:
        db.add(
            ScheduledEvent(
                id=uuid.UUID(block["id"]),
                user_id=owner,
                task_id=uuid.UUID(block["task_id"]),
                start_at=datetime.fromisoformat(block["start_at"]),
                end_at=datetime.fromisoformat(block["end_at"]),
                status="approved",
                is_user_approved=True,
            )
        )
    db.flush()
    for task_id in selected:
        sync.enqueue_task(db, owner, uuid.UUID(task_id))
    plan.blocks = saved
    if request.replace_existing:
        plan.details = {
            **plan.details,
            "replaced_blocks": [
                block
                for block in plan.details.get("replaced_blocks", [])
                if block["task_id"] in selected
            ],
        }
    plan.approved_at = now()
    plan.approved_event_ids = [block["id"] for block in saved]
    db.commit()
    return plan_response(plan)
