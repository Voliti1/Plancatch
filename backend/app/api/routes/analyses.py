"""Owned, revision-checked AI review; approval creates deadlines atomically."""
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.dependencies import CurrentUser, DatabaseSession
from app.api.routes.sources import get_owned_source
from app.models.analysis import Analysis
from app.models.deadline import Deadline
from app.models.task import Task
from app.schemas.analysis import (
    AnalysisRequest,
    AnalysisResponse,
    ApprovalRequest,
    AutoRegistrationRequest,
    DecisionRequest,
    ImageCorrectionRequest,
    ReviewRequest,
)
from app.schemas.google_reminders import GoogleReminders, default_reminders
from app.services import google_sync as sync
from app.services.ai_analysis import (
    MAX_INPUT,
    AIError,
    configured_model,
    content_hash,
    process_analysis,
    slots,
)
from app.services.deadline_safety import calculate_safe_due_at
from app.services.html_analysis import HTML_MODEL, matching_period
from app.services.image_analysis import IMAGE_CORRECTION_MODEL, process_file_analysis
from app.services.processing_recovery import INTERRUPTED, begin_processing
from app.services.source_images import file_hash
from app.services.url_deadlines import URL_MODEL

router = APIRouter(tags=["ai-analyses"])


def owned_analysis(analysis_id: uuid.UUID, user_id: uuid.UUID, db: DatabaseSession,
                   *, for_update: bool = True) -> Analysis:
    source_id = db.scalar(select(Analysis.source_id).where(
        Analysis.id == analysis_id, Analysis.user_id == user_id,
    ))
    if source_id is None:
        raise HTTPException(404, "Analysis not found")
    # Match source deletion's parent-before-child order, including cascade locks.
    get_owned_source(source_id, user_id, db, for_update=for_update)
    statement = select(Analysis).where(
        Analysis.id == analysis_id, Analysis.user_id == user_id,
    )
    if for_update:
        statement = statement.with_for_update()
    analysis = db.scalar(statement)
    if analysis is None:
        raise HTTPException(404, "Analysis not found")
    if analysis.reused_analysis_id is not None:
        if for_update:
            raise HTTPException(409, "Open the existing file review to make changes")
        analysis = db.scalar(select(Analysis).where(
            Analysis.id == analysis.reused_analysis_id, Analysis.source_id == source_id,
            Analysis.user_id == user_id, Analysis.reused_analysis_id.is_(None),
        ))
        if analysis is None:
            raise HTTPException(404, "Analysis not found")
    return analysis


def ensure_ready(analysis: Analysis, revision: int) -> None:
    if analysis.status != "ready":
        raise HTTPException(409, "Analysis is not awaiting review")
    if analysis.revision != revision:
        raise HTTPException(409, "Review changed; reload before retrying")


@router.post("/api/sources/{source_id}/ai-analyses", response_model=AnalysisResponse, status_code=202)
def start_analysis(source_id: uuid.UUID, payload: AnalysisRequest,
                   background_tasks: BackgroundTasks, current_user: CurrentUser,
                   db: DatabaseSession) -> Analysis:
    source = get_owned_source(source_id, current_user.id, db)
    if source.source_type in {"image", "pdf"}:
        from app.api.routes.images import start_file_analysis
        return start_file_analysis(source, payload, db, background_tasks)
    if source.processing_status != "extracted" or not source.extracted_text:
        raise HTTPException(409, "Extract source text first")
    snapshot_hash = content_hash(source.extracted_text)
    if payload.input_hash is not None and payload.input_hash != snapshot_hash:
        raise HTTPException(409, "Source changed; confirm the source again")
    if source.source_type != "url" and not payload.allow_external_ai:
        raise HTTPException(422, "External AI consent is required for text analysis")
    if source.source_type != "url" and len(source.extracted_text) > MAX_INPUT:
        raise HTTPException(422, "AI input exceeds 40000 characters; split the source")
    if payload.reuse_existing:
        # get_owned_source holds the source row lock, including concurrent refreshes.
        previous = select(Analysis).where(
            Analysis.source_id == source.id, Analysis.user_id == current_user.id,
            Analysis.input_hash == snapshot_hash,
            Analysis.error_message.is_distinct_from(INTERRUPTED),
        )
        if source.source_type == "url":
            previous = previous.where(Analysis.model.in_([HTML_MODEL, URL_MODEL]))
        existing = db.scalar(previous.order_by(Analysis.created_at.desc(), Analysis.id.desc()).limit(1))
        if existing is not None:
            return existing  # Viewing any previous result never starts another AI request.
    if db.scalar(select(Analysis.id).where(Analysis.source_id == source.id,
                                         Analysis.status == "processing")) is not None:
        raise HTTPException(409, "Source analysis is already processing")
    try:
        model = ((HTML_MODEL if matching_period(source.extracted_text, source.original_url)
                  is not None else URL_MODEL) if source.source_type == "url" else configured_model())
    except AIError as exc:
        raise HTTPException(503, str(exc)) from exc
    if not slots.acquire(blocking=False):
        raise HTTPException(429, "AI capacity reached; retry later")
    try:
        analysis = Analysis(user_id=current_user.id, source_id=source.id,
                            input_text=source.extracted_text,
                            input_hash=content_hash(source.extracted_text), model=model)
        run_id = begin_processing(analysis)
        db.add(analysis)
        db.commit()
        db.refresh(analysis)
        background_tasks.add_task(process_analysis, analysis.id, db.get_bind(), run_id)
    except IntegrityError as exc:
        db.rollback()
        slots.release()
        raise HTTPException(409, "Source analysis is already processing") from exc
    except Exception:
        db.rollback()
        slots.release()
        raise
    return analysis


