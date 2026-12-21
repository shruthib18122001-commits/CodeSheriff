"""
Onboarding curriculum generation, grounded in a repo's indexed code.

Two LLM steps, deliberately split so each response stays small and
reliable to parse:

1. generate_learning_path: one call over a compact "digest" of the repo
   (README, team notes, file list + symbols) -> an ordered outline of
   modules and lessons, each pointing at real files.
2. generate_lesson_content: run for every lesson by a background job
   right after the path is generated (app/services/lesson_prep.py), or
   on demand if someone opens a lesson before the job reaches it -> an
   explanation, key points and a multiple-choice quiz, grounded in the
   actual code of that lesson's key files.

Everything the model returns is validated/normalized here (file paths
checked against the index, quiz answers range-checked) so the API layer
never has to trust raw model output.
"""
from __future__ import annotations

import logging
import re
import secrets
from collections import defaultdict
from typing import Optional

from sqlalchemy.orm import Session

from app.models.code_chunk import CodeChunk
from app.models.repo import Repo
from app.services.llm import embed_text, json_completion, parse_json_response, search_chunks

logger = logging.getLogger(__name__)

MAX_DIGEST_FILES = 180
MAX_FILE_LIST = 500
MAX_README_CHARS = 5000
MAX_NOTES_CHARS = 4000
MAX_MODULES = 6
MAX_LESSONS_PER_MODULE = 5
MAX_KEY_FILES = 5
MAX_LESSON_CHUNKS = 14
MAX_CHUNK_CHARS = 2500
MAX_LESSON_CONTEXT_CHARS = 32_000
MAX_QUIZ_QUESTIONS = 5

ENTRYPOINT_HINTS = (
    "main", "app", "index", "server", "routes", "router", "api", "models",
    "schema", "config", "settings", "worker", "cli", "handler", "service",
)


class CurriculumError(RuntimeError):
    """The model's output couldn't be turned into a usable curriculum."""


# --- Step 1: learning path ------------------------------------------------

def _file_priority(path: str, symbol_count: int) -> float:
    name = path.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
    depth = path.count("/")
    score = min(symbol_count, 15) - depth * 1.5
    if any(h in name for h in ENTRYPOINT_HINTS):
        score += 6
    if "test" in path.lower():
        score -= 4
    return score


def build_repo_digest(db: Session, repo: Repo) -> tuple[str, set[str]]:
    """Compact text overview of the repo for the path prompt, plus the set of indexed file paths."""
    chunks = (
        db.query(CodeChunk.file_path, CodeChunk.chunk_type, CodeChunk.symbol_name, CodeChunk.content)
        .filter(CodeChunk.repo_id == repo.id)
        .all()
    )
    readme = ""
    symbols_by_file: dict[str, list[str]] = defaultdict(list)
    for file_path, chunk_type, symbol_name, content in chunks:
        if chunk_type == "readme":
            readme = content or ""
            continue
        lst = symbols_by_file[file_path]
        if symbol_name and len(lst) < 25:
            lst.append(f"{chunk_type} {symbol_name}")

    all_files = set(symbols_by_file)
    ranked = sorted(all_files, key=lambda f: _file_priority(f, len(symbols_by_file[f])), reverse=True)

    parts = [f"# Repository: {repo.github_full_name}"]
    if repo.onboarding_notes and repo.onboarding_notes.strip():
        parts.append("## Team onboarding notes (written by the team)\n" + repo.onboarding_notes.strip()[:MAX_NOTES_CHARS])
    if readme:
        parts.append("## README\n" + readme[:MAX_README_CHARS])
    parts.append("## All indexed files\n" + "\n".join(sorted(all_files)[:MAX_FILE_LIST]))
    parts.append("## Key files and their symbols")
    for f in ranked[:MAX_DIGEST_FILES]:
        syms = ", ".join(symbols_by_file[f]) or "(module-level code only)"
        parts.append(f"- {f}: {syms}")

    return "\n\n".join(parts), all_files


