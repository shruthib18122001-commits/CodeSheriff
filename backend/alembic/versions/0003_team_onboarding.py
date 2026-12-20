"""team onboarding

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-13

Turns CodeSheriff from a single-user repo explorer into an onboarding
tool for teams:
  - repos.invite_code / repos.onboarding_notes
  - repo_members:    new hires who joined a repo via invite code
  - learning_paths:  AI-generated curriculum, one per repo
  - lesson_contents: lazily generated lesson explanation + quiz
  - lesson_progress: per-learner completion and quiz scores

Idempotent: app/main.py runs Base.metadata.create_all() on startup, so if
the API was started on the new code before this migration ran, the new
tables may already exist -- skip whatever is already there.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    repo_columns = {c["name"] for c in inspector.get_columns("repos")}

    if "invite_code" not in repo_columns:
        op.add_column("repos", sa.Column("invite_code", sa.String(), nullable=True))
        op.create_index("ix_repos_invite_code", "repos", ["invite_code"], unique=True)
    if "onboarding_notes" not in repo_columns:
        op.add_column("repos", sa.Column("onboarding_notes", sa.Text(), nullable=True))

    if "repo_members" not in tables:
        _create_repo_members()
    if "learning_paths" not in tables:
        _create_learning_paths()
    if "lesson_contents" not in tables:
        _create_lesson_contents()
    if "lesson_progress" not in tables:
        _create_lesson_progress()


def _create_repo_members() -> None:

    op.create_table(
        "repo_members",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("repo_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("repos.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(), nullable=False, server_default="learner"),
        sa.Column("joined_at", sa.DateTime(), server_default=sa.func.now()),
        sa.UniqueConstraint("repo_id", "user_id", name="uq_repo_members_repo_user"),
    )
    op.create_index("ix_repo_members_repo_id", "repo_members", ["repo_id"])
    op.create_index("ix_repo_members_user_id", "repo_members", ["user_id"])


def _create_learning_paths() -> None:
    op.create_table(
        "learning_paths",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("repo_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("repos.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("overview", sa.Text(), nullable=False, server_default=""),
        sa.Column("modules", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("commit_sha", sa.String(), nullable=True),
        sa.Column("generated_at", sa.DateTime(), server_default=sa.func.now()),
    )


def _create_lesson_contents() -> None:
    op.create_table(
        "lesson_contents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("path_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("learning_paths.id", ondelete="CASCADE"), nullable=False),
        sa.Column("lesson_id", sa.String(), nullable=False),
        sa.Column("content", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.UniqueConstraint("path_id", "lesson_id", name="uq_lesson_contents_path_lesson"),
    )
    op.create_index("ix_lesson_contents_path_id", "lesson_contents", ["path_id"])


def _create_lesson_progress() -> None:
    op.create_table(
        "lesson_progress",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("path_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("learning_paths.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("lesson_id", sa.String(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("quiz_score", sa.Integer(), nullable=True),
        sa.Column("quiz_total", sa.Integer(), nullable=True),
        sa.Column("quiz_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
        sa.UniqueConstraint("path_id", "user_id", "lesson_id", name="uq_lesson_progress_path_user_lesson"),
    )
    op.create_index("ix_lesson_progress_path_id", "lesson_progress", ["path_id"])
    op.create_index("ix_lesson_progress_user_id", "lesson_progress", ["user_id"])


def downgrade() -> None:
    op.drop_table("lesson_progress")
    op.drop_table("lesson_contents")
    op.drop_table("learning_paths")
    op.drop_table("repo_members")
    op.drop_index("ix_repos_invite_code", table_name="repos")
    op.drop_column("repos", "onboarding_notes")
    op.drop_column("repos", "invite_code")
