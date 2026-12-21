import json
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.api import onboarding as api
from app.api import repos as repos_api
from app.models.onboarding import LearningPath, LessonContent, LessonProgress, RepoMember
from app.models.repo import IndexStatus, Repo
from app.services import lesson_prep
from app.services import onboarding as svc

FILES = {"app/main.py", "app/api/auth.py", "app/models/user.py"}

MODULES = [
    {
        "id": "m1",
        "title": "Basics",
        "summary": "",
        "lessons": [
            {"id": "m1-l1", "title": "Entry point", "summary": "s", "objectives": ["o"], "key_files": ["app/main.py"], "exercise": "e"},
            {"id": "m1-l2", "title": "Auth", "summary": "s", "objectives": [], "key_files": ["app/api/auth.py"], "exercise": ""},
        ],
    }
]

QUIZ = [
    {"question": "Q1", "options": ["a", "b", "c", "d"], "answer_index": 2, "explanation": "because"},
    {"question": "Q2", "options": ["a", "b"], "answer_index": 0, "explanation": ""},
    {"question": "Q3", "options": ["a", "b", "c"], "answer_index": 1, "explanation": ""},
]


@pytest.fixture(autouse=True)
def fake_lesson_prep(monkeypatch):
    """Keeps these tests off the real Redis/RQ used for background lesson writing."""
    conn = MagicMock()
    conn.exists.return_value = 0
    monkeypatch.setattr(lesson_prep, "redis_conn", conn)
    enqueue = MagicMock()
    monkeypatch.setattr(lesson_prep, "enqueue_lesson_prep", enqueue)
    return SimpleNamespace(conn=conn, enqueue=enqueue)


def route_queries(fake_db, mapping):
    """Gives each db.query(<model>) its own MagicMock chain, keyed by the first argument."""
    chains = {key: MagicMock() for key in mapping}
    for key, configure in mapping.items():
        configure(chains[key])
    fake_db.query.side_effect = lambda first, *rest: chains.get(first, MagicMock())
    return chains


def first_returns(value):
    def configure(chain):
        chain.filter.return_value.first.return_value = value
        chain.filter.return_value.all.return_value = [] if value is None else [value]
    return configure


def make_path(repo_id, modules=MODULES):
    return SimpleNamespace(id=uuid.uuid4(), repo_id=repo_id, overview="Overview", modules=modules, generated_at=None, commit_sha=None)


# --- Curriculum normalization --------------------------------------------------

def test_normalize_learning_path_assigns_ids_and_drops_invented_files():
    raw = {
        "overview": "This is a web app.",
        "modules": [
            {
                "title": "Start here",
                "lessons": [
                    {"title": "Entry", "key_files": ["app/main.py", "does/not/exist.py", "auth.py"], "objectives": ["x"]},
                    {"title": ""},  # dropped: no title
                ],
            },
            {"title": "Empty module", "lessons": []},  # dropped: no lessons
            {"title": "Data", "lessons": [{"title": "Models", "key_files": ["APP/MODELS/USER.PY"]}]},
        ],
    }

    path = svc.normalize_learning_path(raw, FILES)

    assert [m["id"] for m in path["modules"]] == ["m1", "m2"]
    first = path["modules"][0]["lessons"]
    assert len(first) == 1 and first[0]["id"] == "m1-l1"
    # exact match kept, invented path dropped, unique suffix "auth.py" resolved
    assert first[0]["key_files"] == ["app/main.py", "app/api/auth.py"]
    assert path["modules"][1]["lessons"][0]["key_files"] == ["app/models/user.py"]  # case-insensitive


def test_normalize_learning_path_rejects_output_without_lessons():
    with pytest.raises(svc.CurriculumError):
        svc.normalize_learning_path({"modules": [{"title": "x", "lessons": []}]}, FILES)
    with pytest.raises(svc.CurriculumError):
        svc.normalize_learning_path(["not", "a", "dict"], FILES)