PATH_PROMPT = """You are a staff engineer designing a hands-on onboarding curriculum for a new \
engineer who just joined the team that owns this repository. The goal is that after finishing \
it they can confidently navigate the codebase, understand its main flows, and ship their first change.

Return ONLY a JSON object, no prose, with this shape:
{{
  "overview": "3-5 sentences orienting a newcomer: what this system does, its main parts, and how to approach learning it",
  "modules": [
    {{
      "title": "short module title",
      "summary": "1-2 sentences",
      "lessons": [
        {{
          "title": "short lesson title",
          "summary": "1-2 sentences on what this lesson covers",
          "objectives": ["what the learner will be able to explain or do", "..."],
          "key_files": ["exact/path/from/the/file/list.py"],
          "exercise": "one concrete hands-on task"
        }}
      ]
    }}
  ]
}}

Rules:
- 3 to 5 modules, ordered from fundamentals (purpose, project layout, how to run it, configuration) \
to the core domain flows (follow a request/job/feature end to end) to cross-cutting topics \
(data model, error handling, testing, deployment) where the code supports them.
- 2 to 4 lessons per module; 2 to 4 objectives per lesson.
- key_files: 1 to 4 per lesson, copied EXACTLY from "All indexed files". Never invent paths.
- Exercises must be doable locally in under an hour without production access, e.g. trace a \
call path and write down each hop, add a log line and observe it, write a small test, make a \
tiny safe change.
- If team onboarding notes are present, follow their conventions and include their setup steps in the first module.

{digest}
"""