@router.get("/api/sources/{source_id}/ai-analyses", response_model=list[AnalysisResponse])
def list_analyses(source_id: uuid.UUID, current_user: CurrentUser, db: DatabaseSession,
                  limit: Annotated[int, Query(ge=1, le=30)] = 10,
                  offset: Annotated[int, Query(ge=0)] = 0) -> list[Analysis]:
    get_owned_source(source_id, current_user.id, db, for_update=False)
    return list(db.scalars(select(Analysis).where(
        Analysis.source_id == source_id, Analysis.user_id == current_user.id, Analysis.reused_analysis_id.is_(None),
    ).order_by(Analysis.created_at.desc(), Analysis.id).limit(limit).offset(offset)))


@router.get("/api/ai-analyses/{analysis_id}", response_model=AnalysisResponse)
def read_analysis(analysis_id: uuid.UUID, current_user: CurrentUser, db: DatabaseSession) -> Analysis:
    return owned_analysis(analysis_id, current_user.id, db, for_update=False)


@router.post("/api/ai-analyses/{analysis_id}/correct-image-text",
             response_model=AnalysisResponse, status_code=202)
def correct_image_text(
    analysis_id: uuid.UUID, payload: ImageCorrectionRequest, background_tasks: BackgroundTasks,
    current_user: CurrentUser, db: DatabaseSession,
) -> Analysis:
    previous = owned_analysis(analysis_id, current_user.id, db)
    ensure_ready(previous, payload.revision)
    source = get_owned_source(previous.source_id, current_user.id, db)
    if source.source_type != "image" or not previous.model.startswith("image:"):
        raise HTTPException(422, "image_correction_requires_image")
    if not payload.allow_external_ai:
        raise HTTPException(422, "image_correction_consent_required")
    if not previous.input_text.strip() or payload.corrected_text == previous.input_text.strip():
        raise HTTPException(422, "image_correction_unchanged")
    digest = file_hash(source.storage_key, "image")
    if not digest or digest != previous.input_hash:
        raise HTTPException(409, "Source changed; confirm the source again")
    # An identical retry after a lost response must reuse the same analysis.
    existing = db.scalar(select(Analysis).where(
        Analysis.source_id == source.id, Analysis.user_id == current_user.id,
        Analysis.input_hash == digest, Analysis.model == IMAGE_CORRECTION_MODEL,
        Analysis.input_text == payload.corrected_text,
        (Analysis.status == "processing") |
        (Analysis.status.in_(("ready", "approved")) & (Analysis.input_text == source.extracted_text)),
    ).order_by(Analysis.created_at.desc(), Analysis.id.desc()).limit(1))
    if existing is not None:
        return existing
    if source.processing_status == "processing":
        raise HTTPException(409, "Source analysis is already processing")
    if source.processing_status != "extracted" or source.extracted_text != previous.input_text:
        raise HTTPException(409, "Source changed; confirm the source again")
    try:
        model = configured_model()
    except AIError as exc:
        raise HTTPException(503, str(exc)) from exc
    if not slots.acquire(blocking=False):
        raise HTTPException(429, "AI capacity reached; retry later")
    try:
        analysis = Analysis(
            user_id=current_user.id, source_id=source.id, input_text=payload.corrected_text,
            input_hash=digest, model=IMAGE_CORRECTION_MODEL,
        )
        run_id = begin_processing(analysis)
        begin_processing(source, run_id)
        source.processing_status = "processing"
        source.error_message = None
        db.add(analysis)
        db.commit()
        db.refresh(analysis)
    except IntegrityError as exc:
        db.rollback()
        slots.release()
        raise HTTPException(409, "Source analysis is already processing") from exc
    except Exception:
        db.rollback()
        slots.release()
        raise
    background_tasks.add_task(
        process_file_analysis, analysis.id, db.get_bind(), True, run_id, correction_model=model,
    )
    return analysis