def test_generate_learning_path_grounds_prompt_in_indexed_files(fake_db, make_repo, monkeypatch):
    repo = make_repo(onboarding_notes="Run `make dev` to start everything.")
    fake_db.query.return_value.filter.return_value.all.return_value = [
        ("README.md", "readme", None, "# Demo app"),
        ("app/main.py", "function", "create_app", "def create_app(): ..."),
    ]
    captured = {}

    def fake_completion(prompt, max_tokens, timeout=None):
        captured["prompt"] = prompt
        return json.dumps({"overview": "o", "modules": [{"title": "M", "lessons": [{"title": "L", "key_files": ["app/main.py"]}]}]})

    monkeypatch.setattr(svc, "json_completion", fake_completion)

    path = svc.generate_learning_path(fake_db, repo)

    assert path["modules"][0]["lessons"][0]["key_files"] == ["app/main.py"]
    assert "function create_app" in captured["prompt"]
    assert "# Demo app" in captured["prompt"]
    assert "make dev" in captured["prompt"]


def test_lesson_generation_retries_once_on_unparseable_json(fake_db, make_repo, monkeypatch):
    repo = make_repo()
    chunk = SimpleNamespace(id=1, file_path="app/main.py", start_line=1, end_line=3, symbol_name=None, chunk_type="module", content="x = 1")
    fake_db.query.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value = [chunk]
    monkeypatch.setattr(svc, "embed_text", lambda q: [0.0])
    monkeypatch.setattr(svc, "search_chunks", lambda *a, **k: [])
    replies = iter(["Sorry, here it is: {not json", json.dumps({"explanation": "Explained", "key_points": [], "quiz": QUIZ})])
    monkeypatch.setattr(svc, "json_completion", lambda prompt, max_tokens, timeout=None: next(replies))

    content = svc.generate_lesson_content(fake_db, repo, MODULES[0], MODULES[0]["lessons"][0])

    assert content["explanation"] == "Explained"
    assert len(content["quiz"]) == 3


def test_lesson_generation_gives_up_after_two_bad_replies(fake_db, make_repo, monkeypatch):
    repo = make_repo()
    chunk = SimpleNamespace(id=1, file_path="app/main.py", start_line=1, end_line=3, symbol_name=None, chunk_type="module", content="x = 1")
    fake_db.query.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value = [chunk]
    monkeypatch.setattr(svc, "embed_text", lambda q: [0.0])
    monkeypatch.setattr(svc, "search_chunks", lambda *a, **k: [])
    calls = []
    monkeypatch.setattr(svc, "json_completion", lambda prompt, max_tokens, timeout=None: calls.append(1) or "no json")

    with pytest.raises(svc.CurriculumError):
        svc.generate_lesson_content(fake_db, repo, MODULES[0], MODULES[0]["lessons"][0])
    assert len(calls) == 2


def test_normalize_quiz_drops_malformed_questions():
    raw = [
        QUIZ[0],
        {"question": "bad index", "options": ["a", "b"], "answer_index": 5},
        {"question": "", "options": ["a", "b"], "answer_index": 0},
        {"question": "one option", "options": ["a"], "answer_index": 0},
        {"question": "string index", "options": ["a", "b"], "answer_index": "1"},
    ]

    quiz = svc.normalize_quiz(raw)

    assert [q["question"] for q in quiz] == ["Q1", "string index"]
    assert quiz[1]["answer_index"] == 1


def test_public_quiz_hides_answers():
    public = svc.public_quiz(QUIZ)
    assert all(set(q) == {"question", "options"} for q in public)


def test_grade_quiz_and_passing_threshold():
    graded = svc.grade_quiz(QUIZ, [2, 1])  # Q3 unanswered

    assert graded["score"] == 1 and graded["total"] == 3
    assert [r["correct"] for r in graded["results"]] == [True, False, False]
    assert graded["results"][2]["selected_index"] is None
    assert not svc.is_passing(1, 3)
    assert svc.is_passing(3, 4)
    assert not svc.is_passing(0, 0)


def test_invite_codes_are_normalized():
    code = svc.new_invite_code()
    assert len(code) == 8 and svc.normalize_invite_code(code) == code
    assert svc.normalize_invite_code(" ab-cd 12ef ") == "ABCD12EF"


# --- Learning path API ---------------------------------------------------------