def _clean_str(value, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _match_file(candidate: str, files: set[str], lower_map: dict[str, str]) -> Optional[str]:
    c = candidate.strip().lstrip("./").strip("`")
    if c in files:
        return c
    if c.lower() in lower_map:
        return lower_map[c.lower()]
    # Model sometimes drops leading directories: accept a unique suffix match.
    matches = [f for f in files if f.endswith("/" + c)]
    return matches[0] if len(matches) == 1 else None


def normalize_learning_path(raw: dict, files: set[str]) -> dict:
    """Validates model output and assigns stable ids. Raises CurriculumError if unusable."""
    if not isinstance(raw, dict):
        raise CurriculumError("Learning path response was not a JSON object")

    lower_map = {f.lower(): f for f in files}
    modules = []
    for m in (raw.get("modules") or [])[:MAX_MODULES]:
        if not isinstance(m, dict):
            continue
        m_id = f"m{len(modules) + 1}"
        lessons = []
        for lesson in (m.get("lessons") or [])[:MAX_LESSONS_PER_MODULE]:
            if not isinstance(lesson, dict) or not _clean_str(lesson.get("title"), 200):
                continue
            key_files = []
            for f in lesson.get("key_files") or []:
                matched = _match_file(str(f), files, lower_map)
                if matched and matched not in key_files:
                    key_files.append(matched)
            lessons.append({
                "id": f"{m_id}-l{len(lessons) + 1}",
                "title": _clean_str(lesson.get("title"), 200),
                "summary": _clean_str(lesson.get("summary"), 600),
                "objectives": [_clean_str(o, 300) for o in (lesson.get("objectives") or [])[:5] if _clean_str(o, 300)],
                "key_files": key_files[:MAX_KEY_FILES],
                "exercise": _clean_str(lesson.get("exercise"), 1200),
            })
        if lessons:
            modules.append({
                "id": m_id,
                "title": _clean_str(m.get("title"), 200) or f"Module {len(modules) + 1}",
                "summary": _clean_str(m.get("summary"), 600),
                "lessons": lessons,
            })

    if not modules:
        raise CurriculumError("Learning path response contained no usable lessons")
    return {"overview": _clean_str(raw.get("overview"), 2000), "modules": modules}


def generate_learning_path(db: Session, repo: Repo) -> dict:
    digest, files = build_repo_digest(db, repo)
    if not files:
        raise CurriculumError("This repo has no indexed source files to build a curriculum from")
    parsed = _complete_json(PATH_PROMPT.format(digest=digest), max_tokens=PATH_MAX_TOKENS)
    return normalize_learning_path(parsed, files)


JSON_ATTEMPTS = 2
# Measured: lesson replies run ~3k tokens (12 KB) and a 3,500 budget truncated
# some of them mid-JSON. Leave generous headroom; unused budget costs nothing.
PATH_MAX_TOKENS = 6000
LESSON_MAX_TOKENS = 6000
# Per attempt (the SDK retries twice). Paths and lessons normally take
# 10-60s; some requests to the hosted API never get an answer, and a fresh
# attempt usually succeeds, so give up on a silent one well before the
# client's 180s default. Keep 3 attempts under the generation locks
# (api/onboarding.py GENERATION_LOCK_SECONDS, lesson_prep.LOCK_SECONDS).
GENERATION_TIMEOUT_SECONDS = 90


def _complete_json(prompt: str, max_tokens: int):
    """Model output occasionally isn't parseable JSON; one retry fixes most of those."""
    last_error: Exception | None = None
    for attempt in range(1, JSON_ATTEMPTS + 1):
        raw = json_completion(prompt, max_tokens=max_tokens, timeout=GENERATION_TIMEOUT_SECONDS)
        try:
            return parse_json_response(raw)
        except ValueError as e:
            last_error = e
            logger.warning("Unparseable JSON from model (attempt %d/%d); first 200 chars: %r", attempt, JSON_ATTEMPTS, raw[:200])
    raise CurriculumError(str(last_error))


def find_lesson(modules: list[dict], lesson_id: str) -> Optional[tuple[dict, dict]]:
    for m in modules or []:
        for lesson in m.get("lessons", []):
            if lesson.get("id") == lesson_id:
                return m, lesson
    return None


def lesson_ids(modules: list[dict]) -> list[str]:
    return [lesson["id"] for m in modules or [] for lesson in m.get("lessons", [])]


# --- Step 2: lesson content + quiz -----------------------------------------

LESSON_PROMPT = """You are a senior engineer teaching a new team member one lesson of their \
onboarding curriculum for the repository {repo}. Ground everything in the code excerpts below; \
cite files as `path:line` when you refer to them. Do not describe code you cannot see.

Module: {module_title}
Lesson: {title}
Summary: {summary}
Objectives:
{objectives}
{notes}
Return ONLY a JSON object, no prose, with this shape:
{{
  "explanation": "Markdown, 300-700 words. Walk through how this part of the codebase works, in the order a newcomer should read it. Use short sections and code references.",
  "key_points": ["3 to 5 one-sentence takeaways"],
  "quiz": [
    {{
      "question": "a question that checks real understanding of THIS codebase (not generic programming trivia)",
      "options": ["option A", "option B", "option C", "option D"],
      "answer_index": 0,
      "explanation": "why the correct option is right, citing the code"
    }}
  ]
}}
Write 3 to 4 quiz questions, each with exactly 4 options and one correct answer. Vary which position is correct.
The quiz and key points go ONLY in their own fields: do not repeat them inside "explanation".

Code excerpts:

{context}
"""


def _gather_lesson_chunks(db: Session, repo: Repo, lesson: dict) -> list[CodeChunk]:
    chosen: list[CodeChunk] = []
    seen: set = set()

    key_files = lesson.get("key_files") or []
    if key_files:
        file_chunks = (
            db.query(CodeChunk)
            .filter(CodeChunk.repo_id == repo.id, CodeChunk.file_path.in_(key_files))
            .order_by(CodeChunk.file_path, CodeChunk.start_line)
            .limit(MAX_LESSON_CHUNKS)
            .all()
        )
        for c in file_chunks:
            seen.add(c.id)
            chosen.append(c)

    # Top up with semantically related code from elsewhere in the repo.
    try:
        query = f"{lesson.get('title', '')}. {lesson.get('summary', '')}"
        for c in search_chunks(db, repo.id, embed_text(query), top_k=6):
            if c.id not in seen and len(chosen) < MAX_LESSON_CHUNKS + 6:
                seen.add(c.id)
                chosen.append(c)
    except Exception:
        logger.exception("Semantic search failed while building lesson %s; using key files only", lesson.get("id"))

    return chosen


def _format_context(chunks: list[CodeChunk]) -> str:
    blocks, total = [], 0
    for c in chunks:
        label = f"{c.file_path} (lines {c.start_line}-{c.end_line})"
        if c.symbol_name:
            label += f" — {c.chunk_type} `{c.symbol_name}`"
        block = f"### {label}\n```\n{(c.content or '')[:MAX_CHUNK_CHARS]}\n```"
        if total + len(block) > MAX_LESSON_CONTEXT_CHARS:
            break
        blocks.append(block)
        total += len(block)
    return "\n\n".join(blocks)


def normalize_quiz(raw_quiz) -> list[dict]:
    quiz = []
    for q in (raw_quiz or [])[:MAX_QUIZ_QUESTIONS]:
        if not isinstance(q, dict):
            continue
        options = [_clean_str(o, 400) for o in (q.get("options") or []) if _clean_str(o, 400)]
        try:
            answer_index = int(q.get("answer_index"))
        except (TypeError, ValueError):
            continue
        question = _clean_str(q.get("question"), 600)
        if not question or not 2 <= len(options) <= 6 or not 0 <= answer_index < len(options):
            continue
        quiz.append({
            "question": question,
            "options": options,
            "answer_index": answer_index,
            "explanation": _clean_str(q.get("explanation"), 1200),
        })
    return quiz


def generate_lesson_content(db: Session, repo: Repo, module: dict, lesson: dict) -> dict:
    chunks = _gather_lesson_chunks(db, repo, lesson)
    if not chunks:
        raise CurriculumError("No indexed code found for this lesson; try re-indexing the repo")

    notes = ""
    if repo.onboarding_notes and repo.onboarding_notes.strip():
        notes = "\nTeam onboarding notes (authoritative for conventions):\n" + repo.onboarding_notes.strip()[:MAX_NOTES_CHARS] + "\n"

    prompt = LESSON_PROMPT.format(
        repo=repo.github_full_name,
        module_title=module.get("title", ""),
        title=lesson.get("title", ""),
        summary=lesson.get("summary", ""),
        objectives="\n".join(f"- {o}" for o in lesson.get("objectives", [])) or "- (none listed)",
        notes=notes,
        context=_format_context(chunks),
    )
    parsed = _complete_json(prompt, max_tokens=LESSON_MAX_TOKENS)
    if not isinstance(parsed, dict):
        raise CurriculumError("Lesson response was not a JSON object")

    explanation = str(parsed.get("explanation") or "").strip()
    if not explanation:
        raise CurriculumError("Lesson response had no explanation")

    quiz = normalize_quiz(parsed.get("quiz"))
    raw_quiz = parsed.get("quiz")
    if isinstance(raw_quiz, list) and len(quiz) < len(raw_quiz):
        logger.warning(
            "Dropped %d of %d malformed quiz questions for lesson %s; first raw item: %r",
            len(raw_quiz) - len(quiz), len(raw_quiz), lesson.get("id"), str(raw_quiz[0])[:300],
        )
    elif not quiz:
        logger.warning("Lesson %s came back without a quiz (keys: %s)", lesson.get("id"), list(parsed))

    return {
        "explanation": explanation[:16_000],
        "key_points": [_clean_str(k, 400) for k in (parsed.get("key_points") or [])[:6] if _clean_str(k, 400)],
        "quiz": quiz,
        "sources": [
            {
                "file_path": c.file_path,
                "start_line": c.start_line,
                "end_line": c.end_line,
                "symbol_name": c.symbol_name,
            }
            for c in chunks
        ],
    }


def public_quiz(quiz: list[dict]) -> list[dict]:
    """Quiz as sent to the learner: answers and explanations withheld until graded."""
    return [{"question": q["question"], "options": q["options"]} for q in quiz]


def grade_quiz(quiz: list[dict], answers: list[Optional[int]]) -> dict:
    results = []
    score = 0
    for i, q in enumerate(quiz):
        given = answers[i] if i < len(answers) else None
        correct = given == q["answer_index"]
        score += int(correct)
        results.append({
            "correct": correct,
            "selected_index": given,
            "answer_index": q["answer_index"],
            "explanation": q.get("explanation", ""),
        })
    return {"score": score, "total": len(quiz), "results": results}


PASSING_RATIO = 0.7


def is_passing(score: int, total: int) -> bool:
    return total > 0 and score / total >= PASSING_RATIO


_INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I ambiguity


def new_invite_code() -> str:
    return "".join(secrets.choice(_INVITE_ALPHABET) for _ in range(8))


def normalize_invite_code(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (code or "").upper())