@router.post("/api/ai-analyses/{analysis_id}/recover-html", response_model=AnalysisResponse,
             status_code=202)
def recover_html(analysis_id: uuid.UUID, background_tasks: BackgroundTasks,
                 current_user: CurrentUser, db: DatabaseSession) -> Analysis:
    """Keep the failed record; create a fresh local-only review of the same source."""
    previous = owned_analysis(analysis_id, current_user.id, db)
    if previous.status != "failed":
        raise HTTPException(409, "Only failed URL analyses can be recovered")
    source = get_owned_source(previous.source_id, current_user.id, db)
    if source.source_type != "url":
        raise HTTPException(422, "HTML recovery requires a URL source")
    if content_hash(source.extracted_text or "") != previous.input_hash:
        raise HTTPException(409, "Source changed; extract and analyze it again")
    existing = db.scalar(select(Analysis).where(
        Analysis.source_id == source.id, Analysis.user_id == current_user.id,
        Analysis.input_hash == previous.input_hash,
        Analysis.model.in_([HTML_MODEL, URL_MODEL]),
        Analysis.status.in_(["processing", "ready", "approved"]),
        Analysis.id != previous.id,
    ).order_by(Analysis.created_at.desc()).limit(1))
    if existing is not None:
        return existing
    return start_analysis(source.id, AnalysisRequest(), background_tasks, current_user, db)