def test_get_learning_path_reports_not_generated(fake_db, make_user, make_repo):
    user = make_user()
    repo = make_repo(owner_id=user.id)
    route_queries(fake_db, {Repo: first_returns(repo), LearningPath: first_returns(None)})

    result = api.get_learning_path(repo.id, current_user=user, db=fake_db)

    assert result.status == "not_generated"
    assert result.can_generate is True
    assert result.role == "owner"


def test_get_learning_path_merges_callers_progress(fake_db, make_user, make_repo):
    user = make_user()
    repo = make_repo()  # owned by someone else: caller is a learner
    path = make_path(repo.id)
    progress = SimpleNamespace(lesson_id="m1-l2", completed_at="2026-12-01", quiz_score=3, quiz_total=4)
    route_queries(fake_db, {
        Repo: first_returns(repo),
        LearningPath: first_returns(path),
        LessonProgress: first_returns(progress),
    })

    result = api.get_learning_path(repo.id, current_user=user, db=fake_db)

    assert result.role == "learner"
    assert result.can_generate is False  # learners can't regenerate an existing path
    assert (result.completed_count, result.lesson_count) == (1, 2)
    lessons = result.path.modules[0].lessons
    assert lessons[0].completed is False
    assert lessons[1].completed is True and lessons[1].quiz_score == 3


def test_regenerating_path_is_owner_only(fake_db, make_user, make_repo):
    user = make_user()
    repo = make_repo()  # caller is a learner
    route_queries(fake_db, {Repo: first_returns(repo), LearningPath: first_returns(make_path(repo.id))})

    with pytest.raises(HTTPException) as exc:
        api.generate_learning_path(repo.id, force=True, current_user=user, db=fake_db)

    assert exc.value.status_code == 403


def test_generate_path_409_when_repo_not_indexed(fake_db, make_user, make_repo):
    user = make_user()
    repo = make_repo(owner_id=user.id, index_status=IndexStatus.embedding)
    route_queries(fake_db, {Repo: first_returns(repo)})

    with pytest.raises(HTTPException) as exc:
        api.generate_learning_path(repo.id, current_user=user, db=fake_db)

    assert exc.value.status_code == 409


def test_generate_path_creates_path_from_service_output(fake_db, make_user, make_repo, monkeypatch, fake_lesson_prep):
    user = make_user()
    repo = make_repo(owner_id=user.id)
    path_chain_values = iter([None, None])  # existing check, then response build
    chains = route_queries(fake_db, {Repo: first_returns(repo), LearningPath: first_returns(None)})
    chains[LearningPath].filter.return_value.first.side_effect = lambda: next(path_chain_values, None)
    monkeypatch.setattr(api, "redis_conn", MagicMock())
    monkeypatch.setattr(api.svc, "generate_learning_path", lambda db, r: {"overview": "o", "modules": MODULES})

    api.generate_learning_path(repo.id, current_user=user, db=fake_db)

    added = fake_db.add.call_args.args[0]
    assert isinstance(added, LearningPath)
    assert added.modules == MODULES and added.repo_id == repo.id
    fake_db.commit.assert_called_once()
    fake_lesson_prep.enqueue.assert_called_once_with(added.id)  # lessons written in the background


def test_generate_path_still_succeeds_if_background_queue_is_down(fake_db, make_user, make_repo, monkeypatch, fake_lesson_prep):
    user = make_user()
    repo = make_repo(owner_id=user.id)
    route_queries(fake_db, {Repo: first_returns(repo), LearningPath: first_returns(None)})
    monkeypatch.setattr(api, "redis_conn", MagicMock())
    monkeypatch.setattr(api.svc, "generate_learning_path", lambda db, r: {"overview": "o", "modules": MODULES})
    fake_lesson_prep.enqueue.side_effect = ConnectionError("redis down")

    api.generate_learning_path(repo.id, current_user=user, db=fake_db)

    fake_db.commit.assert_called_once()  # path saved; lessons fall back to on-demand


