import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.models.onboarding import LearningPath, LessonContent
from app.models.repo import Repo
from app.services import lesson_prep

MODULES = [
    {"id": "m1", "title": "Basics", "lessons": [{"id": "m1-l1", "title": "A"}, {"id": "m1-l2", "title": "B"}]},
    {"id": "m2", "title": "Flows", "lessons": [{"id": "m2-l1", "title": "C"}]},
]


@pytest.fixture
def job(monkeypatch, make_repo):
    """Runs prepare_all_lessons against fakes and records what it did."""
    repo = make_repo()
    path = SimpleNamespace(id=uuid.uuid4(), repo_id=repo.id, modules=MODULES)
    state = SimpleNamespace(
        repo=repo,
        path=path,
        path_exists=[True] * 10,  # one entry per "still current?" check
        already_prepared=set(),
        locked_elsewhere=set(),
        failing=set(),
        generated=[],
        db=MagicMock(),
        conn=MagicMock(),
    )

    def query(first, *rest):
        chain = MagicMock()
        if first is LearningPath:
            chain.filter.return_value.first.return_value = state.path
        elif first is Repo:
            chain.filter.return_value.first.return_value = state.repo
        elif first is LearningPath.id:
            chain.filter.return_value.first.side_effect = lambda: (path.id,) if state.path_exists.pop(0) else None
        elif first is LessonContent.id:
            def lookup(*criteria):
                lesson_id = criteria[1].right.value
                result = MagicMock()
                result.first.return_value = (uuid.uuid4(),) if lesson_id in state.already_prepared else None
                return result
            chain.filter.side_effect = lookup
        return chain

    state.db.query.side_effect = query
    state.conn.set.side_effect = lambda key, *a, **k: key.rsplit(":", 1)[1] not in state.locked_elsewhere

    def generate(db, repo, module, lesson):
        if lesson["id"] in state.failing:
            raise RuntimeError("AI service down")
        state.generated.append(lesson["id"])
        return {"explanation": f"about {lesson['id']}", "quiz": []}

    monkeypatch.setattr(lesson_prep, "SessionLocal", lambda: state.db)
    monkeypatch.setattr(lesson_prep, "redis_conn", state.conn)
    monkeypatch.setattr(lesson_prep.svc, "generate_lesson_content", generate)
    state.run = lambda: lesson_prep.prepare_all_lessons(str(path.id))
    return state


def saved_lessons(db):
    return [c.args[0].lesson_id for c in db.add.call_args_list if isinstance(c.args[0], LessonContent)]


def test_writes_every_lesson_in_curriculum_order(job):
    job.run()

    assert job.generated == ["m1-l1", "m1-l2", "m2-l1"]
    assert saved_lessons(job.db) == ["m1-l1", "m1-l2", "m2-l1"]
    job.conn.delete.assert_any_call(f"lessonprep:{job.path.id}")  # no longer "preparing"
    job.db.close.assert_called_once()


def test_skips_lessons_already_written_or_being_written_on_demand(job):
    job.already_prepared = {"m1-l1"}
    job.locked_elsewhere = {"m1-l2"}

    job.run()

    assert job.generated == ["m2-l1"]


def test_one_failed_lesson_does_not_stop_the_rest(job):
    job.failing = {"m1-l2"}

    job.run()

    assert saved_lessons(job.db) == ["m1-l1", "m2-l1"]
    job.db.rollback.assert_called_once()
    job.conn.delete.assert_any_call(f"lessongen:{job.path.id}:m1-l2")  # lock released after failure


def test_stops_when_path_is_regenerated_midway(job):
    job.path_exists = [True, False]

    job.run()

    assert job.generated == ["m1-l1"]
    job.conn.delete.assert_any_call(f"lessonprep:{job.path.id}")


def test_missing_path_is_a_no_op(job):
    job.path = None

    job.run()

    assert job.generated == []
    job.db.close.assert_called_once()


def test_enqueue_marks_path_as_preparing(monkeypatch):
    conn, queue = MagicMock(), MagicMock()
    monkeypatch.setattr(lesson_prep, "redis_conn", conn)
    monkeypatch.setattr(lesson_prep, "lesson_queue", queue)
    path_id = uuid.uuid4()

    lesson_prep.enqueue_lesson_prep(path_id)

    conn.set.assert_called_once_with(f"lessonprep:{path_id}", "1", ex=lesson_prep.PREPARING_TTL_SECONDS)
    queue.enqueue.assert_called_once()
    assert queue.enqueue.call_args.args == (lesson_prep.prepare_all_lessons, str(path_id))
