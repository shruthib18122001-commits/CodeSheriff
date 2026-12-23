"""
Writes every lesson of a newly generated learning path in the background,
so learners don't wait on the AI the first time they open each lesson.

POST /api/onboarding/{repo_id}/path/generate saves the outline and calls
enqueue_lesson_prep(); the RQ worker then runs prepare_all_lessons(),
which generates lessons one at a time in curriculum order and saves each
as soon as it's ready.

It shares the per-lesson lock with GET .../lessons/{lesson_id}, which
still generates on demand: if someone opens a lesson the job hasn't
reached yet, whichever starts first writes it and the other skips it.
A lesson that fails here (e.g. the AI service is down) is simply left
for that on-demand path to retry when it's opened.
"""
from __future__ import annotations

import logging

from redis import Redis
from rq import Queue
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.onboarding import LearningPath, LessonContent
from app.models.repo import Repo
from app.services import ai_log
from app.services import onboarding as svc

logger = logging.getLogger(__name__)

QUEUE_NAME = "lessons"
LOCK_SECONDS = 600  # same as api/onboarding.py GENERATION_LOCK_SECONDS
# How long a path counts as "preparing" if the job dies without cleaning
# up. Refreshed before each lesson, so it only needs to outlast one.
PREPARING_TTL_SECONDS = 1800
JOB_TIMEOUT_SECONDS = 3 * 3600

redis_conn = Redis.from_url(settings.redis_url)
lesson_queue = Queue(QUEUE_NAME, connection=redis_conn)


def lesson_lock_key(path_id, lesson_id: str) -> str:
    return f"lessongen:{path_id}:{lesson_id}"


def _preparing_key(path_id) -> str:
    return f"lessonprep:{path_id}"


def enqueue_lesson_prep(path_id) -> None:
    redis_conn.set(_preparing_key(path_id), "1", ex=PREPARING_TTL_SECONDS)
    lesson_queue.enqueue(prepare_all_lessons, str(path_id), job_timeout=JOB_TIMEOUT_SECONDS)


def is_preparing(path_id) -> bool:
    """True while the background job for this path is queued or running."""
    try:
        return bool(redis_conn.exists(_preparing_key(path_id)))
    except Exception:
        logger.exception("Could not read lesson-prep status for path %s", path_id)
        return False


def prepare_all_lessons(path_id: str) -> None:
    """RQ job entry point. Never raises: failures are logged per lesson."""
    db = SessionLocal()
    try:
        path = db.query(LearningPath).filter(LearningPath.id == path_id).first()
        repo = db.query(Repo).filter(Repo.id == path.repo_id).first() if path else None
        if path is None or repo is None:
            return

        for module in list(path.modules or []):
            for lesson in list(module.get("lessons") or []):
                # Stop if the path was regenerated or deleted meanwhile.
                if db.query(LearningPath.id).filter(LearningPath.id == path_id).first() is None:
                    return
                redis_conn.expire(_preparing_key(path_id), PREPARING_TTL_SECONDS)
                _prepare_lesson(db, repo, path_id, module, lesson)
    except Exception:
        logger.exception("Lesson preparation failed for path %s", path_id)
    finally:
        try:
            redis_conn.delete(_preparing_key(path_id))
        except Exception:
            logger.exception("Could not clear lesson-prep status for path %s", path_id)
        db.close()


def _prepare_lesson(db, repo: Repo, path_id, module: dict, lesson: dict) -> None:
    lesson_id = lesson.get("id")
    if not lesson_id:
        return
    already = (
        db.query(LessonContent.id)
        .filter(LessonContent.path_id == path_id, LessonContent.lesson_id == lesson_id)
        .first()
    )
    if already is not None:
        return

    key = lesson_lock_key(path_id, lesson_id)
    if not redis_conn.set(key, "1", nx=True, ex=LOCK_SECONDS):
        return  # someone opened it and is generating it right now
    try:
        with ai_log.tagged("lesson_prep", repo_id=repo.id):
            content = svc.generate_lesson_content(db, repo, module, lesson)
        db.add(LessonContent(path_id=path_id, lesson_id=lesson_id, content=content))
        db.commit()
        logger.info("Prepared lesson %s of path %s", lesson_id, path_id)
    except IntegrityError:
        db.rollback()  # written by an on-demand open meanwhile, or the path was deleted
    except Exception:
        db.rollback()
        logger.exception("Could not prepare lesson %s of path %s; it will be generated when opened", lesson_id, path_id)
    finally:
        redis_conn.delete(key)