def test_path_response_reports_which_lessons_are_prepared(fake_db, make_user, make_repo, fake_lesson_prep):
    user = make_user()
    repo = make_repo(owner_id=user.id)
    path = make_path(repo.id)
    chains = route_queries(fake_db, {Repo: first_returns(repo), LearningPath: first_returns(path), LessonProgress: first_returns(None)})
    prepared_chain = MagicMock()
    prepared_chain.filter.return_value.all.return_value = [("m1-l1",)]
    fake_db.query.side_effect = lambda first, *rest: prepared_chain if first is LessonContent.lesson_id else chains.get(first, MagicMock())
    fake_lesson_prep.conn.exists.return_value = 1

    result = api.get_learning_path(repo.id, current_user=user, db=fake_db)

    assert [l.prepared for l in result.path.modules[0].lessons] == [True, False]
    assert (result.prepared_count, result.lesson_count, result.preparing) == (1, 2, True)


def test_generate_path_surfaces_bad_model_output_as_502(fake_db, make_user, make_repo, monkeypatch):
    user = make_user()
    repo = make_repo(owner_id=user.id)
    route_queries(fake_db, {Repo: first_returns(repo), LearningPath: first_returns(None)})
    lock = MagicMock()
    monkeypatch.setattr(api, "redis_conn", lock)

    def boom(db, r):
        raise svc.CurriculumError("no usable lessons")

    monkeypatch.setattr(api.svc, "generate_learning_path", boom)

    with pytest.raises(HTTPException) as exc:
        api.generate_learning_path(repo.id, current_user=user, db=fake_db)

    assert exc.value.status_code == 502
    lock.delete.assert_called_once()  # lock released even on failure


# --- Lessons + quizzes ---------------------------------------------------------

def test_get_lesson_generates_once_and_hides_quiz_answers(fake_db, make_user, make_repo, monkeypatch):
    user = make_user()
    repo = make_repo(owner_id=user.id)
    path = make_path(repo.id)
    route_queries(fake_db, {
        Repo: first_returns(repo),
        LearningPath: first_returns(path),
        LessonContent: first_returns(None),
        LessonProgress: first_returns(None),
    })
    monkeypatch.setattr(api, "redis_conn", MagicMock())
    content = {
        "explanation": "## How startup works",
        "key_points": ["k"],
        "quiz": QUIZ,
        "sources": [{"file_path": "app/main.py", "start_line": 1, "end_line": 9, "symbol_name": None}],
    }
    gen = MagicMock(return_value=content)
    monkeypatch.setattr(api.svc, "generate_lesson_content", gen)

    result = api.get_lesson(repo.id, "m1-l1", current_user=user, db=fake_db)

    gen.assert_called_once()
    stored = fake_db.add.call_args.args[0]
    assert isinstance(stored, LessonContent) and stored.content["quiz"][0]["answer_index"] == 2
    assert result.explanation == "## How startup works"
    assert "answer_index" not in result.quiz[0].model_dump()
    assert result.module_title == "Basics"


def test_get_lesson_404_for_unknown_lesson(fake_db, make_user, make_repo):
    user = make_user()
    repo = make_repo(owner_id=user.id)
    route_queries(fake_db, {Repo: first_returns(repo), LearningPath: first_returns(make_path(repo.id))})

    with pytest.raises(HTTPException) as exc:
        api.get_lesson(repo.id, "m9-l9", current_user=user, db=fake_db)

    assert exc.value.status_code == 404


def test_submit_quiz_grades_keeps_best_score_and_completes_on_pass(fake_db, make_user, make_repo):
    user = make_user()
    repo = make_repo()
    path = make_path(repo.id)
    progress = SimpleNamespace(lesson_id="m1-l1", completed_at=None, quiz_score=1, quiz_total=3, quiz_attempts=1, updated_at=None)
    route_queries(fake_db, {
        Repo: first_returns(repo),
        LearningPath: first_returns(path),
        LessonContent: first_returns(SimpleNamespace(content={"quiz": QUIZ})),
        LessonProgress: first_returns(progress),
    })

    result = api.submit_quiz(repo.id, "m1-l1", api.QuizSubmission(answers=[2, 0, 1]), current_user=user, db=fake_db)

    assert (result.score, result.total, result.passed, result.completed) == (3, 3, True, True)
    assert result.results[0].answer_index == 2 and result.results[0].explanation == "because"
    assert progress.quiz_score == 3 and progress.quiz_attempts == 2
    assert progress.completed_at is not None

    # A worse later attempt doesn't lower the recorded best score.
    worse = api.submit_quiz(repo.id, "m1-l1", api.QuizSubmission(answers=[0, 1, 0]), current_user=user, db=fake_db)
    assert worse.score == 0 and worse.best_score == 3 and progress.quiz_score == 3