@router.patch("/api/ai-analyses/{analysis_id}", response_model=AnalysisResponse)
def review_analysis(analysis_id: uuid.UUID, payload: ReviewRequest,
                    current_user: CurrentUser, db: DatabaseSession) -> Analysis:
    analysis = owned_analysis(analysis_id, current_user.id, db)
    ensure_ready(analysis, payload.revision)
    originals = {item["id"]: item for item in analysis.candidates}
    if {str(item.id) for item in payload.candidates} != set(originals):
        raise HTTPException(422, "Include all candidate IDs; use selected=false to exclude")
    # Older clients omit the additive buffer field; preserve any saved setting.
    candidates = []
    for item in payload.candidates:
        changes = item.model_dump(mode="json")
        for optional_field in (
            "safety_buffer_minutes", "entry_kind", "start_at", "end_at", "duration_minutes",
        ):
            if optional_field not in item.model_fields_set:
                changes.pop(optional_field)
        merged = dict(originals[str(item.id)], **changes)
        if merged.get("entry_kind") == "event":
            start_raw, end_raw = merged.get("start_at"), merged.get("end_at")
            if start_raw and end_raw:
                start_dt, end_dt = datetime.fromisoformat(start_raw), datetime.fromisoformat(end_raw)
                if end_dt <= start_dt:
                    raise HTTPException(422, "종료 시간은 시작 시간보다 뒤여야 합니다.")
                merged["duration_minutes"] = max(1, int((end_dt - start_dt).total_seconds() // 60))
            if start_raw:
                merged["due_at"] = start_raw
        candidates.append(merged)
    try:
        for item in candidates:
            if item["due_at"] is not None:
                calculate_safe_due_at(datetime.fromisoformat(item["due_at"]), item.get("safety_buffer_minutes"))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    analysis.candidates = candidates
    analysis.revision += 1
    db.commit()
    db.refresh(analysis)
    return analysis


@router.post("/api/ai-analyses/{analysis_id}/approve", response_model=AnalysisResponse)
def approve_analysis(analysis_id: uuid.UUID, payload: ApprovalRequest,
                     current_user: CurrentUser, db: DatabaseSession) -> Analysis:
    sync.lock_owner(db, current_user.id)
    analysis = owned_analysis(analysis_id, current_user.id, db)
    if analysis.status == "approved":
        return analysis  # Idempotent retry; no duplicate deadlines.
    ensure_ready(analysis, payload.revision)
    return create_approved_deadlines(analysis, current_user, db, payload.google_reminders)


def create_approved_deadlines(analysis: Analysis, current_user: CurrentUser,
                              db: DatabaseSession, reminders: GoogleReminders) -> Analysis:
    source = get_owned_source(analysis.source_id, current_user.id, db)
    is_file = source.source_type in {"image", "pdf"}
    snapshot_hash = (file_hash(source.storage_key, source.source_type) if is_file
                     else content_hash(source.extracted_text or ""))
    if (source.processing_status != "extracted" or not source.extracted_text
            or snapshot_hash != analysis.input_hash
            or (is_file and source.extracted_text != analysis.input_text)):
        raise HTTPException(409, "Source changed; extract and analyze it again")
    selected = [item for item in analysis.candidates if item["selected"]]
    if not selected:
        raise HTTPException(422, "Select at least one candidate with an explicit deadline")
    for item in selected:
        if item.get("entry_kind") == "event":
            if not item.get("start_at") or not item.get("end_at"):
                raise HTTPException(422, "Select at least one candidate with explicit start and end times")
            if datetime.fromisoformat(item["end_at"]) <= datetime.fromisoformat(item["start_at"]):
                raise HTTPException(422, "종료 시간은 시작 시간보다 뒤여야 합니다.")
        elif item["due_at"] is None:
            raise HTTPException(422, "Select at least one candidate with an explicit deadline")
    try:
        for item in selected:
            if item.get("entry_kind") != "event":
                calculate_safe_due_at(datetime.fromisoformat(item["due_at"]), item.get("safety_buffer_minutes"))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    ids = []
    task_id_by_candidate: dict[str, str] = {}
    for item in selected:
        if item.get("entry_kind") == "event":
            start_dt = datetime.fromisoformat(item["start_at"]).astimezone(UTC)
            end_dt = datetime.fromisoformat(item["end_at"]).astimezone(UTC)
            duration = item.get("duration_minutes") or max(1, int((end_dt - start_dt).total_seconds() // 60))
            task = Task(
                user_id=current_user.id,
                title=item["title"],
                description=item["description"],
                schedule_type="fixed",
                earliest_start=start_dt,
                latest_end=end_dt,
                estimated_minutes=max(1, int(duration)),
                google_reminders=reminders.model_dump(),
            )
            db.add(task)
            db.flush()
            sync.enqueue_task(db, current_user.id, task.id)
            task_id_by_candidate[str(item["id"])] = str(task.id)
        else:
            deadline = Deadline(user_id=current_user.id, source_id=source.id,
                                title=item["title"], due_at=datetime.fromisoformat(item["due_at"]).astimezone(UTC),
                                description=item["description"], confidence=item["confidence"],
                                evidence_text=item["evidence_text"], is_confirmed=True,
                                google_reminders=reminders.model_dump(),
                                safety_buffer_minutes=item.get("safety_buffer_minutes"))
            db.add(deadline)
            db.flush()
            sync.enqueue_deadline(db, current_user.id, deadline.id)
            ids.append(str(deadline.id))
    if task_id_by_candidate:
        analysis.candidates = [
            dict(candidate, approved_task_id=task_id_by_candidate[str(candidate["id"])])
            if str(candidate["id"]) in task_id_by_candidate else candidate
            for candidate in analysis.candidates
        ]
    analysis.approved_deadline_ids = ids
    analysis.status = "approved"
    db.commit()
    db.refresh(analysis)
    return analysis


@router.post("/api/ai-analyses/{analysis_id}/auto-register", response_model=AnalysisResponse)
def auto_register_analysis(analysis_id: uuid.UUID, payload: AutoRegistrationRequest,
                           current_user: CurrentUser, db: DatabaseSession) -> Analysis:
    sync.lock_owner(db, current_user.id)
    analysis = owned_analysis(analysis_id, current_user.id, db)
    if analysis.status == "approved":
        return analysis  # Recover a lost success response without creating another deadline.
    ensure_ready(analysis, payload.revision)
    source = get_owned_source(analysis.source_id, current_user.id, db)
    if source.source_type in {"url", "image", "pdf"}:
        raise HTTPException(422, f"{source.source_type}_registration_requires_review")
    # Never arbitrarily choose among dates, infer a missing date, or auto-approve a manual edit.
    if (analysis.revision != 1 or analysis.warnings or len(analysis.candidates) != 1
            or not analysis.candidates[0]["selected"] or analysis.candidates[0]["due_at"] is None):
        raise HTTPException(422, "auto_registration_requires_review")
    source = get_owned_source(analysis.source_id, current_user.id, db)
    if source.title != payload.title:
        raise HTTPException(409, "Source changed; confirm the registration title again")
    analysis.candidates = [dict(analysis.candidates[0], title=payload.title)]
    analysis.revision += 1
    # Title replacement and deadline creation share one transaction and the analysis row lock.
    return create_approved_deadlines(analysis, current_user, db, default_reminders())


@router.post("/api/ai-analyses/{analysis_id}/reject", response_model=AnalysisResponse)
def reject_analysis(analysis_id: uuid.UUID, payload: DecisionRequest,
                    current_user: CurrentUser, db: DatabaseSession) -> Analysis:
    analysis = owned_analysis(analysis_id, current_user.id, db)
    ensure_ready(analysis, payload.revision)
    analysis.status = "rejected"
    db.commit()
    db.refresh(analysis)
    return analysis
