"""
Onboarding / training models.

- RepoMember:     a new hire who joined someone else's repo via invite code.
                  The Repo's owner is implicitly its mentor and is NOT a row here.
- LearningPath:   the AI-generated curriculum for a repo (one per repo, shared
                  by the owner and every member). `modules` holds the outline.
- LessonContent:  a lesson's full explanation + quiz, generated lazily the
                  first time anyone opens it, then cached for everyone.
- LessonProgress: one learner's completion + best quiz score for one lesson.

Content and progress hang off LearningPath (ON DELETE CASCADE), so
regenerating a path cleanly resets lessons that no longer exist.
"""
import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.db.session import Base


class RepoMember(Base):
    __tablename__ = "repo_members"
    __table_args__ = (UniqueConstraint("repo_id", "user_id", name="uq_repo_members_repo_user"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    repo_id = Column(UUID(as_uuid=True), ForeignKey("repos.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String, nullable=False, default="learner")
    joined_at = Column(DateTime, default=datetime.utcnow)


class LearningPath(Base):
    __tablename__ = "learning_paths"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    repo_id = Column(UUID(as_uuid=True), ForeignKey("repos.id", ondelete="CASCADE"), nullable=False, unique=True)

    overview = Column(Text, nullable=False, default="")
    # [{id, title, summary, lessons: [{id, title, summary, objectives[], key_files[], exercise}]}]
    modules = Column(JSONB, nullable=False, default=list)
    commit_sha = Column(String, nullable=True)  # repo commit the path was generated from

    generated_at = Column(DateTime, default=datetime.utcnow)


class LessonContent(Base):
    __tablename__ = "lesson_contents"
    __table_args__ = (UniqueConstraint("path_id", "lesson_id", name="uq_lesson_contents_path_lesson"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    path_id = Column(UUID(as_uuid=True), ForeignKey("learning_paths.id", ondelete="CASCADE"), nullable=False, index=True)
    lesson_id = Column(String, nullable=False)
    # {explanation, key_points[], quiz: [{question, options[], answer_index, explanation}], sources[]}
    content = Column(JSONB, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class LessonProgress(Base):
    __tablename__ = "lesson_progress"
    __table_args__ = (UniqueConstraint("path_id", "user_id", "lesson_id", name="uq_lesson_progress_path_user_lesson"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    path_id = Column(UUID(as_uuid=True), ForeignKey("learning_paths.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    lesson_id = Column(String, nullable=False)

    completed_at = Column(DateTime, nullable=True)
    quiz_score = Column(Integer, nullable=True)  # best score so far
    quiz_total = Column(Integer, nullable=True)
    quiz_attempts = Column(Integer, nullable=False, default=0)

    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