def test_submit_quiz_409_before_lesson_is_generated(fake_db, make_user, make_repo):
    user = make_user()
    repo = make_repo(owner_id=user.id)
    route_queries(fake_db, {
        Repo: first_returns(repo),
        LearningPath: first_returns(make_path(repo.id)),
        LessonContent: first_returns(None),
    })

    with pytest.raises(HTTPException) as exc:
        api.submit_quiz(repo.id, "m1-l1", api.QuizSubmission(answers=[0]), current_user=user, db=fake_db)

    assert exc.value.status_code == 409


def test_update_progress_marks_and_unmarks_complete(fake_db, make_user, make_repo):
    user = make_user()
    repo = make_repo(owner_id=user.id)
    progress = SimpleNamespace(lesson_id="m1-l1", completed_at=None, quiz_score=None, quiz_total=None, updated_at=None)
    route_queries(fake_db, {
        Repo: first_returns(repo),
        LearningPath: first_returns(make_path(repo.id)),
        LessonProgress: first_returns(progress),
    })

    assert api.update_progress(repo.id, "m1-l1", api.ProgressUpdate(completed=True), current_user=user, db=fake_db).completed
    assert not api.update_progress(repo.id, "m1-l1", api.ProgressUpdate(completed=False), current_user=user, db=fake_db).completed


# --- Team: invites, joining, mentor view -------------------------------------------

def test_join_repo_with_valid_code_adds_learner(fake_db, make_user, make_repo):
    user = make_user()
    repo = make_repo(invite_code="ABCD2345")
    route_queries(fake_db, {Repo: first_returns(repo), RepoMember: first_returns(None)})

    result = api.join_repo(api.JoinRequest(invite_code="abcd-2345"), current_user=user, db=fake_db)

    member = fake_db.add.call_args.args[0]
    assert isinstance(member, RepoMember) and member.user_id == user.id and member.repo_id == repo.id
    assert result.role == "learner"


def test_join_repo_rejects_unknown_code_and_own_repo(fake_db, make_user, make_repo):
    user = make_user()
    route_queries(fake_db, {Repo: first_returns(None)})
    with pytest.raises(HTTPException) as exc:
        api.join_repo(api.JoinRequest(invite_code="NOPE1234"), current_user=user, db=fake_db)
    assert exc.value.status_code == 404

    own = make_repo(owner_id=user.id, invite_code="ABCD2345")
    route_queries(fake_db, {Repo: first_returns(own)})
    with pytest.raises(HTTPException) as exc:
        api.join_repo(api.JoinRequest(invite_code="ABCD2345"), current_user=user, db=fake_db)
    assert exc.value.status_code == 400


def test_join_repo_is_idempotent(fake_db, make_user, make_repo):
    user = make_user()
    repo = make_repo(invite_code="ABCD2345")
    route_queries(fake_db, {Repo: first_returns(repo), RepoMember: first_returns(SimpleNamespace())})

    api.join_repo(api.JoinRequest(invite_code="ABCD2345"), current_user=user, db=fake_db)

    fake_db.add.assert_not_called()


def test_rotate_invite_sets_new_code(fake_db, make_user, make_repo):
    user = make_user()
    repo = make_repo(owner_id=user.id, invite_code="OLDCODE1")
    chains = route_queries(fake_db, {Repo: first_returns(repo)})
    # owned-repo lookup, then the uniqueness check for the new code
    chains[Repo].filter.return_value.first.side_effect = [repo, None]

    result = api.rotate_invite(repo.id, current_user=user, db=fake_db)

    assert result.invite_code == repo.invite_code != "OLDCODE1"


def test_team_view_is_owner_only(fake_db, make_user):
    route_queries(fake_db, {Repo: first_returns(None)})

    with pytest.raises(HTTPException) as exc:
        api.get_team(uuid.uuid4(), current_user=make_user(), db=fake_db)

    assert exc.value.status_code == 404


