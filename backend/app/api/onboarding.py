"""
Onboarding / training API.

Learner-facing (owner or joined learner):
  GET  /{repo_id}/path                        curriculum + the caller's progress
  POST /{repo_id}/path/generate               create it (owner may also regenerate)
  GET  /{repo_id}/lessons/{lesson_id}         lesson content (generated lazily, cached)
  POST /{repo_id}/lessons/{lesson_id}/quiz    grade a quiz attempt
  POST /{repo_id}/lessons/{lesson_id}/progress  mark complete / incomplete
  POST /join                                  join a repo with an invite code
  DELETE /{repo_id}/membership                leave a joined repo

Mentor-facing (owner only):
  GET    /{repo_id}/team                      each learner's progress + their questions
  POST   /{repo_id}/invite                    create / rotate the invite code
  DELETE /{repo_id}/invite                    disable invites
  PUT    /{repo_id}/notes                     edit the team's onboarding notes
"""
from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from redis import Redis
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.repos import RepoResponse, _to_response
from app.core.access import get_accessible_repo, get_owned_repo, repo_role
from app.core.config import settings
from app.core.deps import get_current_user
from app.db.session import get_db
from app.models.onboarding import LearningPath, LessonContent, LessonProgress, RepoMember
from app.models.query_history import QueryHistory
from app.models.repo import IndexStatus, Repo
from app.models.user import User, display_name
from app.services import ai_log, lesson_prep
from app.services import onboarding as svc

logger = logging.getLogger(__name__)
router = APIRouter()

redis_conn = Redis.from_url(settings.redis_url)
# Longer than one generation can take (3 attempts x onboarding.GENERATION_TIMEOUT_SECONDS).
GENERATION_LOCK_SECONDS = 600
MAX_NOTES_LENGTH = 8000


# --- Schemas ---------------------------------------------------------------

class LessonSummary(BaseModel):
    id: str
    title: str
    summary: str = ""
    objectives: list[str] = []
    key_files: list[str] = []
    exercise: str = ""
    completed: bool = False
    quiz_score: Optional[int] = None
    quiz_total: Optional[int] = None
    # False while the lesson's explanation + quiz haven't been written yet.
    prepared: bool = True


class ModuleSummary(BaseModel):
    id: str
    title: str
    summary: str = ""
    lessons: list[LessonSummary]


class PathBody(BaseModel):
    id: uuid.UUID
    overview: str
    generated_at: Optional[datetime] = None
    commit_sha: Optional[str] = None
    modules: list[ModuleSummary]


class PathResponse(BaseModel):
    status: str  # "ready" | "not_generated"
    role: str
    repo_status: str
    notes: Optional[str] = None
    can_generate: bool
    path: Optional[PathBody] = None
    completed_count: int = 0
    lesson_count: int = 0
    prepared_count: int = 0
    # True while the background job is still writing lessons.
    preparing: bool = False


class QuizQuestion(BaseModel):
    question: str
    options: list[str]


class SourceRef(BaseModel):
    file_path: str
    start_line: int
    end_line: int
    symbol_name: Optional[str] = None


class LessonResponse(BaseModel):
    lesson: LessonSummary
    module_title: str
    explanation: str
    key_points: list[str]
    quiz: list[QuizQuestion]
    sources: list[SourceRef]


class QuizSubmission(BaseModel):
    answers: list[Optional[int]] = Field(max_length=20)


class QuizResult(BaseModel):
    correct: bool
    selected_index: Optional[int] = None
    answer_index: int
    explanation: str = ""


class QuizResponse(BaseModel):
    score: int
    total: int
    passed: bool
    best_score: int
    completed: bool
    results: list[QuizResult]


class ProgressUpdate(BaseModel):
    completed: bool


class JoinRequest(BaseModel):
    invite_code: str = Field(min_length=4, max_length=32)


class NotesUpdate(BaseModel):
    notes: str = Field(max_length=MAX_NOTES_LENGTH)


class InviteResponse(BaseModel):
    invite_code: Optional[str] = None


class MemberProgress(BaseModel):
    user_id: uuid.UUID
    username: str
    avatar_url: Optional[str] = None
    joined_at: Optional[datetime] = None
    completed_count: int
    lesson_count: int
    quiz_score: int
    quiz_total: int
    questions_asked: int
    last_active: Optional[datetime] = None