def test_team_view_summarizes_member_progress(fake_db, make_user, make_repo):
    owner = make_user()
    hire = make_user(name="newhire")
    repo = make_repo(owner_id=owner.id, invite_code="ABCD2345")
    path = make_path(repo.id)
    membership = SimpleNamespace(joined_at=None)
    progress = [
        SimpleNamespace(user_id=hire.id, lesson_id="m1-l1", completed_at="x", quiz_score=2, quiz_total=4, quiz_attempts=2, updated_at=None),
        SimpleNamespace(user_id=hire.id, lesson_id="stale-lesson", completed_at="x", quiz_score=1, quiz_total=1, quiz_attempts=1, updated_at=None),
    ]
    question = SimpleNamespace(question="Where are migrations?", created_at=None)

    def members(chain):
        chain.join.return_value.filter.return_value.order_by.return_value.all.return_value = [(membership, hire)]

    def progress_rows(chain):
        chain.filter.return_value.all.return_value = progress

    def history(chain):
        chain.join.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value = [(question, hire)]

    chains = route_queries(fake_db, {
        Repo: first_returns(repo),
        LearningPath: first_returns(path),
        RepoMember: members,
        LessonProgress: progress_rows,
        api.QueryHistory: history,
    })
    question_counts = MagicMock()
    question_counts.filter.return_value.group_by.return_value.all.return_value = [(hire.id, 5, None)]
    fake_db.query.side_effect = lambda first, *rest: question_counts if first is api.QueryHistory.user_id else chains.get(first, MagicMock())

    team = api.get_team(repo.id, current_user=owner, db=fake_db)

    assert team.invite_code == "ABCD2345"
    (m,) = team.members
    assert (m.username, m.completed_count, m.lesson_count) == ("newhire", 1, 2)  # stale lesson ignored
    assert (m.quiz_score, m.quiz_total, m.questions_asked) == (2, 4, 5)
    assert team.lesson_stats[0].average_score_pct == 50.0
    assert team.recent_questions[0].question == "Where are migrations?"


# --- Repo re-index -----------------------------------------------------------------

def test_reindex_resets_status_and_enqueues(fake_db, make_user, make_repo, monkeypatch):
    user = make_user()
    repo = make_repo(owner_id=user.id, index_status=IndexStatus.ready)
    fake_db.query.return_value.filter.return_value.first.return_value = repo
    enqueue = MagicMock()
    monkeypatch.setattr(repos_api, "enqueue_ingestion", enqueue)
    monkeypatch.setattr(repos_api, "redis_conn", MagicMock())
    monkeypatch.setattr(repos_api, "ingestion_queue", MagicMock(jobs=[]))

    result = repos_api.reindex_repo(repo.id, current_user=user, db=fake_db)

    enqueue.assert_called_once_with(repo.id)
    assert result.index_status == "pending"


def test_reindex_409_while_already_indexing(fake_db, make_user, make_repo):
    user = make_user()
    repo = make_repo(owner_id=user.id, index_status=IndexStatus.parsing)
    fake_db.query.return_value.filter.return_value.first.return_value = repo

    with pytest.raises(HTTPException) as exc:
        repos_api.reindex_repo(repo.id, current_user=user, db=fake_db)

    assert exc.value.status_code == 409


def test_curriculum_calls_use_a_tight_per_attempt_timeout(fake_db, make_repo, monkeypatch):
    seen = {}

    def fake_completion(prompt, max_tokens, timeout=None):
        seen["timeout"] = timeout
        return json.dumps({"explanation": "x", "quiz": []})

    monkeypatch.setattr(svc, "json_completion", fake_completion)
    svc._complete_json("prompt", max_tokens=100)

    assert seen["timeout"] == svc.GENERATION_TIMEOUT_SECONDS
    # Three attempts must fit inside the lock, or a slow lesson could be written twice.
    assert 3 * svc.GENERATION_TIMEOUT_SECONDS < api.GENERATION_LOCK_SECONDS
    assert 3 * svc.GENERATION_TIMEOUT_SECONDS < lesson_prep.LOCK_SECONDS