class LessonStat(BaseModel):
    lesson_id: str
    title: str
    completed_count: int
    attempts: int
    average_score_pct: Optional[float] = None


class RecentQuestion(BaseModel):
    username: str
    question: str
    created_at: Optional[datetime] = None


class TeamResponse(BaseModel):
    invite_code: Optional[str] = None
    notes: Optional[str] = None
    repo_status: str
    has_path: bool
    lesson_count: int
    members: list[MemberProgress]
    lesson_stats: list[LessonStat]
    recent_questions: list[RecentQuestion]


# --- Helpers ---------------------------------------------------------------

def _status_value(repo: Repo) -> str:
    return repo.index_status.value if isinstance(repo.index_status, IndexStatus) else str(repo.index_status)


def _get_path(db: Session, repo: Repo) -> Optional[LearningPath]:
    return db.query(LearningPath).filter(LearningPath.repo_id == repo.id).first()


def _require_path(db: Session, repo: Repo) -> LearningPath:
    path = _get_path(db, repo)
    if path is None:
        raise HTTPException(status_code=404, detail="No learning path has been generated for this repo yet")
    return path


def _require_lesson(path: LearningPath, lesson_id: str) -> tuple[dict, dict]:
    found = svc.find_lesson(path.modules, lesson_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Lesson not found")
    return found


def _progress_row(db: Session, path: LearningPath, user: User, lesson_id: str) -> Optional[LessonProgress]:
    return (
        db.query(LessonProgress)
        .filter(
            LessonProgress.path_id == path.id,
            LessonProgress.user_id == user.id,
            LessonProgress.lesson_id == lesson_id,
        )
        .first()
    )


def _get_or_create_progress(db: Session, path: LearningPath, user: User, lesson_id: str) -> LessonProgress:
    row = _progress_row(db, path, user, lesson_id)
    if row is None:
        row = LessonProgress(path_id=path.id, user_id=user.id, lesson_id=lesson_id, quiz_attempts=0)
        db.add(row)
    return row


def _lesson_summary(lesson: dict, progress: Optional[LessonProgress]) -> LessonSummary:
    return LessonSummary(
        **{k: lesson.get(k) for k in ("id", "title", "summary", "objectives", "key_files", "exercise") if lesson.get(k) is not None},
        completed=bool(progress and progress.completed_at),
        quiz_score=progress.quiz_score if progress else None,
        quiz_total=progress.quiz_total if progress else None,
    )


def _acquire_lock(key: str) -> bool:
    try:
        return bool(redis_conn.set(key, "1", nx=True, ex=GENERATION_LOCK_SECONDS))
    except Exception:
        # Redis down shouldn't block generation; worst case two requests race.
        logger.exception("Could not acquire generation lock %s", key)
        return True


def _release_lock(key: str) -> None:
    try:
        redis_conn.delete(key)
    except Exception:
        logger.exception("Could not release generation lock %s", key)


def _build_path_response(db: Session, repo: Repo, user: User) -> PathResponse:
    role = repo_role(repo, user)
    path = _get_path(db, repo)
    repo_ready = repo.index_status == IndexStatus.ready
    if path is None:
        return PathResponse(
            status="not_generated",
            role=role,
            repo_status=_status_value(repo),
            notes=repo.onboarding_notes,
            can_generate=repo_ready,
        )

    progress = {
        p.lesson_id: p
        for p in db.query(LessonProgress)
        .filter(LessonProgress.path_id == path.id, LessonProgress.user_id == user.id)
        .all()
    }
    prepared = {
        lesson_id
        for (lesson_id,) in db.query(LessonContent.lesson_id).filter(LessonContent.path_id == path.id).all()
    }
    modules = [
        ModuleSummary(
            id=m["id"],
            title=m.get("title", ""),
            summary=m.get("summary", ""),
            lessons=[
                _lesson_summary(lesson, progress.get(lesson["id"])).model_copy(
                    update={"prepared": lesson["id"] in prepared}
                )
                for lesson in m.get("lessons", [])
            ],
        )
        for m in path.modules
    ]
    ids = svc.lesson_ids(path.modules)
    completed = sum(1 for i in ids if progress.get(i) and progress[i].completed_at)
    prepared_count = sum(1 for i in ids if i in prepared)
    return PathResponse(
        status="ready",
        role=role,
        repo_status=_status_value(repo),
        notes=repo.onboarding_notes,
        can_generate=repo_ready and role == "owner",
        path=PathBody(
            id=path.id,
            overview=path.overview,
            generated_at=path.generated_at,
            commit_sha=path.commit_sha,
            modules=modules,
        ),
        completed_count=completed,
        lesson_count=len(ids),
        prepared_count=prepared_count,
        preparing=prepared_count < len(ids) and lesson_prep.is_preparing(path.id),
    )


# --- Learner endpoints -----------------------------------------------------

@router.get("/{repo_id}/path", response_model=PathResponse)
def get_learning_path(
    repo_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    repo = get_accessible_repo(repo_id, current_user, db)
    return _build_path_response(db, repo, current_user)


@router.post("/{repo_id}/path/generate", response_model=PathResponse)
def generate_learning_path(
    repo_id: uuid.UUID,
    force: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Creates the repo's curriculum. Anyone with access may create the first
    one; replacing an existing one (force=true) is owner-only because it
    resets every learner's progress on this repo.
    """
    repo = get_accessible_repo(repo_id, current_user, db)
    if repo.index_status != IndexStatus.ready:
        raise HTTPException(status_code=409, detail="Repo is not indexed yet")

    existing = _get_path(db, repo)
    if existing is not None:
        if not force:
            return _build_path_response(db, repo, current_user)
        if repo_role(repo, current_user) != "owner":
            raise HTTPException(status_code=403, detail="Only the repo owner can regenerate the learning path")

    lock_key = f"pathgen:{repo.id}"
    if not _acquire_lock(lock_key):
        raise HTTPException(status_code=409, detail="A learning path is already being generated. Try again in a minute.")
    try:
        try:
            with ai_log.tagged("learning_path", repo_id=repo.id, user_id=current_user.id):
                outline = svc.generate_learning_path(db, repo)
        except svc.CurriculumError as e:
            logger.warning("Learning path generation failed for repo %s: %s", repo.id, e)
            raise HTTPException(status_code=502, detail=f"Couldn't generate a learning path: {e}") from e
        except Exception as e:
            logger.exception("Learning path generation failed for repo %s", repo.id)
            raise HTTPException(status_code=502, detail="AI service is temporarily unavailable") from e

        if existing is not None:
            # Lesson content + progress cascade with the old path.
            db.delete(existing)
            db.flush()
        new_path = LearningPath(
            repo_id=repo.id,
            overview=outline["overview"],
            modules=outline["modules"],
            commit_sha=repo.last_indexed_commit_sha,
        )
        db.add(new_path)
        db.commit()
    finally:
        _release_lock(lock_key)

    # Write every lesson in the background so they're ready before anyone
    # opens them. If this fails, lessons are still generated when opened.
    try:
        lesson_prep.enqueue_lesson_prep(new_path.id)
    except Exception:
        logger.exception("Could not enqueue lesson preparation for repo %s", repo.id)

    return _build_path_response(db, repo, current_user)


@router.get("/{repo_id}/lessons/{lesson_id}", response_model=LessonResponse)
def get_lesson(
    repo_id: uuid.UUID,
    lesson_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    repo = get_accessible_repo(repo_id, current_user, db)
    path = _require_path(db, repo)
    module, lesson = _require_lesson(path, lesson_id)

    stored = (
        db.query(LessonContent)
        .filter(LessonContent.path_id == path.id, LessonContent.lesson_id == lesson_id)
        .first()
    )
    if stored is None:
        lock_key = lesson_prep.lesson_lock_key(path.id, lesson_id)
        if not _acquire_lock(lock_key):
            raise HTTPException(status_code=409, detail="This lesson is being prepared. Try again in a few seconds.")
        try:
            try:
                with ai_log.tagged("lesson", repo_id=repo.id, user_id=current_user.id):
                    content = svc.generate_lesson_content(db, repo, module, lesson)
            except svc.CurriculumError as e:
                raise HTTPException(status_code=502, detail=f"Couldn't prepare this lesson: {e}") from e
            except Exception as e:
                logger.exception("Lesson generation failed for repo %s lesson %s", repo.id, lesson_id)
                raise HTTPException(status_code=502, detail="AI service is temporarily unavailable") from e
            stored = LessonContent(path_id=path.id, lesson_id=lesson_id, content=content)
            db.add(stored)
            db.commit()
        finally:
            _release_lock(lock_key)

    content = stored.content
    progress = _progress_row(db, path, current_user, lesson_id)
    return LessonResponse(
        lesson=_lesson_summary(lesson, progress),
        module_title=module.get("title", ""),
        explanation=content.get("explanation", ""),
        key_points=content.get("key_points", []),
        quiz=[QuizQuestion(**q) for q in svc.public_quiz(content.get("quiz", []))],
        sources=[SourceRef(**s) for s in content.get("sources", [])],
    )


@router.post("/{repo_id}/lessons/{lesson_id}/quiz", response_model=QuizResponse)
def submit_quiz(
    repo_id: uuid.UUID,
    lesson_id: str,
    payload: QuizSubmission,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Grades server-side (answers never reach the browser before submit) and keeps the best score."""
    repo = get_accessible_repo(repo_id, current_user, db)
    path = _require_path(db, repo)
    _require_lesson(path, lesson_id)

    stored = (
        db.query(LessonContent)
        .filter(LessonContent.path_id == path.id, LessonContent.lesson_id == lesson_id)
        .first()
    )
    quiz = (stored.content or {}).get("quiz", []) if stored else []
    if not quiz:
        raise HTTPException(status_code=409, detail="This lesson has no quiz yet. Open the lesson first.")

    graded = svc.grade_quiz(quiz, payload.answers)
    passed = svc.is_passing(graded["score"], graded["total"])

    row = _get_or_create_progress(db, path, current_user, lesson_id)
    row.quiz_attempts = (row.quiz_attempts or 0) + 1
    if row.quiz_score is None or graded["score"] > row.quiz_score:
        row.quiz_score = graded["score"]
    row.quiz_total = graded["total"]
    if passed and row.completed_at is None:
        row.completed_at = datetime.utcnow()
    row.updated_at = datetime.utcnow()
    db.commit()

    return QuizResponse(
        score=graded["score"],
        total=graded["total"],
        passed=passed,
        best_score=row.quiz_score,
        completed=row.completed_at is not None,
        results=[QuizResult(**r) for r in graded["results"]],
    )


@router.post("/{repo_id}/lessons/{lesson_id}/progress", response_model=LessonSummary)
def update_progress(
    repo_id: uuid.UUID,
    lesson_id: str,
    payload: ProgressUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    repo = get_accessible_repo(repo_id, current_user, db)
    path = _require_path(db, repo)
    _, lesson = _require_lesson(path, lesson_id)

    row = _get_or_create_progress(db, path, current_user, lesson_id)
    row.completed_at = (row.completed_at or datetime.utcnow()) if payload.completed else None
    row.updated_at = datetime.utcnow()
    db.commit()
    return _lesson_summary(lesson, row)


@router.post("/join", response_model=RepoResponse)
def join_repo(
    payload: JoinRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    code = svc.normalize_invite_code(payload.invite_code)
    repo = db.query(Repo).filter(Repo.invite_code == code).first() if code else None
    if repo is None:
        raise HTTPException(status_code=404, detail="That invite code isn't valid. Ask your mentor for a new one.")
    if repo.owner_id == current_user.id:
        raise HTTPException(status_code=400, detail="You already own this repo")

    existing = (
        db.query(RepoMember)
        .filter(RepoMember.repo_id == repo.id, RepoMember.user_id == current_user.id)
        .first()
    )
    if existing is None:
        db.add(RepoMember(repo_id=repo.id, user_id=current_user.id, role="learner"))
        db.commit()
    return _to_response(repo, current_user)


@router.delete("/{repo_id}/membership")
def leave_repo(
    repo_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    member = (
        db.query(RepoMember)
        .filter(RepoMember.repo_id == repo_id, RepoMember.user_id == current_user.id)
        .first()
    )
    if member is None:
        raise HTTPException(status_code=404, detail="You haven't joined this repo")

    path = db.query(LearningPath).filter(LearningPath.repo_id == repo_id).first()
    if path is not None:
        db.query(LessonProgress).filter(
            LessonProgress.path_id == path.id, LessonProgress.user_id == current_user.id
        ).delete()
    db.delete(member)
    db.commit()
    return {"detail": "Left repo"}


# --- Mentor endpoints ------------------------------------------------------

@router.get("/{repo_id}/team", response_model=TeamResponse)
def get_team(
    repo_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    repo = get_owned_repo(repo_id, current_user, db)
    path = _get_path(db, repo)
    lessons = {lesson["id"]: lesson for m in (path.modules if path else []) for lesson in m.get("lessons", [])}

    members = (
        db.query(RepoMember, User)
        .join(User, User.id == RepoMember.user_id)
        .filter(RepoMember.repo_id == repo.id)
        .order_by(RepoMember.joined_at)
        .all()
    )
    member_ids = [u.id for _, u in members]

    progress_by_user: dict = defaultdict(list)
    if path is not None and member_ids:
        for p in (
            db.query(LessonProgress)
            .filter(LessonProgress.path_id == path.id, LessonProgress.user_id.in_(member_ids))
            .all()
        ):
            if p.lesson_id in lessons:
                progress_by_user[p.user_id].append(p)

    question_stats = {}
    recent: list[RecentQuestion] = []
    if member_ids:
        for user_id, count, last in (
            db.query(QueryHistory.user_id, func.count(QueryHistory.id), func.max(QueryHistory.created_at))
            .filter(QueryHistory.repo_id == repo.id, QueryHistory.user_id.in_(member_ids))
            .group_by(QueryHistory.user_id)
            .all()
        ):
            question_stats[user_id] = (count, last)
        recent = [
            RecentQuestion(username=display_name(u), question=q.question[:500], created_at=q.created_at)
            for q, u in (
                db.query(QueryHistory, User)
                .join(User, User.id == QueryHistory.user_id)
                .filter(QueryHistory.repo_id == repo.id, QueryHistory.user_id.in_(member_ids))
                .order_by(QueryHistory.created_at.desc())
                .limit(25)
                .all()
            )
        ]

    member_rows = []
    for m, u in members:
        rows = progress_by_user.get(u.id, [])
        asked, last_q = question_stats.get(u.id, (0, None))
        timestamps = [t for t in [last_q, *(r.updated_at for r in rows)] if t is not None]
        member_rows.append(MemberProgress(
            user_id=u.id,
            username=display_name(u),
            avatar_url=u.avatar_url,
            joined_at=m.joined_at,
            completed_count=sum(1 for r in rows if r.completed_at),
            lesson_count=len(lessons),
            quiz_score=sum(r.quiz_score or 0 for r in rows if r.quiz_total),
            quiz_total=sum(r.quiz_total or 0 for r in rows if r.quiz_total),
            questions_asked=asked,
            last_active=max(timestamps) if timestamps else None,
        ))

    all_rows = [r for rows in progress_by_user.values() for r in rows]
    lesson_stats = []
    for lesson_id, lesson in lessons.items():
        rows = [r for r in all_rows if r.lesson_id == lesson_id]
        scored = [r for r in rows if r.quiz_total]
        avg = (
            round(100 * sum(r.quiz_score or 0 for r in scored) / sum(r.quiz_total for r in scored), 1)
            if scored else None
        )
        lesson_stats.append(LessonStat(
            lesson_id=lesson_id,
            title=lesson.get("title", ""),
            completed_count=sum(1 for r in rows if r.completed_at),
            attempts=sum(r.quiz_attempts or 0 for r in rows),
            average_score_pct=avg,
        ))

    return TeamResponse(
        invite_code=repo.invite_code,
        notes=repo.onboarding_notes,
        repo_status=_status_value(repo),
        has_path=path is not None,
        lesson_count=len(lessons),
        members=member_rows,
        lesson_stats=lesson_stats,
        recent_questions=recent,
    )


@router.post("/{repo_id}/invite", response_model=InviteResponse)
def rotate_invite(
    repo_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Creates a new invite code (invalidating the old one). Existing members keep access."""
    repo = get_owned_repo(repo_id, current_user, db)
    for _ in range(5):
        code = svc.new_invite_code()
        if db.query(Repo).filter(Repo.invite_code == code).first() is None:
            repo.invite_code = code
            db.commit()
            return InviteResponse(invite_code=code)
    raise HTTPException(status_code=500, detail="Could not generate a unique invite code; try again")


@router.delete("/{repo_id}/invite", response_model=InviteResponse)
def disable_invite(
    repo_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    repo = get_owned_repo(repo_id, current_user, db)
    repo.invite_code = None
    db.commit()
    return InviteResponse(invite_code=None)


@router.put("/{repo_id}/notes")
def update_notes(
    repo_id: uuid.UUID,
    payload: NotesUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    repo = get_owned_repo(repo_id, current_user, db)
    repo.onboarding_notes = payload.notes.strip() or None
    db.commit()
    return {"notes": repo.onboarding_notes}
